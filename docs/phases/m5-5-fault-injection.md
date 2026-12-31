<!--
SPDX-FileCopyrightText: 2026 Sjors Robroek

SPDX-License-Identifier: MPL-2.0
-->

# M5.5: Fault injection for release, delete and GC

Bead bhn-dvcjf.5. Design-v8.7 §3 (What `published` means, VI-RI5), §5 Release and Delete and their kill tables, §9 Gone worktrees, and §14 M5.5. M5.3 (#1504), the release manifest and verify (#1455, #1487) and M5.2's gc were on main first.

## What landed

- **`WriteStopped`** (`project/write_stop.py`). It holds a write's finding and a typed `published`. `release.compose`, `version.delete` and `gc.collect` return one for an ENOSPC, an EIO or a failed sync. The finding is `store.sync_failed` for a ref's B2 and `store.write_failed`, a new code, for any other write. A zip that can't be written keeps `release.exports_unusable`.
- **`published` is read from the commit point's ref** under the lock, once the failure is caught, and never from the step that failed. For a release that ref is a release tag that holds this approval (`issued_release`). For a delete it's a tombstone, under the key `tag_object` names, that can be read and names this version. The gc sweep publishes nothing, so its value is always false.
- **libgit2's own write failures.** pygit2 raises a failure in the OS, such as a folder or lock file libgit2 can't make, as an `OSError` already. Any other generic failure, such as a `packed-refs` it can't parse when a ref's delete rewrites it, comes as `GitError`. `create_ref`, `update_ref`, `delete_ref`, the tag object writes and the tombstone blob raise it as `GitWriteError`, an `OSError`, so it is `store.write_failed`. A refusal libgit2 types, such as `AlreadyExistsError` or a moved ref, keeps its outcome.
- **Fixed on the way.** Each of these gave a wrong or missing `published` on main:
  - The B2 of the pending ref's delete after the release tag gave "isn't issued yet", and so did the B2 of D2 or D3 after the tombstone ("isn't deleted yet"). Each now gives `published: true`.
  - An object write or a B1 failure escaped `compose` and `version.delete` as an exception.
  - A failed B2 in the sweep escaped `gc.collect` as an exception. It now stops the collection before any large file is removed.
  - Review r1: a failed sweep in `version.delete`, called with another version's tombstoned tag object, gave `published: true` for a live version. A compose whose tag write failed after a fetch brought a tag of that name from another approval gave `published: true` too. A `GitError` from a ref delete escaped both as an exception.
- **Fault points** `release.tagging` (the zip is synced and no tag object is written yet), `delete.recording` (before the tombstone blob) and `sweep.clearing` (before each delete of a gone worktree's ref). `ref.created` was there already.
- **The tools.** `version.delete` and `release.compose` give `error` with the finding and a typed payload, `VersionDeleteStopped` or `ReleaseComposeStopped`, that holds only `published`. `version/delete` and `release/compose` move to 0.2.0: each payload is now a union of the success payload, unchanged, and the stopped one. A refusal carries no payload, as before.

- **A stopped write's `publication` is `published`, `not_published` or `unknown`** (bead bhn-yotcr). The payload's boolean `published` gives way to one required enum, so a caller can't read a boolean alone. A libgit2 error from the recheck's read of the release tag or the tombstone, whether from the ref's lookup, its resolve or the header read of its object, gives `unknown`: the write stopped, its commit point may be in place, and a rerun of the same call, with the same `tag_object` for a delete, settles either state. The recheck reads strictly (`strict=True` on `tombstone_of`, `issued_release`, `held_message` and `object_header`); the ordinary readers still take a ref or object they can't read as absent, and a record read and found malformed is `not_published` either way. `release/compose` and `version/delete` move to 0.3.0, a breaking change: the old sealed payload refuses the new field, and the new one refuses an old reply.

## Acceptance

Each test injects an `OSError` at a named fault point, fails the `fsync` of the folder that a ref's B1 or B2 syncs, or makes libgit2's own write fail: a read-only folder, or a `packed-refs` it can't parse. No test sleeps or checks a time.

| Acceptance | Test |
|---|---|
| ENOSPC and EIO before the release tag: `published: false`, no tag, the approval pending, `release.interrupted` on open, and a rerun tags the release with one zip in `exports/` | `release/test_release_faults.py::test_enospc_and_eio_before_the_release_tag_are_unpublished_and_a_rerun_tags_the_release` (zip, tag object and B1 cases) |
| ENOSPC and EIO after the release tag: `published: true`, the tag stands, and the open leaves nothing pending | `release/test_release_faults.py::test_enospc_and_eio_after_the_release_tag_are_published_and_the_open_leaves_nothing_pending` (the tag, the pending ref's delete and its B2), and `release/test_release_tag.py::test_a_release_tag_whose_sync_fails_keeps_the_pending_ref_until_its_sync_succeeds`, which now checks `published` |
| ENOSPC and EIO before the tombstone: `published: false`, the version, its tag and its build whole, and a rerun deletes it | `project/test_delete_faults.py::test_enospc_and_eio_before_the_tombstone_are_unpublished_and_leave_the_version_for_a_rerun` (blob, B1) |
| ENOSPC and EIO after the tombstone: `published: true`, every reader hides the version, the refs each kill-table row names are left, and the open settles them | `project/test_delete_faults.py::test_enospc_and_eio_after_the_tombstone_are_published_hide_the_version_and_the_open_settles_the_rest` (D1, D1's B2, D2's B2, D3's B2) |
| A failed sweep with another version's tombstoned tag object: `published: false`, and every reader still lists the version | `project/test_delete_faults.py::test_a_failed_sweep_with_another_versions_tombstoned_object_is_unpublished_and_deletes_nothing` |
| A tag of the release's name from another approval, then ENOSPC at `release.tagging`: `published: false`, the approval pending, and that tag untouched | `release/test_release_faults.py::test_a_foreign_tag_of_the_release_name_at_a_failed_tagging_is_unpublished_and_stays` |
| libgit2's own failure: a read-only `objects/` or `refs/tags` before the commit point, a read-only pending-ref folder or a garbled `packed-refs` at a delete after it | the `*-libgit2` and `*-packed-refs-garbled` cases of the before and after tests of both modules |
| The tools: the same finding code with opposite `published` before and after the commit point | `test_the_tool_gives_published_on_the_error_whose_finding_alone_doesnt_say` in both modules |
| The recheck can't read the commit point's ref: an EIO at `ref.created`, then a `GitError` from `repo.odb.read_header` (both tools) or from the tombstone ref's lookup inside `tombstones._read` (delete), gives `publication: unknown`; an absent ref before it stays `not_published`; with reads back, the rerun recognizes the original ref | `release/test_release_faults.py::test_a_release_tag_whose_object_cant_be_read_is_publication_unknown_and_a_rerun_settles_it`, `project/test_delete_faults.py::test_a_tombstone_that_cant_be_read_is_publication_unknown_and_a_rerun_settles_it` |
| ENOSPC and EIO in a gc sweep: `published: false`, no large file removed, and the next gc clears the rest | `project/test_gc_faults.py::test_enospc_and_eio_in_the_sweep_are_unpublished_remove_no_large_file_and_the_next_gc_finishes` |

These tests port two prototype cases. `KT/storage/test_atomic.py:90-134` checks that a failure before the commit point publishes nothing and leaves no temporary file. `KT/storage/test_publication.py:358-389` checks that a full disk after the commit point keeps the version for a retry. The save cases are M2.8's.

Every case fails on origin/main (38f4818fb), 16 of 16, with only the `WriteStopped` type added there so the modules import. On main, compose and delete return a plain `Finding`, or raise `OSError`, and gc raises `RefSyncError` or ignores the new fault point. All 16 pass in each of 5 repeated runs.

The review r1 cases fail on f8928090 with the r1 source and the r1 contracts: 8 of 13. The other five are the read-only folder cases, which pass there too: pygit2 raises libgit2's failures in the OS as `OSError`, which the earlier handler caught. They replace the case that stubbed out `delete_ref` with a failure in libgit2 itself. All 13 pass in each of 5 repeated runs.

The three unknown-publication cases (bead bhn-yotcr, review r1 of #1518) fail with the readers, `compose.py` and `delete.py` of 20d084a5: the swallowed `GitError` reads as `not_published`. They replace two cases that stubbed out the outer readers, and so missed the errors those readers swallowed.

## Verified against a copy of the real record

A copy of `tests/fixtures/lamp-fdm` was put in `<repo>/lamp-fdm`, opened with `init` and committed, and saved as 1.0.0, 1.1.0 and 1.2.0 tag only, with an empty machine library. The built code ran in a script. The scratch files aren't in the tree.

1. `delete_version` of 1.0.0, with the B2 fsync of `refs/tags` failing, gave `store.sync_failed` with `published` true. `git tag` listed `v1.1.0` and `v1.2.0`, before and after the next open.
2. `delete_version` of 1.1.0 with ENOSPC at `delete.recording` gave `store.write_failed` with `published` false, and both tags stayed.
3. Two refs of a gone worktree were written under a worktree id that no live worktree holds. `collect`, with the B2 fsync of the first failing, gave `store.sync_failed` with `published` false. The next `collect` gave `Collected` with `worktree.gone_cleared`.
4. `git fsck` reported no error.

## Decided where the design is open

- **`published` comes from the ref, not the failing step.** A step's own flag can't tell an early failure from a cleanup failure after the commit point. The ref's presence alone doesn't say it either. Git commands take no benchhand lock, so a fetch can bring a tag of the release's name after the recheck. A failure before the delete's retry check, such as the sweep's, comes with a `tag_object` the call hasn't checked yet. So each reads the ref's contents: the release tag must hold this approval, and the tombstone must name this version.
- **A failed delete of the pending ref after the tag** leaves the ref, or deletes it unsynced. The open treats it as the kill table's last row.

## Departures

- **Faults are injected exceptions, not SIGKILL.** The kill rows of the release and delete tables are M4.6's and M5.3's kill tests, which already kill a forked process at each pause point.

## Known gaps

- **No CLI runs `gc.collect` yet**, so its `WriteStopped` reaches only its callers in the core.
- **A gone worktree's ref whose delete's B2 failed in the sweep isn't synced again**: the next sweep no longer sees it. It publishes nothing.
