<!--
SPDX-FileCopyrightText: 2026 Sjors Robroek

SPDX-License-Identifier: MPL-2.0
-->

# M4.3: attach, `build-failed` and retry

Bead bhn-hdcaj.3. Design-v8.7 §5 Attach, §3 Large files and §9 Part cache (Binding). M4.3a (#1366, `env/lock.txt`) and M4.3b (#1338, the reused print files) landed first.

## What attach guarantees

`kernel/attach.py` runs at the end of every `model.build` job of every part, under the project's store lock.

- **Only a whole build is attached.** A build is whole when no part failed, nothing stopped it, `outputs_present` is `pass`, and its job directory still holds the build its receipt lists, as `jobs.result` credits it (`build_evidence`). Attach reads `receipt.json`, `checks.json` and every listed output once more and checks them against the receipt. The version's tag must still name the commit the build read. Otherwise the result is `build.wrong_version`, and nothing is written.
- **The build commit.** Its tree holds `receipt.json`, `checks.json` and each output at its role. Its only parent is V. Then B1 runs, `refs/benchhand/<project-id>/builds/<V>` is created create-only, and B2 runs. Every output, a reused part's included, is a blob of that tree, so the build doesn't depend on the part cache or the job directory.
- **Large outputs.** An output of 50 MB or more becomes `<C>/large/<sha256>`. Attach writes it as a synced temp file, renames it into place and syncs `large/` before it writes the commit. The tree holds a `store/large-pointer` blob at that role.
- **The ref exists already.** A whole build of V is kept, and this build is discarded: the outcome is `kept`, with `build.attach_kept`. B2 runs on the ref again, in case the run that made it died before its own B2. Any other ref target gives `build.wrong_version`, and the ref stays as it is.
- **Failure.** A build that isn't whole becomes a commit whose parent is V. It holds `build-failed.json` (`store/build-failed`: the findings that say why) and, when the job wrote them, `receipt.json` and `checks.json`. The ref is a new `<P>/build-failed/<V>/<ulid>`. `builds/<V>` stays free. Open no longer queues the version, and the next `model.build` retries it.
- **Cancel and partial builds.** A job that accepted a cancel writes nothing, and the next open queues the version again. A build of some parts is never attached.
- **Crashes.** Until the ref exists, the build's objects are loose and no ref names them, so the next open queues V again. Once the ref exists, B1 has already synced every object it names. A retry then gets `kept`.
- **The payload.** `model/build` 0.4.0 adds `attach {outcome, ref, build_commit}`. A refused attach adds its error to the job and fails it.

## Acceptance

Every test is in `packages/benchhand-core/tests/kernel/test_attach.py`. Each one fails on main, where `kernel.attach` doesn't exist.

| Acceptance | Test |
|---|---|
| A whole build becomes `builds/<V>`. Its parent is V, its receipt names V, and the next open queues nothing | `test_a_whole_build_is_attached_as_the_build_of_its_version_commit_and_leaves_the_queue` |
| The ref exists with a whole build: kept, and ours is discarded | `test_a_second_whole_build_of_the_version_keeps_the_first_and_is_discarded` |
| The ref names another version's build, or V itself: `build.wrong_version`, and the ref is unchanged | `test_a_build_ref_naming_anything_but_a_whole_build_of_its_version_is_wrong_version_and_left_as_it_is` |
| The tag moved since the build: `build.wrong_version`, and nothing is written | `test_a_version_whose_tag_moved_since_its_build_is_wrong_version_and_nothing_is_written` |
| `output.missing` gives `build-failed/<V>/<ulid>`, `builds/<V>` stays absent, and a retry attaches | `test_a_build_missing_a_planned_output_is_recorded_as_failed_and_a_retry_attaches_a_whole_build` |
| `report/report.pdf` removed before attach: failed, and a retry attaches | `test_a_report_removed_from_the_job_directory_before_attach_is_never_attached` |
| A failed part is recorded as failed | `test_a_part_that_failed_is_recorded_as_failed_with_the_part_s_error` |
| A cancelled build writes no ref and stays queued | `test_a_cancelled_build_writes_no_ref_and_its_version_stays_queued` |
| Every entry evicted, job directories removed, then `git gc --prune=now`: the build of reused parts is still whole, and `outputs_present` still passes | `test_an_attached_build_of_reused_parts_stays_whole_after_every_entry_is_evicted_and_git_gc_prunes` |
| A large output goes to `<C>/large/` with a pointer in the tree. A missing large file is reported, and nothing is deleted | `test_a_large_output_is_installed_under_the_project_s_large_files_and_its_role_holds_a_pointer` |
| Killed before B1, between B1 and the ref, between the ref and B2, and after B2: no build or a whole one, and the retry gives exactly one `builds/<V>` | `test_an_attach_killed_at_each_step_leaves_no_build_or_a_whole_one_and_a_retry_succeeds` (4 cases) |
| `model.build` reports the attach in its payload | `api/test_build_tools.py::test_a_saved_version_builds_through_a_job_into_its_receipt_through_the_real_tools` |

## Verified against a copy of the real record

A copy of `tests/fixtures/lamp-fdm` was saved as 0.1.0 by `project.save_support.world(lamp=True)`. The scratch run is not in the tree.

1. **Real kernel.** The copy was built through `model.build`, the job service and the provider host, with the real `benchhand_kernel` CadQuery provider from the environment that `task kernel-env -- cadquery` builds. The job succeeded with every part `built` and `assembly: built`. The provider runs as a `system` provider, so `env/lock.txt` is `output.missing` (`build.environment_unlocked`), as on main. Attach recorded `build-failed/<V>/<ulid>` with `attach.outcome: failed`. The commit's parent is V, and its tree is `build-failed.json`, `receipt.json` and `checks.json`. The log lists `output.missing` first. No `builds/` ref was written, the next open queued nothing, and `git fsck` was clean.
2. **In-process kernel with a launch record**, as in `test_build_lock.py`, on a fresh copy. The first build was `attached`: its commit's parent is V, with 29 tree entries (the receipt, the checks and 27 outputs). A second build reused every part and got `kept` with `build.attach_kept`, on the same commit. Then all 6 part-cache entries were evicted, `.benchhand/tmp/` was removed and `git gc --prune=now` was run. `attached_build` still read the build whole, with all 27 outputs at their sha256, and `git fsck` was clean.

## Departures

- **A removed `report.pdf` gives `build.evidence_missing`, not `output.missing`.** The file is removed after the receipt, so the receipt still lists it, and the credit check finds it missing. Removing it before the measurement would give `output.missing` (untested here).
- **A failed attach keeps the job's status.** A build recorded under `build-failed/` still ends as a `succeeded` job, as an `output.missing` build did before. The payload's `attach.outcome: failed` says so. Only a refused attach, such as `build.wrong_version`, fails the job.
- **Attach doesn't settle a pending save first.** Unlike a worktree mutator (§5, FI-7), it writes no worktree state, as the part cache's store doesn't.

## Known gaps

- `outputs_present` and `version.verify` don't read `<C>/large/` yet. `attached_build` is the only reader of a pointer. Release composition (M4.6) and GC of `<C>/large/` and its pins (M5.2) come later.
- A build that stops with a finding instead of a `BuildDone`, such as `build.path_refused`, records nothing, and the version stays queued.
- Two worktrees with the large-file threshold lowered (C-07) and the capability snapshot (Q2 (a)) from §14's M4.3 row aren't covered here.
- If the job's cancel flag can be set after its commit gate passed (untested), attach is skipped too: the whole build stays unattached and is built again, never wrongly attached.
