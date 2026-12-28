# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""Resolve: each ``[drawing]`` feature id to the faces of the part's STEP that hold that id's witness points in
``features.json`` (design-v8.7 §10 Part sheets, Draw; §2 Features). The spike's hand-written feature table isn't
ported: a plane feature is the plane faces its witnesses lie on, and an axis feature the cylinder face its witnesses
lie on, both measured on the STEP, never on the hook's numbers. An axis feature may hold several cylinder faces, as a
bore split by its seam holds, when they are one cylinder: one axis line and one radius, and one edge-connected set,
each face sharing a B-rep edge with another. Faces apart by any gap, even with void across it, are separate features,
so a groove splits a feature in two and refuses it, as does the web between two bores drilled from opposite ends.
It may hold plane faces too, when each is a floor square to its axis at one of its ends and
has an edge of its cylinder as its outer boundary, as a blind bore's floor does (M4.15b). A feature a ``coordinate_frame`` or a view is only ``toward`` is taken as the centre of the box round the
faces its witnesses lie on, whatever they are (``resolve_centres``). ``resolve_whole_axes`` finds the axis features
whose cylinder faces each go once round the axis, for the diameters ``general`` adds, and leaves out any other id.

Every witness must hold on its own: its point lies on exactly one face of the STEP whose surface is the patch's
support type and whose outward normal there is the patch's normal. One witness that doesn't, beside others that do,
refuses the whole feature, so a stale witness never hides behind a current one. An id that ``features.json`` lacks,
or with a witness that matches no face, is refused with ``drawing.feature_unknown``; a witness on a surface other than
a plane or a cylinder, or faces that aren't one plane, one cylinder, or one cylinder with its floors, with ``drawing.unsupported``."""

from __future__ import annotations

import math
from collections.abc import Mapping, Sequence
from typing import Any

import build123d as bd
from OCP.BRepTools import BRepTools

from benchhand_kernel.drawing.findings import FEATURE_UNKNOWN, UNSUPPORTED, DrawingRefused, Finding
from benchhand_kernel.drawing.resolved import AxisFeature, Feature, PlaneFeature, Vector

WITNESS_MM = 1e-5
"""How far a witness point may be from the face it names, in the STEP this operation reads: the features writer
checked it at 1e-6 mm on the same file's read-back."""


class _Unresolved(Exception):
    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code


def _vector(v: bd.Vector) -> Vector:
    return (round(v.X, 9) + 0.0, round(v.Y, 9) + 0.0, round(v.Z, 9) + 0.0)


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


def _faces(name: str, faces: list[bd.Face], patches: Sequence[Mapping[str, Any]]) -> list[bd.Face]:
    """The face each patch names, each once, in the shape's face order. ``_Unresolved`` names the first patch that
    matches no face, or more than one."""
    held: set[int] = set()
    for index, patch in enumerate(patches):
        support = patch["support_type"]
        kind = SUPPORTS.get(support)
        if kind is None:
            raise _Unresolved(
                UNSUPPORTED,
                f"feature {name}: patch {index} is on a {support}; the sheet draws planes and cylinders",
            )
        point, normal = bd.Vector(*patch["point_mm"]), bd.Vector(*patch["normal"])
        on = [number for number, face in enumerate(faces) if _matches(face, kind, point, normal)]
        if len(on) != 1:
            found = "no" if not on else f"{len(on)}"
            message = (
                f"feature {name}: patch {index} matches {found} {support} face of the part's STEP at its witness "
                "point with its normal"
            )
            raise _Unresolved(FEATURE_UNKNOWN, message)
        held.add(on[0])
    return [faces[number] for number in sorted(held)]


def _plane(name: str, faces: list[bd.Face]) -> PlaneFeature:
    normals = {_vector(face.normal_at()) for face in faces}
    if len(normals) != 1:
        raise _Unresolved(UNSUPPORTED, f"feature {name}: its faces don't share one outward normal")
    normal = normals.pop()
    offsets = {round(face.center().dot(bd.Vector(*normal)), 6) for face in faces}
    if len(offsets) != 1:
        raise _Unresolved(UNSUPPORTED, f"feature {name}: its faces don't lie in one plane")
    offset = offsets.pop()
    corners = sorted({_vector(v.center()) for face in faces for v in face.vertices()})
    point = (normal[0] * offset + 0.0, normal[1] * offset + 0.0, normal[2] * offset + 0.0)
    return PlaneFeature(name, normal, point, tuple(corners), _centre(faces))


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


AXIS_MM = 1e-6
"""How far apart two cylinder faces' axis lines, radii or a floor and an axis end may be and still be one feature."""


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


def _joined(name: str, cylinders: list[bd.Face]) -> None:
    """``_Unresolved`` unless the cylinder faces are one edge-connected set: each shares a B-rep edge with another
    of the set, as the halves of a seam-split cylinder do. Faces apart by any gap along the axis, even with void
    across it, are two features that share an axis and a radius, as the two bores drilled from opposite ends are."""
    edges = [[edge for edge in face.edges()] for face in cylinders]
    reached, queue = {0}, [0]
    while queue:
        here = queue.pop()
        for other in range(len(cylinders)):
            if other not in reached and any(a.is_same(b) for a in edges[here] for b in edges[other]):
                reached.add(other)
                queue.append(other)
    if len(reached) != len(cylinders):
        raise _Unresolved(
            UNSUPPORTED,
            f"feature {name}: its {len(cylinders)} cylinder faces are not one edge-connected surface, so they are "
            "no one bore or shaft",
        )


def _axis(name: str, faces: list[bd.Face]) -> AxisFeature:
    cylinders = [face for face in faces if face.geom_type == bd.GeomType.CYLINDER]
    origin, direction, radius = _one_cylinder(name, cylinders)
    _joined(name, cylinders)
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
    return AxisFeature(name, start, _vector(direction), round(radius, 9), (start, end))


def _feature(faces: list[bd.Face], name: str, entry: Mapping[str, Any] | None) -> Feature:
    if entry is None:
        raise _Unresolved(FEATURE_UNKNOWN, f"feature {name}: features.json names no such feature of the part")
    return _of_faces(name, _faces(name, faces, entry["locator"]["patches"]))


def _of_faces(name: str, held: list[bd.Face]) -> Feature:
    kinds = {face.geom_type for face in held}
    if kinds == {bd.GeomType.PLANE}:
        return _plane(name, held)
    return _axis(name, held)  # cylinder faces, and any plane faces are its floors


TURN_RAD = 1e-9
"""How near a cylinder face's angular range must come to a full turn for the face to go once round its axis."""


def _full_turn(face: bd.Face) -> bool:
    """Whether the cylinder face goes once round its axis: its angular parameter spans a full turn. A round's arc, half
    a bore split along its seam or a bend's sector spans less."""
    low, high, _, _ = BRepTools.UVBounds_s(face.wrapped)
    return abs((high - low) - 2 * math.pi) <= TURN_RAD


def _whole_axis(faces: list[bd.Face], name: str, entry: Mapping[str, Any] | None) -> AxisFeature | None:
    if entry is None:
        return None
    try:
        held = _faces(name, faces, entry["locator"]["patches"])
        feature = _of_faces(name, held)
    except _Unresolved:
        return None
    cylinders = [face for face in held if face.geom_type == bd.GeomType.CYLINDER]
    if not isinstance(feature, AxisFeature) or not all(_full_turn(face) for face in cylinders):
        return None
    return feature


def resolve_whole_axes(shape: bd.Shape, features: Mapping[str, Any], ids: set[str]) -> dict[str, AxisFeature]:
    """Each id in ``ids`` that resolves, as ``resolve_features`` resolves it, to a whole bore or shaft: an axis
    feature each of whose cylinder faces goes once round the axis. An id that doesn't resolve, or resolves to a plane
    or to a cylinder face of less than a full turn, is left out, never refused: the caller keeps its own refusal
    of it."""
    faces = list(shape.faces()) if ids else []
    found = {name: _whole_axis(faces, name, features.get(name)) for name in sorted(ids)}
    return {name: feature for name, feature in found.items() if feature is not None}


def _centred(faces: list[bd.Face], name: str, entry: Mapping[str, Any] | None) -> Vector:
    if entry is None:
        raise _Unresolved(FEATURE_UNKNOWN, f"feature {name}: features.json names no such feature of the part")
    return _centre(_faces(name, faces, entry["locator"]["patches"]))


def resolve_centres(shape: bd.Shape, features: Mapping[str, Any], ids: set[str]) -> dict[str, Vector]:
    """The centre of the box round the faces each id in ``ids`` holds, as ``resolve_features`` finds the faces.
    ``DrawingRefused`` lists every id that can't be."""
    centres: dict[str, Vector] = {}
    findings: list[Finding] = []
    faces = list(shape.faces()) if ids else []
    for name in sorted(ids):
        try:
            centres[name] = _centred(faces, name, features.get(name))
        except _Unresolved as failure:
            findings.append(Finding(failure.code, str(failure)))
    if findings:
        raise DrawingRefused(findings)
    return centres


def resolve_features(shape: bd.Shape, features: Mapping[str, Any], ids: set[str]) -> dict[str, Feature]:
    """Each id in ``ids`` resolved on ``shape`` through ``features``, the part's entry of ``features.json`` by
    feature id. ``DrawingRefused`` lists every id that can't be."""
    resolved: dict[str, Feature] = {}
    findings: list[Finding] = []
    faces = list(shape.faces())
    for name in sorted(ids):
        try:
            resolved[name] = _feature(faces, name, features.get(name))
        except _Unresolved as failure:
            findings.append(Finding(failure.code, str(failure)))
    if findings:
        raise DrawingRefused(findings)
    return resolved
