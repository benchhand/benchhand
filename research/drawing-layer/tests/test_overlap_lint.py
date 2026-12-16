# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""Item (4) of bhn-8zkdj, the fatal overlap lint: the study bracket's sheet is clean, and a collision is refused
before anything is written."""

from __future__ import annotations

import copy
import dataclasses

import pytest
from conftest import BASIS, DRAFT_DATE
from drawing_layer import bracket
from drawing_layer.bracket import LeaderHint, SurfaceHint
from drawing_layer.checks import check_sheet, lint_overlaps
from drawing_layer.compose import Inputs, compose
from drawing_layer.findings import DrawingRefused
from drawing_layer.geometry import Point, Segment
from drawing_layer.primitives import Rect
from drawing_layer.render import render
from drawing_layer.views import VISIBLE_MM


def _hints(dimensions=None, datums=None):
    return (
        {**bracket.DIMENSION_HINTS, **(dimensions or {})},
        {**bracket.DATUM_HINTS, **(datums or {})},
        bracket.FRAME_HINTS,
    )


def test_the_bracket_sheet_passes_every_check(draft_sheet):
    assert draft_sheet.size == "A3"  # A4, the record's first size, cannot hold the views and annotations
    assert check_sheet(draft_sheet) == []


def test_a_datum_frame_on_a_basic_dimension_is_an_overlap(solid, record):
    sheet = compose(
        Inputs(record, [], "v1", BASIS, DRAFT_DATE),
        solid,
        _hints(datums={"C": SurfaceHint("top", 0.3, "below")}),
    )
    assert [(f.code, f.message) for f in lint_overlaps(sheet)] == [
        ("overlap.annotation", "text '25' of hole_location_x overlaps frame of datum_C"),
        ("overlap.annotation", "text '25' of hole_location_x overlaps text 'C' of datum_C"),
        ("overlap.line", "text '25' of hole_location_x is crossed by the leader line of datum_C"),
        ("overlap.annotation", "basic of hole_location_x overlaps frame of datum_C"),
        ("overlap.annotation", "basic of hole_location_x overlaps text 'C' of datum_C"),
        ("overlap.line", "basic of hole_location_x is crossed by the leader line of datum_C"),
        ("overlap.line", "frame of datum_C is crossed by the dimension line of hole_location_x"),
        ("overlap.line", "text 'C' of datum_C is crossed by the dimension line of hole_location_x"),
    ]


def test_a_tolerance_frame_over_the_part_outline_is_an_overlap(solid, record):
    """build123d-techdraw's lint missed this one (spike bhn-x2k3s, defect c)."""
    sheet = compose(
        Inputs(record, [], "v1", BASIS, DRAFT_DATE),
        solid,
        _hints(dimensions={"hole_diameter": LeaderHint("top", 30.0, 4.0)}),
    )
    assert [(f.code, f.message) for f in lint_overlaps(sheet)] == [
        ("overlap.geometry", "frame of hole_position lies over the view geometry"),
        ("overlap.geometry", "text 'A' of hole_position lies over the view geometry"),
    ]


def test_an_overlap_is_fatal_and_writes_nothing(tmp_path, record):
    out = tmp_path / "sheet"
    with pytest.raises(DrawingRefused) as refused:
        render(
            out,
            Inputs(record, [], "v1", BASIS, DRAFT_DATE),
            _hints(datums={"C": SurfaceHint("top", 0.3, "below")}),
        )
    assert {f.code for f in refused.value.findings} == {"overlap.annotation", "overlap.line"}
    assert list(tmp_path.iterdir()) == []


def test_an_outline_whose_stroke_paints_into_a_frame_is_an_overlap(draft_sheet):
    """A 0.50 mm outline whose centreline sits 0.10 mm outside a 0.35 mm frame: the strokes overlap on paper."""
    frame = next(
        p
        for p in draft_sheet.annotations
        if isinstance(p, Rect) and p.role == "frame" and p.owner == "datum_C"
    )
    assert (frame.width, VISIBLE_MM) == (0.35, 0.5)
    below = frame.box.y1 + 0.10
    outline = Segment(Point(frame.box.x0, below), Point(frame.box.x1, below))
    tampered = copy.copy(draft_sheet)
    top = draft_sheet.views["top"]
    tampered.views = {**draft_sheet.views, "top": dataclasses.replace(top, visible=(*top.visible, outline))}
    assert [(f.code, f.message) for f in lint_overlaps(tampered)] == [
        ("overlap.geometry", "frame of datum_C lies over the view geometry"),
    ]
