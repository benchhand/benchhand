<!--
SPDX-FileCopyrightText: 2026 Sjors Robroek

SPDX-License-Identifier: MPL-2.0
-->

# M4.15b batch B2: an axis datum on a part that isn't turned

Bead bhn-hdcaj.36, batch B part 2 of the lamp reference sheets plan, decision D7. Design-v8.7 §10 (Part sheets,
Draw). M6.4b proved an axis datum only on a turned part: every face of the part had to turn about the datum's line.
Neither lamp part turns about one line, so datum B on the seat of LMP-0001 and LMP-0004 stayed
`drawing.unsupported`. This batch proves such a datum from its own feature.

## What landed

No contract, code or protocol version changes.

- **The datum's own axis** (`turning._own_axis_message`). On a part with no proven turning axis, an axis datum is
  proven by its feature alone. The feature must be a whole bore or shaft by its face trims (`resolve_whole_axes`,
  with batch B1's rule for faces joined at a whole circle). Each of its cylinder faces must also turn about the
  feature's one axis line, by direction and point, and at both ends of the face's own axial extent. That line is
  then the datum's derived axis exactly. A face whose axis drifts off it across its length, or a wall that a trim
  leaves open, holds no axis, and the datum is `drawing.unsupported`.
- **A circular runout still needs the turning axis** (`turning.prove_axis_datums`, `compose`). The surface a runout
  controls must turn about its datum, and only the part's turning axis proves that. So a datum that a
  `circular_runout` frame cites is proven as M6.4b proves it, and `compose` now passes the frames to the proof. A
  turned part's datums are also proven as before.
- **Its indicator** is unchanged: it hangs from the shoulder of its feature's diameter (M6.4b), and the
  reconciliation [C-21] holds it there.

### What this means on the lamp

- **LMP-0004 `seat`** (datum B): faces 6 and 13, one whole wall joined at the circle at y = 0. Datum B stands on
  `⌀7.77 ±0.04`.
- **LMP-0001 `seat`** (datum B): one whole bore. Datum B stands on its diameter.
- **LMP-0004 `cap`** (datum C) stays `drawing.unsupported`. The grip flutes and the neck cut its wall, so it's no
  whole shaft and holds no exact axis. The block gives it no diameter to stand on either: it's defined by the model
  note (batch H(a)).

## Acceptance

| Item | Test | On origin/main |
|---|---|---|
| LMP-0004's datum B stands on the seat's diameter, and the sheet passes every check | `test_drawing_frame.py::test_the_head_s_datum_b_stands_on_the_seat_s_diameter` | fails: `the part has no proven turning axis` (107 of 118 faces) |
| LMP-0001's datum B stands on the seat's diameter, and the sheet passes every check | `test_drawing_frame.py::test_the_base_plate_s_datum_b_stands_on_the_seat_s_diameter` | fails: the same (46 of 74 faces) |
| Datum A on a parallel offset bore that no runout cites reaches layout | `test_drawing_turned.py::test_datum_a_on_a_parallel_offset_bore_that_no_runout_cites_reaches_layout` | fails: the same |
| A face whose axis drifts 0.0005 mm off the feature's line over its length holds no axis | `test_drawing_turned.py::test_an_axis_datum_off_a_turned_part_holds_no_axis_when_a_face_drifts_off_its_line` | fails: no such proof |
| Datum C on the flute-cut cap, with a diameter, is refused | `test_drawing_frame.py::test_an_axis_datum_on_the_head_s_cap_is_unsupported_as_no_flute_cut_wall_holds_one` | passes: a guard |
| M6.4b's guards: the offset bore's datum that the runout cites, the half spindle, the tilted datum axis, the runout about two datums | their tests, unchanged | pass |

The drift case calls the proof directly. No valid single solid has been found whose resolved feature holds two
faces that drift this way, because B1's rule needs the faces to share one whole circle.

## Verified against copies of the real records

The committed LMP-0004 and LMP-0001 STEPs and `features.json` are part one's kernel-cadquery build of `lamp-fdm`.
The plan's strip probe ran on this branch in the kernel-build123d environment. Its evidence is
`probe-evidence-B2.jsonl` beside the plan.

- **LMP-0004, fits and diameters:** the ladder ends clean on A2 at 1:2 with datums A and B kept. Datum B no longer
  appears on the way. The last refusal before the clean sheet is datum C: `cap has no diameter for its indicator to
  stand on`.
- **LMP-0001, fits and diameters:** the ladder ends clean with datums A and B kept, on A2 at **1:5**.
- **Both sheets** keep batch D's dimensions: LMP-0001's `cavity_wall_height`, and LMP-0004's `counterbore_depth`,
  `knuckle_width`, `cap_inner_depth` and `insert_floor_thickness`. Both paint the model note.

## Known gaps

- **LMP-0001's reference block draws at 1:5.** Without datum B, its seat's diameter goes across the outline in the
  section at 1:1 (batch F). A diameter that carries an axis datum keeps its leader, so the block's crowded plan holds
  it only at 1:5. The trimmed table `B_PLATE` draws at 1:1. An axis datum on a diameter across the outline, its
  triangle on an extension line in line with the dimension line (ISO 5459), needs layout and reconciliation work.
- **Datum C on the cap** stays refused: its wall isn't whole, so it holds no exact axis. Drawing it needs a ruling on
  a datum over an interrupted cylinder, and a size for the cap.
- **A runout about a datum on a part that isn't turned** is still refused. Proving that its controlled surface turns
  about the datum, without the whole part turning, is later work.
