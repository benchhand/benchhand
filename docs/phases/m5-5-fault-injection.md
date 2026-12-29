<!--
SPDX-FileCopyrightText: 2026 Sjors Robroek

SPDX-License-Identifier: MPL-2.0
-->

# M5.5: Fault injection for release, delete and GC

Bead bhn-dvcjf.5. Design-v8.7 §3 (What `published` means, VI-RI5), §5 Release and Delete and their kill tables, §9 Gone worktrees, and §14 M5.5. M5.3 (#1504), the release manifest and verify (#1455, #1487) and M5.2's gc were on main first.

## What landed

- **`WriteStopped`** (`project/write_stop.py`). It holds a write's finding and a typed `published`. `release.compose`, `version.delete` and `gc.collect` return one for an ENOSPC, an EIO or a failed sync. The finding is `store.sync_failed` for a ref's B2 and `store.write_failed`, a new code, for any other write. A zip that can't be written keeps `release.exports_unusable`.
- **`published` is read from the commit point's ref** under the lock, once the failure is caught, and never from the step that failed. For a release that ref is the release tag, and for a delete it's the tombstone. The gc sweep publishes nothing, so its value is always false.
- **Fixed on the way.** Each of these gave a wrong or missing `published` on main:
  - The B2 of the pending ref's delete after the release tag gave "isn't issued yet", and so did the B2 of D2 or D3 after the tombstone ("isn't deleted yet"). Each now gives `published: true`.
  - An object write or a B1 failure escaped `compose` and `version.delete` as an exception.
  - A failed B2 in the sweep escaped `gc.collect` as an exception. It now stops the collection before any large file is removed.
- **Fault points** `release.tagging` (the zip is synced and no tag object is written yet), `delete.recording` (before the tombstone blob) and `sweep.clearing` (before each delete of a gone worktree's ref). `ref.created` was there already.
- **The tools.** `version.delete` and `release.compose` give `error` with the finding. The finding's message says whether the release is issued or the version is deleted.

## Acceptance

Each test injects an `OSError` at a named fault point, or fails the `fsync` of the folder that a ref's B1 or B2 syncs. No test sleeps or checks a time.

| Acceptance | Test |
|---|---|
| ENOSPC and EIO before the release tag: `published: false`, no tag, the approval pending, `release.interrupted` on open, and a rerun tags the release with one zip in `exports/` | `release/test_release_faults.py::test_enospc_and_eio_before_the_release_tag_are_unpublished_and_a_rerun_tags_the_release` (zip, tag object and B1 cases) |
| ENOSPC and EIO after the release tag: `published: true`, the tag stands, and the open leaves nothing pending | `release/test_release_faults.py::test_enospc_and_eio_after_the_release_tag_are_published_and_the_open_leaves_nothing_pending` (the tag, the pending ref's delete and its B2), and `release/test_release_tag.py::test_a_release_tag_whose_sync_fails_keeps_the_pending_ref_until_its_sync_succeeds`, which now checks `published` |
| ENOSPC and EIO before the tombstone: `published: false`, the version, its tag and its build whole, and a rerun deletes it | `project/test_delete_faults.py::test_enospc_and_eio_before_the_tombstone_are_unpublished_and_leave_the_version_for_a_rerun` (blob, B1) |
| ENOSPC and EIO after the tombstone: `published: true`, every reader hides the version, the refs each kill-table row names are left, and the open settles them | `project/test_delete_faults.py::test_enospc_and_eio_after_the_tombstone_are_published_hide_the_version_and_the_open_settles_the_rest` (D1, D1's B2, D2's B2, D3's B2) |
| ENOSPC and EIO in a gc sweep: `published: false`, no large file removed, and the next gc clears the rest | `project/test_gc_faults.py::test_enospc_and_eio_in_the_sweep_are_unpublished_remove_no_large_file_and_the_next_gc_finishes` |

These tests port two prototype cases. `KT/storage/test_atomic.py:90-134` checks that a failure before the commit point publishes nothing and leaves no temporary file. `KT/storage/test_publication.py:358-389` checks that a full disk after the commit point keeps the version for a retry. The save cases are M2.8's.

Every case fails on origin/main (38f4818fb), 16 of 16, with only the `WriteStopped` type added there so the modules import. On main, compose and delete return a plain `Finding`, or raise `OSError`, and gc raises `RefSyncError` or ignores the new fault point. All 16 pass in each of 5 repeated runs.

## Verified against a copy of the real record

A copy of `tests/fixtures/lamp-fdm` was put in `<repo>/lamp-fdm`, opened with `init` and committed, and saved as 1.0.0, 1.1.0 and 1.2.0 tag only, with an empty machine library. The built code ran in a script. The scratch files aren't in the tree.

1. `delete_version` of 1.0.0, with the B2 fsync of `refs/tags` failing, gave `store.sync_failed` with `published` true. `git tag` listed `v1.1.0` and `v1.2.0`, before and after the next open.
2. `delete_version` of 1.1.0 with ENOSPC at `delete.recording` gave `store.write_failed` with `published` false, and both tags stayed.
3. Two refs of a gone worktree were written under a worktree id that no live worktree holds. `collect`, with the B2 fsync of the first failing, gave `store.sync_failed` with `published` false. The next `collect` gave `Collected` with `worktree.gone_cleared`.
4. `git fsck` reported no error.

## Decided where the design is open

- **`published` comes from the ref, not the failing step.** A step's own flag can't tell an early failure from a cleanup failure after the commit point. Under the lock, a release tag or tombstone that is there at the failure is this call's: compose and delete both stop with a refusal first when another one holds the name or key.
- **A failed delete of the pending ref after the tag** leaves the ref, or deletes it unsynced. The open treats it as the kill table's last row.

## Departures

- **`published` is typed in the core, not in the tool payload.** `version.save` carries it in `VersionSaveStopped`. The `release/compose` and `version/delete` contracts have no error payload yet, so their replies state it in the finding's message. Adding the payload is a contract bump and is left to its own bead.
- **Faults are injected exceptions, not SIGKILL.** The kill rows of the release and delete tables are M4.6's and M5.3's kill tests, which already kill a forked process at each pause point.

## Known gaps

- **No CLI runs `gc.collect` yet**, so its `WriteStopped` reaches only its callers in the core.
- **A gone worktree's ref whose delete's B2 failed in the sweep isn't synced again**: the next sweep no longer sees it. It publishes nothing.
