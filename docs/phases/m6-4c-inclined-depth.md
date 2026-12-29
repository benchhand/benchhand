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
  - `drawing/annotations` 0.4.0 adds `depth` to `AnnotationDimension.operation`. Pull request #1509 merged first
    with 0.3.0 and `circular_runout`, so this change takes 0.4.0 and keeps both.
  - `drawing/sheet` 0.4.0 adds `rear` to `SheetView.beside` (bhn-b3skz, below).
- **The depth** (`annotations.py`). A `depth` between two parallel planes is their distance along the normal,
  measured on the STEP along their common unit normal. Two planes count as parallel only when the cross product of
  their normalised analytic normals is at most 1e-9, about 6e-8°. The test and the measure read the STEP's
  unrounded normals and a point on each plane (`PlaneFeature.exact_normal`, `exact_point`); the normal is rounded
  to nine places only for output, since two normals 1.15e-9 apart can round alike. Two planes that aren't parallel are refused with
  the new kernel code `drawing.depth_not_parallel`, which names both. A cosine test near 1 would pass a wedge of up
  to 0.0026°.
- **A dimension drawn at a slant** (`layout.py`). Some views see both planes edge-on but draw their normal at a
  slant. There the dimension stands off the view along the planes' edges, and its dimension line runs along the
  normal. Its value stands upright, centred beyond the line's middle. A plane square to the sheet is drawn as
  before, and the existing sheets are unchanged.
- **A depth in a section view** (`section_layout.py`, `compose.py`, `checks.py`). Some depths fit in
  no orthographic view but do fit in a section view. Any other linear dimension that only a section holds is
  `drawing.unsupported`: a section can't yet prove that a circle it draws is the named bore's own rim, not a
  coaxial bore's that the cut keeps. They are placed once the sections are arranged, by the same
  placer. The placer keeps them clear of everything painted and of every view's edges. They are laid out again with
  the same choices once the sheet is centred. The checks read the section views as well, so the extension lines
  and the reconciliation hold the depth to the section in which it is drawn.
- **A plane's own edge in a section** (`section.build_section`, `plan.View.traces`). A section draws only the part's
  kept side. Each plane feature now carries its STEP face indices, and the section records where its cut meets
  the kept side's portions of those faces, the faces it draws. A face that only touches the cut from the removed
  side has no portion there, so no edge. The placer and the reconciliation use that trace as the plane's edge, never the plane's projected
  corners. So another face's stroke on the same line of the sheet can't stand for it. A plane that the cut doesn't
  meet has no edge in the section, and a depth that no drawn view holds is `drawing.unsupported`
  (`section_layout.refuse_undrawn_depth`).
- **No view that shows the depth** (`section_layout.refuse_unshown_depths`). Suppose no orthographic or section view
  of the sheet sees the two planes edge-on. The sheet draws no auxiliary view yet, so the depth is
  `drawing.unsupported`, which names the dimension and its planes. The check runs before any view is drawn.
- **The core** (`sheet_stage.py`, `build_job.py`). A `draw_sheet` refusal whose every finding is
  `drawing.unsupported` is no longer a failed sheet. The part's `drawing.sheet` reads `unknown` with
  `drawing.unsupported`, and its report holds the kernel's findings, which name the characteristic.
  `release.prepare` lists the sheet for a waiver. Its PDF leaves the build's plan, so the build is whole and
  attached. A refusal with any other finding still reads `fail`, as before. The provider's reply carries at most
  1,000 findings. When the first 1,000 are all `drawing.unsupported` and a later one isn't, that later finding
  takes the last place (`serve.bounded`), so a cut reply never reads as waivable.
- **Invalid input is a hard refusal.** A table that contradicts itself or the part is the new kernel code
  `drawing.table_invalid`. That covers two views by one id, a count's two features that name one face, fit texts
  that disagree, and a left-handed `coordinate_frame`. A view SVG without its svg element or viewBox is
  `drawing.render_failed`. Neither is waived.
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
- `fits.py`: a fit on a radius. `frame.py`: a `coordinate_frame` the layer can't resolve, other than a left-handed
  one.
- `layout.py`: a datum or surface frame on a feature that isn't a plane, or an axis frame with no size dimension.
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
| a floor 0.001° off the ramp is `drawing.depth_not_parallel`, with no sheet | `test_a_floor_tilted_a_thousandth_of_a_degree_is_depth_not_parallel_and_draws_no_sheet` | fails on 6452ed90: `pass` |
| a twin pocket that the section discards draws no sheet, though its floor projects onto the drawn one | `test_a_depth_of_a_twin_pocket_the_section_discards_draws_no_sheet` | fails on 6452ed90: `pass` |
| a refusal of 1,000 unsupported findings and then a hard one keeps the hard one in the reply | `test_a_refusal_past_the_reply_s_findings_keeps_a_hard_finding_after_a_thousand_unsupported` | fails on 6452ed90 |
| the core reads that capped reply as `fail` | `test_build_sheets.py::test_a_capped_kernel_refusal_that_keeps_a_hard_finding_after_999_unsupported_fails_the_sheet` | passes: it guards the core |
| two views by one id fail the sheet as `drawing.table_invalid` | `test_build_sheets.py::test_a_kernel_refusal_of_a_table_that_names_two_views_by_one_id_fails_the_sheet`, `test_drawing_detail.py::test_a_view_id_that_two_views_share_is_refused_with_no_sheet` | fails: `drawing.unsupported` |
| a ramp and floor at atan2(3, 4) ± 5.75e-10 rad, alike at nine places, are `drawing.depth_not_parallel`, with no sheet | `test_a_wedge_that_rounding_to_nine_places_hides_is_still_depth_not_parallel` | fails on 954fa4e37: `pass` |
| a pad's front that the cut at x 0 only touches from the removed side has no edge in the section | `test_a_pad_s_front_the_cut_only_touches_from_the_removed_side_has_no_edge_in_the_section` | fails on 954fa4e37: a sheet |
| a cut through the pad holds its depth, 15 (the positive control) | `test_a_cut_through_the_pad_holds_its_depth_from_the_rail_s_rear` | passes: it guards the placement |
| an `axis_distance` only a section holds is `drawing.unsupported`, so a kept coaxial bore's rim earns none | `test_an_axis_distance_only_a_section_holds_is_unsupported_so_a_kept_bore_s_rim_earns_none` | fails on 954fa4e37: a sheet |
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
- **A section draws a plane's edge only where its cut meets the plane.** A plane behind the cut that the section
  would show is not taken for drawn, so a depth on it is refused rather than placed.
- **The release test** asserts the waiver listing, but not that approval refuses without the waiver or that the
  prepared payload leaves out the PDF.
- **A section holds only a `depth`.** An `axis_distance` or other linear dimension that only a section sees is
  refused until a section can prove a bore rim's ownership.
- **Only `depth` gets the refusal of no view.** A `plane_separation` between inclined planes that no view sees
  edge-on is still `drawing.layout_unplaced`.
- **Auxiliary views** come after 0.3.0, as the design says.
