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

``paint_sheet`` takes one snapshot of the list, validates it, and sends that text to a child process
(``benchhand_core.paint_worker``) with a deadline and a memory limit (``RenderLimits``). The child measures, paints and
attaches that one text, so a change to the caller's object after the call began reaches none of them.
``paint_in_process`` runs the same stages in the caller's process, with no deadline and no memory limit.

A sheet that any stage refuses is never returned, and ``SheetRefusedError`` names each finding by its code:

- ``sheet.invalid``: the list doesn't match its contract, or holds a NaN;
- ``sheet.over_budget``: the sheet's text, the SVG of all views together, a side of the page or the PDF passes its bound.
  The text and the child's reply are counted as they are written and read, so one past its bound is never held whole;
- ``sheet.svg_external``: a view's SVG refers to something other than an id of its own, or holds an import, an entity,
  a doctype or a style sheet, which Typst would load from its template's folder;
- ``sheet.outside``: an item or a view image has paint off the page, a stroke's half width included, which Typst would
  place without a word; or an annotation enters the title block, which the kernel's layout never does;
- ``sheet.field_mismatch``: a title block field isn't what is painted: its value isn't the one value painted for it, its
  label isn't the one painted in the cell of that value, or the top-level ``scale`` isn't the Scale field's, so the PDF's
  date and title, or its attachment, would disagree with the page;
- ``overlap.annotation``, ``overlap.line`` and ``overlap.view``: the kernel's overlap policy, held again on what the list
  states: texts and frames overlapping, an annotation line through one, two views closer than 5 mm, and the same for
  the texts and lines of the border and title block among themselves. The view geometry inside each SVG isn't read, so
  ``overlap.geometry`` stays the kernel's;
- ``sheet.text_metrics`` and ``sheet.image_metrics``: Typst measures a text, or a view's image, otherwise than the
  list's box says, to 0.001 mm, or doesn't measure as many as the list holds;
- ``sheet.glyph_missing``: a text holds a character that DejaVu Sans Mono lacks, which PDF/A refuses and a PNG would
  draw as a box;
- ``sheet.typst_warning`` and ``sheet.typst_error``: Typst warned, or refused for any other cause;
- ``sheet.render_limit``: the child passed its deadline or its memory or CPU limit, or ended with a fault.

Ported from ``research/drawing-layer/drawing_layer/render.py`` and ``sheet.typ``."""

from __future__ import annotations

from benchhand_core.drawing.paint import (
    METRIC_TOLERANCE_MM,
    PDF_STANDARDS,
    SHEET_SCHEMA_ID,
    RenderLimits,
    SheetRefusedError,
    paint_in_process,
    paint_sheet,
    sheet_compiler,
    sheet_text,
)

__all__ = [
    "METRIC_TOLERANCE_MM",
    "PDF_STANDARDS",
    "SHEET_SCHEMA_ID",
    "RenderLimits",
    "SheetRefusedError",
    "paint_in_process",
    "paint_sheet",
    "sheet_compiler",
    "sheet_text",
]
