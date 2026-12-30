<!--
SPDX-FileCopyrightText: 2026 Sjors Robroek

SPDX-License-Identifier: MPL-2.0
-->

# M4.15b batch G: profiles the model defines

Bead bhn-hdcaj.36, batch G of the lamp reference sheets plan. LMP-0004's block gives `neck_transition` and
`shade_profile` the intent `profile = "controlled_model"` (rows 10 and 23 of the plan's inventory). Its
`form_profile` tolerance is a `profile_surface` of 0.4 on both, to datums A, B and C (row 28). All three were
`drawing.unsupported`. The lead's ruling D6 decides them: the sheet draws the frame with the note "the model is the
true profile", one frame on each surface, and no CZ.

LMP-0004 now paints the three items. With batch C (#1630) and bhn-hdcaj.36.3 (#1635, IF-006) on main, the kernel
draws LMP-0004's whole block with its fits on A2 at 1:2, and `KNOWN_UNSUPPORTED` is empty.

## What landed

- **A surface feature** (`resolved.SurfaceFeature`, `resolve.resolve_surfaces`). A feature of profile intent
  resolves from its exact faces: each witness lies on exactly one face of its support type, with its outward normal
  there, as for any feature. The support type is a B-spline, a surface of revolution, a cone or a plane, and at
  least one face is curved. The feature keeps its faces, their support types and its witness points. The neck
  transition is 9 B-spline faces. The shade is 2 surfaces of revolution, 2 cones and its flat rim, in 3 sets the
  rim's round and the cap separate. A witness that matches no face is `drawing.feature_unknown`. A witness on a
  torus, or a feature with no curved face, is `drawing.unsupported`. Both name the feature. A surface that shares a
  face with another feature the table names is refused too, because its leader could end on that face
  (`profile.refuse_shared_faces`).
- **The `controlled_model` intent** (`profile.intent_messages`, called from `intent.refuse_unhonoured`). The sheet
  draws a profile the model defines only under a `profile_surface` frame that controls it. It refuses a profile
  with a size of its own, and a profile that no such frame controls. It also refuses a profile surface that a
  dimension, a datum, another frame, a view or the coordinate frame names. It refuses a `profile_surface` frame on
  a feature whose profile the model doesn't define. A note's `reference` may name a profile surface: its flag
  stands by a witness of any support type. `profile_tolerance_mm` stays refused.
- **A frame on each surface** (`profile.profile_frames`, `annotations.ProfileFrame`, `layout.profile_frame`). Each
  surface of a profile tolerance gets its own frame, `<tolerance>_on_<feature>`, such as
  `form_profile_on_neck_transition`. The frame paints the ISO 1101 profile symbol, a half circle closed by its
  diameter. Then it paints the zone as the record writes it, with no diameter sign, and the datums in order. A
  cylindrical zone, or a datum `datum_features` doesn't declare, is `drawing.tolerance_invalid`. The frame's id
  must be no other id of the table's, and at most 64 characters. Its own leader runs from the middle of the frame's
  near side to a witness point of the surface that the view sees (`detail_draw.seen_points`), where it ends with a
  filled dot (ISO 1101: a leader to the surface itself). The placer tries the flags' 8 angles at 6 distances, from
  6 to 30 mm, round up to 8 seen points in each orthographic view. Profile frames are placed last, after the linear
  dimensions, so nothing placed before moves. A surface that no view sees is `drawing.unsupported`, naming the
  tolerance. No CZ is painted: each frame is its own zone.
- **The note** (`profile.PROFILE_NOTE`, `compose._notes`). A sheet with a profile frame paints "The 3D model is the
  true profile of each surface a profile tolerance controls." once in the notes list. A record note of that text
  stands for it.
- **The reconciliation** (`checks._profile_findings`). It reads what it expects from the record alone
  (`profile.record_frame`): for each record profile tolerance, one frame on each surface it names. Each frame
  reads the record's zone and datums, as batch C's `annotations.requested_frame` reads any frame, with the symbol and
  every compartment's strokes. Its one leader starts on the
  frame and ends with one dot on a point of that surface that a view sees. That point must also be a witness the
  resolved surface holds on its own faces. So a leader to the other surface, or 1 mm off its own, fails. The note
  must be painted exactly once. Otherwise the finding is `drawing.characteristic_missing`. The profile frames count
  among the frames the record asks for, so batch C's check for a frame no one asked for passes them.
- **The contract.** `drawing/annotations` 0.7.0 lets `AnnotationFrame.characteristic` be `profile_surface`. The
  model lists one frame for each surface, with its own id and feature. The painted list's owners are the frames'
  ids, and the note's owner is `profile`. `drawing/sheet` doesn't change.

## Acceptance

The cases are in `providers/kernel/tests/kernel/test_drawing_profile.py`, on LMP-0004's real STEP. `PROFILED` is
`test_drawing_frame.py`'s `C_HEAD` (datums A, B and C drawn) with the block's two profiles and `form_profile`. On
origin/main every case fails: `profile` and `profile_surface` are refused at intent, and the module imports
`profile`, which main lacks.

| Item | Test |
|---|---|
| Each surface gets a frame reading 0.4 \| A \| B \| C, its leader's dot on a seen witness of its own faces. The note is painted once, and the sheet passes every check and both contracts | `test_each_surface_of_the_head_s_form_profile_gets_a_frame_on_its_own_leader_and_the_note_says_the_model_is_its_profile` |
| Each fails the reconciliation: a leader moved onto the shade or 1 mm off its surface, no dot, another zone or symbol, the frame lost from the painted list or the model too, the note lost | `test_the_reconciliation_holds_each_profile_frame_to_its_own_surface_its_record_and_the_note` |
| The neck transition and the shade resolve from their exact faces | `test_a_profile_surface_resolves_from_its_exact_faces` |
| A stale witness, a torus, or no curved face is refused, naming the feature | `test_an_unresolvable_profile_surface_is_refused_by_name` |
| A profile with no frame or with a size, a frame on a sized feature, a profile another frame names, a frame id a dimension takes | `test_a_profile_the_sheet_doesn_t_draw_is_refused_before_anything_is_resolved` |
| A cylindrical zone or an undeclared datum is `drawing.tolerance_invalid` | `test_a_profile_frame_that_breaks_iso_1101_is_invalid` |
| A surface sharing datum A's face is refused | `test_a_profile_surface_that_shares_a_face_with_another_feature_is_refused` |
| A surface no view sees is refused | `test_a_profile_surface_no_view_sees_is_refused` |
| A record note of the note's text stands for it, and two copies fail | `test_a_record_note_of_the_profile_note_s_text_stands_for_it_but_two_fail` |
| The verbatim LMP-0004 block is refused for its two interface sizes only | `test_drawing_frame.py` `test_the_reference_blocks_are_refused_only_for_what_the_layer_still_lacks` |
| With its fits, the whole LMP-0004 block draws and passes every check | `test_drawing_frame.py` `test_the_reference_blocks_with_their_fits_are_refused_for_no_interface_size` |

## Verification

- **The strip ladder** (the plan's `probe_lamp_sheets.py`, through `task kernel-test -- build123d`, on this branch
  and on origin/main `6c652488`, which holds batch C). The evidence is `agent-scratch/rev-hdcaj36/probe-evidence-G.jsonl`,
  and main's run is `probe-evidence-G-main-6c652488.jsonl`. LMP-0001's rows match main's row for row but for the
  timings. LMP-0004's fitted ladder draws its whole block at step 0, on A2 at 1:2. Main's ladder needed 3 steps and
  stripped `form_profile` and both profiles. LMP-0004's unfitted ladder ends on main's table, size and scale: there
  datum B has no diameter to stand on, so `form_profile`, which cites B, goes with it, and then its profiles.
  Nothing that drew stopped drawing. The cut before batch C landed ran the same way against `7f5c182a`
  (`probe-evidence-G-precut.jsonl` and `probe-evidence-G-precut-main-7f5c182a.jsonl`).
- **`pytest -m rc10`**, from installed wheels, passes: both sheets draw verbatim and paint every item of their
  blocks. With the list empty, the stripped blocks equal the verbatim ones, and a second save of them is refused as
  `save.no_change`. So `versions` now leaves the stripped version out while nothing is listed, and the acceptance
  counts its rounds by name. Before that change the run failed there.
- **The rc.10 judgement** (`tests/_rc_sheets.py`). `KNOWN_UNSUPPORTED` drops LMP-0004's `feature neck_transition`,
  `feature shade_profile` and `tolerance form_profile`. A profile counts as painted only by the frame on its
  surface and the profile note once, and a profile tolerance only by a frame on each of its surfaces
  (`frame_owners`). `tests/test_rc_sheets.py` holds both. Its round tests and its empty-findings test, which need an
  entry that requires others, now patch one in, since the list is empty.
- The suites ran on Linux aarch64 only.

## Known gaps

- **The leader ends at a witness point.** A surface that a view sees only away from its witness points reads unseen,
  so its frame is refused, never misplaced. The check holds the dot to the points the annotation model says the view
  sees, each one a witness of the surface. It doesn't cast the ray again.
- **No dimension states the true profile.** The note makes the model that dimension, under ruling D6. A sheet whose
  product isn't defined by the model and the drawing can't arise: the contract fixes `drawing.definition` to
  `model_and_drawing`.
- **One frame per surface, no CZ.** A tolerance that should hold its surfaces to one common zone can't say so yet.
- **The frame's owner can meet another owner.** The intent refuses a frame id that a dimension or tolerance id
  takes. It accepts one that equals a datum's `datum_<label>` or a flag's `note_flag_<n>`. Such a clash needs a record
  id named that way, as a dimension named `datum_A` would meet datum A's indicator.
- **No test opens a PDF.** The lane rendered `PROFILED`'s painted list to a PNG through core's Typst painter. By eye,
  it shows both frames, their dotted leaders on the neck and on the shade in the plan, and note 2.
