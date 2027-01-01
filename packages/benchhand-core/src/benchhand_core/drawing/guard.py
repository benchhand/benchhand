# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""What the painter holds a list to before Typst sees it, beyond the contract's schema (design-v8.7 §10 Part sheets,
Paint).

The list comes from outside the kernel's own checks, so the painter states each of its limits itself:

- the budget: the size of the text, of the SVG bytes of all views together, and of the page (``sheet.over_budget``);
- no external reference in a view's SVG (``sheet.svg_external``), because Typst loads a linked file from the folder of
  its template;
- every item inside the page, the half width of its stroke included (``sheet.outside``), because Typst places a text
  at any coordinates it is given and paints a stroke on both sides of its path;
- each title block field equal to what is painted for it (``sheet.field_mismatch``): its value the one value painted,
  its label the one painted in the cell of that value, and the top-level ``scale`` the Scale field's, because the PDF's
  own date and title are read from the fields and a reader sees the painted texts;
- the kernel's overlap policy (``overlap``), for the annotations and for the border and title block, and no annotation
  in the title block (``sheet.outside``).
"""

from __future__ import annotations

import re
from collections.abc import Iterator, Mapping, Sequence
from typing import Any

from benchhand_contracts.models.drawing.sheet_schema import SheetFinding
from benchhand_provider.sheet_text import MAX_LINES

from benchhand_core.drawing.extent import Box, box_of, extent, name
from benchhand_core.drawing.overlap import furniture, overlap_findings

OVER_BUDGET = "sheet.over_budget"
SVG_EXTERNAL = "sheet.svg_external"
OUTSIDE = "sheet.outside"
FIELD_MISMATCH = "sheet.field_mismatch"

MAX_SHEET_BYTES = 24 * 1024 * 1024
"""The sheet's text, which is the one input of the compile. The schema allows 16 views of 4 MiB and 20,000 items."""
MAX_SVG_BYTES = 16 * 1024 * 1024
"""The SVG of all views together."""
MAX_PAGE_MM = 1200.0
"""A side of the page. The largest ISO 216 sheet, A0, is 1189 mm long."""
MAX_FINDINGS = 100
PAGE_TOLERANCE_MM = 1e-6
"""How far a stroke may reach past the page edge: the rounding of a slanted line's corner, a nanometre."""

_HREF = re.compile(r"""href\s*=\s*(["'])(.*?)\1""", re.IGNORECASE | re.DOTALL)
_URL = re.compile(r"""url\(\s*["']?\s*([^)"']*)""", re.IGNORECASE)
_LOADS = re.compile(r"@import|<!ENTITY|<!DOCTYPE|<\?xml-stylesheet", re.IGNORECASE)


def budget_findings(document: Mapping[str, Any]) -> list[SheetFinding]:
    """Each bound the parsed list passes: the SVG bytes of all views, a side of the page. The text's own bound is
    checked before it is parsed."""
    found = []
    svg = sum(len(view["svg"].encode()) for view in document["views"])
    if svg > MAX_SVG_BYTES:
        found.append(_finding(OVER_BUDGET, f"the views' SVG is {svg} bytes, over {MAX_SVG_BYTES}"))
    page = document["page"]
    for side in ("width_mm", "height_mm"):
        if page[side] > MAX_PAGE_MM:
            found.append(_finding(OVER_BUDGET, f"the page's {side} is {page[side]:g}, over {MAX_PAGE_MM:g}"))
    return found


def _finding(code: str, message: str) -> SheetFinding:
    return SheetFinding(code=code, message=message[:4000])


def _references(svg: str) -> Iterator[str]:
    yield from (m.group(2).strip() for m in _HREF.finditer(svg))
    yield from (m.group(1).strip() for m in _URL.finditer(svg))


def svg_findings(document: Mapping[str, Any]) -> list[SheetFinding]:
    """Each view whose SVG loads something: a reference that isn't to an id of the SVG itself, an import, an entity,
    a doctype or a style sheet."""
    found = []
    for view in document["views"]:
        svg = view["svg"]
        outside = next((r for r in _references(svg) if not r.startswith("#")), None)
        if outside is not None or _LOADS.search(svg):
            what = (
                f"the reference {outside[:80]!r}"
                if outside is not None
                else "an import, an entity or a doctype"
            )
            found.append(
                _finding(SVG_EXTERNAL, f"view {view['id']}: its SVG holds {what}, not an id of its own")
            )
    return found


def outside_findings(document: Mapping[str, Any]) -> list[SheetFinding]:
    """Each item and view image whose paint, its stroke included, reaches off the page. The check holds to
    ``PAGE_TOLERANCE_MM``, so the rounding of a rotated line's corner is not an item off the page."""
    width, height = document["page"]["width_mm"], document["page"]["height_mm"]
    tolerance = PAGE_TOLERANCE_MM

    def off(item: Mapping[str, Any]) -> bool:
        x0, y0, x1, y1 = extent(item)
        return x0 < -tolerance or y0 < -tolerance or x1 > width + tolerance or y1 > height + tolerance

    found = [
        _finding(OUTSIDE, f"{name(item)} is outside the {width:g} x {height:g} mm page")
        for item in document["items"]
        if off(item)
    ]
    found += [
        _finding(OUTSIDE, f"view {view['id']} is outside the {width:g} x {height:g} mm page")
        for view in document["views"]
        if off(view)
    ]
    return found


def _inside(box: Box, cell: Box) -> bool:
    return cell[0] <= box[0] and cell[1] <= box[1] and box[2] <= cell[2] and box[3] <= cell[3]


def _cell_of(items: Sequence[Mapping[str, Any]], value: Mapping[str, Any]) -> Box | None:
    """The one cell that holds the painted value, or ``None`` when no cell, or several, hold it."""
    box = box_of(value["box"])
    cells = [
        box_of(i["box"])
        for i in items
        if i["kind"] == "rect" and i["role"] == "cell" and _inside(box, box_of(i["box"]))
    ]
    return cells[0] if len(cells) == 1 else None


def _labels(items: Sequence[Mapping[str, Any]], cell: Box) -> list[str]:
    return [
        i["text"]
        for i in items
        if i["kind"] == "text" and i["role"] == "label" and _inside(box_of(i["box"]), cell)
    ]


def _reading_order(values: Sequence[Mapping[str, Any]]) -> list[Mapping[str, Any]]:
    """``values`` as a reader reads them: top line first, and left to right on one line."""
    return sorted(values, key=lambda each: (box_of(each["box"])[1], box_of(each["box"])[0]))


def _field_finding(field: Mapping[str, Any], items: Sequence[Mapping[str, Any]]) -> str | None:
    """What is wrong with the field against the furniture, or ``None``: its value is painted for it once, on one line
    or on the two the kernel wraps it to at a space (``benchhand_provider.sheet_text``), read top line first, and the
    one cell that holds every line paints its label."""
    key = field["key"]
    values = _reading_order(
        [i for i in items if i["kind"] == "text" and i["role"] == "value" and i["owner"] == key]
    )
    painted = [v["text"] for v in values]
    if " ".join(painted) != field["value"] or not 1 <= len(painted) <= MAX_LINES:
        return f"the field says {field['value']!r}, the sheet paints {painted!r} as it reads"
    cells = [_cell_of(items, value) for value in values]
    if cells[0] is None or any(each != cells[0] for each in cells):
        return "its value is not in exactly one cell"
    labels = _labels(items, cells[0])
    if labels != [field["label"]]:
        return f"the field's label is {field['label']!r}, the cell that holds its value paints {labels!r}"
    return None


def field_findings(document: Mapping[str, Any]) -> list[SheetFinding]:
    """Each title block field that isn't what is painted: a value other than the one painted for it, a label other than
    the one over its cell, and a top-level scale other than the Scale field's. The PDF's date and title come from the
    fields, and a reader sees the painted texts."""
    items = furniture(document["items"])
    found = []
    for field in document["fields"]:
        wrong = _field_finding(field, items)
        if wrong is not None:
            found.append(_finding(FIELD_MISMATCH, f"title block {field['key']}: {wrong}"))
    scale = [f["value"] for f in document["fields"] if f["key"] == "scale"]
    if scale != [document["scale"]]:
        found.append(
            _finding(
                FIELD_MISMATCH, f"the sheet's scale is {document['scale']!r}, its Scale field says {scale!r}"
            )
        )
    if not any(
        i["kind"] == "rect" and i["owner"] == "title_block" and i["role"] == "furniture" for i in items
    ):
        found.append(_finding(FIELD_MISMATCH, "the list holds no title block rectangle"))
    return found


def preflight(document: Mapping[str, Any]) -> list[SheetFinding]:
    """The findings of every guard, at most ``MAX_FINDINGS``. The overlap policy runs only on a list that is inside
    the page, because its grid is sized by the coordinates."""
    found = svg_findings(document) + field_findings(document)
    off = outside_findings(document)
    found += off if off else overlap_findings(document, MAX_FINDINGS)
    return found[:MAX_FINDINGS]
