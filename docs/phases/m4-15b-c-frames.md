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
- `AXIS_MM` moves to `resolved.py`, so the annotation model can read it without build123d. `resolve` imports it from
  there.

## The list

`tests/_rc_sheets.py` `KNOWN_UNSUPPORTED` no longer lists LMP-0001's or LMP-0004's `tolerance seat_perpendicularity`.
`tolerance insert_hole_coaxiality` stays: `requires=("datum C",)`, and datum C still refuses on main (B4).

## Acceptance

| Item | Test | On origin/main |
|---|---|---|
| Perpendicularity to a plane datum and coaxiality to an axis datum make frames | `unit/test_drawing_datums.py::test_a_perpendicularity_to_a_datum_plane_and_a_coaxiality_to_a_datum_axis_are_drawn` | fails: no such frame |
| 11 forms the sheet can't draw are refused, with their codes | `unit/test_drawing_datums.py::test_a_perpendicularity_or_coaxiality_frame_the_sheet_cant_draw_is_refused_before_layout` | fails: `draws no ... frame yet` |
| A frame on an undrawn axis datum is named beside it | `unit/test_drawing_datums.py::test_a_coaxiality_to_an_axis_datum_the_sheet_cant_draw_is_named_beside_it`, `..._with_no_diameter_of_its_feature_is_unsupported` | fails |
| LMP-0001: the seat's perpendicularity sits beneath `seat_diameter`, the sheet passes every check, and no symbol fails it | `kernel/test_drawing_frame.py::test_the_base_plate_s_seat_perpendicularity_goes_with_the_seat_s_diameter` | fails |
| LMP-0001: with no seat diameter, the frame is refused and named | `..._perpendicularity_on_a_seat_with_no_drawn_diameter_is_unsupported` | fails: old message |
| LMP-0004: the seat's perpendicularity and a coaxiality to datum B both pass every check | `..._seat_perpendicularity_and_a_coaxiality_to_datum_b_go_with_their_diameters` | fails |
| LMP-0004: the block's coaxiality to datum C is refused with the datum, both named | `..._insert_hole_coaxiality_to_datum_c_is_refused_with_its_datum` | fails |

## Verified against copies of the real records

The plan's strip probe ran twice in the kernel-build123d environment: on origin/main `731aeb6f5`, and on this
branch. Both runs used the committed `lamp-fdm-cq` STEPs and `features.json`. The evidence is
`probe-evidence-C.jsonl` beside the plan, with each row tagged `base` or `new`.

- **Every table that drew still draws, at the same scale:** LMP-0001 strip at 1:1 and with fits at 1:5, and
  LMP-0004 at 1:2 both ways. The verbatim and verbatim-with-fits refusals are the same.
- **LMP-0001, fits and diameters:** clean after 2 strips, where it took 3. `seat_perpendicularity` is kept and
  drawn.
- **LMP-0004, fits and diameters:** clean after 4 strips, where it took 6. `seat_perpendicularity` is kept. The
  coaxiality goes with datum C, and is named beside it.
- **Strip, with no fits:** the seat has no diameter, so its frame is refused and named, never drawn elsewhere.

## Known gaps

- **LMP-0004's coaxiality waits for datum C** (B4). It draws once C's indicator stands on a diameter.
- **A frame on a diameter across a section** is never drawn. A diameter that carries a frame keeps its leader, so
  LMP-0001's block draws at 1:5 (batch B2's gap).
- **Perpendicularity of a plane, or within two parallel planes, and coaxiality to a common axis** are
  `drawing.unsupported`.
