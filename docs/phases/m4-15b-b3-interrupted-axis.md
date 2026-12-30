<!--
SPDX-FileCopyrightText: 2026 Sjors Robroek

SPDX-License-Identifier: MPL-2.0
-->

# M4.15b batch B3: an axis datum over an interrupted cylinder

Bead bhn-hdcaj.36.1, batch B part 3 of the lamp reference sheets plan, lead's decision D13. Design-v8.7 §10 (Part
sheets, Draw). Batch B2 proved an axis datum on a part that isn't turned from its own feature, but only on a whole
bore or shaft. Datum C names LMP-0004's `cap`, whose wall the grip flutes and the neck cut, so the proof refused it.
This batch proves one exact axis over such a wall. The cap's datum C is still `drawing.unsupported`, now only
because nothing places a diameter for its indicator to stand on (Known gaps).

## What landed

No contract, code or protocol version changes.

- **One axis over every piece** (`resolve.resolve_ringed_axes`, added). A feature
  holds one axis over an interrupted wall when batch E's rule resolves it. Every cylinder face is on one axis line
  and one radius within `AXIS_MM` (1e-6 mm in STEP coordinates, at most 1e-6 × scale on the sheet), and each gap
  between its pieces is bridged as a groove is. Each piece, each edge-connected set of its cylinder faces, must also
  go once round the axis somewhere: one of its trim edges is a closed circle of the cylinder (`_whole_circle`). A
  half wall, a slot that runs a piece's whole length, and a piece whose every circle is split into arcs have no
  such circle.
- **The datum's own axis** (`turning._own_axis_message`, `turning.prove_axis_datums`). Off a turned part, an axis
  datum that no runout cites is proven when its feature is a whole bore or shaft, or holds one axis over an
  interrupted wall. Each of its cylinder faces must still turn about the feature's axis line at both ends of its own
  extent (B2), so the line is exact over every piece, never fitted. Otherwise the refusal reads `isn't a whole bore
  or shaft by its face trims, nor one each piece of whose wall goes once round its axis and each face of which turns
  about its line, so it holds no axis`.
- **The proof's line and each face's ends** (#1592 review r1, both P0s). The line is the first cylinder face's own,
  as the STEP gives it. The feature's point and direction are rounded to nine decimals, and the rounded line can lie
  nearer a drifting face than the true one. Each face's ends are its axial extent from its exact geometry
  (`resolve.axial_extent`, renamed from `_extent`), not its vertices: an end trimmed at a slant reaches furthest
  between them. `resolve.held_to` holds a face's own line to the proof's line at both of those ends. Both
  `resolve_ringed_axes` and `turning._fits` apply it, so the ringed result is itself the proof, and B2's whole-wall
  path and the turning axis get the same check.
- **Unchanged:** a datum that a circular runout cites, or any datum on a turned part, still needs a whole datum
  feature on the part's turning axis (M6.4b). An axis datum's indicator still stands only on its feature's
  diameter.
- **#1582's review, P2.** The module docstring of `turning.py` now calls the M6.4b refusal the turning-axis rule,
  before it describes B2's exception.

### Decisions

- **D13** (lead): datum C may be drawn only when batch E's rule proves one axis over all the pieces (coaxial, equal
  radius, exact within 1e-6 × scale), and the datum feature's size comes from a table dimension or the H(a) model
  note. Otherwise it's refused.
- **D13 (b), tried and reverted** (lead, on this batch): the sheet would give a general-size feature its diameter
  under the general tolerance, as it gives a whole axis, when an axis datum names it and this proof holds. On
  LMP-0004 that diameter can't be placed: `dimension cap_diameter: no view draws cap's own rim, so no leader can end
  on it` (`drawing.layout_unplaced`) at every scale. That would turn the reference block's waivable
  `drawing.unsupported` into a failing refusal. So the lead chose to ship the proof alone, and `general.py` is
  unchanged.

## What this means on the lamp

- **LMP-0004 `cap`** (datum C): faces 15 (z 34 to 49.4, cut by the neck) and 39 (z 50.6 to 62, with 20 flute
  windows) are one ⌀34 cylinder about x = 430, y = 0. Face 15 holds the closed circle at z 49.4, face 39 those at
  z 50.6 and 62, and both faces turn about the cap's line at both ends. So datum C's axis is proven.
- **It isn't drawn yet.** The block gives the cap only a general size, which the model note covers, so datum C has
  no diameter for its indicator to stand on, as on main. With a table diameter, that diameter can't be placed: the
  plan's near rim at z 62 lies under the cap's roll, and the underside's at z 34 under the neck.

## Acceptance

| Item | Test | On origin/main |
|---|---|---|
| LMP-0004's datum C passes the proof and stops only at placing the cap's diameter; under the general size, no diameter | `test_drawing_frame.py::test_the_head_s_flute_cut_cap_holds_datum_c_s_axis` | fails: `cap isn't the whole wall of a bore or shaft by its face trims` |
| A cross hole through the spindle's small bore: datum A stands on its diameter, the sheet passes every check, and without the indicator it fails them | `test_drawing_turned.py::test_datum_a_on_a_cross_holed_small_bore_stands_on_its_diameter` | fails: the same refusal |
| A grooved shaft cut again: a cross hole holds the datum; a slot the piece's length, a piece 2e-6 mm across or 2e-6 mm wider doesn't | `test_drawing_turned.py::test_a_shaft_cut_beyond_its_groove_holds_datum_a_only_when_each_piece_goes_once_round_one_axis` | the cross hole fails: the same refusal; the slot fails on its message; the two 2e-6 cases pass (batch E's guard) |
| A slot the small bore's whole length leaves no full turn | `test_drawing_turned.py::test_datum_a_on_a_small_bore_a_slot_runs_the_length_of_is_unsupported_before_layout` | fails on its message only: a guard of the full-turn rule |
| A runout citing the cross-holed bore's datum still needs the turning axis | `test_drawing_turned.py::test_a_runout_about_a_cross_holed_small_bore_is_unsupported_before_layout` | passes: a guard |
| A piece 0.95e-6 mm off and tilted 8e-10 rad, its slanted end from its vertex at z 20 to z 150: 0.966e-6 mm off at the vertex, 1.07e-6 mm at the far end | `test_drawing_turned.py::test_a_piece_whose_slanted_end_drifts_off_the_axis_between_its_vertices_holds_no_datum` | fails on 47e861ed: reaches layout |
| A piece 1.03e-6 mm off the reference piece's own line at z 100, but at most 0.99e-6 mm off its rounded line | `test_drawing_turned.py::test_a_piece_that_drifts_off_the_true_axis_but_not_off_its_rounded_line_holds_no_datum` | fails on 47e861ed: reaches layout |
| B2's whole-wall path with the same slanted face | `test_drawing_turned.py::test_an_axis_datum_off_a_turned_part_holds_no_axis_when_a_slanted_end_drifts_off_its_line` | fails on origin/main and on 47e861ed: no refusal |
| B2's drift, half spindle and offset-bore guards | their tests; the drift test's last case, a wall that holds no axis, has the new message | pass, but the drift test fails on that message |

## Verified against copies of the real records

The committed LMP-0004 and LMP-0001 STEPs and `features.json` are part one's kernel-cadquery build of `lamp-fdm`.
The plan's strip probe ran on this branch in the kernel-build123d environment. Its evidence is
`probe-evidence-B3.jsonl` beside the plan. After the review fixes it ran again, to `probe-evidence-B3-fix1.jsonl`:
all 111 rows match B2's evidence apart from their timings.

- **Verbatim and with fits:** the findings match B2's evidence row for row: 3 on LMP-0001 and 4 on LMP-0004.
- **The strip ladders** match B2's step for step, with the same findings, stripped items and final tables.
  - LMP-0004 ends clean on A2 at 1:2 in both ladders, with datums A and B kept.
  - LMP-0001 ends clean on A2 at 1:1 in the strip ladder and at 1:5 with fits and diameters.
  - The step before LMP-0004's clean sheet is still `datum C: role axis: cap has no diameter for its indicator to
    stand on`.
- **Both sheets** keep the same model-defined features (11 and 22) and every dimension B2's sheets painted.
- **The cap** resolves to the same feature, and `resolve_whole_axes` still leaves it out.

## Known gaps

- **Datum C on the cap is still `drawing.unsupported`.** It waits on an axis datum carried by a diameter across the
  outline in the section, with its triangle in line with the dimension line (ISO 5459). On main at cc4327fe4,
  `section_layout.can_go_across` refuses a diameter that carries a datum. Batch B4, in chain L, adds that placement.
  D13 (b), the cap's diameter under the general tolerance, can land with it.
- **A runout about a datum on a part that isn't turned** is still refused (B2).
