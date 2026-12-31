<!--
SPDX-FileCopyrightText: 2026 Sjors Robroek

SPDX-License-Identifier: MPL-2.0
-->

# M4.15b batch D2: a length on a full-diameter basis

Bead bhn-hdcaj.36, batch D2 of the lamp reference sheets plan. Batch D (#1568) left LMP-0004's `cable_entry_depth`
(row 32 of the plan's inventory) `drawing.unsupported`. The cable entry's wall meets the neck's curved underside below
and the cable run above, so neither end is a whole circle square to its axis, and no length lies between square
ends. The lead's ruling D10 defines the dimension: it is the axial interval over which the entry keeps its full
diameter. That interval runs from the first complete circumference past the curved mouth to the last one before the
breakthrough, proven from the wall's trim geometry. The record states that intent as the dimension's `basis`, and
without it the length keeps batch D's square ends. The reference
blocks still draw `drawing.unsupported` for the items other batches draw, so the bead stays in part done.

## What landed

- **The record states the basis** (`contracts/record/drawing.tsp`). `dimension_request` takes an optional
  `basis`, whose only value is `full_diameter`. `record/drawing.schema.json` goes from 2.1.0 to 2.2.0, a minor bump:
  a document that 2.1.0 accepted still validates and means the same. Two `dimension_request` examples show a
  length with and without it. The lamp fixture this repository owns, `REFERENCE_BLOCKS["LMP-0004"]` in
  `test_drawing_frame.py`, states `basis = "full_diameter"` on `cable_entry_depth`. `reference/` is unchanged.
- **Where the basis may stand** (`intent._basis_messages`). A basis on anything but a `length` of one feature is
  `drawing.unsupported`. So is a basis on a feature whose length another dimension asks between its square ends:
  both would take the feature's ends from the interval.
- **The interval, proven from the trims** (`resolve._full_diameter`, `resolve_features`'s new `full_diameter`
  argument, which `compose` fills from `intent.full_diameter_lengths`). The wall's trims are every edge of the
  feature's cylinder faces except those that join the wall to itself: a face's seam, or an edge two of its faces
  share (`_closes`). Each trim covers an interval along the axis, read from its exact geometry, moved into the
  cylinder's own frame and boxed by its analytic bounds (`_extent`, as batch E reads a face's span). That frame is
  the cylinder's unrounded axis (`_one_cylinder`), not the feature's nine-decimal `direction`: on a wide cylinder a
  rounded axis would tilt each rim's projection and move the stations. The length is the one interval that no trim
  covers, and it must be longer than 1e-6 mm. Every positive gap counts, however short, so a second band too thin
  to certify still makes the interval ambiguous. No trim crosses that band, so it is wall all round or none. The band's
  middle must lie inside one of the faces at three angles (`BRepClass_FaceClassifier` IN). A point on a face's
  boundary is no proof. No such interval, or more than one gap of any length, is `drawing.unsupported`: a slot along
  the whole wall leaves none, and a side hole, a window or a groove leaves several. The feature's `rims` are then the two
  stations, and `AxisFeature.full_diameter` says so. For a wall with square ends the interval runs between its rims,
  so the basis gives the same length there.
- **Where the length stands** (`layout.length_walls`, the one function this batch touches in `layout.py`). A
  full-diameter station is no edge of the part, so no corner of the section's wall need mark it. With the flag, each
  end must lie on a straight segment of that side's own wall, along the axis, to 1e-6 mm in model space
  (`JOIN_GAP_MM` times the view's scale), both the end and the segment's two ends. Without the flag the rule is
  batch D's: each end at a corner of a wall segment. The reconciliation reads the same function
  (`checks._length_reaches`), so a painted extension line slid along the wall, still on it but off the station,
  is `drawing.characteristic_missing`.

## Acceptance

The synthetic cases are in `providers/kernel/tests/kernel/test_drawing_full_diameter.py` (FD). Its part is
`test_drawing_linear`'s block with a ⌀8 cross bore along y at z 10 and a ⌀6 bore down into it. The cross bore trims
the ⌀6 bore's lower end from z 12.646 to z 14, so the interval runs from z 14 to the top rim at z 20. The section
through the bore holds the frame's x axis, so its wall runs on below z 14 there, and the lower station lies inside a
wall segment. The lamp case is in the same file, on LMP-0004's real STEP through `test_drawing_frame.py`'s fixture
and block, so that this batch adds no test to `test_drawing_frame.py` beside batch B2's.

| Item | Test | On origin/main (`35bd24472`) |
|---|---|---|
| The interval's stations are z 14 and z 20, flagged; without the basis the bore has no rims | FD `test_a_bore_s_full_diameter_interval_runs_from_the_breakthrough_s_highest_point_to_its_top_rim` | fails: no `full_diameter` argument |
| The 6 stands in the section from a station inside the wall, and the sheet passes every check | FD `test_a_length_on_a_full_diameter_basis_is_drawn_in_the_section_from_a_station_inside_the_wall` | error: no `basis` field |
| Without the flag, the same stations inside a segment hold no side | FD `test_a_length_whose_station_lies_inside_a_wall_segment_needs_the_basis_to_stand_there` | error |
| Extension lines slid along the wall by 0.5 mm, or by 1e-4 mm, are `drawing.characteristic_missing` | FD `test_a_full_diameter_length_whose_extension_lines_slid_inside_the_wall_off_its_stations_is_characteristic_missing` | error |
| A station 1e-5 mm off the wall's line, or past the wall's end, holds no side | FD `test_a_full_diameter_station_moved_off_the_wall_s_line_is_held_by_no_side` | error |
| A side hole leaves two intervals, a slot along the wall none: both `drawing.unsupported` | FD `test_a_bore_a_side_hole_leaves_two_full_diameter_intervals_in_has_no_such_length`, `test_a_bore_a_slot_runs_the_whole_length_of_keeps_its_full_diameter_nowhere` | fails: no `basis` field |
| A basis on a diameter, or beside a plain length of the feature, is `drawing.unsupported` | FD `test_a_basis_on_anything_but_a_length_of_one_feature_or_beside_a_plain_length_is_unsupported` | fails |
| Without the basis, the bore's length is still `drawing.unsupported`: the basis is never inferred | FD `test_a_length_of_the_bore_without_the_basis_is_unsupported` | passes: a guard of batch D's rule on this part |
| LMP-0004's `cable_entry_depth` on its basis is 4.194 in `section_mid`, beside batch D's dimensions, both raw stations hold to 1e-6 mm, and the sheet passes every check | FD `test_the_cable_entry_s_depth_on_its_full_diameter_basis_is_drawn_between_its_complete_circumferences` | fails: no `basis` field |
| On a square-ended cylinder of radius 5000 mm on a tilted axis whose x component rounds to 0.6, each station is its rim's centre to 1e-6 mm | FD `test_a_full_diameter_interval_of_a_tilted_wide_cylinder_is_read_in_its_own_unrounded_frame` | fails on `e8dcebf28`: a station is 2.5e-6 mm off |
| A window 8e-7 mm below the top rim, which it doesn't touch, leaves a second band too short to certify: `drawing.unsupported` | FD `test_a_second_band_too_short_to_certify_still_makes_the_full_diameter_interval_ambiguous` | fails on `e8dcebf28`: it draws the lower band |

With `layout.py` reverted to origin/main and the rest of this branch kept, the resolve, intent and refusal cases pass,
and every case that places the length fails: the placement needs the change.

## Verification

- **LMP-0004's interval.** The cable entry is one cylinder face, R3.5 about x 410, y 0. Its outer wire holds:
  - the mouth's trim against a surface of revolution, z 28.06 to 31.61;
  - the seam at angle 0, from z 31.61 to 37;
  - the cable run's breakthrough, from z 37 to 40;
  - the floor's arc at z 40.

  Its inner wire is a window on the −x side, from z 30.85 to 32.81, against the neck's cylinder and another surface
  of revolution. The window is highest where the neck's underside crosses the entry at y = ±3.5: there z is
  40 − √(8² − 3.5²), about 32.806. The interval runs from there to z 37, a length of 4.194. In `section_mid` the +x
  wall is one segment from z 31.61 to 37: the upper station is its corner, the lower
  one lies inside it.
- **The strip ladder** (the plan's `probe_lamp_sheets.py`, run on this branch through `task kernel-test --
  build123d`). Its evidence is `agent-scratch/rev-hdcaj36/probe-evidence-D2.jsonl`. Row 32 draws. No ladder strips
  `cable_entry_depth` any longer, and nothing that drew stopped drawing. Each of the four ladders ends with the same
  clean table as batch D's last run (`probe-evidence-D-fix3.jsonl`), but LMP-0004's two also keep
  `cable_entry_depth`. LMP-0001 ends clean on A2 at 1:1 after 5 and 4 steps, as before. LMP-0004 ends clean on A2 at
  1:2 after 9 and 7 steps, one fewer each. The verbatim blocks are refused for the same items as before.
- The suites ran on Linux aarch64 only.

## Known gaps

- **The trims' spans are AddOptimal's boxes.** For a B-spline trim the box can lie up to about 1e-7 mm outside the
  curve: the upper station of LMP-0004 reads 36.9999999 for 37. That is inside the 1e-6 mm the placement holds the
  station to, and it moves the painted value by nothing at three decimals.
- **A probe that falls on a seam refuses.** The band's middle is tested at three fixed angles, and a point the
  classifier puts on a face's boundary is no proof. A feature split into faces along a line at one of those angles
  is refused, never credited.
- **The trims are not capped on their own.** They are the edges of the named feature's faces, which the resolver
  already walks for its rims, and the part's solid bounds them.
- **No PDF was inspected.** The lamp case and the ladder compose the sheet in process and run its checks. No run
  painted it through Typst.
