<!--
SPDX-FileCopyrightText: 2026 Sjors Robroek

SPDX-License-Identifier: MPL-2.0
-->

# M4.15b batches I and J: a clocking datum and a note's flag

Bead bhn-hdcaj.36, batches I and J of the lamp reference sheets plan. LMP-0001's block names datum C, of role
`clocking_feature`, on the mount slots (row 13 of the plan's inventory), and its third note refers to the engraving
(row 14). Both were `drawing.unsupported` at the intent stage. The lead's rulings decide them:

- **D3 (b):** a clocking feature is the coordinate frame's x reference only. It gets no indicator, and nothing
  else names it.
- **D4:** a note's reference paints a flag symbol by the feature, repeating the note's number.

Both items now draw on LMP-0001. The reference blocks still draw `drawing.unsupported` for what other batches draw,
so the bead stays in part done.

## What landed

- **The clocking role** (`intent.DATUM_ROLES`, `intent._clocking_messages`). `clocking_feature` is accepted, and its
  label may stand in `coordinate_frame.x.toward` only. Anywhere else in the table, such as a y or z axis, the
  origin, a view, a tolerance frame's `datum_frame`, a dimension's `datum_frame` or `centre` or a note's
  `reference`, the label is `drawing.unsupported` at intent validation, and the finding names its path. A clocking
  datum that x isn't `toward` is refused as well: it would say nothing.
- **No indicator** (`annotations._datums`, `annotations.named_features`). The annotation model leaves a clocking
  datum out, so the placer draws no indicator and the reconciliation expects none. Its feature isn't resolved as a
  plane or an axis. The frame's `toward` takes its centre through `resolve_centres`, which `frame.feature_of`
  already did for a label.
- **The flag** (`compose.note_flags`, `layout.note_flag`, `annotations.NoteFlag`). For each note with a
  `reference`, the sheet paints the note's number in a square frame two lettering heights a side, the same
  proportions as a datum's frame. The number is the one the notes list paints, where "Dimensions in mm." is note 1,
  so record note 3 is sheet note 4 (`annotations.flag_number`). In each view that sees the feature, the placer tries
  8 angles at 5 distances, from 5 to 16 mm, round each of up to 8 points of the feature that the view sees. It
  keeps the first position that clears the overlap lint, after the surface frames and before the linear
  dimensions. No section or detail view holds a flag.
- **Where the flag may stand.** A flag stands by a point of the feature's own faces that the view sees: a witness
  patch that faces the viewer, where a ray toward the viewer from the patch's point meets no material
  (`detail_draw.seen_points`, at most 64 patches). It never stands by the centre of the box round the faces, which
  can lie on another feature between them. That centre is kept for a frame's `toward` only. `resolve_centres`
  still checks that each witness lies on exactly one face of the part. It now matches a patch on any surface type,
  not only planes and cylinders, because the engraving's faces are extrusions. A feature that `features.json`
  doesn't hold, such as `bore.floor`, which the sheet derives from the bore, is `drawing.feature_unknown`. A feature
  that no view sees is `drawing.unsupported`. Both findings name the note, so the sheet never paints a flag where
  the feature isn't.
- **The reconciliation** (`checks._flag_findings`). The flags it expects come from the record's notes, not from the
  annotation model, so a flag lost from both the model and the painted list is still missed. The notes list must
  paint the note under its number, and the model must hold a flag of that number by that feature. The sheet must
  paint one frame with that number inside it, centred within 16 mm of a point of the feature that a drawn view
  sees. Otherwise the finding is `drawing.characteristic_missing`.
- The painted list holds the flag as a `frame` rectangle and a `note` text owned by `note_flag_<n>`. No contract
  changes.

## Acceptance

The cases are in `providers/kernel/tests/kernel/test_drawing_frame.py`, on LMP-0001's real STEP unless named.
`ENGRAVED` is `BASE_PLATE` with the block's datum C, the frame's x toward C, and the engraving note. The last column
is the first cut of this branch (`714af074`), which the PR #1615 r1 review blocked.

| Item | Test | On `714af074` |
|---|---|---|
| Datum C turns the frame as the slots did, paints no indicator, and the sheet passes every check and the contract | `test_a_clocking_datum_turns_the_frame_and_draws_nothing` | passes |
| The engraving note's flag reads 3 in the plan, the only view that sees the engraving's floors, within 16 mm of a floor it sees | `test_a_note_s_reference_paints_its_number_in_a_flag_by_the_engraving` | fails: no seen points |
| A flag renumbered, removed, moved 60 mm away, with its number moved out of its frame, or lost from both the model and the painted list fails the reconciliation | `test_the_reconciliation_holds_the_flag_to_its_note_s_number_and_its_feature` | fails: the old reconciliation passes the last two |
| On a built plate, a flag for two pads' tops stands within 16 mm of a pad, not on the middle pad where the box round them is centred, and one moved there fails the reconciliation | `test_a_flag_stands_by_a_face_of_its_feature_not_by_the_centre_of_the_box_round_them` | fails: the flag is 41.6 mm from either pad |
| C named by a frame, a location, a y axis or a note, or a clocking datum x isn't toward, is `drawing.unsupported` with its path | `test_a_clocking_datum_anywhere_but_x_toward_is_refused` | fails: y toward C draws |
| A reference to an unknown feature, or to the foot recesses with only the plan drawn, is refused with the note named | `test_a_note_s_reference_no_flag_can_stand_by_is_refused` | passes |
| A reference to `bore.floor` on the blind-bore block is `drawing.feature_unknown`, not a crash | `test_drawing_linear.py` `test_a_note_s_reference_to_a_bore_s_floor_is_refused_as_no_feature_of_features_json` | fails: `KeyError` |
| The verbatim LMP-0001 block is no longer refused for datum C or note 3 | `test_the_reference_blocks_are_refused_only_for_what_the_layer_still_lacks` | passes |

## Verification

- **The strip ladder** (the plan's `probe_lamp_sheets.py`, run on this branch and on origin/main through `task
  kernel-test -- build123d`). The evidence is `agent-scratch/rev-hdcaj36/probe-evidence-IJ.jsonl`, and main's run is
  `probe-evidence-IJ-main-996267660.jsonl`. Both of LMP-0001's ladders end clean with datum C and note 3's reference
  kept: on A2 at 1:1 after 3 steps and on A2 at 1:5 after 1, where main needed 5 and 3 steps to the same size and
  scale. The end tables match main's but for those two items. LMP-0004's ladders and verbatim runs are the same as
  main's, step for step. Nothing that drew stopped drawing. The fix round's run,
  `probe-evidence-IJ-fix1.jsonl`, matches `probe-evidence-IJ.jsonl` row for row but for the timings.
- **The re-cut onto main after B4 (#1614).** The ladder on the re-cut matches #1621's approved head (`675e5ec4`)
  row for row on LMP-0001, and B4's fix round (`probe-evidence-B4-fix1.jsonl`) row for row on LMP-0004, but for the
  timings. LMP-0004's ladders end with B4's datum C kept, which #1621 alone stripped, and LMP-0001's with I's clocking
  datum C and note 3's flag kept, which B4 alone stripped. The evidence is `probe-evidence-IJ3.jsonl`, and the
  approved head's rerun is `probe-evidence-IJ-base-675e5ec4.jsonl`.
- **The rc.10 judgement** (`tests/_rc_sheets.py` `unpainted`). A note's reference counts as painted only by its
  flag: a frame and the note's number, as the notes list paints it, owned by `note_flag_<n>`. A clocking datum needs
  no indicator. `tests/test_rc_sheets.py` holds both.
- The suites ran on Linux aarch64 only.

## Known gaps

- **The flag is a framed number.** ISO 7083 gives a frame's proportions but defines no note flag, so the flag uses
  the datum frame's square. It has no leader: it stands by the feature, as ruling D4 asks.
- **Seeing a face is proven at the witness points only.** A view that sees a feature only away from its witness
  points reads unseen, so the reference is refused, never misplaced.
- **The flag's owner can meet a dimension's id.** A dimension named `note_flag_1` would share an owner with the first
  note's flag, as one named `datum_A` already would with datum A's indicator.
- **No PDF was inspected.** The cases and the ladder compose the sheet in process and run its checks.
- **`tests/_rc_sheets.py` `KNOWN_UNSUPPORTED`** no longer lists LMP-0001's `datum C` and `note 3`, nor LMP-0004's
  `datum C`, which B4 (#1614) draws, so `form_profile` and `insert_hole_coaxiality` no longer require it. This change
  is cut from origin/main after B4 (#1614) landed, and supersedes #1621, which superseded #1615.
