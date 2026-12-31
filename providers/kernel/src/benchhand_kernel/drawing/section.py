# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""Section views, on build123d (design-v8.7 §10 Part sheets, Section views [O24]; ADR-0029 decision 2 as amended).

A ``section`` view's cutting plane comes from its ``through`` references. With ``normal_axis`` it is normal to that
frame axis and passes through the centre of the one reference it names (``record/drawing``): an axis feature's centre
is the middle of its axis in the material, a plane feature's the centre of the box round its faces. Without it, the
plane holds the axis of each ``through`` reference; where that leaves the plane free, as a single axis does, it also
holds the frame's x axis: the drawing's ``coordinate_frame``, or the model's own when it states none.
``normal_axis`` with other than one reference, references that no one plane holds, a
reference that isn't an axis when no ``normal_axis`` is given, an axis along x that leaves the plane free, and a plane
that shows edge-on in none of the sheet's views are refused with ``drawing.section_undefined``.

The normal's sense is the principal view's, when the plane is parallel to it, so the section reads as that view with
its near half removed; otherwise the sense whose first nonzero component is positive. Each solid of the part is split
at the plane and the side behind it is kept, drawn by ``drawing_view`` along the normal from the removed side without
hidden edges, on one orthonormal basis: the sheet's up is the frame's z (or the principal view's direction for a
horizontal plane) made square to the normal, the basis ``drawing_view`` itself projects on. Its cut faces are the
material the plane shares between the two sides of one solid: where a face of the kept side in the plane meets a face
of the removed side in the plane, so a face of the part that already lay in the plane, such as a shoulder, is not cut,
and a plane that only touches a solid cuts none of it. None is ``section.no_material``. The search for them is bounded
across the part: it reads at most ``MAX_CANDIDATES`` faces in the plane, and intersects a kept face with a removed one
only where their boxes may share an area, at most ``MAX_PAIRS`` such pairs; past either it is ``drawing.over_budget``.
The faces, their loops and their sampled points are counted against ``drawing/sheet``'s bounds before any is sampled
and before the view is drawn, so a cut past them is ``drawing.over_budget`` without the work. Each loop comes back as sheet points, each edge sampled
to the same sagitta as the view's own edges and every point rounded to 0.1 µm, so the painted list's loops are the
ones the lining is made from. The parent view is the first one whose direction lies in the plane."""

from __future__ import annotations

import math
from collections.abc import Iterator, Mapping, Sequence
from dataclasses import dataclass, replace
from functools import cached_property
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
from benchhand_kernel.drawing.geometry import Point, Segment
from benchhand_kernel.drawing.hatch import Face, Loop
from benchhand_kernel.drawing.plan import View, ViewPlan
from benchhand_kernel.drawing.resolved import (
    MODEL_FRAME,
    AxisFeature,
    Feature,
    Frame,
    PlaneFeature,
    Vector,
    centre,
    cross,
    dot,
    neg,
)
from benchhand_kernel.drawing.sectionview import SectionView
from benchhand_kernel.drawing.views import draw_view, samples

PLANE_MM = 1e-5  # how far a point may lie from the cutting plane: the STEP's own precision
PARALLEL = 1e-6  # the sine of the angle under which two directions are one
UP: Vector = (0.0, 0.0, 1.0)


def frame_axes(frame: Frame) -> dict[str, Vector]:
    """The axes a ``normal_axis`` names: the drawing's coordinate frame's, the model's when it states none."""
    return {"x": frame.x, "y": frame.y, "z": frame.z}


FRAME_AXES: dict[str, Vector] = frame_axes(MODEL_FRAME)
MAX_FACES, MAX_LOOPS, MAX_LOOP_POINTS = 64, 16, 2048  # drawing/sheet's bounds on a section's cut faces
MAX_POINTS = 20_000  # the points of all a section's loops
MIN_AREA_MM2 = 1e-6  # a shared face smaller than this is a touch, not a cut
MAX_CANDIDATES = (
    4 * MAX_FACES
)  # the faces in the plane, of every solid's two sides, that the cut-face search reads
MAX_PAIRS = (
    4 * MAX_FACES
)  # the pairs of a kept and a removed face that may share an area, which the search intersects


def _length(v: Vector) -> float:
    return math.sqrt(dot(v, v))


def _unit(v: Vector) -> Vector:
    size = _length(v)
    return (v[0] / size + 0.0, v[1] / size + 0.0, v[2] / size + 0.0)


def _sub(a: Vector, b: Vector) -> Vector:
    return (a[0] - b[0], a[1] - b[1], a[2] - b[2])


def _scaled(v: Vector, by: float) -> Vector:
    return (v[0] * by, v[1] * by, v[2] * by)


def _undefined(view: str, why: str) -> DrawingRefused:
    return refused(SECTION_UNDEFINED, f"view {view}: {why}")


def _references(view: Any, features: Mapping[str, Feature], datums: Mapping[str, Any]) -> list[Feature]:
    """The feature each ``through`` reference names, a datum by its feature."""
    found = [features[datums[r].feature if r in datums else r] for r in through(view)]
    if not found:
        raise _undefined(view.id, "a section names no through reference")
    return found


def _axes(view: str, references: Sequence[Feature]) -> list[AxisFeature]:
    """The axis of each reference; a reference that isn't an axis feature is refused."""
    for feature in references:
        if not isinstance(feature, AxisFeature):
            raise _undefined(view, f"through {feature.id} is a plane, and the cutting plane holds axes")
    return [feature for feature in references if isinstance(feature, AxisFeature)]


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


def _holding_normal(view: str, axes: Sequence[AxisFeature], frame: Frame) -> Vector:
    """The normal of the plane that holds every axis, and the frame's x axis when they leave it free."""
    held = _fixed_normal(view, axes)
    if held is not None:
        return held
    along = cross(axes[0].direction, frame.x)
    if _length(along) < PARALLEL:
        raise _undefined(view, "its axis runs along x, so the plane that holds x and the axis isn't fixed")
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
    principal view's, and the frame whose z axis is the section's up."""

    origin: Vector
    normal: Vector
    parent: ViewPlan
    principal: ViewPlan
    frame: Frame = MODEL_FRAME
    planes: tuple[PlaneFeature, ...] = ()
    """The sheet's plane features, each of whose own drawn edge the section records (``View.traces``)."""
    axes: tuple[AxisFeature, ...] = ()
    """The sheet's axis features, each of whose own wall the section records when its plane holds the axis
    (``View.walls``)."""


def _plane(view: Any, references: Sequence[Feature], frame: Frame) -> tuple[Vector, Vector]:
    """A point on the cutting plane and its normal before its sense is chosen."""
    if view.normal_axis is None:
        axes = _axes(view.id, references)
        return axes[0].point, _holding_normal(view.id, axes, frame)
    axis = view.normal_axis.value
    if len(references) != 1:
        message = f"a section normal to {axis} passes through the centre of one through reference, not {len(references)}"
        raise _undefined(view.id, message)
    return centre(references[0]), frame_axes(frame)[axis]


def cutting_plane(
    view: Any,
    features: Mapping[str, Feature],
    datums: Mapping[str, Any],
    plans: Sequence[ViewPlan],
    frame: Frame = MODEL_FRAME,
) -> Cut:
    """The view's cutting plane and its parent view. ``plans`` are the sheet's orthographic views, the principal
    first; ``frame`` is the drawing's coordinate frame."""
    origin, normal = _plane(view, _references(view, features, datums), frame)
    normal = _sensed(normal, plans[0])
    planes = tuple(f for f in features.values() if isinstance(f, PlaneFeature) and f.faces)
    axes = tuple(f for f in features.values() if isinstance(f, AxisFeature) and f.faces)
    return Cut(origin, normal, parent_of(view.id, normal, plans), plans[0], frame, planes, axes)


def parent_of(view: str, normal: Vector, plans: Sequence[ViewPlan]) -> ViewPlan:
    """The first view, principal first, that looks along the plane, so the plane is a line on it."""
    for plan in plans:
        if abs(dot(plan.direction, normal)) <= PARALLEL:
            return plan
    raise _undefined(view, "no view of the sheet shows its cutting plane edge-on, so it has no parent view")


def section_plan(view_id: str, normal: Vector, principal: ViewPlan, up: Vector = UP) -> ViewPlan:
    """Where the section looks from: along the normal, with ``up`` (the frame's z axis) made square to the normal,
    unless the plane is square to it, when it is drawn as the view from above or below the principal is. A plane
    square to the principal view itself is drawn with the principal's up, so it doesn't roll with how far the
    principal leans off the normal. ``up`` and ``right`` are unit and square to each other and to the normal, as
    ``drawing_view`` projects."""
    frame_up = up
    if abs(dot(normal, principal.direction)) > 1 - PARALLEL:
        up = principal.up
    elif abs(dot(normal, frame_up)) > 1 - PARALLEL:
        up = neg(principal.direction) if dot(normal, frame_up) > 0 else principal.direction
    up = _unit(_sub(up, _scaled(normal, dot(up, normal))))
    return ViewPlan(view_id, normal, up, _unit(cross(neg(normal), up)), "section")


def _vec(v: bd.Vector) -> Vector:
    return (v.X, v.Y, v.Z)


def _pieces(side: Any) -> list[bd.Shape]:
    """The non-empty shapes of one side of a split, which comes back as one shape or a list of them."""
    shapes = list(side) if isinstance(side, list | tuple) else [side]
    return [shape for shape in shapes if shape is not None and not shape.is_empty]


@dataclass
class _Search:
    """What the search for one section's cut faces has read so far, across every solid of the part: the faces in the
    plane and the pairs it intersected, each refused past its bound."""

    view: str
    candidates: int = 0
    pairs: int = 0

    def read(self) -> None:
        self.candidates += 1
        if self.candidates > MAX_CANDIDATES:
            raise self._too_wide(f"{MAX_CANDIDATES} faces in the plane")

    def intersect(self) -> None:
        self.pairs += 1
        if self.pairs > MAX_PAIRS:
            raise self._too_wide(f"{MAX_PAIRS} pairs of a kept and a removed face that may meet")

    def _too_wide(self, what: str) -> DrawingRefused:
        return refused(OVER_BUDGET, f"section {self.view}: the search for its cut faces passes {what}")


def _in_plane(search: _Search, shapes: Sequence[bd.Shape], plane: bd.Plane, facing: Vector) -> list[bd.Face]:
    """The planar faces of the shapes in the plane whose outward normal is ``facing``."""
    found: list[bd.Face] = []
    for shape in shapes:
        for face in shape.faces():
            if (
                face.geom_type == bd.GeomType.PLANE
                and abs(plane.to_local_coords(face.center()).Z) <= PLANE_MM
                and dot(_vec(face.normal_at()), facing) > 1 - PARALLEL
            ):
                search.read()
                found.append(face)
    return found


def _may_share(first: bd.BoundBox, second: bd.BoundBox, normal: Vector) -> bool:
    """Whether two faces in the plane with these boxes can share an area: their boxes meet, by more than a touch
    along every axis the plane isn't square to. A touch along such an axis leaves the plane a line there."""
    for axis, along in zip("XYZ", normal, strict=True):
        overlap = min(getattr(first.max, axis), getattr(second.max, axis)) - max(
            getattr(first.min, axis), getattr(second.min, axis)
        )
        if overlap < -PLANE_MM or (overlap <= PLANE_MM and abs(along) < 1 - PARALLEL):
            return False
    return True


def _overlaps(
    search: _Search, near: Sequence[bd.Face], far: Sequence[bd.Face], normal: Vector
) -> Iterator[bd.Face]:
    """The areas a kept face shares with a removed one, intersected only for a pair whose boxes may share one."""
    boxes = [face.bounding_box() for face in far]
    for face in near:
        box = face.bounding_box()
        for other, other_box in zip(far, boxes, strict=True):
            if _may_share(box, other_box, normal):
                search.intersect()
                for common in face.intersect(other) or ():
                    yield from (shared for shared in common.faces() if shared.area > MIN_AREA_MM2)


def _shared(
    search: _Search, kept: Sequence[bd.Shape], removed: Sequence[bd.Shape], plane: bd.Plane, normal: Vector
) -> Iterator[bd.Face]:
    """The faces where the kept side of one solid meets its removed side in the plane: the material cut. A face the
    split made is on both sides; otherwise the overlap of a kept face with a removed one is the cut."""
    far = _in_plane(search, removed, plane, neg(normal))
    near = _in_plane(search, kept, plane, normal) if far else []
    unmatched = []
    for face in near:
        if any(face.wrapped.IsPartner(other.wrapped) for other in far):
            yield face
        else:
            unmatched.append(face)
    yield from _overlaps(search, unmatched, far, normal)


def _too_many(view: str, what: str) -> DrawingRefused:
    message = (
        f"section {view}: its cut faces pass {what}; a sheet holds {MAX_FACES} faces, {MAX_LOOPS} loops of a face, "
        f"{MAX_LOOP_POINTS} points of a loop and {MAX_POINTS} points in all"
    )
    return refused(OVER_BUDGET, message)


@dataclass(frozen=True)
class Lineage:
    """The kept side's faces and the splitter's record of what each solid's split made of its faces, so a face of
    the part is traced to the kept faces that descend from it, and to no other face that only borders it. ``parents``
    are the part's faces: a kept face the record gives to two of them is no one's evidence."""

    faces: tuple[bd.Face, ...]
    histories: tuple[bd.ShapeHistory, ...]
    parents: tuple[bd.Face, ...] = ()

    def _descendants(self, face: bd.Face) -> list[bd.Face]:
        made = [
            shape
            for history in self.histories
            for shape in (*history.modified(face.wrapped), *history.generated(face.wrapped))
        ]
        descendants = made or [face.wrapped]
        return [kept for kept in self.faces if any(kept.wrapped.IsSame(d) for d in descendants)]

    def kept_from(self, face: bd.Face) -> list[bd.Face]:
        """The kept faces that descend from the part's ``face`` through the split: the faces it was modified into or
        generated, or the face itself where the split left it whole. An imprinted face that shares its whole boundary
        with ``face`` descends from itself, never from ``face``. A kept face the record gives to another of the
        part's faces too, a face that two merged into, can't tell which of them it is: it descends from neither."""
        claimed = self._claimed
        return [
            kept
            for kept in self._descendants(face)
            if not any(kept.wrapped.IsSame(c.wrapped) for c in claimed)
        ]

    @cached_property
    def _claimed(self) -> list[bd.Face]:
        """The kept faces the record gives to more than one of the part's faces."""
        counts = [0] * len(self.faces)
        for parent in self.parents:
            found = self._descendants(parent)
            for number, kept in enumerate(self.faces):
                counts[number] += any(kept.wrapped.IsSame(f.wrapped) for f in found)
        return [kept for kept, count in zip(self.faces, counts, strict=True) if count > 1]


def _split(
    shape: bd.Shape, plane: bd.Plane, view: str, normal: Vector
) -> tuple[bd.Shape, list[bd.Face], Lineage]:
    pieces: list[bd.Shape] = []
    faces: list[bd.Face] = []
    histories: list[bd.ShapeHistory] = []
    search = _Search(view)
    for solid in shape.solids():
        removed, kept = (_pieces(side) for side in solid.split(plane, keep=bd.Keep.BOTH))
        history = next((h for h in map(bd.ShapeHistory.of, (*kept, *removed)) if h is not None), None)
        if history is not None:
            histories.append(history)
        pieces += kept
        for face in _shared(search, kept, removed, plane, normal):
            faces.append(face)
            if len(faces) > MAX_FACES:
                raise _too_many(view, f"{MAX_FACES} faces")
    if not faces:
        raise refused(NO_MATERIAL, f"section {view}: the cutting plane cuts no material")
    lineage = Lineage(
        tuple(f for piece in pieces for f in piece.faces()), tuple(histories), tuple(shape.faces())
    )
    return (pieces[0] if len(pieces) == 1 else bd.Compound(children=pieces)), faces, lineage


def split(shape: bd.Shape, plane: bd.Plane, view: str, normal: Vector) -> tuple[bd.Shape, list[bd.Face]]:
    """The part's side behind the plane and its cut faces, at most ``MAX_FACES`` of them; ``section.no_material``
    when the plane cuts none of its material."""
    kept, faces, _ = _split(shape, plane, view, normal)
    return kept, faces


def _wires(face: bd.Face) -> list[bd.Wire]:
    return [face.outer_wire(), *face.inner_wires()]


def point_counts(view: str, faces: Sequence[bd.Face], scale: float) -> list[list[int]]:
    """The points of each loop of each face, counted edge by edge before any is sampled; ``drawing.over_budget`` as
    soon as a count passes ``drawing/sheet``'s bounds."""
    if len(faces) > MAX_FACES:
        raise _too_many(view, f"{MAX_FACES} faces")
    counts: list[list[int]] = []
    total = 0
    for face in faces:
        wires = _wires(face)
        if len(wires) > MAX_LOOPS:
            raise _too_many(view, f"{MAX_LOOPS} loops of a face")
        counts.append([])
        for wire in wires:
            points = 0
            for edge in wire.order_edges():
                points += samples(edge, scale)
                if points > MAX_LOOP_POINTS or total + points > MAX_POINTS:
                    raise _too_many(view, f"{MAX_LOOP_POINTS} points of a loop or {MAX_POINTS} points in all")
            counts[-1].append(points)
            total += points
    return counts


def refuse_over_bounds(view: str, counts: Sequence[Sequence[int]]) -> None:
    """``drawing.over_budget`` for cut faces past ``drawing/sheet``'s bounds, given the points of each loop of each
    face, which the painted list would break."""
    if len(counts) > MAX_FACES:
        raise _too_many(view, f"{MAX_FACES} faces")
    if any(len(face) > MAX_LOOPS for face in counts):
        raise _too_many(view, f"{MAX_LOOPS} loops of a face")
    if any(n > MAX_LOOP_POINTS for face in counts for n in face) or sum(map(sum, counts)) > MAX_POINTS:
        raise _too_many(view, f"{MAX_LOOP_POINTS} points of a loop or {MAX_POINTS} points in all")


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
    return tuple(_loop(wire, view) for wire in _wires(face))


def _trace(
    lineage: Lineage,
    shape_faces: Sequence[bd.Face],
    feature: PlaneFeature,
    plane: bd.Plane,
    view: View,
) -> tuple[Segment, ...]:
    """The plane feature's surviving faces cut by ``plane``, as sheet segments: where the cut meets the kept faces
    that descend, by the split's own record, from the feature's own faces (``Lineage.kept_from``). Empty when none of
    them survives the cut, or none meets it, so that neither another face's stroke on the same line of the sheet, nor
    an imprinted face bordered by the feature's, nor the edge of a face the cut discards, which touches the plane from
    the removed side, stands for the plane's edge."""
    segments: list[Segment] = []
    for number in feature.faces:
        for piece in lineage.kept_from(shape_faces[number]):
            segments += _cut_segments(piece, plane, view)
    return tuple(segments)


def _cut_segments(piece: bd.Face, plane: bd.Plane, view: View) -> list[Segment]:
    """Where ``plane`` meets ``piece``, as sheet segments of nonzero length."""
    segments = []
    for cut in piece.intersect(plane) or ():
        for edge in cut.edges():
            a, b = view.to_sheet(_vec(edge.start_point())), view.to_sheet(_vec(edge.end_point()))
            if (b - a).length() > 0:
                segments.append(Segment(a, b))
    return segments


def _traces(
    lineage: Lineage, shape: bd.Shape, planes: Sequence[PlaneFeature], plane: bd.Plane, view: View
) -> tuple[tuple[str, tuple[Segment, ...]], ...]:
    """Each plane feature's own drawn edge in the section (``View.traces``), so the layout and the checks place and
    hold a dimension against the plane's own edge on the side the section keeps."""
    if not planes:
        return ()
    faces = list(shape.faces())
    return tuple((f.id, _trace(lineage, faces, f, plane, view)) for f in planes)


def _holds_axis(feature: AxisFeature, cut: Cut) -> bool:
    """Whether the cutting plane holds the feature's axis: square to its normal and through its point."""
    offset = _sub(feature.point, cut.origin)
    return abs(dot(feature.direction, cut.normal)) <= PARALLEL and abs(dot(offset, cut.normal)) <= PLANE_MM


def _on_wall(edge: bd.Edge, feature: AxisFeature, cut: Cut) -> bool:
    """Whether ``edge`` is a line of the feature's wall in the cutting plane: along the axis, every probe of it in
    the plane and at the feature's radius from the axis."""
    if edge.geom_type != bd.GeomType.LINE:
        return False
    a, b = _vec(edge.start_point()), _vec(edge.end_point())
    run = _sub(b, a)
    if _length(run) <= PLANE_MM or _length(cross(_unit(run), feature.direction)) > PARALLEL:
        return False
    for p in (a, _vec(edge.position_at(0.5)), b):
        offset = _sub(p, feature.point)
        radial = _sub(offset, _scaled(feature.direction, dot(offset, feature.direction)))
        if abs(dot(offset, cut.normal)) > PLANE_MM or abs(_length(radial) - feature.radius) > PLANE_MM:
            return False
    return True


def _wall(
    lineage: Lineage, shape_faces: Sequence[bd.Face], feature: AxisFeature, cut: Cut, view: View
) -> tuple[Segment, ...]:
    """The feature's own wall in the section, as sheet segments: the edges in the cutting plane of the kept faces
    that descend, by the split's own record, from the feature's own cylinder faces (``Lineage.kept_from``). Empty
    unless the plane holds the axis. A coaxial bore's face, or a face imprinted on the feature's wall, descends from
    no face of the feature."""
    if not _holds_axis(feature, cut):
        return ()
    segments: list[Segment] = []
    for number in feature.faces:
        for piece in lineage.kept_from(shape_faces[number]):
            for edge in piece.edges():
                if _on_wall(edge, feature, cut):
                    segments.append(
                        Segment(
                            view.to_sheet(_vec(edge.start_point())), view.to_sheet(_vec(edge.end_point()))
                        )
                    )
    return tuple(segments)


def _walls(
    lineage: Lineage, shape: bd.Shape, cut: Cut, view: View
) -> tuple[tuple[str, tuple[Segment, ...]], ...]:
    """Each axis feature's own wall in the section (``View.walls``) that the cut proves, so a diameter drawn across
    the outline stands on the feature's own wall and on no coaxial bore's."""
    if not cut.axes:
        return ()
    faces = list(shape.faces())
    found = ((f.id, _wall(lineage, faces, f, cut, view)) for f in cut.axes)
    return tuple((name, segments) for name, segments in found if segments)


def build_section(shape: bd.Shape, record: Any, letter: str, cut: Cut, scale: float) -> SectionView:
    """The section view drawn with the model origin at sheet (0, 0), unplaced, with the traces of ``cut.planes`` on
    its kept side. ``DrawingRefused`` with ``section.no_material`` when the plane cuts no material, and
    ``drawing.over_budget`` for cut faces past the bounds, before the view is drawn."""
    plane = bd.Plane(origin=cut.origin, z_dir=cut.normal)
    kept, cut_faces, lineage = _split(shape, plane, record.id, cut.normal)
    refuse_over_bounds(record.id, point_counts(record.id, cut_faces, scale))
    view = draw_view(
        kept, section_plan(record.id, cut.normal, cut.principal, cut.frame.z), scale, hidden_edges=False
    )
    view = replace(
        view, traces=_traces(lineage, shape, cut.planes, plane, view), walls=_walls(lineage, shape, cut, view)
    )
    faces = tuple(_face(f, view) for f in cut_faces)
    return SectionView(record.id, letter, cut.parent.id, cut.origin, cut.normal, view, faces)
