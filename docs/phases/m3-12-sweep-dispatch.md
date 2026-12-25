<!--
SPDX-FileCopyrightText: 2026 Sjors Robroek

SPDX-License-Identifier: MPL-2.0
-->

# M3.12: the joint sweep in a build

Bead bhn-ni4ib.13. Design-v8.7 §5 Build, §6 Motion sweeps, §9 (Not cached) and §14 (M3.12). It sends M3.11's `joint_sweep` from the build job and reads its reply with M3.12a's results (`docs/phases/m3-12a-sweep-results.md`).

## Already on main

- M3.12a (bhn-ni4ib.33): the expected set's `joint_sweep` pairs, `sweep_results`, the requirement rules for a `travel` limit and the report's `sweeps` section.
- `travel` in the check registry, `deg` and `rad` as plane-angle units (M3.12a, What landed).
- `travel` bound to `no_interference` is `requirement.check_mismatch`, and a `travel` limit in `mm` on a revolute joint is `requirement.unit_mismatch`: `packages/benchhand-core/tests/project/checks/test_save_checks.py::test_a_travel_bound_to_no_interference_is_a_check_mismatch` and `::test_a_travel_limit_in_millimetres_on_a_revolute_joint_is_a_unit_mismatch` (M3.12a).
- A joint's `range` change is a patch (`project/suggest.py`, `semver.joint_changed`).

## What landed

- **The request** (`checks/sweep.py`, `sweep_input`). The scene's occurrences at nominal, every joint of the record (a fixed one too), and each `fit` or `contact` interface once for each pair of instance paths its ends name, an end naming an occurrence by its id or every occurrence of a part by its number, with the regions it states. The kernel suite's fixture requests are now this function's (`providers/kernel/tests/kernel/test_joint_sweep.py`).
- **The dispatch** (`kernel/build_job.py`, `kernel/sweep_stage.py`). When the expected set has a `joint_sweep` side to run, a build whose assembly was built sends one `kernel/inspect` request to `kernel-build123d`, whatever kernels built the parts, since only its environment has python-fcl and pin. It goes in a new job folder `sweep/`. It poses the scene the assembly was built from, with the verified geometry the assembly was sent, reused or built. Its subjects are read by `sweep_results`, and the build's expected set is the one of a build that ran the check, so a side the reply leaves out is `check.not_run`. The sweep is made in every build and never cached.
- **`sweep.not_run`** (new code). With no built assembly (a build of some parts, or a part or the assembly that failed), a cancel before it, a request past its contract, or a call with no usable reply (a missing provider, a refusal, a reply that breaks its contract), each moving side is `unknown` with `sweep.not_run`, and its message says why. The report of a failed call holds the provider's code. The build goes on and publishes its receipt, as for any other check result.
- **Provenance.** A build job's provider requests record every provider the job used, each by its latest use. The host keeps one set of uses per call, so before this a second provider in one build, as a two-kernel lamp or the sweep's, dropped the first from the stamp (`chain.provenance.field_invalid`).

## Acceptance

| Acceptance | Test | On origin/main d17e9b5a |
|---|---|---|
| Every joint of `lamp-fdm` gets one result per side: `j-003/low` and `/high` from one sweep over the built scene, the fixed `j-007`, `j-008` and `j-009` `not_applicable` with `joint.fixed`; the request has all four joints, the six occurrences, the four fits by path and the assembly's geometry | `kernel/test_build_sweep.py::test_every_joint_of_lamp_fdm_gets_one_result_per_side_from_one_sweep_of_the_built_scene`; through the real provider host, `api/test_build_tools.py::test_a_saved_version_builds_through_a_job_into_its_receipt_through_the_real_tools` | fails (no sweep sent); fails (`not_built`, then the stamp) |
| A changed joint `range` is a patch (0.1.1), every part is reused from the part cache, and a new sweep is sent over the new range, its travel 30 and 60 deg | `kernel/test_build_reuse.py::test_a_changed_joint_range_is_a_patch_swept_again_over_the_new_range_with_every_part_reused` | fails (no sweep sent) |
| A collision fails its side with the travel clear of it | `kernel/test_build_sweep.py::test_a_side_whose_sweep_collides_fails_with_the_travel_clear_of_it_and_the_other_side_still_passes` | fails |
| A side the reply omits is `check.not_run`; a refused call, or a build of some parts, leaves each side `sweep.not_run` | `test_a_reply_that_leaves_a_side_out_gives_that_side_check_not_run`, `test_a_sweep_the_kernel_refuses_leaves_each_side_unknown_and_the_build_goes_on`, `test_a_build_of_some_parts_sends_no_sweep_and_each_side_is_unknown` | fail |
| A flow that leaves `joint_sweep` out sends no sweep | `test_a_flow_that_leaves_joint_sweep_out_of_its_build_list_sends_no_sweep` | passes: a guard against the new dispatch |

Test paths are under `packages/benchhand-core/tests/`. The fail-on-old runs copied the new test modules into a scratch worktree of origin/main; the only change there was a stand-in for the `KernelSweep` import, which main lacks. Each failure was an assertion, or a read of the first sweep where main sent none.

## Review round 1 (fix1)

PR #1219's review (r1) found five P1s and a P2. Each fix has a regression; the column says what it gave on the reviewed head 11e22108, in a scratch worktree with the new tests copied in.

| Fix | Test | On 11e22108 |
|---|---|---|
| A hook whose coverage isn't `pass` credits no side: `unknown` with `sweep.not_run`, its reason in the message and `kernel.coverage_unknown` in the report | `api/test_build_tools.py::test_a_sweep_reply_whose_coverage_is_unknown_credits_no_side_and_keeps_its_reason`; in process, `kernel/test_build_sweep.py::test_a_sweep_whose_hook_coverage_is_unknown_gives_no_output_and_keeps_the_reason` | fails (both sides pass 45 deg) |
| A `pass` or `fail` on fewer poses than the kernel takes (nominal, every whole 1 deg or 1 mm step, the end) is `sweep.reply_inconsistent`; both fixture providers report that count | `kernel/test_build_sweep.py::test_a_pass_on_fewer_poses_than_its_travel_takes_is_never_credited` (1 and 45 samples; 46 is the control); the zero-travel, one-sample boundary is `checks/test_sweep.py::test_a_side_with_no_travel_to_sweep_passes_with_a_travel_of_zero_on_its_one_pose_at_nominal` | fails (1 and 45 pass) |
| The raw sweep output is judged by the generated JSON Schema before the model reads it | `api/test_build_tools.py::test_a_travel_the_sweeper_sends_as_a_json_true_is_never_read_as_one_degree` (1.0 is the control); in process, `kernel/test_build_sweep.py::test_a_raw_sweep_output_is_judged_by_its_schema_before_its_model_reads_it` | fails (`true` passes as 1 deg) |
| Each `left_out` row must be a fit row the request sent, whole | `kernel/test_build_sweep.py::test_a_side_that_leaves_out_a_region_the_request_never_gave_is_never_credited` | fails (high passes) |
| The sweep's inputs, the assembly's files and `interfaces.toml`, are read before and after the record and must be the manifest's bytes; the scene is read again after it is loaded | `kernel/test_build_job.py::test_a_staged_range_replaced_after_the_job_opens_is_never_swept_under_the_version_s_receipt`, `::test_a_placement_changed_between_the_record_and_the_assembly_s_read_is_refused_not_swept` | fail (swept, with a receipt) |
| The fit rows stop one past the contract's cap | `checks/test_sweep.py::test_an_interface_between_two_parts_placed_2500_times_each_stops_one_past_the_fit_cap` | fails (6,250,000 rows), with the cap written in, since 11e22108 has no `MAX_FITS` |

## Verification

`task kernel-test -- build123d providers/kernel/tests/kernel/test_joint_sweep.py` runs M3.11's fixture cases through the real kernel provider over the requests `sweep_input` builds from `hinge-sweep`, `hinge-sweep-clear`, `hinge-sweep-lug` and `slider-sweep` as `load_scene` and `load_project` read them. Result: 23 passed in 68 s, EXIT 0, with the results M3.11 recorded (hinge-sweep-clear passes 45 and 90 deg, hinge-sweep's high side fails at 60.015625 naming `stop-block`, the slider's high side fails at its end stop). The build's own tests above read the kernel's replies through the stand-in, and the host request's contract is checked in the first of them.

## Re-cut onto #1225 (M3.7d)

#1225 put the viewer and the report in the build, made the plan, the scene and the report from one read of the staged record, and keyed reuse from that record. This re-cut keeps those rules and this PR's:

- **One read of the record.** The build reads the assembly's files and `interfaces.toml`, then the record once (`load_project`), then those files again. The plan, the scene, the report and the sweep's joints and interfaces all come from that one read. The files must read the same both times and be the bytes the version's manifest lists (`Job.saved`), else `build.source_changed` and nothing is assembled or swept.
- **The scene.** `scene_of` over the pinned record, as #1225 has it. The assembly's files are read again before and after the scene is made, as this PR has it.
- **The documents.** The report's `sweeps` section now holds the sweep's results, since the sweep runs before the documents are published. On #1225 alone each side read `unknown` with `check.not_run` there, because no sweep was sent. `checks.json` holds the same results.
- **Tests.** `test_the_environment_lock_and_the_print_hints_are_output_missing_and_only_the_kernel_s_sweep_reads_pass` keeps #1225's two missing roles and this PR's two passing sweep sides. The end-to-end build test checks both the report's schema and its sweep results. The test that edits a placement between the record's read and the next read now pauses in `load_project`, the record's one read.

## Departures from the design text

- The sweep goes to `kernel-build123d` alone. A host without it reads each side `sweep.not_run`, never a pass.
- A failed or refused sweep doesn't stop the build or withdraw its receipt. Its sides are `unknown`, which credits nothing.

## Known gaps

- **The requirement verdicts are M4.5's.** A requirement *measured, met*, `fail` against at least 75 deg, an `unknown` sweep leaving it `unknown` and a waiver making it *waived* all need `requirements_met`, which isn't on main: it is still a deferred check (`checks/expected.py`). The sweep results carry the travel M4.5 reads.
- **No real lamp sweep.** The lamp's parts are CadQuery models, and the build123d environment the sweep runs in has no CadQuery, so no kernel-suite case sweeps the lamp. Its build tests use the in-process stand-in and the fixture provider. M3.12b (`docs/phases/m3-12b-lamp-sweep.md`) sweeps the real lamp from installed wheels.
- A joint whose parent or child is a subassembly path is refused by the kernel (M3.19), so all its sides read `sweep.not_run`.
- An interface end that names a part placed many times gives one fit per pair of its occurrences; a request past the contract's 10,000 fits reads `sweep.not_run`. The pairs stop one past the cap, so such a scene is refused without making every pair.
- The staged sweep inputs are checked against the version's manifest, and read again after the record's one parse and after the scene is made. An edit that changes a file and puts it back between two reads is outside that check.
