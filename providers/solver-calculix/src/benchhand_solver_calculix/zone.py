# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The exclusion zone of a solve: the nodes within ``excludeMm`` of a face of a held or loaded group, whose stress is
not read (design-v8.7 §6 Static analysis: the zone keeps its size in millimetres, because a fully held face gives a
stress singularity at its edge that never converges).

A node's distance from the zone's faces is its distance from the nearest of their triangles, through each triangle's
corners: on a second-order mesh of a curved face that is within a mid-side node's offset of the face. A node at
``excludeMm`` or nearer is in the zone. The triangles are put in a grid of cubes of ``excludeMm / 2``, each in every
cube within ``excludeMm`` of its box, so a node is measured only against the triangles of its own cube, and a
triangle whose bounding sphere settles the question is not measured at all.
"""

from __future__ import annotations

import math
from collections.abc import Iterable
from dataclasses import dataclass

Vec = tuple[float, float, float]
Cell = tuple[int, int, int]


def _sub(a: Vec, b: Vec) -> Vec:
    return (a[0] - b[0], a[1] - b[1], a[2] - b[2])


def _dot(a: Vec, b: Vec) -> float:
    return a[0] * b[0] + a[1] * b[1] + a[2] * b[2]


def _cross(a: Vec, b: Vec) -> Vec:
    return (a[1] * b[2] - a[2] * b[1], a[2] * b[0] - a[0] * b[2], a[0] * b[1] - a[1] * b[0])


def _segment(p: Vec, a: Vec, b: Vec) -> float:
    """The squared distance of ``p`` from the segment ``a, b``."""
    ab, ap = _sub(b, a), _sub(p, a)
    length = _dot(ab, ab)
    t = 0.0 if length == 0 else min(1.0, max(0.0, _dot(ap, ab) / length))
    offset = _sub(ap, (ab[0] * t, ab[1] * t, ab[2] * t))
    return _dot(offset, offset)


def distance_squared(p: Vec, a: Vec, b: Vec, c: Vec) -> float:
    """The squared distance of ``p`` from the triangle ``a, b, c``: from its plane when ``p`` projects inside it, and
    from the nearest of its edges otherwise, or when it has no area."""
    normal = _cross(_sub(b, a), _sub(c, a))
    squared = _dot(normal, normal)
    if squared > 0:
        height = _dot(_sub(p, a), normal) / squared
        foot = (p[0] - normal[0] * height, p[1] - normal[1] * height, p[2] - normal[2] * height)
        sides = ((a, b), (b, c), (c, a))
        if all(_dot(_cross(_sub(q, o), _sub(foot, o)), normal) >= 0 for o, q in sides):
            return height * height * squared
    return min(_segment(p, a, b), _segment(p, b, c), _segment(p, c, a))


@dataclass(frozen=True)
class _Triangle:
    corners: tuple[Vec, Vec, Vec]
    centre: Vec
    radius: float


def _triangle(corners: tuple[Vec, Vec, Vec]) -> _Triangle:
    centre = tuple(math.fsum(point[i] for point in corners) / 3 for i in range(3))
    radius = max(math.dist(centre, point) for point in corners)
    return _Triangle(corners, (centre[0], centre[1], centre[2]), radius)


class Zone:
    """The points within ``distance`` of any of ``triangles``."""

    def __init__(self, triangles: Iterable[tuple[Vec, Vec, Vec]], distance: float) -> None:
        self._distance = distance
        self._squared = distance * distance
        self._size = distance / 2
        self._cells: dict[Cell, list[_Triangle]] = {}
        for corners in triangles:
            triangle = _triangle(corners)
            low = self._cell(tuple(min(p[i] for p in corners) - distance for i in range(3)))
            high = self._cell(tuple(max(p[i] for p in corners) + distance for i in range(3)))
            for x in range(low[0], high[0] + 1):
                for y in range(low[1], high[1] + 1):
                    for z in range(low[2], high[2] + 1):
                        self._cells.setdefault((x, y, z), []).append(triangle)

    def _cell(self, point: tuple[float, ...]) -> Cell:
        return (
            math.floor(point[0] / self._size),
            math.floor(point[1] / self._size),
            math.floor(point[2] / self._size),
        )

    def holds(self, point: Vec) -> bool:
        """Whether ``point`` lies within the zone's distance of one of its triangles."""
        for triangle in self._cells.get(self._cell(point), ()):
            centre = math.dist(point, triangle.centre)
            if centre - triangle.radius > self._distance:
                continue
            if centre + triangle.radius <= self._distance:
                return True
            if distance_squared(point, *triangle.corners) <= self._squared:
                return True
        return False
