# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""Item (4) of bhn-8zkdj: the tolerance frame goes with its size dimension (ISO 1101). The defective case is
build123d-techdraw's (spike bhn-x2k3s, defect d): the frame on its own leader, ending in the hole's centre."""

from __future__ import annotations

import copy
import dataclasses

import pytest
from drawing_layer.annotations import AnnotationRefused, annotations_from_record, named_features
from drawing_layer.bracket import resolve_features
from drawing_layer.checks import check_frame_attachment
from drawing_layer.findings import DrawingRefused
from drawing_layer.geometry import Box, Point, Segment
from drawing_layer.primitives import Line, Rect, Tag, Text, line


def _with_frame(sheet, frame_id: str, **changes):
    tampered = copy.copy(sheet)
    tampered.frames = [dataclasses.replace(f, **changes) if f.id == frame_id else f for f in sheet.frames]
    return tampered


def _painted(sheet, annotations):
    tampered = copy.copy(sheet)
    tampered.annotations = annotations
    return tampered


def _moved(p, by: Point):
    if isinstance(p, Line):
        return dataclasses.replace(p, segment=Segment(p.segment.a + by, p.segment.b + by))
    if isinstance(p, (Rect, Text)):
        box = p.box
        return dataclasses.replace(p, box=Box(box.x0 + by.x, box.y0 + by.y, box.x1 + by.x, box.y1 + by.y))
    return p


def _shoulder(sheet):
    size = next(d for d in sheet.dimensions if d.id == "hole_diameter")
    return next(p for p in sheet.annotations if isinstance(p, Line) and p.segment == size.shoulder.segment)


def test_the_position_frame_sits_beneath_the_hole_diameter(draft_sheet):
    frames = {f.id: f for f in draft_sheet.frames}
    size = next(d for d in draft_sheet.dimensions if d.id == "hole_diameter")
    position = frames["hole_position"]
    assert (position.of_size, position.attached_to, position.leader) == (True, "hole_diameter", None)
    assert round(position.box.y0 - size.text.box.y1, 6) == 0.5
    assert position.box.x0 == size.text.box.x0
    assert (frames["datum_a_flatness"].of_size, frames["datum_a_flatness"].attached_to) == (False, None)
    assert check_frame_attachment(draft_sheet) == []


def test_a_frame_on_its_own_leader_into_the_hole_centre_is_refused(draft_sheet):
    top = draft_sheet.views["top"]
    centre = top.circles[0][0]
    position = next(f for f in draft_sheet.frames if f.id == "hole_position")
    leader = line(Point(position.box.x0, position.box.y1), centre, 0.25, Tag("leader", "hole_position"))
    painted = _painted(draft_sheet, [*draft_sheet.annotations, leader])
    findings = check_frame_attachment(_with_frame(painted, "hole_position", attached_to=None, leader=leader))
    assert [(f.code, f.message) for f in findings] == [
        (
            "frame.detached",
            "tolerance hole_position: a frame on a feature of size goes with that feature's size dimension",
        ),
    ]


def test_a_frame_painted_away_from_its_size_dimension_is_detached(draft_sheet):
    away = Point(20, -30)
    painted = [_moved(p, away) if p.owner == "hole_position" else p for p in draft_sheet.annotations]
    findings = check_frame_attachment(_painted(draft_sheet, painted))
    assert [f.message for f in findings] == [
        "tolerance hole_position: the frame is not directly beneath hole_diameter's value",
        "tolerance hole_position: hole_diameter's leader does not run beneath the frame",
    ]


def test_a_size_dimension_painted_without_its_shoulder_is_detached(draft_sheet):
    shoulder = _shoulder(draft_sheet)
    findings = check_frame_attachment(
        _painted(draft_sheet, [p for p in draft_sheet.annotations if p != shoulder])
    )
    assert [(f.code, f.message) for f in findings] == [
        ("frame.detached", "tolerance hole_position: hole_diameter's leader does not run beneath the frame"),
    ]


def test_a_frame_with_its_own_painted_leader_is_refused(draft_sheet):
    position = next(f for f in draft_sheet.frames if f.id == "hole_position")
    leader = line(
        Point(position.box.x1, position.box.y0),
        Point(position.box.x1 + 5, position.box.y0 - 5),
        0.25,
        Tag("leader", "hole_position"),
    )
    findings = check_frame_attachment(_painted(draft_sheet, [*draft_sheet.annotations, leader]))
    assert [(f.code, f.message) for f in findings] == [
        (
            "frame.leader",
            "tolerance hole_position: the frame has its own leader; ISO 1101 joins it to hole_diameter",
        ),
    ]


def test_a_surface_frame_whose_leader_ends_off_the_surface_is_refused(draft_sheet):
    flatness = next(f for f in draft_sheet.frames if f.id == "datum_a_flatness")
    assert flatness.leader is not None
    painted_leader = next(
        p for p in draft_sheet.annotations if isinstance(p, Line) and p.segment == flatness.leader.segment
    )
    short = dataclasses.replace(
        painted_leader,
        segment=dataclasses.replace(painted_leader.segment, b=painted_leader.segment.b + Point(0, 2.0)),
    )
    painted = [short if p is painted_leader else p for p in draft_sheet.annotations]
    findings = check_frame_attachment(_painted(draft_sheet, painted))
    assert [(f.code, f.message) for f in findings] == [
        ("frame.leader_target", "tolerance datum_a_flatness: the leader does not end on the surface's edge"),
    ]


def _drawing_with(record, tolerance: dict):
    drawing = record.part.drawing.model_dump(mode="json", exclude_none=True)
    drawing["geometric_tolerances"] = [tolerance]
    return type(record.part.drawing).model_validate(drawing)


def test_a_form_tolerance_with_a_datum_is_refused(solid, record):
    drawing = _drawing_with(
        record,
        {
            "id": "flat",
            "characteristic": "flatness",
            "features": ["base_bottom_face"],
            "zone_mm": 0.05,
            "datum_frame": ["B"],
        },
    )
    with pytest.raises(AnnotationRefused, match="flat: flatness is a form tolerance and takes no datum"):
        annotations_from_record(
            drawing, resolve_features(solid, {"base_bottom_face", "upright_outer_face", "front_face", "hole"})
        )


def test_a_position_tolerance_without_a_datum_is_refused(solid, record):
    drawing = _drawing_with(
        record,
        {
            "id": "pos",
            "characteristic": "position",
            "features": ["hole"],
            "zone_mm": 0.1,
            "diameter_zone": True,
        },
    )
    with pytest.raises(AnnotationRefused, match="pos: position needs a datum reference frame"):
        annotations_from_record(
            drawing, resolve_features(solid, {"base_bottom_face", "upright_outer_face", "front_face", "hole"})
        )


def test_the_hole_locations_from_its_datums_are_basic_and_boxed(draft_sheet, solid, record):
    features = resolve_features(solid, {f for d in record.part.drawing.dimensions for f in d.features})
    annotations = annotations_from_record(record.part.drawing, features)
    assert {d.id: (d.text, d.basic) for d in annotations.dimensions} == {
        "length": ("40", False),
        "height": ("30", False),
        "base_thickness": ("2", False),
        "upright_thickness": ("2", False),
        "width": ("20", False),
        "hole_diameter": ("\u23006", False),
        "hole_location_x": ("25", True),
        "hole_location_y": ("10", True),
    }
    boxed = {p.owner for p in draft_sheet.annotations if getattr(p, "role", "") == "basic"}
    assert boxed == {"hole_location_x", "hole_location_y"}


def test_a_position_frame_without_its_basic_location_dimensions_is_refused(solid, record):
    """The hole's position frame with hole_location_x and hole_location_y gone: the zone has no theoretically exact
    location to sit at (ISO 1101), so the frame is refused."""
    drawing = record.part.drawing.model_dump(mode="json", exclude_none=True)
    drawing["dimensions"] = [
        d for d in drawing["dimensions"] if d["id"] not in {"hole_location_x", "hole_location_y"}
    ]
    drawing = type(record.part.drawing).model_validate(drawing)
    with pytest.raises(DrawingRefused) as refused:
        annotations_from_record(drawing, resolve_features(solid, named_features(drawing)))
    assert [(f.code, f.message) for f in refused.value.findings] == [
        (
            "frame.location_undefined",
            "tolerance hole_position: basic dimensions from its datums do not fully define hole's theoretically "
            "exact location",
        ),
    ]


def test_one_basic_location_dimension_leaves_the_position_undefined(solid, record):
    drawing = record.part.drawing.model_dump(mode="json", exclude_none=True)
    drawing["dimensions"] = [d for d in drawing["dimensions"] if d["id"] != "hole_location_y"]
    drawing = type(record.part.drawing).model_validate(drawing)
    with pytest.raises(DrawingRefused) as refused:
        annotations_from_record(drawing, resolve_features(solid, named_features(drawing)))
    assert [f.code for f in refused.value.findings] == ["frame.location_undefined"]
