# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The lining of a section's cut faces, kernel-free (design-v8.7 §10 Part sheets, Section views [O24]; the rules are
those of the prototype's section fill, ``reference/skills/cad-drawings/tests/test_section_hatch.py``).

A cut face is a tuple of loops of sheet points, its outer loop first and the loops of its own holes after it. One
lining serves every face of a part in a view:

- the lines run at 45° to the main outline of the largest cut face: the direction of the longest straight edge of its
  outer loop, taken in the range of -45° to 45°, plus 45°, or the sheet's axes when no edge is a fraction of the loop
  (a circle sampled in many short edges has none). Angles read counter-clockwise on the sheet as printed, with y up;
- the spacing is a third of the part's typical width, at least 0.7 mm and at most 3 mm, where the typical width is
  twice the faces' area over the length of all their loops;
- a part whose typical width leaves fewer than 3 lines of the least spacing across it, under 2.1 mm, is solid;
- the lines stop at each face's outline and at its holes: a line never runs over a hole.

The lines of one part lie on one lattice, which ``anchor`` fixes. A solid fill is the face cut into trapezoids by
vertical lines through its vertices, each a filled polygon of at most 4 points, so a face with holes is filled
exactly."""

from __future__ import annotations

import math
from collections.abc import Sequence

from benchhand_kernel.drawing.geometry import Point, Segment

Loop = tuple[Point, ...]
Face = tuple[Loop, ...]

MIN_SPACING_MM, MAX_SPACING_MM, MIN_LINES = 0.7, 3.0, 3
THIN_WIDTH_MM = MIN_LINES * MIN_SPACING_MM  # a typical width under this is solid
MIN_SEGMENT_MM = 0.1  # a line shorter than this on a face is a sliver at a corner and isn't painted
MAIN_OUTLINE_SHARE = 0.05  # an outline edge must be this share of its loop to be the face's main outline
ZERO = 1e-9


def loop_area(loop: Sequence[Point]) -> float:
    """The area a loop encloses, unsigned."""
    twice = sum(a.x * b.y - b.x * a.y for a, b in zip(loop, (*loop[1:], loop[0]), strict=True))
    return abs(twice) / 2


def loop_length(loop: Sequence[Point]) -> float:
    return sum((b - a).length() for a, b in zip(loop, (*loop[1:], loop[0]), strict=True))


def face_area(face: Face) -> float:
    """The outer loop's area less the holes'."""
    return loop_area(face[0]) - sum(loop_area(hole) for hole in face[1:])


def typical_width(faces: Sequence[Face]) -> float:
    """Twice the faces' area over the length of every loop: a face's mean thickness. 0 for no faces."""
    length = sum(loop_length(loop) for face in faces for loop in face)
    return 2 * sum(face_area(face) for face in faces) / length if length > 0 else 0.0


def spacing_for(width: float) -> float:
    """A third of the typical width, within 0.7 and 3 mm."""
    return min(MAX_SPACING_MM, max(MIN_SPACING_MM, width / MIN_LINES))


def is_thin(width: float) -> bool:
    """Whether a part this wide is filled solid, not lined."""
    return width < THIN_WIDTH_MM - ZERO


def main_outline_deg(face: Face) -> float:
    """The direction of the longest edge of the outer loop in (-45, 45], counter-clockwise with y up; 0 when no edge
    is a twentieth of the loop."""
    outer = face[0]
    edges = list(zip(outer, (*outer[1:], outer[0]), strict=True))
    a, b = max(edges, key=lambda e: (e[1] - e[0]).length())
    if (b - a).length() < MAIN_OUTLINE_SHARE * loop_length(outer):
        return 0.0
    turn = math.degrees(math.atan2(-(b.y - a.y), b.x - a.x))
    return (turn + 45.0) % 90.0 - 45.0


def lining_angle_deg(faces: Sequence[Face]) -> float:
    """45° to the main outline of the largest face, in [0, 90)."""
    largest = max(faces, key=face_area)
    return (main_outline_deg(largest) + 45.0) % 90.0


def _directions(angle_deg: float) -> tuple[Point, Point]:
    """The unit direction of a line at ``angle_deg`` (y down, so counter-clockwise reads up) and its unit normal."""
    a = math.radians(angle_deg)
    return Point(math.cos(a), -math.sin(a)), Point(math.sin(a), math.cos(a))


def _dot(a: Point, b: Point) -> float:
    return a.x * b.x + a.y * b.y


def _edges(face: Face) -> list[tuple[Point, Point]]:
    return [pair for loop in face for pair in zip(loop, (*loop[1:], loop[0]), strict=True)]


def _stripe(face_edges: Sequence[tuple[Point, Point]], level: float, d: Point, n: Point) -> list[Segment]:
    """The pieces of the line ``p . n = level`` inside the face, by the even-odd rule at its crossings."""
    along = []
    for a, b in face_edges:
        fa, fb = _dot(a, n) - level, _dot(b, n) - level
        if (fa < 0) != (fb < 0):
            at = a + (b - a).scaled(fa / (fa - fb))
            along.append(_dot(at, d))
    along.sort()
    base = n.scaled(level)
    return [
        Segment(base + d.scaled(start), base + d.scaled(end))
        for start, end in zip(along[0::2], along[1::2], strict=False)
        if end - start >= MIN_SEGMENT_MM
    ]


def stripe_count(face: Face, angle_deg: float, spacing: float, anchor: Point) -> int:
    """How many lines of the lattice cross the face's extent: the most ``hatch_lines`` can return for it."""
    _, n = _directions(angle_deg)
    levels = [_dot(p, n) for loop in face for p in loop]
    phase = _dot(anchor, n)
    first = math.floor((min(levels) - phase) / spacing) + 1
    last = math.ceil((max(levels) - phase) / spacing) - 1
    return max(0, last - first + 1)


def hatch_lines(face: Face, angle_deg: float, spacing: float, anchor: Point) -> list[Segment]:
    """The lining of one face: the lines of the lattice at ``angle_deg`` and ``spacing`` through ``anchor`` that run
    strictly inside the face's extent, cut at its outline and at its holes."""
    d, n = _directions(angle_deg)
    face_edges = _edges(face)
    levels = [_dot(p, n) for loop in face for p in loop]
    phase = _dot(anchor, n)
    first = math.floor((min(levels) - phase) / spacing) + 1
    last = math.ceil((max(levels) - phase) / spacing) - 1
    pieces: list[Segment] = []
    for k in range(first, last + 1):
        pieces += _stripe(face_edges, phase + k * spacing, d, n)
    return pieces


def contains(face: Face, p: Point) -> bool:
    """Whether ``p`` is inside the face: inside an odd number of its loops."""
    inside = False
    for a, b in _edges(face):
        if (a.y > p.y) != (b.y > p.y) and p.x < a.x + (p.y - a.y) * (b.x - a.x) / (b.y - a.y):
            inside = not inside
    return inside


def _crossings(segment: Segment, face: Face) -> list[float]:
    """Where, as parts of the segment from 0 to 1, the segment meets an edge of the face."""
    p, r = segment.a, segment.b - segment.a
    found = []
    for a, b in _edges(face):
        e = b - a
        denominator = r.x * e.y - r.y * e.x
        if abs(denominator) < ZERO:
            continue
        t = ((a.x - p.x) * e.y - (a.y - p.y) * e.x) / denominator
        w = ((a.x - p.x) * r.y - (a.y - p.y) * r.x) / denominator
        if 0.0 <= t <= 1.0 and 0.0 <= w <= 1.0:
            found.append(t)
    return found


def lies_in(segment: Segment, face: Face, tolerance: float = 0.01) -> bool:
    """Whether the whole segment is on the face's material: the middle of each piece between its meetings with the
    outline is inside the face. A line that runs over a hole, or past the outline, is not."""
    size = segment.length()
    if size == 0:
        return contains(face, segment.a)
    cuts = sorted({0.0, 1.0, *_crossings(segment, face)})
    along = segment.b - segment.a
    for low, high in zip(cuts, cuts[1:], strict=False):
        if (high - low) * size > tolerance and not contains(face, segment.a + along.scaled((low + high) / 2)):
            return False
    return True


def trapezoids(face: Face) -> list[tuple[Point, ...]]:
    """The face cut into trapezoids by vertical lines through its vertices: 3 or 4 points each, in the order of the
    slabs and of their lower edges."""
    face_edges = [(a, b) if a.x <= b.x else (b, a) for a, b in _edges(face)]
    face_edges = [(a, b) for a, b in face_edges if b.x - a.x > ZERO]
    xs = sorted({p.x for loop in face for p in loop})
    out: list[tuple[Point, ...]] = []
    for left, right in zip(xs, xs[1:], strict=False):
        if right - left <= MIN_SEGMENT_MM / 100:
            continue
        mid = (left + right) / 2
        rails = sorted(
            (_y_at(a, b, mid), _y_at(a, b, left), _y_at(a, b, right))
            for a, b in face_edges
            if a.x < mid < b.x
        )
        for low, high in zip(rails[0::2], rails[1::2], strict=False):
            out.append(_slab(left, right, low, high))
    return out


def _y_at(a: Point, b: Point, x: float) -> float:
    return a.y + (x - a.x) * (b.y - a.y) / (b.x - a.x)


def _slab(
    left: float, right: float, low: tuple[float, float, float], high: tuple[float, float, float]
) -> tuple[Point, ...]:
    corners = [Point(left, low[1]), Point(right, low[2]), Point(right, high[2]), Point(left, high[1])]
    kept = [c for i, c in enumerate(corners) if c != corners[i - 1]]  # a triangle where two corners meet
    return tuple(kept)


def polygon_area(points: Sequence[Point]) -> float:
    return loop_area(points)


def centroid(points: Sequence[Point]) -> Point:
    """The mean of a polygon's corners, which is inside a trapezoid or a triangle."""
    return Point(sum(p.x for p in points) / len(points), sum(p.y for p in points) / len(points))
