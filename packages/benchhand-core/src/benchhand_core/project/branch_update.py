# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""Step 8 of a named save: the branch, the worktree files and the index (design-v8.7 §12; bead bhn-gp6tx.10, M2.9)
[RC-4, RI-3, V7-2, V7-4, FI-5, FI-6, FI-7, C-19].

``HEAD.lock`` has held the save's token since step 2. ``<gitdir>`` is the worktree's own git dir, so a linked
worktree's locks and index are ``.git/worktrees/<wt>/index.lock``, ``HEAD.lock`` and ``index``.

**Before step 1** a save skips, tag only, when ``HEAD`` was detached at the pin (``detached``), when the captured
config's ``[git] branch`` isn't ``always`` (``tag_only``: ``ask`` has no way to ask yet, so it moves nothing), when a
merge, rebase, cherry-pick, revert or bisect is in progress (``in_progress``), or when a managed path
(:func:`~benchhand_core.project.save_outcome.managed`) has a ``filter``, ``text`` or ``eol`` attribute, or
``core.autocrlf`` is on (``filtered_path``).

1. **Lock the index**: the token goes into ``<gitdir>/index.lock`` by ``link()``; one that is there already is a
   skip, ``index_busy``, and is left alone.
2. **Check**: both locks hold the token, or the save stops with ``lock_lost`` and writes nothing more to git. The
   index bytes are read, at most :data:`INDEX_CAP` (``index_too_large`` past it), and copied to
   ``<gitdir>/benchhand/index-<ulid>.new``; an absent index is empty. **The H0-only test [FI-5]**: each managed
   path's entry equals H0's (or is absent where H0 has none), no entry is in conflict, and no entry that the write
   leaves in place is a file where a managed path of C needs a folder, or the other way round [C-19]; otherwise
   ``index_differs``, and nothing the user staged is touched. An index libgit2 can't read, such as a split index,
   is ``index_differs`` too.
3. **Branch**: ``B`` is looked up again and moved from H0 to C by matching update (a create in an unborn repository,
   which makes ``main``), so another writer's move since the pin, by libgit2 or from another linked worktree, is
   ``branch_moved`` and the branch keeps that commit [FI-6]. The compare is by value.
4. **Worktree files**: the pending save's ``worktree_plan`` runs in the resume direction through the write-plan
   engine (:func:`~benchhand_core.project.plan.run_path`), its slots under ``.benchhand/recovered/<op_id>/``. A path
   whose bytes are neither start nor goal keeps the user's bytes and is a ``save.worktree_conflict``; every path
   still gets C's blob in the index, so ``git status`` shows it modified.
5. **Index**: both tokens are checked again, and a lock lost since step 2 is ``checkout_not_updated`` with
   ``index_lock_lost``, with no index write. The copy, loaded as a standalone index, gets C's entry for each managed path (or loses it), is written
   and synced, and is renamed over ``<gitdir>/index``, then ``<gitdir>`` is synced. Every other entry is as read.
6. **Mark**: ``<W>/pending-save`` by matching update to ``index_installed`` and ``integrated``, with the paths step 4
   kept and the slots it named, then B2.
7. **Unlock** ``index.lock`` while it holds the token. §5 step 9 then unlocks ``HEAD``.

**A skip** is recorded first, by matching update, then ``index.lock`` is unlinked if it holds the token, so a kill
in between leaves the decision and no rerun reaches another one [FI-7].

**Recovery** (:func:`resume_step8`) runs from the settlement, for a record with a published tag and no disposition.
A detached record skips. ``HEAD.lock`` is taken again when it isn't the save's; one another tool holds, or an
``index.lock`` another tool holds, is ``git.busy``: benchhand unlinks its own locks and the record stays. With
``HEAD`` naming another branch than the pin, the outcome is ``checkout_not_updated`` with ``head_moved``; with B at
neither H0 nor C, ``branch_moved``. With B at H0, the preconditions run again and the sequence runs from step 1,
adopting an ``index.lock`` that still holds the token. With B at C and ``index.lock`` still the save's, held without
a gap, step 2 accepts H0's or C's entries, step 3 is skipped and steps 4 to 7 run. With B at C and ``index.lock``
lost, the index is never written [V7-2]: the worktree plan runs, and the outcome is ``checkout_not_updated`` with
``index_lock_lost``, so a revert the user staged stays staged.

The settlement removes leftover index copies while no ``index.lock`` exists
(:func:`~benchhand_core.project.git_locks.remove_index_copies`)."""

from __future__ import annotations

import bisect
import contextlib
import os
import stat
from dataclasses import dataclass
from enum import Enum
from pathlib import Path, PurePosixPath

import pygit2
from benchhand_contracts import Finding
from benchhand_contracts.models.store.pending_save_schema import (
    Kind,
    Outcome,
    PendingSaveRecord,
    SaveDisposition,
    SkipReason,
)
from benchhand_contracts.models.store.result_schema import RecoveredSlot
from benchhand_contracts.models.store.slot_schema import SlotPlanKind

from benchhand_core.project.git_locks import (
    HEAD_LOCK,
    INDEX,
    INDEX_COPY_PREFIX,
    INDEX_COPY_SUFFIX,
    INDEX_LOCK,
    TEMPORARY_FOLDER,
    holds,
    read_token,
    release_lock,
    take_lock,
    token,
)
from benchhand_core.project.pending_save import PendingSave, crossed, update_pending
from benchhand_core.project.plan import CONFLICT, CROSS_DEVICE, PATH_OUTSIDE, run_path
from benchhand_core.project.plan_records import PlanSite
from benchhand_core.project.refs import RefMovedError, create_ref, update_ref
from benchhand_core.project.save_outcome import Managed, managed
from benchhand_core.project.slots import OTHER, observe, read_slots
from benchhand_core.project.ulid import new_ulid
from benchhand_core.record.finding import error
from benchhand_core.storage.atomic import sync_fd, sync_folder

__all__ = ["GIT_BUSY", "INDEX_CAP", "resume_step8", "step8"]

GIT_BUSY = "git.busy"
INDEX_CAP = 256 * 1024 * 1024
"""The most bytes of the index a save reads and copies."""
_STOPS = frozenset({CONFLICT, CROSS_DEVICE, PATH_OUTSIDE})
_ATTRIBUTES = ("filter", "text", "eol")
_OFF = frozenset({"false", "no", "off", "0", ""})
_READ = os.O_RDONLY | os.O_NOFOLLOW | os.O_CLOEXEC
_CREATE = os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_CLOEXEC
PROJECT = "."


@dataclass(frozen=True)
class _SavePlan:
    """The save's worktree plan as the write-plan engine reads it: its slots are under the save's ``op_id``, and
    start is held by H0, or by no commit in an unborn repository."""

    plan_id: str
    kind: Enum
    from_: str
    to: str


def step8(site: PlanSite, commit: pygit2.Oid, record: PendingSaveRecord) -> PendingSave:
    """Step 8 of the uninterrupted save ``record``, whose record ``commit`` names: the record with its disposition,
    and the commit that now holds it. An error raised after step 1 leaves the record and both locks."""
    run = _Step8(site, commit, record)
    reason = run.precondition()
    if reason is not None:
        return run.skip(reason)
    if not take_lock(run.git_dir, INDEX_LOCK, run.held):
        return run.skip(SkipReason.index_busy)
    crossed("§12.index_locked")
    return run.locked(at_c=False)


def resume_step8(site: PlanSite, commit: pygit2.Oid, record: PendingSaveRecord) -> PendingSave | Finding:
    """Step 8 of the save ``record`` that a kill interrupted after its tag, by §12's recovery table; ``git.busy`` when
    another tool holds a lock it needs, with benchhand's own locks unlinked and the record kept."""
    return _Step8(site, commit, record).resume()


class _Step8:
    def __init__(self, site: PlanSite, commit: pygit2.Oid, record: PendingSaveRecord) -> None:
        self.site = site
        self.commit = commit
        self.record = record
        self.repo = site.store.repo
        self.git_dir = site.store.git_dir
        self.held = token(site.project_id, record.op_id)
        self.copy: Path | None = None
        self._managed: Managed | None = None

    @property
    def managed(self) -> Managed:
        if self._managed is None:
            self._managed = managed(self.repo, self.record.old_tip, self.record.version_commit)
        return self._managed

    # Before step 1

    def precondition(self) -> SkipReason | None:
        """The skip a save takes before it locks the index, or None."""
        if self.record.head.kind == Kind.detached:
            return SkipReason.detached
        if not self.record.branch_always:
            return SkipReason.tag_only
        if self.repo.state() != pygit2.enums.RepositoryState.NONE:
            return SkipReason.in_progress
        if self._filtered():
            return SkipReason.filtered_path
        return None

    def _filtered(self) -> bool:
        config = self.repo.config
        if "core.autocrlf" in config and str(config["core.autocrlf"]).strip().lower() not in _OFF:
            return True
        return any(
            self.repo.get_attr(path, name) not in (None, False)
            for path in self.managed.paths
            for name in _ATTRIBUTES
        )

    # Recovery

    def resume(self) -> PendingSave | Finding:
        if self.record.head.kind == Kind.detached:
            return self.skip(SkipReason.detached)
        head = self._head_lock()
        if isinstance(head, Finding):
            return head
        if head is not None:
            return self.not_updated(head, files=False)
        at_c = self._branch_at_c()
        if at_c is None:
            return self.not_updated(SkipReason.branch_moved, files=False)
        index = read_token(self.git_dir, INDEX_LOCK)
        if index is not None and index != self.held:
            return self._busy(INDEX_LOCK)
        if at_c:
            reason = SkipReason.index_lock_lost if index is None else self.precondition()
            return self.locked(at_c=True) if reason is None else self.not_updated(reason, files=True)
        reason = self.precondition()
        if reason is not None:
            return self.skip(reason)
        if index is None and not take_lock(self.git_dir, INDEX_LOCK, self.held):
            return self._busy(INDEX_LOCK)
        return self.locked(at_c=False)

    def _head_lock(self) -> SkipReason | Finding | None:
        """``HEAD.lock`` the save's again: None while ``HEAD`` names the pinned branch, ``head_moved`` once a lock
        taken anew finds it names another, ``git.busy`` while another tool holds it."""
        found = read_token(self.git_dir, HEAD_LOCK)
        if found == self.held:
            return None
        if found is not None or not take_lock(self.git_dir, HEAD_LOCK, self.held):
            return self._busy(HEAD_LOCK)
        head = self.repo.references.get("HEAD")
        named = None if head is None or head.type != pygit2.enums.ReferenceType.SYMBOLIC else str(head.target)
        return None if named == self.record.head.branch else SkipReason.head_moved

    def _branch_at_c(self) -> bool | None:
        """True with B at C, False with B at H0 (absent, in an unborn repository), None anywhere else."""
        assert self.record.head.branch is not None  # a branch record names its branch
        found = self.repo.references.get(self.record.head.branch)
        if found is not None and found.type != pygit2.enums.ReferenceType.DIRECT:
            return None
        oid = None if found is None else str(found.target)
        if oid is not None and oid == self.record.version_commit:
            return True
        return False if oid == self.record.old_tip else None

    def _busy(self, lock: str) -> Finding:
        for name in (INDEX_LOCK, HEAD_LOCK):
            release_lock(self.git_dir, name, self.held)
        message = (
            f"another git command holds {lock} in this worktree, so the interrupted save of {self.record.tag} waits: "
            f"its version is saved, and the next open or benchhand write finishes it; delete {lock} if no git "
            "process runs"
        )
        return error(GIT_BUSY, PROJECT, message, subject=lock)

    # Steps 2 to 7, under both locks

    def locked(self, *, at_c: bool) -> PendingSave:
        """Steps 2 to 7; ``at_c`` is a recovery that finds B at C, with both locks held without a gap."""
        if not (holds(self.git_dir, HEAD_LOCK, self.held) and holds(self.git_dir, INDEX_LOCK, self.held)):
            return self._decline(SkipReason.lock_lost, at_c)
        index = self._read_index()
        if isinstance(index, SkipReason):
            return self._decline(index, at_c)
        reason = self._test(index, at_c)
        if reason is not None:
            return self._decline(reason, at_c)
        if not at_c:
            if self._moved():
                return self.skip(SkipReason.branch_moved)
            crossed("§12.branch")
        conflicts, recovered = self._files()
        crossed("§12.files")
        if not (holds(self.git_dir, HEAD_LOCK, self.held) and holds(self.git_dir, INDEX_LOCK, self.held)):
            return self.not_updated(
                SkipReason.index_lock_lost, files=False
            )  # the token is checked before each write
        self._write_index(index)
        crossed("§12.index")
        disposition = SaveDisposition(
            outcome=Outcome.integrated, reason=None, worktree_conflicts=conflicts, recovered=recovered
        )
        marked = self._record(disposition, installed=True)
        crossed("§12.marked")
        release_lock(self.git_dir, INDEX_LOCK, self.held)
        crossed("§12.unlocked")
        return marked

    def _decline(self, reason: SkipReason, at_c: bool) -> PendingSave:
        return self.not_updated(reason, files=True) if at_c else self.skip(reason)

    def _read_index(self) -> pygit2.Index | SkipReason:
        """Step 2's read: the index bytes, copied to a new file in ``<gitdir>/benchhand/`` and loaded from it."""
        folder = self.git_dir / TEMPORARY_FOLDER
        folder.mkdir(exist_ok=True)
        self.copy = folder / f"{INDEX_COPY_PREFIX}{new_ulid()}{INDEX_COPY_SUFFIX}"
        data = _index_bytes(self.git_dir / INDEX)
        if data is None:
            return SkipReason.index_too_large
        if data:
            fd = os.open(self.copy, _CREATE, 0o644)
            try:
                os.write(fd, data)
                sync_fd(fd)
            finally:
                os.close(fd)
        try:
            return pygit2.Index(str(self.copy))
        except (pygit2.GitError, OSError, ValueError):
            return SkipReason.index_differs

    def _test(self, index: pygit2.Index, at_c: bool) -> SkipReason | None:
        """The H0-only test, or with ``at_c`` H0's or C's entry, and no file/folder collision [FI-5, C-19]."""
        if index.conflicts is not None:
            return SkipReason.index_differs
        found = self.managed
        for path in found.paths:
            entry = _entry(index, path)
            if entry != found.h0.get(path) and not (at_c and entry == found.c.get(path)):
                return SkipReason.index_differs
        return SkipReason.index_differs if _collides(index, found) else None

    def _moved(self) -> bool:
        """Step 3: B from H0 to C by matching update, or created in an unborn repository; True when B moved."""
        branch = self.record.head.branch
        assert branch is not None  # a branch record names its branch
        target = pygit2.Oid(hex=self.record.version_commit)
        try:
            if self.record.old_tip is None:
                create_ref(self.site.store, branch, target)
            else:
                update_ref(self.site.store, branch, pygit2.Oid(hex=self.record.old_tip), target)
        except (RefMovedError, pygit2.AlreadyExistsError):
            return True
        return False

    def _files(self) -> tuple[list[str], list[RecoveredSlot]]:
        """Step 4: each worktree-plan path to C's bytes, or kept as the user's; the paths kept and the slots that
        hold bytes an editor wrote through an open file."""
        record = self.record
        owner = _SavePlan(record.op_id, SlotPlanKind.save, record.old_tip or "none", record.version_commit)
        kept: list[str] = []
        for entry in record.worktree_plan:
            found = run_path(self.site, owner, entry)
            if isinstance(found, Finding) or any(finding.code in _STOPS for finding in found):
                kept.append(entry.path)
        slots = read_slots(self.site.folder, record.op_id)
        recovered = (
            []
            if isinstance(slots, Finding)
            else [
                RecoveredSlot(path=slot.record.path, slot=slot.shown)
                for slot in slots
                if observe(slot.file).sha256 not in (None, OTHER, slot.record.start)
            ]
        )
        return kept, recovered[: len(record.worktree_plan)]

    def _write_index(self, index: pygit2.Index) -> None:
        """Step 5: C's entries in the copy, which is written, synced and renamed over the index."""
        assert self.copy is not None  # step 2 made it
        found = self.managed
        for path, (oid, mode) in found.c.items():
            index.add(pygit2.IndexEntry(path, oid, pygit2.enums.FileMode(mode)))
        for path in found.h0:
            if path not in found.c and path in index:
                index.remove(path)
        index.write()
        fd = os.open(self.copy, os.O_RDONLY | os.O_CLOEXEC)
        try:
            sync_fd(fd)
        finally:
            os.close(fd)
        os.rename(self.copy, self.git_dir / INDEX)
        self.copy = None
        sync_folder(self.git_dir)

    # Recording

    def _record(self, disposition: SaveDisposition, *, installed: bool = False) -> PendingSave:
        update = {"disposition": disposition, "index_installed": installed or self.record.index_installed}
        record = self.record.model_copy(update=update)
        self.commit = update_pending(self.site, self.commit, record)
        self.record = record
        return self.commit, record

    def skip(self, reason: SkipReason) -> PendingSave:
        """A skip: recorded first, then ``index.lock`` unlinked while it holds the token [FI-7]."""
        recorded = self._record(SaveDisposition(outcome=Outcome.skipped, reason=reason))
        crossed("§12.skip.recorded")
        self._unlock()
        crossed("§12.skip.unlocked")
        return recorded

    def not_updated(self, reason: SkipReason, *, files: bool) -> PendingSave:
        """``checkout_not_updated``: with ``files`` (B at C), the worktree plan runs first; the index is never
        written. Recorded first, then ``index.lock`` unlinked while it holds the token."""
        if files:
            self._files()
        recorded = self._record(SaveDisposition(outcome=Outcome.checkout_not_updated, reason=reason))
        crossed("§12.skip.recorded")
        self._unlock()
        crossed("§12.skip.unlocked")
        return recorded

    def _unlock(self) -> None:
        release_lock(self.git_dir, INDEX_LOCK, self.held)
        if self.copy is not None:
            with contextlib.suppress(FileNotFoundError):
                self.copy.unlink()
            self.copy = None


def _index_bytes(path: Path) -> bytes | None:
    """The index file's bytes, empty when it is absent, or None past :data:`INDEX_CAP`."""
    try:
        fd = os.open(path, _READ)
    except FileNotFoundError:
        return b""
    try:
        found = os.fstat(fd)
        if not stat.S_ISREG(found.st_mode) or found.st_size > INDEX_CAP:
            return None
        chunks: list[bytes] = []
        total = 0
        while chunk := os.read(fd, 1 << 20):
            total += len(chunk)
            if total > INDEX_CAP:
                return None
            chunks.append(chunk)
        return b"".join(chunks)
    finally:
        os.close(fd)


def _entry(index: pygit2.Index, path: str) -> tuple[pygit2.Oid, int] | None:
    try:
        found = index[path]
    except KeyError:
        return None
    return found.id, int(found.mode)


def _collides(index: pygit2.Index, found: Managed) -> bool:
    """Whether an entry the write leaves in place and a managed path of C are a file and a folder at one name, such
    as a staged file ``lib`` beside a managed ``lib/helper.py``, which one index can't hold [C-19]."""
    left = sorted(
        path for path in (str(entry.path) for entry in index) if path not in found.h0 and path not in found.c
    )
    kept = set(left)
    for path in found.c:
        if any(str(parent) in kept for parent in PurePosixPath(path).parents if str(parent) != "."):
            return True
        below = f"{path}/"
        at = bisect.bisect_left(left, below)
        if at < len(left) and left[at].startswith(below):
            return True
    return False
