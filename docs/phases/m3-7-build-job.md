<!--
SPDX-FileCopyrightText: 2026 Sjors Robroek

SPDX-License-Identifier: MPL-2.0
-->

# M3.7: the build job end to end, without attach

Bead bhn-ni4ib.8. Design-v8.7 §5 (Open step 5, Build), §3 (Build tree), §13 (`jobs/`, `tests/test_acceptance_rc3.py`) and §14 (M3.7), with INV-8, INV-11 and INV-16. M3.7a (#1137) landed the jobs journal on `.benchhand/jobs.sqlite`; this slice adds the rest.

## What landed

- **Contracts.** `model/build` 0.3.0: `BuildInput` takes the required `version`, a saved version of the open project, and `BuildPayload` gains `version` and `version_commit`. The descriptor is `v8_layout`, still behind `kernel-tools`. `store/checks` 0.1.0 is a build's `checks.json`: `format`, `version_commit` and one `process/check-result` per expected pair. `store/receipt` 0.2.0 adds `expected`, the expected pairs, and `outputs`, each planned output with bytes, its sha256, size and producer. `jobs/tools` 0.2.1 makes the four `jobs.*` descriptors `v8_layout`, and spec 004's descriptor table gains the row.
- **The build job** (`benchhand_core.kernel.build_job`). `build_version` opens the job directory with M3.1's `open_job`, which resolves the version to its commit once and materialises it from git blobs. It asks each kernel for its parts through `part_stages`, each request with its own fresh output folder, `kernel/<kernel>/`, since the host refuses a folder that holds files a reply doesn't list. A part passes only with its STEP artifact, verified by the host's sha256. Each made part's STEP is published as the role `step/<pn>.step`. Then `checks.json` holds the matched expected set with `outputs_present` over the job directory, and `receipt.json` comes last, written only when every requested part built. Every file goes through `publish_in_job`: create-only, below the job directory opened again from the project folder with no link followed.
- **`model.build`** (`benchhand_core.tools.model_build`) starts a `model/build` job through `kernel.jobs.parent_start` and answers `pending` with its handle. The job runs `build_version` on a thread, on the kernel providers of the run's provider host (`HostPartsKernel`). A cancel stops it between stages and cancels the stage in flight. A build where every part built is a success report with its warnings. Any other build is a failure report: the same payload, with an error per part.
- **`jobs.status`, `jobs.result`, `jobs.cancel`, `jobs.start`** (`benchhand_core.tools.jobs_tools`) turn the job operations' outcomes into envelopes. An interrupted job names the call that started it as its next action. `jobs.start` runs over the host's registered kinds, and this release registers none. A refusal that names no call to go on is an `error`, since the envelope needs a next action for `refused`.
- **Queue on open** (`benchhand_core.project.build_queue`). Open step 5 gives `Opened.queued`: each version with neither `refs/benchhand/<id>/builds/<oid>` nor a ref below `build-failed/<oid>/`, read from refs alone.
- **The fake kernel** (`tests/fixtures/fake_kernel_provider.py`) serves `kernel/build` for the `parts` stage and takes its provider name as its first argument.

## Acceptance

| Acceptance | Test | On origin/main |
|---|---|---|
| A `lamp-fdm` build writes its receipt, `checks.json` and outputs into the job directory | `packages/benchhand-core/tests/kernel/test_build_job.py::test_a_lamp_fdm_build_writes_its_receipt_checks_and_outputs_into_the_job_directory`, and end to end `packages/benchhand-core/tests/api/test_build_tools.py::test_a_saved_version_builds_through_a_job_into_its_receipt_through_the_real_tools` | fails (no module) |
| The report and the viewer are `output.missing` | `test_build_job.py::test_the_report_and_the_viewer_are_output_missing_and_no_check_reads_pass` | fails (no module) |
| A restart between save and build queues the version again | `packages/benchhand-core/tests/project/test_build_queue.py::test_a_restart_between_save_and_build_queues_the_version_again` | fails (`Opened` has no `queued`) |
| A server killed mid-job shows the job `interrupted` on reopen; rc3's cases through the real `jobs.*` tools [INV-16] | `packages/benchhand-core/tests/api/test_jobs_tools_restart.py` (both cases) | fails (`tool.not_built`) |
| `rg -n "storage\.(layout\|state)" K/jobs` finds nothing; `storage.lock` stays [INV-11] | M3.7a's import contract, `tests/test_import_contracts.py`; the grep finds nothing | already on main |
| Serialisation and the stale job directory [INV-11] | M3.7a: `packages/benchhand-core/tests/test_job_project_lock.py` | already on main |
| The SQLite rules [INV-8] | M3.7a: `packages/benchhand-core/tests/test_job_database.py` | already on main |

## Fix round 1 (PR #1151 review r1)

| Finding | Fix | Regression | On 834cbbbc |
|---|---|---|---|
| P0: the shipped server can't run a build | `build_edge(server=True)` wires `benchhand.server.jobs_port`: `SessionJobs`, the job service of the session's bound project on its `JobThread`, opened with the project lock (`project.job_service`); `SessionHosts`, the provider host of a project `project.open` binds after start; and `ChainBuilds`, which calls `model.build` through the chain for each version `project.open` queued, once the open has released the lock | `packages/benchhand/tests/api/test_server_build.py`: both cases of `test_a_saved_version_builds_through_the_server_s_own_job_service`, and `test_a_version_saved_with_no_build_is_built_once_by_the_open_after_a_restart` | fail (`build.job_unavailable`; no build dispatched) |
| P1: two job ids | A job id is a ULID; `open_job` names the directory `job-<job_id>` with the journal's id. The receipt holds `job_id`, `project_id` and `checks_sha256`. `jobs.status`, `jobs.cancel` and `jobs.result` credit a succeeded build only when `kernel.build_evidence` finds its receipt, its checks and its outputs; else `build.evidence_missing`. The stale sweep keeps a job directory with a receipt | `test_build_tools.py::test_a_build_is_credited_only_from_its_own_receipt_checks_and_outputs`, five cases, before and after a restart | fail (no directory of that id) |
| P1: a moved project | `open_job` reads the manifest and materialises from the folder the tag records, and refuses a manifest of another project | `test_named_save_renamed.py::test_an_old_version_builds_from_the_folder_its_tag_records_after_a_rename`, `::test_an_old_version_never_builds_the_source_of_another_project_at_the_path_it_holds_now` | fail (`build.version_unknown`; B's source staged) |
| P1: a cancel after acceptance | `ThreadWork.settle` is asked just before the receipt; an accepted cancel stops the build with `build.cancelled` | `test_build_tools.py::test_a_cancel_accepted_after_the_checks_and_before_the_receipt_leaves_no_receipt`; the kill after the receipt, `::test_a_server_killed_after_the_receipt_and_before_the_journal_s_final_write_credits_no_build` | fail (a receipt; no directory of that id) |
| P1: the request's identity | The request is checked before dispatch: a part the version doesn't hold or that has no model is `build.part_unknown`, a part of another kernel than the one named is `kernel.kernel_mismatch`, and nothing is dispatched. Rows follow the request's order | `test_build_tools.py::test_a_build_on_another_kernel_than_the_parts_dispatches_nothing_and_has_no_receipt`, `::test_a_build_that_names_a_part_the_version_doesnt_hold_fails_with_a_row_for_each_part` | fail (the job succeeded) |
| P1: provider verification | `kernel.build_stage` accounts for every part by the reply: one row each, and `kernel.staging.match_outputs` over every output of each passing part, so a STEP is exactly its planned destination; an empty STEP fails | `test_build_tools.py::test_a_reply_whose_step_isn_t_the_part_s_planned_output_builds_no_part`, three cases through the real host | fail (the job succeeded) |
| P1: the receipt's bytes | `checks.outputs.measure` reads each role once, contained and bounded with no link followed, for both `checks.json` and the receipt; `changed_since` refuses the receipt when a role changed after it. A made part's STEP must still be its verified bytes (`build.output_changed`). The stage folders are made by `make_job_folder` | `test_build_job.py::test_a_step_removed_after_the_checks_and_before_the_receipt_leaves_no_receipt`, `::test_a_link_at_a_planned_output_to_a_sibling_worktree_is_missing_and_never_credited`, `::test_a_kernel_folder_replaced_by_a_link_gets_no_provider_write` | fail (a receipt; the link credited; a folder made through the link) |

`store/receipt` 0.2.0, new in this PR, gains the required `job_id`, `project_id` and `checks_sha256`. Four codes are new: `build.part_unknown`, `build.output_changed`, `build.cancelled` and `build.evidence_missing`.

## Fix round 2 (PR #1158 delta review)

| Finding | Fix | Regression | On 99520f93 |
|---|---|---|---|
| P0: a non-made part's STEP isn't in the receipt | The STEP of each built part that isn't made, such as LMP-0003's `kernel/cadquery/parts/LMP-0003/part.step`, is measured in the one scan with the plan and listed in the receipt after the planned outputs. `outputs_present` still counts only the plan. That STEP must still be its verified bytes, else `build.output_changed` | `test_build_tools.py::test_a_part_that_isn_t_made_is_credited_only_while_its_step_in_the_kernel_s_folder_holds`, before and after a restart; `test_build_job.py::test_a_step_removed_after_the_checks_and_before_the_receipt_leaves_no_receipt[kernel/cadquery/parts/LMP-0003/part.step]` | fail (the receipt lists no STEP, and the build is credited with it removed; a receipt) |
| P0: a same-key `model.build` replay | `model.build` checks a replayed succeeded build with the same evidence check as `jobs.status` and `jobs.result` (`jobs_tools.uncredited_build`), and answers `build.evidence_missing` when it fails. Generic job replay is unchanged | `test_build_tools.py::test_a_same_key_build_replays_a_succeeded_build_only_while_its_evidence_holds`, before and after a restart | fail (a succeeded handle) |

`store/receipt` 0.2.0's `outputs` description now names the STEP of each built part that isn't made.

## Known gaps

- **The build stops after the parts.** No product or scene trees (`assembly` is `not_run`), no interference or joint sweeps, no part sheets, no report or viewer. Those roles are `output.missing`, so no build reads `outputs_present: pass`.
- **No process plugin runs in the build.** The expected set uses the core registry, so an FDM part's pair is `unknown` with `process.unsupported`. The M3.6 integration notes stay open: the FDM orientation carried to the kernel export, the `machines.toml` key in the hints row, and the same resolved materials for `ProcessRegistry.check_registry` and `BuildContext.materials`. So does M4.2's note on `write_viewer` and the product GLB.
- **No readback check.** `readback` reads `unknown` with `check.not_run`: the kernel's read-back record isn't judged into a result yet.
- **The receipt has no `runtime`, `options` or `parts` rows.** M3.9 adds them with the part cache, and no part is reused.
- **Every version stays queued until attach.** The server starts a build of each queued version on open, under the key `open-build:<version>`, so an open replays a build that is queued, running or succeeded. A failed build is built again at the next open until M4.3 writes `build-failed/<oid>/`. `model.build` stays behind `kernel-tools`, and with it off an open dispatches nothing.
- **A built job directory is kept until attach.** The stale sweep keeps a job directory that holds `receipt.json` once its owner is gone, so a status or result read after a restart can credit the build. Design-v8.7 §9 lets the sweep remove a finished job's folder; M4.3's attach takes these folders into build trees, and until then nothing removes them.
- **A server whose project `init` writes `benchhand.toml` after start.** The provider host of a server started in the project reads the settings at start, so a call after `init` changes them is refused with `infra.provider.manifest_changed`. That is the binding snapshot, `STUB(bhn-8c6eo)`; the stdio tests open the project with `init` in a server of its own first.
- **A keyed open retry below capacity.** An ended job that no one polled isn't reaped by a keyed start below capacity, so another open can replay its row while it still reads `running` (PR #1158 delta review, P2). It gives no credit: a succeeded replay is checked for its evidence.
- **The first automatic build after a late binding.** `ChainBuilds` gives a queued build the provider roots of the unbound `project.open` call, not those of the newly bound project's host, so a provider installed outside the user-config and package roots isn't found by that first build (PR #1158 delta review, P2). An explicit `model.build` afterwards has them. The fix needs a stdio test with such a provider, so it is left to a later bead.
- **A blank line at the end of each generated `*.validate.js`.** The TypeScript generator writes one, so `git diff --check` flags `ui/shared/contracts/store/checks.validate.js`; editing the generated file would fail the drift check.
- **Not run against a real kernel.** The end-to-end test uses the fake kernel provider; the lamp's real CadQuery build through a job is not run here.
- **Spec 004 changed.** Its descriptor table has the `v8_layout` row. This main has no `task eval-inventory` and no `tools/eval/inventory/sources.json`, so no inventory is regenerated.
