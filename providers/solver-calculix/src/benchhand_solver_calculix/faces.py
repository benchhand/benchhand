# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""Feature ids to faces: a part's ``features.json`` resolved against the surfaces of its STEP (design-v8.7 §6 Static
analysis, §2 Features; M3.15).

``features.json`` names each feature's faces by a witness point on each, with the face's normal there
(``store/features``). The kernel wrote it beside the part's STEP and checked that each witness lies on exactly one
face of that STEP. gmsh numbers the STEP's faces as its surfaces, so a feature's surfaces are found on gmsh's own
surface mesh of the STEP: for each witness, the surface with a triangle nearest the point among those within
``tolerance`` of it whose normal is within 45 degrees of the witness's normal, either way round, since gmsh doesn't
orient a surface's triangles outward. A curved face's triangles lie off the face by up to the chord's sagitta, and
the tolerance, a quarter of the element size, holds that for any radius over the element size. The normal keeps a
witness by an edge off the face across it.

A witness no surface holds, or two surfaces hold equally, resolves nothing, and the feature is unknown: a
``features.json`` of another STEP, or a feature the request names that the part doesn't have, gives
``fea.feature_unknown`` and never a group on the wrong faces.
"""

from __future__ import annotations

import json
import math
import os
import stat
from dataclasses import dataclass
from typing import Any

from benchhand_contracts import violations

from benchhand_solver_calculix.msh import TRIANGLES, Msh

FEATURES_SCHEMA = "https://benchhand.dev/contracts/store/features.schema.json"
MAX_FEATURES_BYTES = 16 * 1024**2
"""The largest ``features.json`` the provider reads: one part holds at most 1,024 features of 4,096 patches."""
NORMAL_COS = math.cos(math.radians(45))
TOLERANCE_SHARE = 0.25
"""The tolerance as a share of the element size."""
TIE = 1e-9
"""Two surfaces within this many mm of one another's distance from a witness hold it equally."""

type Vec = tuple[float, float, float]


class FeaturesError(ValueError):
    """The ``features.json`` can't be read or breaks its contract: the message says why."""


@dataclass(frozen=True)
class Patch:
    point: Vec
    normal: Vec


@dataclass(frozen=True)
class Surface:
    """One gmsh surface: its triangles' corners, and their bounding box."""

    triangles: tuple[tuple[Vec, Vec, Vec], ...]
    low: Vec
    high: Vec


def read_features(path: str) -> dict[str, tuple[Patch, ...]]:
    """The patches of each feature of the one part ``path`` holds. Raises :class:`FeaturesError`."""
    document = _decoded(_read(path))
    found = violations(FEATURES_SCHEMA, document)
    if found:
        first = found[0]
        raise FeaturesError(
            f"the features file breaks FeaturesDocument at {first.pointer or '/'}: {first.message}"
        )
    parts = document["parts"]
    if len(parts) != 1:
        raise FeaturesError(
            f"the features file holds {len(parts)} parts, and a mesh request takes one part's"
        )
    [part] = parts.values()
    return {
        name: tuple(
            Patch(tuple(patch["point_mm"]), tuple(patch["normal"])) for patch in feature["locator"]["patches"]
        )
        for name, feature in part["features"].items()
    }


def _read(path: str) -> bytes:
    """The bytes of a regular file of at most ``MAX_FEATURES_BYTES``, opened without waiting on a FIFO."""
    try:
        handle = os.open(path, os.O_RDONLY | os.O_NONBLOCK | os.O_NOCTTY)
    except OSError as error:
        raise FeaturesError(f"the features file can't be opened: {error.strerror}") from None
    with os.fdopen(handle, "rb") as stream:
        if not stat.S_ISREG(os.fstat(handle).st_mode):
            raise FeaturesError("the features file is not a regular file")
        body = stream.read(MAX_FEATURES_BYTES + 1)
    if len(body) > MAX_FEATURES_BYTES:
        raise FeaturesError(f"the features file is over the limit of {MAX_FEATURES_BYTES} bytes")
    return body


def _decoded(body: bytes) -> Any:
    try:
        return json.loads(body)
    except (UnicodeDecodeError, ValueError, RecursionError):
        raise FeaturesError("the features file is not JSON") from None


def surfaces(mesh: Msh) -> dict[int, Surface]:
    """The triangles of each surface of a surface mesh, by gmsh's surface tag."""
    corners: dict[int, list[tuple[Vec, Vec, Vec]]] = {}
    for block in mesh.of_dim(2):
        if block.kind in TRIANGLES:
            corners.setdefault(block.entity, []).extend(
                (mesh.nodes[row[1]], mesh.nodes[row[2]], mesh.nodes[row[3]]) for row in block.rows
            )
    return {tag: _surface(triangles) for tag, triangles in corners.items() if triangles}


def _surface(triangles: list[tuple[Vec, Vec, Vec]]) -> Surface:
    points = [point for triangle in triangles for point in triangle]
    low = (min(p[0] for p in points), min(p[1] for p in points), min(p[2] for p in points))
    high = (max(p[0] for p in points), max(p[1] for p in points), max(p[2] for p in points))
    return Surface(tuple(triangles), low, high)


def resolve(patches: tuple[Patch, ...], faces: dict[int, Surface], size_mm: float) -> frozenset[int] | None:
    """The surface tags that hold the witnesses of ``patches``, or None when one witness resolves to no surface or
    to two."""
    tolerance = TOLERANCE_SHARE * size_mm
    tags: set[int] = set()
    for patch in patches:
        tag = _holder(patch, faces, tolerance)
        if tag is None:
            return None
        tags.add(tag)
    return frozenset(tags)


def _holder(patch: Patch, faces: dict[int, Surface], tolerance: float) -> int | None:
    near = sorted(
        (distance, tag)
        for tag, surface in faces.items()
        if _within_box(patch.point, surface, tolerance)
        and (distance := _distance(patch, surface, tolerance)) is not None
    )
    if not near or (len(near) > 1 and near[1][0] - near[0][0] <= TIE):
        return None
    return near[0][1]


def _within_box(point: Vec, surface: Surface, tolerance: float) -> bool:
    return all(surface.low[i] - tolerance <= point[i] <= surface.high[i] + tolerance for i in range(3))


def _distance(patch: Patch, surface: Surface, tolerance: float) -> float | None:
    """The distance from the witness to the nearest triangle of ``surface`` that lies within ``tolerance`` and
    faces the witness's normal, or None."""
    best: float | None = None
    for triangle in surface.triangles:
        normal = _unit_normal(triangle)
        if normal is None or abs(_dot(normal, patch.normal)) < NORMAL_COS:
            continue
        distance = math.dist(patch.point, _closest(patch.point, triangle))
        if distance <= tolerance and (best is None or distance < best):
            best = distance
    return best


def _sub(a: Vec, b: Vec) -> Vec:
    return a[0] - b[0], a[1] - b[1], a[2] - b[2]


def _dot(a: Vec, b: Vec) -> float:
    return a[0] * b[0] + a[1] * b[1] + a[2] * b[2]


def _cross(a: Vec, b: Vec) -> Vec:
    return a[1] * b[2] - a[2] * b[1], a[2] * b[0] - a[0] * b[2], a[0] * b[1] - a[1] * b[0]


def _unit_normal(triangle: tuple[Vec, Vec, Vec]) -> Vec | None:
    a, b, c = triangle
    normal = _cross(_sub(b, a), _sub(c, a))
    length = math.sqrt(_dot(normal, normal))
    return None if length == 0 else (normal[0] / length, normal[1] / length, normal[2] / length)


def _along(a: Vec, ab: Vec, t: float) -> Vec:
    return a[0] + t * ab[0], a[1] + t * ab[1], a[2] + t * ab[2]


def _closest(p: Vec, triangle: tuple[Vec, Vec, Vec]) -> Vec:
    """The point of ``triangle`` nearest ``p`` (Ericson, Real-Time Collision Detection, 5.1.5)."""
    a, b, c = triangle
    ab, ac, ap = _sub(b, a), _sub(c, a), _sub(p, a)
    d1, d2 = _dot(ab, ap), _dot(ac, ap)
    if d1 <= 0 and d2 <= 0:
        return a
    bp = _sub(p, b)
    d3, d4 = _dot(ab, bp), _dot(ac, bp)
    if d3 >= 0 and d4 <= d3:
        return b
    cp = _sub(p, c)
    d5, d6 = _dot(ab, cp), _dot(ac, cp)
    if d6 >= 0 and d5 <= d6:
        return c
    return _closest_inside(a, b, c, (d1, d2, d3, d4, d5, d6))


def _closest_inside(a: Vec, b: Vec, c: Vec, d: tuple[float, ...]) -> Vec:
    """The nearest point on an edge or inside the face, given the six dot products of :func:`_closest`."""
    d1, d2, d3, d4, d5, d6 = d
    ab, ac = _sub(b, a), _sub(c, a)
    vc = d1 * d4 - d3 * d2
    if vc <= 0 and d1 >= 0 and d3 <= 0:
        return _along(a, ab, d1 / (d1 - d3))
    vb = d5 * d2 - d1 * d6
    if vb <= 0 and d2 >= 0 and d6 <= 0:
        return _along(a, ac, d2 / (d2 - d6))
    va = d3 * d6 - d5 * d4
    if va <= 0 and (d4 - d3) >= 0 and (d5 - d6) >= 0:
        return _along(b, _sub(c, b), (d4 - d3) / ((d4 - d3) + (d5 - d6)))
    denominator = 1 / (va + vb + vc)
    v, w = vb * denominator, vc * denominator
    return (
        a[0] + ab[0] * v + ac[0] * w,
        a[1] + ab[1] * v + ac[1] * w,
        a[2] + ab[2] * v + ac[2] * w,
    )
