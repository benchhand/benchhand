<!--
SPDX-FileCopyrightText: 2026 Sjors Robroek

SPDX-License-Identifier: MPL-2.0
-->

# M4.4: minimal drift, and the geometry diff from `builds/`

Bead bhn-hdcaj.4. Design-v8.7 §11 Kernel drift (design-v4 §11's rules with its two fixes), §8 Diff engine (geometry from `builds/`), §2 Release reading. It folds in bhn-pljfv (`model.diff` on the host) and bhn-3cd (a diff's time budget), and removes the `STUB(bhn-ktmb)` on `model.diff`.

## What drift judges

`kernel/drift.py` runs in every `model.build` job, after the build's outputs are measured and before `checks.json` is written. `kernel/drift_base.py` gives it the base. The result is the build's one `drift_accepted` (release milestone, on `project`), which the build computes as it computes `outputs_present`. One release waiver accepts it, as v4's one `--accept-drift` did, and its `report` names each part and what was found of it.

- **The base** is the attached build of the version's `previous`, the line edge its manifest records, read whole from `<P>/builds/<previous commit>` (`attach.attached_build`). Each output is read by role and held to the sha256 its receipt lists (`attach.attached_output`), so a pointer's large file counts only with its bytes.
- **A first build**, of a version with no `previous`, is `not_applicable` with `drift.first_build`. The pair is declared inapplicable before matching, so no result credits it.
- **No base build.** A `previous` with no whole attached build is `unknown` with `drift.baseline_unavailable`, never a first build.
- **What is compared.** A part built or reused in this build that the base build holds too, on the same kernel (the stage folder its files are in), whose source hash in this version's manifest is the base version's. That hash covers its files under `parts/<PN>/` and `lib/` and its bound inputs (§2). A part the base version lacks, or whose source or kernel changed, isn't compared: its change is the version's. A part with no source hash in a manifest, or with no known kernel, is `unknown` with `drift.not_compared`. A part whose base STEP can't be read is `unknown` with `drift.baseline_unavailable`.
- **Which parts exist.** The base version's manifest says so, not the base build's receipt. A part the base version holds with this source but whose row its build lacks is `unknown` with `drift.baseline_unavailable`, never `new`. A part the base build holds that this build failed, such as one whose STEP was lost before the final measurement, is still surveyed and is `unknown` with `drift.not_compared`.
- **The base manifest** is read in the folder the previous version's own tag records, so a project folder renamed between two saves keeps its base.
- **How.** Two STEP files with the same bytes, or the same data section, show no drift without a kernel. The current reader measures every other pair: the provider of the part's kernel, `inspect` for solids and bounds and `mass_props` for volume, on both files. Within v4's tolerances (bounds within 1e-3 mm per axis, volume within 1e-6 of its size, solids exact) there is no measured drift, which the message says is not shape equality. Outside them the part drifts. A part the reader's `inspect` marks `valid: false` on either side is `unknown` with `drift.not_compared`, whatever its metrics. The strict Boolean advisory isn't gated on.
- **The result.** Any unknown part makes it `unknown`, since a pass beside an unknown is never a pass. Otherwise a drifting part makes it `warn` with `drift.measured`, and a compared part with none drifting makes it `pass`. With no part compared and none unknown, the pair is declared inapplicable with `drift.nothing_comparable`.
- **The runtime.** A part is compared only when both builds' `env/lock.txt` give one environment key of its kernel provider: one section, with one 64-hex key. This build's lock is read only as the bytes the build published (its sha256 and size), below the job folder with no link followed. A missing, blank, duplicated or unbound key makes the part `unknown` with `drift.not_compared`. A compared part whose key differs gives the warning `kernel.runtime_changed`, naming the part and both keys, whatever its geometry shows.

`BuildCall.drift` carries it: `model.build` passes `drift_of(opened, kernel, cancelled)`, and a build given none keeps `drift_accepted` at `check.not_built`, as before. The build job's hunk is the field and four lines in `_finish`.

## The geometry diff

`model.diff` is built (`kernel/diffing.py`, `kernel/geometry_diff.py`). On a v8 project each side is a saved version read from its attached build. Which parts a side holds is the version's: each part its commit's tree models (`built_version.needed_parts`) must have a receipt row and a readable STEP. A version with no attached build, or whose build lacks a part, is refused with `kernel.geometry_missing`, naming why. A ref that names anything but a whole build of the version keeps `build.wrong_version`. A staged build, `{staged: <job id>}`, is refused on a v8 project, since its job directory is no attached build and one of some parts is never attached. On the old layout each side is read through the call's version reader, as the inspect tools read them. `model/diff` 0.4.0 lets a side name a saved version such as `0.1.0` (`DiffSavedVersion`, `ManifestSemver` written out), and the descriptor is `v8_layout`.

- A part only one side has is `added` or `removed`. One whose STEP bytes or data sections are equal is `unchanged` by `hash`. No kernel is asked for either.
- The rest go in one `kernel/inspect` `diff` request. Its `budget_s` is the smaller of `kernel.diff_time_budget_s` and what the call's 30 s leave after the link's cleanup reserve and `kernel.diff_reply_headroom_s`. With no budget left nothing is sent, and those parts are `unknown` with `budget`.
- A reply that fails keeps the fast path's rows, and each part sent becomes `unknown` with `provider_failed`, with the reply's finding as a warning. So does a reply with no row, two rows or a presence row for a part sent, and an `unchanged` row by any method but `exact`: the part was sent because its hashes differ. A row for a part that wasn't sent is dropped.
- An attached build is refused before its tree is walked when its receipt lists an output past one output's bound (1 GiB). The walk names files by their tree entries and loads no blob. A store read that fails is a refusal, never an exception.

## Acceptance

The tests are in `packages/benchhand-core/tests/kernel/test_drift.py` and `test_model_diff.py`. Each fails on main, where `kernel.drift`, `kernel.diffing` and `BuildCall.drift` don't exist. The rows marked PR #1408 r1 each fail on 3b45f12db, the head that review read. Each ran 3 times.

| Acceptance | Test |
|---|---|
| A first build gives `not_applicable` (`drift.first_build`), and nothing is measured | `test_a_first_build_gives_not_applicable_with_drift_first_build` |
| A faked runtime gives `kernel.runtime_changed` for each part, and its identical STEPs pass with no kernel call | `test_a_faked_runtime_gives_kernel_runtime_changed_and_its_identical_steps_show_no_drift` |
| A perturbed STEP warns `drift.measured`, with both measurements, after one `inspect` and one `mass_props` per side | `test_a_perturbed_step_warns_drift_measured_naming_the_part_and_both_measurements` |
| A perturbed STEP within tolerance passes, and the message says it isn't shape equality | `test_a_perturbed_step_the_current_reader_measures_within_tolerance_passes_as_no_measured_drift` |
| A measurement the kernel doesn't give is `unknown` (`drift.not_compared`) | `test_a_measurement_the_kernel_doesn_t_give_is_unknown_with_drift_not_compared` |
| A previous version with no attached build is `unknown` (`drift.baseline_unavailable`), never a first build | `test_a_previous_version_with_no_attached_build_is_unknown_and_never_a_first_build` |
| One unreadable base STEP beside five passing parts is `unknown` and names the part | `test_one_unreadable_base_step_beside_passing_parts_is_unknown_and_names_the_part` |
| No part kept its source: `not_applicable` (`drift.nothing_comparable`), and nothing is measured | `test_a_build_with_no_part_whose_source_the_base_kept_is_not_applicable_with_drift_nothing_comparable` |
| A part whose parameter changed isn't compared, and gets no runtime warning | `test_a_part_whose_parameter_changed_isn_t_compared_and_names_no_runtime_change` |
| Parts no key names are compared by their manifest source hash | `test_parts_no_key_names_are_compared_by_their_manifest_source_hash` |
| The base is the previous version's attached build | `test_the_baseline_is_the_previous_version_s_attached_build` |
| `model.diff`: the changed part is the one pair sent, every other part is unchanged by hash | `test_a_changed_part_is_the_one_pair_sent_and_every_other_part_is_unchanged_by_hash` |
| `model.diff` of the same builds sends nothing | `test_two_builds_of_the_same_steps_send_nothing` |
| With no budget left nothing is sent and the part is `unknown` (`budget`), never unchanged | `test_with_no_budget_left_nothing_is_sent_and_the_changed_part_is_unknown_never_unchanged` |
| A provider that dies leaves the fast path's rows and an `unknown` row | `test_a_provider_that_dies_leaves_the_fast_path_rows_and_an_unknown_row` |
| Two rows, an unsent part's row or a presence row: `unknown` (`provider_failed`) | `test_a_reply_without_one_usable_row_for_the_part_sent_reads_unknown_provider_failed` (3 cases) |
| A saved version with no attached build is refused with `kernel.geometry_missing`, and nothing is sent | `test_a_saved_version_with_no_attached_build_is_refused_and_nothing_is_sent` |
| PR #1408 r1: a current lock removed before the final measurement is `unknown`, never `pass` | `test_a_current_lock_removed_before_the_final_measurement_is_unknown_and_never_a_pass` |
| PR #1408 r1: a base lock with no kernel section, a blank key or the section twice is `unknown` | `test_a_base_lock_without_one_key_of_the_part_s_kernel_is_unknown_and_never_a_pass` (3 cases) |
| PR #1408 r1: a STEP lost before the final measurement: not attached, and `unknown` naming the part | `test_a_part_whose_step_is_lost_before_the_final_measurement_is_unknown_and_the_build_isn_t_attached` |
| PR #1408 r1: matching metrics of a base the reader marks invalid are `unknown` | `test_matching_measurements_of_a_base_the_current_reader_marks_invalid_are_unknown_and_never_a_pass` |
| PR #1408 r1: two staged builds of some parts on v8 are refused, and nothing is read or sent | `test_two_staged_builds_of_some_parts_are_refused_on_a_v8_project_and_nothing_is_read_or_sent` |
| PR #1408 r1: a build whose receipt leaves out a modelled part is refused by the diff, and the next drift is `unknown` for it, never `new` | `test_a_build_whose_receipt_leaves_out_a_modelled_part_is_refused_and_the_next_drift_is_unknown_for_it` |
| PR #1408 r1: a build ref of another version keeps `build.wrong_version` | `test_a_build_ref_of_another_version_keeps_build_wrong_version` |
| PR #1408 r1: an `unchanged` by `hash` reply row for a pair sent is `unknown` (`provider_failed`) | `test_a_reply_without_one_usable_row_for_the_part_sent_reads_unknown_provider_failed` (4th case) |
| `model/diff` takes a saved version's name, as `store/manifest` writes it | `tests/test_kernel_contracts.py::test_the_diff_saved_version_is_the_manifest_semver` and `test_model_diff_takes_a_sealed_label_or_a_staged_job_id_for_each_side` |

## Verified against a copy of the real record

A copy of `tests/fixtures/lamp-fdm` was saved in a fresh repository and built through the real host, as `providers/dynamics-mujoco/host_tests/test_lamp_motion.py` builds: `build_edge` over `Host.current()`, with both kernel providers' environments built by the host from the shipped locks and a wheelhouse of this checkout's four workspace wheels. Each build was the real `build_version` on `HostKernel` with `drift_of`, and the real `attach`, so the base was read back from `builds/`. The scratch script is not in the tree.

1. **0.1.0, a first build:** every part `built`, `outputs_present: pass`, attached. `drift_accepted` is `not_applicable` with `drift.first_build`.
2. **0.1.1, only LMP-0003's title changed:** attached. `drift_accepted` is `pass`: "no measured drift from the build of 0.1.0 on LMP-0001, LMP-0004, LMP-0008, LMP-0009, LMP-0010, which isn't shape equality". LMP-0003 is `changed`, because its `part.toml` is in its source hash. The other five are `same`: the real kernel built them again with the same data sections. The receipts name no key: this host's environment keys don't cover the checkout's kernel code. A first draft held source to the key documents, and this run gave `unknown` on every part. Drift now reads the manifest's source hash (see below).
3. **A faked runtime**, the base build's `env/lock.txt` given another `kernel-cadquery` key: `kernel.runtime_changed` for the five compared parts, and LMP-0003, which isn't compared, gets none. The result stays `pass`.
4. **A perturbed STEP**, the base's LMP-0004 STEP given as LMP-0001's bytes: `warn` with `drift.measured`. The real reader measured base bounds `[-80, -80, 0]` to `[80, 80, 29.5]` and 246,602 mm³, against `[351, -46.05, 0.47]` to `[476.05, 46.05, 66]` and 48,996 mm³.
5. **A header-only change** of the base's LMP-0004 STEP (`FILE_NAME(` given a space): `same` by its data section, and `pass`.
6. **`model.diff` through the real `HostLink`:** 0.1.0 against 0.1.1 sends nothing. Each part is `unchanged` by `hash`, LMP-0003 too, as its STEP data didn't change. 0.1.1 against 0.1.2, whose LMP-0004 `cap_wall` is 3.25 mm, sends one pair. LMP-0004 is `changed` by `exact` with 48,995.8 mm³ shared, 0 a-only and 606.2 b-only, `budget_s` 23.4 and `complete: true`. The first try of this step found a bug, fixed here: the request's outDir held the sides' STEP copies, which the host refuses as files the reply doesn't list (`infra.provider.output_invalid`). The copies now sit beside a fresh outDir, and the tests' link checks that it is empty.

## Decisions the design leaves open

- **One subject.** `drift_accepted` stands once per build on `project`, as the registry has it and as v4's one `--accept-drift` did. The per-part evidence is in its `report`. One waiver accepts the build's drift.
- **Source equality is the manifest's source hash**, the one hash §2 defines over a part's files and bound inputs, and v4's `source_sha256`. A part's key document isn't used: the real host keys no part whose environment key doesn't cover its provider's code, and such a build would otherwise compare nothing. Because the hash includes `part.toml`, a change of a part's title stops that part being compared.
- **The runtime is the build's `env/lock.txt`**, per kernel provider, so a build that reuses nothing still reports a runtime change. A build with no lock reports none.
- **No part to compare is `not_applicable`** (`drift.nothing_comparable`), as a first build is, so a release of a version whose every part changed needs no waiver for drift. A build that built no part is `unknown`.
- **A base that is a previous version without a whole build is `unknown`**, not a first build, and the walk doesn't go further back.
- **The diff's budget is one budget for the request**, which the kernel provider spends part by part and reports per part as `unknown` with `budget` (bhn-3cd's labelled timeout). There is no separate per-part timeout.

## Known gaps

- `drift_accepted` is expected only where `[release]` lists it, as before. That it is expected whatever the list says is M4.5's coverage row. M4.5 also reads it at release, so no release check here proves that a `warn` blocks until it is waived.
- The tolerances on interfering pairs and `part_count` (v4) aren't compared: drift is per part here.
- `kernel.diff_time_budget_s` and `kernel.diff_reply_headroom_s` are their `KernelSettings` defaults. No tool reads resolved limits yet.
- `model.diff` runs the exact partition within the call's 30 s. There is no job for a longer diff.
- The drift's kernel requests in a build aren't bounded by their own time limit beyond the host's request wait and the job's cancel.
- **The handover report is rendered before drift runs**, so its checks can show `drift_accepted` at `check.not_built` while `checks.json` has its result. Drift needs the final measurement, which measures the report, so moving it isn't a small reorder.
- **No aggregate bound on scratch.** Each STEP read is capped at 1 GiB, but the diff copies both sides' STEPs below the request root, and drift holds every pending base STEP in memory, with no total cap.
- The old layout's staged reads still use `read_regular`, which follows a link; the v8 path reads no job directory.
