<!--
SPDX-FileCopyrightText: 2026 Sjors Robroek

SPDX-License-Identifier: MPL-2.0
-->

# M4.3: attach, `build-failed` and retry

Bead bhn-hdcaj.3. Design-v8.7 §5 Attach, §3 Large files and §9 Part cache (Binding). M4.3a (#1366, `env/lock.txt`) and M4.3b (#1338, the reused print files) landed first.

## What attach guarantees

`kernel/attach.py` runs at the end of every `model.build` job of every part, under the project's store lock.

- **Only a whole build is attached.** A build is whole when no part failed, nothing stopped it, `outputs_present` is `pass`, and its job directory still holds the build its receipt lists, as `jobs.result` credits it (`credited_receipt`, which also gives the sha256 of the receipt bytes it checked). The version's tag must still name the commit the build read. Otherwise the result is `build.wrong_version`, and nothing is written.
- **An existing ref is judged first.** Under the lock, and before any file of this build is installed, an existing `builds/<V>`, direct or symbolic, is checked whole (`attached_build`). It must be a direct ref to a commit whose only parent is V. That commit's `checks.json` must be a `store/checks` document of V, and its one `outputs_present` must pass and find only outputs the receipt lists. Each output the receipt lists must be in the tree, or be a large file whose bytes match. The tree must hold nothing else. A whole build of V is kept, and this build is discarded: the outcome is `kept`, with `build.attach_kept`. B2 runs on the ref again, in case the run that made it died before its own B2. Anything else is `build.wrong_version`. The ref and any file it misses stay as they are, so a retry never fills in a missing large file.
- **Only the validated receipt is committed.** Attach reads `receipt.json` once more. Its bytes must be the ones the credit check read. Then attach holds `checks.json` and every listed output to that receipt. A receipt replaced after the check is `build.output_changed`, and the build is recorded as failed.
- **The build commit.** Its tree holds `receipt.json`, `checks.json` and each output at its role. Its only parent is V. Then B1 runs, `refs/benchhand/<project-id>/builds/<V>` is created create-only, and B2 runs. Every output, a reused part's included, is a blob of that tree, so the build doesn't depend on the part cache or the job directory.
- **Large outputs.** An output of 50 MB or more becomes `<C>/large/<sha256>`. Attach writes it as a synced temp file and links it into place, which never replaces an entry, then syncs `large/` before it writes the commit. An entry already there with those bytes is kept. Any other entry is `build.large_occupied`: it stays as it is, and nothing is attached. The tree holds a `store/large-pointer` blob at that role. Attach reads a pointer back strictly, so a quoted `size` isn't one, and within a fixed bound.
- **Failure.** A build that isn't whole becomes a commit whose parent is V. It holds `build-failed.json` (`store/build-failed`: the findings that say why) and, when the job wrote them, `receipt.json` and `checks.json`. The ref is a new `<P>/build-failed/<V>/<ulid>`. `builds/<V>` stays free. Open no longer queues the version, and the next `model.build` retries it.
- **A recorded failure fails the job.** The job's failure report keeps the payload with `attach.outcome: failed` and the findings that say why, such as `output.missing`, followed by `chain.job.not_succeeded`. A failed job's key starts a fresh run, so the same call under the same key builds again. A build whose `outputs_present` isn't `pass` is therefore never a succeeded job, and nothing credits it (`docs/contract/jobs.md`, "A build's attach and its job's status").
- **Cancel and partial builds.** A job that accepted a cancel writes nothing, and the next open queues the version again. A build of some parts is never attached.
- **Crashes.** Until the ref exists, the build's objects are loose and no ref names them, so the next open queues V again. Once the ref exists, B1 has already synced every object it names. A retry then gets `kept`.
- **The payload.** `model/build` 0.4.0 adds `attach {outcome, ref, build_commit}`, and an `if` binds the outcome `failed` to a `build-failed/` ref and `attached` or `kept` to the `builds/` ref. A refused attach adds its error to the job and fails it.
- **Open's key.** The build that Open starts for a queued version is keyed `open-attach:<version>`, no longer `open-build:<version>`. An open therefore never replays a succeeded job from before attach existed for a version that has no `builds/<V>`.

## Acceptance

The tests are in `packages/benchhand-core/tests/kernel/test_attach.py` unless a row names another file. Each one fails on main, where `kernel.attach` doesn't exist. Each row marked r1 is a regression of PR #1381's first review, and fails on 3047028c.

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
| r1: the ref names an unlocked build's receipt, checks and listed outputs, or a whole build plus one more file: `build.wrong_version`, and the ref is unchanged | `test_a_build_ref_naming_a_commit_that_isn_t_a_whole_build_of_its_version_is_wrong_version_and_left_as_it_is` (2 cases) |
| r1: a large file missing from the attached build and a retry with the same bytes: `build.wrong_version`, the same ref, and the file stays missing | `test_a_retry_never_fills_in_a_large_file_missing_from_the_attached_build` |
| r1: the receipt replaced, and the PDF removed, between the credit check and the locked copy: failed with `build.output_changed`, and no `builds/<V>` | `test_a_receipt_replaced_after_the_credit_check_is_never_the_one_attached` |
| r1: a symbolic `builds/<V>`: `build.wrong_version`, never an assertion | `test_a_build_ref_naming_anything_but_a_whole_build_of_its_version_is_wrong_version_and_left_as_it_is` |
| r1: an occupied large-file slot with other bytes: `build.large_occupied`, and the file is unchanged | `test_a_large_file_slot_holding_other_bytes_is_reported_and_never_overwritten` |
| r1: a pointer whose `size` is a string isn't a whole build | `test_a_large_pointer_whose_size_is_a_string_isn_t_a_whole_build` |
| r1: a build with no lock fails its job, keeps its failed attach and writes no `builds/<V>`. With the lock, the same call under the same key starts a new job, which attaches | `api/test_build_tools.py::test_a_build_recorded_as_failed_fails_its_job_and_the_same_key_builds_again_once_the_lock_is_there` |
| r1: a succeeded `open-build:<version>` job from before attach, with no ref: the next open starts an `open-attach:<version>` job, which attaches | `benchhand/tests/api/test_server_build.py::test_a_build_an_open_started_before_attach_existed_is_never_replayed_and_the_version_is_attached` |

## Verified against a copy of the real record

A copy of `tests/fixtures/lamp-fdm` was saved as 0.1.0 by `project.save_support.world(lamp=True)`. The scratch run is not in the tree.

1. **Real kernel, launched as a `system` provider: `build-failed`, as expected.** The copy was built through `model.build`, the job service and the provider host, with the real `benchhand_kernel` CadQuery provider from the environment that `task kernel-env -- cadquery` builds. Every part was `built`, with `assembly: built`. That lane listed the environment as a `system` provider. A `system` launch carries no environment the host built (`providers/host.py`, `_starter`), so M4.3a withholds `env/lock.txt`: `build.environment_unlocked` names the provider, and the role is `output.missing` (`kernel/build_lock.py`). `outputs_present` therefore fails, and attach recorded `build-failed/<V>/<ulid>` with `attach.outcome: failed`. This is the designed outcome, not a bug: a build can't be credited with a lock of an environment nobody can name. The commit's parent is V, and its tree is `build-failed.json`, `receipt.json` and `checks.json`. No `builds/` ref was written, the next open queued nothing, and `git fsck` was clean. Under this fix the job of that build fails too.
2. **Real kernel in environments the host built: attached.** This was a rerun of the copy through `ProviderHost`, `HostKernel`, `build_version` and `attach`. Both kernels, `kernel-cadquery` and `kernel-build123d`, were `uv` providers, which the host's `EnvironmentBuilder` built from the shipped `providers/kernel/manifests/locks/*.txt`. The four workspace pins those locks hold at the unpublished placeholder (`benchhand-kernel`, `benchhand-provider`, `benchhand-sdk`, `benchhand-contracts`) were left out of the lock. The provider reached them through a `.pth` file the launch wrapper wrote into the built environment, so that `benchhand_kernel`'s isolated (`-I`) workers find them too. An installed host would take them from a release's wheelhouse instead. Every part was `built`, with `assembly: built`, and `outputs_present` passed. `env/lock.txt` has a section for each provider, with its environment key, interpreter 3.12.15 and platform `linux-aarch64`. Attach wrote `builds/<V>`, whose commit's parent is V. `attached_build` read it whole, with 27 outputs. The next open queued nothing, and `git fsck` was clean. The scratch script isn't in the tree.
3. **In-process kernel with a launch record**, as in `test_build_lock.py`, on a fresh copy. The first build was `attached`: its commit's parent is V, with 29 tree entries (the receipt, the checks and 27 outputs). A second build reused every part and got `kept` with `build.attach_kept`, on the same commit. Then all 6 part-cache entries were evicted, `.benchhand/tmp/` was removed and `git gc --prune=now` was run. `attached_build` still read the build whole, with all 27 outputs at their sha256, and `git fsck` was clean.

## Departures

- **A removed `report.pdf` gives `build.evidence_missing`, not `output.missing`.** The file is removed after the receipt, so the receipt still lists it, and the credit check finds it missing. Removing it before the measurement would give `output.missing` (untested here).
- **M3.8's build condition over a build that isn't whole reads `unknown`.** Such a build's job fails now, and the build facts read only a succeeded build. Before, a build whose `outputs_present` failed was a succeeded job, and the shipped condition read `fail` over it. The lead approved this change in meaning.
- **The fixture providers' launches are recorded in a fixed environment.** The fixture kernels are `system` providers, which run in no environment the host built, so without one every build of every part would fail its job. `tests/launch_support.py` records each launch in an environment of a fixed key, and `test_server_build.py` does the same. Both leave the process and its command unchanged. `test_server_build.py` also lists the same fixture as `kernel-build123d`, which the print export goes to. Its topology test builds the cantilever's one part, since that version has no assembly and its flow leaves `outputs_present` out, so a build of every part is never whole.
- **Attach doesn't settle a pending save first.** Unlike a worktree mutator (§5, FI-7), it writes no worktree state, as the part cache's store doesn't.

## Known gaps

- `outputs_present` and `version.verify` don't read `<C>/large/` yet. `attached_build` is the only reader of a pointer. Release composition (M4.6) and GC of `<C>/large/` and its pins (M5.2) come later.
- A build that stops with a finding instead of a `BuildDone`, such as `build.path_refused`, records nothing, and the version stays queued.
- Two worktrees with the large-file threshold lowered (C-07) and the capability snapshot (Q2 (a)) from §14's M4.3 row aren't covered here.
- If the job's cancel flag can be set after its commit gate passed (untested), attach is skipped too: the whole build stays unattached and is built again, never wrongly attached.
