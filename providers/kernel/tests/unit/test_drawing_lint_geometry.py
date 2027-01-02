# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The two predicates the overlap lint asks millions of times per sheet (bead bhn-d02sq): whether a stroke paints into a
box, and whether two segments cross. Each answers from the segments' extents when they are far apart and from the
exact distance otherwise, so these cases sit on both sides of that line, kernel-free, with literal expected values."""

from __future__ import annotations

import math
import random

import pytest
from benchhand_kernel.drawing.geometry import Box, Point, Segment, segments_cross
from benchhand_kernel.drawing.lint import CELL_MM, Painted, covers, geometry_findings
from benchhand_kernel.drawing.primitives import Text

BOX = Box(10.0, 10.0, 20.0, 20.0)


def seg(ax: float, ay: float, bx: float, by: float) -> Segment:
    return Segment(Point(ax, ay), Point(bx, by))


@pytest.mark.parametrize(
    ("segment", "width", "expected"),
    [
        (seg(0, 15, 30, 15), 0.5, True),  # through the box
        (seg(12, 12, 14, 14), 0.5, True),  # inside it
        (seg(0, 9.8, 30, 9.8), 0.5, True),  # 0.2 below it: a 0.25 stroke reaches 0.20 past its centreline
        (seg(0, 9.7, 30, 9.7), 0.5, False),  # 0.3 below it
        (seg(0, 9.8, 30, 9.8), 0.1, False),  # the same line, thinner than the touching allowance leaves
        (seg(20.2, 0, 20.2, 30), 0.5, True),  # beside its right edge, within the stroke
        (seg(20.4, 0, 20.4, 30), 0.5, False),  # beside it, out of reach
        (seg(25, 25, 26, 26), 0.5, False),  # far off its corner
        (seg(0, 45, 45, 0), 0.5, False),  # a diagonal 3.54 off the corner, its extent over the box's
        (seg(0, 45, 45, 0), 8.0, True),  # the same diagonal, a stroke wide enough to reach the corner
        (seg(15, 15, 15, 15), 0.5, True),  # a point inside
        (seg(12, 12, 14, 14), 0.05, False),  # a stroke no wider than the touching allowance paints nowhere
    ],
)
def test_a_stroke_covers_a_box_only_within_its_reach(segment: Segment, width: float, expected: bool) -> None:
    assert covers(segment, width, BOX) is expected


@pytest.mark.parametrize(
    ("first", "second", "expected"),
    [
        (seg(0, 0, 10, 10), seg(0, 10, 10, 0), True),  # an X
        (seg(0, 0, 10, 0), seg(0, 5, 10, 5), False),  # parallel
        (seg(0, 0, 10, 0), seg(20, -5, 20, 5), False),  # beyond its end, their extents apart on x
        (seg(0, 0, 10, 0), seg(5, 1e-8, 5, 5), False),  # a hair off it, their extents 1e-8 apart on y
        (seg(0, 0, 10, 0), seg(5, 0.5e-9, 5, 5), True),  # an end within 1e-9 of it touches
        (seg(0, 0, 10, 0), seg(5, 0, 5, 5), True),  # a T onto the middle
        (seg(0, 0, 10, 0), seg(0, 0, 0, 5), False),  # an end at its trimmed-off end
        (seg(0, 0, 10, 0), seg(10.02, -5, 10.02, 5), False),  # past its end by less than the trim
        (seg(0, 0, 0.05, 0), seg(0.02, -5, 0.02, 5), False),  # shorter than its trims
    ],
)
def test_two_segments_cross_only_where_they_meet(first: Segment, second: Segment, expected: bool) -> None:
    assert segments_cross(first, second) is expected


def test_a_stroke_just_past_its_reach_by_extent_covers_where_the_exact_distance_rounds_inside() -> None:
    # Extents 0.20000000000000107 apart, past the 0.2 reach; the corner projection rounds to 0.1999999999999975.
    assert covers(seg(100, 10, 10.3, 10), 0.5, Box(1, 10, 10.1, 11)) is True


def test_segments_just_apart_by_extent_cross_where_the_exact_distance_rounds_inside() -> None:
    # The extents lie just over 1e-9 apart; the trimmed end's projection rounds to 9.999894245993346e-10.
    assert segments_cross(seg(0, 0, 0, 10), seg(200, 0.05, 1.0000000000000003e-9, 0.05)) is True


def _strokes(seed: int) -> list[tuple[Segment, float]]:
    """Strokes over a 420 by 297 mm sheet: short edges, long ones across many cells, some ending on a cell's edge or
    0.2 mm from the probe boxes' edges, and one with no finite end."""
    rng = random.Random(seed)
    found = []
    for _ in range(300):
        ax, ay = rng.uniform(-10, 430), rng.uniform(-10, 307)
        length = rng.choice((0.5, 3.0, 40.0, 500.0))
        angle = rng.uniform(0, 2 * math.pi)
        found.append(
            (
                seg(ax, ay, ax + length * math.cos(angle), ay + length * math.sin(angle)),
                rng.choice((0.25, 0.5)),
            )
        )
    found += [(seg(CELL_MM * k, 0, CELL_MM * k, 5), 0.5) for k in range(3)]
    found += [(seg(0, math.inf, 1, 1), 0.5)]
    return found


def _boxes(seed: int) -> list[Box]:
    rng = random.Random(seed + 1)
    found = []
    for _ in range(400):
        x, y = rng.uniform(-20, 440), rng.uniform(-20, 317)
        found.append(Box(x, y, x + rng.uniform(0.1, 30), y + rng.uniform(0.1, 10)))
    return found + [Box(CELL_MM - 0.2, 1, CELL_MM + 0.1, 2), Box(2 * CELL_MM + 0.2, 1, 2 * CELL_MM + 1, 2)]


@pytest.mark.parametrize("seed", [1, 2, 3])
def test_a_box_reads_against_the_filed_strokes_as_it_reads_against_every_stroke(seed: int) -> None:
    """Bead bhn-dqwa3: ``Painted`` tests a box against only the strokes its grid files near it. Each box, on a cell's
    edge or across many, covered or not, finds the same finding against the filed strokes as against the whole list."""
    strokes = _strokes(seed)
    filed = Painted(strokes)
    found = []
    for box in _boxes(seed):
        solid = Text("A", 2.5, box, False, "label", "owner")
        plain = geometry_findings(solid, strokes)
        assert geometry_findings(solid, filed) == plain, box
        found.append(bool(plain))
    assert any(found) and not all(found)


def test_a_stroke_on_a_cell_s_edge_covers_a_box_that_ends_in_the_cell_before_it() -> None:
    """The stroke lies on ``x = 20``, filed in the cell from 20 only; the box ends 0.15 mm before it, in the cell
    below, within the 0.25 mm stroke's reach. ``Painted`` widens the box by that reach before it reads the cells, so
    the lone stroke is found."""
    stroke = (seg(CELL_MM, 0, CELL_MM, 5), 0.5)
    solid = Text("A", 2.5, Box(CELL_MM - 1, 1, CELL_MM - 0.15, 2), False, "label", "owner")

    assert covers(*stroke, Box(CELL_MM - 1, 1, CELL_MM - 0.15, 2))
    assert [each.code for each in geometry_findings(solid, Painted([stroke]))] == ["overlap.geometry"]
