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
  - `intent`: the table's fields the sheet doesn't honour yet. It refuses each by name with `drawing.unsupported` before anything is drawn:
    - a feature's fit (`size = "interface"`), thread, profile, location, tolerance policy, texture or edges;
    - a view selector other than `normal_to`, or a view on another sheet;
    - a dimension `instance` other than 1, or a section or detail presentation;
    - a datum on anything but a plane, a note's reference, and a multi-sheet drawing.
  - `resolve`: features through `features.json`, every id the table names, `[drawing.features]` included. Each witness must match one face of the STEP on its own, with the patch's support type and its normal, so a stale witness beside a valid one refuses the feature. A plane feature is the plane faces its witnesses lie on, and an axis feature is the one cylinder face they lie on, each measured on the STEP. An unknown id or a stale witness gives `drawing.feature_unknown`.
  - `annotations`: the annotation model and its GD&T rules. A form tolerance with a datum, or another tolerance without one, gives `drawing.tolerance_invalid`, as does flatness with a cylindrical zone or on an axis. A position frame whose basic dimensions don't fix the feature gives `frame.location_undefined`. A radius is measured on its round, and the edges' general indication is worded from the table's ISO 13715 limits.
  - `plan`, `views`: the orthographic views on `drawing_view`.
  - `layout`: the automatic placer. It replaces the spike's hints. The order is diameters with their frames, radii, datums, surface frames, then linear dimensions from the shortest. For each annotation it tries views in record order, sides with the most room first, then tiers or positions in a fixed order. It keeps the first candidate that adds no overlap (0.5 mm clear of everything placed before it), runs no dimension line along another, and whose own extension lines or leader pass their checks. A diameter's or radius's leader must end where the view draws an edge of the circle. An annotation with none gives `drawing.layout_unplaced`.
  - `compose`: the smallest of the sheet sizes, by area, that holds the layout and the notes, or `drawing.sheet_too_small`. The title block names the part's tolerance policy, or the product's general one, with a limits policy's angular limit. A view's own scale must be the sheet's. The bounds come before the work: 16 views, the annotation model's counts, scales from 1:100 to 100:1, 200,000 sampled points a view, then 20,000 painted items and 4 MiB of SVG a view. Past one, `drawing.over_budget`.
  - `lint`, `extension`, `checks`, `titleblock`: the four fatal checks and the reconciliation, `drawing.characteristic_missing`. Each reads the painted list, not the placed records. The reconciliation also checks each dimension line and its arrows, each basic box, each frame's symbol, each datum indicator, the texture, the notes, the edges' indication and the title block's values.
  - `serve`: the operation. The features file's JSON is held to `store/features` before any model reads it, and a STEP that OCCT can't read gives `kernel.input_unreadable`.
- **The provider** serves `draw_sheet` on kernel-build123d only. kernel-cadquery answers it `unknown`, as for any operation it doesn't serve.
- **`tests/fixtures/bracket-sheet`**: the spike's study L-bracket as a project. BRK-0001 is modelled in build123d and BRK-0002 in CadQuery. Each part has a `drawing_features` hook, the spike's `drawing` block in TOML and `process = "fdm"`. The spike's note of the bend radii became two radius dimensions, so the sheet paints the radii of the STEP. `benchhand.toml [drawing]` holds the spike's `product.yaml` blocks. BRK-0002's CadQuery build is committed as `providers/kernel/tests/fixtures/bracket-sheet-cq/` (STEP and `features.json`), because no environment holds both kernels.
- **The title block**:
  - fixed fields: status DRAFT, approval person NOT APPROVED, creator `benchhand`, legal owner blank;
  - from the request: the revision (the version name) and the date (the version commit's date);
  - `title.unbacked` for any other status, approver, date or legal owner, and for an approval word in another field. The approval-word rule skips the phrase "NOT APPROVED" [C-59].
- **Codes**: 27 new finding codes, registered in `benchhand_core.codes` as kernel codes that the core doesn't emit.
- **Protocol examples**: `KernelDrawSheetInput`, `KernelSheetTitle`, `KernelSheetRefused` and a drawn and a refused `KernelDrawSheetOutput`. The conformance fixtures and the fake provider's tables list them.

## Verification

All of it ran against `bracket-sheet`, the record this bead adds, built by the real providers.

- `task kernel-test -- build123d`: 305 passed, 4 skipped, twice. `test_drawing.py` holds 62 of them. Each test added after review fails on the reviewed head.
- `task kernel-test -- cadquery`: 225 passed, 24 skipped. BRK-0002 builds to the committed bytes with the fixture rewrite off, and kernel-cadquery answers `unknown`.
- BRK-0001's sheet comes out on A3 at 2:1, in first angle, with front, top and right views. It places the diameter on the same leader as the spike (60°, 19.5 mm), the radii R2 and R4 on the front view's bend, and the dimensions on the spike's tiers. A3 is used because A4, the smaller listed size, can't hold it. Every extension line measures 1.000 mm gap and 2.000 mm overshoot. BRK-0001 built with a 3 mm bend paints R3 and R5. Two fresh replies for the same files are equal byte for byte.
- BRK-0002's views lie within 0.005 mm of BRK-0001's both ways, and its dimension values match.
- `task check`, `task hooks` and `pnpm --dir site build` pass. `rg -n 'import build123d' packages/benchhand-core/src/benchhand_core/` finds nothing.

## Known gaps

- `coordinate_frame`, a principal view along z, portrait sheets, `scale = "auto"`, an `open` texture, a stated dimension tolerance, a reference dimension, characteristics other than position and flatness, and the fields `intent` lists all give `drawing.unsupported`. The ones M4.15 needs are its own, fits among them. When M4.12 wires up the build's caller, it must name a matched fit interface from the resolved version, not from a live file, and `answer_inspect()` must carry a refused sheet's findings.
- The provider reads its inputs as every inspection does: it follows a symlink, and it doesn't check that a file lies under the job's input root. That is `benchhand_kernel.inspection`'s, shared by every operation, and isn't changed here.
- The spike's APPROVED-sheet tests aren't ported: a sheet in a build never reads APPROVED (§10, C-59). Its hint-driven overlap tests go with the hints. Their defects are covered by the placer's own lint and the painted-primitive negatives.
- The placer finds the first passing placement. It doesn't search for a best one, so a crowded part can give `drawing.layout_unplaced` where a person would find room.
- Each view's painted geometry rides in the painted list as its SVG. The checks read the sampled edges in process, so a consumer of `sheet.json` alone can't rerun the lint.
- The kernel suites ran on Linux x86-64 only.
