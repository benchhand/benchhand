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
  ``save.checkout_not_updated``, which names the managed paths when the branch is at C and gives, as its ``action``,
  the command that makes the index hold the version's entry for each of them by exact path, never a pathspec, so an
  entry the user staged under a named path, ``lib/retired.py/new.py`` below a deleted ``lib/retired.py``, is kept
  (:func:`restore_command`). ``integrated``, and
  ``checkout_not_updated`` once step 4 ran, name each path step 4 kept as ``save.worktree_conflict`` and each slot
  it named as ``write.recovered``, a folder or anything else a checkout put at the path included, which the slot
  then holds. The record and the commits are all they read, so whichever process settles the save gives the same
  reply."""

from __future__ import annotations

import shlex
from dataclasses import dataclass

import pygit2
from benchhand_contracts import Finding
from benchhand_contracts.models.store.pending_save_schema import (
    Outcome,
    PendingSaveRecord,
    SaveDisposition,
    SkipReason,
)

from benchhand_core.record.finding import info, warning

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
    "restore_command",
]

BRANCH_SKIPPED = "git.branch_skipped"
LOCK_LOST = "git.lock_lost"
FILTERED_PATH = "git.filtered_path"
CHECKOUT_NOT_UPDATED = "save.checkout_not_updated"
WORKTREE_CONFLICT = "save.worktree_conflict"
RECOVERED = "write.recovered"
PROJECT = "."
_NAMED = 20  # managed paths a checkout_not_updated message names; the rest are counted
_ACTION_CAP = 64 * 1024  # characters of a restore command, within what one argument of sh -c takes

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
    SkipReason.submodule: "a path the save changes is a submodule, whose commit a save can't write as a file, so "
    "the version is its tag only and the branch, the index and the files are as they were",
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
    SkipReason.branch_moved: "the branch holds another commit, or another git command was moving it, so the "
    "branch and the index keep what they hold",
    SkipReason.in_progress: "a merge, rebase, cherry-pick, revert or bisect is in progress",
    SkipReason.filtered_path: "a path the save changes has a filter, text or eol attribute, or core.autocrlf is on",
    SkipReason.submodule: "a path the save changes is a submodule",
    SkipReason.lock_lost: "a git lock the save held no longer holds its token",
    SkipReason.index_differs: "the index stages something else for a path the save changes",
    SkipReason.index_too_large: "the index is past the bytes a save reads",
}
_PRECONDITION = "a precondition of the index update no longer holds"
_SUBMODULE = 0o160000  # a gitlink's mode


@dataclass(frozen=True)
class Managed:
    """The managed paths: each one's entry in H0's tree and in C's, absent where that tree has none."""

    h0: dict[str, Entry]
    c: dict[str, Entry]

    @property
    def paths(self) -> list[str]:
        return sorted({*self.h0, *self.c})

    def submodule(self) -> bool:
        """Whether a managed path is a submodule, a gitlink, in H0's tree or in C's."""
        return any(mode == _SUBMODULE for entries in (self.h0, self.c) for _, mode in entries.values())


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
        return _written(disposition, indexed=True)
    if disposition.outcome == Outcome.checkout_not_updated:
        return [_not_updated(repo, record, disposition), *_written(disposition, indexed=False)]
    reason = disposition.reason
    if reason is None or (reason == SkipReason.tag_only and record.branch_never):
        return []
    message = _SKIPPED.get(reason, _TAG_ONLY)
    if reason == SkipReason.branch_checked_out:
        message = _checked_out(record, disposition)
    if reason == SkipReason.lock_lost:
        return [warning(LOCK_LOST, PROJECT, message, subject=reason.value)]
    if reason == SkipReason.filtered_path:
        return [warning(FILTERED_PATH, PROJECT, message, subject=reason.value)]
    if (
        reason == SkipReason.tag_only
    ):  # the configuration asked for it, so it needs no action (bead bhn-cx23l)
        return [info(BRANCH_SKIPPED, PROJECT, message, subject=reason.value)]
    return [warning(BRANCH_SKIPPED, PROJECT, message, subject=reason.value)]


def _checked_out(record: PendingSaveRecord, disposition: SaveDisposition) -> str:
    branch = (record.head.branch or "").removeprefix("refs/heads/")
    return (
        f"{branch} is checked out in the worktree at {disposition.checked_out_in} too, and moving it would leave "
        "that worktree's index and files behind it, as git refuses to; the version is its tag only and the branch, "
        "the index and the files are as they were"
    )


def _written(disposition: SaveDisposition, *, indexed: bool) -> list[Finding]:
    """A ``save.worktree_conflict`` for each path step 4 kept and a ``write.recovered`` for each slot it named;
    ``indexed`` when the index holds C's entry for each path."""
    slots: dict[str, list[str]] = {}
    for slot in disposition.recovered or ():
        slots.setdefault(slot.path, []).append(slot.slot)
    findings = [
        _conflict(path, slots.get(path, []), indexed) for path in disposition.worktree_conflicts or ()
    ]
    findings.extend(
        warning(
            RECOVERED,
            slot.slot,
            f"{slot.slot} holds what benchhand moved aside from {slot.path} while the save wrote it: bytes an "
            "editor wrote through a file it had open, or a folder or other entry put there meanwhile. It can be "
            "the only copy of them, and benchhand never deletes it on its own",
        )
        for slot in disposition.recovered or ()
    )
    return findings


def _conflict(path: str, slots: list[str], indexed: bool) -> Finding:
    if not slots:
        kept = "so your bytes are kept there"
    else:
        kept = f"so benchhand left what is there now, and what it moved aside is in {', '.join(slots)}"
    index = (
        "the index holds the version's, so git status shows it modified"
        if indexed
        else "the index is as it was"
    )
    message = f"{path} changed while the save wrote it, {kept}; {index}"
    return warning(WORKTREE_CONFLICT, path, message)


def _not_updated(repo: pygit2.Repository, record: PendingSaveRecord, disposition: SaveDisposition) -> Finding:
    reason = disposition.reason
    why = _PRECONDITION if reason is None else _NOT_UPDATED.get(reason, _PRECONDITION)
    if reason == SkipReason.branch_checked_out:
        why = f"the branch is checked out in the worktree at {disposition.checked_out_in} too"
    subject = "checkout" if reason is None else reason.value
    if reason in (SkipReason.head_moved, SkipReason.branch_moved):
        message = f"the version is saved and the checkout wasn't updated to it: {why}"
        return warning(CHECKOUT_NOT_UPDATED, PROJECT, message, subject=subject)
    paths = managed(repo, record.old_tip, record.version_commit)
    names = paths.paths
    named = ", ".join(names[:_NAMED]) + ("" if len(names) <= _NAMED else f" and {len(names) - _NAMED} more")
    action = restore_command(repo, record.version_commit, paths)
    how = (
        "the action, run while HEAD is the version, makes the index hold the version's entry for each of them and "
        "changes nothing else; it stops with nothing changed while HEAD is another commit"
        if action is not None
        else "give each of them the version's entry with git update-index --cacheinfo, or --force-remove for a path "
        "the version deletes; a pathspec command such as git restore --staged also unstages what is under a path"
    )
    message = (
        f"the version is saved and the branch holds it, and the index wasn't updated to it ({why}); the paths it "
        f"changes are {named}, and {how}"
    )
    return warning(CHECKOUT_NOT_UPDATED, PROJECT, message, subject=subject, action=action)


def restore_command(repo: pygit2.Repository, version_commit: str, paths: Managed) -> str | None:
    """The command that gives each managed path its entry in the version, by exact path, at the worktree root, or
    None past :data:`_ACTION_CAP` characters. ``git update-index --force-remove`` drops the entry of each path the
    version deletes, and ``--cacheinfo`` with the version's mode and blob adds or replaces each other one, so an
    entry under a named path, which a pathspec would match, is never touched. The removals run first, so a file the
    version makes a folder of goes before the folder's files come in; an entry the user staged at a folder the
    version makes a file, or at a file it makes a folder, makes git refuse the additions and keep it. It runs only
    while ``HEAD`` is the version, so a branch moved since is never staged against. Each word is quoted."""
    git = f"git -C {shlex.quote(str(repo.workdir).rstrip('/') or '/')}"
    steps = [f'test "$({git} rev-parse --verify --quiet HEAD)" = {version_commit}']
    removed = [path for path in paths.paths if path not in paths.c]
    if removed:
        steps.append(
            f"{git} update-index --force-remove -- {' '.join(shlex.quote(path) for path in removed)}"
        )
    if paths.c:
        added = " ".join(
            f"--cacheinfo {shlex.quote(f'{mode:o},{oid},{path}')}"
            for path, (oid, mode) in sorted(paths.c.items())
        )
        steps.append(f"{git} update-index --add {added}")
    command = " && ".join(steps)
    return command if len(command) <= _ACTION_CAP else None
