# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""A light ring with a pocket, drawn as the rc.11 walkthrough's agent asked for one (beads bhn-y9xhv and bhn-jgkqe).

The ring is synthetic, built here with build123d: a flat ring with two bolt ears, a window bore through its bed and a
wider pocket above the window's lip. The table has the section through the pocket and a clearance note the core adds
for an interface fit. The pocket lies inside the ring, so no orthographic view sees it, and its lip and height have no
room on the views at 2:1: without the section each note on the pocket and each of those dimensions is refused."""

from __future__ import annotations

import math
import os
from typing import Any

import pytest
from benchhand_kernel import adapters

SUITE = os.environ.get("BENCHHAND_KERNEL_SUITE", "")
if SUITE not in adapters.KERNELS:
    pytest.fail("run this suite through `task kernel-test -- cadquery|build123d`", pytrace=False)
if SUITE != "build123d":
    pytest.skip("draw_sheet is kernel-build123d's", allow_module_level=True)

import build123d as bd  # noqa: E402
from benchhand_contracts.models.project.drawing_schema import (  # noqa: E402
    ProjectPartDrawing,
    ProjectProductDrawing,
)
from benchhand_kernel.drawing.compose import Asked, draw_sheet  # noqa: E402
from benchhand_kernel.drawing.findings import DrawingRefused  # noqa: E402
from benchhand_kernel.drawing.titleblock import Title  # noqa: E402

OUTER_R, POCKET_R, WINDOW_R = 22.5, 20.0, 18.5
"""The ring's outer radius, the pocket's, and the narrower window's through the bed (mm)."""
BED_Z, LIP_Z, BACK_Z = -1.2, 0.0, 5.5
"""The bed face, the lip (the pocket's floor, the window's top) and the back face (mm)."""
EAR_X, EAR_HALF_W, EAR_HOLE_R = 27.0, 4.5, 1.7
"""Each ear's hole centre on X, the ears' half width on Y and the holes' radius (mm)."""
EAR_HOLE_NORMAL = (math.cos(math.radians(-70.0)), math.sin(math.radians(-70.0)), 0.0)
"""The inward normal at the point each ear hole's locator names, on the hole's far side from the axis."""

DEFAULTS = ProjectProductDrawing.model_validate(
    {
        "definition": "model_and_drawing",
        "projection": "first_angle",
        "general_tolerance_policy": "fdm_general",
        "standards": {"dimensioning": "ISO 129-1", "tolerancing": "ISO 1101"},
        "default_sheet": {"sizes": ["A3"]},
        "tolerance_policies": {
            "fdm_general": {
                "kind": "standard",
                "standard": "ISO 2768-1:1989",
                "class": "c",
                "applies_to": ["fdm"],
            }
        },
    }
)
CLEARANCE = {"kind": "general", "text": "IF-001: 0.3 mm clearance to LENS-01 rim", "reference": "pocket"}
SECTION = {"id": "section_a", "kind": "section", "through": ["pocket"]}
TITLE = Title("RING-01", "Light ring", "PETG", "As printed", "0.11.0", "2027-01-01")


def _table(*, section: bool = True, notes: tuple[dict[str, Any], ...] = (CLEARANCE,)) -> dict[str, Any]:
    views = [
        {"id": "front", "kind": "orthographic", "normal_to": "ear_side"},
        {"id": "top", "kind": "orthographic", "normal_to": "back_face"},
    ]
    return {
        "type": "detail",
        "tolerance_policy": "fdm_general",
        "views": [*views, SECTION] if section else views,
        "dimensions": [
            {"id": "height", "operation": "plane_separation", "features": ["bed_face", "back_face"]},
            {"id": "lip", "operation": "plane_separation", "features": ["bed_face", "lip"]},
            {"id": "pocket_d", "operation": "diameter", "features": ["pocket"]},
            {"id": "window_d", "operation": "diameter", "features": ["window"]},
            {"id": "ear_d", "operation": "diameter", "features": ["ear_hole_a"]},
        ],
        "notes": [{"kind": "finish", "text": "Print with the lip down, without supports."}, *notes],
        "sheet": {"sizes": ["A3", "A2"], "orientation": "landscape", "scale": "2:1"},
    }


def _cylinder(radius: float, bottom: float, top: float, mode: bd.Mode = bd.Mode.ADD) -> None:
    bd.Cylinder(radius, top - bottom, align=(bd.Align.CENTER, bd.Align.CENTER, bd.Align.MIN), mode=mode)


def _ring_shape() -> bd.Part:
    with bd.BuildPart() as part:
        with bd.Locations((0, 0, BED_Z)):
            _cylinder(OUTER_R, BED_Z, BACK_Z)
            with bd.Locations((-EAR_X / 2, 0, 0), (EAR_X / 2, 0, 0)):
                bd.Box(
                    EAR_X,
                    2 * EAR_HALF_W,
                    BACK_Z - BED_Z,
                    align=(bd.Align.CENTER, bd.Align.CENTER, bd.Align.MIN),
                )
            with bd.Locations((-EAR_X, 0, 0), (EAR_X, 0, 0)):
                _cylinder(EAR_HALF_W, BED_Z, BACK_Z)
                _cylinder(EAR_HOLE_R, BED_Z, BACK_Z, bd.Mode.SUBTRACT)
            _cylinder(WINDOW_R, BED_Z, BACK_Z, bd.Mode.SUBTRACT)
        with bd.Locations((0, 0, LIP_Z)):
            _cylinder(POCKET_R, LIP_Z, BACK_Z, bd.Mode.SUBTRACT)
    return part.part


def _patch(
    support: str, point: tuple[float, float, float], normal: tuple[float, float, float]
) -> dict[str, Any]:
    return {"support_type": support, "point_mm": list(point), "normal": list(normal)}


def _feature(kind: str, *patches: dict[str, Any]) -> dict[str, Any]:
    return {"kind": kind, "locator": {"patches": list(patches)}, "source": "drawing_features"}


def _bore(radius: float, centre_x: float, z: float, degrees: float) -> dict[str, Any]:
    """A bore's patch at ``degrees`` round its axis, at ``centre_x`` on X, with the normal into the hole."""
    c, s = math.cos(math.radians(degrees)), math.sin(math.radians(degrees))
    return _feature("bore", _patch("cylinder", (centre_x + radius * c, radius * s, z), (-c, -s, 0.0)))


def _ring_features() -> dict[str, Any]:
    ear_hole_offset = (-EAR_HOLE_R * EAR_HOLE_NORMAL[0], -EAR_HOLE_R * EAR_HOLE_NORMAL[1], 3.0)
    ear_side_y = -EAR_HALF_W
    return {
        "back_face": _feature(
            "plane_face", _patch("plane", (0.0, -(POCKET_R + OUTER_R) / 2, BACK_Z), (0, 0, 1))
        ),
        "bed_face": _feature(
            "plane_face", _patch("plane", (0.0, -(WINDOW_R + OUTER_R) / 2, BED_Z), (0, 0, -1))
        ),
        "lip": _feature("plane_face", _patch("plane", (0.0, -(WINDOW_R + POCKET_R) / 2, LIP_Z), (0, 0, 1))),
        "pocket": _bore(POCKET_R, 0.0, (LIP_Z + BACK_Z) / 2, 40.0),
        "window": _bore(WINDOW_R, 0.0, (BED_Z + LIP_Z) / 2, 110.0),
        "ear_hole_a": _feature(
            "bore",
            _patch("cylinder", (-EAR_X + ear_hole_offset[0], ear_hole_offset[1], 3.0), EAR_HOLE_NORMAL),
        ),
        "ear_hole_b": _feature(
            "bore", _patch("cylinder", (EAR_X + ear_hole_offset[0], ear_hole_offset[1], 3.0), EAR_HOLE_NORMAL)
        ),
        "ear_side": _feature(
            "plane_face",
            _patch("plane", (-(EAR_X + OUTER_R) / 2, ear_side_y, 3.0), (0, -1, 0)),
            _patch("plane", ((EAR_X + OUTER_R) / 2, ear_side_y, 3.0), (0, -1, 0)),
        ),
    }


@pytest.fixture(scope="module")
def ring() -> tuple[bd.Shape, dict[str, Any]]:
    return _ring_shape(), _ring_features()


def _draw(ring: tuple[bd.Shape, dict[str, Any]], table: dict[str, Any], *, multi_sheet: bool = False) -> Any:
    shape, features = ring
    asked = Asked(ProjectPartDrawing.model_validate(table), DEFAULTS, multi_sheet=multi_sheet)
    return draw_sheet(shape, features, asked, TITLE)


def test_a_section_through_the_pocket_sees_it_and_holds_the_sizes_the_views_have_no_room_for(
    ring: tuple[bd.Shape, dict[str, Any]],
) -> None:
    """Bead bhn-y9xhv: the clearance note's flag stands on section A-A, which sees the pocket on its kept side, and
    lip and height, which the orthographic views have no room for at 2:1, go to the section. The sheet draws with
    every dimension and the 0.3 mm fit's note, on A3."""
    sheet = _draw(ring, _table())

    assert (sheet.size, sheet.scale, [each.id for each in sheet.sections]) == ("A3", "2:1", ["section_a"])
    (flag,) = sheet.model.flags
    assert (flag.feature, flag.views) == ("pocket", ("section_a",))
    assert {"height", "lip"} <= {each.id for each in sheet.dimensions if each.view == "section_a"}


def test_every_note_no_view_sees_is_refused_in_one_pass(ring: tuple[bd.Shape, dict[str, Any]]) -> None:
    """Bead bhn-jgkqe: without the section, each note whose feature no view sees is refused together, not the first
    alone."""
    second = {**CLEARANCE, "text": "IF-009: 0.5 mm clearance to LENS-01 rim"}
    with pytest.raises(DrawingRefused) as unseen:
        _draw(ring, _table(section=False, notes=(CLEARANCE, second)))
    assert [(each.code, each.message) for each in unseen.value.findings] == [
        (
            "drawing.unsupported",
            "note 2: reference pocket: no view sees a face of it, so no flag can stand by it",
        ),
        (
            "drawing.unsupported",
            "note 3: reference pocket: no view sees a face of it, so no flag can stand by it",
        ),
    ]


def test_a_multi_sheet_part_reports_its_sheet_gap_and_every_unseen_note_in_one_pass(
    ring: tuple[bd.Shape, dict[str, Any]],
) -> None:
    """Beads bhn-jgkqe and bhn-ap1t7: on a multi-sheet part, a gap in the sheet numbers and each note no view sees
    are refused together, not the first alone."""
    table = _table(section=False)
    table["views"] = [table["views"][0], {**table["views"][1], "sheet": 3}]
    with pytest.raises(DrawingRefused) as refused:
        _draw(ring, table, multi_sheet=True)
    assert [(each.code, each.message) for each in refused.value.findings] == [
        ("drawing.table_invalid", "the drawing's views fill sheets [1, 3]; number them 1 to 2"),
        (
            "drawing.unsupported",
            "note 2: reference pocket: no view sees a face of it, so no flag can stand by it",
        ),
    ]


def test_every_dimension_with_no_room_is_refused_in_one_pass(ring: tuple[bd.Shape, dict[str, Any]]) -> None:
    """Bead bhn-jgkqe: without the section and with no note on the pocket, each dimension the views have no room for
    is refused together, not the first alone."""
    with pytest.raises(DrawingRefused) as unplaced:
        _draw(ring, _table(section=False, notes=()))
    assert [(each.code, each.message) for each in unplaced.value.findings] == [
        ("drawing.layout_unplaced", "dimension lip: no placement on its views passes the overlap lint"),
        ("drawing.layout_unplaced", "dimension height: no placement on its views passes the overlap lint"),
    ]
