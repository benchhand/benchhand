<!--
SPDX-FileCopyrightText: 2026 Sjors Robroek

SPDX-License-Identifier: MPL-2.0
-->

# M4.15b batch H(a): the model note for general sizes

Bead bhn-hdcaj.36, batch H(a) of the plan for the rest of the lamp's reference sheets. The owner decided on
2026-12-29 that the reference sheets define an undimensioned feature by the 3D model; a dimension per kind of feature
is in the backlog (bhn-b0lol). The bead stays in part done: other batches still refuse both reference sheets.

## What landed

The change touches `general.py`, `intent.py`, `annotations.py`, `compose.py` and `checks.py` under
`providers/kernel/src/benchhand_kernel/drawing/`. No contract, code or protocol version changes: the note is in the
painted list, which the sheet contract already holds, and not in the annotation model's `notes`, which the contract
defines as the record's own and bounds at 100.

- **Which features the model defines** (`general.model_defined`). A feature of `size = "general"` that no size
  dimension names (after the diameters `with_general_sizes` adds), that no fit of the request names, and that is no
  whole bore or shaft. A whole axis keeps its diameter (#1498): that includes one whose added id the table already
  uses, which stays `drawing.unsupported`. A feature a fit names also stays refused, because its fit has to be
  painted on a dimension.
- **When the note applies.** Only when the product's `drawing.definition` is `model_and_drawing` (the contract fixes it
  to that, `contracts/record/drawing.tsp`) and the STEP is one valid closed solid, which every other check of the
  drawing layer reads too. Otherwise the size keeps the old refusal.
- **The note** (`MODEL_NOTE`): "Undimensioned features: per the 3D model, general tolerance applies". The sheet draws
  it once, in the notes area after the record's notes, whatever the number of features it covers, and not at all when
  none needs it. A record note with the same text stands for it, so the sheet shows the text once.
  `Annotations.model_defined` lists the features, which is not part of the contract.
- **Covered, never credited.** A covered feature is no dimension and no pass of its own: nothing is painted for it,
  and the reconciliation still covers the table's dimensions only. `check_sheet` holds the sheet to painting the note's
  text exactly once among all its notes, whoever owns them, when the list isn't empty, and to painting no generated
  copy when it is (`checks._model_note_holds`).
- **Resolution.** A feature that the model defines isn't resolved on the STEP by its intent alone
  (`annotations.named_features`), so a chamfer, a torus, a B-spline or a pattern no longer needs to be one the layer
  can resolve. A frame, a datum, a view or a dimension naming it still resolves it. Its locator must still hold
  (`resolve.refuse_unlocated`): `features.json` names the id, and each witness lies on exactly one face of its support
  type with its outward normal there. Otherwise the sheet is refused with `drawing.feature_unknown`, so failed locator
  evidence never counts as proof that a feature needs no diameter. The other fields of a feature's intent
  (`location`, `profile`, `thread` and the rest) stay refused.
- **The writer's check.** `features.located` also holds each patch's normal to its face's outward normal at the
  witness, within the drawing layer's angle, and fails the part with `kernel.features_invalid` otherwise.

## Acceptance

`G` is `providers/kernel/tests/kernel/test_drawing_general.py`, `F` is `test_drawing_frame.py` beside it, and `D` is
`test_drawing.py`.

| Item | Test | On origin/main |
|---|---|---|
| A general size on a half cylinder, a plane and a bore whose wall a cut opens is covered by the note, with no dimension | G `test_a_general_size_on_a_cylinder_of_less_than_a_turn_is_covered_by_the_model_note`, `test_a_general_size_on_a_plane_is_covered_by_the_model_note`, `test_a_general_size_on_a_bore_whose_wall_a_cut_opens_is_covered_by_the_model_note_not_given_a_diameter` | `drawing.unsupported` |
| One note for any number of features, after the record's notes, and none when no feature needs it; the whole bore keeps its diameter | G `test_the_model_note_is_drawn_once_for_any_number_of_features_and_in_the_notes_area` | refused |
| A sheet without the note, with it twice, or with it and no feature to cover, is refused | G `test_the_model_note_is_checked_as_painted_exactly_once_and_only_when_a_feature_needs_it` | no `model_defined` field |
| A record note with the note's text is kept, in the notes area, with no second copy; a second copy of any owner is refused | G `test_a_record_note_with_the_model_note_s_text_stands_for_it_and_is_shown_once` | painted twice, passes |
| A covered feature's witness with its normal reversed, or on no face of its support type, is `drawing.feature_unknown`; the bore with its outward normal keeps its diameter | G `test_a_general_size_whose_witness_normal_isn_t_its_face_s_is_unknown_not_covered`, `test_a_covered_feature_s_witness_on_no_face_of_its_kind_is_unknown_not_covered` | covered by the note |
| The writer fails a part whose patch normal points into it | `test_features.py` `test_a_bad_hook_result_fails_the_part_with_kernel_features_invalid_and_leaves_nothing` (reversed normal) | passes |
| The painted list and the annotation model hold the table's dimensions only | G `test_a_general_size_is_no_dimension_the_reconciliation_could_credit` | refused |
| An unknown feature is `drawing.feature_unknown`; another field of the intent stays refused | G `test_a_general_size_on_a_feature_the_record_doesn_t_name_is_unknown_not_covered`, `test_the_note_covers_a_size_only_not_the_other_fields_of_a_feature` | `drawing.unsupported` for the first |
| Another definition leaves the size refused | G `test_a_definition_other_than_model_and_drawing_leaves_the_size_refused` | passes: a guard |
| A fitted general size on no whole axis, a table that takes the added id, and a STEP that is no closed solid stay refused | G `test_a_general_size_a_fit_names_on_no_whole_axis_is_refused_not_covered`, `test_a_general_size_whose_added_id_the_table_already_uses_is_refused`, `test_a_step_that_is_no_one_closed_solid_leaves_its_features_unsupported` | pass: guards |
| BRK-0001's bend, with no dimension, draws through `draw_sheet` with the note | D `test_a_general_size_that_no_dimension_gives_is_covered_by_the_model_note` | refused |
| The verbatim blocks are refused for no general size | F `test_the_reference_blocks_are_refused_only_for_what_the_layer_still_lacks` | 11 and 20 general sizes |
| The lamp's 11 and 16 remaining general sizes are covered by one note on the real parts, and the sheets pass every check | F `test_the_lamp_s_general_sizes_on_no_whole_axis_are_covered_by_one_model_note` | refused |

## Verified against copies of the real records

The committed STEPs and `features.json` of LMP-0001 and LMP-0004 (`providers/kernel/tests/fixtures/lamp-fdm-cq/`),
with the reference blocks, without `manufacturing`, and the fits `lamp/interfaces.yaml` states, went through the
plan's strip ladder (`probe_lamp_sheets.py`, adapted as in batch A). The rows are in `probe-evidence-Ha-r3.jsonl`
beside the plan, from the re-cut onto main with #1532 (batch F):

- **Verbatim.** No finding names a `size general` on either block, and none is `drawing.feature_unknown`: every
  covered feature's witnesses hold on the real STEPs. Each block's first finding is its seat's interface size.
- **The ladder.** Each step drops the item the first refusal names. Without fits, LMP-0001 draws clean on A2 at 1:1
  after 6 steps and LMP-0004 on A2 at 1:1 after 14. With the fits and the seats' diameters, LMP-0001 draws clean
  on A2 at 1:1 after 5 steps and LMP-0004 on A2 at 1:1 after 12, the last in 90 s through auto scale.

## Decisions the design leaves open

- **Where the note is kept.** Not in `Annotations.notes`, which the contract defines as the record's notes and
  bounds at 100. A table of 100 notes still draws with the model note.
- **A whole axis with its added id taken.** It keeps its diameter's refusal rather than the note: the owner's rule is
  that a whole axis keeps its diameter.

## Known gaps

- **A covered feature's faces aren't made into a feature.** The sheet checks each witness on its own face only. It
  paints nothing from the faces, so it never tests that they form a feature of the kind the record says.
- **The other lamp items** keep their refusals: interface sizes on the seat of LMP-0004, the datums, frames,
  profiles, the note's reference, and placement (plan batches B to J).
- **LMP-0004's time.** Auto scale takes 89 s on the block with its fits, up from the plan's 56 to 80 s. The note
  adds no placement work, and the witness test reads one face per patch, so the rest is the machine.
