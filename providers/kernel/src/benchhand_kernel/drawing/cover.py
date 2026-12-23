# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""How a solid fill covers a cut face, measured exactly, kernel-free (design-v8.7 §10 Part sheets, Section and
detail checks): the area of the face the fill leaves bare, the area the fill paints off the face (over a hole or past
the outline), and the area it paints twice.

The face and the fill's polygons are cut into vertical slabs at every vertex and at every point where two of their
edges cross, so inside a slab no edge crosses another and each covered length is linear across it: the length at the
slab's middle times its width is the slab's area exactly. Every slab with any width is measured, however narrow: a
finely sampled or serrated edge makes many narrow slabs, and together they can leave a wide stripe bare. The face is
read by the even-odd rule over its loops and each polygon by the even-odd rule over its own points, so a polygon that
covers a hole covers it, whatever its centroid. A slab with more than ``MAX_ACTIVE`` edges across it is not measured,
and the cover reads as unmeasured."""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass

from benchhand_kernel.drawing import hatch
from benchhand_kernel.drawing.geometry import Point
from benchhand_kernel.drawing.hatch import Face

MAX_ACTIVE = 512  # the edges across one slab the pairwise crossing search takes
ZERO = 1e-12
FACE = -1  # the tag of a face edge; a polygon's edges carry its index


@dataclass(frozen=True)
class Cover:
    """The areas of a face, in mm², that a fill leaves bare, paints off the face and paints twice."""

    bare: float
    outside: float
    twice: float


Edge = tuple[Point, Point, int]  # left end, right end (a.x < b.x), and its tag


def _y(edge: Edge, x: float) -> float:
    a, b, _ = edge
    return a.y + (x - a.x) * (b.y - a.y) / (b.x - a.x)


def _edges(loop: Sequence[Point], tag: int) -> list[Edge]:
    out = []
    for a, b in zip(loop, (*loop[1:], loop[0]), strict=True):
        left, right = (a, b) if a.x <= b.x else (b, a)
        if right.x > left.x:
            out.append((left, right, tag))
    return out


def _crossings(active: Sequence[Edge], left: float, right: float) -> list[float]:
    """Where, strictly inside the slab, two of its edges cross."""
    ends = [(_y(e, left), _y(e, right)) for e in active]
    found = []
    for i in range(len(ends)):
        for j in range(i + 1, len(ends)):
            low = ends[i][0] - ends[j][0]
            high = ends[i][1] - ends[j][1]
            if low * high < 0:
                x = left + (right - left) * low / (low - high)
                if left < x < right:
                    found.append(x)
    return sorted(set(found))


def _lengths(active: Sequence[Edge], x: float) -> tuple[float, float, float]:
    """At ``x``: the length of the face the fill leaves bare, the fill's length off the face, and its length painted
    twice."""
    by_tag: dict[int, list[float]] = {}
    for edge in active:
        by_tag.setdefault(edge[2], []).append(_y(edge, x))
    events: list[tuple[float, int, int]] = []
    for tag, ys in by_tag.items():
        ys.sort()
        for low, high in zip(ys[0::2], ys[1::2], strict=False):
            events += [(low, tag == FACE, tag != FACE), (high, -(tag == FACE), -(tag != FACE))]
    events.sort()
    bare = outside = twice = 0.0
    inside = depth = 0
    last = events[0][0] if events else 0.0
    for y, face_step, fill_step in events:
        span = y - last
        bare += span if inside > 0 and depth == 0 else 0.0
        outside += span if inside == 0 and depth > 0 else 0.0
        twice += span if depth > 1 else 0.0
        inside, depth, last = inside + face_step, depth + fill_step, y
    return bare, outside, twice


def cover(face: Face, polygons: Sequence[Sequence[Point]]) -> Cover | None:
    """How the polygons cover the face; None when a slab has too many edges across it to measure."""
    edges = [e for loop in face for e in _edges(loop, FACE)]
    for index, points in enumerate(polygons):
        edges += _edges(points, index)
    xs = sorted({p.x for loop in face for p in loop} | {p.x for points in polygons for p in points})
    totals = [0.0, 0.0, 0.0]
    for left, right, active in hatch.slabs([(a, b, (a, b, t)) for a, b, t in edges], xs):
        spanning = [e for e in active if e[0].x <= left + ZERO and e[1].x >= right - ZERO]
        if len(spanning) > MAX_ACTIVE:
            return None
        cuts = [left, *_crossings(spanning, left, right), right]
        for low, high in zip(cuts, cuts[1:], strict=False):
            for k, length in enumerate(_lengths(spanning, (low + high) / 2)):
                totals[k] += length * (high - low)
    return Cover(*totals)
