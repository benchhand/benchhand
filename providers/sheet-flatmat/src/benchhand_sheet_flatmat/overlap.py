# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""Where two curves of one cut layer run along each other: a length a cutter would cut twice.

A union of the line work dissolves such a pair, and the count of curves can stay one per segment: a pattern edge of
two lines from 0 to 6 and from 6 to 10, drawn as lines from 0 to 6 and from 4 to 10, has the same count and the same
union. So the readback looks at each pair before the union. Two lines overlap when they lie on one line, within the
tolerance, and share more than the tolerance of it; two arcs or circles when they lie on one circle and share more
than the tolerance of its length. Curves that only meet at an end share none. A spline is compared with neither.

Candidate pairs come from a search tree of the curves' boxes, so the work is near linear in the curves, and each pair
looked at is taken from a budget, so a drawing of many crossing curves is refused, not compared without end.
"""

from __future__ import annotations

import math
from collections.abc import Callable, Sequence
from dataclasses import dataclass

from shapely import STRtree, box

Point = tuple[float, float]
TAU = 2 * math.pi


@dataclass(frozen=True)
class Segment:
    """A line from ``p`` to ``q``, in drawing coordinates."""

    p: Point
    q: Point

    def bounds(self, margin: float) -> tuple[float, float, float, float]:
        (x0, y0), (x1, y1) = self.p, self.q
        return (min(x0, x1) - margin, min(y0, y1) - margin, max(x0, x1) + margin, max(y0, y1) + margin)


@dataclass(frozen=True)
class Arc:
    """An arc in drawing coordinates, counter-clockwise from ``start`` through ``sweep`` radians: a circle sweeps
    ``TAU``."""

    centre: Point
    radius: float
    start: float
    sweep: float

    def bounds(self, margin: float) -> tuple[float, float, float, float]:
        (x, y), reach = self.centre, self.radius + margin
        return (x - reach, y - reach, x + reach, y + reach)


Piece = Segment | Arc


def _segments_shared(a: Segment, b: Segment, tolerance: float) -> float:
    """The length ``a`` and ``b`` share when ``b`` lies on ``a``'s line within ``tolerance``, else 0."""
    length = math.dist(a.p, a.q)
    if length <= tolerance:
        return 0.0
    ux, uy = (a.q[0] - a.p[0]) / length, (a.q[1] - a.p[1]) / length
    along, across = [], []
    for x, y in (b.p, b.q):
        dx, dy = x - a.p[0], y - a.p[1]
        along.append(ux * dx + uy * dy)
        across.append(abs(ux * dy - uy * dx))
    if max(across) > tolerance:
        return 0.0
    return max(0.0, min(length, max(along)) - max(0.0, min(along)))


def _arcs_shared(a: Arc, b: Arc, tolerance: float) -> float:
    """The length ``a`` and ``b`` share when they lie on one circle within ``tolerance``, else 0: ``b``'s span is
    laid beside ``a``'s start once and once a turn back, and each part inside ``a``'s span counts."""
    if math.dist(a.centre, b.centre) > tolerance or abs(a.radius - b.radius) > tolerance:
        return 0.0
    offset = (b.start - a.start) % TAU
    shared = 0.0
    for low in (offset, offset - TAU):
        shared += max(0.0, min(a.sweep, low + b.sweep) - max(0.0, low))
    return shared * a.radius


def shared_length(a: Piece, b: Piece, tolerance: float) -> float:
    """The length two curves run along each other: 0 for a line and an arc, which can't."""
    if isinstance(a, Segment) and isinstance(b, Segment):
        return _segments_shared(a, b, tolerance)
    if isinstance(a, Arc) and isinstance(b, Arc):
        return _arcs_shared(a, b, tolerance)
    return 0.0


def first_overlap(pieces: Sequence[Piece], tolerance: float, take: Callable[[int], None]) -> float | None:
    """The length of the first pair of ``pieces`` that shares more than ``tolerance``, or None. ``take`` is given
    the number of candidate pairs of each piece before they are compared, and may raise to stop the search."""
    if len(pieces) < 2:
        return None
    tree = STRtree([box(*piece.bounds(tolerance)) for piece in pieces])
    for index, piece in enumerate(pieces):
        others = [int(other) for other in tree.query(box(*piece.bounds(tolerance))) if other > index]
        take(len(others))
        for other in others:
            shared = shared_length(piece, pieces[other], tolerance)
            if shared > tolerance:
                return shared
    return None
