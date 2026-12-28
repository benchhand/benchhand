# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""Resolve: each ``[drawing]`` feature id to the faces of the part's STEP that hold that id's witness points in
``features.json`` (design-v8.7 §10 Part sheets, Draw; §2 Features). The spike's hand-written feature table isn't
ported: a plane feature is the plane faces its witnesses lie on, and an axis feature the cylinder face its witnesses
lie on, both measured on the STEP, never on the hook's numbers. An axis feature may hold several cylinder faces, as a
bore split by its seam or by a counterbore holds, when they are one cylinder: one axis line and one radius, with no
material across a gap between them along the axis (a groove may split it; the web between two bores drilled from
opposite ends may not). It may hold plane faces too, when each is a floor square to its axis at one of its ends and
bounded by an edge of its cylinder, as a blind bore's floor is
(M4.15b). A feature a ``coordinate_frame`` or a view is only ``toward`` is taken as the centre of the box round the
faces its witnesses lie on, whatever they are (``resolve_centres``).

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
from OCP.BRepClass3d import BRepClass3d_SolidClassifier
from OCP.BRepTools import BRepTools
from OCP.gp import gp_Pnt
from OCP.TopAbs import TopAbs_OUT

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
    """``_Unresolved`` unless each plane face is a floor: square to the axis, at one of its ends, and bounded by an
    edge of one of the cylinder faces, so it caps the cylinder rather than lying anywhere at that height."""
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
        if not any(edge.is_same(wall) for edge in face.edges() for wall in walls):
            raise _Unresolved(
                UNSUPPORTED,
                f"feature {name}: a plane face at the end of its axis shares no edge with its cylinder, so it "
                "caps no bore of the feature",
            )


GAP_ANGLES = 16
"""The points round the cylinder at each of ``GAP_STEPS`` places across a gap between two of its faces that must all
lie outside the part for the faces to be one bore or shaft, split by a groove."""
GAP_STEPS = (0.25, 0.5, 0.75)


def _span(name: str, face: bd.Face, origin: bd.Vector, direction: bd.Vector) -> tuple[float, float]:
    """How far along the axis the cylinder face runs, from ``origin``: a cylinder's v parameter runs along its own
    axis, so its bounds are the face's own extent, which its vertices alone may not reach."""
    axis = face.axis_of_rotation
    if axis is None:
        raise _Unresolved(UNSUPPORTED, f"feature {name}: the cylinder has no axis")
    _, _, low, high = BRepTools.UVBounds_s(face.wrapped)
    base, sense = (axis.position - origin).dot(direction), axis.direction.dot(direction)
    first, second = sorted((base + sense * low, base + sense * high))
    return first, second


def _open(shape: bd.Shape, ring: tuple[bd.Vector, bd.Vector, float], gap: tuple[float, float]) -> bool:
    """Whether the cylinder's surface across ``gap`` lies outside the part all round: a groove, not material."""
    origin, direction, radius = ring
    across = bd.Vector(1, 0, 0) if abs(direction.X) < 0.9 else bd.Vector(0, 1, 0)
    u = direction.cross(across).normalized()
    w = direction.cross(u)
    classifier = BRepClass3d_SolidClassifier(shape.wrapped)
    for step in GAP_STEPS:
        at = origin + direction * (gap[0] + (gap[1] - gap[0]) * step)
        for index in range(GAP_ANGLES):
            angle = 2 * math.pi * index / GAP_ANGLES
            point = at + u * (radius * math.cos(angle)) + w * (radius * math.sin(angle))
            classifier.Perform(gp_Pnt(point.X, point.Y, point.Z), WITNESS_MM)
            if classifier.State() != TopAbs_OUT:
                return False
    return True


def _joined(
    name: str, shape: bd.Shape, cylinders: list[bd.Face], ring: tuple[bd.Vector, bd.Vector, float]
) -> None:
    """``_Unresolved`` when material lies across a gap between the cylinder faces along the axis, as the web
    between two bores drilled from opposite ends does: they are two features that share an axis and a radius."""
    spans = sorted(_span(name, face, ring[0], ring[1]) for face in cylinders)
    reach = spans[0][1]
    for low, high in spans[1:]:
        if low - reach > AXIS_MM and not _open(shape, ring, (reach, low)):
            raise _Unresolved(
                UNSUPPORTED,
                f"feature {name}: the part's material lies between its cylinder faces along the axis, so they are "
                "no one bore or shaft",
            )
        reach = max(reach, high)


def _axis(name: str, shape: bd.Shape, faces: list[bd.Face]) -> AxisFeature:
    cylinders = [face for face in faces if face.geom_type == bd.GeomType.CYLINDER]
    origin, direction, radius = _one_cylinder(name, cylinders)
    _joined(name, shape, cylinders, (origin, direction, radius))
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


def _feature(shape: bd.Shape, faces: list[bd.Face], name: str, entry: Mapping[str, Any] | None) -> Feature:
    if entry is None:
        raise _Unresolved(FEATURE_UNKNOWN, f"feature {name}: features.json names no such feature of the part")
    held = _faces(name, faces, entry["locator"]["patches"])
    kinds = {face.geom_type for face in held}
    if kinds == {bd.GeomType.PLANE}:
        return _plane(name, held)
    return _axis(name, shape, held)  # cylinder faces, and any plane faces are its floors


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
            resolved[name] = _feature(shape, faces, name, features.get(name))
        except _Unresolved as failure:
            findings.append(Finding(failure.code, str(failure)))
    if findings:
        raise DrawingRefused(findings)
    return resolved
