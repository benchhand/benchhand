# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""Item (4) of bhn-8zkdj: extension lines leave the feature with a ~1 mm gap and pass the dimension line by
~2 mm. The defective cases are build123d-techdraw's (spike bhn-x2k3s, defect b): a fixed stub that ends in empty
space, a line on top of the part's own edge, a line with no gap."""

from __future__ import annotations

import copy
import dataclasses

from drawing_layer.checks import check_extension_lines
from drawing_layer.geometry import Point, Segment
from drawing_layer.primitives import FeaturePoint


def _dot(a: Point, b: Point) -> float:
    return a.x * b.x + a.y * b.y


def _with_extension(sheet, dimension_id: str, index: int, segment: Segment):
    tampered = copy.copy(sheet)
    dimensions = []
    for dimension in sheet.dimensions:
        if dimension.id == dimension_id:
            lines = list(dimension.extension_lines)
            lines[index] = dataclasses.replace(lines[index], segment=segment)
            dimension = dataclasses.replace(dimension, extension_lines=tuple(lines))
        dimensions.append(dimension)
    tampered.dimensions = dimensions
    return tampered


def test_every_extension_line_of_the_bracket_has_a_1_mm_gap_and_a_2_mm_overshoot(draft_sheet):
    measured = set()
    for dimension in draft_sheet.dimensions:
        if dimension.dimension_line is None:
            continue
        level = dimension.dimension_line.segment.a
        for fp, extension in zip(dimension.feature_points, dimension.extension_lines, strict=True):
            u = (extension.segment.b - extension.segment.a).unit()
            gap = _dot(extension.segment.a - fp.point, u) - fp.radius
            measured.add((dimension.id, round(gap, 6), round(_dot(extension.segment.b - level, u), 6)))
    assert measured == {
        (name, 1.0, 2.0)
        for name in (
            "length",
            "height",
            "base_thickness",
            "upright_thickness",
            "width",
            "hole_location_x",
            "hole_location_y",
        )
    }
    assert check_extension_lines(draft_sheet) == []


def test_an_extension_line_that_starts_on_its_feature_has_no_gap(draft_sheet):
    length = next(d for d in draft_sheet.dimensions if d.id == "length")
    start, end = length.feature_points[0].point, length.extension_lines[0].segment.b
    findings = check_extension_lines(_with_extension(draft_sheet, "length", 0, Segment(start, end)))
    assert [(f.code, f.message) for f in findings] == [
        ("extension.gap", "dimension length: the gap from the feature is 0.00 mm, not 1 mm"),
    ]


def test_a_stub_that_ends_short_of_the_dimension_line_is_refused(draft_sheet):
    length = next(d for d in draft_sheet.dimensions if d.id == "length")
    start = length.extension_lines[1].segment.a
    stub = Segment(start, start + Point(0, -20.0))  # 20 mm long, whatever the dimension line's distance
    findings = check_extension_lines(_with_extension(draft_sheet, "length", 1, stub))
    assert [(f.code, f.message) for f in findings] == [
        (
            "extension.overshoot",
            "dimension length: the extension line passes the dimension line by -53.00 mm, not 2 mm",
        ),
    ]


def test_an_extension_line_in_empty_space_is_detached_from_its_feature(draft_sheet):
    height = next(d for d in draft_sheet.dimensions if d.id == "height")
    line = height.extension_lines[1].segment
    away = Point(0, -12.0)  # the techdraw stub: the right length, 12 mm off the feature
    findings = check_extension_lines(
        _with_extension(draft_sheet, "height", 1, Segment(line.a + away, line.b + away))
    )
    assert [(f.code, f.message) for f in findings] == [
        ("extension.off_dimension", "dimension height: an extension line misses the dimension line"),
        ("extension.detached", "dimension height: an extension line does not start at its feature"),
    ]


def test_an_extension_line_on_the_part_outline_is_refused(draft_sheet):
    """The 30's lower extension line drawn inward, along the base's bottom edge."""
    height = next(d for d in draft_sheet.dimensions if d.id == "height")
    fp = height.feature_points[0].point
    inward = Segment(fp + Point(-1.0, 0), fp + Point(-40.0, 0))
    findings = check_extension_lines(_with_extension(draft_sheet, "height", 0, inward))
    assert {f.code for f in findings} == {"extension.on_outline", "extension.overshoot"}
    assert "dimension height: an extension line lies on the part outline" in {f.message for f in findings}


def test_an_extension_line_that_misses_the_finite_dimension_line_is_refused(draft_sheet):
    """The dimension runs (0,0)-(5,0). The witness from the feature at (10,10), drawn (10,9)-(10,-2), has the 1 mm
    gap and the 2 mm overshoot against the dimension line's supporting line, but never meets the dimension line."""
    view = dataclasses.replace(draft_sheet.views["front"], visible=(Segment(Point(0, 10), Point(10, 10)),))
    good, length = Segment(Point(0, 9), Point(0, -2)), draft_sheet.dimensions[0]
    dimension = dataclasses.replace(
        length,
        id="witness",
        view="front",
        feature_points=(FeaturePoint(Point(0, 10), 0.0), FeaturePoint(Point(10, 10), 0.0)),
        extension_lines=tuple(
            dataclasses.replace(length.extension_lines[0], segment=s)
            for s in (good, Segment(Point(10, 9), Point(10, -2)))
        ),
        dimension_line=dataclasses.replace(length.dimension_line, segment=Segment(Point(0, 0), Point(5, 0))),
    )
    tampered = copy.copy(draft_sheet)
    tampered.views = {"front": view}
    tampered.dimensions = [dimension]
    assert [(f.code, f.message) for f in check_extension_lines(tampered)] == [
        ("extension.off_dimension", "dimension witness: an extension line misses the dimension line"),
    ]
