<!--
SPDX-FileCopyrightText: 2026 Sjors Robroek

SPDX-License-Identifier: MPL-2.0
-->

# M4.11: part sheets in the kernel provider

Bead bhn-hdcaj.11. Design-v8.7 §10 (Part sheets) and §14 (M4.11). ADR-0029, as the §17 row amends it [C-59]. The painter, the PDF and the build's plan are M4.12's.

## What landed

- **Contracts** (ADR-0017):
  - `contracts/drawing/sheet.tsp`: the painted list, `DrawingSheet` (`sheet.json`), and `SheetFinding`.
  - `contracts/drawing/annotations.tsp`: the annotation model, `DrawingAnnotations`.
  - `contracts/project/drawing.tsp`: `ProjectPartDrawing` and `ProjectProductDrawing`, which refer to the record's own definitions (`record/drawing.tsp`) rather than copy them. `ProjectPartDrawing` leaves out the record's `manufacturing` block.
  - `project/part` 0.3.0 types `[drawing]`, and `config/benchhand` 0.24.0 adds the product's `[drawing]` defaults.
  - `provider/protocol` 2.2.0 adds the `draw_sheet` operation of `kernel/inspect`, `KernelDrawSheetInput` and `KernelDrawSheetOutput`.
- **`benchhand_kernel.drawing`**: the spike's stages 1 to 7, ported from `research/drawing-layer/`:
  - `resolve`: features through `features.json`. A plane feature is the plane faces its witnesses lie on, and an axis feature is the one cylinder face they lie on, each measured on the STEP. An unknown id gives `drawing.feature_unknown`.
  - `annotations`: the annotation model and its GD&T rules. A form tolerance with a datum, or another tolerance without one, gives `drawing.tolerance_invalid`. A position frame whose basic dimensions don't fix the feature gives `frame.location_undefined`.
  - `plan`, `views`: the orthographic views on `drawing_view`.
  - `layout`: the automatic placer. It replaces the spike's hints. The order is diameters with their frames, datums, surface frames, then linear dimensions from the shortest. For each annotation it tries views in record order, sides with the most room first, then tiers or positions in a fixed order. It keeps the first candidate that adds no overlap (0.5 mm clear of everything placed before it), runs no dimension line along another, and whose own extension lines or leader pass their checks. An annotation with none gives `drawing.layout_unplaced`.
  - `compose`: the smallest of the sheet sizes that holds the layout, or `drawing.sheet_too_small`.
  - `lint`, `extension`, `checks`, `titleblock`: the four fatal checks and the reconciliation, `drawing.characteristic_missing`.
  - `serve`: the operation.
- **The provider** serves `draw_sheet` on kernel-build123d only. kernel-cadquery answers it `unknown`, as for any operation it doesn't serve.
- **`tests/fixtures/bracket-sheet`**: the spike's study L-bracket as a project. BRK-0001 is modelled in build123d and BRK-0002 in CadQuery. Each part has a `drawing_features` hook, the spike's `drawing` block in TOML and `process = "fdm"`. `benchhand.toml [drawing]` holds the spike's `product.yaml` blocks. BRK-0002's CadQuery build is committed as `providers/kernel/tests/fixtures/bracket-sheet-cq/` (STEP and `features.json`), because no environment holds both kernels.
- **The title block**:
  - fixed fields: status DRAFT, approval person NOT APPROVED, creator `benchhand`, legal owner blank;
  - from the request: the revision (the version name) and the date (the version commit's date);
  - `title.unbacked` for any other status, approver, date or legal owner, and for an approval word in another field. The approval-word rule skips the phrase "NOT APPROVED" [C-59].
- **Codes**: 26 new finding codes, registered in `benchhand_core.codes` as kernel codes that the core doesn't emit.

## Verification

All of it ran against `bracket-sheet`, the record this bead adds, built by the real providers.

- `task kernel-test -- build123d providers/kernel/tests/kernel/test_drawing.py providers/kernel/tests/kernel/test_drawing_cadquery.py`: 22 passed, 1 skipped. The skipped module is the cadquery one.
- `task kernel-test -- cadquery` on the same two files: BRK-0002 builds to the committed bytes, and kernel-cadquery answers `unknown`.
- BRK-0001's sheet comes out on A3 at 2:1, in first angle, with front, top and right views. It places the diameter on the same leader as the spike (60°, 19.5 mm) and the dimensions on the spike's tiers. A3 is used because A4, the first listed size, can't hold it. Every extension line measures 1.000 mm gap and 2.000 mm overshoot. One `draw_sheet` takes about 0.6 s in process.
- BRK-0002's views lie within 0.005 mm of BRK-0001's both ways, and its dimension values match.
- `task contracts-check` passes. `rg -n 'import build123d' packages/benchhand-core/src/benchhand_core/` finds nothing.

## Known gaps

- `coordinate_frame`, a principal view along z, portrait sheets, `scale = "auto"`, an `open` texture, a stated dimension tolerance, a reference dimension, and characteristics other than position and flatness all give `drawing.unsupported`. The ones M4.15 needs are its own.
- The spike's APPROVED-sheet tests aren't ported: a sheet in a build never reads APPROVED (§10, C-59). Its hint-driven overlap tests go with the hints. Their defects are covered by the placer's own lint and the painted-primitive negatives.
- The placer finds the first passing placement. It doesn't search for a best one, so a crowded part can give `drawing.layout_unplaced` where a person would find room.
- Each view's painted geometry rides in the painted list as its SVG. The checks read the sampled edges in process, so a consumer of `sheet.json` alone can't rerun the lint.
- The kernel suites ran on Linux x86-64 only.
