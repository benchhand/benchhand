<!--
SPDX-FileCopyrightText: 2026 Sjors Robroek

SPDX-License-Identifier: MPL-2.0
-->

# M4.15b part three: sizes, datums and diameters in a section view

Bead bhn-hdcaj.36, batch F of its plan: the four placement items of LMP-0001 (rows 18 to 21 of the plan's
inventory). Since #1520, a section view holds only a `depth`. The lead's rule D8 widens that. A plane that a section
sees edge-on, on its own trace, may take sizes and datum indicators. A diameter across the outline needs the named
bore's own wall in the section, and no coaxial bore's wall may stand in for it. A case that can't be proven stays
`drawing.unsupported`. This is the slice of M6.4d (bhn-bn3w.9.14, the best view) that the lamp needs: the candidates
are built so that M6.4d's scoring can rank them later. The reference blocks still draw `drawing.unsupported` for
what the other batches draw, so the bead stays in part done.

## What landed

The modules this touches are `layout.py`, `section_layout.py`, `compose.py`, `checks.py` and `annotations.py`
(the `across` mark on a dimension), with `plan.py` and `section.py` for the walls a section records. All are under
`providers/kernel/src/benchhand_kernel/drawing/`. No contract, code or protocol version changes.

- **A size between planes in a section** (`section_layout.split`). A linear dimension whose features are all
  planes now goes to a section when no orthographic view sees the planes edge-on and a section does. That covers
  a depth, a thickness and a plane separation. Its extension lines leave each plane's own trace, as #1520's depth
  does. A linear dimension on an axis that only a section holds, such as an `axis_distance`, is still
  `drawing.unsupported`, now worded "a section holds sizes between planes only".
- **A datum indicator in a section** (`section_layout._section_datums`, `layout.edge_spans`). A plane datum goes to
  a section when no orthographic view draws its plane edge-on with its normal along the sheet and a section does. A
  section's trace of a plane can have gaps, such as where a bore leaves the bed face. The indicator's triangle is
  placed along the trace's own segments, never across a gap. The reconciliation now reads the section views as well
  (`checks._on_plane`). It accepts a triangle only with its base centred on a segment of the plane's own trace.
- **A bore's own wall in a section** (`section._walls`, `View.walls`). When the cutting plane holds an axis
  feature's axis, within 1e-6 in direction and 1e-5 mm in position, the section records the feature's own wall.
  That is the edges in the cutting plane of the kept side's portions of the feature's own cylinder faces, each a
  line along the axis at its radius. A coaxial bore's faces are never the feature's, so its wall is never recorded
  for it. A plane beside the axis meets the wall on a chord, so it records nothing.
- **A diameter across the outline** (`layout.across_dimension`, `layout.wall_sides`). The diameter is drawn as a
  linear dimension in the section. Its extension lines run along the axis from the ends of the feature's own wall
  on its two sides, and its dimension line crosses them beyond the view. It is placed there in two cases. In the
  first, no orthographic view sees the feature's own rim. In the second, no orthographic view holds its leader at
  the scale tried (`compose._placed_ordinary`, `section_layout.go_across`). Then the ordinary placer names the
  diameter it can't place, and the diameter goes across. The rest are placed again, at most once for each
  diameter. Either way the section must prove the wall on both sides. A diameter that carries a frame on its axis
  or an axis datum keeps its leader and its refusal, as before. The feature's centre lines stay in every
  orthographic view, and the section draws its axis.
- **The reconciliation of an across diameter** (`checks._across_reaches`). A diameter painted with a dimension line
  and no leader needs its one dimension line and its two arrows on its extension lines. Each of its two extension
  lines must lie on the line of one side of the feature's own wall in a section and start 1 mm beyond that side's
  end, running away from it. Extension lines moved onto a coaxial bore's wall on the same two lines fail it.
- **A value too wide for its span** (`layout._linear_between`). ISO 129-1 puts such a value beyond one arrow, on
  the dimension line's run. Before, a value wider than its dimension's span always crossed its own extension lines,
  so no such placement was ever kept. Now the arrows stand outside and the value stands beyond the second one. The
  seat's `⌀7.77 ±0.04` across a 3.9 mm span needs it. So does BRK-0001's 2 mm base thickness at 1:1, which now
  places at that scale. A sheet that drew before still draws the same, because no placement it kept had such a
  value.

## Acceptance

Synthetic cases are in `providers/kernel/tests/kernel/test_drawing_section_marks.py` (S), on a 40 x 10 x 40 mm plate
with two coaxial blind ⌀10 bores and a web between them. The lamp case is in `test_drawing_frame.py` (F), on the
committed LMP-0001 STEP.

| Item | Test | On origin/main |
|---|---|---|
| A thickness, a datum and a diameter that only the section sees are drawn there and pass every check | S `test_the_plate_s_thickness_datum_and_front_bore_are_drawn_in_the_section_and_pass_every_check` | error: `drawing.unsupported` |
| The datum triangle stands on a segment of its plane's own trace, not on the gap | S `test_the_datum_triangle_stands_on_a_segment_of_the_front_face_s_own_trace_not_on_its_gap` | error |
| A datum indicator slid into the trace's gap is `drawing.characteristic_missing` | S `test_a_datum_indicator_moved_onto_the_gap_of_its_trace_is_characteristic_missing` | error |
| The front bore's diameter leaves its own wall's front ends, never the rear bore's | S `test_the_front_bore_s_diameter_leaves_its_own_wall_at_the_front_never_the_rear_bore_s` | error |
| Extension lines moved onto the coaxial rear bore's wall are `drawing.characteristic_missing` | S `test_extension_lines_moved_onto_the_coaxial_rear_bore_s_wall_are_characteristic_missing` | error |
| A cut through the axis proves the wall at the radius, and a cut 2 mm beside it proves none | S `test_a_cut_through_the_axis_proves_the_bore_s_wall_and_a_cut_beside_it_proves_none` | fails: `Cut` takes no axes |
| LMP-0001's section holds `plate_thickness` 16, `cavity_roof_thickness` 4, datum A on the bed face's trace, and `⌀7.77 ±0.04` across the seat's own wall, on A3 at 1:2, and the sheet passes every check | F `test_the_base_plate_s_section_holds_its_thicknesses_datum_a_and_the_seat_s_diameter` | error: `drawing.unsupported` |
| An `axis_distance` only a section holds is still `drawing.unsupported`, now worded for sizes between planes | `test_drawing_incline.py::test_an_axis_distance_only_a_section_holds_is_unsupported_so_a_kept_bore_s_rim_earns_none` | fails: the old wording |
| On A4 alone, BRK-0001 now places every annotation at 1:1, and is too small there; its refusal names 1:5 | `test_drawing.py::test_on_a4_alone_auto_takes_each_smaller_scale_before_it_is_too_small` | fails: names 1:1 |

## Verification

- **The strip ladder** (the plan's `probe_lamp_sheets.py`, run on this branch through `task kernel-test --
  build123d`). It drops the first refused item and draws again until the sheet draws. Its evidence is
  `agent-scratch/rev-hdcaj36/probe-evidence-F.jsonl`. On LMP-0001, both ladders end with a clean sheet on A2 at
  1:1 that keeps `plate_thickness`, `cavity_roof_thickness` and datum A. The fitted ladder keeps `seat_diameter`
  as well. On main, each of the four was stripped as `drawing.layout_unplaced`, and the ladders took 23 and 24
  steps. Here they take 17 and 16. On LMP-0004, both ladders still end clean, the fitted one on A2 at 1:1, where
  main drew 1:2.
- The LMP-0001 sheet of the F case was painted through Typst and inspected. A-A holds the 16 and the 4, datum A
  under the bed face's trace left of the cavity, and `⌀7.77 ±0.04` above the seat, its value beyond the right
  arrow.
- The new tests fail on origin/main (`93f0ff665`) and passed three runs in a row on this branch. The drawing suites,
  the full build123d kernel suite and the core sheet-stage tests pass, except three tests that fail on origin/main
  as well (Known gaps).
- The suites ran on Linux aarch64 only.

## Known gaps

- **The 4's extension lines cross the cut face** in A-A, as M6.4c's pocket floor does: the cavity roof's trace ends
  inside the rim's material, and the dimension stands off the view. A dimension drawn inside the cavity would avoid
  it.
- **A diameter across the outline carries no frame or axis datum yet.** One that does keeps its leader. Datum B on
  the seat and its perpendicularity frame (batches B and C) need this, once the seat's diameter is across.
- **Only a section square to the sheet holds an across diameter.** A section that draws the axis at a slant offers
  no place for it.
- **A surface frame on a plane only a section sees** still stays in the orthographic views and is
  `drawing.layout_unplaced`. D8 covers sizes and datum indicators only.
- **Three tests fail on origin/main too**, at `93f0ff665`, this branch's base. They follow #1517 and lie outside
  this batch:
  - `test_drawing_section.py::test_two_clean_draws_give_the_same_reply_byte_for_byte` (the reply reads `fail`);
  - `test_drawing_section.py::test_a_sheet_whose_reply_passes_the_reply_bound_is_over_budget`
    (`serve._features` takes a root now);
  - `test_drawing_detail.py::test_a_reply_past_the_negotiated_message_limit_is_refused_as_over_budget` (`outDir
    isn't beneath the project root`).
