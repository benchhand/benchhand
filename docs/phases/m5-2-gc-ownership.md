<!--
SPDX-FileCopyrightText: 2026 Sjors Robroek

SPDX-License-Identifier: MPL-2.0
-->

# M5.2: GC ownership

Bead bhn-dvcjf.2. Design-v8.7 §9 (Ownership, Roots) and §14 (M5.2) [C-07, RI-8]. It builds on M4.3's large files under `<C>/large/` (`docs/phases/m4-3-attach.md`), which named "GC of `<C>/large/` and its pins (M5.2)" as later work.

## Already on main

- Open step 4 removes a `tmp/job-<ulid>/` whose owner process is gone and keeps one whose owner runs (`jobs/staging.py`, bead bhn-ni4ib.8).
- The sweep of gone worktrees, with `gc.root_unreadable` when a root of it can't be read (`project/sweep.py`), and draft and result retention (`project/retention.py`).
- Part-cache eviction (`kernel/part_cache.evict`, M3.10).
- Nothing removed a file under `<C>/large/`, and no pin existed: no contract, no writer, no reader.

## What landed

- **`store/live-job-pin`** (version 0.1.0, provisional): `<C>/pins/<job-ulid>.json` holds the job's ULID, its owner process as `store/job-owner` records it, and the sha256 of each large file the job will point to, at most 10,000.
- **`project/pins.py`**: `pin_large` writes a job's pin whole (a synced temporary file renamed into place), under the project's store lock that gc holds from its reading of the pins through its last delete, and only once each file it names is a regular file under `<C>/large/`; otherwise `MissingLargeError` names the missing files and nothing is written. `unpin_large` removes it. `read_pins` judges each pin's owner by a job directory's rules, now public as `jobs.staging.judge_owner_record`. An owner that runs, or that can't be judged here (another host, no start identity), makes the pin live. A pin that isn't its contract, or isn't named after its job, can't be read.
- **`project/gc.py`**, `collect(store, project_id)`, under the project's store lock, from any worktree:
  1. It reads every root before it deletes anything. Every ref each live worktree sees names a commit, its tags peeled: the common dir's refs, each worktree's own refs and its `HEAD`, read by `retention.live_worktree_refs`, which draft retention shares. Every commit reachable from one, its whole history, that is a build tree (`receipt.json` and `checks.json` at its root) is walked, and each `store/large-pointer` blob names a file to keep. Then each live pin names more. A ref or `HEAD` that can't be read or names an object the store lacks, a symbolic ref that can't be resolved, a parent the store lacks below a commit that is no shallow boundary, a pin that can't be read, or a `large/` folder that is a link or can't be listed gives `gc.root_unreadable`, and nothing is deleted.
  2. The sweep of gone worktrees.
  3. It removes a regular file `<C>/large/<sha256>` that no root names, has one link and was last written over 24 h ago (ADR-0026 cut 6), and an `.attach-*` temporary file of that age, which only a killed attach leaves.
  4. It removes each stale pin. After the lock is released, eviction runs over the whole part cache.
- **`benchhand gc [--project PATH] [--json]`** (bead bhn-4u4ii) runs `collect` as the admin tool `gc.collect` (`store/gc`, provisional), under the same store lock. It is CLI-only: no MCP tool sweeps the store. The envelope is `ok` with a count for each area (gone worktrees, large files, stale pins, and the part cache's evicted, swept and unremoved folders) and a `worktree.gone_cleared` finding for each cleared worktree. `gc.root_unreadable` and `storage.busy` are `error` envelopes that deleted nothing, and a write that a full disk or a failed sync stopped is `error` with `publication: not_published`. Its tests are `packages/benchhand/tests/test_cli_gc.py`.
- `.benchhand/recovered/`, a pending release's ref and every ref but a gone worktree's are never touched.

## Acceptance

The tests are in `packages/benchhand-core/tests/project/test_gc.py`. "On origin/main" is that module copied into a scratch worktree at d2df6b49. The whole module fails to import there (no `project.gc`). The column gives what each test does once the missing imports are stubbed out.

| Acceptance | Test | On origin/main |
|---|---|---|
| Opening a second server leaves a live job's directory alone | `test_a_second_open_leaves_a_live_job_s_directory_alone` | passes: Open step 4 already keeps it (bhn-ni4ib.8); a guard |
| An unreadable root stops the sweep | `test_an_unreadable_root_stops_gc_and_deletes_nothing` (a ref naming a missing object, a pin that breaks its contract, `large/` a link, a symbolic ref that can't be resolved, a shallow clone lacking a parent below no boundary, a linked worktree's `HEAD`), with its control `test_with_every_root_readable_gc_clears_a_gone_worktree_and_an_old_unnamed_file` | fails: no gc; the last three fail at 2060ca30 too |
| A build another worktree holds, by its detached `HEAD` or a ref only it sees, keeps its large files | `test_a_build_another_worktree_holds_keeps_its_large_files`, with its control `test_with_its_build_ref_gone_and_nothing_else_holding_it_a_build_s_large_files_go` | fails: no gc; fails at 2060ca30 |
| A build deep in a branch's history keeps its large files | `test_a_build_deep_in_a_branch_s_history_keeps_its_large_files` | fails: no gc; fails at 2060ca30 |
| A pin written while gc runs never reserves a file gc removed | `test_a_pin_written_while_gc_runs_never_reserves_a_file_gc_removed` | fails: no pins; fails at 2060ca30 |
| A fresh large file under `<C>/large/` survives | `test_a_large_file_under_a_day_old_or_with_a_second_link_is_kept` | fails: no gc |
| A gc run from a linked worktree keeps a blob that a live-job pin from another worktree names [C-07] | `test_a_gc_from_a_linked_worktree_keeps_an_old_large_file_a_live_job_pin_from_another_worktree_names`, `test_a_pin_whose_owner_is_gone_is_removed_and_keeps_nothing` | fails: no pins |
| `recovered/` survives every sweep | `test_recovered_slots_survive_an_open_gc_and_draft_retention` | the open and retention parts pass; the gc part fails: no gc |
| A pending release survives every sweep | `test_a_pending_release_and_its_build_s_large_files_survive_every_sweep` (heavy tier, 1.8 s) | fails: no gc |
| The ported `test_collect.py` cases | `:181` the second link and the young file; `:215` the unreadable root (above); `:435` `test_no_interleaving_of_an_attach_and_gc_loses_a_large_file` (heavy tier, 1.6 s) | fail: no gc |

## Verified against a real record

A clone of this repository (349 refs, 2,699 commits, a linked worktree) with the `lamp-fdm` fixture opened as a project in it: `large_roots` walked every ref of both worktrees and the whole history in 98 ms, found every root readable, and `collect` removed nothing. The two lamp tests run the real build, attach, approve and compose path with the large-file threshold lowered to 4 KiB.

## Not done

- **No job writes a pin yet.** On main, a job names a `<C>/large/` file only in attach, which holds the store lock that gc takes, so no window needs one. `pin_large` is the writer the job calls once a job points to a large file outside the lock.
- **Part-cache entries aren't roots.** An entry holds its own bytes, never a pointer into `<C>/large/` (`kernel/part_cache.py`). An entry that later gains pointers loses nothing worse than a miss (C-07: an absent blob is a miss), but gc must then read them.
- **A pin's "the job ends" rule** is the job's own `unpin_large`; gc removes a pin only once its owner process is gone, not on the journal's final status.
