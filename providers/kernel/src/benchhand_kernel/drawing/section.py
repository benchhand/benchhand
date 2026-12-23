# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""Section views, on build123d (design-v8.7 §10 Part sheets, Section views [O24]; ADR-0029 decision 2 as amended).

A ``section`` view's cutting plane holds the axis of each ``through`` reference. Where that leaves the plane free, as
a single axis does, the plane is normal to ``normal_axis`` when that is given, and otherwise holds the model's x axis.
A plane still not fixed, references that no one plane holds, an axis the plane's ``normal_axis`` doesn't leave in it,
a reference that isn't an axis, and a plane that shows edge-on in none of the sheet's views are refused with
``drawing.section_undefined``. A plane that cuts no material is ``section.no_material``.

The normal's sense is the principal view's, when the plane is parallel to it, so the section reads as that view with
its near half removed; otherwise the sense whose first nonzero component is positive. The part is split at the plane
and the side behind it is kept, drawn by ``drawing_view`` along the normal from the removed side without hidden
edges. Its cut faces, the planar faces of the kept side that lie in the plane, come back as loops of sheet points,
each edge sampled to the same sagitta as the view's own edges and every point rounded to 0.1 µm, so the painted
list's loops are the ones the lining is made from. The parent view is the first one whose direction lies in the
plane."""

from __future__ import annotations

import math
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import Any

import build123d as bd

from benchhand_kernel.drawing.annotations import through
from benchhand_kernel.drawing.findings import (
    NO_MATERIAL,
    OVER_BUDGET,
    SECTION_UNDEFINED,
    DrawingRefused,
    refused,
)
from benchhand_kernel.drawing.geometry import Point
from benchhand_kernel.drawing.hatch import Face, Loop
from benchhand_kernel.drawing.plan import View, ViewPlan
from benchhand_kernel.drawing.resolved import AxisFeature, Feature, Vector, cross, dot, neg
from benchhand_kernel.drawing.sectionview import SectionView
from benchhand_kernel.drawing.views import draw_view, samples

PLANE_MM = 1e-5  # how far a point may lie from the cutting plane: the STEP's own precision
PARALLEL = 1e-6  # the sine of the angle under which two directions are one
UP: Vector = (0.0, 0.0, 1.0)
FRAME_AXES: dict[str, Vector] = {"x": (1.0, 0.0, 0.0), "y": (0.0, 1.0, 0.0), "z": (0.0, 0.0, 1.0)}
MAX_FACES, MAX_LOOPS, MAX_LOOP_POINTS = 64, 16, 2048  # drawing/sheet's bounds on a section's cut faces
MAX_POINTS = 20_000  # the points of all a section's loops
MIN_VOLUME_SHARE = 1e-9  # a cut that removes less of the part's volume than this cuts no material


def _length(v: Vector) -> float:
    return math.sqrt(dot(v, v))


def _unit(v: Vector) -> Vector:
    size = _length(v)
    return (v[0] / size + 0.0, v[1] / size + 0.0, v[2] / size + 0.0)


def _sub(a: Vector, b: Vector) -> Vector:
    return (a[0] - b[0], a[1] - b[1], a[2] - b[2])


def _undefined(view: str, why: str) -> DrawingRefused:
    return refused(SECTION_UNDEFINED, f"view {view}: {why}")


def _axes(view: Any, features: Mapping[str, Feature], datums: Mapping[str, Any]) -> list[AxisFeature]:
    """The axis of each ``through`` reference; a reference that isn't an axis feature is refused."""
    axes = []
    for reference in through(view):
        name = datums[reference].feature if reference in datums else reference
        feature = features[name]
        if not isinstance(feature, AxisFeature):
            raise _undefined(view.id, f"through {reference} is a plane, and the cutting plane holds axes")
        axes.append(feature)
    if not axes:
        raise _undefined(view.id, "a section names no through reference")
    return axes


def _fixed_normal(view: str, axes: Sequence[AxisFeature]) -> Vector | None:
    """The normal of the one plane that holds every axis, or None when they leave it free (all on one line)."""
    first = axes[0]
    spans = [first.direction, *(a.direction for a in axes[1:])]
    spans += [_sub(a.point, first.point) for a in axes[1:] if _length(_sub(a.point, first.point)) > PLANE_MM]
    normal = None
    for other in spans[1:]:
        candidate = cross(first.direction, other)
        if _length(candidate) > PARALLEL * _length(other):
            normal = _unit(candidate)
            break
    if normal is None:
        return None
    for axis in axes:
        if abs(dot(normal, axis.direction)) > PARALLEL:
            raise _undefined(view, "its through references lie in no one plane")
    if any(abs(dot(normal, _sub(a.point, first.point))) > PLANE_MM for a in axes):
        raise _undefined(view, "its through references lie in no one plane")
    return normal


def _frame_normal(view: Any, axes: Sequence[AxisFeature], held: Vector | None) -> Vector:
    """The cutting plane's normal before its sense is chosen."""
    given = view.normal_axis.value if view.normal_axis is not None else None
    if held is not None:
        if given is not None and abs(dot(held, FRAME_AXES[given])) < 1 - PARALLEL:
            raise _undefined(view.id, f"the plane through its references isn't normal to {given}")
        return held
    if given is not None:
        normal = FRAME_AXES[given]
        if any(abs(dot(normal, a.direction)) > PARALLEL for a in axes):
            raise _undefined(view.id, f"its axis isn't in the plane normal to {given}")
        return normal
    along = cross(axes[0].direction, FRAME_AXES["x"])
    if _length(along) < PARALLEL:
        raise _undefined(view.id, "its axis runs along x, so the plane that holds x and the axis isn't fixed")
    return _unit(along)


def _sensed(normal: Vector, principal: ViewPlan) -> Vector:
    """The normal with the principal view's sense when parallel to it, else with its first nonzero component up."""
    if abs(dot(normal, principal.direction)) > 1 - PARALLEL:
        return normal if dot(normal, principal.direction) > 0 else neg(normal)
    first = next(c for c in normal if abs(c) > PARALLEL)
    return normal if first > 0 else neg(normal)


@dataclass(frozen=True)
class Cut:
    """Where a section cuts: a point on its plane and the plane's unit normal, its parent view's plan and the
    principal view's."""

    origin: Vector
    normal: Vector
    parent: ViewPlan
    principal: ViewPlan


def cutting_plane(
    view: Any,
    features: Mapping[str, Feature],
    datums: Mapping[str, Any],
    plans: Sequence[ViewPlan],
) -> Cut:
    """The view's cutting plane and its parent view. ``plans`` are the sheet's orthographic views, the principal
    first."""
    axes = _axes(view, features, datums)
    normal = _sensed(_frame_normal(view, axes, _fixed_normal(view.id, axes)), plans[0])
    return Cut(axes[0].point, normal, parent_of(view.id, normal, plans), plans[0])


def parent_of(view: str, normal: Vector, plans: Sequence[ViewPlan]) -> ViewPlan:
    """The first view, principal first, that looks along the plane, so the plane is a line on it."""
    for plan in plans:
        if abs(dot(plan.direction, normal)) <= PARALLEL:
            return plan
    raise _undefined(view, "no view of the sheet shows its cutting plane edge-on, so it has no parent view")


def section_plan(view_id: str, normal: Vector, principal: ViewPlan) -> ViewPlan:
    """Where the section looks from: along the normal, with the model's +z up unless the plane is horizontal, when
    it is drawn as the view from above or below the principal is."""
    up = UP
    if abs(dot(normal, UP)) > 1 - PARALLEL:
        up = neg(principal.direction) if dot(normal, UP) > 0 else principal.direction
    return ViewPlan(view_id, normal, up, cross(neg(normal), up), "section")


def _vec(v: bd.Vector) -> Vector:
    return (v.X, v.Y, v.Z)


def _kept(shape: bd.Shape, plane: bd.Plane, view: str) -> bd.Shape:
    """The side of the part behind the plane; ``section.no_material`` when the plane takes nothing of it."""
    kept = shape.split(plane, keep=bd.Keep.BOTTOM)
    removed = shape.volume - (0.0 if kept.is_empty else kept.volume)
    if kept.is_empty or not kept.faces() or removed <= MIN_VOLUME_SHARE * shape.volume or kept.volume <= 0:
        raise refused(NO_MATERIAL, f"section {view}: the cutting plane cuts no material")
    return kept


def _cut_faces(kept: bd.Shape, plane: bd.Plane, normal: Vector) -> list[bd.Face]:
    return [
        face
        for face in kept.faces()
        if face.geom_type == bd.GeomType.PLANE
        and abs(plane.to_local_coords(face.center()).Z) <= PLANE_MM
        and dot(_vec(face.normal_at()), normal) > 1 - PARALLEL
    ]


def _round(v: float) -> float:
    return round(v, 4) + 0.0


def _loop(wire: bd.Wire, view: View) -> Loop:
    points: list[Point] = []
    for edge in wire.order_edges():
        count = samples(edge, view.scale)
        sampled = [view.to_sheet(_vec(edge.position_at(i / count))) for i in range(count)]
        points += [Point(_round(p.x), _round(p.y)) for p in sampled]
    return tuple(points)


def _face(face: bd.Face, view: View) -> Face:
    return tuple(_loop(wire, view) for wire in (face.outer_wire(), *face.inner_wires()))


def refuse_over_bounds(view: str, faces: Sequence[Face]) -> None:
    """``drawing.over_budget`` for cut faces past ``drawing/sheet``'s bounds, which the painted list would break."""
    loops = [loop for face in faces for loop in face]
    over = (
        len(faces) > MAX_FACES
        or any(len(face) > MAX_LOOPS for face in faces)
        or any(len(loop) > MAX_LOOP_POINTS for loop in loops)
        or sum(len(loop) for loop in loops) > MAX_POINTS
    )
    if over:
        message = (
            f"section {view}: its cut faces pass {MAX_FACES} faces, {MAX_LOOPS} loops of a face, "
            f"{MAX_LOOP_POINTS} points of a loop or {MAX_POINTS} points in all"
        )
        raise refused(OVER_BUDGET, message)


def build_section(shape: bd.Shape, record: Any, letter: str, cut: Cut, scale: float) -> SectionView:
    """The section view drawn with the model origin at sheet (0, 0), unplaced. ``DrawingRefused`` with
    ``section.no_material`` when the plane cuts no material."""
    plane = bd.Plane(origin=cut.origin, z_dir=cut.normal)
    kept = _kept(shape, plane, record.id)
    view = draw_view(kept, section_plan(record.id, cut.normal, cut.principal), scale, hidden_edges=False)
    faces = tuple(_face(f, view) for f in _cut_faces(kept, plane, cut.normal))
    refuse_over_bounds(record.id, faces)
    if not faces:
        raise refused(NO_MATERIAL, f"section {record.id}: the cutting plane cuts no material")
    return SectionView(record.id, letter, cut.parent.id, cut.origin, cut.normal, view, faces)
