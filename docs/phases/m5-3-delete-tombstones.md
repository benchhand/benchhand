<!--
SPDX-FileCopyrightText: 2026 Sjors Robroek

SPDX-License-Identifier: MPL-2.0
-->

# M5.3: Delete, tombstones and `release.withdraw`

Bead bhn-dvcjf.3. Design-v8.7 §5 Delete (RI-7, VI-RI7, V7-11, V7-12), §3 and §14 M5.3. M4.6 (`release.compose`, #1455) and M5.2's sweep of gone worktrees were on main first.

## What landed

- **`version.delete(version)`** (`project/delete.py`, tool `version.delete`). It runs under the project lock.
  - It runs the sweep of gone worktrees first. A sweep that stops on a root it can't read gives `delete.worktree_unreadable`, and so does a `head`, `intent` or `pending-save` ref that names no commit.
  - It settles every tombstone as open does, so a rerun after a kill finishes the delete and returns the first reply.
  - It refuses a version with no live tag (`delete.version_unknown`), a released one (`delete.released`) and one with `<P>/release-pending/<semver>` (`delete.pending`, naming the pending ref). It also refuses, with `delete.pending` naming the worktree, a version that any worktree's `head` names, or whose commit is a parent of an `intent` or `pending-save` record commit. Those are the roots GC reads, so a save that a kill left in worktree A is finished by A's next open, and worktree B can't delete its version.
  - **D1.** It writes the `store/tombstone` blob and creates `<P>/deleted/<tag-object-oid>` create-only: B1, the ref, B2. The tombstone records the version, its tag object, its version commit, its build commit or null, the time, and the manifest's `previous` and `merged` edges.
  - **D2.** It deletes the version tag by a matching delete while the tag still holds that tag object, then B2.
  - **D3.** It deletes `<P>/builds/<V>` the same way while the ref still holds the build commit, then B2.
  - A ref that moved since the delete read it counts as done and is left as it is.
- **Open** (`project/tombstones.py` `settle_tombstones`, under the project lock). For each tombstone, the tag that its tag object names and the build ref are each deleted while they still hold the recorded object. An absent ref, or one that holds another object, counts as done. A tombstone that can't be read is a warning, and its refs stay.
- **Readers hide a deleted version.** `versions.saved_versions` and `versions.project_versions` skip an own tag whose object has a tombstone (`versions.tombstoned`). So `version.list`, the build queue, attach, restore, release and the next save's `previous` don't see it, even when a fetch brings the same object back. A tag of the same name with another object, as another clone makes it, is a version of its own. `release.prepare` still gives `release.version_deleted` for a deleted name that no live tag holds.
- **`release.withdraw(version)`** (`release/withdraw.py`, tool `release.withdraw`). Under the project lock it deletes `<P>/release-pending/<semver>` by a matching delete, then B2. With nothing pending it gives `release.not_pending`, and with a release tag in place `release.released`.
- **Contracts.** `version/delete` and `release/withdraw`, each new at 0.1.0. `store/tombstone` was on main already. The delete codes are in `codes/delete.py`, and `release.not_pending` is in `codes/release.py`. Both tools are `write` and destructive. A refusal from either is an `error` with the core's finding, as `version.restore` returns its own, since a `refused` envelope needs a next action and neither has a fixed one.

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

A copy of `tests/fixtures/lamp-fdm` was put in `<repo>/lamp-fdm`, opened with `init`, and committed. Every other step went through `benchhand debug call --json --project <copy>`. The machine library was an empty folder, so each save warned `machine.not_found`. The scratch files aren't in the tree.

1. `version.save` with `version` 1.0.0, 1.1.0 and 1.2.0, each after an edit of `spec.md`, gave `ok` with `git.branch_skipped`: three tag-only versions.
2. `version.delete {"version": "1.2.0"}` gave `error` with `delete.pending`, naming this worktree's id, because its head names 1.2.0.
3. `release.withdraw {"version": "1.1.0"}` gave `error` with `release.not_pending`.
4. `version.delete {"version": "1.1.0"}` gave `ok`. The tombstone ref was `refs/benchhand/<P>/deleted/6d9000d9…`, the tag object of `v1.1.0`. Its record has `previous` 1.0.0 at `bf4a54d7…` and `build_commit` null. A second call, with `v1.1.0`, gave the same payload.
5. `version.list` listed 1.0.0 and 1.2.0, with 1.2.0's `previous` still 1.1.0. `git tag` listed `v1.0.0` and `v1.2.0`.
6. After `git gc --quiet --prune=now`, `git cat-file -t` of 1.1.0's commit `42d671b0…` failed, and `git cat-file -p` of the tombstone ref printed the same record.
7. `release.prepare {"version": "1.1.0"}` gave `refused` with `release.version_deleted`. `git fsck` reported no error.

## Decided where the design is open

- **What "names" a version.** A `head` ref names it when it targets the version commit. An `intent` or `pending-save` ref names it when its record commit has the version commit as a parent. Each record commit holds the commits it runs between as parents, and GC reads them as roots the same way. The records aren't parsed, so a record benchhand can't read still keeps its version.
- **The version the last save made can't be deleted** until the worktree's head moves, as by a later save or a restore. The design's head rule says so. The message names the worktree.
- **A rerun after a kill** settles the tombstone and returns it. A delete by name of a version whose tombstone holds it, and that has no live tag, gives the same `ok` reply, not `delete.version_unknown`.
- **The tag lookup on open** reads the tag name from the tag object itself. After `git gc` has dropped both, there is nothing to delete.
- **`release.withdraw` after a release tag** gives `release.released` and leaves any pending ref for open, which settles an issued release.

## Departures

- **Refusals are `error`, not `refused`.** The envelope's `refused` needs a next action, and for `delete.pending` the action depends on what names the version.
- **The race is between delete and `release.approve`.** Approve is the step that creates the pending ref under the lock. `release.compose` only issues what approve stored, so the delete is refused by then.

## Known gaps

- **The CLI has no `benchhand delete` or `benchhand withdraw`.** Both are MCP tools only. The design names no CLI command for them.
- **Fetch and push rules are M6.1.** The tests fetch with plain `git fetch` refspecs.
- **`benchhand verify` doesn't list untagged zips yet.** A zip composed from a withdrawn approval stays in `exports/` as the design says, but verify's list is a later bead.
- **Fault injection (ENOSPC, EIO) for the tombstone** is M5.5.
