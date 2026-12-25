# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The exclusion zone of a solve: the nodes within ``excludeMm`` of a face of a held or loaded group, whose stress is
not read (design-v8.7 §6 Static analysis: the zone keeps its size in millimetres, because a fully held face gives a
stress singularity at its edge that never converges).

The faces are measured by flat triangles (``deck.face_triangles``): a linear face itself, and a second-order face as
triangles through points of its own curved surface, its six nodes among them, each with a bound on how far any of
its points lies from that surface (``deck.chord_bound``). A node is in the zone when it lies within ``excludeMm`` of
a triangle's corner, a point of the surface, or within ``excludeMm`` less the triangle's bound of the triangle
itself. Either way the surface is within ``excludeMm`` of the node, so a node the surface puts outside the zone is
always kept: the zone can be smaller than the true one, by at most twice the bound, never larger. Every node of a
face is in its zone, and a flat face's triangles have no bound to take off. A node at the distance or nearer is in
the zone. The triangles are kept in a bounding-box tree, each box grown by ``excludeMm``, whose size depends only on
the number of triangles: a node is measured only against the triangles of the leaves whose boxes hold it, and a
triangle whose bounding sphere settles the question is not measured at all.

The peak's clearance (:meth:`Zone.clearance`) is the other side of the same bound: the least distance from a point
to a triangle less that triangle's bound, so the true distance to the surface is never smaller. The core reads it
to tell a stress peak at the zone's edge from one inside the part (design-v8.7 §6, C-06).

A zone made ``outer`` takes the bound the other way, for a band that must never be smaller than the true one: a node
is in it when it lies within the distance plus a triangle's bound of that triangle, so every node the surface puts
within the distance is in it. The solve's band round each group's faces is such a zone (``solving``).
"""

from __future__ import annotations

import math
from collections.abc import Iterable
from dataclasses import dataclass

Vec = tuple[float, float, float]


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


@dataclass(frozen=True, slots=True)
class _Triangle:
    corners: tuple[Vec, Vec, Vec]
    bound: float
    centre: Vec
    radius: float


def _triangle(corners: tuple[Vec, Vec, Vec], bound: float) -> _Triangle:
    centre = tuple(math.fsum(point[i] for point in corners) / 3 for i in range(3))
    radius = max(math.dist(centre, point) for point in corners)
    return _Triangle(corners, bound, (centre[0], centre[1], centre[2]), radius)


LEAF = 8
"""The most triangles a leaf of the tree holds."""


@dataclass(frozen=True, slots=True)
class _Box:
    """A node of the tree: the box, grown by the zone's distance, of the triangles beneath it, and either the
    triangles of a leaf or two smaller boxes."""

    low: Vec
    high: Vec
    triangles: tuple[_Triangle, ...]
    children: tuple[_Box, ...]

    def holds(self, point: Vec) -> bool:
        return all(self.low[i] <= point[i] <= self.high[i] for i in range(3))


def _tree(triangles: list[_Triangle], distance: float) -> _Box:
    corners = [corner for triangle in triangles for corner in triangle.corners]
    low = (
        min(p[0] for p in corners) - distance,
        min(p[1] for p in corners) - distance,
        min(p[2] for p in corners) - distance,
    )
    high = (
        max(p[0] for p in corners) + distance,
        max(p[1] for p in corners) + distance,
        max(p[2] for p in corners) + distance,
    )
    if len(triangles) <= LEAF:
        return _Box(low, high, tuple(triangles), ())
    axis = max(range(3), key=lambda i: high[i] - low[i])
    ordered = sorted(triangles, key=lambda triangle: triangle.centre[axis])
    half = len(ordered) // 2
    return _Box(low, high, (), (_tree(ordered[:half], distance), _tree(ordered[half:], distance)))


class Zone:
    """The points within ``distance`` of a corner of any of ``triangles``, each given with its bound, or within
    ``distance`` less that bound of the triangle itself; when ``outer``, within ``distance`` plus that bound."""

    def __init__(
        self, triangles: Iterable[tuple[tuple[Vec, Vec, Vec], float]], distance: float, *, outer: bool = False
    ) -> None:
        self._distance = distance
        self._sign = 1.0 if outer else -1.0
        found = [_triangle(corners, bound) for corners, bound in triangles]
        widest = max((each.bound for each in found), default=0.0) if outer else 0.0
        self._root = _tree(found, distance + widest) if found else None

    def _near(self, point: Vec, triangle: _Triangle) -> bool:
        centre = math.dist(point, triangle.centre)
        reach = self._distance + self._sign * triangle.bound
        if centre - triangle.radius > max(reach, self._distance):
            return False
        if any(math.dist(point, corner) <= self._distance for corner in triangle.corners):
            return True
        if reach < 0:
            return False
        if centre + triangle.radius <= reach:
            return True
        return distance_squared(point, *triangle.corners) <= reach * reach

    def clearance(self, point: Vec) -> float:
        """A lower bound on the distance of ``point`` from the surface the triangles measure: the least distance
        to a triangle less its bound, and never below 0. Each triangle lies within its bound of the surface, so the
        surface is never nearer than this. It measures every triangle, so it is for a few points, such as a peak."""
        stack = [self._root] if self._root is not None else []
        found = math.inf
        while stack:
            box = stack.pop()
            stack.extend(box.children)
            for triangle in box.triangles:
                found = min(found, math.sqrt(distance_squared(point, *triangle.corners)) - triangle.bound)
        return max(0.0, found) if math.isfinite(found) else 0.0

    def holds(self, point: Vec) -> bool:
        """Whether ``point`` lies within the zone's distance of one of its triangles."""
        stack = [self._root] if self._root is not None else []
        while stack:
            box = stack.pop()
            if not box.holds(point):
                continue
            if any(self._near(point, triangle) for triangle in box.triangles):
                return True
            stack.extend(box.children)
        return False
