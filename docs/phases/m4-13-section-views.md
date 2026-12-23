<!--
SPDX-FileCopyrightText: 2026 Sjors Robroek

SPDX-License-Identifier: MPL-2.0
-->

# M4.13: section views on part sheets

Bead bhn-hdcaj.13. Design-v8.7 §10 Part sheets (Section views, Section and detail checks) and §14 (M4.13). ADR-0029 decision 2, amended here [C-37]. The painter and the PDF are M4.12's; detail views are M4.14's.

## What landed

- **Contracts** (ADR-0017):
  - `contracts/drawing/section.tsp`, a file of its own in the namespace of `sheet.tsp`: `SheetSection` (the section's view and parent view ids, its letter, its cutting plane and its cut faces), `SheetPlane`, `SheetCutFace` and `SheetLoop`. The loops are the cut faces in sheet millimetres, so the checks can be run again from `sheet.json`.
  - `drawing/sheet` 0.3.0: `DrawingSheet.sections` (optional, so a sheet without a section is unchanged), the roles `hatch` and `section`, and `SheetView.beside` `section`. Each is one entry in a shared model.
- **`benchhand_kernel.drawing`**: each new module is a file of its own, and `compose`, `checks`, `layout`, `intent`, `sheet`, `views` and `annotations` take a minimal registration each.
  - `section` (build123d): the cutting plane, the split and the cut faces. With `normal_axis`, the plane is normal to that axis and passes through the centre of the one `through` reference, as `record/drawing` states: the middle of an axis in the material, or the centre of the box round a plane's faces, measured on their geometry. Without it, the plane holds the axis of each `through` reference, and the model's x axis where a single axis leaves it free. Its sense is the principal view's when the plane is parallel to it, so the section reads as the principal view with its near half removed. Each solid is split at the plane, and the side behind it is kept and drawn along the normal without hidden edges, on one orthonormal basis: the view's up is square to the normal, as `drawing_view` projects it. The cut faces are the material the plane shares between the two sides of one solid, so a face that already lay in the plane, such as a shoulder, isn't hatched. The search for them reads at most 256 faces in the plane and intersects a kept face with a removed one only where their boxes may share an area, at most 256 such pairs. They are counted against the bounds before any is sampled or the view is drawn, then sampled to the view's own sagitta as loops of sheet points rounded to 0.1 µm.
  - `hatch` (kernel-free): the lining. One lining serves the part: lines at 45° to the main outline of the largest cut face, spaced a third of the typical width (twice the area over the length of every loop), between 0.7 and 3 mm, cut at each face's outline and holes. A part whose typical width is under 2.1 mm, where fewer than 3 lines of the least spacing would cross it, is solid: the faces are cut into trapezoids, so a face with a hole is filled exactly, and every slab with a width counts, however narrow. Both are swept, so the work is what they return, and made one piece at a time against the items the sheet has left.
  - `sectionview` (kernel-free): the `SectionView` record and what is painted for it: on the parent view the cutting-plane line (a thin chain line with a wide stroke at each end, the plane's trace clipped to the parent view's outline and 8 mm past it), an arrowhead at each end pointing the way the section is seen, and the letter beyond each; on the section view the lining or fill and the label "A-A". Letters run A, B, C in view order and skip I, O and Q.
  - `hatchcheck`, `sectioncheck` (kernel-free): the three checks, each fatal, read from the painted lines, polygons and texts:
    - `section.no_material`: the cut has no face with an area;
    - `section.hatch`, which holds each cut face to the painted lines and fills:
      - every face is lined or solid;
      - one part has one fill, so a part lined two ways, or lined beside a solid face, is refused;
      - the lining is 45° to the largest face's outline, with at least 3 lines across the typical width and at least 0.7 mm between lines;
      - a thin part is solid and a wider one never is, and every lining keeps the least spacing and density;
      - the lines over a face are exactly its lattice, so a line over a hole and a stripe left bare are both refused;
      - a solid fill covers its face exactly, measured slab by slab (`cover`): none of the face bare, none of the fill over a hole or past the outline, none painted twice;
    - `section.plane_marked`: the section's painted marks are exactly the cutting-plane line, arrowheads, letters and label that the parent view and the plane put there, so a missing mark and an extra one, such as a third arrowhead, are both refused.
  - `compose` places a section view in a row to the right of everything else, centred on the principal view, after the annotations. The placer gets the marks on the parent view as fixed obstacles, so no annotation lands on them, and it and the overlap lint keep text and frames off the filled arrowheads and solid fills. Marks that paint into a view other than their parent are `overlap.geometry`. The fills are made once, on the centred sheet. A view id the drawing names twice is refused before any view is drawn. ADR-0029's four checks read the section's primitives with the rest.
- **`drawing.section_undefined`** refuses these sections:
  - `through` references that lie in no one plane, that name no axis (a plane feature) without `normal_axis`, or that leave the plane free along x;
  - a `normal_axis` with other than one reference;
  - a plane that shows edge-on in no view, so it has no parent.

  A plane that cuts no material is `section.no_material`. `drawing.over_budget` refuses cut faces past `drawing/sheet`'s bounds (64 faces, 16 loops, 2048 points a loop, 20,000 points in all), counted before any is sampled, and a fill past the sheet's 20,000 items, as soon as it passes them. It also refuses views whose SVG passes 8 MiB together and a reply past 12 MiB.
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

### Review round 1 (PR #1060)

Each P1 has its regression test, which fails on 908140c6 on an assertion, not on an import:

- a tilted cut: a 20 mm cube cut along (0, 1, 1)/√2 has a 20 × 20√2 mm loop, the visible outline's, not 20/√2 × 20;
- a shoulder in the plane: the fused bar and block give 200 mm² of cut, not 400, with no hatch over x > 0; a body that ends at the plane beside one past a gap is `section.no_material`;
- the marks: a tilted trace on the right view stays clear of the front view, and marks over another view are `overlap.geometry`; a filled hatch polygon and a filled arrowhead over the dimension text are each `overlap.annotation`;
- the solid fill: one rectangle over the hole that leaves a strip bare is `section.hatch`, and so is a fill painted twice. A fill edge that crosses the outline mid-slab has a case of its own on `cover`;
- the lining: a 3 × 7 mm face lined at 0.69 mm and at 0.71 mm is `section.hatch` for the spacing and for the density;
- the marks again: a third arrowhead pointing back is `section.plane_marked`;
- the ids: `section_a` renamed `top` is refused.

The P2 cases:

- a 66-tooth comb and a plate with 17 holes are refused with no edge sampled and no view drawn;
- a fill with a budget of 50 stops at the piece past it;
- views stop at the first whose SVG passes the sheet's bound, and a reply past its bound is `drawing.over_budget`;
- `normal_axis = "z"` draws the plane z = 1 through the hole's centre, and `normal_axis` with two references is refused.

The hidden-edge case adds a blind bore behind the cut, whose raw projection has hidden edges. BRK-0002's equivalence samples five points along each segment, and two fresh providers give the same raw reply bytes.

### Review round 2 (PR #1060, rebuilt on main)

The branch is rebuilt on main with `git apply --3way`, and the generated files are regenerated. `codes/drawing.py` keeps the Typst painter's `sheet.*` codes (#1054) beside the section codes, and `drawing/sheet` stays 0.2.0, the next free version. Each fix has its regression test, which fails on the rebuilt feature commit on an assertion:

- **A bare stripe.** A slab was dropped when it was at most 1 µm wide, by the fill and by the check. A 2 × 20 mm face with a serrated hole whose x positions step 0.8 µm from 0.5 to 1.5 mm lost nearly 20 mm² of fill, and the check measured none of it. Every slab with a width now counts. The fill paints it, and the check measures it against the area tolerance. A slab under 1 nm is left bare, because which edges cross it comes down to rounding, and the check measures what it leaves. The tests: the serrated face's fill covers it (20 mm² of fill, not 39.9, on the old code), and a fill of the two sides beside the stripe is `section.hatch` (no finding on the old code).
- **`normal_axis` through a circular pocket.** A plane feature now carries the centre of the box round its faces' geometry. Before, its centre came from its vertices, and a round floor has one vertex, on its rim. The test: a 12 mm pocket centred on (7, 3) gives the plane x = 7 and a 316 mm² cut. The old code gave x = 13, the rim.
- **One id for a section and a dimension.** The overlap lint, the placer and the core painter's overlap policy now name an owner by its kind (a section, or another annotation) and its id. The tests: a section's letter, arrowhead and line over a `height` dimension's text and frame are findings. A `length` arrowhead over the dimension's text is `overlap.annotation`. The placer moves `height`'s value clear of a `height` arrowhead, where the old code left it under the arrowhead. In the painter, a section's letter on `length`'s value is `overlap.annotation`.
- **Every lining.** The spacing and density limits hold on each face's lining. Two 3 × 7 mm faces, lined at 0.7 mm and at 0.69 or 0.71 mm, are `section.hatch`.
- **Bounded cut-face search.** A bar with 12 blocks above and 12 below, cut at its top, now makes no intersection; the old code made 144. With either bound at 4, a plate with 6 studs is refused at the 5th face or pair.

The real section sheet, drawn through the real provider host, is painted by the core's painter (M4.12a) without a finding.

### Re-cut onto main after the detail views (M4.14, #1100)

The detail views landed first and took `drawing/sheet` 0.2.0, so the section views now make it 0.3.0, with its own history entry above 0.2.0. Each shape keeps both: `SheetView.beside` takes `detail` and `section`, and `SheetRole` takes `detail`, `hatch` and `section`. The compose stage draws the ordinary views, then the detail views and the sections, and holds every view's SVG to both bounds before any annotation is placed. The placer keeps the annotations clear of the detail circles and of the cutting-plane marks. The detail views stand to the right of the drawing, clear of both, and the sections to the right of them. An owner is a kind and an id for a detail view too, in the lint, the placer and the painter. A detail's circle, letter and label are the detail's, so a dimension with the detail view's id is another annotation. One check refuses a repeated view id, the one in `intent`, with its message. One reply bound holds a sheet: the smaller of the negotiated message limit and 12 MiB.

### Review of the re-cut (PR #1110)

Each fix has its regression test, and each test fails on b9f46a71:

- **One letter sequence for the sheet.** Detail and section views take their letters from one sequence, A, B, C in view order (`detail.letters`). A sheet with only details or only sections keeps its letters. The detail check (`detail.label`) and the section check (`section.plane_marked`) each refuse a letter that a detail and a section share. The tests: BRK-0001 on A2 with the hole's detail at 5:1 before the section passes coverage, the detail reads `A` and `A (5:1)`, and the section reads `B`, `B` and `B-B`. The sequence runs over both kinds only. A sheet painted with both views lettered `A` gets exactly the two letter findings.
- **The painter's split after a detail label.** The core's overlap policy now starts the furniture at its first `furniture` or `cell` item. A detail view's label, of role `label`, is an annotation of the detail, as the kernel's lint reads it. The test: on a mixed sheet that passes the preflight, a section letter moved onto `length`'s value before the detail's label is refused by `paint_sheet` with `overlap.annotation`. The fixture is `packages/benchhand-core/tests/drawing/fixtures/BRK-0001-mixed.sheet.json`, drawn by the real provider.
- **A dimension named `scale`.** This fix came out of the split. A detail's dimension named `scale` is painted after the detail's label, and it is no longer read as a second Scale value of the title block.
- **The 8 MiB bound on the views' SVG** counts the detail views, as each is drawn, with the ordinary views before them and the sections after. The test: with the bound 1 byte short of the three kinds together, the sheet is refused. With the bound 1 byte short of the ordinary views and the details, it is refused before any section is built.

## Known gaps

- **Section views in one row.** They stand to the right of the drawing, not in projection with their parent. A sheet with a long row of sections can need a larger size.
- **A dimension in a section.** `presentation = "section"` on a dimension or a feature still gives `drawing.unsupported`, so a section view carries no dimensions yet.
- **Plane features without `normal_axis`.** A `through` reference to a plane, or to a datum on one, gives `drawing.section_undefined` unless `normal_axis` names the plane's direction: a plane has no axis to hold.
- **The hatch angle.** It is read counter-clockwise as printed (y up), so a part with a horizontal main outline is lined "/". The prototype measured "from +x, Y down".
- **Cut faces in a part of more than one solid.** A part sheet draws one part, so one lining serves them all; two touching solids would need the prototype's 45° and 135° alternation.
- **A plane in a face of the part.** A plane that lies in an outer face shares no material between two sides, so it is refused as `section.no_material`, though it touches material.
- **The painter.** The core's painter (M4.12) paints the section's items and views like any others. Its solid fill is filled polygons, which need nothing new.
