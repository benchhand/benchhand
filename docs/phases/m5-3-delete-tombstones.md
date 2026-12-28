<!--
SPDX-FileCopyrightText: 2026 Sjors Robroek

SPDX-License-Identifier: MPL-2.0
-->

# M5.3: Delete, tombstones and `release.withdraw`

Bead bhn-dvcjf.3. Design-v8.7 §5 Delete (RI-7, VI-RI7, V7-11, V7-12), §3 and §14 M5.3. M4.6 (`release.compose`, #1455) and M5.2's sweep of gone worktrees were on main first.

## What landed

- **`version.delete(version, tag_object)`** (`project/delete.py`, tool `version.delete`). It runs under the project lock, on the project the session bound: a folder that holds another project now gives `project.stale_open` before any sweep or write. `tag_object` is the tag object `version.list` or `version.save` gave the caller, so the call acts on that one object.
  - It runs the sweep of gone worktrees first. A sweep that stops on a root it can't read gives `delete.worktree_unreadable`, and so does a `head`, `intent` or `pending-save` ref that names no commit.
  - It settles every tombstone as open does. Then, when `<P>/deleted/<tag_object>` holds a tombstone of that version, an earlier run deleted it: D1 gets B2 again and the reply is that tombstone, so a retry after a lost reply or a kill returns the first reply and never deletes a tag that a fetch brought since.
  - It refuses a version with no live tag (`delete.version_unknown`), one whose live tag holds another tag object than `tag_object` (`delete.tag_moved`), a released one (`delete.released`) and one with `<P>/release-pending/<semver>` (`delete.pending`, naming the pending ref and its commit). It also refuses, with `delete.pending` naming the worktree, a version that any worktree's `head` names, or whose commit is a parent of an `intent` or `pending-save` record commit. Those are the roots GC reads, so a save that a kill left in worktree A is finished by A's next open, and worktree B can't delete its version.
  - **D1.** It writes the `store/tombstone` blob and creates `<P>/deleted/<tag-object-oid>` create-only: B1, the ref, B2. The tombstone records the version, its tag's exact name, its tag object, its version commit, its build commit or null, the time, and the manifest's `previous` and `merged` edges.
  - **D2.** It deletes the version tag by a matching delete while the tag still holds that tag object, then B2. A tag that holds another object by then stays, and no D3 follows.
  - **D3.** It deletes `<P>/builds/<V>` the same way while the ref still holds the build commit and no live tag, read again then, still peels to the version commit, then B2. A tag another tombstone holds is live here, and so is the version commit of a tombstone whose D1 the settling couldn't sync.
  - A ref that moved since the delete read it counts as done and is left as it is.
- **Open** (`project/tombstones.py` `settle`, under the project lock). First, B2 of D1 runs again for every tombstone; a failed sync is a warning, leaves both refs, and keeps that version commit's build from every tombstone of the pass. Then, for each tombstone whose D1 synced, `refs/tags/<tag_name>` and the build ref are each deleted while they still hold the recorded object. An absent ref has its delete's B2 run again. A tag that holds another object stays, and so does the build: no D3 follows. A build ref stays while a live tag, read again just before the build's delete, still peels to the version commit; only a tag whose tombstone's D1 synced in this pass isn't live. A tombstone that can't be read, or whose ref isn't exactly `<P>/deleted/<tag_object>` of its record, is a warning, and no refs are settled.
- **Readers hide a deleted version.** `versions.saved_versions` and `versions.project_versions` skip an own tag whose object has a tombstone (`versions.tombstoned`), one whose blob reads and whose `tag_object` is the ref's key. So `version.list`, the build queue, attach, restore, release and the next save's `previous` don't see it, even when a fetch brings the same object back. A tag of the same name with another object, as another clone makes it, is a version of its own. `release.prepare` still gives `release.version_deleted` for a deleted name that no live tag holds, matched against the tombstone's exact `tag_name` or `version`. A save retried by its `op_id` after its version was deleted is `save.result_stale` with `published: false`.
- **`release.withdraw(version, pending_commit)`** (`release/withdraw.py`, tool `release.withdraw`). `pending_commit` is the approval's commit, as `release.approve` gave it. Under the project lock it deletes `<P>/release-pending/<semver>` by a matching delete while it names that commit, then B2. A pending ref that names another commit gives `release.pending_moved` and stays. With nothing pending it gives `release.not_pending`, also on a retry after the first call withdrew it, and with a release tag in place `release.released`.
- **Contracts.** `version/delete` and `release/withdraw`, each new at 0.1.0. `store/tombstone` moves to 0.2.0 with a required `tag_name`, and `version/list` and `serve/versions` to 0.2.0 with each version's `tag_object`; each was in a release candidate. The delete codes are in `codes/delete.py`, and `release.not_pending` and `release.pending_moved` are in `codes/release.py`. Both tools are `write` and destructive. A refusal from either is an `error` with the core's finding, as `version.restore` returns its own, since a `refused` envelope needs a next action and neither has a fixed one.

## Acceptance

The tests are in `packages/benchhand-core/tests/project/test_delete.py` and `tests/release/test_release_delete.py`. Each fails on origin/main (d2df6b491): both modules stop at collection, because `benchhand_core.project.delete` doesn't exist there.

| Acceptance | Test |
|---|---|
| A kill after D1 and one after D2 are each settled on open, ref by ref | `test_delete.py::test_a_kill_after_d1_and_one_after_d2_are_each_settled_on_open_ref_by_ref`, once per point; it also checks that a rerun gives the same tombstone |
| Readers hide the tag while a kill after D1 leaves it in place | `test_delete.py::test_before_the_open_settles_it_a_tombstoned_tag_is_hidden_from_every_reader` |
| A re-fetched copy of the deleted tag object stays hidden | `test_delete.py::test_a_re_fetched_copy_of_the_deleted_tag_object_stays_hidden` |
| A tag of the same name made by another clone is visible after fetch | `test_delete.py::test_a_tag_of_the_same_name_made_by_another_clone_is_visible_after_fetch` |
| A delete racing a release ends with exactly one of them done | `test_release_delete.py::test_a_delete_that_takes_the_lock_before_a_racing_approval_ends_with_only_the_delete_done` and `test_a_delete_racing_an_approval_that_takes_the_lock_first_is_delete_pending_until_the_compose_releases_it` |
| V7-11: worktree A killed after §12 step 1; a delete from B gives `delete.pending` naming A, and A's reopen finishes its save | `test_delete.py::test_a_save_killed_after_step_1_in_worktree_a_is_delete_pending_from_b_and_a_s_reopen_finishes_it` |
| A pending release gives `delete.pending` until `release.withdraw` | `test_release_delete.py::test_a_pending_release_is_delete_pending_until_release_withdraw_clears_it` |
| A pending release gives `delete.pending` until a compose, then `delete.released` | `test_release_delete.py::test_a_delete_racing_an_approval_that_takes_the_lock_first_is_delete_pending_until_the_compose_releases_it` |
| V7-12: 1.0.0, 1.1.0 and 1.2.0 tag only, 1.1.0 deleted, `git gc --prune=now`: the tombstone still links 1.2.0 to 1.0.0 | `test_delete.py::test_a_deleted_version_s_tombstone_still_links_its_line_after_git_gc_prune_now`; it also checks that the gc dropped 1.1.0's commit |
| The version a worktree's head names isn't deleted | `test_delete.py::test_the_version_a_worktree_s_head_names_is_delete_pending_naming_that_worktree` |

A race holds one side at a pause point inside the project lock, in a forked process. The other side runs in a thread of the test and waits on the lock. Either way it waits, so each order ends the same way.

`packages/benchhand/tests/api/test_server_tools.py`, `test_cli_debug_call.py` and the f01 seeds list both tools. F06 has them in the `release` and `version` families and its outcome map. F08 lists them as unseeded: they write only refs, and on the fuzz seed both stop before any write.

## Verified against a copy of the real record

A copy of `tests/fixtures/lamp-fdm` was put in `<repo>/lamp-fdm`, opened with `init`, and committed. Every other step went through `benchhand debug call --json --project <copy>`. The machine library was an empty folder. The scratch files aren't in the tree.

1. `version.save` with `version` 1.0.0, 1.1.0 and 1.2.0, each after an edit of `spec.md`, gave `ok` with `git.branch_skipped`: three tag-only versions. `version.list` gave each version's `tag_object`.
2. `version.delete` of 1.1.0 with 1.0.0's tag object gave `error` with `delete.tag_moved`, and nothing changed.
3. `version.delete {"version": "1.1.0", "tag_object": <1.1.0's>}` gave `ok`. The tombstone ref was `refs/benchhand/<P>/deleted/01cc5c3f…`, 1.1.0's tag object, and its record has `tag_name` `v1.1.0` and `build_commit` null. A second call, by `v1.1.0` with the same tag object, gave the same payload. `xv1.1.0` gave `delete.version_unknown`, and a call without `tag_object` gave `chain.validation.argument_invalid`.
4. `release.withdraw` of 1.0.0 with a commit nothing approved gave `error` with `release.not_pending`.
5. `git tag` listed `v1.0.0` and `v1.2.0`. After `git gc --quiet --prune=now`, `git cat-file -t` of 1.1.0's tag object failed, and the retry of step 3 still gave the same payload.
6. `release.prepare {"version": "1.1.0"}` gave `refused` with `release.version_deleted`. `git fsck` reported no error.

## Decided where the design is open

- **What "names" a version.** A `head` ref names it when it targets the version commit. An `intent` or `pending-save` ref names it when its record commit has the version commit as a parent. Each record commit holds the commits it runs between as parents, and GC reads them as roots the same way. The records aren't parsed, so a record benchhand can't read still keeps its version.
- **The version the last save made can't be deleted** until the worktree's head moves, as by a later save or a restore. The design's head rule says so. The message names the worktree.
- **A rerun after a kill or a lost reply** names the same `tag_object`, finds its tombstone and returns it, whatever tag holds the name now. A name matches a tombstone only as its exact semver or tag name.
- **The tag lookup on open** reads the tag name from the tombstone, so the delete's barrier runs again for it after `git gc` has dropped the tag object.
- **`release.withdraw` after a release tag** gives `release.released` and leaves any pending ref for open, which settles an issued release.

## Departures

- **Refusals are `error`, not `refused`.** The envelope's `refused` needs a next action, and for `delete.pending` the action depends on what names the version.
- **The race is between delete and `release.approve`.** Approve is the step that creates the pending ref under the lock. `release.compose` only issues what approve stored, so the delete is refused by then.

## Review round 1 (GPT r1 on 1d560f35)

Each regression below fails on 1d560f35, run there with the new call shape (the extra argument dropped).

| Finding | Regression |
|---|---|
| A delete retry can delete another clone's replacement | `test_delete.py::test_a_delete_retried_after_a_lost_reply_deletes_nothing_a_fetch_brought_since`, `test_a_delete_bound_to_one_tag_object_refuses_the_tag_another_clone_made_under_its_name` |
| A withdraw retry can withdraw a newer approval | `test_release_delete.py::test_a_withdraw_retried_after_a_newer_approval_was_stored_leaves_that_approval_pending` |
| A bound session can delete from a replacement project | `packages/benchhand/tests/api/test_server_replay.py::test_an_agent_whose_project_folder_now_holds_another_project_deletes_nothing` |
| Recovery can remove the build of a live replacement tag | `test_delete.py::test_the_open_keeps_a_build_that_another_live_tag_object_of_the_same_commit_still_needs` |
| Replay removes refs before D1 is durable, and skips the barrier for absent refs | `test_delete.py::test_the_open_syncs_the_tombstone_again_before_it_removes_the_refs_it_protects`, `test_the_open_runs_the_delete_barrier_again_for_a_tag_a_killed_delete_removed` |
| A save retry can report a tombstoned version as published | `test_delete.py::test_a_save_retried_after_its_version_was_deleted_is_result_stale_and_not_published` |
| A suffix match can report a delete that never happened | `test_delete.py::test_a_deleted_version_is_matched_by_its_exact_names_only_after_its_tag_object_is_pruned` |
| Readers and recovery disagree on a tombstone's object | `test_delete.py::test_a_tombstone_under_another_tag_object_s_key_hides_and_deletes_nothing` |

The review's test gap is closed for withdraw after a killed compose, on a handle opened before the kill: `test_a_withdraw_after_a_compose_killed_with_its_zip_linked_keeps_the_zip_byte_for_byte` and `test_a_withdraw_after_a_compose_killed_after_its_tag_is_release_released_and_leaves_all_for_the_open`. The delete and approve race tests still open the competing handle inside the race.

## Review round 2 (GPT delta review on 1d560f35+332a6bbd)

Each regression below fails on 332a6bbd.

| Finding | Fix | Regression |
|---|---|---|
| A withdraw retry can delete an identical re-approval made in the same second | The approval commit's message carries a nonce, a new ULID (`release/approve.py`) | `test_release_delete.py::test_a_withdraw_retried_after_an_identical_re_approval_in_the_same_second_leaves_it_pending` |
| One tombstone can remove a build another tombstone's failed D1 still protects | D1 is synced for every tombstone first; a tag stops being live only once its own D1 synced, and a failed D1 keeps its version commit's build (`project/tombstones.py` `settle`) | `test_delete.py::test_a_tombstone_whose_d1_sync_fails_keeps_its_build_from_every_other_tombstone_of_the_open`, once with B's tag left and once without |
| D3 used a live-tag scan taken before a same-commit replacement arrived | D2 that finds another object under the tag skips D3, and D3 reads the live tags again | `test_delete.py::test_the_open_keeps_the_build_of_a_same_commit_tag_that_replaced_the_deleted_one_during_its_d1_sync` |
| A tombstone below a noncanonical ref, such as `deleted/archive/<A>`, drove a delete | A record is accepted only under exactly `tombstone_ref(project_id, tag_object)` (`versions.tombstone_key_matches`) | `test_delete.py::test_a_tombstone_moved_below_the_canonical_ref_deletes_nothing_and_is_record_invalid` |

A tag of the same name that another clone made now also keeps the deleted version's build, since D3 no longer follows a D2 that finds another object. That keeps data when in doubt; a later retention pass can drop it.

## Known gaps

- **The CLI has no `benchhand delete` or `benchhand withdraw`.** Both are MCP tools only. The design names no CLI command for them.
- **Fetch and push rules are M6.1.** The tests fetch with plain `git fetch` refspecs.
- **`benchhand verify` doesn't list untagged zips yet.** A zip composed from a withdrawn approval stays in `exports/` as the design says, but verify's list is a later bead.
- **Fault injection (ENOSPC, EIO) for the tombstone** is M5.5.
