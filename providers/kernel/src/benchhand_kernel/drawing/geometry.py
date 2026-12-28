# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""Sheet geometry in millimetres, origin at the sheet's top-left corner, y down (Typst's convention)."""

from __future__ import annotations

import math
from dataclasses import dataclass

EPSILON_MM = 0.05  # a box shrinks by this before an overlap test, so touching is not overlapping


@dataclass(frozen=True)
class Point:
    x: float
    y: float

    def __add__(self, other: Point) -> Point:
        return Point(self.x + other.x, self.y + other.y)

    def __sub__(self, other: Point) -> Point:
        return Point(self.x - other.x, self.y - other.y)

    def scaled(self, factor: float) -> Point:
        return Point(self.x * factor, self.y * factor)

    def length(self) -> float:
        return math.hypot(self.x, self.y)

    def unit(self) -> Point:
        size = self.length()
        return Point(self.x / size, self.y / size)


@dataclass(frozen=True)
class Segment:
    a: Point
    b: Point

    def length(self) -> float:
        return (self.b - self.a).length()


@dataclass(frozen=True)
class Box:
    x0: float
    y0: float
    x1: float
    y1: float

    @staticmethod
    def around(points: list[Point]) -> Box:
        return Box(
            min(p.x for p in points),
            min(p.y for p in points),
            max(p.x for p in points),
            max(p.y for p in points),
        )

    def shrunk(self, by: float = EPSILON_MM) -> Box:
        return Box(self.x0 + by, self.y0 + by, self.x1 - by, self.y1 - by)

    def grown(self, by: float) -> Box:
        return self.shrunk(-by)

    def union(self, other: Box) -> Box:
        return Box(
            min(self.x0, other.x0), min(self.y0, other.y0), max(self.x1, other.x1), max(self.y1, other.y1)
        )

    def overlaps(self, other: Box) -> bool:
        return self.x0 < other.x1 and other.x0 < self.x1 and self.y0 < other.y1 and other.y0 < self.y1

    def contains(self, other: Box) -> bool:
        return self.x0 <= other.x0 and self.y0 <= other.y0 and other.x1 <= self.x1 and other.y1 <= self.y1

    @property
    def width(self) -> float:
        return self.x1 - self.x0

    @property
    def height(self) -> float:
        return self.y1 - self.y0


def segment_hits_box(segment: Segment, box: Box) -> bool:
    """Whether any part of the segment lies inside the box (Liang-Barsky clipping)."""
    dx, dy = segment.b.x - segment.a.x, segment.b.y - segment.a.y
    low, high = 0.0, 1.0
    for p, q in (
        (-dx, segment.a.x - box.x0),
        (dx, box.x1 - segment.a.x),
        (-dy, segment.a.y - box.y0),
        (dy, box.y1 - segment.a.y),
    ):
        if p == 0:
            if q < 0:
                return False
            continue
        t = q / p
        if p < 0:
            low = max(low, t)
        else:
            high = min(high, t)
        if low > high:
            return False
    return True


def distance_to_box(point: Point, box: Box) -> float:
    return math.hypot(
        max(box.x0 - point.x, 0.0, point.x - box.x1), max(box.y0 - point.y, 0.0, point.y - box.y1)
    )


def segment_box_distance(segment: Segment, box: Box) -> float:
    """The least distance between the segment and the box; 0 when they meet."""
    if segment_hits_box(segment, box):
        return 0.0
    corners = [Point(box.x0, box.y0), Point(box.x1, box.y0), Point(box.x0, box.y1), Point(box.x1, box.y1)]
    return min(
        distance_to_box(segment.a, box),
        distance_to_box(segment.b, box),
        *(distance_to_segment(c, segment) for c in corners),
    )


def distance_to_segment(point: Point, segment: Segment) -> float:
    along = segment.b - segment.a
    size = along.x * along.x + along.y * along.y
    if size == 0:
        return (point - segment.a).length()
    t = max(0.0, min(1.0, ((point.x - segment.a.x) * along.x + (point.y - segment.a.y) * along.y) / size))
    return (point - (segment.a + along.scaled(t))).length()


def collinear_overlap(first: Segment, second: Segment, tolerance: float = 0.01) -> float:
    """The length over which two segments lie on one another; 0 when they are not on one line."""
    if second.length() == 0 or first.length() == 0:
        return 0.0
    if distance_to_line(first.a, second) > tolerance or distance_to_line(first.b, second) > tolerance:
        return 0.0
    direction = (second.b - second.a).unit()

    def along(p: Point) -> float:
        return (p.x - second.a.x) * direction.x + (p.y - second.a.y) * direction.y

    low = max(min(along(first.a), along(first.b)), 0.0)
    high = min(max(along(first.a), along(first.b)), second.length())
    return max(0.0, high - low)


def leader_direction(angle_deg: float) -> Point:
    """The sheet direction of a leader at ``angle_deg``, anticlockwise from the sheet's +x: from the circle's centre
    through its tip."""
    angle = math.radians(angle_deg)
    return Point(math.cos(angle), -math.sin(angle))


def distance_to_line(point: Point, segment: Segment) -> float:
    along = segment.b - segment.a
    return abs(along.x * (point.y - segment.a.y) - along.y * (point.x - segment.a.x)) / along.length()


def segments_cross(first: Segment, second: Segment, trim: float = EPSILON_MM) -> bool:
    """Whether two segments meet, with `first` trimmed by `trim` at each end, so a touching end is no crossing."""
    if first.length() <= 2 * trim:
        return False
    u = (first.b - first.a).unit()
    trimmed = Segment(first.a + u.scaled(trim), first.b - u.scaled(trim))

    def side(p: Point, q: Point, r: Point) -> float:
        return (q.x - p.x) * (r.y - p.y) - (q.y - p.y) * (r.x - p.x)

    d1, d2 = side(second.a, second.b, trimmed.a), side(second.a, second.b, trimmed.b)
    d3, d4 = side(trimmed.a, trimmed.b, second.a), side(trimmed.a, trimmed.b, second.b)
    if d1 * d2 < 0 and d3 * d4 < 0:
        return True
    ends = [(second.a, trimmed), (second.b, trimmed), (trimmed.a, second), (trimmed.b, second)]
    return any(distance_to_segment(p, s) < 1e-9 for p, s in ends)
