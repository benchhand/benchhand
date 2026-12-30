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
- **A length of a bore or shaft** (`annotations._axis_length`, `resolve._rims`). A `length` of one axis feature
  is the distance between its two rims. Each end of the faces' exact extent along the axis must be a rim: the trim
  edges there that are arcs of the cylinder's circle, each read from its own analytic circle, must close one cycle,
  each vertex ending exactly two of them. No sum of arcs is read, so a notch through a rim, however narrow, leaves
  two vertices that end one arc each. The length is measured between the rims' centres (`AxisFeature.rims`). An end
  trimmed at a slant, by another curved face or by a notch is `drawing.unsupported`.
- **A length in a section** (`layout.length_ends`, `layout.length_dimension`). A view of the whole part proves no
  wall, so a length goes to a section whose cutting plane holds the axis. That section must record the feature's own
  wall (batch F, `View.walls`) on a side that reaches both ends of the axis. The extension lines run square to the axis,
  away from it. A visible outline of the section may run on from the wall's end along an extension line's own line.
  Then the outline serves as that part of the extension line, and the painted line leaves the outline's far end
  (`layout.outline_reach`). The outline is a chain of the view's visible straight edges of the part (`View.lines`),
  never a sampled chord of a curved one, each holding the point where the last ended and each on the line through
  the wall's end, both to 1e-6 mm in model space, so a gap, an offset, a kink or a curve stops it. A side whose extension lines both leave the wall's own ends is placed before one that reuses an outline,
  so the dimension starts visibly at the feature where it can. ISO 129-1 permits an outline as an extension line
  (assumption, not checked against the standard's text). Without this, LMP-0001's lower extension line would lie on the bed face's outline, and the
  fatal extension check would refuse it. A length that no view proves is `drawing.unsupported`.
- **A thickness from a blind bore's floor** (`resolve._floor`, `resolve._closure`, `resolved.floor_id`). A bore's
  one plane face resolves as a plane feature of its own, `<bore>.floor`, when it is a proven blind-bore closure: the
  feature is a bore, not a shaft; the face's outer boundary is exactly the bore's rim at its end; it has no inner
  boundary; and its outward normal points into the bore. A through counterbore's shoulder is an annulus, and a
  shaft's end cap closes a shaft, so neither is a floor. No `[drawing]` id holds a dot, so that id names no other
  feature. A `thickness` that names one bore is measured from its floor to a plane opposite it on its material side,
  one that faces away from the floor and lies beyond it, away from the mouth (`annotations._from_floor`), and that
  the part's material joins it to: along the bore's axis, material fills the whole way from the floor to where the
  axis meets the other plane (`resolve.refuse_floor_gaps`). The section places it on the floor's own trace. A floor lies inside the part, so an orthographic view
  draws it hidden, if at all: only a section's trace is its edge (`PlaneFeature.floor_of`, `layout.edge_on`). The
  annotation model's `features` list the record's own ids, `insert_hole` and `cap_top`, never the floor's internal id.
  A bore with no floor is `drawing.unsupported`.
- **A fit and a thickness from the floor** (`fits.sized_by`, `annotations._fitted`). A fit on a bore is its
  diameter's fit. So neither a thickness from the bore's floor nor the bore's length sizes the bore. The kernel and
  the core hold one rule, `sized_by`: a length of one feature sizes none, and a thickness of two sizes neither that is
  an axis. A feature is an axis when its `features.json` locator holds a cylinder patch (`fits.axis_features`), the
  test the resolver's face matching implies. So such a bore with a size intent gets its diameter added to carry its
  fit, and the core expects the fit there and not on the length or thickness. A fit on a thickness's other plane
  follows the thickness. The core refuses a reply for a fit on a feature the table names only by a length or a
  thickness from its floor when no dimension or added diameter carries the fit (`sheet_stage._fit_uncarried`). Before the build the core reads no
  `features.json` and takes a thickness to size both; the feature is fitted either way. A fit on such a bore with no
  size intent would be painted nowhere, so it is `drawing.unsupported`.
- **A stated tolerance** (`annotations.stated_tolerance`). A `deviation_mm` follows the size as its limit deviations
  (`fits.deviations`, ISO 129-1), as `1 +0.1/0`. Limits whose lower deviation isn't below the upper state no zone, so
  they are `drawing.tolerance_invalid`. A tolerance policy of the dimension's own stays `drawing.unsupported`. A size
  that states a tolerance and also takes a fit would paint two limits for one size, so it is `drawing.table_invalid`.
- **The reconciliation** (`checks._requested`, `checks._length_reaches`). Each dimension must reach the features it
  is measured between (`annotations.measured_features`): a location reaches its origin plane and its plane, and a
  floor's thickness reaches the floor's trace and the other plane. A length needs two extension lines in one
  section. Each leaves one end of a side of the feature's own wall, or that end's outline, 1 mm beyond it and square
  to the axis, on that end's line to 1e-6 mm in model space, and the two leave two different ends. The painted value must end with the tolerance the record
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

## Review r1 (PR #1537)

GPT r1 found five P0s and a P2. Each regression fails on `f79470fa`, the reviewed head.

| Finding | Regression |
|---|---|
| A rim notched by 8.4e-7 rad passed as a square end | L `test_a_length_of_a_shaft_with_a_notch_through_one_rim_is_unsupported`; the whole shaft draws, `test_a_shaft_whose_rims_are_whole_is_drawn_its_length_between_them` |
| An outline 0.008 mm off the wall's line moved the extension line | L `test_an_outline_serves_as_an_extension_line_only_where_it_continues_the_wall_s_end_exactly`, `test_a_length_whose_extension_line_leaves_an_edge_that_only_lies_near_the_outline_is_characteristic_missing` |
| A foreground step edge stood in for an occluded floor's location | L `test_a_location_whose_plane_only_another_face_s_edge_covers_in_a_view_of_the_whole_part_is_unsupported` |
| `[bore, top_face]` measured the cavity; an annulus or a shaft's end cap passed as a floor | L `test_a_thickness_from_a_bore_s_floor_to_a_face_on_its_open_side_is_unsupported`, `test_a_thickness_from_a_floor_a_through_hole_runs_on_through_is_unsupported`, `test_a_shaft_s_end_cap_is_no_floor` |
| An interface bore sized only by its length or a floor thickness lost its fit | L `test_an_interface_bore_sized_only_by_its_length_gets_its_fitted_diameter_added`, `test_an_interface_bore_whose_floor_s_thickness_is_its_only_size_gets_its_fitted_diameter_added`, `test_a_size_from_a_fitted_bore_with_no_size_intent_is_unsupported`; core `test_a_fit_on_a_bore_whose_only_size_is_its_length_is_credited_on_the_diameter_the_kernel_adds`, `test_a_thickness_from_a_bore_s_floor_gives_the_bore_no_size_and_the_plane_its_own`; F `test_the_head_s_locations_cap_depth_and_floor_thickness_are_drawn_with_their_tolerances` adds the insert hole's diameter |
| (P2) No edge-on view gave `layout_unplaced` | L `test_a_location_or_a_floor_thickness_no_view_sees_edge_on_is_unsupported` |

## Delta review (PR #1537, fix1)

GPT's delta review found four more P0 false credits. Where ownership or visibility is ambiguous within a tolerance,
the sheet now refuses with `drawing.unsupported`. Each regression fails on `80703000d`, the reviewed head, and on its
re-cut `db41473bc`.

| Finding | Regression |
|---|---|
| A ray lifted 1e-4 mm off the plane cleared a pad 5e-5 mm higher in front of it, whose stroke then stood for the plane's edge | L `test_a_location_whose_plane_a_pad_a_hair_higher_hides_in_a_view_of_the_whole_part_is_unsupported` |
| An extension line slid 0.008 sheet mm sideways passed, and a sampled chord of a curve served as an outline | L `test_a_length_whose_mouth_extension_line_slid_sideways_off_the_outline_s_line_is_characteristic_missing`, `test_a_sampled_chord_of_a_curved_edge_on_the_extension_line_serves_as_no_outline` |
| A floor's thickness was measured to a plane across a relief cut, with no material between them | L `test_a_thickness_from_a_floor_to_a_face_no_material_joins_it_to_is_unsupported` |
| A fit on a thickness's other plane was dropped, and the core credited a bare length of a fitted bore with no size intent | L `test_a_fit_on_the_plane_a_floor_s_thickness_is_measured_to_follows_the_thickness`; core `test_a_bare_length_of_a_fitted_bore_with_no_size_intent_is_never_credited` |

The two outline cases of review r1 now tamper `View.lines`, which the reach reads. A fitted feature that no
dimension sizes is now told to take a diameter dimension, not a size dimension.

The section's centre-line check took a length of one bore for a diameter across the outline; it now reads only a
`diameter` (`checks._section_centre_findings`).

## Delta review 2 (PR #1537, fix2)

GPT's second delta review found three P0 false credits at the tolerance's edge, and two P2s. Each fix is a refusal.
Each regression fails on `ece2cc6c8`, the reviewed head.

| Finding | Regression |
|---|---|
| A foreground pad whose top is coplanar with the named plane touched the box in front of the corner with no volume, so the corner passed as clear and the pad's stroke stood for the plane's edge. Now no other face of the part than the plane's own and their neighbours may come within the attachment tolerance of the plane's strip ahead of the corner (`detail_draw._coincident_ahead`) | L `test_a_location_whose_plane_a_coplanar_foreground_pad_covers_in_a_view_of_the_whole_part_is_unsupported` |
| An outline 0.75 of the model-space tolerance off the wall's line, and an extension line another 0.75 off the outline's far end, passed. Now the extension line lies on the wall end's own line (`checks._leaves_end`, `layout.length_walls`) | L `test_a_length_whose_outline_and_extension_line_each_lie_just_within_the_tolerance_is_characteristic_missing` |
| A floor's thickness was measured to the bed face's plane where the axis runs on into a boss under it. Now the axis must meet the plane inside one of its own trimmed faces (`BRepClass_FaceClassifier`, `resolve._meets_own_face`) | L `test_a_thickness_from_a_floor_whose_axis_leaves_through_a_boss_under_the_other_plane_is_unsupported` |
| The ruling's own consequence: the notched bracket's end face, named by its rear half, lies behind its coplanar front half in the front view. `base_end_face` of both BRK parts of `bracket-sheet-fillets`, and BRK-0002's committed `features.json`, now name the front half | `test_drawing_fillets.py` `test_the_end_face_s_rear_half_behind_its_coplanar_front_half_gives_no_length_in_the_front_view` |
| (P2) The corner probes were outside every cap. Now `MAX_CORNER_PROBES` bounds them before the views are drawn, refusing with `drawing.unsupported` | L `test_the_corners_a_sheet_probes_for_its_planes_edges_are_bounded_before_any_is_probed` |

The other P2, the stale verbatim result below, is now labelled as the pre-H(a) result.

## Verification

- **The strip ladder** (the plan's `probe_lamp_sheets.py`, run on this branch through `task kernel-test --
  build123d`). It drops the first refused item and draws again until the sheet draws. Its evidence is
  `agent-scratch/rev-hdcaj36/probe-evidence-D.jsonl`. On LMP-0001, both ladders end with a clean sheet on A2 at 1:1
  that keeps `cavity_wall_height`. On LMP-0004, both end with a clean sheet on A2 at 1:2 that keeps
  `counterbore_depth`, `knuckle_width`, `cap_inner_depth` and `insert_floor_thickness`. The one D item they strip is
  `cable_entry_depth`, for its ends. On main (batch F's `probe-evidence-F-fix1.jsonl`), all six were stripped as
  `drawing.unsupported`, and the LMP-0004 ladders took 39 and 37 steps. Here they take 32 and 30. After review r1
  (`probe-evidence-D-fix1.jsonl`) they end the same, in the same steps: the five D items draw, and
  `cable_entry_depth` is stripped for its ends. Before the re-cut onto H(a) (`80703000d`), LMP-0004's verbatim
  table refused `cable_entry` and `cap_inner_wall` for a general size no dimension gives, since a length between a
  bore's ends gives it none. That is the pre-H(a) result: since the re-cut, the model note gives an unfitted general
  size that no dimension gives, so neither is refused for it.
- Both lamp sheets were painted through Typst, with the core's guards and its PDF, and inspected. LMP-0001's A-A
  holds the 4 to the left of the plate, its lower extension line running on from the bed face's outline. LMP-0004's
  plan holds `1 +0.1/0` and `7 +0.2/0` beside the knuckle. Its A-A holds 30.231 beside the cap and 2.3 below it.
- The suites ran on Linux aarch64 only.

## Known gaps

- **`cable_entry_depth` stays `drawing.unsupported`.** The cable entry's wall meets the neck's curved surface below
  and runs into the cable run above. So neither end is a whole circle square to its axis, and its 28.17 is only the
  lowest corner of an intersection curve. A depth from `cable_entry_floor`, or a ruling on what the record means,
  would draw it. Batch D2 draws it on the full-diameter basis the record now states (the lead's ruling D10,
  `m4-15b-d2-full-diameter-length.md`).
- **A plane's edge in a view of the whole part is proven corner by corner.** No material may lie between the
  plane's corner nearest the viewer and the viewer, within the attachment tolerance (0.01 sheet mm) of the corner on
  the plane's outward side and either side of it (`detail_draw._attachment_clear`); or, behind material, the view
  must draw a hidden stroke there and no visible one. Material in it that hides none of the edge still refuses the
  plane, as does a face that runs along the view at the corner, even though its edge is drawn. On the first path, no
  face of the part but the plane's own and those sharing a corner with them may come within that tolerance of the
  plane's strip ahead of the corner either (`detail_draw._coincident_ahead`). A coplanar foreground face refuses the
  plane even where it is flush and its corners project onto the plane's, as does a face just below the plane whose
  edge hides none of the plane's. So the notch of `bracket-sheet-fillets` splits the base's end face into two
  coplanar halves, and the front view draws only the front half's edge: `base_end_face` now names the front half,
  and named by the rear half, the front view places no `length`.
- **The core reads `features.json` only once a sheet is drawn.** Its plans before the build take a thickness to size
  the bore it names, which credits the same limits.
- **A location from a `datum_frame`** is still `drawing.unsupported`. D9 covers a location with none.
- **An extension line from a length's end crosses the cut face** where no outline runs on from it, as the plate's 4
  of batch F does.
