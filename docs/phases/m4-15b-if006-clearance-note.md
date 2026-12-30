<!--
SPDX-FileCopyrightText: 2026 Sjors Robroek

SPDX-License-Identifier: MPL-2.0
-->

# M4.15b bhn-hdcaj.36.3: a fit that states only its clearance draws as a flagged note

Bead bhn-hdcaj.36.3, found by batch K. LMP-0004's IF-006 is a `fit` interface with no `fit` table. It states only
`clearance_mm = 0.2` between the head's `knuckle_seating_face` and LMP-0003's `head_clevis`. The plan held the head's
sheet back as `drawing.unsupported`, because the face has a general size and the fit stated nothing that could follow
the size. The lead's ruling D14 decides it:

- The fit draws as a numbered note, "IF-006: 0.2 mm clearance to LMP-0003 head_clevis".
- The note carries the ISO 7083 note flag of ruling D4 (batch J) by `knuckle_seating_face`.
- No limit pair is drawn, because the clevis width belongs to the mating part and isn't on this sheet.
- A clearance-only fit on a feature that can't be resolved or seen is refused by name.

## What landed

- **The note** (`fits.clearance_notes`, `fits.ClearanceNote`). For each end on the part of a fit that has
  `clearance_mm` and no `fit` table, the note's text is `<IF-nnn>: <clearance> mm clearance to <mate PN> <mate
  feature>`. Its `kind` is `general` and its `reference` is this end's feature. `fits.part_fits` no longer holds
  such an end back, so the fit holds back no size, whether a table dimension sizes the feature or not.
- **The request** (`sheet_stage.plan_sheets`). The plan appends each note to the request's `notes`, after the
  table's own, so the table's notes keep their numbers. The kernel paints each note and its flag with batch J's
  code, which needs no change. `SheetRun.clearances` records each note's position.
- **What still refuses by name** (`sheet_stage._clearance_unnoted`). A clearance-only fit whose mating end's
  occurrence names no part of the version, or whose clearance isn't a positive finite size, plans no sheet. An
  occurrence whose `pn` the version holds no part of names none (PR #1627 review r1, P0 4). Before the draw,
  `sheet_stage._clearance_unfound` looks the end's literal feature up in the part's verified `features.json`: the
  kernel reads a reference as a datum label first, so an end naming `A` would be flagged by datum A's feature
  (P0 3). A feature the document doesn't hold is the same `drawing.unsupported`, and the kernel is never asked. The result is
  `drawing.unsupported` with `report = {interface, feature}`, the same shape as every other refusal of a fit by the
  plan. When the kernel refuses the note, for example because no view sees its feature or `features.json` doesn't
  hold it, its finding names `note <n>`. The core renames that finding to `interface <IF-nnn> <feature>: its
  clearance note <n>: …`, so the refusal names the fit (`sheet_stage._named`). `tests/_rc_sheets.py` `item_of`
  reads it as `interface IF-nnn <feature>`.
- **No credit without the note** (`sheet_stage._clearance_unpainted`). A reply is `kernel.reply_invalid`, and so a
  failed sheet with no PDF, unless two things hold. First, its notes list paints exactly one row at the note's
  number, its position plus one since "Dimensions in mm." is note 1, and that row is the note's exact text, so a
  second, contradicting row at that number is refused (P0 1). Second, `note_flag_<position>` paints that number
  alone, inside one square frame (P0 2). So a sheet that drops the note or its flag, names another clearance, mate or
  number, or paints a loose number by an empty or oblong frame, is never credited. The kernel's own reconciliation holds the flag to a seen point of the feature. The
  painted list carries no geometry the host could check this against.
- **The gap list.** `KNOWN_UNSUPPORTED` no longer lists LMP-0004 `interface IF-006 knuckle_seating_face`.

## Acceptance

The cases are in `packages/benchhand-core/tests/kernel/test_build_sheets.py`. Every one of them fails on the branch
base, `675e5ec4c`, with the two source files reverted. The review r1 cases (P0s 1 to 4) each fail on `66c5b238f`, the
head that review read.

| Item | Test |
|---|---|
| IF-001, clearance-only, on a sized hole, a sized plane or an unsized hole: sent as the note after the table's own, no fit, sheet passes | `test_a_fit_that_states_only_its_clearance_is_drawn_as_a_flagged_note_on_its_part_s_sheet` |
| A reply missing the note, its frame or its number, or naming another clearance, mate or number, or painting the note twice, is `kernel.reply_invalid` | `test_a_sheet_that_loses_or_misstates_the_clearance_note_or_its_flag_is_never_credited` |
| A mate of no part, or a clearance of 0 or −0.5 mm, plans no sheet, naming IF-001 and the hole | `test_a_clearance_only_fit_no_note_can_state_plans_no_sheet_and_names_the_fit` |
| A kernel refusal of `note 2` names `interface IF-001 hole`, and a finding on a table note keeps its name | `test_a_kernel_refusal_of_the_clearance_note_names_the_fit` |
| The lamp head's verbatim block sends IF-006's note as note 4 and is painted | `test_the_lamp_head_s_reference_block_draws_if_006_as_its_clearance_note` |
| A second row at the note's number, a number outside its frame or an oblong frame is `kernel.reply_invalid` (review r1, P0s 1 and 2) | `test_a_sheet_that_loses_or_misstates_the_clearance_note_or_its_flag_is_never_credited` |
| IF-006 naming the head's `A` is `drawing.unsupported` naming IF-006 and `A`, unsent (P0 3) | `test_a_clearance_note_on_a_feature_the_part_s_features_document_doesn_t_hold_is_never_sent` |
| IF-001's mate occurrence placing absent `BRK-0099`, BRK-0001 built alone, plans no sheet (P0 4) | `test_a_clearance_only_fit_whose_mate_occurrence_places_no_part_of_the_version_plans_no_sheet` |

Changed expectations. `test_a_size_on_a_fit_that_states_only_its_clearance_plans_no_sheet_and_needs_a_waiver` is
now `…_states_nothing_for_its_side_…`. It loses its `clearance_only` case, and its `plane_separation` and `length`
cases now use empty limits, so they still guard a fit table that states nothing. The D2 test of an unsized hole
uses empty limits for the same reason. Ruling D14 reverses the earlier rule (PR #1406 review r1) for clearance-only
fits only.

## Verification

- **The strip ladder.** `probe_lamp_sheets.py` was run through `task kernel-test -- build123d` twice. The base run,
  `agent-scratch/rev-hdcaj36/probe-evidence-IF006-base.jsonl`, matches `probe-evidence-IJ-fix1.jsonl` row for row,
  timings aside. The second run, `probe-evidence-IF006.jsonl`, adds the core's IF-006 note to LMP-0004's block.
  It matches the base run on every row except LMP-0004's two final tables, which differ only by the note. Both
  ladders end clean with the note and its flag kept, so the kernel draws and reconciles the flag by
  `knuckle_seating_face`.
- The suites ran on Linux aarch64 only.

## Known gaps

- **The clearance has no limit pair.** D14 is reversible: draw the width limits once both parts' sizes are known.
- **The flag's position is the kernel's check.** The host checks the note's text, its number, the flag's square
  frame and that the number stands inside it, not where the flag stands.
- **The P0 3 regression uses the stand-in provider.** The host refuses before any request is sent, so the real
  provider never sees the note; the review's real-provider run would add no evidence of the host's refusal.
- **The note's kind is `general`.** No contract change was needed.
