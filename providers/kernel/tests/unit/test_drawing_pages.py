# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""Sheet planning of a drawing of several sheets, without a kernel (bead bhn-ap1t7; ``drawing/pages.py``): the
prototype's ``reference/skills/cad-drawings/tests/test_view_planning.py:69-74,112-133``, on placed views."""

from __future__ import annotations

import pytest
from benchhand_kernel.drawing import pages
from benchhand_kernel.drawing.findings import DrawingRefused
from benchhand_kernel.drawing.geometry import Box, Point, Segment
from benchhand_kernel.drawing.plan import View, ViewPlan
from benchhand_kernel.drawing.reference import names_all, off_sheet

FRONT = ViewPlan("front", (0.0, -1.0, 0.0), (0.0, 0.0, 1.0), (1.0, 0.0, 0.0), "principal")
TOP = ViewPlan("top", (0.0, 0.0, 1.0), (0.0, 1.0, 0.0), (1.0, 0.0, 0.0), "below")
SIDE = ViewPlan("side", (1.0, 0.0, 0.0), (0.0, 0.0, 1.0), (0.0, 1.0, 0.0), "left")
UNDER = ViewPlan("under", (0.0, 0.0, -1.0), (0.0, 1.0, 0.0), (-1.0, 0.0, 0.0), "above")


def _view(plan: ViewPlan, width: float, height: float, sheet: int = 1) -> View:
    at = Point(0.0, 0.0)
    corners = [at, Point(at.x + width, at.y), Point(at.x + width, at.y + height), Point(at.x, at.y + height)]
    edges = tuple(Segment(corners[k], corners[(k + 1) % 4]) for k in range(4))
    box = Box(at.x, at.y, at.x + width, at.y + height)
    return pages.on_sheet(View(plan, 1.0, at, edges, (), (), "<svg/>", box), sheet)


class _Drawing:
    """A table with no detail or section views and datum A, whose letters ``reference.free_letter`` reads."""

    views = ()
    datum_features = {"A": None}


def test_the_sheets_the_views_fill_have_no_gaps() -> None:
    """:69-74: sheets [1, 3] are refused, naming them; [1, 2] and [1] stand."""
    pages.refuse_gaps([1, 2, 1])
    pages.refuse_gaps([1])
    with pytest.raises(DrawingRefused) as refusal:
        pages.refuse_gaps([1, 3])
    assert [(f.code, f.message) for f in refusal.value.findings] == [
        ("drawing.table_invalid", "the drawing's views fill sheets [1, 3]; number them 1 to 2")
    ]


def test_a_sheet_without_the_principal_packs_its_views_largest_first_from_its_top_left() -> None:
    """:122-133: on sheet 2 the views go in a row from the sheet's top left, the largest first, level at the top
    ("beside the largest, not in a grid row of its own"), in the layout plane at sheet 2's offset; sheet 1's views
    stay where the projection method put them, and the record order is kept."""
    views = {
        "front": _view(FRONT, 100, 40),
        "top": _view(TOP, 60, 40, sheet=2),
        "side": _view(SIDE, 150, 100, sheet=2),
    }
    packed = pages.packed(views, 10.0, 9.0)
    assert list(packed) == ["front", "top", "side"]
    assert packed["front"] is views["front"]
    start = pages.offset(2)
    side, top = packed["side"].box, packed["top"].box
    assert (side.x0, side.y0) == (start.x, start.y + 9.0)
    assert (top.x0, top.y0) == (side.x1 + 10.0, side.y0)
    assert {pages.page_of(b) for b in (side, top)} == {2} and pages.page_of(packed["front"].box) == 1


def test_the_last_view_of_a_sheet_that_does_not_fit_goes_on_and_one_alone_stays() -> None:
    """:112-120: sheet 1 sends its last view in record order, never the principal, to sheet 2, with the detail
    views on it; a view alone on its sheet stays."""
    views = {"front": _view(FRONT, 100, 40), "top": _view(TOP, 100, 40), "side": _view(SIDE, 40, 40)}
    assert pages.movable(views, (), 1, lambda _: True) == "side"
    moved, _, _ = pages.spilled(views, (), (), "side")
    assert [(k, v.plan.sheet) for k, v in moved.items()] == [("front", 1), ("top", 1), ("side", 2)]
    assert pages.movable(moved, (), 2, lambda _: True) is None, "one view alone on a sheet stays"
    assert pages.movable({"front": views["front"]}, (), 1, lambda _: True) is None
    assert pages.movable(views, (), 1, lambda key: key != "side") == "top", "the last view an arrow can name"


def test_a_view_off_sheet_one_needs_an_unlettered_view_on_sheet_one_to_carry_its_arrow() -> None:
    """A view off sheet 1 is named by a reference arrow on a view of sheet 1 in its projected place that sees its
    direction in its plane: ``under`` looks along ``top``'s axis, so with ``side`` off sheet 1 too, or lettered, no
    view can carry its arrow."""
    views = {
        "front": _view(FRONT, 100, 40),
        "top": _view(TOP, 100, 40),
        "under": _view(UNDER, 100, 40, sheet=2),
    }
    assert names_all(views, ())
    assert not names_all(views, ["front"]), "a lettered view carries no other view's arrow"
    with_side = views | {"side": _view(SIDE, 40, 40, sheet=2)}
    assert names_all(with_side, ())


def test_a_view_off_sheet_one_is_named_by_a_letter_and_an_arrow_on_the_principal() -> None:
    """:62-67: an orthographic view away from sheet 1 is named; its arrow stands on the first view that sees its
    direction in its plane, the principal here; its letter is the first no datum takes."""
    views = {"front": _view(FRONT, 100, 40), "top": _view(TOP, 100, 40), "side": _view(SIDE, 40, 40, sheet=2)}
    [named] = off_sheet(views, _Drawing(), ())
    assert (named.view, named.base, named.letter) == ("side", "front", "B")
