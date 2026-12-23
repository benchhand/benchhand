# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The part sheet painter (design-v8.7 §10 Part sheets, Paint; §14 M4.12a; bead bhn-hdcaj.29): ``paint_sheet`` sets
``sheet.json`` as a PDF, PDF/A-3a with PDF/UA-1 and the list attached, refusing a missing glyph, a text or image that
Typst measures otherwise than the list's box, and any Typst warning.

``fixtures/BRK-0001.sheet.json`` is the painted list that M4.11's ``draw_sheet`` returns for ``bracket-sheet``'s
BRK-0001 (build123d, A3 at 2:1, three views, 15 title block fields), written out with ``sheet_text``. The tests change
that list in one place each, so a refusal is the change's. The PDF profiles are checked here by their markers; veraPDF
validated the bytes of the fixture's PDF once, by hand (docs/phases/m4-12a-sheet-painter.md). Tests that need a hook
into Typst call ``paint_in_process``; the others go through ``paint_sheet``, which renders in a child process."""

from __future__ import annotations

import copy
import json
import os
import re
import zlib
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
import typst
from benchhand_contracts.models.drawing.sheet_schema import SheetFinding
from benchhand_core.drawing import RenderLimits, SheetRefusedError, paint_in_process, paint_sheet, sheet_text
from benchhand_core.drawing import paint as paint_module
from benchhand_core.drawing.guard import MAX_SVG_BYTES, svg_findings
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
        paint_in_process(sheet)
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


def _text(sheet: dict[str, Any], owner: str) -> dict[str, Any]:
    return next(i for i in sheet["items"] if i["kind"] == "text" and i["owner"] == owner)


def _moved(item: dict[str, Any], x0: float, y0: float) -> None:
    """Translate the text's box so its top-left corner is at (x0, y0), leaving its size."""
    box = item["box"]
    width, height = box["x1"] - box["x0"], box["y1"] - box["y0"]
    box.update(x0=x0, y0=y0, x1=x0 + width, y1=y0 + height)


def test_a_text_box_translated_off_the_page_refuses_the_sheet(sheet: dict[str, Any]) -> None:
    """Typst measures a text unplaced, so an equal-sized box anywhere passes the cross-check: the page bounds it."""
    changed = _changed(sheet)
    diameter = _text(changed, "hole_diameter")
    assert diameter["text"] == "\u23006"
    _moved(diameter, changed["page"]["width_mm"] + 10, diameter["box"]["y0"])
    with pytest.raises(SheetRefusedError) as refused:
        paint_sheet(changed)
    assert _codes(refused) == ["sheet.outside"]
    assert "hole_diameter" in refused.value.findings[0].message


def test_a_text_box_translated_onto_another_dimension_s_text_refuses_the_sheet(sheet: dict[str, Any]) -> None:
    changed = _changed(sheet)
    anchor = _text(changed, "length")["box"]
    _moved(_text(changed, "hole_diameter"), anchor["x0"], anchor["y0"])
    with pytest.raises(SheetRefusedError) as refused:
        paint_sheet(changed)
    assert _codes(refused) == ["overlap.annotation"]
    assert "hole_diameter" in refused.value.findings[0].message


def test_a_text_box_translated_across_an_annotation_line_refuses_the_sheet(sheet: dict[str, Any]) -> None:
    changed = _changed(sheet)
    line = next(i for i in changed["items"] if i["kind"] == "line" and i["role"] == "dimension")
    middle = [(line["a"][k] + line["b"][k]) / 2 for k in (0, 1)]
    _moved(_text(changed, "hole_diameter"), middle[0], middle[1] - 1.75)
    with pytest.raises(SheetRefusedError) as refused:
        paint_in_process(changed)
    assert "overlap.line" in _codes(refused)


def test_two_views_closer_than_5_mm_refuse_the_sheet(sheet: dict[str, Any]) -> None:
    changed = _changed(sheet)
    front, other = changed["views"][0]["box"], changed["views"][2]["box"]
    shift = (front["x0"] - 4.0) - other["x1"]
    other["x0"], other["x1"] = other["x0"] + shift, other["x1"] + shift
    with pytest.raises(SheetRefusedError) as refused:
        paint_in_process(changed)
    assert "overlap.view" in _codes(refused)


def test_a_title_block_field_that_differs_from_its_painted_value_refuses_the_sheet(
    sheet: dict[str, Any],
) -> None:
    """The PDF's date comes from the fields and the page shows the painted item: they must agree."""
    changed = _changed(sheet)
    date = next(f for f in changed["fields"] if f["key"] == "date_of_issue")
    assert date["value"] == "2026-12-23"
    date["value"] = "2026-12-24"
    with pytest.raises(SheetRefusedError) as refused:
        paint_sheet(changed)
    assert _codes(refused) == ["sheet.field_mismatch"]
    assert "date_of_issue" in refused.value.findings[0].message


def test_a_field_with_no_painted_value_refuses_the_sheet(sheet: dict[str, Any]) -> None:
    changed = _changed(sheet)
    changed["items"] = [i for i in changed["items"] if not (i["kind"] == "text" and i["owner"] == "material")]
    with pytest.raises(SheetRefusedError) as refused:
        paint_in_process(changed)
    assert _codes(refused) == ["sheet.field_mismatch"]


def test_the_pdf_attaches_the_snapshot_that_was_measured_even_when_the_caller_changes_the_list(
    sheet: dict[str, Any], monkeypatch: pytest.MonkeyPatch
) -> None:
    """The caller's object changes after the image query, the last measure. The PDF still attaches, and paints, the list
    that was validated and measured."""
    changed = _changed(sheet)
    original = sheet_text(changed)
    real = typst.Compiler.query

    def query_then_widen(compiler: typst.Compiler, selector: str, *args: Any, **kwargs: Any) -> Any:
        answer = real(compiler, selector, *args, **kwargs)
        if selector == "<image-sizes>":
            _first_text(changed)["box"]["x1"] += 0.5
        return answer

    monkeypatch.setattr(typst.Compiler, "query", query_then_widen)
    attached = _attachment(paint_in_process(changed))
    assert sheet_text(changed) != original  # the hook ran
    assert attached.decode("utf-8") == original


@pytest.mark.parametrize(
    "svg",
    [
        '<svg xmlns="http://www.w3.org/2000/svg"><image href="sheet.typ" width="1" height="1"/></svg>',
        '<svg xmlns="http://www.w3.org/2000/svg" xmlns:xlink="http://www.w3.org/1999/xlink"><image xlink:href="/etc/passwd"/></svg>',
        '<svg xmlns="http://www.w3.org/2000/svg"><path fill="url(other.svg#a)"/></svg>',
        '<svg xmlns="http://www.w3.org/2000/svg"><style>@import "sheet.typ";</style></svg>',
        '<!DOCTYPE svg [<!ENTITY x SYSTEM "sheet.typ">]><svg xmlns="http://www.w3.org/2000/svg"/>',
    ],
    ids=["href", "xlink-href", "url", "import", "doctype"],
)
def test_a_view_svg_that_loads_a_file_refuses_the_sheet(sheet: dict[str, Any], svg: str) -> None:
    changed = _changed(sheet)
    changed["views"][0]["svg"] = svg
    with pytest.raises(SheetRefusedError) as refused:
        paint_sheet(changed)
    assert _codes(refused) == ["sheet.svg_external"]
    assert "front" in refused.value.findings[0].message


def test_a_view_svg_that_refers_only_to_its_own_ids_is_not_refused_as_external(sheet: dict[str, Any]) -> None:
    own = (
        '<?xml version="1.0"?><svg xmlns="http://www.w3.org/2000/svg"><defs><linearGradient id="a"/></defs>'
        '<path fill="url(#a)"/><use href="#a"/></svg>'
    )
    changed = _changed(sheet)
    changed["views"][0]["svg"] = own
    assert svg_findings(changed) == []
    assert svg_findings(sheet) == []


def _padded(sheet: dict[str, Any], views: int, size: int) -> dict[str, Any]:
    changed = _changed(sheet)
    view = changed["views"][0]
    view["svg"] = view["svg"].replace("</svg>", "<!--" + "x" * size + "--></svg>")
    changed["views"] = [dict(view, id=f"v{n}") for n in range(views)]
    return changed


def test_the_svg_of_all_views_together_is_bounded(sheet: dict[str, Any]) -> None:
    """Each view is within the contract's 4 MiB, and five of them are over the painter's total."""
    changed = _padded(sheet, 5, 3_600_000)
    assert len(changed["views"][0]["svg"]) < 4 * 1024 * 1024
    assert 5 * len(changed["views"][0]["svg"]) > MAX_SVG_BYTES
    with pytest.raises(SheetRefusedError) as refused:
        paint_sheet(changed)
    assert _codes(refused) == ["sheet.over_budget"]


def test_the_text_of_the_sheet_is_bounded(sheet: dict[str, Any]) -> None:
    with pytest.raises(SheetRefusedError) as refused:
        paint_sheet(_padded(sheet, 8, 3_900_000))
    assert _codes(refused) == ["sheet.over_budget"]


def test_a_page_side_over_the_bound_refuses_the_sheet(sheet: dict[str, Any]) -> None:
    changed = _changed(sheet)
    changed["page"]["width_mm"] = 1200.5
    with pytest.raises(SheetRefusedError) as refused:
        paint_sheet(changed)
    assert _codes(refused) == ["sheet.over_budget"]


def test_a_nan_in_the_list_refuses_the_sheet(sheet: dict[str, Any]) -> None:
    changed = _changed(sheet)
    _first_text(changed)["size_mm"] = float("nan")
    with pytest.raises(SheetRefusedError) as refused:
        paint_sheet(changed)
    assert _codes(refused) == ["sheet.invalid"]


def test_a_render_past_its_deadline_is_refused_and_its_child_is_gone(
    sheet: dict[str, Any], monkeypatch: pytest.MonkeyPatch
) -> None:
    killed: list[int] = []
    real = os.killpg

    def spy(pid: int, sig: int) -> None:
        killed.append(pid)
        real(pid, sig)

    monkeypatch.setattr(paint_module.os, "killpg", spy)
    with pytest.raises(SheetRefusedError) as refused:
        paint_sheet(sheet, RenderLimits(timeout_s=0.01))
    assert _codes(refused) == ["sheet.render_limit"]
    assert len(killed) == 1
    with pytest.raises(ProcessLookupError):
        os.kill(killed[0], 0)


def test_a_render_past_its_memory_limit_is_refused(sheet: dict[str, Any]) -> None:
    with pytest.raises(SheetRefusedError) as refused:
        paint_sheet(sheet, RenderLimits(memory_bytes=48 * 1024 * 1024))
    assert _codes(refused) == ["sheet.render_limit"]


@pytest.mark.parametrize("reply", [b"", b"[]", b'{"pdf": "not base64!"}', b'{"findings": [{"code": 1}]}'])
def test_an_unreadable_reply_of_the_child_is_refused(reply: bytes) -> None:
    with pytest.raises(SheetRefusedError) as refused:
        paint_module._reply(0, reply, b"")
    assert _codes(refused) == ["sheet.render_limit"]


def test_a_child_that_ended_badly_is_refused_with_its_last_words() -> None:
    with pytest.raises(SheetRefusedError) as refused:
        paint_module._reply(-9, b"", b"Killed")
    assert _codes(refused) == ["sheet.render_limit"]
    assert "Killed" in refused.value.findings[0].message


_TEXT_OBJECT = re.compile(
    rb"q ([-\d. e]+) cm/c\d+ cs 0 scn\s*BT 0 Tr/f\d+ [\d.]+ Tf 1 0 0 -1 0 0 Tm\[?((?:\((?:\\.|[^\\)])*\))+)\]?T[jJ]",
    re.DOTALL,
)
_ESCAPE = re.compile(rb"\\([0-7]{1,3}|.)", re.DOTALL)
_POINT_MM = 25.4 / 72


def _glyphs(run: bytes) -> int:
    """The glyphs of a PDF string run: its bytes, after escapes, two to a glyph."""
    strings = re.findall(rb"\(((?:\\.|[^\\)])*)\)", run)
    return sum(len(_ESCAPE.sub(b"x", each)) for each in strings) // 2


def _text_objects(pdf: bytes, height_mm: float) -> list[tuple[bool, float, float, int]]:
    """Each text of the PDF's page content: whether it is turned a quarter, its origin on the sheet in mm (from the
    top-left corner, y down) and its glyph count."""
    found = []
    for stream in re.finditer(rb"stream\r?\n", pdf):
        body = pdf[stream.end() :]
        try:
            content = zlib.decompress(body[: body.find(b"endstream")])
        except zlib.error:
            continue
        for text in _TEXT_OBJECT.finditer(content):
            _, b, _, _, e, f = (float(v) for v in text.group(1).split())
            found.append((b == 1.0, e * _POINT_MM, height_mm - f * _POINT_MM, _glyphs(text.group(2))))
    return found


def test_each_rotated_text_is_in_the_pdf_at_its_box_turned_a_quarter(
    pdf: bytes, sheet: dict[str, Any]
) -> None:
    """Typst measures a rotated text unplaced, so only the PDF shows that it is painted, turned, in its box."""
    rotated = [i for i in sheet["items"] if i["kind"] == "text" and i["rotated"]]
    objects = [o for o in _text_objects(pdf, sheet["page"]["height_mm"]) if o[0]]
    assert len(rotated) == len(objects) == 4
    for item in rotated:
        box = item["box"]
        at = [
            o
            for o in objects
            if box["x0"] - 1 <= o[1] <= box["x1"] + 1 and box["y0"] - 1 <= o[2] <= box["y1"] + 1
        ]
        assert [o[3] for o in at] == [len(item["text"])], item["text"]
