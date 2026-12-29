<!--
SPDX-FileCopyrightText: 2026 Sjors Robroek

SPDX-License-Identifier: MPL-2.0
-->

# M4.15b part four: a location, a length, a floor thickness and a stated tolerance

Bead bhn-hdcaj.36, batch D of its plan: the new linear dimensions of LMP-0001 row 16 and LMP-0004 rows 29 to 33 in
the plan's inventory. Until now a `location` and a `length` on one feature weren't measured, a `thickness` needed two
planes, and a stated `deviation_mm` was refused, all as `drawing.unsupported`. Five of the six now draw. The cable
entry's depth stays `drawing.unsupported`, because its wall has no square end to measure from (Known gaps). The
reference blocks still draw `drawing.unsupported` for the items other batches draw, so the bead stays in part done.

## What landed

The modules this touches are `annotations.py`, `layout.py`, `section_layout.py` and `checks.py`, with `resolve.py`
and `resolved.py` for what a bore's trims prove. All are under `providers/kernel/src/benchhand_kernel/drawing/`.
`drawing/annotations` goes from 0.4.0 to 0.5.0: `AnnotationDimension.operation` may now be `location`.

- **A location from its origin plane** (`annotations._origin_plane`, the lead's ruling D9). A `location` of one
  plane feature with no `datum_frame` is its distance from the coordinate frame's origin plane parallel to it. That
  plane is one of the origin's `intersection` planes that a frame axis is `normal_to`. The origin lies on it and the
  axis is square to it, so it is the frame's own coordinate plane there. The two planes must be parallel by their
  unrounded analytic normals, as #1520's depth requires. The dimension is then drawn between the two planes. For
  both LMP-0004 locations that plane is datum A. A location of two planes, one that no such plane parallels, or one on the origin
  plane itself, is `drawing.unsupported`.
- **A length of a bore or shaft** (`annotations._axis_length`, `resolve._square_ends`). A `length` of one axis
  feature is the distance between its ends. Each end must be a whole circle of the cylinder square to its axis: at
  each end, the arcs of the feature's faces must go once round together. Each arc is read from its own analytic
  circle, with no point of it sampled. A cylinder face bounded by two such circles is the band between them, so no
  part of it lies beyond either end. An end trimmed at a slant or by another curved face leaves less than a turn of
  such arcs, and the length is `drawing.unsupported` (`AxisFeature.square_ends`).
- **A length in a section** (`layout.length_ends`, `layout.length_dimension`). A view of the whole part proves no
  wall, so a length goes to a section whose cutting plane holds the axis. That section must record the feature's own
  wall (batch F, `View.walls`) on a side that reaches both ends of the axis. The extension lines run square to the axis,
  away from it. A visible outline of the section may run on from the wall's end along an extension line's own line.
  Then the outline serves as that part of the extension line, and the painted line leaves the outline's far end
  (`layout.outline_reach`). The outline is one stretch of visible segments, joined only at model-space precision,
  and the wall's end lies on it. ISO 129-1 permits an outline as an extension line (assumption, not checked against
  the standard's text). Without this, LMP-0001's lower extension line would lie on the bed face's outline, and the
  fatal extension check would refuse it. A length that no view proves is `drawing.unsupported`.
- **A thickness from a blind bore's floor** (`resolve._floor`, `resolved.floor_id`). The floor faces of an axis
  feature, when all of them lie at one end, resolve as a plane feature of their own, `<bore>.floor`. No `[drawing]`
  id holds a dot, so that id names no other feature. A `thickness` that names a bore is measured from its floor to the
  other plane. The section places it on the floor's own trace. A floor lies inside the part, so an orthographic view
  draws it hidden, if at all: only a section's trace is its edge (`PlaneFeature.floor_of`, `layout.edge_on`). The
  annotation model's `features` list the record's own ids, `insert_hole` and `cap_top`, never the floor's internal id.
  A bore with no floor is `drawing.unsupported`.
- **A fit and a thickness from the floor** (`annotations._fitted`). A fit on a bore is its diameter's fit. So it
  follows neither a thickness from the bore's floor nor the bore's length. Before, `fits.dimension_fit` read the
  record's features, so the insert hole's `±0.05` would have followed the 2.3 and been refused as
  `drawing.fit_mismatch`.
- **A stated tolerance** (`annotations.stated_tolerance`). A `deviation_mm` follows the size as its limit deviations
  (`fits.deviations`, ISO 129-1), as `1 +0.1/0`. Limits whose lower deviation isn't below the upper state no zone, so
  they are `drawing.tolerance_invalid`. A tolerance policy of the dimension's own stays `drawing.unsupported`. A size
  that states a tolerance and also takes a fit would paint two limits for one size, so it is `drawing.table_invalid`.
- **The reconciliation** (`checks._requested`, `checks._length_reaches`). Each dimension must reach the features it
  is measured between (`annotations.measured_features`): a location reaches its origin plane and its plane, and a
  floor's thickness reaches the floor's trace and the other plane. A length needs two extension lines in one
  section. Each leaves one end of a side of the feature's own wall, or that end's outline, 1 mm beyond it and square
  to the axis, and the two leave two different ends. The painted value must end with the tolerance the record
  states, read from the record, so a model and a painting that both drop it don't hide it.

## Acceptance

Synthetic cases are in `providers/kernel/tests/kernel/test_drawing_linear.py` (L), on a 40 x 20 x 20 mm block with a
step face at z 15 and a blind ⌀10 bore down to a floor at z 8. The lamp cases are in `test_drawing_frame.py` (F), on
the committed LMP-0001 and LMP-0004 STEPs. Each case fails on origin/main (`2adf9a816`), the branch's base.

| Item | Test | On origin/main |
|---|---|---|
| The step's location `15 +0.1/0`, the bore's length 12 and the floor's thickness 8 are drawn in the section, and the sheet passes every check | L `test_a_location_a_bore_s_length_and_a_thickness_from_its_floor_are_drawn_in_the_section_and_pass_every_check` | error: `drawing.unsupported` |
| The annotation model names the record's features and validates as 0.5.0 with its `location` | L `test_the_annotation_model_names_the_record_s_features_and_validates_with_its_location` | error |
| The length leaves the wall's end at the floor, and the top face's far end at the mouth | L `test_the_bore_s_length_leaves_its_own_wall_at_the_floor_and_the_top_face_s_outline_at_the_mouth` | error |
| A length slid 1 mm along the axis, all its marks still joined, is `drawing.characteristic_missing` | L `test_a_length_whose_extension_lines_moved_off_the_wall_s_ends_is_characteristic_missing` | error |
| A location whose model and painted value both drop `+0.1/0` is `drawing.characteristic_missing` | L `test_a_location_painted_without_its_stated_tolerance_is_characteristic_missing` | error |
| A blind bore resolves its floor and its square ends; a bore trimmed by a cross bore has no square end | L `test_a_blind_bore_resolves_its_floor_as_a_plane_and_its_square_ends` | fails: no floor |
| A length of a bore trimmed by a cross bore, a thickness from a through bore, a location that no origin plane parallels and a location of two planes are `drawing.unsupported` | L `test_a_length_of_a_bore_trimmed_by_another_bore_is_unsupported`, `test_a_thickness_from_a_bore_with_no_floor_is_unsupported`, `test_a_location_of_a_plane_no_origin_plane_parallels_is_unsupported`, `test_a_location_of_two_planes_is_unsupported` | fails: other messages |
| Limits with no zone are `drawing.tolerance_invalid`; a tolerance policy of its own stays `drawing.unsupported` | L `test_a_tolerance_with_no_zone_or_a_policy_of_its_own_is_refused` | fails: other messages |
| A stated tolerance and a fit on one size are `drawing.table_invalid`; a bore's fit follows neither its length nor a thickness from its floor | L `test_a_stated_tolerance_on_a_size_that_takes_a_fit_too_is_table_invalid` | fails |
| A front view that sees the floor edge-on takes no thickness from it: the section does | L `test_a_view_of_the_whole_part_that_sees_the_floor_edge_on_takes_no_thickness_from_it` | error |
| LMP-0001's `cavity_wall_height` 4 stands in A-A beside the two thicknesses, and the sheet passes every check | F `test_the_base_plate_s_cavity_wall_height_is_its_outer_wall_s_length_in_the_section` | error: `drawing.unsupported` |
| LMP-0004's `counterbore_depth` `1 +0.1/0` and `knuckle_width` `7 +0.2/0` stand in the plan, `cap_inner_depth` 30.231 and `insert_floor_thickness` 2.3 in A-A, with the fits, and the sheet passes every check | F `test_the_head_s_locations_cap_depth_and_floor_thickness_are_drawn_with_their_tolerances` | error |
| `cable_entry_depth` is `drawing.unsupported`, worded for its ends | F `test_the_cable_entry_s_depth_between_ends_no_plane_squares_is_unsupported` | fails: the old wording |

Three resolve cases now state the square ends their bores have, and the insert hole's case states its floor:
`test_a_bore_split_into_two_cylinder_faces_is_one_axis`, `test_a_blind_bore_is_its_cylinder_with_the_floor_at_its_end`
and `test_the_floor_that_caps_a_blind_bore_is_its_floor`.

## Verification

- **The strip ladder** (the plan's `probe_lamp_sheets.py`, run on this branch through `task kernel-test --
  build123d`). It drops the first refused item and draws again until the sheet draws. Its evidence is
  `agent-scratch/rev-hdcaj36/probe-evidence-D.jsonl`. On LMP-0001, both ladders end with a clean sheet on A2 at 1:1
  that keeps `cavity_wall_height`. On LMP-0004, both end with a clean sheet on A2 at 1:2 that keeps
  `counterbore_depth`, `knuckle_width`, `cap_inner_depth` and `insert_floor_thickness`. The one D item they strip is
  `cable_entry_depth`, for its ends. On main (batch F's `probe-evidence-F-fix1.jsonl`), all six were stripped as
  `drawing.unsupported`, and the LMP-0004 ladders took 39 and 37 steps. Here they take 32 and 30.
- Both lamp sheets were painted through Typst, with the core's guards and its PDF, and inspected. LMP-0001's A-A
  holds the 4 to the left of the plate, its lower extension line running on from the bed face's outline. LMP-0004's
  plan holds `1 +0.1/0` and `7 +0.2/0` beside the knuckle. Its A-A holds 30.231 beside the cap and 2.3 below it.
- The suites ran on Linux aarch64 only.

## Known gaps

- **`cable_entry_depth` stays `drawing.unsupported`.** The cable entry's wall meets the neck's curved surface below
  and runs into the cable run above. So neither end is a whole circle square to its axis, and its 28.17 is only the
  lowest corner of an intersection curve. A depth from `cable_entry_floor`, or a ruling on what the record means,
  would draw it.
- **The core credits a bore's fit to a thickness from its floor.** `sheet_stage._painted_fits` takes every fit on
  a size dimension's features. `insert_floor_thickness` names `insert_hole`, so the core would expect IF-005's
  `±0.05` after the 2.3 and refuse LMP-0004's sheet. That is chain R's module, so this batch leaves it to batch K.
- **A location from a `datum_frame`** is still `drawing.unsupported`. D9 covers a location with none.
- **An extension line from a length's end crosses the cut face** where no outline runs on from it, as the plate's 4
  of batch F does.
