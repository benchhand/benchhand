<!--
SPDX-FileCopyrightText: 2026 Sjors Robroek

SPDX-License-Identifier: MPL-2.0
-->

# M4.5: `release.prepare` and `release.approve`

Bead bhn-hdcaj.5. Design-v8.7 §5 Release (steps 1 and 2, the kill table), §2 Release reading and Requirements, §10 and §14 M4.5. M4.3 (attach), M4.3a and M4.3b landed first. Composing the zip and the release tag are M4.6.

## What landed

- **`release.prepare(version)`** (`release/view.py`, tool `release.prepare`). It pins the version's tag, its commit and its kept build `<P>/builds/<V>`, read whole by `attached_build`. It runs the six release checks, plans the payload and returns the gate view with `view_sha256`, the sha256 of the view's RFC 8785 bytes. It takes no lock and writes nothing.
  - It refuses with `release.version_unknown` for a name the project saved no version under, and `release.version_deleted` when a tombstone holds the version.
  - It refuses with `release.not_built` when no whole build is kept, and `release.record_unreadable` when the save or build records can't be read.
  - It refuses with `release.unplanned_entry` when the zip needs an entry that the build gave no role.
  - It refuses with `release.record_unreadable` when a record or check result holds a value past the view's bounds, such as a `verified_by` subject over 400 characters.
- **The release checks** (`release/checks.py`). All six run whatever `[release]` lists [C-01].
  - `save_checks` covers every result of the version's save `checks.json`.
  - `build_checks` covers every build result of the kept build's `checks.json`. A pair that the receipt's `expected` lists and that has no build-milestone result counts as `missing` with `check.not_run`. A result of another milestone meets no expectation.
  - `outputs_present` is the build's own result. It is `fail` with `output.reuse_unbound` when a receipt part row's key doesn't recompute over the version's source [O19]. That source is staged from git into a temporary folder outside the project (`project.job.materialise_version`), and the key is checked by M3.9's binding (`kernel.build_evidence.unbound_part`).
  - `requirements_met` gives one result per `must` requirement (`release/requirements.py`). It reads only build-milestone results. A pair with several results counts its worst: `fail`, then `unknown` or `warn`, then `pass`. It is *measured, not met* (`fail`) on any failing pair, or on any measured value outside the limit, whatever its result's status. It is *measured, met* only when every pair passes, establishes the quantity and lies within the limit. It is `unknown` for anything else. Values and limits are compared as exact fractions, as `checks/motion` does, so no unit factor rounds a bound to zero. `credit` says `measured`, `asserted` (the author's `met` only) or `none`.
  - `drift_accepted` is `unknown` with `check.not_built`, because kernel drift (M4.4) isn't built.
  - `machine_resolved` gives one result per process of a made part that has a machine kind. It passes when the version holds the snapshot at the sha256 its manifest records, and is otherwise `unknown` with `machine.missing`.
  - A check that the list leaves out is `unknown` with `check.excluded`, unless it fails. An excluded requirement keeps its value and pairs as evidence, but its credit is `none`, never `measured`.
- **Waivable and failed pairs.** Each covered pair that is `warn`, `unknown` or `missing` is *waivable*, by (check, subject). So is each `requirements_met`, `drift_accepted` and `machine_resolved` result that is `warn` or `unknown`, and an excluded check. A pair with a `fail` is *failed* and is never waivable.
- **The payload** (`release/payload.py`). It holds every §10 entry but `manifest.json`, each taken from a receipt row at the zip path its role maps to:
  - `report/index.html` becomes `index.html`, `report/report.pdf` becomes `report.pdf`, `report/bom.csv` becomes `bom.csv`, `report/assembly.html` becomes `assembly.html` and `viewer/index.html` becomes `viewer.html`;
  - STEP for the product tree, and `print/`, `cut/`, `drawings/`, `cad/` and `env/lock.txt`, keep their paths;
  - `source/<path>` holds each manifest source path that `[source] no_redistribute` doesn't match, and `missing` lists those it does. The view also lists `mates_with` [O28].
- **`release.approve`** (`release/approve.py`, tool `release.approve`). A blank `by` or `quote`, or a channel other than `chat` or `app`, is `release.approval_missing`. The contract refuses the same arguments first.
  - Under the project lock, approve recomputes the view. It refuses with `release.released` when the release tag exists, and with `release.stale`, naming the fresh digest, when the digest differs.
  - A waiver is refused with `waiver.on_fail` when it names a failing pair, `waiver.not_needed` when it names a pair that isn't waivable, and `waiver.duplicate` when it names a pair twice.
  - A failing pair, or a waivable pair that no waiver names, is `release.blocked`.
  - Approve then writes `approval.json` (`store/approval`) and the `manifest.json` it derives (`store/release-manifest`), both as RFC 8785 bytes, into one commit whose parent is the build commit. B1, then `<P>/release-pending/<semver>` is created, or moved by a matching update from an earlier pending approval, then B2.
  - `manifest.json` lists each waiver with its (check, subject) and reason [O11]. It lists each release result with `reading` `pass` or `waived`, so a waived unknown never reads as measured.
- **Open** reports each pending release whose version has no release tag as the warning `release.interrupted`, with `next: release.compose(<semver>)`. It reads refs only.
- **Contracts.** `release/view`, `release/prepare`, `release/approve`, `store/approval` and `store/release-manifest`, each new at 0.1.0. The finding codes are in `codes/release.py`.

## Acceptance

The tests are in `packages/benchhand-core/tests/release/`. Each one fails on main, where `benchhand_core.release` doesn't exist. Each was run three times, and all 27 passed each time.

| Acceptance | Test |
|---|---|
| A call without approval is refused | `test_release.py::test_an_approval_without_the_user_s_name_or_words_is_refused_and_writes_nothing` |
| A stale digest is refused | `test_release.py::test_a_stale_digest_is_refused_and_writes_nothing` |
| A sampled wall and an indeterminate one block until waived | `test_release_checks.py::test_a_sampled_and_an_indeterminate_wall_and_an_unread_print_file_each_need_a_waiver`; on the lamp, `test_release.py::test_the_lamp_s_gate_view_lists_each_pair_that_needs_a_waiver_and_its_digest_is_stable` |
| REQ-004 stays `unknown` until waived, then reads *waived*, not *measured* | `test_release.py::test_an_approval_stores_its_record_and_manifest_bytes_and_an_open_reports_the_release_interrupted` |
| An asserted `met` shows as asserted | `test_requirements_met.py::test_an_author_s_met_with_nothing_measured_shows_as_asserted_not_measured` |
| [V7-5] REQ-101 on a 60 g LMP-0004 that passes `mass_target_g = 60` fails, naming 60 g against at most 50 g | `test_requirements_met.py::test_a_60_g_head_that_passes_its_own_mass_target_fails_a_requirement_of_at_most_50_g` |
| At 45 g: *measured, met* | `test_requirements_met.py::test_a_45_g_head_is_measured_and_met` |
| With `verified_by = []`: `unknown` | `test_requirements_met.py::test_the_same_requirement_with_no_verified_by_pair_is_unknown` |
| Without `limit`: `unknown`, "mass measured, criterion not assessed" | `test_requirements_met.py::test_the_same_requirement_without_a_limit_is_mass_measured_criterion_not_assessed` |
| A §10 entry that the build gives no role for is `release.unplanned_entry` | `test_release.py::test_a_version_with_assembly_steps_whose_build_plans_no_build_guide_is_release_unplanned_entry` |
| After the pending ref, an open reports `release.interrupted`, and the stored `manifest.json` bytes are unchanged | `test_release.py::test_an_approval_stores_its_record_and_manifest_bytes_and_an_open_reports_the_release_interrupted` |
| [O3] At `stage = "concept"` with unmet conditions, prepare and approve run, and no release result changes | `test_release.py::test_at_the_concept_stage_with_unmet_conditions_prepare_and_approve_run_and_no_release_result_changes` |
| [O11] `manifest.json` lists each waiver with its (check, subject) and reason | `test_release.py::test_an_approval_stores_its_record_and_manifest_bytes_and_an_open_reports_the_release_interrupted` |
| [O19] A receipt part key that the version's source doesn't recompute to is `outputs_present: fail` with `output.reuse_unbound` | `test_release.py::test_a_receipt_part_key_the_version_s_source_doesn_t_recompute_fails_outputs_present`, `test_release_checks.py::test_a_receipt_part_key_that_doesn_t_recompute_fails_outputs_present` |
| [C-01] With `[release]` empty, all six run and each is `unknown` with `check.excluded` until waived | `test_release_checks.py::test_an_empty_release_list_still_runs_all_six_checks_and_each_is_unknown_with_check_excluded` |
| [C-09] A failing pair beside a missing one fails `requirements_met`; a waiver on a `fail` is `waiver.on_fail` | `test_requirements_met.py::test_one_failing_pair_beside_one_missing_pair_fails_the_requirement`, `test_release.py::test_a_waiver_that_names_a_failing_pair_is_refused_with_waiver_on_fail`, `test_release_checks.py::test_a_check_its_list_leaves_out_that_fails_stays_a_fail_and_is_never_waivable` |
| [C-54] A `safety_factor` limit in `dimensionless` round-trips from the loader to the release view | `test_requirements_met.py::test_a_dimensionless_safety_factor_limit_round_trips_from_the_loader_to_the_release_view` |
| [C-57] `fdm.print_readback` unknown is listed as needing a waiver | `test_release_checks.py::test_a_sampled_and_an_indeterminate_wall_and_an_unread_print_file_each_need_a_waiver` |
| [C-10] `lamp-fdm`'s `part.sourcing_unresolved` on LMP-0010 is listed as needing a waiver | `test_release.py::test_the_lamp_s_gate_view_lists_each_pair_that_needs_a_waiver_and_its_digest_is_stable` |
| A save or build record with no result reads `unknown` with `check.not_run`, never an empty pass | `test_release_checks.py::test_a_version_with_no_save_result_never_reads_save_checks_as_a_pass` |
| [C-09] A measured 60 g whose `mass_target` is `unknown` still fails REQ-101, and its waiver is `waiver.on_fail` | `test_release_evidence.py::test_a_measured_60_g_whose_mass_target_is_unknown_still_fails_a_requirement_of_at_most_50_g` |
| A save-milestone pass, or a build pass followed by a build `unknown`, earns no measured credit | `test_release_evidence.py::test_a_wrong_milestone_or_a_contradicted_pass_earns_no_measured_credit` |
| A positive minimum of 5e-324 um fails a 0 mm displacement | `test_requirements_met.py::test_a_positive_minimum_in_um_no_float_factor_rounds_to_zero_fails_a_0_mm_displacement` |
| An excluded requirement with 45 g evidence is waived with no measured credit, in the view and the stored manifest | `test_release_evidence.py::test_a_requirement_the_release_list_leaves_out_is_waived_never_credited_as_measured` |
| A kept build whose receipt and checks both leave out `print/LMP-0004.3mf` is `release.unplanned_entry` | `test_release_evidence.py::test_a_kept_build_whose_receipt_and_checks_both_leave_out_a_print_file_is_release_unplanned_entry` |
| A 401-character `verified_by` subject is `release.record_unreadable`, not an internal error | `test_release_evidence.py::test_a_verified_by_subject_past_the_gate_view_s_bound_is_a_finding_not_a_crash` |
| A digest taken before the build ref moved is `release.stale` | `test_release_evidence.py::test_a_digest_of_the_build_before_its_ref_moved_is_stale` |
| An approval killed at `ref.created`, before B2, reopens as `release.interrupted` with both records | `test_release_evidence.py::test_an_approval_killed_after_its_ref_before_b2_reopens_as_release_interrupted_with_both_records` |
| A waivable pair with no waiver blocks; a newer approval moves the pending ref | `test_release.py::test_a_waivable_pair_no_waiver_names_blocks_the_release`, `test_release.py::test_a_newer_approval_moves_the_pending_release_by_matching_update` |

`packages/benchhand/tests/api/test_server_tools.py` and `test_cli_debug_call.py` list the two new tools.

## Verified against a copy of the real record

A copy of `tests/fixtures/lamp-fdm` was saved as 0.1.0 by `project.save_support.world(lamp=True)`. It was built with `build_version` on the in-process kernel of `kernel/test_attach.py` and attached as `builds/<V>`. Every other step went through the real tool chain, with `benchhand debug call` in the copy's folder. The scratch files are not in the tree.

1. `release.prepare {"version": "0.1.0"}` gave `ok` and `view_sha256` `1ff89643…dbd6`.
   - `save_checks` and `build_checks` are `unknown`, `outputs_present` and `machine_resolved` (on `fdm`) pass, REQ-001 to REQ-004 are `unknown` with `requirement.not_measured`, and `drift_accepted` is `unknown` with `check.not_built`.
   - The view lists 22 waivable pairs and none failed. Among them are `(references, project)`, whose message names LMP-0010's `part.sourcing_unresolved`, `fdm.min_feature` on LMP-0001 and LMP-0004 with `wall.sampled`, and `(requirements_met, REQ-004)`.
   - The payload has 33 entries, with `mates_with` IF-006, existing LMP-0003, to LMP-0004.
2. `release.approve` was refused four ways, each writing nothing:
   - a blank `quote` gave `chain.validation.argument_invalid`, from the contract;
   - a digest of zeros gave `release.stale`, naming `1ff89643…`;
   - leaving out the waiver of REQ-004 gave `release.blocked`, naming `(requirements_met, REQ-004)`.
3. With every waiver, `release.approve` gave `ok`, and `refs/benchhand/<P>/release-pending/0.1.0` names a commit that holds `approval.json` and `manifest.json`. The stored `manifest.json` hashes to the reply's `manifest_sha256`, `cfdf8bf8…37b9`. It lists 22 waivers and 33 entries, and REQ-004 reads `unknown`, `waived`, with credit `none`.
4. `project.open` then reported `release.interrupted` ("next: release.compose(0.1.0)"), and `manifest.json` still hashed to `cfdf8bf8…37b9`. `git fsck` reported no error.

## Decided where the design is open

- **`release.approve` takes `version` as well.** The design's signature names only `view_sha256`, and approve recomputes the view under the lock, so it needs to know which version it is.
- **A check that its list leaves out and that fails stays `fail`.** Reading it as `unknown` with `check.excluded` would let a waiver clear a failure [C-09].
- **`drift_accepted` is `unknown` with `check.not_built`** until M4.4 builds drift. A release waives it or waits.
- **`machine_resolved`** is judged per process that has a machine kind (`fdm`, `sheet`) and is used by a made part. It passes only when the version holds its snapshot at the recorded sha256. A version with no such process gets one `not_applicable` result with `machine.not_needed`, which the release registry declares. Likewise `requirements_met` with no `must` requirement gets one `not_applicable` result with `requirement.no_must`. Neither check is ever an empty pass.
- **A save check's pair is the save's own grain.** The save records one result per check on `project`, so LMP-0010's unresolved sourcing is the waivable pair `(references, project)`, and its message names the part.
- **`build_checks` reads the build's matched `checks.json`**, plus the receipt's `expected` pairs that have no result. It doesn't derive the expected set again.
- **`release.unplanned_entry` checks the entries the version needs:** the report, BOM, viewer, product STEP, lock, a STEP per made part in the product tree, `print/hints.json` with an FDM part, `assembly.html` when the project has operations, and every output a made part's process plugin declares, such as its print files (§10). The plan comes from the record and the plugins a build runs (`kernel.reuse.BOUND_PLUGINS`), not from the receipt, so a receipt and an `outputs_present` that both leave out a print file can't stand for it.
- **Product tree.** A made part ships its STEP unless every occurrence of it is `context` or `tooling`.
- **The pending commit's parent is the build commit.** A newer approval moves the ref by a matching update, and nothing composes or tags here.

## Departures

- **The concept-stage case adds a transition of its own.** The shipped flow has no condition out of `concept`, so the test's `flow.toml` adds a `concept` to `layout` transition whose save-check condition fails on the lamp, in both projects it compares.
- **The REQ-101 cases judge the build results a `checks.json` holds.** The in-process kernel reports no mass, so the 60 g and 45 g values are the `mass_target` results a build's `checks.json` holds, loaded with the project's own `requirements.toml` loader.
- **C-57 is tested on its result.** This environment has no lib3mf, and the in-process kernel's `fdm.print_readback` passes, so the case gives the release a `fdm.print_readback` `unknown` result and checks that it is listed as waivable.
- **`test_server_tools.py`'s valid calls are refusals.** No session there builds a version, so both tools give `release.not_built`.

## Known gaps

- The build still records the deferred release checks in its own `checks.json` as `unknown` with `check.not_built` (`checks/expected.py` `DEFERRED`). The release ignores those rows and judges the six itself.
- `GET /api/requirements` (M6.1) still reads every requirement as `requirement.not_evaluated`. Wiring it to `requirements_met` is M6.1a's.
- Composition, the release tag, the deletion of the pending ref after the tag, and `release.withdraw` are M4.6's and M5's.
