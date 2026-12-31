<!--
SPDX-FileCopyrightText: 2026 Sjors Robroek

SPDX-License-Identifier: MPL-2.0
-->

# M4.15b batch K: the lamp-fdm-sheets fixture and the rc.10 acceptance

Bead bhn-hdcaj.36, batch K of the plan for the rest of the lamp's reference sheets. The bead is done when both
reference sheets, LMP-0001 and LMP-0004, draw with no `drawing.unsupported` and `lamp-fdm-sheets` passes from
installed wheels. This batch builds that done-criterion test now. It lists, as `KNOWN_UNSUPPORTED`, exactly what the
sheets still can't draw, and each later batch shrinks the list. The bead stays in part done: the list isn't empty.

## What landed

- **The fixture** (`tests/fixtures/lamp-fdm-sheets/`). A copy of `lamp-fdm` in which five files differ, as
  `tests/test_lamp_fixtures.py` pins:
  - `benchhand.toml` holds the reference's `product.yaml` `drawing` block, verbatim;
  - LMP-0001's and LMP-0004's `part.toml` hold their reference `drawing` blocks, without `manufacturing`;
  - `interfaces.toml` states the heat-set hole limits of IF-001, IF-003 and IF-005 (`hole_d`, `hole_tol`). IF-001's
    and IF-003's source is the SPIROL flyer the reference cites. IF-005's is `{ status = "unknown", reason }`, as the
    reference's note says;
  - `flow.toml` lists `drawing.limit_source` in the build.

  Two values depart. With `lamp-fdm`'s engraving (bhn-11xo2), LMP-0001's third note names the text `LP`. LMP-0004's
  `cable_entry_depth` states `basis = "full_diameter"`, the lead's ruling D10 (batch D2, #1595), as the kernel
  suite's `REFERENCE_BLOCKS` state it. `MAPPING.md` and `README.md` say where each value comes from.
- **The list** (`tests/_rc_sheets.py`). Each entry has its sheet, its item as a finding names it, and the bead or batch
  that owns it. The kernel refuses these items on main, and the core's plan refuses `interface IF-006`:

  | Sheet | Item | Owner |
  |---|---|---|
  | LMP-0001 | `datum C` (clocking) | batch I |
  | LMP-0001 | `note 3` (its reference) | batch J |
  | LMP-0001 | `tolerance seat_perpendicularity` | batch C |
  | LMP-0004 | `interface IF-006 knuckle_seating_face` | bhn-hdcaj.36.3 (found here; see Known gaps) |
  | LMP-0004 | `feature neck_transition`, `feature shade_profile`, `tolerance form_profile` | batch G |
  | LMP-0004 | `tolerance seat_perpendicularity`, `tolerance insert_hole_coaxiality` | batch C |
  | LMP-0004 | `datum C` (axis, on `cap`) | bhn-hdcaj.36.2, batch B4 |

  `tolerance form_profile` requires both profiles and datum C, and `tolerance insert_hole_coaxiality` requires
  datum C. The layer refuses those first. A round probes such an entry with what it requires made drawable where a
  rule can (`drawable`), and a refusal that still names only that leaves the entry unassessed, never verified.
- **The judgement** (`tests/_rc_sheets.py`), which reads only TOML, JSON and the PDFs a build wrote:
  - `strip` takes items out of a block. A datum goes by its label, and the frame and views name its feature instead.
    Otherwise it takes out a note's reference, a tolerance or dimension, or a feature's intent with what cites it,
    and for `interface IF-006` that feature's size intent. Taking out anything unlisted is a `StripError`, so no
    item can leave a sheet uncounted.
  - `unpainted` lists each item of a block that a painted list doesn't paint:
    - a view by its id, a dimension's value and a tolerance's frame by their owners, and a datum's indicator;
    - a note's text, the edges' note and the open texture's note;
    - a size as its added `<feature>_diameter` or, for a general size the model defines, the model note.
      `DIAMETERS` pins the four general sizes the layer draws as diameters (the base's `cavity_inner_wall` and
      `clip_pocket`, the head's `seat_counterbore` and `socket_boss`), for which the note never stands in.

    A note's reference or a profile intent has no check yet, so it never counts as painted.
  - `refused_items` reads a refusal with no finding as naming no item, so an empty refusal is never "nothing
    unlisted".
  - `unlisted` gives each refused item that the list doesn't hold. `stale` says when an entry's sheet draws with it,
    or is refused for something else. `hidden` says when a round's refusal names only what its entry requires.
  - `drawable` probes an entry with what it requires made drawable: a datum leaves the entry's own frame when the
    frame keeps another. So `form_profile`'s round keeps the tolerance with frame A, B and no datum C.
    `insert_hole_coaxiality`'s frame is C alone, so its round keeps C. No rule makes a profile drawable (Decisions).
  - `check_verbatim`, `check_stripped` and `check_round` give each build's problems, and `check_round` also gives the
    entries it leaves unassessed.
- **The rc.10 acceptance** (`tests/test_acceptance_rc10.py`, `pytest -m rc10`). Through the installed
  `benchhand mcp` on a copy of the fixture, it saves and builds, as jobs, `verbatim`, `stripped` and one `round-<n>`
  per entry index (9 builds):
  - `verbatim` is refused only for listed items;
  - in `stripped`, both sheets draw (`unknown` with `drawing.texture_open`) and paint every item left;
  - in each round, the entry's sheet is still refused for it. A round refused only for what the entry requires
    reports the entry unassessed, beside the list.

  It collects every problem, then fails while the list holds an entry. So rc.10 can't be cut before the list is
  empty, and an empty list passes only when both verbatim sheets draw and paint every item.
- **The release gate.** `tools/release/release-gate.toml` sets rc.10's acceptance to `acceptance-rc10`, pinned in
  `TRUSTED_COMMANDS`. `pyproject.toml` and `Taskfile.yml` leave `rc10` out of the default run, as they do `rc9`.
  `CANDIDATE_COMMANDS` in `gate.py` runs it only in a gate whose tag covers rc.10. A pull request's run without a tag
  and rc.9's gate leave it out. rc.10's gate, a later one and the stable tag run it, and fail.
- **Core cases** (`packages/benchhand-core/tests/kernel/test_build_sheets.py`). M4.15's acceptance, re-run on
  `lamp-fdm-sheets` by the in-process kernel, with kernel-cadquery's committed `features.json` for the two parts:
  - the open texture, with the reference's reason;
  - the limit sources, IF-005's unconfirmed;
  - IF-005's ends swapped;
  - LMP-0004 on A4 alone;
  - the plan's refusal of the verbatim LMP-0004 for IF-006.

## Acceptance

| Acceptance | Test |
|---|---|
| The fixture is `lamp-fdm` with both blocks, the defaults and the sourced limits; IF-005's source is unknown | `tests/test_lamp_fixtures.py`: `test_lamp_fdm_sheets_differs_from_lamp_fdm_…`, `test_each_sheet_s_block_is_the_reference_s_drawing_block_without_manufacturing` (2), `test_the_drawing_defaults_are_the_reference_product_s`, `test_each_heat_set_fit_states_the_reference_s_hole_limits_and_if_005_s_source_is_unknown`, and the four `lamp-fdm-sheets` cases of the shared ones |
| Texture open | `test_the_lamp_s_open_texture_publishes_both_sheets_and_reads_unknown_naming_the_reference_s_reason` |
| Limit unconfirmed | `test_the_lamp_s_heat_set_limits_are_sent_and_if_005_s_unknown_source_reads_unconfirmed` |
| Ends swapped | `test_swapping_if_005_s_ends_keeps_its_unconfirmed_limits_on_the_head_s_insert_hole` |
| A4-only auto | `test_the_lamp_head_s_sheet_on_a4_alone_asks_for_auto_and_a_too_small_refusal_fails_it` |
| Both sheets draw from installed wheels but for the list; no stale entry | `tests/test_acceptance_rc10.py` (rc10) |
| An item missing from both the painted list and the known list fails; a cascade can't hide an item | `tests/test_rc_sheets.py` (38 cases) |
| A size the layer draws as its diameter is unpainted without it, the model note painted or not | `test_a_size_the_layer_draws_as_its_diameter_is_unpainted_without_it_whatever_the_model_note` (4) |
| A verbatim refusal with `report.findings = []` fails | `test_a_verbatim_refusal_with_no_finding_is_no_evidence_and_fails` |
| A round refused only for what its entry requires is unassessed, never verified; `form_profile` is probed without datum C | `test_a_round_refused_only_for_what_its_entry_requires_is_unassessed_never_verified` (3), `test_form_profile_s_round_probes_it_with_datum_c_out_of_its_frame_and_keeps_its_profiles` |
| A reused part's freshly drawn sheet is credited; one the build didn't draw isn't, its row naming the build or the part's own entry | `test_build_sheets.py`: `test_a_reused_part_s_sheet_the_build_drew_again_is_credited_with_its_build`, `test_a_sheet_beside_a_reused_part_that_the_build_didn_t_draw_gets_no_credit`, `test_a_reused_part_s_sheet_whose_row_names_its_own_entry_still_needs_the_bytes_the_build_drew` |
| Release preparation and version verification accept the reused sheets of a kept build, by the job reader's rule | `test_a_kept_build_whose_reused_parts_sheets_it_drew_again_passes_release_prepare_and_version_verify` |
| rc.10's acceptance is set and pinned, and its tag still fails | `tests/test_release_gate.py::test_the_committed_m4_candidate_runs_the_lamp_sheets_acceptance_and_still_fails_its_tag` |
| Only a gate that covers rc.10 runs its acceptance | `tests/test_release_gate.py::test_rc10_s_acceptance_runs_only_in_a_gate_that_covers_rc10_and_fails_it_there` |

Fail on old: on origin/main neither the fixture nor `tests/_rc_sheets.py` exists, so every new case fails or errors
there. On `a31ae80d` (the first cut, #1605) each case that review r1 asked for fails:

- the PDF whose row names its part's own entry is credited;
- release preparation reads the kept build's reuse as `output.reuse_unbound`;
- the gate runs rc.10's acceptance without a tag and for rc.9;
- `_rc_sheets` credits a missing `cavity_inner_wall_diameter` by the note, an empty refusal as nothing unlisted, and
  a prerequisite-only `form_profile` round as held.

## Verified against copies of the real records

There is no private gate-test record of the lamp on this host. The record here is the committed fixture, the lamp's
reference blocks, as `docs/phases/m4-15b2-lamp-sheets.md` used them.

- **In process**, on kernel-cadquery's committed STEPs (`providers/kernel/tests/fixtures/lamp-fdm-cq/`), in the
  kernel-build123d environment, with the fixture's own blocks, defaults and fits, `fit-diameter` on:
  - the strip ladder gave exactly the kernel entries of the list;
  - each round's refusal named its entry, or what it requires;
  - both stripped sheets drew with nothing unpainted: LMP-0001 on A2 at 1:5 (132 s) and LMP-0004 on A2 at 1:2
    (150 s).
- **From installed wheels**: `uv run --locked pytest -m rc10 -p no:cacheprovider` on a candidate stamped and built
  from this branch, rebased on main `f776d65c0` (16 min, 9 builds), ran every check, found no problem, and failed
  only on the list's 10 entries, as designed:
  - verbatim: LMP-0001 was refused for datum C and note 3, and LMP-0004 by the plan for IF-006;
  - stripped: both sheets drew (`unknown` with `drawing.texture_open`) and painted every item left, so
    `cable_entry_depth` draws on its stated basis, and each of `DIAMETERS` drew its added diameter;
  - 6 of the 7 rounds were refused for their entry. Round 3, `form_profile` with datum C out of its frame, was refused
    for `neck_transition` and `shade_profile` alone ("the sheet draws no feature profile yet"), so the run lists
    `form_profile` as unassessed beside the list.

  A first probe that also gave the profiles general sizes was refused for their surfaces ("patch 0 is on a
  bspline", "on a revolution"), so that rule was dropped (Decisions); the run is otherwise the same. On `a31ae80d`
  the run had 11 entries and read round `form_profile` as held.

  Before the first cut's build-evidence fix (Departures), the run failed at the stripped build with
  `build.evidence_missing`. `check_candidate` for `rc/v0.3.0-rc.10` fails on "rc.10: no phase summary is set yet",
  and `check_commands_configured` passes. `task release-gate-ci` without a tag exits 0: it runs rc.1's to rc.9's
  acceptance and the eval smoke, each passing, and not `acceptance-rc10`.

## Decisions the design leaves open

- **An entry hidden behind another.** `form_profile` can't be refused for itself while the profiles it controls
  aren't resolved. Its round drops datum C from its frame (`drawable`). The profiles have no drawable form: a probe
  that gave them general sizes was refused for their surfaces ("patch 0 is on a bspline", "on a revolution; the sheet
  draws planes and cylinders"), as the profile intents are. So the round is refused for the profiles alone, and
  `form_profile` is reported unassessed beside the list, never as held. Once G draws the profiles, the round needs
  `form_profile` itself.
- **What a drawn item looks like** is the layer's owner names today (`datum_<label>`, the tolerance id, the dimension
  id), read from the painted list. A batch that draws a note's reference or a profile adds its check to `unpainted`
  with its entry's removal, or the stripped build fails.

## Departures

- **A core fix: a drawn sheet on a reused part no longer fails the build** (`kernel/build_evidence.py`). The first run
  from installed wheels found it. A sheet is never cached (M4.12), so a build that reuses a part from the part cache
  still draws its sheet. But `_check_producers` required every output of a reused part to name the part's cache
  entry, and `drawings/<PN>.pdf` names the build. So `model.build` as a job failed with `build.evidence_missing`
  ("its output drawings/LMP-0001.pdf names a producer its part row doesn't give it") whenever a sheet was drawn for a
  reused part, on any project. The in-process build never runs the evidence check, so
  `test_a_drawing_change_is_a_patch_and_the_next_build_draws_the_new_sheet_with_the_part_reused` missed it. Now such
  an output is credited only when it is that part's sheet role, names no cache entry, and holds the bytes that this
  build's own `drawing.sheet` result reports as published (`pass`, or `unknown` with `drawing.texture_open`). The
  `checks.json` it reads is the one the receipt's `checks_sha256` binds. A reused part's sheet role needs both, whatever
  producer its row claims, its own entry included: no entry ever gave a sheet. A PDF left over or planted beside a
  reused part still fails. The tests:
  - `test_a_reused_part_s_sheet_the_build_drew_again_is_credited_with_its_build` fails on main with
    `build.evidence_missing`;
  - `test_a_sheet_beside_a_reused_part_that_the_build_didn_t_draw_gets_no_credit` passes on main and on this branch;
  - `test_a_reused_part_s_sheet_whose_row_names_its_own_entry_still_needs_the_bytes_the_build_drew` fails on
    `a31ae80d`.
- **The release readers take the same rule** (`kernel/attach.py`, `release/view.py`, `release/verify.py`).
  `AttachedBuild` keeps the `checks.json` that `attached_build` validated against the receipt's `checks_sha256` and
  the `store/checks` schema. `reuse_unbound` passes it to `unbound_rows` and `unbound_part`, which hold a reused
  part's sheet to its `drawing.sheet` digest as the job reader does. So `release.prepare`'s `outputs_present` and
  `version.verify`'s `reuse` row accept a kept build whose reused parts' sheets were drawn again.

- **IF-006 isn't in the plan.** The plan's `interfaces.toml` listed limits for the heat-set fits only. IF-006 is
  `lamp-fdm`'s clearance fit, kept as it is, and the core holds LMP-0004's sheet back for it (Known gaps).
- **A4-only auto in the core** checks the request and the failure of a `drawing.sheet_too_small` refusal. How auto
  tries each scale on A4 is the kernel's, and `providers/kernel/tests/kernel/test_drawing.py` covers it.

## Known gaps

- **`interface IF-006 knuckle_seating_face`, found here, owned by bhn-hdcaj.36.3.** LMP-0004's block gives datum A's plane
  `size = "general"`. IF-006 names that plane with only `clearance_mm`, so `sheet_stage._fit_on_unsized` holds the
  sheet back before the kernel is asked: no table dimension sizes it, and the fit states nothing for the head's side.
  The kernel would cover the plane with the model note, since it is no whole axis. The rule is right for an axis,
  which gets an added diameter, but a plane gets none. A batch must decide whether a clearance-only fit on a feature
  the model defines holds a sheet back.
- **The core cases use a stand-in kernel.** It paints the request's fits as the provider does. The real drawing is
  covered by the rc.10 run and the kernel suite.
- **The list is today's, at main `f776d65c0`.** D2 (#1595) is merged, so `cable_entry_depth` left the list.
  B3 (#1604) isn't merged yet. Whichever batch lands next must take its entry out in the same change, or the rc.10
  run fails as stale.
