# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""What step 8 of a named save decided, as its reply says it, and the paths it manages (design-v8.7 §12; bead
bhn-gp6tx.10, M2.9) [FI-7, V7-2].

- **The managed paths** (:func:`managed`) are the paths whose entry C's tree changes from H0's (or from the empty
  tree in an unborn repository): the changed source paths, ``.benchhand/version/**`` and ``.gitignore``. C is H0's
  tree with the capture and the generated documents in it (design-v8.7 §3), so nothing else differs. A path whose
  entry changes kind, a file replaced by a folder, is a deletion of the one and an addition of the other.
- **The findings** (:func:`outcome_findings`) are what the reply adds for the recorded ``disposition``: a skip is
  ``git.branch_skipped`` with its reason, ``git.lock_lost`` or ``git.filtered_path``, except a tag-only skip under
  ``[git] branch = "never"``, which is what the user asked for; ``checkout_not_updated`` is
  ``save.checkout_not_updated``, which names the managed paths and ``git restore --staged`` when the branch is at C;
  ``integrated`` names each path step 4 kept as ``save.worktree_conflict`` and each slot it named as
  ``write.recovered``. The record and the commits are all they read, so whichever process settles the save gives
  the same reply."""

from __future__ import annotations

from dataclasses import dataclass

import pygit2
from benchhand_contracts import Finding
from benchhand_contracts.models.store.pending_save_schema import (
    Outcome,
    PendingSaveRecord,
    SaveDisposition,
    SkipReason,
)

from benchhand_core.record.finding import warning

__all__ = [
    "BRANCH_SKIPPED",
    "CHECKOUT_NOT_UPDATED",
    "FILTERED_PATH",
    "LOCK_LOST",
    "WORKTREE_CONFLICT",
    "Entry",
    "Managed",
    "managed",
    "outcome_findings",
]

BRANCH_SKIPPED = "git.branch_skipped"
LOCK_LOST = "git.lock_lost"
FILTERED_PATH = "git.filtered_path"
CHECKOUT_NOT_UPDATED = "save.checkout_not_updated"
WORKTREE_CONFLICT = "save.worktree_conflict"
RECOVERED = "write.recovered"
PROJECT = "."
_NAMED = 20  # managed paths a checkout_not_updated message names; the rest are counted

Entry = tuple[pygit2.Oid, int]
"""A tree or index entry's blob id and mode."""

_SKIPPED = {
    SkipReason.detached: "HEAD names no branch, so the version is its tag only, and HEAD, the index and the files "
    "are as they were",
    SkipReason.tag_only: '[git] branch in benchhand.toml isn\'t "always", so the version is its tag only and the '
    'branch, the index and the files are as they were; set [git] branch = "always" to have a save move the branch',
    SkipReason.in_progress: "a merge, rebase, cherry-pick, revert or bisect is in progress, so the version is its "
    "tag only and the branch, the index and the files are as they were",
    SkipReason.filtered_path: "a path the save changes has a filter, text or eol attribute, or core.autocrlf is on, "
    "so git could check out other bytes than the version holds; the version is its tag only and the branch, the "
    "index and the files are as they were",
    SkipReason.index_busy: "another git command holds index.lock, so the version is its tag only and the branch, "
    "the index and the files are as they were",
    SkipReason.index_too_large: "the index is past the bytes a save reads, so the version is its tag only and the "
    "branch, the index and the files are as they were",
    SkipReason.index_differs: "the index stages something for a path the save changes, or a file where the save "
    "puts a folder, or is one benchhand can't read, so what you staged is kept: the version is its tag only and the "
    "branch, the index and the files are as they were",
    SkipReason.branch_moved: "the branch moved since the save pinned it, so the branch keeps the other commit and "
    "the version, which follows the pinned commit, is its tag only; the index and the files are as they were",
    SkipReason.lock_lost: "a git lock the save held no longer holds its token, so nothing more was written to git: "
    "the version is its tag only and the branch, the index and the files are as they were",
}
_TAG_ONLY = "the version is its tag only, and the branch, the index and the files are as they were"
_NOT_UPDATED = {
    SkipReason.index_lock_lost: "index.lock was deleted while the save held it, so the index keeps what is staged",
    SkipReason.head_moved: "HEAD names another branch than the save pinned, so the checkout keeps it",
    SkipReason.branch_moved: "the branch holds another commit, so the checkout keeps it",
    SkipReason.in_progress: "a merge, rebase, cherry-pick, revert or bisect is in progress",
    SkipReason.filtered_path: "a path the save changes has a filter, text or eol attribute, or core.autocrlf is on",
    SkipReason.index_differs: "the index stages something else for a path the save changes",
    SkipReason.index_too_large: "the index is past the bytes a save reads",
}
_PRECONDITION = "a precondition of the index update no longer holds"


@dataclass(frozen=True)
class Managed:
    """The managed paths: each one's entry in H0's tree and in C's, absent where that tree has none."""

    h0: dict[str, Entry]
    c: dict[str, Entry]

    @property
    def paths(self) -> list[str]:
        return sorted({*self.h0, *self.c})


def managed(repo: pygit2.Repository, old_tip: str | None, version_commit: str) -> Managed:
    """The paths whose entry C's tree changes from H0's, ``old_tip``, or from the empty tree when it is None."""
    target = repo[pygit2.Oid(hex=version_commit)].peel(pygit2.Commit).tree
    if old_tip is None:
        diff = target.diff_to_tree(swap=True)
    else:
        diff = repo[pygit2.Oid(hex=old_tip)].peel(pygit2.Commit).tree.diff_to_tree(target)
    h0: dict[str, Entry] = {}
    c: dict[str, Entry] = {}
    for delta in diff.deltas:
        if delta.status != pygit2.enums.DeltaStatus.ADDED:
            h0[delta.old_file.path] = (delta.old_file.id, int(delta.old_file.mode))
        if delta.status != pygit2.enums.DeltaStatus.DELETED:
            c[delta.new_file.path] = (delta.new_file.id, int(delta.new_file.mode))
    return Managed(h0, c)


def outcome_findings(
    repo: pygit2.Repository, record: PendingSaveRecord, disposition: SaveDisposition
) -> list[Finding]:
    """The findings the reply adds for ``disposition``, the one step 8 recorded for the save ``record``."""
    if disposition.outcome == Outcome.integrated:
        return _integrated(disposition)
    if disposition.outcome == Outcome.checkout_not_updated:
        return [_not_updated(repo, record, disposition.reason)]
    reason = disposition.reason
    if reason is None or (reason == SkipReason.tag_only and record.branch_never):
        return []
    message = _SKIPPED.get(reason, _TAG_ONLY)
    if reason == SkipReason.lock_lost:
        return [warning(LOCK_LOST, PROJECT, message, subject=reason.value)]
    if reason == SkipReason.filtered_path:
        return [warning(FILTERED_PATH, PROJECT, message, subject=reason.value)]
    return [warning(BRANCH_SKIPPED, PROJECT, message, subject=reason.value)]


def _integrated(disposition: SaveDisposition) -> list[Finding]:
    findings = [
        warning(
            WORKTREE_CONFLICT,
            path,
            f"{path} changed while the save wrote it, so your bytes are kept there and the index holds the "
            "version's; git status shows it modified",
        )
        for path in disposition.worktree_conflicts or ()
    ]
    findings.extend(
        warning(
            RECOVERED,
            slot.slot,
            f"{slot.slot} holds bytes an editor wrote to {slot.path} through a file it had open before benchhand "
            "moved it; it is the only copy of them, and benchhand keeps it until you clear it",
        )
        for slot in disposition.recovered or ()
    )
    return findings


def _not_updated(repo: pygit2.Repository, record: PendingSaveRecord, reason: SkipReason | None) -> Finding:
    why = _PRECONDITION if reason is None else _NOT_UPDATED.get(reason, _PRECONDITION)
    if reason in (SkipReason.head_moved, SkipReason.branch_moved):
        message = f"the version is saved and the checkout wasn't updated to it: {why}"
    else:
        paths = managed(repo, record.old_tip, record.version_commit).paths
        named = " ".join(paths[:_NAMED]) + (
            "" if len(paths) <= _NAMED else f" and {len(paths) - _NAMED} more"
        )
        message = (
            f"the version is saved and the branch holds it, and the index wasn't updated to it ({why}); "
            f"git restore --staged -- {named} makes the index match it"
        )
    subject = "checkout" if reason is None else reason.value
    return warning(CHECKOUT_NOT_UPDATED, PROJECT, message, subject=subject)
