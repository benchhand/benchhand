# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The part sheet painter (design-v8.7 §10 Part sheets, Paint; §14 M4.12a; bead bhn-hdcaj.29): ``paint_sheet`` sets
``sheet.json`` as a PDF, PDF/A-3a with PDF/UA-1 and the list attached, refusing a missing glyph, a text or image that
Typst measures otherwise than the list's box, and any Typst warning.

``fixtures/BRK-0001.sheet.json`` is the painted list that M4.11's ``draw_sheet`` returns for ``bracket-sheet``'s
BRK-0001 (build123d, A3 at 2:1, three views, 15 title block fields), written out with ``sheet_text``. The tests change
that list in one place each, so a refusal is the change's. The PDF profiles are checked here by their markers; veraPDF
validated the bytes of the fixture's PDF once, by hand (docs/phases/m4-12a-sheet-painter.md)."""

from __future__ import annotations

import copy
import json
import re
import zlib
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
import typst
from benchhand_contracts.models.drawing.sheet_schema import SheetFinding
from benchhand_core.drawing import SheetRefusedError, paint_sheet, sheet_text
from benchhand_core.drawing.paint import _text_findings

FIXTURE = Path(__file__).parent / "fixtures" / "BRK-0001.sheet.json"
ADVANCE_EM = 1233 / 2048
"""DejaVu Sans Mono's advance, which the layout's boxes are built from (contracts/drawing/sheet.tsp, ``font``)."""


@pytest.fixture(scope="module")
def sheet() -> dict[str, Any]:
    return json.loads(FIXTURE.read_text(encoding="utf-8"))  # type: ignore[no-any-return]


@pytest.fixture(scope="module")
def pdf(sheet: dict[str, Any]) -> bytes:
    return paint_sheet(sheet)


def _changed(sheet: dict[str, Any]) -> dict[str, Any]:
    return copy.deepcopy(sheet)


def _first_text(sheet: dict[str, Any]) -> dict[str, Any]:
    return next(item for item in sheet["items"] if item["kind"] == "text" and not item["rotated"])


def _codes(refused: pytest.ExceptionInfo[SheetRefusedError]) -> list[str]:
    return [finding.code for finding in refused.value.findings]


def _attachment(pdf: bytes) -> bytes:
    """The bytes of the one embedded file: its stream, inflated."""
    streams = re.findall(rb"/Length (\d+)/Type/EmbeddedFile/Filter/FlateDecode[^>]*>>>>\nstream\n", pdf)
    assert len(streams) == 1
    start = re.search(rb"/Type/EmbeddedFile/Filter/FlateDecode[^>]*>>>>\nstream\n", pdf)
    assert start is not None
    return zlib.decompress(pdf[start.end() : start.end() + int(streams[0])])


def test_the_pdf_is_pdf_a_3a_and_pdf_ua_1(pdf: bytes) -> None:
    """The XMP of the PDF names both profiles, and Typst only writes them when its checks for them pass."""
    assert pdf.startswith(b"%PDF-")
    assert b"<pdfaid:part>3</pdfaid:part>" in pdf
    assert b"<pdfaid:conformance>A</pdfaid:conformance>" in pdf
    assert b"<pdfuaid:part>1</pdfuaid:part>" in pdf


def test_the_pdf_attaches_sheet_json_equal_to_its_painted_list(pdf: bytes, sheet: dict[str, Any]) -> None:
    assert b"(sheet.json)" in pdf
    attached = _attachment(pdf)
    assert attached.decode("utf-8") == sheet_text(sheet)
    assert json.loads(attached) == sheet


def test_the_pdf_carries_the_date_of_issue_and_no_wall_clock_time(pdf: bytes, sheet: dict[str, Any]) -> None:
    """The title block says 2026-12-23, so that is the document's date, and a second paint gives the same bytes."""
    assert b"<xmp:CreateDate>2026-12-23T00:00:00Z" in pdf
    assert b"D:20261223000000Z" in pdf
    assert paint_sheet(sheet) == pdf


def test_a_missing_glyph_refuses_the_sheet(sheet: dict[str, Any]) -> None:
    """U+2316, the position symbol, isn't in DejaVu Sans Mono: a PNG would draw it as a box, and PDF/A refuses it."""
    text = "\u2316"
    width = len(text) * ADVANCE_EM * 3.5
    box = {"x0": 10.0, "y0": 10.0, "x1": 10.0 + width, "y1": 13.5}
    changed = _changed(sheet)
    changed["items"].append(
        {
            "kind": "text",
            "role": "note",
            "owner": "notes",
            "text": text,
            "size_mm": 3.5,
            "box": box,
            "rotated": False,
        }
    )
    with pytest.raises(SheetRefusedError) as refused:
        paint_sheet(changed)
    assert [(f.code, "\u2316" in f.message) for f in refused.value.findings] == [
        ("sheet.glyph_missing", True)
    ]


def test_a_text_that_typst_sets_wider_than_its_box_refuses_the_sheet(sheet: dict[str, Any]) -> None:
    changed = _changed(sheet)
    text = _first_text(changed)
    text["box"]["x1"] += 0.5
    with pytest.raises(SheetRefusedError) as refused:
        paint_sheet(changed)
    assert _codes(refused) == ["sheet.text_metrics"]
    assert repr(text["text"]) in refused.value.findings[0].message


def test_a_rotated_text_is_measured_with_its_sides_swapped(sheet: dict[str, Any]) -> None:
    """The list's box of a rotated text is its length down the sheet, so the box that fits is not the box that fails."""
    changed = _changed(sheet)
    rotated = next(item for item in changed["items"] if item["kind"] == "text" and item["rotated"])
    assert paint_sheet(changed)
    rotated["box"]["y1"] += 0.5
    with pytest.raises(SheetRefusedError) as refused:
        paint_sheet(changed)
    assert _codes(refused) == ["sheet.text_metrics"]


def test_a_text_box_within_a_micrometre_of_typst_s_measure_passes_and_beyond_two_does_not(
    sheet: dict[str, Any],
) -> None:
    """The tolerance is 0.001 mm on each side: 0.0005 mm passes and 0.002 mm refuses."""
    near = _changed(sheet)
    _first_text(near)["box"]["x1"] += 0.0005
    assert paint_sheet(near)
    far = _changed(sheet)
    _first_text(far)["box"]["x1"] += 0.002
    with pytest.raises(SheetRefusedError) as refused:
        paint_sheet(far)
    assert _codes(refused) == ["sheet.text_metrics"]


def test_a_view_image_that_typst_sets_taller_than_its_box_refuses_the_sheet(sheet: dict[str, Any]) -> None:
    changed = _changed(sheet)
    changed["views"][0]["box"]["y1"] += 1.0
    with pytest.raises(SheetRefusedError) as refused:
        paint_sheet(changed)
    assert _codes(refused) == ["sheet.image_metrics"]
    assert "'front'" in refused.value.findings[0].message


def test_a_count_of_measures_that_is_not_the_count_of_texts_refuses_the_sheet(sheet: dict[str, Any]) -> None:
    """An empty measure never reads as a pass: fewer measures than texts give one finding."""
    findings = _text_findings(sheet, [])
    assert [f.code for f in findings] == ["sheet.text_metrics"]
    assert "Typst measured 0 texts" in findings[0].message


def test_a_typst_warning_refuses_the_sheet(sheet: dict[str, Any], monkeypatch: pytest.MonkeyPatch) -> None:
    """No list makes Typst 0.15 warn, so the compiler's reply is replaced by one that does."""
    warning = SimpleNamespace(message="a warning of the test")  # what a TypstWarning of the wheel reads as
    real = typst.Compiler.compile_with_warnings

    def warns(self: typst.Compiler, *args: Any, **kwargs: Any) -> Any:
        output, _ = real(self, *args, **kwargs)
        return output, [warning]

    monkeypatch.setattr(typst.Compiler, "compile_with_warnings", warns)
    with pytest.raises(SheetRefusedError) as refused:
        paint_sheet(sheet)
    assert [(f.code, f.message) for f in refused.value.findings] == [
        ("sheet.typst_warning", "a warning of the test")
    ]


def test_a_view_that_is_not_an_svg_refuses_the_sheet(sheet: dict[str, Any]) -> None:
    changed = _changed(sheet)
    changed["views"][0]["svg"] = "<svg"
    with pytest.raises(SheetRefusedError) as refused:
        paint_sheet(changed)
    assert _codes(refused) == ["sheet.typst_error"]


def test_a_sheet_with_no_date_of_issue_refuses_the_sheet(sheet: dict[str, Any]) -> None:
    """PDF/A needs a document date, and the sheet's date is the only one the PDF may carry."""
    changed = _changed(sheet)
    changed["fields"] = [f for f in changed["fields"] if f["key"] != "date_of_issue"]
    with pytest.raises(SheetRefusedError) as refused:
        paint_sheet(changed)
    assert [(f.code, "document date is missing" in f.message) for f in refused.value.findings] == [
        ("sheet.typst_error", True)
    ]


@pytest.mark.parametrize(
    ("path", "value"),
    [
        (("format",), "benchhand.sheet/2"),
        (("page", "width_mm"), None),
        (("scale",), "2"),
        (("items", 0, "width_mm"), True),
        (("items", 0, "role"), "banner"),
        (("extra",), 1),
    ],
    ids=["format", "null", "scale", "bool-as-number", "role", "extra-key"],
)
def test_a_list_that_is_not_a_drawing_sheet_is_refused_before_any_render(
    sheet: dict[str, Any], path: tuple[str | int, ...], value: object
) -> None:
    """Held to the generated schema, so an explicit null or a bool for a number is refused, not dropped."""
    changed = _changed(sheet)
    target: Any = changed
    for step in path[:-1]:
        target = target[step]
    target[path[-1]] = value
    with pytest.raises(SheetRefusedError) as refused:
        paint_sheet(changed)
    assert _codes(refused) == ["sheet.invalid"]


def test_a_refusal_names_its_findings_as_contract_findings(sheet: dict[str, Any]) -> None:
    changed = _changed(sheet)
    changed["format"] = "x"
    with pytest.raises(SheetRefusedError) as refused:
        paint_sheet(changed)
    assert all(isinstance(f, SheetFinding) for f in refused.value.findings)
    assert str(refused.value).startswith("sheet.invalid: ")
