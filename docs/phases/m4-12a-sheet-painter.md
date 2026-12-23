<!--
SPDX-FileCopyrightText: 2026 Sjors Robroek

SPDX-License-Identifier: MPL-2.0
-->

# M4.12a: the Typst sheet painter

Bead bhn-hdcaj.29, split from bhn-hdcaj.12. Design-v8.7 §10 (Part sheets, Paint) and §14 (M4.12). The build's plan, the `drawing.sheet` check, the `drawings/<PN>.pdf` output and the handover stay with bhn-hdcaj.12.

## What landed

- `benchhand_core.drawing.paint_sheet(document)`: the bytes of a part sheet's PDF, from the painted list of `contracts/drawing/sheet.tsp` (`DrawingSheet`, M4.11's `sheet.json`). The list is the one input, and the painter paints it and nothing else.
- The stages, in order, each refusing with `SheetRefusedError` and a list of `SheetFinding`:
  1. The list is held to the generated JSON Schema (`sheet.invalid`), so an explicit null or a bool for a number is refused.
  2. Typst measures every text and every view image, and each measure must match the list's box to 0.001 mm on both sides, or the count must match (`sheet.text_metrics`, `sheet.image_metrics`). A rotated text's box has its sides swapped.
  3. The PDF is compiled as PDF/A-3a with PDF/UA-1 (`sheet.glyph_missing` for a character that DejaVu Sans Mono lacks, `sheet.typst_error` for any other refusal), and any Typst warning refuses it (`sheet.typst_warning`).
- `sheet.typ`: DejaVu Sans Mono from the Typst wheel, system fonts off, no fallback. It reads no file and imports no package. Each view's SVG is set from the list's own text.
- The PDF attaches the list as `sheet.json`: the list with sorted keys and a final newline (`sheet_text`). Its document date is the title block's date of issue, so two renders of one list are the same bytes. A list with no date of issue is refused: PDF/A needs a date, and the painter may not use the clock.
- Six finding codes in `benchhand_core.codes.drawing`, all emitted by the core.
- `tests/drawing/fixtures/BRK-0001.sheet.json`: the list M4.11's `draw_sheet` returns for `bracket-sheet`'s BRK-0001, from kernel-build123d. A3, 2:1, three views.

## Verification

- `packages/benchhand-core/tests/drawing`: 19 tests, each under 0.15 s.
- veraPDF 1.30.4 validated the PDF of the fixture, by hand, in a scratch install: PDF/A-3a compliant with 0 failed rules, and PDF/UA-1 compliant with 0 failed rules. The repo has no veraPDF, because it needs a Java runtime, so the tests check the profile markers and the attachment, and the veraPDF run is the proof of the profiles themselves. A release gate that runs veraPDF on the golden sheets is design-plan's, not this bead's.
- The sheet rendered to PNG matches M4.11's layout: three views, dimensions, frames, notes and the title block, all in place.

## Known gaps

- No test makes Typst 0.15 warn, because no valid list does. The warning path is tested with a stand-in warning.
- The painter doesn't check that Typst's output pixels match the list. It checks the profiles, the measure of each text and image, and the list's own checks (M4.11's).
- An SVG that links an external file is loaded by Typst from the template's folder. ExportSVG writes none; the threat model (ADR-0026) leaves it.
- Sheets in the build, the plan, the `drawing.sheet` check and the handover are bhn-hdcaj.12's.
