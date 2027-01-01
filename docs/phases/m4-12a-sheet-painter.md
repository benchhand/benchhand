<!--
SPDX-FileCopyrightText: 2026 Sjors Robroek

SPDX-License-Identifier: MPL-2.0
-->

# M4.12a: the Typst sheet painter

Bead bhn-hdcaj.29, split from bhn-hdcaj.12. Design-v8.7 §10 (Part sheets, Paint) and §14 (M4.12). The build's plan, the `drawing.sheet` check, the `drawings/<PN>.pdf` output and the handover stay with bhn-hdcaj.12.

## What landed

- `benchhand_core.drawing.paint_sheet(document)`: the bytes of a part sheet's PDF, from the painted list of `contracts/drawing/sheet.tsp` (`DrawingSheet`, M4.11's `sheet.json`). The list is the one input, and the painter paints it and nothing else.
- One snapshot: the list is written once as its text (`sheet_text`, no NaN), parsed, and validated. Every later stage reads that text, never the caller's object, so a change after the call began reaches neither the measure, the PDF nor the attachment.
- The stages after the snapshot run in a child process (`benchhand_core.paint_worker`, outside the `drawing` package so that it limits itself before Typst is imported) with a wall-clock deadline (default 120 s), a memory limit (default 6 GiB) and a CPU limit, and its process group is killed at the deadline. On Linux the memory limit is an address-space cap (`RLIMIT_AS`) that the child sets on itself. macOS refuses a cap below the size of the child's map, so there the child sets no address-space cap, and the parent samples the child's resident size with `ps` every 0.25 s, on the monotonic clock, until the child ends. That is a sampled resident-size bound, not an address-space cap: it refuses a render whose sampled size passes the limit (even if the child ends right after the sample), and a live child whose size can't be read for 10 s. A spike that rises and falls between two samples isn't seen; the wall deadline and the CPU limit still end a runaway. `paint_in_process` runs them in the caller's process, for a caller that bounds the process itself. The stages, in order, each refusing with `SheetRefusedError` and a list of `SheetFinding`:
  1. The list is held to the generated JSON Schema (`sheet.invalid`), so an explicit null or a bool for a number is refused, and to the budget: 24 MiB of text, 16 MiB of SVG over all views, 1200 mm a page side, 64 MiB of PDF (`sheet.over_budget`). The text is counted as it is written, the child's stdin is read up to the bound, and its stdout is read up to the size of a reply with a PDF of the cap, so none is held whole past its bound. An empty PDF in a reply is refused.
  2. The guards. An SVG that refers to anything but an id of its own, or holds an import, an entity, a doctype or a style sheet, is refused (`sheet.svg_external`). An item or a view image whose paint reaches off the page, half its stroke width included (a butt-capped line may end at the edge), is refused, and so is an annotation that enters the title block (`sheet.outside`). A title block field whose value or label isn't the one painted for it, and a top-level `scale` that isn't the Scale field's, are refused (`sheet.field_mismatch`). The kernel's overlap policy is held on what the list states, for the annotations and for the texts and lines of the border and title block among themselves (`overlap.annotation`, `overlap.line`, `overlap.view`).
  3. Typst measures every text and every view image, and each measure must match the list's box to 0.001 mm on both sides, or the count must match (`sheet.text_metrics`, `sheet.image_metrics`). A rotated text's box has its sides swapped.
  4. The PDF is compiled as PDF/A-3a with PDF/UA-1 (`sheet.glyph_missing` for a character that DejaVu Sans Mono lacks, `sheet.typst_error` for any other refusal), and any Typst warning refuses it (`sheet.typst_warning`).
  A child past its deadline or limit, or that dies, gives `sheet.render_limit`.
- `sheet.typ`: DejaVu Sans Mono from the Typst wheel, system fonts off, no fallback. It reads no file and imports no package. Each view's SVG is set from the list's own text.
- The PDF attaches the list as `sheet.json`: the list with sorted keys and a final newline (`sheet_text`). Its document date is the title block's date of issue, so two renders of one list are the same bytes. A list with no date of issue is refused: PDF/A needs a date, and the painter may not use the clock.
- Finding codes in `benchhand_core.codes.drawing`, all emitted by the core: the `sheet.*` codes above, and the kernel's `overlap.annotation`, `overlap.line` and `overlap.view`, which leave the unemitted list.
- `tests/drawing/fixtures/BRK-0001.sheet.json`: the list M4.11's `draw_sheet` returns for `bracket-sheet`'s BRK-0001, from kernel-build123d. A3, 2:1, three views.

## Verification

- `packages/benchhand-core/tests/drawing`: 84 tests (the third round's fixes, from the delta review of bddeb2a4c: the translated date over the material, an annotation in the title block, a stroke at the trim edge, a changed label or scale, the worker's limits before Typst, and the PDF and reply caps, each with a test that fails on bddeb2a4c). A test through `paint_sheet` that reaches the child takes about 0.6 s (a Python start and a Typst import); the rest are in-process or refuse before the child. Each fix of the review's first round has a test that fails on da6e9b954: the translated and off-page text, the overlap, the date that differs from the painted one, the caller's list changed after the last measure, the SVG that links out, the budgets and the child's deadline and memory limit. The rotated text is checked in the PDF's content: a text turned a quarter, at its box's corner, with its glyph count.
- veraPDF 1.30.4 validated the PDF of the fixture, by hand, in a scratch install: PDF/A-3a compliant with 0 failed rules, and PDF/UA-1 compliant with 0 failed rules. The repo has no veraPDF, because it needs a Java runtime, so the tests check the profile markers and the attachment, and the veraPDF run is the proof of the profiles themselves. The release gate's veraPDF run of the golden sheets is bhn-hdcaj.31: `task verapdf`, in `release-candidate.yml`.
- The sheet rendered to PNG matches M4.11's layout: three views, dimensions, frames, notes and the title block, all in place.

## Known gaps

- No test makes Typst 0.15 warn, because no valid list does. The warning path is tested with a stand-in warning.
- The painter doesn't check that Typst's output pixels match the list. It checks the profiles, the measure of each text and image, and the list's own checks (M4.11's).
- The painter refuses an SVG's external references with a scan of `href` and `url(` values, not an SVG parser. A reference spelled in an entity escape isn't read; the scan is for the honest mistake, not for an attacker (ADR-0026).
- The overlap policy covers texts, frames, basic boxes and annotation lines. A text over the view geometry inside an SVG (`overlap.geometry`) and a dimension line across a view stay the kernel's checks.
- The veraPDF test is not this bead's: the review asked that the golden sheets run through both profiles in the release gate (`docs/design-plan.md`, release gate). Bead bhn-hdcaj.31 added it: `task verapdf`, run by `release-candidate.yml`.
- Sheets in the build, the plan, the `drawing.sheet` check and the handover are bhn-hdcaj.12's.
