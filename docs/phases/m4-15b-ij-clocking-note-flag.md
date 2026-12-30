<!--
SPDX-FileCopyrightText: 2026 Sjors Robroek

SPDX-License-Identifier: MPL-2.0
-->

# M4.15b batches I and J: a clocking datum and a note's flag

Bead bhn-hdcaj.36, batches I and J of the lamp reference sheets plan. LMP-0001's block names datum C, of role
`clocking_feature`, on the mount slots (row 13 of the plan's inventory), and its third note refers to the engraving
(row 14). Both were `drawing.unsupported` at the intent stage. The lead's rulings decide them:

- **D3 (b):** a clocking feature is the coordinate frame's x reference only. It gets no indicator, and no frame
  cites it.
- **D4:** a note's reference paints a flag symbol by the feature, repeating the note's number.

Both items now draw on LMP-0001. The reference blocks still draw `drawing.unsupported` for what other batches draw,
so the bead stays in part done.

## What landed

- **The clocking role** (`intent.DATUM_ROLES`, `intent._clocking_messages`). `clocking_feature` is accepted. A
  tolerance frame's `datum_frame`, or a dimension's `datum_frame` or `centre`, that names a clocking datum is
  `drawing.unsupported`, since nothing on the sheet shows the datum. A clocking datum that no `coordinate_frame`
  axis is `toward` is refused as well: it would say nothing.
- **No indicator** (`annotations._datums`, `annotations.named_features`). The annotation model leaves a clocking
  datum out, so the placer draws no indicator and the reconciliation expects none. Its feature isn't resolved as a
  plane or an axis. The frame's `toward` takes its centre through `resolve_centres`, which `frame.feature_of`
  already did for a label.
- **The flag** (`compose.note_flags`, `layout.note_flag`, `annotations.NoteFlag`). For each note with a
  `reference`, the sheet paints the note's number in a square frame two lettering heights a side, the same
  proportions as a datum's frame. The number is the one the notes list paints, where "Dimensions in mm." is note 1,
  so the record's third note is 4. The placer tries 40 positions in each view that sees the feature, between 5 and
  16 mm from the feature's drawn centre. It keeps the first one that clears the overlap lint, after the surface
  frames and before the linear dimensions. No section or detail view holds a flag.
- **Where the flag may stand.** The feature's centre is a resolved feature's own, or the centre of the box round
  its faces (`resolve_centres`). `resolve_centres` now matches a witness patch on any surface type, not only planes
  and cylinders, because a box needs no analytic surface: the engraving's faces are extrusions. A view sees the
  feature when one of its witness patches faces the viewer and a ray toward the viewer from the patch's point meets
  no material (`detail_draw.patches_seen`, at most 64 patches). A feature with no faces, or one that no view sees,
  refuses the note's reference with a finding that names the note. The sheet never paints a flag where the
  feature isn't.
- **The reconciliation** (`checks._flag_findings`). The notes list must paint the note under the flag's number. The
  sheet must paint one frame holding that number, centred within 16 mm of the feature's drawn centre in a view that
  sees it. Otherwise the finding is `drawing.characteristic_missing`.
- The painted list holds the flag as a `frame` rectangle and a `note` text owned by `note_flag_<n>`. No contract
  changes.

## Acceptance

The cases are in `providers/kernel/tests/kernel/test_drawing_frame.py`, on LMP-0001's real STEP. `ENGRAVED` is
`BASE_PLATE` with the block's datum C, the frame's x toward C, and the engraving note.

| Item | Test | On origin/main (`996267660`) |
|---|---|---|
| Datum C turns the frame as the slots did, paints no indicator, and the sheet passes every check and the contract | `test_a_clocking_datum_turns_the_frame_and_draws_nothing` | fails: datum C is refused |
| The engraving note's flag reads 3 in the plan, the only view that sees the engraving's floors, within 16 mm of its centre | `test_a_note_s_reference_paints_its_number_in_a_flag_by_the_engraving` | fails: datum C and the reference are refused |
| A flag renumbered, removed, or moved 60 mm away fails the reconciliation | `test_the_reconciliation_holds_the_flag_to_its_note_s_number_and_its_feature` | error: as above |
| A frame or a location that cites C, or a clocking datum no axis is toward, is `drawing.unsupported` | `test_a_clocking_datum_anything_cites_or_no_axis_is_toward_is_refused` | fails: the message differs |
| A reference to an unknown feature, or to the foot recesses with only the plan drawn, is refused with the note named | `test_a_note_s_reference_no_flag_can_stand_by_is_refused` | fails: the message differs |
| The verbatim LMP-0001 block is no longer refused for datum C or note 3 | `test_the_reference_blocks_are_refused_only_for_what_the_layer_still_lacks` | fails: both are listed |

## Verification

- **The strip ladder** (the plan's `probe_lamp_sheets.py`, run on this branch and on origin/main through `task
  kernel-test -- build123d`). The evidence is `agent-scratch/rev-hdcaj36/probe-evidence-IJ.jsonl`, and main's run is
  `probe-evidence-IJ-main-996267660.jsonl`. Both of LMP-0001's ladders end clean with datum C and note 3's reference
  kept: on A2 at 1:1 after 3 steps and on A2 at 1:5 after 1, where main needed 5 and 3 steps to the same size and
  scale. The end tables match main's but for those two items. LMP-0004's ladders and verbatim runs are the same as
  main's, step for step. Nothing that drew stopped drawing.
- The suites ran on Linux aarch64 only.

## Known gaps

- **The flag is a framed number.** ISO 7083 gives a frame's proportions but defines no note flag, so the flag uses
  the datum frame's square. It has no leader: it stands by the feature, as ruling D4 asks.
- **Seeing a face is proven at the witness points only.** A view that sees a feature only away from its witness
  points reads unseen, so the reference is refused, never misplaced.
- **The flag's owner can meet a dimension's id.** A dimension named `note_flag_1` would share an owner with the first
  note's flag, as one named `datum_A` already would with datum A's indicator.
- **No PDF was inspected.** The cases and the ladder compose the sheet in process and run its checks.
- **`tests/_rc_sheets.py` `KNOWN_UNSUPPORTED`** is in batch K (#1608), which isn't on main. Its LMP-0001 entries
  for `datum C` and `note 3` go once both land.
