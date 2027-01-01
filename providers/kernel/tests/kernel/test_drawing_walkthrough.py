# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The rc.11 walkthrough's light ring, SCL-0005, drawn as its agent asked for it (beads bhn-y9xhv and bhn-jgkqe).

The fixture is the part's STEP and ``features.json`` from the walkthrough's own scratch build of 2027-01-01
(``fixtures/walkthrough-ring``), and the table is its ``[drawing]`` table with the section through the pocket and
the clearance note the core adds for IF-001, its 0.3 mm fit to the light. The pocket lies inside the ring, so no
orthographic view sees it, and its lip and height have no room on the views at 2:1: the agent deleted both
dimensions and the section and turned the fit into a contact, one refusal per build."""

from __future__ import annotations

import json
import os
from pathlib import Path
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

RING = Path(__file__).parents[1] / "fixtures" / "walkthrough-ring"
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
CLEARANCE = {"kind": "general", "text": "IF-001: 0.3 mm clearance to SCL-0006 rim", "reference": "pocket"}
SECTION = {"id": "section_a", "kind": "section", "through": ["pocket"]}
TITLE = Title("SCL-0005", "Light ring", "PETG", "As printed", "0.11.0", "2027-01-01")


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


@pytest.fixture(scope="module")
def ring() -> tuple[bd.Shape, dict[str, Any]]:
    shape = bd.import_step(str(RING / "SCL-0005.step"))
    features = json.loads((RING / "features.json").read_text(encoding="utf-8"))
    return shape, features["parts"]["SCL-0005"]["features"]


def _draw(ring: tuple[bd.Shape, dict[str, Any]], table: dict[str, Any]) -> Any:
    shape, features = ring
    return draw_sheet(shape, features, Asked(ProjectPartDrawing.model_validate(table), DEFAULTS), TITLE)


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


def test_every_refusal_of_a_sheet_comes_in_one_pass(ring: tuple[bd.Shape, dict[str, Any]]) -> None:
    """Bead bhn-jgkqe: without the section, each note whose feature no view sees is refused together, not the first
    alone; and with the notes gone, each dimension with no room is refused together."""
    second = {**CLEARANCE, "text": "IF-009: 0.5 mm clearance to SCL-0006 rim"}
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

    with pytest.raises(DrawingRefused) as unplaced:
        _draw(ring, _table(section=False, notes=()))
    assert [(each.code, each.message) for each in unplaced.value.findings] == [
        ("drawing.layout_unplaced", "dimension lip: no placement on its views passes the overlap lint"),
        ("drawing.layout_unplaced", "dimension height: no placement on its views passes the overlap lint"),
    ]
