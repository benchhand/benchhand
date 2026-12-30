<!--
SPDX-FileCopyrightText: 2026 Sjors Robroek

SPDX-License-Identifier: MPL-2.0
-->

# M4.15b batch B4: an axis datum on a diameter across the section

Bead bhn-hdcaj.36.2, batch B part 4 of the lamp reference sheets plan, lead's D13(b) as revised. Design-v8.7 §10
(Part sheets, Draw). Batch B3 proved one exact axis over LMP-0004's `cap`, whose wall the grip flutes and the neck
cut, but datum C still had no diameter to stand on. No view sees the cap's own rim, and a diameter across the
outline in a section carried no datum. This batch draws an axis datum in line with a diameter across the section
(ISO 5459, ISO 129-1) and gives the cap the diameter for it. Datum C now draws.

## What landed

No contract or protocol change. The annotation model the provider returns is unchanged.

- **The datum in line with the dimension line** (`layout.across_dimension`, `layout.AcrossPlace`). A diameter across
  the outline that carries its feature's axis datum draws the datum's triangle on one of its extension lines. The
  base is centred where the dimension line meets that extension line, beyond the arrow, and the apex and the stem
  run on along the dimension line, away from the other end. The placer tries both ends and each of the datum stems.
  It offers the datum no place where the arrows can't stand between the extension lines (`layout.arrows_inside`),
  because a triangle beyond an outside arrow would lie on that arrow.
- **Which diameters go across with a datum** (`section_layout.can_go_across`, `split`, `go_across`). A diameter may
  now carry an axis datum across the outline. A frame on its axis still keeps it on a leader. It goes across only
  when no orthographic view sees the feature's own rim. A datum diameter whose rim a view sees keeps its leader and
  the shoulder indicator of M6.4b at every scale. `go_across`, the fallback for a leader that doesn't fit at one
  scale, still takes no diameter that carries a datum. The datum moves to the section with its diameter.
- **The cap's diameter** (`general.with_general_sizes`). A `size = "general"` feature that no dimension sizes and
  an axis datum names gets its diameter under the general tolerance, as a whole axis does. That needs batch B3's
  proof (`resolve.resolve_ringed_axes`): every piece of the wall holds the first face's own unrounded line at both
  ends of its exact extent (`held_to`, `axial_extent`) and goes once round it. Where the proof fails, no diameter is
  added, and the datum keeps its refusal: `has no diameter for its indicator to stand on`. `prove_axis_datums` still
  runs on every axis datum before layout.
- **An added diameter no view can draw** (`section_layout._refuse_unstood`, `Annotations.added`). The sheet adds
  that diameter only for the datum. So when no view sees the feature's rim and no section can draw it across, the
  datum is `drawing.unsupported` (`... no view draws its own rim, and no section draws its own wall on both sides of
  its axis for a diameter across the outline`), never `drawing.layout_unplaced`. A diameter the table states keeps
  its own refusal, `layout_unplaced`. So too when a section proves the wall but no place takes the diameter, such as
  where its arrows can't stand between its extension lines (`section_layout.unstood_carrier`). At a stated scale
  that is `unsupported` at once. Auto still tries every eligible scale, and refuses `unsupported` only when the
  placer left an added datum diameter unplaced at every scale it tried, never `drawing.sheet_too_small` (PR #1614
  review r1, P1).
- **The reconciliation** (`checks._on_size`, `_in_line`, `_arrow_inside`, `_hangs_from`). Each axis datum must be
  painted as exactly one triangle, on exactly one painted diameter, and that diameter must be its own feature's.
  The triangle either hangs
  from the diameter's shoulder or stands in line with the dimension line of the diameter across the section. In
  line means both base corners are on one extension line, the middle of the base is at an end of the one dimension
  line, the apex is on that line beyond that end, and the one arrow at that end points out from inside the span, so
  the triangle stands clear of it. A triangle slid off the dimension line, pointing in over the arrow, doubled
  (even with the second off every diameter), hung on another feature's diameter, or with its arrow turned out over
  it is `drawing.characteristic_missing` (PR #1614 review r1, both P0s).

### Decisions

- **D13 revised** (lead): datum C needs an axis datum on an across diameter in the section. This batch is that work,
  in chain L.
- **D13(b)** (lead), now landed: the cap's general-tolerance diameter for datum C.
- **Decided here:** a datum diameter goes across only when no orthographic view sees its rim, not when its leader
  merely fails at one scale (`go_across`). That keeps every datum that drew on a leader drawing the same way, at the
  same scale. To undo it, drop the `_axis_datum` test in `go_across`.
- **Decided here:** the triangle stands beyond an inside arrow only. ISO 5459 also lets the triangle replace an
  arrowhead where space is short, but the reconciliation would then have to credit a dimension with one arrow, so
  that case gets no place.

## What this means on the lamp

- **LMP-0004 `cap`** (datum C): `cap_diameter`, ⌀34, is drawn across the outline in `section_mid`, on the cap's own
  wall, at 1:2 on A2. Datum C's triangle stands on its right extension line, in line with the dimension line, and
  its frame is beyond it. Datum B keeps its seat's leader.
- **Not drawn yet, and outside this batch:** `KNOWN_UNSUPPORTED` in `tests/_rc_sheets.py` (batch K, #1605) still
  lists `LMP-0004 datum C`. Batch K drops that entry, and the items it hid (`requires=("datum C",)`) may then show up.

## Acceptance

| Item | Test | On origin/main |
|---|---|---|
| LMP-0004's datum C stands in line with the cap's added ⌀34 across the section; datum B keeps its leader; every check passes | `test_drawing_frame.py::test_the_head_s_datum_c_stands_in_line_with_the_cap_s_diameter_across_the_section` | fails: `cap has no diameter for its indicator to stand on` |
| The table's own `cap_diameter` carries datum C the same way | `test_drawing_frame.py::test_the_cap_s_diameter_the_table_states_carries_datum_c_across_the_section` | fails: `layout_unplaced`, no view draws the cap's rim |
| The triangle slid 1 mm along its extension line, off the dimension line | `test_drawing_frame.py::test_datum_c_slid_along_its_extension_line_off_the_dimension_line_is_characteristic_missing` | errors: its fixture's sheet is refused |
| The indicator pointing in over the arrow | `test_drawing_frame.py::test_datum_c_turned_to_stand_inside_the_dimension_line_over_its_arrow_is_characteristic_missing` | the same |
| A second triangle at the other end | `test_drawing_frame.py::test_a_second_datum_c_triangle_is_characteristic_missing` | the same |
| Datum C hung from the seat's shoulder | `test_drawing_frame.py::test_datum_c_moved_onto_the_seat_s_shoulder_is_characteristic_missing` | the same |
| A second triangle off every diameter (r1 P0) | `test_drawing_frame.py::test_a_second_datum_c_triangle_off_every_diameter_is_characteristic_missing` | on 5986b7e4: passes the reconciliation (`[]`) |
| The cap's arrow turned out over datum C (r1 P0) | `test_drawing_frame.py::test_the_cap_s_arrow_turned_out_over_datum_c_is_characteristic_missing` | on 5986b7e4: passes the reconciliation (`[]`) |
| At 1:5 the arrows stand outside: the added diameter is `unsupported` (r1 P1) | `test_drawing_frame.py::test_datum_c_whose_arrows_stand_outside_the_cap_s_extension_lines_is_unsupported_not_unplaced` | on 5986b7e4: `layout_unplaced` |
| Auto refuses `unsupported` only when no scale tried draws the added diameter (r1 P1) | `test_drawing_frame.py::test_auto_refuses_datum_c_as_unsupported_only_when_no_scale_tried_can_draw_its_diameter` | on 5986b7e4: no such rule |
| No section: the added diameter is `unsupported`; a table diameter stays `layout_unplaced` | `test_drawing_frame.py::test_datum_c_on_an_added_diameter_no_view_draws_is_unsupported_not_unplaced` | fails on the first message; the table case passes (a guard) |
| The sheet adds a datum's diameter only where B3's proof holds over the interrupted wall | `test_drawing_turned.py::test_the_sheet_adds_a_datum_s_diameter_only_where_its_interrupted_wall_holds_one_exact_axis` | the straight case fails: no diameter; the drifting case passes (a guard) |
| The triangle stands in line beyond an arrow, and gets no place where the arrows stand outside | `test_drawing_section_marks.py::test_an_axis_datum_across_stands_in_line_with_the_dimension_line_and_needs_its_arrows_between` | fails: `_across_places` takes no datum |

The reconciliation tests were also run against weakened checks, one condition dropped at a time: the end, the
beyond, the one-triangle and the own-feature condition. Each mutant fails its test.

## Verified against copies of the real records

The committed LMP-0004 and LMP-0001 STEPs and `features.json` are part one's kernel-cadquery build of `lamp-fdm`.
The plan's strip probe ran on this branch and on origin/main at 996267660, in the kernel-build123d environment.
Its evidence is `probe-evidence-B4.jsonl` beside the plan, and main's is `probe-evidence-B4-main-996267660.jsonl`.

- **The geometry rows, both verbatim runs, both runs with fits, and both LMP-0001 ladders** match main's row for
  row, apart from their timings.
- **The LMP-0004 ladders** match main's up to the step where main is refused with `datum C: role axis: cap has no
  diameter for its indicator to stand on`: step 8 of the strip ladder and step 5 with fits and diameters. There
  the sheet now draws clean on A2 at 1:2. Main strips datum C, swaps the cap in for it in the frame and the views,
  and draws clean one step later at the same size and scale. The final tables differ only in datum C and those
  references to it.

## Known gaps

- **A triangle replacing an arrowhead** isn't drawn. A diameter across the outline too short for its arrows between
  gets no place for its datum, and an added one is `drawing.unsupported`.
- **A frame on an across diameter's axis** still keeps the diameter on its leader, as before.
