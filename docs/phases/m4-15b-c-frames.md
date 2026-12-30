<!--
SPDX-FileCopyrightText: 2026 Sjors Robroek

SPDX-License-Identifier: MPL-2.0
-->

# M4.15b batch C: perpendicularity and coaxiality frames

Bead bhn-hdcaj.36, batch C of the lamp reference sheets plan. Design-v8.7 §10 (Part sheets, Draw). The sheet drew
position, flatness and circular runout frames only. Both lamp blocks state a perpendicularity of the seat's axis to
datum A, and LMP-0004 states a coaxiality of the insert hole about datum C. Each was `drawing.unsupported`.

## What landed

- **Contract:** `drawing/annotations` 0.6.0 lets `AnnotationFrame.characteristic` be `perpendicularity` or
  `coaxiality`. An annotation model that 0.5.0 accepted still validates.
- **The rules** (`annotations.py`). Each frame is checked against ISO 1101 before layout:
  - **perpendicularity** goes on an axis, with a cylindrical zone, to exactly one plane datum. Any other form is
    `drawing.unsupported`: a plane, a zone between two planes, two datums, or an axis datum. The axis must be
    square to the datum plane, or the frame is `drawing.tolerance_invalid`.
  - **coaxiality** goes on an axis about exactly one axis datum. Its zone is cylindrical, so it needs the diameter
    sign, and it controls an axis, never a plane. Breaking either is `drawing.tolerance_invalid`. The controlled
    axis must lie on the datum's axis line: parallel, with both ends on it within `AXIS_MM`. A parallel offset or a
    turned-off bore is `drawing.tolerance_invalid`. A controlled feature that shares a STEP face with its datum's is
    `drawing.unsupported`, as for a runout.
- **Placing them** (`layout._frames_on_size`, `layout.symbol`). Each frame hangs beneath its feature's diameter,
  with its datum letter after the zone, as a position frame does. The symbols are vectors: an upright on a base line,
  and two concentric circles. The reconciliation checks them stroke for stroke, as it checks the other symbols.
- **What refuses, named, rather than drawing a misplaced frame:**
  - *A frame whose datum isn't drawn.* When an axis datum has no diameter to stand on, or holds no proven axis
    (`turning.prove_axis_datums`), each frame that cites it gets its own finding as well:
    `tolerance <id>: datum <label> isn't drawn, so neither is its frame`. This covers runout frames too, so three
    M6.4b turned-part tests now expect that second finding.
  - *A frame whose feature's size isn't drawn.* `tolerance <id>: <feature> has no diameter for its <characteristic>
    frame to go with`. A diameter across a section never carries a frame (`section_layout.can_go_across`), so it
    never counts as one.
- **The reconciliation holds each frame to the record** (`checks._tolerance_findings`, review r1). It reads the
  characteristic, feature, zone and datum letters from the record's tolerance (`annotations.requested_frame`), not
  from the model that painted the sheet. It checks each datum indicator the record declares
  (`annotations.requested_datums`), so a frame's datum can't drop out of the model and the paint together. Each
  requested frame has exactly one placement, on its own feature, and the frame-attachment check holds that
  placement's painted frame directly beneath its diameter. A painted frame, symbol or placement that the record
  doesn't ask for is a finding.
- **The coaxial distance** (`annotations._off_line`) is the magnitude of the offset's cross product with the unit
  datum direction. The old difference of squares lost an offset of a few microns a metre along the axis.
- **B4's refusals name the frames too.** When datum C's added diameter has no view or no place
  (`section_layout.unstood_carrier`, `_refuse_unstood`), each frame that cites C gets its own finding beside C's.
- `AXIS_MM` moves to `resolved.py`, so the annotation model can read it without build123d. `resolve` imports it from
  there.

## The list

`tests/_rc_sheets.py` `KNOWN_UNSUPPORTED` drops all three of batch C's entries: LMP-0001's and LMP-0004's
`tolerance seat_perpendicularity`, and LMP-0004's `tolerance insert_hole_coaxiality`. B4 (#1614) draws datum C, and
batches I and J (#1623) took the `datum C` entry and its `requires` out, so the coaxiality's round now draws. LMP-0001
has no entry left. Three list tests in `tests/test_rc_sheets.py` used those entries as their examples, and now use
LMP-0004's.

## Acceptance

| Item | Test | On origin/main |
|---|---|---|
| Perpendicularity to a plane datum and coaxiality to an axis datum make frames | `unit/test_drawing_datums.py::test_a_perpendicularity_to_a_datum_plane_and_a_coaxiality_to_a_datum_axis_are_drawn` | fails: no such frame |
| 11 forms the sheet can't draw are refused, with their codes | `unit/test_drawing_datums.py::test_a_perpendicularity_or_coaxiality_frame_the_sheet_cant_draw_is_refused_before_layout` | fails: `draws no ... frame yet` |
| A frame on an undrawn axis datum is named beside it | `unit/test_drawing_datums.py::test_a_coaxiality_to_an_axis_datum_the_sheet_cant_draw_is_named_beside_it`, `..._with_no_diameter_of_its_feature_is_unsupported` | fails |
| LMP-0001: the seat's perpendicularity sits beneath `seat_diameter`, the sheet passes every check, and no symbol fails it | `kernel/test_drawing_frame.py::test_the_base_plate_s_seat_perpendicularity_goes_with_the_seat_s_diameter` | fails |
| LMP-0001: with no seat diameter, the frame is refused and named | `..._perpendicularity_on_a_seat_with_no_drawn_diameter_is_unsupported` | fails: old message |
| LMP-0004: the seat's perpendicularity and a coaxiality to datum B both pass every check | `..._seat_perpendicularity_and_a_coaxiality_to_datum_b_go_with_their_diameters` | fails |
| A coaxiality 2**-17 mm off its datum axis, 1 to 2 m along it, is refused | `unit/test_drawing_datums.py::test_a_coaxiality_a_few_microns_off_its_datum_axis_at_a_metre_is_refused` | passes: rounds to nought |
| LMP-0001: a record whose frame changes its datum letter or characteristic rejects the unchanged paint | `kernel/test_drawing_frame.py::test_the_seat_frame_is_held_to_the_record_not_the_model_that_painted_it` | passes the paint |
| LMP-0001: datum A gone from the model and the paint, still in the record, is rejected | `..._frame_s_datum_indicator_is_held_to_the_record` | passes the paint |
| LMP-0001: a second frame under a fresh owner is rejected | `..._second_frame_the_record_doesn_t_ask_for_is_rejected` | passes the paint |
| LMP-0001: a frame with no placement, painted 40 mm below its diameter, is rejected | `..._frame_with_no_placement_moved_far_below_its_diameter_is_rejected` | passes the paint |
| LMP-0004: the block's coaxiality to datum C goes with the insert hole's diameter once C stands, and the sheet passes every check | `..._insert_hole_coaxiality_goes_with_its_diameter_once_datum_c_stands` | fails: no such frame |
| LMP-0004: at 1:5, where datum C can't stand, the coaxiality is refused beside it, both named | `..._insert_hole_coaxiality_is_refused_with_its_datum_where_datum_c_cant_stand` | fails |

## Verified against copies of the real records

The plan's strip probe ran twice in the kernel-build123d environment after the re-cut: on origin/main `7f5c182a4`,
which holds B4 (#1614) and batches I and J (#1623), and on this branch. Both runs used the committed `lamp-fdm-cq`
STEPs and `features.json`. The evidence is `probe-evidence-C-fix1.jsonl` beside the plan, with each row tagged
`base` or `new`. The first cut's evidence, on `731aeb6f5`, is `probe-evidence-C.jsonl`; review r1's fixes reproduced
its `new` rows exactly before the re-cut.

- **Every table that drew still draws, at the same scale:** LMP-0001 strip at 1:1 and with fits at 1:5, and
  LMP-0004 at 1:2 both ways. The verbatim and verbatim-with-fits refusals, and every feature's resolution, are the
  same.
- **LMP-0001, fits and diameters:** clean with nothing stripped, where it took 1 strip. `seat_perpendicularity` is
  drawn.
- **LMP-0004, fits and diameters:** clean after 3 strips, where it took 5. `seat_perpendicularity`, datum C and
  `insert_hole_coaxiality` are kept and drawn.
- **Strip, with no fits:** the seat and the insert hole have no diameter, so their frames are refused and named,
  never drawn elsewhere.
- **LMP-0001's verbatim block with its fits,** given the host's fit diameters as the kernel test gives them, draws and
  passes every check (`test_the_reference_blocks_with_their_fits_are_refused_for_no_interface_size`).

## Known gaps

- **LMP-0004's coaxiality waits for datum C** in the reference block, where C's diameter still has no place.
- **A frame on a diameter across a section** is never drawn. A diameter that carries a frame keeps its leader, so
  LMP-0001's block draws at 1:5 (batch B2's gap).
- **A layout refusal can omit the dependent frame's name** (review r1, P2). A declared diameter with no drawable
  rim, or a plane datum with no valid placement, names only the dimension or the datum
  (`layout.py` `_frames_on_size` and the datum placement). The sheet still refuses.
- **Perpendicularity of a plane, or within two parallel planes, and coaxiality to a common axis** are
  `drawing.unsupported`.
