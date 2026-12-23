# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""Resolve: each ``[drawing]`` feature id to the faces of the part's STEP that hold that id's witness points in
``features.json`` (design-v8.7 §10 Part sheets, Draw; §2 Features). The spike's hand-written feature table isn't
ported: a plane feature is the plane faces its witnesses lie on, and an axis feature the cylinder face its witnesses
lie on, both measured on the STEP, never on the hook's numbers. An id that ``features.json`` lacks, or whose witnesses
lie on no face of the STEP, is refused with ``drawing.feature_unknown``; faces that aren't one plane or one cylinder
are refused with ``drawing.unsupported``."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from typing import Any

import build123d as bd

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


def _faces(shape: bd.Shape, points: Sequence[Sequence[float]]) -> list[bd.Face]:
    """The faces of ``shape`` that hold any of ``points``, each once, in the shape's face order."""
    found: list[bd.Face] = []
    for face in shape.faces():
        if any(face.distance_to(bd.Vector(*point)) <= WITNESS_MM for point in points):
            found.append(face)
    return found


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
    return PlaneFeature(name, normal, point, tuple(corners))


def _canonical(direction: bd.Vector) -> bd.Vector:
    """The axis direction with its first nonzero component positive, so the kernel that wrote the STEP doesn't
    choose the sense."""
    for component in (direction.X, direction.Y, direction.Z):
        if abs(component) > 1e-9:
            return direction if component > 0 else -direction
    return direction


def _axis(name: str, faces: list[bd.Face]) -> AxisFeature:
    if len(faces) != 1:
        raise _Unresolved(
            UNSUPPORTED, f"feature {name}: an axis feature holds one cylinder face, not {len(faces)}"
        )
    face = faces[0]
    axis = face.axis_of_rotation
    if axis is None or face.radius is None:
        raise _Unresolved(UNSUPPORTED, f"feature {name}: the cylinder has no axis")
    origin, direction = axis.position, _canonical(axis.direction)
    along = sorted((v.center() - origin).dot(direction) for v in face.vertices())
    if not along:
        raise _Unresolved(UNSUPPORTED, f"feature {name}: the cylinder face has no vertex to end its axis at")
    start, end = (_vector(origin + direction * t) for t in (along[0], along[-1]))
    return AxisFeature(name, start, _vector(direction), round(face.radius, 9), (start, end))


def _feature(shape: bd.Shape, name: str, entry: Mapping[str, Any] | None) -> Feature:
    if entry is None:
        raise _Unresolved(FEATURE_UNKNOWN, f"feature {name}: features.json names no such feature of the part")
    points = [patch["point_mm"] for patch in entry["locator"]["patches"]]
    faces = _faces(shape, points)
    if not faces:
        raise _Unresolved(
            FEATURE_UNKNOWN, f"feature {name}: no face of the part's STEP holds its witness points"
        )
    kinds = {face.geom_type for face in faces}
    if kinds == {bd.GeomType.PLANE}:
        return _plane(name, faces)
    if kinds == {bd.GeomType.CYLINDER}:
        return _axis(name, faces)
    held = ", ".join(sorted(kind.name.lower() for kind in kinds))
    raise _Unresolved(UNSUPPORTED, f"feature {name}: the sheet draws plane and cylinder features, not {held}")


def resolve_features(shape: bd.Shape, features: Mapping[str, Any], ids: set[str]) -> dict[str, Feature]:
    """Each id in ``ids`` resolved on ``shape`` through ``features``, the part's entry of ``features.json`` by
    feature id. ``DrawingRefused`` lists every id that can't be."""
    resolved: dict[str, Feature] = {}
    findings: list[Finding] = []
    for name in sorted(ids):
        try:
            resolved[name] = _feature(shape, name, features.get(name))
        except _Unresolved as failure:
            findings.append(Finding(failure.code, str(failure)))
    if findings:
        raise DrawingRefused(findings)
    return resolved
