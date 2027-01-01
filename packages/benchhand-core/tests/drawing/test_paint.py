# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The part sheet painter (design-v8.7 §10 Part sheets, Paint; §14 M4.12a; bead bhn-hdcaj.29): ``paint_sheet`` sets
``sheet.json`` as a PDF, PDF/A-3a with PDF/UA-1 and the list attached, refusing a missing glyph, a text or image that
Typst measures otherwise than the list's box, and any Typst warning.

``fixtures/BRK-0001.sheet.json`` is the painted list that M4.11's ``draw_sheet`` returns for ``bracket-sheet``'s
BRK-0001 (build123d, A3 at 2:1, three views, 15 title block fields), written out with ``sheet_text``. The tests change
that list in one place each, so a refusal is the change's. The PDF profiles are checked here by their markers; veraPDF
validated the bytes of the fixture's PDF once, by hand (docs/phases/m4-12a-sheet-painter.md).
``fixtures/BRK-0001-mixed.sheet.json`` is ``bracket-sheet-section``'s BRK-0001 with the 6 mm hole's detail at 5:1
before its section and the detail's own diameter dimension, on A2 (``test_drawing_section._mixed``), as M4.13's
``draw_sheet`` returns it. ``fixtures/BRK-0001-two-sheets.sheet.json`` is ``bracket-sheet``'s BRK-0001 with its view
``right`` on sheet 2, as ``draw_sheet`` returns it under a host that negotiates ``multi-sheet`` (bead bhn-ap1t7;
``test_drawing_sheets``): its ``sheets`` holds sheet 2. Tests that need a hook
into Typst call ``paint_in_process``; the others go through ``paint_sheet``, which renders in a child process."""

from __future__ import annotations

import base64
import copy
import io
import json
import os
import re
import resource
import subprocess
import sys
import time
import zlib
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
import typst
from benchhand_contracts.models.drawing.sheet_schema import SheetFinding
from benchhand_core import paint_worker
from benchhand_core.drawing import (
    RenderLimits,
    SheetRefusedError,
    paint_in_process,
    paint_sheet,
    sheet_text,
)
from benchhand_core.drawing import paint as paint_module
from benchhand_core.drawing.guard import MAX_SHEET_BYTES, MAX_SVG_BYTES, preflight, svg_findings
from benchhand_core.drawing.paint import _text_findings
from benchhand_provider.sheet_text import BOTTOM_MM, LEADING, LEFT_MM, fit_cell, normalised
from pdf_support import page_texts

FIXTURE = Path(__file__).parent / "fixtures" / "BRK-0001.sheet.json"
MIXED = Path(__file__).parent / "fixtures" / "BRK-0001-mixed.sheet.json"
TWO = Path(__file__).parent / "fixtures" / "BRK-0001-two-sheets.sheet.json"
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


def _title_cell(sheet: dict[str, Any]) -> dict[str, float]:
    title = _text(sheet, "title")
    return next(
        i["box"]
        for i in sheet["items"]
        if i["kind"] == "rect"
        and i["role"] == "cell"
        and i["box"]["x0"] <= title["box"]["x0"] <= i["box"]["x1"]
        and i["box"]["y0"] <= title["box"]["y0"] <= i["box"]["y1"]
    )


def _wrapped_title(
    sheet: dict[str, Any], lines: tuple[str, ...], size: float = 2.5, *, swapped: bool = False
) -> dict[str, Any]:
    """The sheet with its title painted on ``lines`` at ``size`` inside the Title cell, where the drawing provider
    places a value (``benchhand_provider.sheet_text``): the last line 0.8 mm above the cell's bottom. ``swapped``
    keeps the list's order but paints the first line below the second."""
    changed = _changed(sheet)
    title = _text(changed, "title")
    cell = _title_cell(changed)
    index = changed["items"].index(title)
    pitch, last = size * (1 + LEADING), cell["y1"] - BOTTOM_MM - size
    rows = list(range(len(lines)))[::-1] if swapped else list(range(len(lines)))
    painted = []
    for row, text in zip(rows, lines, strict=True):
        x0, y0 = cell["x0"] + LEFT_MM, last - (len(lines) - 1 - row) * pitch
        box = {"x0": x0, "y0": y0, "x1": x0 + len(text) * ADVANCE_EM * size, "y1": y0 + size}
        painted.append({**title, "text": text, "size_mm": size, "box": box})
    changed["items"][index : index + 1] = painted
    return changed


def _titled(sheet: dict[str, Any], value: str, painted: str) -> dict[str, Any]:
    """The sheet whose title field is ``value``, with ``painted`` set in the Title cell as the provider fits it."""
    cell = _title_cell(sheet)
    fitted = fit_cell(painted, cell["x1"] - cell["x0"], cell["y1"] - cell["y0"], 5.0)
    assert fitted is not None
    changed = _wrapped_title(sheet, fitted.lines, fitted.size)
    next(f for f in changed["fields"] if f["key"] == "title")["value"] = value
    return changed


def test_a_title_block_value_wrapped_onto_two_lines_in_its_cell_is_painted(sheet: dict[str, Any]) -> None:
    """The two lines joined by one space are the field's value, and both are in its one cell (bead bhn-it4fx)."""
    assert next(f for f in sheet["fields"] if f["key"] == "title")["value"] == "L-bracket 2 mm"
    assert paint_in_process(_wrapped_title(sheet, ("L-bracket", "2 mm"))).startswith(b"%PDF")


def test_two_painted_lines_that_don_t_join_to_the_field_s_value_refuse_the_sheet(
    sheet: dict[str, Any],
) -> None:
    with pytest.raises(SheetRefusedError) as refused:
        paint_in_process(_wrapped_title(sheet, ("L-bracket", "3 mm")))
    assert _codes(refused) == ["sheet.field_mismatch"]
    assert "title" in refused.value.findings[0].message


def test_two_lines_listed_in_order_but_painted_bottom_first_refuse_the_sheet(sheet: dict[str, Any]) -> None:
    """The PDF reads ``2 mm L-bracket``: the guard joins the lines as they read, top first (review r1, P2)."""
    with pytest.raises(SheetRefusedError) as refused:
        paint_in_process(_wrapped_title(sheet, ("L-bracket", "2 mm"), swapped=True))
    assert _codes(refused) == ["sheet.field_mismatch"]
    assert "['2 mm', 'L-bracket']" in refused.value.findings[0].message


def test_a_title_of_decomposed_accents_is_painted_once_normalized(sheet: dict[str, Any]) -> None:
    """45 ``e`` + U+0301 compose to 45 U+00E9, one cell each, which Typst measures as the box the fit gave; the same
    text left decomposed measures otherwise, which the build's normalization keeps from the painter (review r1, P1 2)."""
    decomposed = "e\u0301" * 45
    title = normalised(decomposed)
    assert len(title) == 45
    assert paint_in_process(_titled(sheet, title, title)).startswith(b"%PDF")
    with pytest.raises(SheetRefusedError) as refused:
        paint_in_process(_titled(sheet, decomposed, decomposed))
    assert "sheet.text_metrics" in _codes(refused)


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


def _run_worker_main(monkeypatch: pytest.MonkeyPatch, platform: str) -> list[tuple[int, int]]:
    """The ``(kind, soft limit)`` pairs that the worker's ``main`` sets on ``platform``, with no limit really set and
    no sheet painted."""
    calls: list[tuple[int, int]] = []
    fake = SimpleNamespace(
        RLIMIT_AS=resource.RLIMIT_AS,
        RLIMIT_CPU=resource.RLIMIT_CPU,
        RLIM_INFINITY=resource.RLIM_INFINITY,
        getrlimit=lambda kind: (0, resource.RLIM_INFINITY),
        setrlimit=lambda kind, pair: calls.append((kind, pair[0])),
    )
    stdout = io.StringIO()
    monkeypatch.setattr(
        paint_worker,
        "sys",
        SimpleNamespace(platform=platform, stdin=SimpleNamespace(buffer=io.BytesIO(b"{}")), stdout=stdout),
    )
    monkeypatch.setattr(paint_worker, "resource", fake)
    monkeypatch.setattr(paint_module, "render", lambda text: b"%PDF-")
    monkeypatch.setenv(paint_worker.MEMORY_ENV, str(6 * 1024**3))
    monkeypatch.setenv(paint_worker.CPU_ENV, "122")
    assert paint_worker.main() == 0
    assert "pdf" in json.loads(stdout.getvalue())
    return calls


def test_the_worker_limits_the_address_space_and_the_cpu_time_on_linux(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    assert _run_worker_main(monkeypatch, "linux") == [
        (resource.RLIMIT_AS, 6 * 1024**3),
        (resource.RLIMIT_CPU, 122),
    ]
    assert paint_module._resident_limit(RenderLimits()) is None


def test_the_worker_on_macos_sets_no_address_space_limit_which_the_kernel_refuses(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Darwin refuses ``RLIMIT_AS`` below the map's size, so the child would end with code 1 (bhn-4x22w): the CPU limit
    alone is set there, and the parent watches the resident size."""
    assert _run_worker_main(monkeypatch, "darwin") == [(resource.RLIMIT_CPU, 122)]
    assert paint_module._resident_limit(RenderLimits(memory_bytes=7)) == 7


def test_the_parent_reads_the_resident_size_of_a_running_process_and_none_of_one_that_is_gone() -> None:
    """The one real ``ps``: the platform's own flags and output."""
    resident = paint_module._resident_bytes(os.getpid())
    assert resident is not None
    assert 1024**2 < resident < 64 * 1024**3
    gone = subprocess.Popen([sys.executable, "-c", "pass"])  # noqa: S603
    gone.wait()
    assert paint_module._resident_bytes(gone.pid) is None


def _macos_parent(monkeypatch: pytest.MonkeyPatch, probe: Any, script: Path | None = None) -> list[int]:
    """Paint as on macOS: the parent reads the child's size with ``probe``, in place of ``ps``, and the child is
    ``script`` (a Python program that stands for the worker) when given. The pids the parent kills are returned."""
    monkeypatch.setattr(paint_worker, "limits_address_space", lambda platform=None: False)
    monkeypatch.setattr(paint_module, "_resident_bytes", probe)
    monkeypatch.setattr(paint_module, "_WATCH_S", 0.05)
    killed: list[int] = []
    real = os.killpg

    def spy(pid: int, sig: int) -> None:
        killed.append(pid)
        real(pid, sig)

    monkeypatch.setattr(paint_module.os, "killpg", spy)
    if script is not None:
        monkeypatch.setattr(paint_module, "sys", SimpleNamespace(executable=str(script)))
    return killed


def _worker(tmp_path: Path, body: str) -> Path:
    """A stand-in for the worker: an executable that ignores its arguments and runs ``body``, which may call
    ``reply()`` to write a valid reply."""
    script = tmp_path / "worker"
    script.write_text(
        f"#!{sys.executable}\n"
        "import base64, json, os, sys, time\n"
        "def reply():\n"
        "    sys.stdout.write(json.dumps({'pdf': base64.b64encode(b'%PDF-1.7 stand-in').decode()}))\n"
        "    sys.stdout.flush()\n"
        f"{body}\n"
    )
    script.chmod(0o755)
    return script


def test_on_macos_a_live_child_with_no_readable_size_is_refused_and_reaped_before_its_deadline(
    sheet: dict[str, Any], monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """Every read fails while the child lives, and it would later give a valid PDF: the monitor may not fall silent."""
    calls: list[int] = []
    killed = _macos_parent(
        monkeypatch, lambda pid, timeout=5.0: calls.append(pid), _worker(tmp_path, "time.sleep(30); reply()")
    )
    monkeypatch.setattr(paint_module, "_BLIND_S", 0.3)
    with pytest.raises(SheetRefusedError) as refused:
        paint_sheet(sheet, RenderLimits(timeout_s=60))
    assert _codes(refused) == ["sheet.render_limit"]
    assert "couldn't be read" in refused.value.findings[0].message
    assert len(calls) > 1
    assert len(killed) == 1
    with pytest.raises(ProcessLookupError):
        os.kill(killed[0], 0)


def test_on_macos_a_reading_over_the_limit_counts_though_the_child_ends_with_a_valid_pdf_before_the_check(
    sheet: dict[str, Any], monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """The read was of a living child; the child then ended cleanly, and its PDF may not be published."""

    def probe(pid: int, timeout: float = 5.0) -> int:
        time.sleep(0.5)  # a deliberately slow read: the stand-in has written its PDF and ended by now
        return 8 * 1024**3

    _macos_parent(monkeypatch, probe, _worker(tmp_path, "reply()"))
    with pytest.raises(SheetRefusedError) as refused:
        paint_sheet(sheet, RenderLimits(memory_bytes=6 * 1024**3))
    assert _codes(refused) == ["sheet.render_limit"]
    assert "passed its" in refused.value.findings[0].message


def test_on_macos_a_child_that_has_ended_is_no_failed_read(
    sheet: dict[str, Any], monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """A read that fails because the child is gone, after more than the blind time, refuses nothing."""

    def probe(pid: int, timeout: float = 5.0) -> None:
        time.sleep(0.5)  # a deliberately slow read that then fails, past the blind time

    _macos_parent(monkeypatch, probe, _worker(tmp_path, "reply()"))
    monkeypatch.setattr(paint_module, "_BLIND_S", 0.1)
    assert paint_sheet(sheet).startswith(b"%PDF-")


def test_on_macos_a_render_within_its_memory_limit_is_painted_and_its_size_was_read(
    sheet: dict[str, Any], monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    pids: list[int] = []

    def probe(pid: int, timeout: float = 5.0) -> int:
        pids.append(pid)
        return 1024**2

    _macos_parent(monkeypatch, probe, _worker(tmp_path, "time.sleep(0.3); reply()"))
    assert paint_sheet(sheet, RenderLimits(memory_bytes=6 * 1024**3)).startswith(b"%PDF-")
    assert len(pids) >= 2
    assert len(set(pids)) == 1


def test_the_size_is_read_on_the_clock_and_not_once_per_call(monkeypatch: pytest.MonkeyPatch) -> None:
    reads: list[int] = []

    def probe(pid: int, timeout: float = 5.0) -> int:
        reads.append(pid)
        return 1

    monkeypatch.setattr(paint_module, "_resident_bytes", probe)
    monkeypatch.setattr(paint_module, "_WATCH_S", 60.0)
    watch = paint_module._ResidentWatch(SimpleNamespace(pid=1, poll=lambda: None), 1024)  # type: ignore[arg-type]
    for _ in range(1000):
        watch.step(time.monotonic() + 60)
    assert reads == [1]


def test_the_size_is_read_with_no_more_time_than_the_deadline_leaves_and_until_the_child_ends(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """After the pipes end the child may live on, and is still watched; a read started near the deadline is short."""
    timeouts: list[float] = []

    def probe(pid: int, timeout: float = 5.0) -> int:
        timeouts.append(timeout)
        return 1024**2

    monkeypatch.setattr(paint_module, "_resident_bytes", probe)
    monkeypatch.setattr(paint_module, "_WATCH_S", 0.05)
    code = "import os, time; os.close(1); os.close(2); time.sleep(1.0)"
    with subprocess.Popen(  # noqa: S603
        [sys.executable, "-c", code], stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE
    ) as process:
        try:
            paint_module._exchange(process, b"", 30.0, resident_limit=1024**3)
        finally:
            paint_module._reap(process)
    assert len(timeouts) >= 5
    assert max(timeouts) <= 5.0
    timeouts.clear()
    with subprocess.Popen(  # noqa: S603
        [sys.executable, "-c", "import time; time.sleep(30)"],
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
    ) as process:
        try:
            with pytest.raises(subprocess.TimeoutExpired):
                paint_module._exchange(process, b"", 0.4, resident_limit=1024**3)
        finally:
            paint_module._reap(process)
    assert timeouts
    assert max(timeouts) <= 0.4


def test_a_child_past_its_resident_limit_is_refused_while_it_runs_and_the_caller_reaps_it(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(paint_module, "_resident_bytes", lambda pid, timeout=5.0: 8 * 1024**3)
    with subprocess.Popen(  # noqa: S603
        [sys.executable, "-c", "import time; time.sleep(60)"],
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        start_new_session=True,
    ) as process:
        try:
            with pytest.raises(SheetRefusedError) as refused:
                paint_module._exchange(process, b"", 30.0, resident_limit=6 * 1024**3)
            assert process.poll() is None  # the caller reaps it, as ``_child`` does
        finally:
            paint_module._reap(process)
    assert _codes(refused) == ["sheet.render_limit"]
    assert "resident memory" in refused.value.findings[0].message


def test_the_last_words_of_a_child_that_ended_badly_are_kept_past_a_traceback() -> None:
    tail = "Traceback (most recent call last):\n" + "  File x, line 1\n" * 40 + "ValueError: the last word"
    with pytest.raises(SheetRefusedError) as refused:
        paint_module._reply(1, b"", tail.encode())
    message = refused.value.findings[0].message
    assert message.endswith("ValueError: the last word")
    assert "Traceback (most recent call last)" in message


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


def _insert_annotation(sheet: dict[str, Any], item: dict[str, Any]) -> dict[str, Any]:
    """The list with one more annotation, before the border and the title block, where the layout puts them."""
    changed = _changed(sheet)
    changed["items"].insert(0, item)
    return changed


def _stroke_item(kind: str, **fields: Any) -> dict[str, Any]:
    return {"kind": kind, "role": "extension", "owner": "edge", **fields}


def test_a_value_translated_onto_another_title_block_value_refuses_the_sheet(sheet: dict[str, Any]) -> None:
    """The date and the material both match their fields, are on the page and measure as before, and Typst would paint the
    date over PETG. The furniture is held to the overlap policy too."""
    changed = _changed(sheet)
    anchor = _text(changed, "material")["box"]
    _moved(_text(changed, "date_of_issue"), anchor["x0"], anchor["y0"])
    with pytest.raises(SheetRefusedError) as refused:
        paint_in_process(changed)
    assert sorted(_codes(refused)) == [
        "overlap.annotation",
        "sheet.field_mismatch",
    ]  # and its cell paints Material
    overlap = next(f for f in refused.value.findings if f.code == "overlap.annotation")
    assert "date_of_issue" in overlap.message
    assert "material" in overlap.message


def test_a_title_block_label_over_its_value_refuses_the_sheet(sheet: dict[str, Any]) -> None:
    """A label and a value of one cell have one owner, and still may not overlap."""
    changed = _changed(sheet)
    value = _text(changed, "material")["box"]
    label = next(i for i in changed["items"] if i["kind"] == "text" and i["text"] == "Material")
    _moved(label, value["x0"], value["y0"])
    with pytest.raises(SheetRefusedError) as refused:
        paint_in_process(changed)
    assert _codes(refused) == ["overlap.annotation"]


def test_an_annotation_text_translated_into_the_title_block_refuses_the_sheet(sheet: dict[str, Any]) -> None:
    """The kernel's rule: no annotation enters the title block, here with no furniture text under it."""
    changed = _changed(sheet)
    _moved(_text(changed, "hole_diameter"), 300.0, 261.0)
    with pytest.raises(SheetRefusedError) as refused:
        paint_in_process(changed)
    assert _codes(refused) == ["sheet.outside"]
    assert "hole_diameter" in refused.value.findings[0].message
    assert "title block" in refused.value.findings[0].message


def test_an_annotation_line_drawn_into_the_title_block_refuses_the_sheet(sheet: dict[str, Any]) -> None:
    changed = _insert_annotation(
        sheet, _stroke_item("line", a=[235.0, 262.0], b=[238.0, 262.0], width_mm=0.25)
    )
    with pytest.raises(SheetRefusedError) as refused:
        paint_in_process(changed)
    assert _codes(refused) == ["sheet.outside"]


def test_an_annotation_beside_the_title_block_is_not_refused_as_on_it(sheet: dict[str, Any]) -> None:
    """A line that runs along the block's edge, outside its half stroke, touches nothing."""
    beside = _stroke_item("line", a=[225.0, 250.0], b=[229.0, 250.0], width_mm=0.25)
    assert preflight(_insert_annotation(sheet, beside)) == []


@pytest.mark.parametrize(
    "item",
    [
        _stroke_item("line", a=[100.0, 0.0], b=[150.0, 0.0], width_mm=0.25),
        _stroke_item("line", a=[0.0, 100.0], b=[0.0, 150.0], width_mm=0.25),
        _stroke_item("line", a=[100.0, 297.0], b=[150.0, 297.0], width_mm=0.25),
        _stroke_item("circle", centre=[5.0, 100.0], radius_mm=5.0, width_mm=1.0),
        _stroke_item("rect", box={"x0": 0.0, "y0": 100.0, "x1": 10.0, "y1": 110.0}, width_mm=1.0),
        _stroke_item(
            "polygon", points=[[0.0, 100.0], [10.0, 100.0], [10.0, 110.0]], filled=False, width_mm=1.0
        ),
    ],
    ids=["line-at-top", "line-at-left", "line-at-bottom", "circle", "rect", "polygon"],
)
def test_a_stroke_that_half_runs_off_the_page_refuses_the_sheet(
    sheet: dict[str, Any], item: dict[str, Any]
) -> None:
    """Both ends of the line are on the page, and half its width is not."""
    with pytest.raises(SheetRefusedError) as refused:
        paint_in_process(_insert_annotation(sheet, item))
    assert _codes(refused) == ["sheet.outside"]
    assert "edge" in refused.value.findings[0].message


@pytest.mark.parametrize(
    "item",
    [
        _stroke_item("line", a=[100.0, 0.0], b=[100.0, 10.0], width_mm=0.25),
        _stroke_item("line", a=[0.0, 100.0], b=[10.0, 100.0], width_mm=0.25),
        _stroke_item(
            "polygon", points=[[0.0, 100.0], [10.0, 100.0], [10.0, 110.0]], filled=True, width_mm=1.0
        ),
    ],
    ids=["centring-mark-down", "centring-mark-right", "filled-polygon"],
)
def test_a_butt_capped_line_or_a_filled_polygon_may_end_at_the_trim_edge(
    sheet: dict[str, Any], item: dict[str, Any]
) -> None:
    """A butt cap paints nothing past the end, so a mark perpendicular to the edge ends there, as the kernel's centring
    marks do, and a filled polygon has no stroke."""
    assert [f for f in preflight(_insert_annotation(sheet, item)) if f.code == "sheet.outside"] == []


def test_a_field_label_that_differs_from_the_label_over_its_cell_refuses_the_sheet(
    sheet: dict[str, Any],
) -> None:
    """The contract's ``label`` is what is painted above the field: a changed declaration leaves Material on the page."""
    changed = _changed(sheet)
    material = next(f for f in changed["fields"] if f["key"] == "material")
    assert material["label"] == "Material"
    material["label"] = "Finish"
    with pytest.raises(SheetRefusedError) as refused:
        paint_in_process(changed)
    assert _codes(refused) == ["sheet.field_mismatch"]
    message = refused.value.findings[0].message
    assert "material" in message
    assert "'Material'" in message


def test_a_top_level_scale_that_differs_from_the_painted_scale_refuses_the_sheet(
    sheet: dict[str, Any],
) -> None:
    changed = _changed(sheet)
    assert changed["scale"] == "2:1"
    changed["scale"] = "1:1"
    with pytest.raises(SheetRefusedError) as refused:
        paint_in_process(changed)
    assert _codes(refused) == ["sheet.field_mismatch"]
    assert "'1:1'" in refused.value.findings[0].message


def test_a_sheet_with_no_scale_field_refuses_the_sheet(sheet: dict[str, Any]) -> None:
    changed = _changed(sheet)
    changed["fields"] = [f for f in changed["fields"] if f["key"] != "scale"]
    with pytest.raises(SheetRefusedError) as refused:
        paint_in_process(changed)
    assert "sheet.field_mismatch" in _codes(refused)


def _capped_pdf(monkeypatch: pytest.MonkeyPatch, cap: int) -> None:
    monkeypatch.setattr(paint_module, "MAX_PDF_BYTES", cap)


def test_a_pdf_over_its_cap_is_refused_before_it_is_returned(
    sheet: dict[str, Any], monkeypatch: pytest.MonkeyPatch
) -> None:
    _capped_pdf(monkeypatch, 1000)
    with pytest.raises(SheetRefusedError) as refused:
        paint_in_process(sheet)
    assert _codes(refused) == ["sheet.over_budget"]
    assert "PDF" in refused.value.findings[0].message


def _reply_of(pdf: bytes) -> bytes:
    return json.dumps({"pdf": base64.b64encode(pdf).decode("ascii")}).encode()


def test_a_reply_with_an_empty_pdf_is_refused() -> None:
    with pytest.raises(SheetRefusedError) as refused:
        paint_module._reply(0, _reply_of(b""), b"")
    assert _codes(refused) == ["sheet.render_limit"]


def test_a_reply_with_a_decoded_pdf_over_the_cap_is_refused(monkeypatch: pytest.MonkeyPatch) -> None:
    """The reply is within the bound of its text, and the PDF in it is not within the cap."""
    _capped_pdf(monkeypatch, 10)
    assert paint_module._reply(0, _reply_of(b"x" * 10), b"") == b"x" * 10
    with pytest.raises(SheetRefusedError) as refused:
        paint_module._reply(0, _reply_of(b"x" * 11), b"")
    assert _codes(refused) == ["sheet.over_budget"]


def test_a_child_that_writes_past_the_reply_bound_is_stopped_while_it_writes(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The parent reads the child's stdout up to the bound and no further: this child would write 6 GB."""
    _capped_pdf(monkeypatch, 1000)
    monkeypatch.setattr(paint_module, "_REPLY_SLACK", 0)
    code = "import sys\nwhile True: sys.stdout.buffer.write(b'x' * 65536)"
    with subprocess.Popen(  # noqa: S603
        [sys.executable, "-c", code], stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE
    ) as process:
        try:
            with pytest.raises(SheetRefusedError) as refused:
                paint_module._exchange(process, b"{}", 60.0)
        finally:
            process.kill()
    assert _codes(refused) == ["sheet.over_budget"]


def test_the_text_of_a_list_is_bounded_while_it_is_written() -> None:
    """A list past the bound is refused after the bound's worth of text, not after all of it."""
    drawn = 0

    class Endless(list[int]):
        def __iter__(self) -> Any:
            nonlocal drawn
            while True:
                drawn += 1
                yield 1234567

    with pytest.raises(SheetRefusedError) as refused:
        sheet_text({"items": Endless([0])}, max_bytes=10_000)
    assert _codes(refused) == ["sheet.over_budget"]
    assert drawn < 10_000


def test_the_text_of_a_list_within_its_bound_is_the_text_without_one(sheet: dict[str, Any]) -> None:
    assert sheet_text(sheet, max_bytes=MAX_SHEET_BYTES) == sheet_text(sheet)


def test_the_worker_is_outside_the_drawing_package_and_limits_itself_before_it_imports_typst() -> None:
    """Python runs ``drawing/__init__`` before a module in the package, so the entry module is outside the package, and
    its limits are already set when ``import typst`` begins: the address space and the CPU time on Linux, the CPU time
    alone on macOS, which leaves the address space as it found it and is held by the parent's watch instead."""
    probe = (
        "import builtins, resource, runpy, sys\n"
        "seen = []\n"
        "real = builtins.__import__\n"
        "def spy(name, *args, **kwargs):\n"
        "    if name.split('.')[0] == 'typst' and not seen:\n"
        "        seen.append([resource.getrlimit(resource.RLIMIT_AS)[0], resource.getrlimit(resource.RLIMIT_CPU)[0]])\n"
        "    return real(name, *args, **kwargs)\n"
        "builtins.__import__ = spy\n"
        "try:\n"
        "    runpy.run_module('benchhand_core.paint_worker', run_name='__main__')\n"
        "except SystemExit:\n"
        "    pass\n"
        "sys.stderr.write(repr(seen))\n"
    )
    limit = 7 * 1024**3
    env = {**os.environ, paint_worker.MEMORY_ENV: str(limit), paint_worker.CPU_ENV: "120"}
    done = subprocess.run(  # noqa: S603
        [sys.executable, "-W", "error", "-c", probe],
        input=FIXTURE.read_bytes(),
        capture_output=True,
        env=env,
        check=False,
        timeout=120,
    )
    assert done.returncode == 0, done.stderr
    cpu_hard = resource.getrlimit(resource.RLIMIT_CPU)[1]
    cpu = 120 if cpu_hard == resource.RLIM_INFINITY else min(120, cpu_hard)
    own_address_space = resource.getrlimit(resource.RLIMIT_AS)[0]
    expected_address_space = limit if sys.platform != "darwin" else own_address_space
    assert done.stderr.decode().strip().endswith(f"[[{expected_address_space}, {cpu}]]")
    assert paint_module._resident_limit(RenderLimits(memory_bytes=limit)) == (
        None if sys.platform != "darwin" else limit
    )
    assert "pdf" in json.loads(done.stdout)


def test_the_worker_reads_no_more_than_the_sheet_bound() -> None:
    env = {**os.environ, paint_worker.MEMORY_ENV: str(6 * 1024**3), paint_worker.CPU_ENV: "120"}
    done = subprocess.run(  # noqa: S603
        [sys.executable, "-m", "benchhand_core.paint_worker"],
        input=b" " * (MAX_SHEET_BYTES + 1),
        capture_output=True,
        env=env,
        check=False,
        timeout=120,
    )
    assert done.returncode == 0, done.stderr
    assert [f["code"] for f in json.loads(done.stdout)["findings"]] == ["sheet.over_budget"]


def test_a_section_s_letter_over_a_dimension_s_value_of_the_same_id_refuses_the_sheet(
    sheet: dict[str, Any],
) -> None:
    """A drawing keeps its view ids and its dimension ids apart, so a section may be named ``length`` as a dimension
    is: its letter over the dimension's value is still another annotation's, while the dimension's own text is not."""
    value = _text(sheet, "length")
    letter = {**copy.deepcopy(value), "role": "section"}
    assert [f.code for f in preflight(_insert_annotation(sheet, letter))] == ["overlap.annotation"]
    assert preflight(_insert_annotation(sheet, {**letter, "role": "value"})) == []


def test_a_detail_s_letter_over_a_dimension_s_value_of_the_same_id_refuses_the_sheet(
    sheet: dict[str, Any],
) -> None:
    """A detail view may be named ``length`` as a dimension is: its letter, of role ``detail``, over the dimension's
    value is still another annotation's, as a section's is."""
    value = _text(sheet, "length")
    letter = {**copy.deepcopy(value), "role": "detail"}
    assert [f.code for f in preflight(_insert_annotation(sheet, letter))] == ["overlap.annotation"]


@pytest.fixture(scope="module")
def mixed() -> dict[str, Any]:
    return json.loads(MIXED.read_text(encoding="utf-8"))  # type: ignore[no-any-return]


def _index(sheet: dict[str, Any], role: str, owner: str, text: str | None = None) -> int:
    return next(
        index
        for index, item in enumerate(sheet["items"])
        if item["kind"] == "text"
        and item["role"] == role
        and item["owner"] == owner
        and text in (None, item["text"])
    )


def test_a_section_letter_after_a_detail_label_moved_onto_a_dimension_value_refuses_the_sheet(
    mixed: dict[str, Any],
) -> None:
    """The detail's label, of role ``label``, comes before the section's marks in the list and is no furniture: a
    section letter, moved from its list position onto the ``length`` value before the label, is an annotation over
    another, as the kernel's lint reads it."""
    assert preflight(mixed) == []
    changed = _changed(mixed)
    label = _index(changed, "label", "detail_hole")
    value, letter = _index(changed, "value", "length"), _index(changed, "section", "section_a", "B")
    assert value < label < letter
    anchor, box = changed["items"][value]["box"], changed["items"][letter]["box"]
    bottom = anchor["y1"] - (
        box["y1"] - box["y0"]
    )  # the letter is taller: level at the value's foot, clear of its line
    _moved(changed["items"][letter], anchor["x0"], bottom)
    with pytest.raises(SheetRefusedError) as refused:
        paint_sheet(changed)
    assert _codes(refused) == ["overlap.annotation"]
    assert "'B' of section_a" in refused.value.findings[0].message


def test_a_detail_s_dimension_named_scale_is_no_second_scale_field(mixed: dict[str, Any]) -> None:
    """A dimension may be named ``scale``, as the title block's field is: its value, painted after the detail's label,
    is an annotation, not a second Scale value."""
    changed = _changed(mixed)
    for item in changed["items"]:
        if item["owner"] == "hole_diameter_detail":
            item["owner"] = "scale"
    assert preflight(changed) == []


@pytest.fixture(scope="module")
def two() -> dict[str, Any]:
    return json.loads(TWO.read_text(encoding="utf-8"))  # type: ignore[no-any-return]


def test_a_drawing_of_two_sheets_is_one_pdf_of_two_pages_with_its_list_attached(two: dict[str, Any]) -> None:
    """Bead bhn-ap1t7: sheet 1, then sheet 2 on a page of its own, in one PDF/A-3a with PDF/UA-1, the whole list
    attached once; the previews Typst sets from the same text are one PNG and one SVG for each sheet."""
    assert [s["number"] for s in two["sheets"]] == [2]
    pdf = paint_sheet(two)
    pages = page_texts(pdf)
    assert len(pages) == 2
    for number, page in enumerate(pages, start=1):
        assert two["pn"] in page and f"{number}/2" in page, (number, page[:500])
    assert json.loads(_attachment(pdf)) == two
    text = sheet_text(two)
    for format in ("png", "svg"):
        pages = paint_module.sheet_compiler(text).compile(format=format, ppi=72)
        assert isinstance(pages, list) and len(pages) == 2, format


def test_each_sheet_of_a_drawing_is_measured_after_the_one_before(two: dict[str, Any]) -> None:
    """The cross-check reads every sheet's texts and images, sheet 1's first: a text of sheet 2 that Typst sets
    wider than its box refuses the drawing."""
    changed = _changed(two)
    text = next(i for i in changed["sheets"][0]["items"] if i["kind"] == "text" and not i["rotated"])
    text["box"]["x1"] += 1.0
    with pytest.raises(SheetRefusedError) as refused:
        paint_in_process(changed)
    assert _codes(refused) == ["sheet.text_metrics"]


@pytest.mark.parametrize(
    ("change", "message"),
    [
        ("number", "the list's sheet 2 is numbered 3"),
        ("field", "sheet 2: its Sheet field says ['1/2'], not 2/2"),
    ],
    ids=["misnumbered", "sheet-field"],
)
def test_a_further_sheet_out_of_its_number_refuses_the_drawing(
    two: dict[str, Any], change: str, message: str
) -> None:
    """Each sheet reads its number of the drawing's count, ``n/m``, and the sheets are numbered in order."""
    changed = _changed(two)
    further = changed["sheets"][0]
    if change == "number":
        further["number"] = 3
    else:
        for each in [*further["fields"], *further["items"]]:
            if each.get("key") == "sheet" or (each.get("role") == "value" and each.get("owner") == "sheet"):
                each["value" if "key" in each else "text"] = "1/2"
    found = preflight(changed)
    assert [(f.code, f.message) for f in found] == [("sheet.field_mismatch", message)]


def test_an_item_off_a_further_sheet_s_page_refuses_the_drawing_naming_that_sheet(
    two: dict[str, Any],
) -> None:
    """Sheet 2 is held to the page as sheet 1 is, and the finding names it: its view's letter moved off the page."""
    changed = _changed(two)
    _moved(_first(changed["sheets"][0]), -50.0, 10.0)
    found = preflight(changed)
    assert found and all(f.code == "sheet.outside" and f.message.startswith("sheet 2: ") for f in found)


def _first(sheet: dict[str, Any]) -> dict[str, Any]:
    return next(i for i in sheet["items"] if i["kind"] == "text" and i["owner"] == "view_right")
