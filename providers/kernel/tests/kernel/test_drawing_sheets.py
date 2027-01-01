# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""A part drawn on several sheets (design-v8.8 §M6.4d; bead bhn-ap1t7; ``drawing/pages.py``): BRK-0001 with a view
on sheet 2, and with ``multi_sheet`` on a sheet too small for its views in one row, through kernel-build123d under a
host that negotiates ``multi-sheet``; the prototype's ``reference/skills/cad-drawings/tests/
test_view_planning.py:62-74,112-120``."""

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
from benchhand_contracts.models.drawing.sheet_schema import DrawingSheet  # noqa: E402
from benchhand_contracts.models.project.drawing_schema import ProjectPartDrawing, ProjectProductDrawing  # noqa: E402
from benchhand_kernel.drawing import checks, pages  # noqa: E402
from benchhand_kernel.drawing.compose import Asked, compose  # noqa: E402
from benchhand_kernel.drawing.primitives import Text  # noqa: E402
from benchhand_kernel.drawing.sheet import Sheet, painted_list  # noqa: E402
from benchhand_kernel.drawing.titleblock import Title  # noqa: E402
from provider_driver import FEATURES  # noqa: E402
from test_drawing import DATE, DEFAULTS, REVISION, TITLE, Built, _table, draw, refusal  # noqa: E402
from test_drawing import brk_0001 as brk_0001  # noqa: E402, F401  (the module's fixture)
from test_drawing_edgenote import FEATURES_HEAD  # noqa: E402
from test_drawing_frame import _fitted  # noqa: E402
from test_drawing_frame import shapes as shapes  # noqa: E402, F401  (the module's fixture)

MULTI = (*FEATURES, "multi-sheet")
"""A host that negotiates ``multi-sheet`` (provider/protocol 2.35.0)."""
SHEETS_HEAD: dict[str, Any] = FEATURES_HEAD | {
    "sheet": {"sizes": ["A3"], "scale": "1:2", "multi_sheet": True},
    "views": [v | ({"sheet": 2} if v["id"] == "section_mid" else {}) for v in FEATURES_HEAD["views"]],
}
"""The public part of the rc.12 drawing features (``FEATURES_HEAD``: its general note, its two own profiles and
notes above the title block) on two sheets: its section on sheet 2, on A3 at the 1:2 ``auto`` takes for it."""


def _on(table: dict[str, Any], **sheets: int) -> dict[str, Any]:
    """``table`` with each named view on the sheet given."""
    return table | {
        "views": [v | ({"sheet": sheets[v["id"]]} if v["id"] in sheets else {}) for v in table["views"]]
    }


def _compose(built: Built, table: dict[str, Any]) -> Sheet:
    entry = json.loads(built.features.read_text(encoding="utf-8"))["parts"]["BRK-0001"]["features"]
    title = Title("BRK-0001", TITLE["title"], TITLE["material"], TITLE["finish"], REVISION, DATE)
    asked = Asked(
        ProjectPartDrawing.model_validate(table),
        ProjectProductDrawing.model_validate(DEFAULTS),
        multi_sheet=True,
    )
    return compose(bd.import_step(str(built.step)), entry, asked, title)


def _inside(box: dict[str, float], width: float, height: float) -> bool:
    return 0 <= box["x0"] and 0 <= box["y0"] and box["x1"] <= width and box["y1"] <= height


def _texts(items: list[dict[str, Any]], owner: str, role: str) -> list[str]:
    return [i["text"] for i in items if i["kind"] == "text" and i["owner"] == owner and i["role"] == role]


@pytest.fixture(scope="module")
def two(brk_0001: Built) -> Sheet:  # noqa: F811
    """BRK-0001 with its view ``right`` on sheet 2."""
    return _compose(brk_0001, _on(_table("BRK-0001"), right=2))


def test_a_view_goes_on_its_sheet_named_and_each_sheet_numbered(two: Sheet) -> None:
    """:62-67: ``right`` is drawn on sheet 2, lettered with a reference arrow on the principal view ``front``, which
    sees its direction in its plane; each sheet's title block reads its number of two, and the sheet passes every
    check."""
    assert checks.check_sheet(two) == []
    assert two.count == 2
    assert [(v.plan.id, v.plan.sheet) for v in two.views.values()] == [("front", 1), ("top", 1), ("right", 2)]
    assert [(r.view, r.base, r.letter) for r in two.references] == [("right", "front", "D")]
    painted = painted_list(two)
    DrawingSheet.model_validate(painted)
    [further] = painted["sheets"]
    assert further["number"] == 2 and [v["id"] for v in further["views"]] == ["right"]
    assert [v["id"] for v in painted["views"]] == ["front", "top"]
    assert _texts(painted["items"], "sheet", "value") == ["1/2"]
    assert _texts(further["items"], "sheet", "value") == ["2/2"]
    assert _texts(further["items"], "view_right", "label") == ["D"], "the letter over the view, on its sheet"
    assert _texts(painted["items"], "view_right", "label") == ["D"], "the letter by its arrow, on sheet 1"
    width, height = painted["page"]["width_mm"], painted["page"]["height_mm"]
    for sheet in (painted, further):
        assert all(_inside(v["box"], width, height) for v in sheet["views"])
        assert all(_inside(i["box"], width, height) for i in sheet["items"] if "box" in i)


def test_the_notes_and_texture_stay_on_sheet_one(two: Sheet) -> None:
    """Sheet 1 alone holds the notes list; a further sheet paints its views, their annotations, a border and a
    title block."""
    notes = [p for p in two.annotations if isinstance(p, Text) and p.role == "note"]
    assert notes and {pages.page_of(p.box) for p in notes} == {1}
    further = painted_list(two)["sheets"][0]["items"]
    assert not [i for i in further if i["role"] == "note"]


def test_a_dimension_stands_once_in_the_whole_drawing(two: Sheet) -> None:
    """One placer gives each dimension one view of the whole drawing: every table dimension paints one value, on
    one of the two sheets."""
    painted = painted_list(two)
    items = painted["items"] + painted["sheets"][0]["items"]
    for dimension in _table("BRK-0001")["dimensions"]:
        assert len(_texts(items, dimension["id"], "value")) == 1, dimension["id"]


@pytest.mark.parametrize(
    ("sheets", "expected"),
    [
        ({"front": 2}, "view front: the principal view is on sheet 2, not sheet 1"),
        ({"right": 3}, "the drawing's views fill sheets [1, 3]; number them 1 to 2"),
    ],
    ids=["principal-off-sheet-one", "gap"],
)
def test_the_principal_is_on_sheet_one_and_the_sheets_have_no_gaps(
    brk_0001: Built,  # noqa: F811
    tmp_path: Path,
    sheets: dict[str, int],
    expected: str,
) -> None:
    """:69-74, through the provider under a host that negotiates ``multi-sheet``."""
    result = draw(tmp_path, "BRK-0001", brk_0001, _on(_table("BRK-0001"), **sheets), features=MULTI)
    assert refusal(result) == [("drawing.table_invalid", expected)]


def test_views_that_find_no_room_go_to_the_next_sheet(brk_0001: Built, tmp_path: Path) -> None:  # noqa: F811
    """:112-120: at 2:1 the views don't fit A4 in one row, nor with a view relieved; with ``multi_sheet`` the last
    views go on to further sheets, each named there, before a larger sheet would be tried, and the reply holds every
    sheet."""
    table = _table("BRK-0001") | {"sheet": {"sizes": ["A4"], "scale": "2:1", "multi_sheet": True}}
    result = draw(tmp_path, "BRK-0001", brk_0001, table, features=MULTI)
    assert result["coverage"]["status"] == "pass", result["output"]["values"].get("findings")
    painted = result["output"]["values"]["sheet"]
    DrawingSheet.model_validate(painted)
    assert painted["page"]["size"] == "A4" and painted["scale"] == "2:1"
    assert painted["views"][0]["id"] == "front"
    further = painted["sheets"]
    count = 1 + len(further)
    assert count >= 2
    for index, sheet in enumerate([painted, *further], start=1):
        assert _texts(sheet["items"], "sheet", "value") == [f"{index}/{count}"]
    moved = [v["id"] for sheet in further for v in sheet["views"]]
    for view in moved:
        assert _texts([i for s in further for i in s["items"]], f"view_{view}", "label"), view


def test_a_host_without_multi_sheet_keeps_the_one_sheet_refusal(brk_0001: Built, tmp_path: Path) -> None:  # noqa: F811
    """A 2.34.0 host offers no ``multi-sheet``, so a view on sheet 2 is what the layer can't draw for it."""
    result = draw(tmp_path, "BRK-0001", brk_0001, _on(_table("BRK-0001"), right=2))
    assert refusal(result) == [
        (
            "drawing.unsupported",
            "view right: sheet 2: the sheet draws one sheet for a host that doesn't negotiate multi-sheet",
        )
    ]


def test_the_head_s_section_goes_on_sheet_two_with_its_plane_on_sheet_one(shapes: dict[str, Any]) -> None:  # noqa: F811
    """About 70 s: the head's section is drawn on sheet 2, packed from its top left, while its cutting-plane line and
    letters stay on the parent view on sheet 1; the notes stay on sheet 1 and the drawing passes every check."""
    sheet = _fitted(shapes, "LMP-0004", SHEETS_HEAD, multi_sheet=True)
    assert checks.check_sheet(sheet) == []
    assert sheet.count == 2 and [(s.id, s.view.plan.sheet) for s in sheet.sections] == [("section_mid", 2)]
    assert all(v.plan.sheet == 1 for v in sheet.views.values())
    painted = painted_list(sheet)
    DrawingSheet.model_validate(painted)
    [further] = painted["sheets"]
    assert [v["id"] for v in further["views"]] == ["section_mid"]
    assert [s["view"] for s in further["sections"]] == ["section_mid"] and "sections" not in painted
    marks = [i for i in painted["items"] if i["role"] == "section" and i["owner"] == "section_mid"]
    assert marks, "the cutting-plane line on its parent view, on sheet 1"
    assert [i for i in further["items"] if i["role"] == "section"], "the view's label A-A, on sheet 2"
