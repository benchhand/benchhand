# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The part sheet painter (design-v8.7 §10 Part sheets, Paint; §14 M4.12a; ADR-0029 decision 3).

``paint_sheet`` sets a part sheet's PDF from its painted list, ``sheet.json`` (``drawing/sheet`` ``DrawingSheet``,
which the kernel provider's ``draw_sheet`` writes). The painter paints that list and nothing else. The layout and the
four fatal checks happened before it runs.

The PDF is PDF/A-3a with PDF/UA-1, with the list attached as ``sheet.json``. It is set in DejaVu Sans Mono from the
Typst wheel, with system fonts off and no fallback font, and carries no wall-clock time: its date is the sheet's date
of issue, so two renders of one list give the same bytes. The template imports no package and reads no file, so the
render needs no network.

A sheet that any stage refuses is never returned, and ``SheetRefusedError`` names each finding by its code:

- ``sheet.invalid``: the list doesn't match its contract;
- ``sheet.text_metrics`` and ``sheet.image_metrics``: Typst measures a text, or a view's image, otherwise than the
  list's box says, to 0.001 mm, or doesn't measure as many as the list holds;
- ``sheet.glyph_missing``: a text holds a character that DejaVu Sans Mono lacks, which PDF/A refuses and a PNG would
  draw as a box;
- ``sheet.typst_warning`` and ``sheet.typst_error``: Typst warned, or refused for any other cause.

Ported from ``research/drawing-layer/drawing_layer/render.py`` and ``sheet.typ``."""

from __future__ import annotations

from benchhand_core.drawing.paint import (
    METRIC_TOLERANCE_MM,
    PDF_STANDARDS,
    SHEET_SCHEMA_ID,
    SheetRefusedError,
    paint_sheet,
    sheet_compiler,
    sheet_text,
)

__all__ = [
    "METRIC_TOLERANCE_MM",
    "PDF_STANDARDS",
    "SHEET_SCHEMA_ID",
    "SheetRefusedError",
    "paint_sheet",
    "sheet_compiler",
    "sheet_text",
]
