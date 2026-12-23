# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""What the painter holds a list to before Typst sees it, beyond the contract's schema (design-v8.7 §10 Part sheets,
Paint).

The list comes from outside the kernel's own checks, so the painter states each of its limits itself:

- the budget: the size of the text, of the SVG bytes of all views together, and of the page (``sheet.over_budget``);
- no external reference in a view's SVG (``sheet.svg_external``), because Typst loads a linked file from the folder of
  its template;
- every item inside the page (``sheet.outside``), because Typst places a text at any coordinates it is given;
- each title block field equal to the value painted for it (``sheet.field_mismatch``), because the PDF's own date and
  title are read from the fields and a reader sees the painted values;
- the kernel's overlap policy (``overlap``).
"""

from __future__ import annotations

import re
from collections.abc import Iterator, Mapping, Sequence
from typing import Any

from benchhand_contracts.models.drawing.sheet_schema import SheetFinding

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


def _points(item: Mapping[str, Any]) -> list[Sequence[float]]:
    kind = item.get("kind")  # a view has none, and its box is the default
    if kind == "line":
        return [item["a"], item["b"]]
    if kind == "polygon":
        return list(item["points"])
    if kind == "circle":
        (x, y), r = item["centre"], item["radius_mm"]
        return [(x - r, y - r), (x + r, y + r)]
    box = item["box"]
    return [(box["x0"], box["y0"]), (box["x1"], box["y1"])]


def _name(item: Mapping[str, Any]) -> str:
    return (
        f"text {item['text']!r} of {item['owner']}"
        if item["kind"] == "text"
        else f"{item['kind']} of {item['owner']}"
    )


def outside_findings(document: Mapping[str, Any]) -> list[SheetFinding]:
    """Each item and view image with a point off the page."""
    width, height = document["page"]["width_mm"], document["page"]["height_mm"]

    def off(points: Sequence[Sequence[float]]) -> bool:
        return any(not (0 <= x <= width and 0 <= y <= height) for x, y in points)

    found = [
        _finding(OUTSIDE, f"{_name(item)} is outside the {width:g} x {height:g} mm page")
        for item in document["items"]
        if off(_points(item))
    ]
    found += [
        _finding(OUTSIDE, f"view {view['id']} is outside the {width:g} x {height:g} mm page")
        for view in document["views"]
        if off(_points(view))
    ]
    return found


def field_findings(document: Mapping[str, Any]) -> list[SheetFinding]:
    """Each title block field whose value isn't the one value painted for it."""
    painted: dict[str, list[str]] = {}
    for item in furniture(document["items"]):
        if item["kind"] == "text" and item["role"] == "value":
            painted.setdefault(item["owner"], []).append(item["text"])
    return [
        _finding(
            FIELD_MISMATCH,
            f"title block {field['key']}: the field says {field['value']!r}, the sheet paints {painted.get(field['key'], [])!r}",
        )
        for field in document["fields"]
        if painted.get(field["key"]) != [field["value"]]
    ]


def preflight(document: Mapping[str, Any]) -> list[SheetFinding]:
    """The findings of every guard, at most ``MAX_FINDINGS``. The overlap policy runs only on a list that is inside
    the page, because its grid is sized by the coordinates."""
    found = svg_findings(document) + field_findings(document)
    off = outside_findings(document)
    found += off if off else overlap_findings(document, MAX_FINDINGS)
    return found[:MAX_FINDINGS]
