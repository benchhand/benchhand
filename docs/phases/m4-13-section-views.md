<!--
SPDX-FileCopyrightText: 2026 Sjors Robroek

SPDX-License-Identifier: MPL-2.0
-->

# M4.13: section views on part sheets

Bead bhn-hdcaj.13. Design-v8.7 §10 Part sheets (Section views, Section and detail checks) and §14 (M4.13). ADR-0029 decision 2, amended here [C-37]. The painter and the PDF are M4.12's; detail views are M4.14's.

## What landed

- **Contracts** (ADR-0017):
  - `contracts/drawing/section.tsp`, a file of its own in the namespace of `sheet.tsp`: `SheetSection` (the section's view and parent view ids, its letter, its cutting plane and its cut faces), `SheetPlane`, `SheetCutFace` and `SheetLoop`. The loops are the cut faces in sheet millimetres, so the checks can be run again from `sheet.json`.
  - `drawing/sheet` 0.2.0: `DrawingSheet.sections` (optional, so a sheet without a section is unchanged), the roles `hatch` and `section`, and `SheetView.beside` `section`. Each is one entry in a shared model.
- **`benchhand_kernel.drawing`**: each new module is a file of its own, and `compose`, `checks`, `layout`, `intent`, `sheet`, `views` and `annotations` take a minimal registration each.
  - `section` (build123d): the cutting plane, the split and the cut faces. The plane holds the axis of each `through` reference. A single axis leaves it free. The plane is then normal to `normal_axis` when that is given, and otherwise holds the model's x axis. Its sense is the principal view's when the plane is parallel to it, so the section reads as the principal view with its near half removed. The solid is split at the plane, the side behind it is kept and drawn along the normal without hidden edges. The cut faces are the kept side's planar faces in the plane, as loops of sheet points sampled to the view's own sagitta and rounded to 0.1 µm.
  - `hatch` (kernel-free): the lining. One lining serves the part: lines at 45° to the main outline of the largest cut face, spaced a third of the typical width (twice the area over the length of every loop), between 0.7 and 3 mm, cut at each face's outline and holes. A part whose typical width is under 2.1 mm, where fewer than 3 lines of the least spacing would cross it, is solid: the faces are cut into trapezoids, so a face with a hole is filled exactly.
  - `sectionview` (kernel-free): the `SectionView` record and what is painted for it: on the parent view the cutting-plane line (a thin chain line with a wide stroke at each end, 8 mm past the outline), an arrowhead at each end pointing the way the section is seen, and the letter beyond each; on the section view the lining or fill and the label "A-A". Letters run A, B, C in view order and skip I, O and Q.
  - `hatchcheck`, `sectioncheck` (kernel-free): the three checks, each fatal, read from the painted lines, polygons and texts:
    - `section.no_material`: the cut has no face with an area;
    - `section.hatch`, which holds each cut face to the painted lines and fills:
      - every face is lined or solid;
      - one part has one fill, so a part lined two ways, or lined beside a solid face, is refused;
      - the lining is 45° to the largest face's outline, with at least 3 lines across the typical width and at least 0.7 mm between lines;
      - a thin part is solid and a wider one never is;
      - the lines over a face are exactly its lattice, so a line over a hole and a stripe left bare are both refused;
    - `section.plane_marked`: each stroke, arrowhead and letter of the cutting-plane marks, and the label, is painted where the parent view and the plane put it.
  - `compose` places a section view in a row to the right of everything else, centred on the principal view, after the annotations. The placer gets the marks on the parent view as fixed obstacles, so no annotation lands on them. ADR-0029's four checks read the section's primitives with the rest.
- **`drawing.section_undefined`** refuses a section whose `through` references lie in no one plane, name no axis (a plane feature), leave the plane free along x, or conflict with `normal_axis`, and one whose plane shows edge-on in no view, so it has no parent. A plane that cuts no material is `section.no_material`. Cut faces past `drawing/sheet`'s bounds (64 faces, 16 loops, 2048 points a loop, 20,000 points in all) and a lining of more than 20,000 lines are `drawing.over_budget`.
- **`tests/fixtures/bracket-sheet-section`**: `bracket-sheet` with `{ id = "section_a", kind = "section", through = ["hole"] }`. It holds the two `part.toml` files only. The hole's axis runs along z, so the plane is y = 0, parallel to the front view, and its parent is the top view.
- **Codes**: `drawing.section_undefined`, `section.hatch`, `section.no_material` and `section.plane_marked`.
- **ADRs**: ADR-0029 decision 2 now reads "TechDraw keeps only `bind`", and ADR-0032 decision 41 says the zip holds the part sheets. `docs/design-plan.md` follows ADR-0029.

## Verification

All of it ran against `bracket-sheet-section`, built by the real providers.

- `providers/kernel/tests/unit/test_section_hatch.py`: 28 cases, each under 0.05 s. They port the pure cases of `reference/skills/cad-drawings/tests/test_section_hatch.py` on painted lists: a part lined two ways, a lining over a face's own hole, a face without a fill, a section through no material, a thin part solid, the 45° rule, the typical width and spacing, and the density rules. The marks have their own cases.
- `providers/kernel/tests/kernel/test_drawing_section.py`: 17 cases over the protocol and in process. BRK-0001's sheet has "A-A", the plane's line, arrows and letters on the top view, one 45° lining over each of the two cut faces and none over the hole, and no hidden edges. BRK-0002's section (the committed CadQuery STEP) equals BRK-0001's within 0.005 mm: edges, cut-face loops and lining, both ways. Two clean draws give the same reply byte for byte. A hatch line over a dimension text fails the overlap lint.
- Each new test file fails on `origin/main` at collection: the modules it imports don't exist there.
- `task kernel-test -- build123d`'s `test_drawing.py`: 82 passed, unchanged. Both new test files ran three times in a row with the same result.
- `task hooks`, `task contracts-check` and the unit and contract suites pass.

## Known gaps

- **Section views in one row.** They stand to the right of the drawing, not in projection with their parent. A sheet with a long row of sections can need a larger size.
- **A dimension in a section.** `presentation = "section"` on a dimension or a feature still gives `drawing.unsupported`, so a section view carries no dimensions yet.
- **Plane features.** A `through` reference to a plane or to a datum on one gives `drawing.section_undefined`: a plane has no axis, and the record's "centre" of a feature isn't resolved.
- **The hatch angle.** It is read counter-clockwise as printed (y up), so a part with a horizontal main outline is lined "/". The prototype measured "from +x, Y down".
- **Cut faces in a part of more than one solid.** A part sheet draws one part, so one lining serves them all; two touching solids would need the prototype's 45° and 135° alternation.
- **A plane in a face of the part.** A plane that lies in an outer face removes either nothing or the whole part, so it is refused as `section.no_material`, though it touches material.
- **The painter.** The core's painter (M4.12) paints the section's items and views like any others. Its solid fill is filled polygons, which need nothing new.
