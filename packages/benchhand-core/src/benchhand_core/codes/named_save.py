# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The finding codes of the named save: its git locks, its commit point and its settlement (design-v8.7 §§4, 5 Named
save, 12; M2.8, M2.9)."""

from __future__ import annotations

from collections.abc import Mapping

CODES: Mapping[str, str] = {
    "git.branch_skipped": "the save made the version as its tag only and left the branch, the index and the worktree files as they were",
    "git.busy": "another tool holds HEAD.lock or index.lock while an interrupted save is settled, so its record stays for the next open or mutator",
    "git.filtered_path": "a path the save changes has a filter, text or eol attribute, or core.autocrlf is on, so the version is its tag only",
    "git.lock_lost": "a git lock the save held no longer holds its token, so nothing more was written to git and the version is its tag only",
    "git.tag_prefix_changed": "the project's tag prefix differs from the one its versions hold, which is fixed after the first, so no version was made",
    "git.tag_prefix_conflict": "a tag under the project's tag prefix names no version of this project, so no version was made",
    "git.tag_prefix_invalid": "the tag prefix and the version make a tag name git refuses, or one past the 250 bytes git writes a loose tag in, so no version was made",
    "save.check_not_passed": "a save check fails, warns or couldn't judge its subject: the envelope names it beside payload.checks, the failing ones as errors",
    "save.checkout_changed": "a git command rewrote the index or the files while the save captured them, so no version was made; retry once it ends",
    "save.checkout_not_updated": "the version is saved, and the branch, the index or the files weren't updated to it, for the reason the finding names",
    "save.checks_failed": "a save check of the capture failed with an error finding, so no version was made and the capture is kept as a draft; fix what the findings name and save again",
    "save.checks_invalid": "a check result of the save breaks its published contract, such as a limit with no measured value, so no version was made",
    "save.checks_not_passed_counted": "the save checks that didn't pass past the ones the reply names one by one, counted",
    "save.git_busy": "git holds HEAD.lock or index.lock in this worktree, so the save wrote nothing; retry once the git command ends",
    "save.identity_incomplete": "the git identity (the GIT_AUTHOR_* and GIT_COMMITTER_* variables, author.*, committer.* and user.* config) names a name or an email but not both, or one that is blank or unusable, so the save has no identity to sign the version with and no version was made, and it wrote nothing",
    "save.lock_left": "the save couldn't remove its own git lock or pending-save ref, so the next open or mutator removes it",
    "save.path_not_portable": "a captured path, or one the version keeps beside it, has a name that Windows or a case-insensitive volume can't hold, so no version was made",
    "save.path_too_long": "a captured path is past the length a handover zip's source/ entry holds, so no version was made",
    "save.pending_elsewhere": "a retried save's version is published, and its settlement waits in the worktree that ran it, whose next open or mutator finishes it",
    "save.result_expired": "a tag carries this op_id and its stored reply is gone, as once it expired, so nothing shows this op_id's save published the tag and the retry credits no version",
    "save.result_stale": "the tag a retried save's stored reply or pending record names is gone, or its ref names another tag object than the one recorded, so the tag was made again or deleted since and the retry credits no version",
    "save.saved_elsewhere": "a tag of this project holds no manifest of this project's version in the folder it records, or in this one when it records none, so its version line can't be followed and no version was made",
    "save.settled": "an open or a mutator finished or cleared a named save that a crash interrupted",
    "save.too_large": "the save's message or a record it writes is past the cap its reader reads, so no version was made",
    "save.version_taken": "a tag or a deleted version's tombstone holds the version's name, so no version was made",
    "save.worktree_conflict": "a file the save writes changed meanwhile, so the user's bytes are kept and the index holds the version's",
    "save.write_failed": "an object, ref or lock of the save couldn't be written; published says whether the version tag is in place",
    "store.sync_failed": "a ref a save, its settlement, a restore, a release, a delete or gc wrote or deleted couldn't be synced to disk, so no success is reported; published says whether the version tag, the release tag or the tombstone is in place, and gc publishes nothing",
}
