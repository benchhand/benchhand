<!--
SPDX-FileCopyrightText: 2026 Sjors Robroek

SPDX-License-Identifier: MPL-2.0
-->

# M6.4c: a depth between parallel inclined planes

Bead bhn-bn3w.9.13. It rewrites bhn-rml; the lead closes or moves that bead. The design is design-v8.8 §M6.4c. The
same pull request fixes bhn-b3skz, a view from the rear that failed validation. M6.4d (bhn-bn3w.9.14) is split out
and not started.

## What landed

- **Contracts** (ADR-0017).
  - `drawing/annotations` 0.3.0 adds `depth` to `AnnotationDimension.operation`. Open pull request #1509 takes
    0.3.0 as well, so whichever merges second takes 0.4.0.
  - `drawing/sheet` 0.4.0 adds `rear` to `SheetView.beside` (bhn-b3skz, below).
- **The depth** (`annotations.py`). A `depth` between two parallel planes is their distance along the normal,
  measured on the STEP. Two planes that aren't parallel are refused with the new kernel code
  `drawing.depth_not_parallel`, which names both.
- **A dimension drawn at a slant** (`layout.py`). Some views see both planes edge-on but draw their normal at a
  slant. There the dimension stands off the view along the planes' edges, and its dimension line runs along the
  normal. Its value stands upright, centred beyond the line's middle. A plane square to the sheet is drawn as
  before, and the existing sheets are unchanged.
- **A dimension in a section view** (`section_layout.py`, `compose.py`, `checks.py`). Some linear dimensions fit in
  no orthographic view but do fit in a section view. They are placed once the sections are arranged, by the same
  placer. The placer keeps them clear of everything painted and of every view's edges. They are laid out again with
  the same choices once the sheet is centred. The checks read the section views as well, so the extension lines
  and the reconciliation hold the depth to the section in which it is drawn.
- **No view that shows the depth** (`section_layout.refuse_unshown_depths`). Suppose no orthographic or section view
  of the sheet sees the two planes edge-on. The sheet draws no auxiliary view yet, so the depth is
  `drawing.unsupported`, which names the dimension and its planes. The check runs before any view is drawn.
- **The core** (`sheet_stage.py`, `build_job.py`). A `draw_sheet` refusal whose every finding is
  `drawing.unsupported` is no longer a failed sheet. The part's `drawing.sheet` reads `unknown` with
  `drawing.unsupported`, and its report holds the kernel's findings, which name the characteristic.
  `release.prepare` lists the sheet for a waiver. Its PDF leaves the build's plan, so the build is whole and
  attached. A refusal with any other finding still reads `fail`, as before.
- **`tests/fixtures/bracket-sheet-incline`**. BRK-0001 is a block whose top runs down a 30° ramp, with a pocket
  4 deep sunk square to the ramp. The ramp and the pocket floor are inclined to the plan and the front view. Only
  the section `section_a`, cut square to x through the pocket, sees both edge-on.
- **bhn-b3skz**. The layer places the view `opposite` the principal view to the right of every other view, with
  `beside = "rear"` (M4.15b). That placement matches the design (`docs/phases/m4-15b-lamp-sheets.md`), but
  `SheetView.beside` had no `rear`, so `draw_sheet` refused its own sheet with a `ValidationError`. The contract was
  wrong, and it now lists `rear`.

### Kernel refusals that now read `unknown`

Each of these `drawing.unsupported` refusals used to read `fail` and now reads `unknown`, which a release waives,
unless the same refusal holds another finding:

- `intent.py`: a table field the sheet doesn't honour, such as a view selector, a feature field, a presentation
  other than auto, or a size that no dimension gives.
- `annotations.py`: an operation or characteristic with no rule, a stated or reference tolerance, a `count` or
  `centre` the sheet can't honour, or planes that aren't parallel for an operation other than `depth`.
- `plan.py`: a view that isn't orthographic, a selector that gives no direction, or a view that is no principal
  projection.
- `resolve.py`: faces that form no one feature, such as a groove that splits a cylinder.
- `compose.py`: a portrait sheet, a size other than ISO A, or a view scale the sheet doesn't draw.
- `detail.py`, `detail_draw.py`: a detail's scale that is `auto` or doesn't enlarge, or a feature no view draws
  as a round seen along its axis.
- `fits.py`: a fit on a radius. `frame.py`: a `coordinate_frame` the layer can't resolve.
- `layout.py`: a datum or surface frame on a feature that isn't a plane, or an axis frame with no size dimension.
- `views.py`: a view's SVG the layer can't read.
- `section_layout.py`: the new refusal of a depth that no view shows.

## Verification

The kernel tests ran through `draw_sheet` on the real kernel-build123d provider. They used the STEP that the real
provider built from the fixture. The core tests ran on a copy of `bracket-sheet`, with the kernel answering as the
provider answers a depth that no view shows.

| Acceptance | Test | On origin/main |
|---|---|---|
| the 30° pocket's depth reads its modelled 4 within 0.001 mm in the section that sees both planes edge-on | `test_drawing_incline.py::test_the_pocket_depth_reads_its_modelled_value_in_the_section_that_shows_both_planes_edge_on` | error: `depth` is refused |
| with the section removed, the depth is `drawing.unsupported`, naming it | `test_without_the_section_the_depth_is_unsupported_naming_it` | fails: another message |
| then `drawing.sheet` is `unknown` and `release.prepare` lists it for a waiver | `test_build_sheets.py::test_a_sheet_the_kernel_can_t_draw_reads_unknown_leaves_the_plan_and_release_prepare_lists_it_for_waiver` | fails: `fail` |
| non-parallel planes are `drawing.depth_not_parallel` | `test_a_depth_between_planes_that_aren_t_parallel_is_refused_with_depth_not_parallel` | fails |
| an orthographic view that sees both planes edge-on holds the depth at a slant | `test_an_orthographic_view_that_sees_both_planes_edge_on_holds_the_depth_at_a_slant` | fails |
| a depth deleted, or an extension line moved off the floor, is `drawing.characteristic_missing` | `test_deleting_the_depth_from_the_painted_list_is_characteristic_missing`, `test_an_extension_line_moved_off_the_floor_s_edge_is_characteristic_missing` | error |
| the sheet is byte-identical across two runs | `test_a_sheet_is_byte_identical_across_two_runs` | fails |
| a refusal with another finding beside `drawing.unsupported` still fails | `test_a_kernel_refusal_with_another_finding_beside_drawing_unsupported_still_fails_the_sheet` | passes: it guards the old behaviour |
| a view from the rear is a valid painted list (bhn-b3skz) | `test_drawing_frame.py::test_the_view_from_the_rear_is_a_valid_painted_list` | fails: `ValidationError` |

- BRK-0001's sheet is drawn on A3 at 2:1. It reads `30` and `25` in the front view and `40` in the top view. The
  depth reads `4` in A-A, along the ramp's normal at 60° to the sheet's x. Its checks find nothing.
- `test_drawing.py`, `test_drawing_section.py`, `test_drawing_fillets.py`, `test_drawing_detail.py`,
  `test_drawing_frame.py` and `test_drawing_general.py` pass in the build123d suite, 247 tests, so the existing
  sheets didn't move. The new tests passed three runs in a row.
- The suites ran on Linux aarch64 only.

## Known gaps

- **The value of a slanted dimension stands upright**, as in ISO 129-1's unidirectional reading. The other values
  on the sheet read aligned. An aligned slanted value needs a text angle in `drawing/sheet`.
- **The pocket floor's extension line crosses the cut face** in A-A, because the depth stands off the view along
  the planes' edges. A depth drawn inside the pocket's mouth would avoid it.
- **Only `depth` gets the refusal of no view.** A `plane_separation` between inclined planes that no view sees
  edge-on is still `drawing.layout_unplaced`.
- **Auxiliary views** come after 0.3.0, as the design says.
