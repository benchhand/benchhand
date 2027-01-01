# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""Resolve: each ``[drawing]`` feature id to the faces of the part's STEP that hold that id's witness points in
``features.json`` (design-v8.7 §10 Part sheets, Draw; §2 Features). The spike's hand-written feature table isn't
ported: a plane feature is the plane faces its witnesses lie on, and an axis feature the cylinder face its witnesses
lie on, both measured on the STEP, never on the hook's numbers. An axis feature may hold several cylinder faces, as a
bore split by its seam holds, when they are one cylinder: one axis line and one radius, and one edge-connected set,
each face sharing a B-rep edge with another. Edge-connected sets apart along the axis are one feature only when a
groove interrupts it (design decision D5, bhn-hdcaj.36): the sets lie one after another with a gap between each two,
a chain of shared edges through faces wholly inside the gap joins them, no other named feature holds a face of that
chain unless it only shapes the surface (a profile, round or chamfer, ``FORM_KINDS``), and the gap is on the open side:
no material across it within a bore's radius or beyond a shaft's, and no such named feature on a face its void there
touches. The web between two bores drilled from opposite ends, a web with an orifice, a collar, a peg, or a shaft
buried through a wall keeps the faces apart and refuses the feature (``_bridged``).
It may hold plane faces too, when each is a floor square to its axis at one of its ends and
has an edge of its cylinder as its outer boundary, as a blind bore's floor does (M4.15b). Its floors at one end are
also resolved as a plane feature of their own, ``<id>.floor`` (``floor_id``), for a thickness from them, and its
axis records whether each end is a whole circle square to it (``AxisFeature.square_ends``), for a length between its
ends (bhn-hdcaj.36, batch D). For a length on a full-diameter basis (the lead's ruling D10, batch D2) its ``rims`` are
instead the two complete circumferences that bound the one band of its wall no trim crosses (``_full_diameter``). A feature a ``coordinate_frame`` or a view is only ``toward`` is taken as the centre of the box round the
faces its witnesses lie on, whatever they are (``resolve_centres``). ``resolve_whole_axes`` finds the axis features
whose cylinder faces each go once round the axis, for the diameters ``general`` adds, and leaves out any other id;
for a feature a groove interrupts, each of its edge-connected sets must, between its own ends. Faces joined end to end
at one whole circle, each a full turn over its own span, as LMP-0004's seat is, are one whole wall.

Every witness must hold on its own: its point lies on exactly one face of the STEP whose surface is the patch's
support type and whose outward normal there is the patch's normal. One witness that doesn't, beside others that do,
refuses the whole feature, so a stale witness never hides behind a current one. An id that ``features.json`` lacks,
or with a witness that matches no face, is refused with ``drawing.feature_unknown``; a witness on a surface other than
a plane or a cylinder, or faces that aren't one plane, one cylinder, or one cylinder with its floors, with ``drawing.unsupported``.
``refuse_unlocated`` holds a feature the sheet paints nothing from, which the model defines, to the same witness
test on a face of any support type, so a locator that matches no face is ``drawing.feature_unknown`` there too and
never counts as proof that the feature needs no dimension.

All of it reads a STEP that is one valid closed solid (``_not_one_solid``): a face of the part is then a face of its
one boundary, so no two faces share a boundary to be counted twice, and a wall made of such faces is the wall. Any
other STEP leaves every feature unresolved, with ``drawing.unsupported`` (PR #1490 review r2, P0)."""

from __future__ import annotations

import math
from collections.abc import Callable, Mapping, Sequence
from dataclasses import replace
from itertools import pairwise
from typing import Any

import build123d as bd
from OCP.Bnd import Bnd_Box
from OCP.BRep import BRep_Tool
from OCP.BRepAdaptor import BRepAdaptor_Curve
from OCP.BRepBndLib import BRepBndLib
from OCP.BRepBuilderAPI import BRepBuilderAPI_Transform
from OCP.BRepClass import BRepClass_FaceClassifier
from OCP.gp import gp_Ax3, gp_Trsf
from OCP.TopAbs import TopAbs_IN
from OCP.TopExp import TopExp

from benchhand_kernel.drawing.findings import FEATURE_UNKNOWN, UNSUPPORTED, DrawingRefused, Finding
from benchhand_kernel.drawing.resolved import (
    AXIS_MM,
    PARALLEL_SIN,
    AxisFeature,
    Feature,
    PlaneFeature,
    SurfaceFeature,
    Vector,
    floor_id,
    sine,
)

WITNESS_MM = 1e-5
"""How far a witness point may be from the face it names, in the STEP this operation reads: the features writer
checked it at 1e-6 mm on the same file's read-back."""


def _not_one_solid(shape: bd.Shape) -> str | None:
    """Why the shape is not one valid closed solid, or None when it is: exactly one solid, no face outside it, a
    valid B-rep (``BRepCheck_Analyzer``) and every shell of it closed, each edge on two of its faces."""
    solids = list(shape.solids())
    if len(solids) != 1:
        return f"its STEP holds {len(solids)} solids, not one"
    solid = solids[0]
    if len(shape.faces()) != len(solid.faces()):
        return "its STEP holds faces outside its solid"
    if not solid.is_valid:
        return "its STEP's solid is not a valid B-rep"
    if not all(BRep_Tool.IsClosed_s(shell.wrapped) for shell in solid.shells()):
        return "its STEP's solid has a shell that is not closed"
    return None


def _solid_findings(shape: bd.Shape, ids: set[str]) -> list[Finding]:
    """One ``drawing.unsupported`` finding for each id in ``ids`` when the shape is not one valid closed solid."""
    why = _not_one_solid(shape) if ids else None
    if why is None:
        return []
    return [
        Finding(UNSUPPORTED, f"feature {name}: {why}, so no face of it is certain to be the feature's")
        for name in sorted(ids)
    ]


class _Unresolved(Exception):
    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code


_Context = tuple[bd.Shape, list[bd.Face], Mapping[str, Any]]
"""The part's STEP, its faces in the STEP's order, and its ``features.json`` entries by id: what a feature resolves
against, and what the gap of an axis feature a groove interrupts is read against (``_bridged``)."""


def _vector(v: bd.Vector) -> Vector:
    return (round(v.X, 9) + 0.0, round(v.Y, 9) + 0.0, round(v.Z, 9) + 0.0)


def _exact(v: bd.Vector) -> Vector:
    """The vector unrounded, as the STEP's analytic geometry gives it."""
    return (v.X + 0.0, v.Y + 0.0, v.Z + 0.0)


SUPPORTS = {"plane": bd.GeomType.PLANE, "cylinder": bd.GeomType.CYLINDER}
NORMAL_COSINE = 1 - 1e-6
"""How near the face's outward normal at a witness point must be to the patch's normal: the cosine of the angle
between the two, each normalised first, within about 0.08 degrees. A raw dot product would pass a long normal in
another direction."""
ZERO_MM = 1e-12


def _cosine(first: bd.Vector, second: bd.Vector) -> float:
    """The cosine of the angle between two vectors, or -1 when either has no direction."""
    lengths = first.length * second.length
    return first.dot(second) / lengths if lengths > ZERO_MM else -1.0


def _matches(face: bd.Face, kind: bd.GeomType, point: bd.Vector, normal: bd.Vector) -> bool:
    if face.geom_type != kind or face.distance_to(point) > WITNESS_MM:
        return False
    return _cosine(face.normal_at(point), normal) >= NORMAL_COSINE


def _face(name: str, faces: list[bd.Face], index: int, patch: Mapping[str, Any], kind: bd.GeomType) -> int:
    """The index of the one face of ``kind`` that patch ``index`` lies on with its normal. ``_Unresolved`` with
    ``drawing.feature_unknown`` when it matches none, or more than one."""
    point, normal = bd.Vector(*patch["point_mm"]), bd.Vector(*patch["normal"])
    on = [number for number, face in enumerate(faces) if _matches(face, kind, point, normal)]
    if len(on) != 1:
        found = "no" if not on else f"{len(on)}"
        message = (
            f"feature {name}: patch {index} matches {found} {patch['support_type']} face of the part's STEP at its "
            "witness point with its normal"
        )
        raise _Unresolved(FEATURE_UNKNOWN, message)
    return on[0]


def _faces(
    name: str, faces: list[bd.Face], patches: Sequence[Mapping[str, Any]], any_support: bool = False
) -> list[int]:
    """The index of the face each patch names, each once, in the shape's face order, on a plane or a cylinder, or on
    any support type with ``any_support``, as a centre needs only the faces. ``_Unresolved`` names the first patch
    that matches no face, or more than one."""
    held: set[int] = set()
    for index, patch in enumerate(patches):
        support = patch["support_type"]
        kind = bd.GeomType.__members__.get(support.upper()) if any_support else SUPPORTS.get(support)
        if kind is None:
            raise _Unresolved(
                UNSUPPORTED,
                f"feature {name}: patch {index} is on a {support}; the sheet draws planes and cylinders",
            )
        held.add(_face(name, faces, index, patch, kind))
    return sorted(held)


def _witnessed(name: str, faces: list[bd.Face], entry: Mapping[str, Any] | None) -> None:
    """``_Unresolved`` with ``drawing.feature_unknown`` unless ``features.json`` names the feature and each of its
    witnesses lies on exactly one face of its support type, whatever that type is, with its outward normal there."""
    if entry is None:
        raise _Unresolved(FEATURE_UNKNOWN, f"feature {name}: features.json names no such feature of the part")
    for index, patch in enumerate(entry["locator"]["patches"]):
        _face(name, faces, index, patch, bd.GeomType[patch["support_type"].upper()])


def refuse_unlocated(shape: bd.Shape, features: Mapping[str, Any], ids: set[str]) -> None:
    """``DrawingRefused`` with ``drawing.feature_unknown`` for each id in ``ids`` that ``features.json`` lacks, or one
    of whose witnesses matches no face of the STEP, or more than one, of its support type at its point with its
    normal. The faces need not make any feature the layer resolves: this is the locator's own evidence, for a feature
    the sheet paints nothing from (``general.model_defined``)."""
    findings = _solid_findings(shape, ids)
    if findings:
        raise DrawingRefused(findings)
    faces = list(shape.faces()) if ids else []
    for name in sorted(ids):
        try:
            _witnessed(name, faces, features.get(name))
        except _Unresolved as failure:
            findings.append(Finding(failure.code, str(failure)))
    if findings:
        raise DrawingRefused(findings)


def _plane(name: str, faces: list[bd.Face], numbers: Sequence[int]) -> PlaneFeature:
    normals = {_vector(face.normal_at()) for face in faces}
    if len(normals) != 1:
        raise _Unresolved(UNSUPPORTED, f"feature {name}: its faces don't share one outward normal")
    normal = normals.pop()
    exact = _exact(faces[0].normal_at())
    if any(sine(exact, _exact(face.normal_at())) > PARALLEL_SIN for face in faces[1:]):
        raise _Unresolved(UNSUPPORTED, f"feature {name}: its faces don't share one outward normal")
    offsets = {round(face.center().dot(bd.Vector(*normal)), 6) for face in faces}
    if len(offsets) != 1:
        raise _Unresolved(UNSUPPORTED, f"feature {name}: its faces don't lie in one plane")
    offset = offsets.pop()
    corners = sorted({_vector(v.center()) for face in faces for v in face.vertices()})
    point = (normal[0] * offset + 0.0, normal[1] * offset + 0.0, normal[2] * offset + 0.0)
    return PlaneFeature(
        name,
        normal,
        point,
        tuple(corners),
        _centre(faces),
        faces=tuple(numbers),
        exact_normal=exact,
        exact_point=_exact(faces[0].center()),
    )


def _centre(faces: list[bd.Face]) -> Vector:
    """The centre of the box round the faces' own geometry, not round their vertices."""
    boxes = [face.bounding_box(optimal=True) for face in faces]
    low = bd.Vector(*(min(getattr(b.min, a) for b in boxes) for a in "XYZ"))
    high = bd.Vector(*(max(getattr(b.max, a) for b in boxes) for a in "XYZ"))
    return _vector((low + high) * 0.5)


def _canonical(direction: bd.Vector) -> bd.Vector:
    """The axis direction with its first nonzero component positive, so the kernel that wrote the STEP doesn't
    choose the sense."""
    for component in (direction.X, direction.Y, direction.Z):
        if abs(component) > 1e-9:
            return direction if component > 0 else -direction
    return direction


def _cylinder(name: str, face: bd.Face) -> tuple[bd.Vector, bd.Vector, float]:
    axis = face.axis_of_rotation
    if axis is None or face.radius is None:
        raise _Unresolved(UNSUPPORTED, f"feature {name}: the cylinder has no axis")
    return axis.position, _canonical(axis.direction), face.radius


def _one_cylinder(name: str, cylinders: list[bd.Face]) -> tuple[bd.Vector, bd.Vector, float]:
    """The one axis line and radius every cylinder face holds; ``_Unresolved`` when they are not one cylinder."""
    origin, direction, radius = _cylinder(name, cylinders[0])
    for face in cylinders[1:]:
        other, along, size = _cylinder(name, face)
        off = (other - origin) - direction * (other - origin).dot(direction)
        if (along - direction).length > AXIS_MM or off.length > AXIS_MM or abs(size - radius) > AXIS_MM:
            raise _Unresolved(
                UNSUPPORTED,
                f"feature {name}: its {len(cylinders)} cylinder faces don't share one axis and radius",
            )
    return origin, direction, radius


def _floors(
    name: str,
    planes: list[bd.Face],
    cylinders: list[bd.Face],
    axis: tuple[bd.Vector, bd.Vector],
    span: tuple[float, float],
) -> None:
    """``_Unresolved`` unless each plane face is a floor: square to the axis, at one of its ends, and with an edge of
    one of the cylinder faces as its *outer* boundary, so it closes the cylinder's end. A face that only touches the
    rim from outside, as the face round a through-hole's mouth does, leaves the bore open."""
    origin, direction = axis
    walls = [edge for face in cylinders for edge in face.edges()]
    for face in planes:
        square = abs(_cosine(face.normal_at(), direction)) >= 1 - 1e-9
        at = (face.center() - origin).dot(direction)
        if not square or min(abs(at - span[0]), abs(at - span[1])) > AXIS_MM:
            raise _Unresolved(
                UNSUPPORTED,
                f"feature {name}: a plane face isn't a floor square to its axis at one of its ends",
            )
        if not any(edge.is_same(wall) for edge in face.outer_wire().edges() for wall in walls):
            raise _Unresolved(
                UNSUPPORTED,
                f"feature {name}: a plane face at the end of its axis isn't bounded by the rim of its cylinder, so "
                "it closes no bore of the feature",
            )


def _touch(first: Sequence[bd.Edge], second: Sequence[bd.Edge]) -> bool:
    return any(a.is_same(b) for a in first for b in second)


def _groups(
    cylinders: Sequence[bd.Face], joins: Callable[[bd.Face], Sequence[bd.Edge]] = bd.Face.edges
) -> list[list[int]]:
    """The cylinder faces' edge-connected sets, as indices into ``cylinders``: faces in one set each share a B-rep
    edge with another of it, as the halves of a seam-split cylinder do. ``joins`` gives the edges of a face that may
    join it to another; by default, all of them."""
    edges = [joins(face) for face in cylinders]
    left, groups = set(range(len(cylinders))), []
    while left:
        start = min(left)
        left.discard(start)
        group, queue = [start], [start]
        while queue:
            here = queue.pop()
            for other in sorted(o for o in left if _touch(edges[here], edges[o])):
                left.discard(other)
                group.append(other)
                queue.append(other)
        groups.append(sorted(group))
    return groups


def _not_one_surface(name: str, count: int) -> _Unresolved:
    return _Unresolved(
        UNSUPPORTED,
        f"feature {name}: its {count} cylinder faces are not one edge-connected surface, so they are no one bore or "
        "shaft",
    )


FORM_KINDS = frozenset({"surface", "round", "chamfer"})
"""The ``features.json`` kinds that only shape a surface, as the profile that forms a groove does. A named feature of any
other kind with a face between an axis feature's cylinder faces is a feature of its own there, so the faces stay
apart (D5)."""


def axial_extent(face: bd.Face | bd.Edge, axis: tuple[bd.Vector, bd.Vector]) -> tuple[float, float]:
    """How far along the axis the face, or an edge, reaches at each end, from its exact geometry: the shape moved into
    the axis's own frame and boxed by its analytic bounds (``BRepBndLib.AddOptimal``, no triangulation, no
    tolerance)."""
    origin, direction = axis
    frame = gp_Trsf()
    frame.SetTransformation(gp_Ax3(origin.to_pnt(), direction.to_dir()))
    box = Bnd_Box()
    BRepBndLib.AddOptimal_s(BRepBuilderAPI_Transform(face.wrapped, frame, True).Shape(), box, False, False)
    low, high = box.CornerMin(), box.CornerMax()
    return low.Z(), high.Z()


def held_to(face: bd.Face, own: tuple[bd.Vector, bd.Vector], axis: tuple[bd.Vector, bd.Vector]) -> bool:
    """Whether ``own``, the axis line of a face of revolution, stands within ``AXIS_MM`` of ``axis`` at both ends of
    the face's axial extent along ``own`` (``axial_extent``, from its exact geometry): not at its vertices, as an end
    trimmed at a slant reaches furthest between them. ``own`` and ``axis`` are each a point and a unit direction, as
    the STEP gives them, unrounded; a rounded line may lie nearer a drifting face than the true one."""
    origin, direction = own
    point, along = axis
    for station in axial_extent(face, own):
        delta = origin + direction * station - point
        if (delta - along * delta.dot(along)).length > AXIS_MM:
            return False
    return True


def _bridge(
    everything: Sequence[bd.Face],
    own: Sequence[bd.Face],
    pair: tuple[list[bd.Face], list[bd.Face]],
    gap: tuple[float, float],
    axis: tuple[bd.Vector, bd.Vector],
) -> list[bd.Face] | None:
    """The faces that join the two sets of cylinder faces across the gap between their spans along the axis: each
    face of the part wholly inside the gap that a chain of shared edges, through such faces alone, reaches from the
    first set. None when the chain doesn't reach the second set."""
    low, high = gap[0] - AXIS_MM, gap[1] + AXIS_MM
    near = [
        face
        for face in everything
        if not any(face.is_same(o) for o in own)
        and all(low <= _axial(v.center(), axis)[0] <= high for v in face.vertices())
    ]
    inside = [
        face for face in near if low <= axial_extent(face, axis)[0] and axial_extent(face, axis)[1] <= high
    ]
    first, second = ([e for f in side for e in f.edges()] for side in pair)
    reached = [face for face in inside if _touch(face.edges(), first)]
    queue = list(reached)
    while queue:
        here = queue.pop().edges()
        for face in inside:
            if not any(face is r for r in reached) and _touch(face.edges(), here):
                reached.append(face)
                queue.append(face)
    return reached if any(_touch(face.edges(), second) for face in reached) else None


def _named_between(name: str, faces: Sequence[bd.Face], features: Mapping[str, Any]) -> str | None:
    """The first other named feature, by id, not of a form kind (``FORM_KINDS``) with a witness on one of ``faces``,
    or None."""
    for other in sorted(features):
        entry = features[other]
        if other == name or entry.get("kind") in FORM_KINDS:
            continue
        for patch in entry["locator"]["patches"]:
            point = bd.Vector(*patch["point_mm"])
            if any(face.distance_to(point) <= WITNESS_MM for face in faces):
                return other
    return None


def _bore(name: str, cylinders: Sequence[bd.Face], axis: tuple[bd.Vector, bd.Vector]) -> bool:
    """Whether the cylinder faces are a bore's wall, with the part's outward normal toward the axis, rather than a
    shaft's; ``_Unresolved`` when they don't agree."""
    sides = set()
    for face in cylinders:
        point = face.position_at(0.5, 0.5)
        sides.add(face.normal_at(point).dot(_axial(point, axis)[1]) < 0)
    if len(sides) != 1:
        raise _Unresolved(
            UNSUPPORTED, f"feature {name}: some of its cylinder faces are a bore's and some a shaft's"
        )
    return sides.pop()


def _tube(axis: tuple[bd.Vector, bd.Vector], radius: float, gap: tuple[float, float]) -> bd.Solid:
    origin, direction = axis
    base = origin + direction * gap[0]
    return bd.Solid.make_cylinder(radius, gap[1] - gap[0], bd.Plane(origin=base, z_dir=direction))


def _holds_material(result: bd.Shape | list[bd.Shape] | None) -> bool:
    """Whether a boolean common leaves any solid of positive volume, however small. Faces that only touch leave faces
    or edges and no solid, so no volume cutoff is needed, and none can hide a small protrusion."""
    if result is None:
        return False
    parts = result if isinstance(result, list) else [result]
    return any(float(solid.volume) > 0.0 for part in parts for solid in part.solids())


def _open_side(
    name: str,
    shape: bd.Shape,
    bore: bool,
    cylinder: tuple[tuple[bd.Vector, bd.Vector], float, tuple[float, float]],
) -> list[bd.Solid]:
    """The gap's interruption: the void of the slab across the gap on the feature's open side, within a shaft's radius
    or beyond a bore's, in the parts that reach the cylinder, as a groove's does. ``_Unresolved`` when the slab holds
    material of the part on the closed side, beyond a shaft's radius or within a bore's, by a boolean common with the
    nominal radius and gap, whatever face it hangs from."""
    axis, radius, gap = cylinder
    inner = _tube(axis, radius, gap)
    box = shape.bounding_box()
    outer = _tube(axis, radius + box.diagonal + (box.center() - axis[0]).length, gap).cut(inner)
    closed, opened = (inner, outer) if bore else (outer, inner)
    if _holds_material(shape.intersect(closed)):
        where, what = ("within", "bore") if bore else ("beyond", "shaft")
        raise _Unresolved(
            UNSUPPORTED,
            f"feature {name}: material of the part lies {where} its radius between its cylinder faces, so they are no "
            f"one {what}",
        )
    wall = next(face for face in inner.faces() if face.geom_type == bd.GeomType.CYLINDER)
    return [void for void in opened.cut(shape).solids() if void.distance_to(wall) <= AXIS_MM]


def _in_gap(
    everything: Sequence[bd.Face], bridge: Sequence[bd.Face], interruption: Sequence[bd.Solid]
) -> list[bd.Face]:
    """The faces of the part in the gap: the bridge's, and every face that touches the interruption, whether or not a
    chain of shared edges reaches it."""
    touching = [
        face for face in everything if any(face.distance_to(void) <= WITNESS_MM for void in interruption)
    ]
    return [*bridge, *touching]


def _bridged(
    name: str,
    context: _Context,
    cylinders: list[bd.Face],
    cylinder: tuple[tuple[bd.Vector, bd.Vector], float],
) -> None:
    """``_Unresolved`` unless the cylinder faces are one bore or shaft that a groove interrupts (D5): their
    edge-connected sets lie one after another along the axis, with a gap between each two; a chain of shared edges
    through faces wholly inside each gap joins them (``_bridge``); the slab across the gap holds no material on the
    feature's closed side (``_open_side``); and no other named feature, other than one that only shapes the surface,
    holds a face of the chain or one the gap's interruption touches (``_in_gap``). Two bores drilled from opposite
    ends, a web across a bore, a shaft through a wall, a collar or a peg on it stay two features."""
    shape, everything, features = context
    axis, radius = cylinder
    groups = [[cylinders[i] for i in group] for group in _groups(cylinders)]
    if len(groups) == 1:
        return
    spans = [
        (min(s[0] for s in ex), max(s[1] for s in ex))
        for ex in ([axial_extent(f, axis) for f in g] for g in groups)
    ]
    order = sorted(range(len(groups)), key=lambda i: spans[i][0])
    bore = _bore(name, cylinders, axis)
    for here, there in zip(order, order[1:], strict=False):
        gap = (spans[here][1], spans[there][0])
        if gap[1] - gap[0] <= AXIS_MM:
            raise _not_one_surface(name, len(cylinders))
        bridge = _bridge(everything, cylinders, (groups[here], groups[there]), gap, axis)
        if bridge is None:
            raise _not_one_surface(name, len(cylinders))
        interruption = _open_side(name, shape, bore, (axis, radius, gap))
        other = _named_between(name, _in_gap(everything, bridge, interruption), features)
        if other is not None:
            raise _Unresolved(
                UNSUPPORTED,
                f"feature {name}: feature {other} lies between its cylinder faces, so they are two features",
            )


def _axis(name: str, faces: list[bd.Face], numbers: list[int], context: _Context) -> AxisFeature:
    """The axis feature ``faces`` hold; ``numbers`` are their indices in the STEP's faces, in that order."""
    cylinders = [face for face in faces if face.geom_type == bd.GeomType.CYLINDER]
    held = tuple(n for n, face in zip(numbers, faces, strict=True) if face.geom_type == bd.GeomType.CYLINDER)
    origin, direction, radius = _one_cylinder(name, cylinders)
    _bridged(name, context, cylinders, ((origin, direction), radius))
    along = sorted((v.center() - origin).dot(direction) for face in cylinders for v in face.vertices())
    if not along:
        raise _Unresolved(UNSUPPORTED, f"feature {name}: the cylinder face has no vertex to end its axis at")
    _floors(
        name,
        [face for face in faces if face.geom_type == bd.GeomType.PLANE],
        cylinders,
        (origin, direction),
        (along[0], along[-1]),
    )
    start, end = (_vector(origin + direction * t) for t in (along[0], along[-1]))
    return AxisFeature(
        name,
        start,
        _vector(direction),
        round(radius, 9),
        (start, end),
        face=held[0],
        faces=held,
        rims=_rims(cylinders, (origin, direction), radius),
    )


def _floor(name: str, faces: list[bd.Face], numbers: list[int], feature: AxisFeature) -> PlaneFeature | None:
    """The bore's floor as a plane feature of its own (``floor_id``), when it is one proven blind-bore closure
    (``_closure``); None otherwise, or when the feature holds no plane face."""
    planes = [
        (n, face) for n, face in zip(numbers, faces, strict=True) if face.geom_type == bd.GeomType.PLANE
    ]
    cylinders = [face for face in faces if face.geom_type == bd.GeomType.CYLINDER]
    if len(planes) != 1 or not _closure(name, planes[0][1], cylinders, feature):
        return None
    (number, face) = planes[0]
    try:
        floor = _plane(floor_id(name), [face], [number])
    except _Unresolved:
        return None
    return replace(floor, floor_of=name)


def _closure(name: str, face: bd.Face, cylinders: list[bd.Face], feature: AxisFeature) -> bool:
    """Whether the plane ``face`` closes the feature as a blind bore's floor: the feature is a bore, not a shaft
    (``_bore``), so a shaft's end cap never counts; the face's outer boundary is the bore's whole rim at its station,
    a closed cycle of the wall's own trim edges (``_rim_edges``), every edge of it one of the rim's and every rim edge
    in it; it has no inner boundary, so no hole runs on through it, as one does through a counterbore's shoulder; and
    its outward normal points into the bore, toward the far end of the axis, its mouth."""
    axis = (bd.Vector(*feature.point), bd.Vector(*feature.direction))
    try:
        if not _bore(name, cylinders, axis):
            return False
    except _Unresolved:
        return False
    at = _axial(face.center(), axis)[0]
    edges = _unique([edge for wall in cylinders for edge in wall.edges()])
    rim = _rim_edges(edges, axis, feature.radius, at)
    boundary = face.outer_wire().edges()
    if rim is None or face.inner_wires() or len(boundary) != len(rim):
        return False
    if not all(any(edge.is_same(other) for other in rim) for edge in boundary):
        return False
    stations = [_axial(bd.Vector(*end), axis)[0] for end in feature.ends]
    mouth = max(stations, key=lambda station: abs(station - at)) - at
    return face.normal_at().dot(axis[1]) * mouth > 0


def _of_faces(name: str, context: _Context, numbers: list[int]) -> Feature:
    """The feature the STEP's faces at ``numbers`` hold."""
    held = [context[1][number] for number in numbers]
    kinds = {face.geom_type for face in held}
    if kinds == {bd.GeomType.PLANE}:
        return _plane(name, held, numbers)
    return _axis(name, held, numbers, context)  # cylinder faces, and any plane faces are its floors


TURN_PARAM = 1e-9
"""How far a circle edge's parameter interval may be from ``2π`` and still be its full turn: the interval of a closed
circle is exactly one turn, so this is rounding only."""

TURN_RAD = 1e-6
"""How near the arcs at each end of a feature's cylinder must come to a full turn, together, for its wall to be
whole."""


def _axial(point: bd.Vector, axis: tuple[bd.Vector, bd.Vector]) -> tuple[float, bd.Vector]:
    """How far along the axis ``point`` lies, and its offset square to the axis."""
    origin, direction = axis
    at = (point - origin).dot(direction)
    return at, (point - origin) - direction * at


def _end_arc(
    edge: bd.Edge, axis: tuple[bd.Vector, bd.Vector], radius: float, span: tuple[float, float]
) -> int | None:
    """Which end of ``span`` (0 or 1) the edge is an arc of the cylinder's circle at, or None: every probe point of
    it lies at that end and at ``radius`` from the axis."""
    if edge.geom_type != bd.GeomType.CIRCLE:
        return None
    probes = [_axial(edge.position_at(t), axis) for t in (0.0, 0.25, 0.5, 0.75, 1.0)]
    if any(abs(off.length - radius) > AXIS_MM for _, off in probes):
        return None
    for end, at in enumerate(span):
        if all(abs(t - at) <= AXIS_MM for t, _ in probes):
            return end
    return None


def _seam(edge: bd.Edge, axis: tuple[bd.Vector, bd.Vector], radius: float, span: tuple[float, float]) -> bool:
    """Whether the edge is a line of the cylinder along the axis from one end of ``span`` to the other."""
    if edge.geom_type != bd.GeomType.LINE:
        return False
    (low, first), (high, second) = sorted(
        (_axial(edge.position_at(t), axis) for t in (0.0, 1.0)), key=lambda probe: probe[0]
    )
    return (
        abs(low - span[0]) <= AXIS_MM
        and abs(high - span[1]) <= AXIS_MM
        and abs(first.length - radius) <= AXIS_MM
        and (first - second).length <= AXIS_MM
    )


def _closes(edge: bd.Edge, face: bd.Face, cylinders: list[bd.Face]) -> bool:
    """Whether a line of the cylinder joins the wall to itself: a seam of its own face, or an edge another of the
    feature's cylinder faces holds too, as a seam-split bore's halves do."""
    if BRep_Tool.IsClosed_s(edge.wrapped, face.wrapped):
        return True
    return any(other is not face and any(edge.is_same(e) for e in other.edges()) for other in cylinders)


def _whole_wall(feature: AxisFeature, cylinders: list[bd.Face]) -> bool:
    """Whether the feature's cylinder faces, by their trims, are the whole wall of a bore or shaft: each edge of
    them is an arc of the cylinder's circle at one end of the axis, or a line of it along the axis's whole length
    that a seam or a shared edge closes, and the arcs at each end go once round together. A cut that takes part of the
    wall anywhere leaves an edge of another kind, or less than a turn at an end; the faces' angular parameter may
    still span a full turn, so it isn't read (PR #1490 review r1, P0). A feature a groove interrupts (``_bridged``)
    is whole when each of its edge-connected sets is, between that set's own ends. A set may be several rings joined
    end to end at whole circles (``_whole_run``)."""
    axis = (bd.Vector(*feature.point), bd.Vector(*feature.direction))
    return all(
        _whole_run([cylinders[i] for i in group], axis, feature.radius) for group in _groups(cylinders)
    )


def _lines(face: bd.Face) -> list[bd.Edge]:
    """The edges of a cylinder face that aren't circles, the seams and lines along its axis a ring's faces share."""
    return [edge for edge in face.edges() if edge.geom_type != bd.GeomType.CIRCLE]


def _whole_run(cylinders: list[bd.Face], axis: tuple[bd.Vector, bd.Vector], radius: float) -> bool:
    """``_whole_wall`` for one edge-connected set of cylinder faces. The set's rings, the faces seams and shared
    lines join (``_lines``), must each be whole between their own ends (``_whole_ring``) and lie end to end along the
    axis, with no gap or overlap: where one ring ends the next starts, and the two share one edge there, a whole
    circle of the cylinder. LMP-0004's seat is two faces, each a full turn over its own span, joined so."""
    runs = []
    for ring in ([cylinders[i] for i in indices] for indices in _groups(cylinders, _lines)):
        span = _span(ring, axis)
        if span is None or not _whole_ring(ring, axis, radius, span):
            return False
        runs.append((ring, span))
    runs.sort(key=lambda run: run[1][0])
    return bool(runs) and all(_joined(low, high, axis, radius) for low, high in pairwise(runs))


def _span(cylinders: list[bd.Face], axis: tuple[bd.Vector, bd.Vector]) -> tuple[float, float] | None:
    """How far along the axis the faces' vertices reach at each end, or None when they have no vertex."""
    along = sorted(_axial(v.center(), axis)[0] for face in cylinders for v in face.vertices())
    return (along[0], along[-1]) if along else None


def _joined(
    low: tuple[list[bd.Face], tuple[float, float]],
    high: tuple[list[bd.Face], tuple[float, float]],
    axis: tuple[bd.Vector, bd.Vector],
    radius: float,
) -> bool:
    """Whether the ring ``high`` starts where the ring ``low`` ends, and the two share one edge there that is the
    cylinder's whole circle at that end (``_whole_circle``). Each ring is whole by then, so that circle is all of
    ``low``'s end and all of ``high``'s start."""
    (lower, below), (upper, above) = low, high
    if abs(below[1] - above[0]) > AXIS_MM:
        return False
    theirs = [edge for face in upper for edge in face.edges()]
    return any(
        _whole_circle(edge, axis, radius, below[1]) and any(edge.is_same(other) for other in theirs)
        for face in lower
        for edge in face.edges()
    )


def _whole_circle(edge: bd.Edge, axis: tuple[bd.Vector, bd.Vector], radius: float, at: float) -> bool:
    """Whether the edge is one closed circle of the cylinder at ``at`` along its axis: its start and end are one
    vertex, and its curve is an analytic circle about the axis, at ``radius``, over its full turn. Several arcs that
    sum to a turn are none (PR #1528 review r1, P0); the circle's own definition is read, no point of it sampled."""
    curve = _circle_at(edge, axis, radius, at)
    if curve is None:
        return False
    first, last = TopExp.FirstVertex_s(edge.wrapped, True), TopExp.LastVertex_s(edge.wrapped, True)
    if not first.IsSame(last):
        return False
    return abs(curve.LastParameter() - curve.FirstParameter() - 2 * math.pi) <= TURN_PARAM


def _circle_at(
    edge: bd.Edge, axis: tuple[bd.Vector, bd.Vector], radius: float, at: float
) -> BRepAdaptor_Curve | None:
    """The edge's curve when it is an arc of the cylinder's circle at ``at`` along its axis: an analytic circle
    about the axis, at ``radius``, square to it and centred at ``at``, read from its own definition; None otherwise."""
    if edge.geom_type != bd.GeomType.CIRCLE:
        return None
    curve = BRepAdaptor_Curve(edge.wrapped)
    circle = curve.Circle()
    centre, direction = circle.Location(), circle.Axis().Direction()
    along, off = _axial(bd.Vector(centre.X(), centre.Y(), centre.Z()), axis)
    turned = axis[1].cross(bd.Vector(direction.X(), direction.Y(), direction.Z())).length
    square = (
        abs(circle.Radius() - radius) <= AXIS_MM
        and abs(along - at) <= AXIS_MM
        and off.length <= AXIS_MM
        and turned <= PARALLEL_SIN
    )
    return curve if square else None


def _rims(
    cylinders: list[bd.Face], axis: tuple[bd.Vector, bd.Vector], radius: float
) -> tuple[Vector, Vector] | None:
    """``AxisFeature.rims``: the centres of the rims at the two ends of the faces' exact extent along the axis
    (``axial_extent``), lower first, or None unless each end is one (``_rim_edges``)."""
    extents = [axial_extent(face, axis) for face in cylinders]
    edges = _unique([edge for face in cylinders for edge in face.edges()])
    low = _rim_edges(edges, axis, radius, min(e[0] for e in extents))
    high = _rim_edges(edges, axis, radius, max(e[1] for e in extents))
    if low is None or high is None:
        return None
    return _rim_centre(low[0]), _rim_centre(high[0])


def _unique(edges: list[bd.Edge]) -> list[bd.Edge]:
    """The edges, each B-rep edge once."""
    found: list[bd.Edge] = []
    for edge in edges:
        if not any(edge.is_same(other) for other in found):
            found.append(edge)
    return found


def _rim_edges(
    edges: list[bd.Edge], axis: tuple[bd.Vector, bd.Vector], radius: float, at: float
) -> list[bd.Edge] | None:
    """The rim at ``at``: the trim ``edges`` that are arcs of the cylinder's circle there (``_circle_at``), when they
    close one cycle (``_closed_cycle``); None otherwise. No sum of their arcs is read: a notch, however narrow,
    leaves two vertices that end one arc each."""
    rim = [edge for edge in edges if _circle_at(edge, axis, radius, at) is not None]
    return rim if rim and _closed_cycle(rim) else None


def _rim_centre(edge: bd.Edge) -> Vector:
    centre = BRepAdaptor_Curve(edge.wrapped).Circle().Location()
    return _vector(bd.Vector(centre.X(), centre.Y(), centre.Z()))


def _closed_cycle(edges: list[bd.Edge]) -> bool:
    """Whether the edges are one closed cycle: each vertex of them, by B-rep identity, ends exactly two of them (a
    closed circle's one vertex ends it twice), and shared vertices join them all."""
    vertices: list[Any] = []
    degree: list[int] = []
    joined: list[set[int]] = []
    for edge in edges:
        ends = [TopExp.FirstVertex_s(edge.wrapped), TopExp.LastVertex_s(edge.wrapped)]
        if any(end.IsNull() for end in ends):
            return False
        held = set()
        for end in ends:
            index = next((i for i, v in enumerate(vertices) if v.IsSame(end)), None)
            if index is None:
                vertices.append(end)
                degree.append(0)
                index = len(vertices) - 1
            degree[index] += 1
            held.add(index)
        joined.append(held)
    if any(d != 2 for d in degree):
        return False
    reached, queue = set(joined[0]), [0]
    left = set(range(1, len(edges)))
    while queue:
        queue.pop()
        for other in sorted(o for o in left if joined[o] & reached):
            left.discard(other)
            reached |= joined[other]
            queue.append(other)
    return not left


def _whole_ring(
    cylinders: list[bd.Face], axis: tuple[bd.Vector, bd.Vector], radius: float, span: tuple[float, float]
) -> bool:
    """``_whole_wall`` for one ring of cylinder faces, between the ends ``span`` gives: each edge is an arc at one
    end or a seam the ring closes, and the arcs at each end go once round together."""
    turns = [0.0, 0.0]
    for face in cylinders:
        for edge in face.edges():
            end = _end_arc(edge, axis, radius, span)
            if end is not None:
                turns[end] += edge.length / radius
            elif not (_seam(edge, axis, radius, span) and _closes(edge, face, cylinders)):
                return False
    return all(abs(turn - 2 * math.pi) <= TURN_RAD for turn in turns)


def _whole_axis(context: _Context, name: str) -> AxisFeature | None:
    _, faces, features = context
    entry = features.get(name)
    if entry is None:
        return None
    try:
        feature = _of_faces(name, context, _faces(name, faces, entry["locator"]["patches"]))
    except _Unresolved:
        return None
    if not isinstance(feature, AxisFeature) or feature.radius <= 0:
        return None
    if not _whole_wall(feature, [context[1][number] for number in feature.faces]):  # its cylinder faces
        return None
    return feature


def resolve_whole_axes(shape: bd.Shape, features: Mapping[str, Any], ids: set[str]) -> dict[str, AxisFeature]:
    """Each id in ``ids`` that resolves, as ``resolve_features`` resolves it, to a whole bore or shaft: an axis
    feature whose cylinder faces' trims close its wall (``_whole_wall``). An id that doesn't resolve, or resolves to a
    plane or to a wall a trim leaves open, is left out, never refused: the caller keeps its own refusal
    of it."""
    if not ids or _not_one_solid(shape) is not None:
        return {}
    context = (shape, list(shape.faces()), features)
    found = {name: _whole_axis(context, name) for name in sorted(ids)}
    return {name: feature for name, feature in found.items() if feature is not None}


def _full_turn(edge: bd.Edge, axis: tuple[bd.Vector, bd.Vector], radius: float) -> bool:
    """Whether the edge is one closed circle of the cylinder (``_whole_circle``), at whatever station along the axis
    its own centre stands."""
    if edge.geom_type != bd.GeomType.CIRCLE:
        return False
    return _whole_circle(edge, axis, radius, _axial(bd.Vector(*_rim_centre(edge)), axis)[0])


def _ringed(cylinders: list[bd.Face], axis: tuple[bd.Vector, bd.Vector], radius: float) -> bool:
    """Whether every cylinder face of the feature's wall turns about ``axis``, the first face's own unrounded line, at
    both ends of its extent (``held_to``), and each piece of the wall, each edge-connected set of its cylinder faces
    (``_groups``), goes once round the axis somewhere: a trim edge of the piece is one closed circle of the cylinder
    (``_full_turn``). Flutes or a neck may cut the rest of the piece. A half wall, a wall a slot runs the whole length
    of, and a piece whose every circle is split into arcs hold no such circle."""
    if not all(held_to(face, _cylinder("", face)[:2], axis) for face in cylinders):
        return False
    return all(
        any(_full_turn(edge, axis, radius) for index in group for edge in cylinders[index].edges())
        for group in _groups(cylinders)
    )


def _ringed_axis(context: _Context, name: str) -> AxisFeature | None:
    _, faces, features = context
    entry = features.get(name)
    if entry is None:
        return None
    try:
        feature = _of_faces(name, context, _faces(name, faces, entry["locator"]["patches"]))
        if not isinstance(feature, AxisFeature) or feature.radius <= 0:
            return None
        cylinders = [faces[number] for number in feature.faces]
        origin, direction, radius = _one_cylinder(name, cylinders)
    except _Unresolved:
        return None
    return feature if _ringed(cylinders, (origin, direction), radius) else None


def resolve_ringed_axes(
    shape: bd.Shape, features: Mapping[str, Any], ids: set[str]
) -> dict[str, AxisFeature]:
    """Each id in ``ids`` that resolves, as ``resolve_features`` resolves it, to one axis over an interrupted wall
    (lead's D13 on bead bhn-hdcaj.36, batch B3): batch E's rule holds every cylinder face of it to one axis line and
    one radius within ``AXIS_MM`` and bridges each gap between its pieces (``_one_cylinder``, ``_bridged``), each face
    turns about the first face's own line at both ends of its extent, and each piece goes once round the axis somewhere
    (``_ringed``), so a feature it gives is itself the proof of one exact axis. A whole wall is one. An id that doesn't
    resolve, or resolves to a plane, to a piece of less than a turn or to a face that drifts off the line, is left out,
    never refused: the caller keeps its own refusal of it."""
    if not ids or _not_one_solid(shape) is not None:
        return {}
    context = (shape, list(shape.faces()), features)
    found = {name: _ringed_axis(context, name) for name in sorted(ids)}
    return {name: feature for name, feature in found.items() if feature is not None}


def _centred(faces: list[bd.Face], name: str, entry: Mapping[str, Any] | None) -> Vector:
    if entry is None:
        raise _Unresolved(FEATURE_UNKNOWN, f"feature {name}: features.json names no such feature of the part")
    return _centre([faces[number] for number in _faces(name, faces, entry["locator"]["patches"], True)])


def resolve_centres(shape: bd.Shape, features: Mapping[str, Any], ids: set[str]) -> dict[str, Vector]:
    """The centre of the box round the faces each id in ``ids`` holds, as ``resolve_features`` finds the faces but on
    any support type: a box needs no plane or cylinder (an engraving's extrusion faces, bead bhn-hdcaj.36 batch J).
    ``DrawingRefused`` lists every id that can't be."""
    centres: dict[str, Vector] = {}
    findings = _solid_findings(shape, ids)
    if findings:
        raise DrawingRefused(findings)
    faces = list(shape.faces()) if ids else []
    for name in sorted(ids):
        try:
            centres[name] = _centred(faces, name, features.get(name))
        except _Unresolved as failure:
            findings.append(Finding(failure.code, str(failure)))
    if findings:
        raise DrawingRefused(findings)
    return centres


SURFACE_SUPPORTS = ("bspline", "revolution", "cone", "plane")
"""The support types a surface whose profile the model defines may hold faces on (bead bhn-hdcaj.36, batch G): a
B-spline, a surface of revolution or a cone, and the planes that may join them, as a shade's flat rim does."""


def _surface(name: str, faces: list[bd.Face], entry: Mapping[str, Any] | None) -> SurfaceFeature:
    """The surface ``entry``'s witnesses name: each lies on exactly one face of its support type with its normal
    there (``_face``), and that type is one of ``SURFACE_SUPPORTS``; and one face at least is curved, as a profile is.
    ``_Unresolved`` names the patch or the reason otherwise."""
    if entry is None:
        raise _Unresolved(FEATURE_UNKNOWN, f"feature {name}: features.json names no such feature of the part")
    patches = entry["locator"]["patches"]
    on: list[int] = []
    for index, patch in enumerate(patches):
        support = patch["support_type"]
        if support not in SURFACE_SUPPORTS:
            raise _Unresolved(
                UNSUPPORTED,
                f"feature {name}: patch {index} is on a {support}; a profile the sheet draws lies on B-spline, "
                "revolution, cone and plane faces",
            )
        on.append(_face(name, faces, index, patch, bd.GeomType[support.upper()]))
    numbers = sorted(set(on))
    kinds = tuple(faces[number].geom_type.name.lower() for number in numbers)
    if not kinds or set(kinds) == {"plane"}:
        raise _Unresolved(
            UNSUPPORTED,
            f"feature {name}: its witnesses lie on no curved face, so it has no profile to control",
        )
    witnesses = tuple(
        (float(p["point_mm"][0]), float(p["point_mm"][1]), float(p["point_mm"][2])) for p in patches
    )
    return SurfaceFeature(
        name,
        tuple(numbers),
        kinds,
        witnesses,
        _centre([faces[number] for number in numbers]),
        patch_parts(faces, on),
    )


def patch_parts(faces: Sequence[bd.Face], on: Sequence[int]) -> tuple[tuple[int, ...], ...]:
    """The patches of one feature by the edge-connected surfaces their faces make: ``on`` gives the face of the part
    each patch lies on, by its index into ``faces``, and each part lists the patches on one such surface, the part of
    the first patch first. A surface a leader or a flag stands on is one of these, never the whole feature, whose
    surfaces may lie apart (PR #1776 review r1)."""
    numbers = sorted(set(on))
    groups = _groups([faces[number] for number in numbers])
    of_face = {numbers[index]: group for group, members in enumerate(groups) for index in members}
    parts: dict[int, list[int]] = {}
    for patch, face in enumerate(on):
        parts.setdefault(of_face[face], []).append(patch)
    return tuple(tuple(patches) for patches in parts.values())


def resolve_surfaces(
    shape: bd.Shape, features: Mapping[str, Any], ids: set[str]
) -> dict[str, SurfaceFeature]:
    """Each id in ``ids``, a surface whose profile the model defines, resolved on ``shape`` from its exact faces
    (``_surface``). ``DrawingRefused`` names every id that can't be: ``drawing.feature_unknown`` for a witness that
    matches no face or several, ``drawing.unsupported`` for a support type the sheet draws no profile on."""
    surfaces: dict[str, SurfaceFeature] = {}
    findings = _solid_findings(shape, ids)
    if findings:
        raise DrawingRefused(findings)
    faces = list(shape.faces()) if ids else []
    for name in sorted(ids):
        try:
            surfaces[name] = _surface(name, faces, features.get(name))
        except _Unresolved as failure:
            findings.append(Finding(failure.code, str(failure)))
    if findings:
        raise DrawingRefused(findings)
    return surfaces


def resolve_features(
    shape: bd.Shape,
    features: Mapping[str, Any],
    ids: set[str],
    full_diameter: Mapping[str, str] | None = None,
) -> dict[str, Feature]:
    """Each id in ``ids`` resolved on ``shape`` through ``features``, the part's entry of ``features.json`` by
    feature id, with ``full_diameter`` the features a length on a full-diameter basis measures, by that length's id
    (``intent.full_diameter_lengths``): their ``rims`` are that interval's (``_full_diameter``). ``DrawingRefused``
    lists every id that can't be."""
    resolved: dict[str, Feature] = {}
    findings = _solid_findings(shape, ids)
    if findings:
        raise DrawingRefused(findings)
    context = (shape, list(shape.faces()), features)
    floors: dict[str, Feature] = {}
    based = full_diameter or {}
    for name in sorted(ids):
        try:
            resolved[name], floor = _with_floor(context, name)
            if name in based:
                resolved[name] = _full_diameter(based[name], context[1], resolved[name])
        except _Unresolved as failure:
            findings.append(Finding(failure.code, str(failure)))
            continue
        if floor is not None:
            floors[floor.id] = floor
    if findings:
        raise DrawingRefused(findings)
    return resolved | floors


def _with_floor(context: _Context, name: str) -> tuple[Feature, PlaneFeature | None]:
    """The feature ``name`` resolves to, and its floor when it is an axis feature with one (``_floor``)."""
    _, faces, features = context
    entry = features.get(name)
    if entry is None:
        raise _Unresolved(FEATURE_UNKNOWN, f"feature {name}: features.json names no such feature of the part")
    numbers = _faces(name, faces, entry["locator"]["patches"])
    feature = _of_faces(name, context, numbers)
    if not isinstance(feature, AxisFeature):
        return feature, None
    return feature, _floor(name, [faces[n] for n in numbers], numbers, feature)


FILLED_MM = 1e-6  # the axis from a floor to its opposite plane is filled when no more than this of it is air

HELD_ANGLES = (0.5, 2.5, 4.5)
"""The angles round the axis, in radians, at which the middle of a full-diameter interval is tested to lie on the
feature's own wall: no trim crosses the band, so it is all wall or none."""


def _trims(cylinders: list[bd.Face]) -> list[bd.Edge]:
    """The edges that bound the feature's wall: every edge of its cylinder faces, each B-rep edge once, but those
    that join the wall to itself, a face's seam or an edge two of its faces share (``_closes``)."""
    edges = [edge for face in cylinders for edge in face.edges() if not _closes(edge, face, cylinders)]
    return _unique(edges)


def _bare_spans(ranges: list[tuple[float, float]]) -> list[tuple[float, float]]:
    """The intervals along the axis, between the lowest and the highest of ``ranges``, that none of them covers: every
    positive gap, however short. A gap too short to certify is still counted, so that a second band, however thin,
    makes the band ambiguous rather than vanishing before the count (``_full_diameter``)."""
    ordered = sorted(ranges)
    spans, reach = [], ordered[0][1]
    for low, high in ordered[1:]:
        if low > reach:
            spans.append((reach, low))
        reach = max(reach, high)
    return spans


def _held(cylinders: list[bd.Face], axis: tuple[bd.Vector, bd.Vector], radius: float, at: float) -> bool:
    """Whether the circle of the cylinder at ``at`` along its axis lies on the feature's faces: at each of
    ``HELD_ANGLES`` the face classifier puts its point inside one of them. A point it puts on a face's boundary is no
    proof, so a probe that falls on a seam refuses rather than credits."""
    origin, direction = axis
    square = min(
        (bd.Vector(1, 0, 0), bd.Vector(0, 1, 0), bd.Vector(0, 0, 1)), key=lambda v: abs(v.dot(direction))
    )
    across = direction.cross(square).normalized()
    other = direction.cross(across)
    for angle in HELD_ANGLES:
        point = origin + direction * at + (across * math.cos(angle) + other * math.sin(angle)) * radius
        states = [BRepClass_FaceClassifier(f.wrapped, point.to_pnt(), AXIS_MM).State() for f in cylinders]
        if TopAbs_IN not in states:
            return False
    return True


def _full_diameter(dimension: str, faces: list[bd.Face], feature: Feature) -> Feature:
    """The axis feature with ``rims`` the two complete circumferences that bound the axial interval over which its
    wall keeps its full diameter, for the length ``dimension`` on that basis (the lead's ruling D10): from the first
    complete circumference past one end to the last before the other. Each trim of the wall (``_trims``) covers an
    interval along the axis, from its exact geometry (``axial_extent``) in the cylinder's own unrounded frame
    (``_one_cylinder``), so a rounded axis direction never tilts the projection; the one interval none covers,
    between them, is the band no trim crosses, so it is wall all round or none, and its middle must lie on the faces
    (``_held``). No trim gap, a gap no longer than ``AXIS_MM``, or more than one gap of any length is
    ``drawing.unsupported``: a window, a groove or a side hole would leave several, and no one of them is the length.
    A plane feature is left as it is, for the length's own refusal."""
    if not isinstance(feature, AxisFeature):
        return feature
    cylinders = [faces[number] for number in feature.faces]
    origin, direction, radius = _one_cylinder(feature.id, cylinders)
    axis = (origin, direction)
    trims = _trims(cylinders)
    spans = _bare_spans([axial_extent(edge, axis) for edge in trims]) if trims else []
    prefix = f"dimension {dimension}: length: basis full_diameter: {feature.id}'s wall"
    if len(spans) > 1:
        message = f"{prefix} keeps its full diameter over {len(spans)} intervals between its trims, so no one is its length"
        raise _Unresolved(UNSUPPORTED, message)
    if (
        not spans
        or spans[0][1] - spans[0][0] <= AXIS_MM
        or not _held(cylinders, axis, radius, sum(spans[0]) / 2)
    ):
        message = (
            f"{prefix} keeps its full diameter over no interval between its trims, so it has no such length"
        )
        raise _Unresolved(UNSUPPORTED, message)
    low, high = spans[0]
    stations = (_vector(origin + direction * low), _vector(origin + direction * high))
    return replace(feature, rims=stations, full_diameter=True)


def _on_axis(axis: AxisFeature, plane: PlaneFeature) -> float | None:
    """Where the axis meets the plane, as a distance along it from its point; None when it runs along the plane."""
    normal, point = plane.analytic
    across = sum(d * n for d, n in zip(axis.direction, normal, strict=True))
    if abs(across) <= PARALLEL_SIN:
        return None
    return sum((q - p) * n for p, q, n in zip(axis.point, point, normal, strict=True)) / across


def _filled(shape: bd.Shape, axis: AxisFeature, span: tuple[float, float]) -> bool:
    """Whether the part's material fills the axis between the two distances of ``span`` along it."""
    ends = [bd.Vector(*axis.point) + bd.Vector(*axis.direction) * t for t in span]
    met = shape.intersect(bd.Edge.make_line(*ends))
    inside = sum(edge.length for edge in met.edges()) if met is not None else 0.0
    return inside >= abs(span[1] - span[0]) - FILLED_MM


def _meets_own_face(shape: bd.Shape, axis: AxisFeature, at: float, plane: PlaneFeature) -> bool:
    """Whether the point ``at`` along the axis lies inside one of the plane's own faces, as trimmed: the face
    classifier puts it in the face, not on its boundary within ``FILLED_MM`` nor outside it. A plane whose faces are
    unknown has none it can lie in."""
    faces = list(shape.faces())
    point = (bd.Vector(*axis.point) + bd.Vector(*axis.direction) * at).to_pnt()
    return any(
        BRepClass_FaceClassifier(faces[number].wrapped, point, FILLED_MM).State() == TopAbs_IN
        for number in plane.faces
        if 0 <= number < len(faces)
    )


def _floor_gap(shape: bd.Shape, dimension: Any, features: Mapping[str, Feature]) -> str | None:
    """Why no material path joins the floor a thickness is measured from to its other plane, or None: the
    dimension is no thickness from one floor (``floor_of``), or the part's material fills the bore's axis from the
    floor to where it meets the other plane, and the axis meets it there inside one of the plane's own faces
    (``_meets_own_face``), not on the plane beyond them."""
    names = tuple(dimension.features)
    floors = [n for n in names if getattr(features[n], "floor_of", None)]
    if dimension.operation != "thickness" or len(names) != 2 or len(floors) != 1:
        return None
    floor, (other,) = features[floors[0]], (n for n in names if n != floors[0])
    opposite = features[other]
    assert isinstance(floor, PlaneFeature) and isinstance(opposite, PlaneFeature) and floor.floor_of
    axis = features[floor.floor_of]
    assert isinstance(axis, AxisFeature)
    start, end = _on_axis(axis, floor), _on_axis(axis, opposite)
    if start is None or end is None or not _filled(shape, axis, (start, end)):
        gap = abs(end - start) if start is not None and end is not None else 0.0
        return (
            f"dimension {dimension.id}: thickness: along {axis.id}'s axis, material doesn't fill the {gap:g} mm "
            f"from its floor to {other}'s plane, so no thickness of the floor lies between them"
        )
    if not _meets_own_face(shape, axis, end, opposite):
        return (
            f"dimension {dimension.id}: thickness: {axis.id}'s axis meets {other}'s plane off {other}'s own faces, "
            "so no thickness of the floor lies between them"
        )
    return None


def refuse_floor_gaps(shape: bd.Shape, dimensions: Sequence[Any], features: Mapping[str, Feature]) -> None:
    """``DrawingRefused`` with ``drawing.unsupported`` for each thickness measured from a blind bore's floor to a
    plane that no material path joins it to (``_floor_gap``): along the bore's axis, the part's material must fill the
    whole way from the floor to where the axis meets the other plane, and meet it inside one of that plane's own
    faces. A plane that only faces away from the floor beyond it, across a relief cut under the floor, bounds no
    thickness of it (PR #1537 delta review, P0), nor one whose faces the axis misses, running on through a boss under
    the plane (PR #1537 delta review 2, P0)."""
    gaps = [m for dimension in dimensions if (m := _floor_gap(shape, dimension, features)) is not None]
    if gaps:
        raise DrawingRefused([Finding(UNSUPPORTED, m) for m in gaps])
