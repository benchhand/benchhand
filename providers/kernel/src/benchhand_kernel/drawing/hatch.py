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
exactly, however narrow a slab between two vertices is, down to a nanometre: under it, which edges cross the slab
is the rounding's, so it is left bare, and the check, which measures every slab (``cover``), holds what it leaves to
the fill's area tolerance. Both sweep the face's edges (``sweep``), so a lattice line or a slab reads only the edges
that cross it, and both come one piece at a time (``iter_hatch_lines``, ``iter_trapezoids``), so a caller stops at its budget."""

from __future__ import annotations

import math
from collections.abc import Iterable, Iterator, Sequence

from benchhand_kernel.drawing.geometry import Box, Point, Segment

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


def _stripe(crossing: Sequence[tuple[Point, Point]], level: float, d: Point, n: Point) -> list[Segment]:
    """The pieces of the line ``p . n = level`` inside the face, by the even-odd rule at its crossings with the edges
    that cross it."""
    along = []
    for a, b in crossing:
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


def _lattice_levels(face: Face, n: Point, spacing: float, anchor: Point) -> tuple[float, int, int]:
    """The lattice's phase along ``n`` and the first and last of its lines strictly inside the face's extent."""
    levels = [_dot(p, n) for loop in face for p in loop]
    phase = _dot(anchor, n)
    first = math.floor((min(levels) - phase) / spacing) + 1
    last = math.ceil((max(levels) - phase) / spacing) - 1
    return phase, first, last


def sweep[T](
    spans: Sequence[tuple[float, float, T]], stops: Iterable[float]
) -> Iterator[tuple[float, list[T]]]:
    """For each stop, in rising order, the items whose span ``(low, high)`` has ``low < stop <= high``: a sweep that
    keeps only the items a stop can meet, so its work is what it returns and not every item at every stop."""
    ordered = sorted(spans, key=lambda span: span[0])
    active: list[tuple[float, float, T]] = []
    taken = 0
    for stop in stops:
        while taken < len(ordered) and ordered[taken][0] < stop:
            active.append(ordered[taken])
            taken += 1
        active = [span for span in active if span[1] >= stop]
        yield stop, [span[2] for span in active]


def iter_hatch_lines(face: Face, angle_deg: float, spacing: float, anchor: Point) -> Iterator[Segment]:
    """``hatch_lines`` one piece at a time, so a caller can stop at its budget."""
    d, n = _directions(angle_deg)
    phase, first, last = _lattice_levels(face, n, spacing, anchor)
    spans = []
    for a, b in _edges(face):
        la, lb = _dot(a, n), _dot(b, n)
        spans.append((min(la, lb), max(la, lb), (a, b)))
    levels = (phase + k * spacing for k in range(first, last + 1))
    for level, crossing in sweep(spans, levels):
        yield from _stripe(crossing, level, d, n)


def hatch_lines(face: Face, angle_deg: float, spacing: float, anchor: Point) -> list[Segment]:
    """The lining of one face: the lines of the lattice at ``angle_deg`` and ``spacing`` through ``anchor`` that run
    strictly inside the face's extent, cut at its outline and at its holes."""
    return list(iter_hatch_lines(face, angle_deg, spacing, anchor))


def contains(face: Face, p: Point) -> bool:
    """Whether ``p`` is inside the face: inside an odd number of its loops."""
    return _inside(_edges(face), p)


def _inside(face_edges: Iterable[tuple[Point, Point]], p: Point) -> bool:
    inside = False
    for a, b in face_edges:
        if (a.y > p.y) != (b.y > p.y) and p.x < a.x + (p.y - a.y) * (b.x - a.x) / (b.y - a.y):
            inside = not inside
    return inside


BANDS = 64


class Region:
    """A face with its edges filed in horizontal bands, for many point-in-face tests: a point is tested against the
    edges of its own band, each edge that straddles the point's height being in it."""

    def __init__(self, face: Face) -> None:
        self.face = face
        self.box = Box.around([p for loop in face for p in loop])
        self._step = max(self.box.height / BANDS, ZERO)
        self._bands: list[list[tuple[Point, Point]]] = [[] for _ in range(BANDS)]
        for a, b in _edges(face):
            for k in range(self._band(min(a.y, b.y)), self._band(max(a.y, b.y)) + 1):
                self._bands[k].append((a, b))

    def _band(self, y: float) -> int:
        return min(BANDS - 1, max(0, int((y - self.box.y0) / self._step)))

    def contains(self, p: Point) -> bool:
        box = self.box
        if not (box.x0 <= p.x <= box.x1 and box.y0 <= p.y <= box.y1):
            return False
        return _inside(self._bands[self._band(p.y)], p)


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


def slabs[T](
    face_edges: Sequence[tuple[Point, Point, T]], xs: Sequence[float]
) -> Iterator[tuple[float, float, list[T]]]:
    """For each pair of consecutive ``xs`` with any width between them, the items of the edges, each ``a.x < b.x``,
    that span it, by one sweep. No slab is too narrow to count: a finely sampled or serrated edge gives many narrow
    slabs, and together they can be a wide stripe of the face."""
    gaps = [(left, right) for left, right in zip(xs, xs[1:], strict=False) if right > left]
    spans = [(a.x, b.x, item) for a, b, item in face_edges]
    mids = ((left + right) / 2 for left, right in gaps)
    for (left, right), (_, active) in zip(gaps, sweep(spans, mids), strict=True):
        yield left, right, active


def iter_trapezoids(face: Face) -> Iterator[tuple[Point, ...]]:
    """``trapezoids`` one at a time, so a caller can stop at its budget."""
    face_edges = [(a, b) if a.x <= b.x else (b, a) for a, b in _edges(face)]
    spanning = [(a, b, (a, b)) for a, b in face_edges if b.x - a.x > ZERO]
    xs = sorted({p.x for loop in face for p in loop})
    for left, right, active in slabs(spanning, xs):
        if right - left <= ZERO:
            continue  # which edges cross it is rounding; what it leaves bare the check measures, as every slab's
        mid = (left + right) / 2
        rails = sorted(
            (_y_at(a, b, mid), _y_at(a, b, left), _y_at(a, b, right)) for a, b in active if a.x < mid < b.x
        )
        for low, high in zip(rails[0::2], rails[1::2], strict=False):
            yield _slab(left, right, low, high)


def trapezoids(face: Face) -> list[tuple[Point, ...]]:
    """The face cut into trapezoids by vertical lines through its vertices: 3 or 4 points each, in the order of the
    slabs and of their lower edges."""
    return list(iter_trapezoids(face))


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
