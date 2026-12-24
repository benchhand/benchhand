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

## Known gaps

- **The build stops after the parts.** No product or scene trees (`assembly` is `not_run`), no interference or joint sweeps, no part sheets, no report or viewer. Those roles are `output.missing`, so no build reads `outputs_present: pass`.
- **No process plugin runs in the build.** The expected set uses the core registry, so an FDM part's pair is `unknown` with `process.unsupported`. The M3.6 integration notes stay open: the FDM orientation carried to the kernel export, the `machines.toml` key in the hints row, and the same resolved materials for `ProcessRegistry.check_registry` and `BuildContext.materials`. So does M4.2's note on `write_viewer` and the product GLB.
- **No readback check.** `readback` reads `unknown` with `check.not_run`: the kernel's read-back record isn't judged into a result yet.
- **The receipt has no `runtime`, `options` or `parts` rows.** M3.9 adds them with the part cache, and no part is reused.
- **Nothing starts the queue.** `Opened.queued` lists the versions, but no server starts their builds on open yet, and `model.build` stays behind `kernel-tools`. Every version stays queued until attach (M4.3) writes `builds/<oid>`.
- **Not run against a real kernel.** The end-to-end test uses the fake kernel provider; the lamp's real CadQuery build through a job is not run here.
- **Spec 004 changed.** Its descriptor table has the `v8_layout` row. This main has no `task eval-inventory` and no `tools/eval/inventory/sources.json`, so no inventory is regenerated.
