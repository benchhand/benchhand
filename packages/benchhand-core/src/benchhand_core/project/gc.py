# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""``benchhand gc``'s collection of a project's local store (design-v8.7 §9 Ownership, Roots; M5.2, bead
bhn-dvcjf.2) [C-07, RI-8].

:func:`collect` runs from any worktree of the repository, on the project's ``<C>`` in git's common dir, under the
project's store lock, which attach, every part-cache store and every pin writer take too:

1. **Roots, read before anything is deleted.** Every ref each live worktree sees
   (:func:`~benchhand_core.project.retention.live_worktree_refs`, which draft retention reads too): the common
   dir's refs, tags, ``<P>`` refs (pending releases, builds, every ``<W>``, a gone worktree's included) and the
   user's own, each worktree's own refs and its ``HEAD``, detached or not, names a commit. Every commit reachable
   from one, through all its ancestors, that is a build tree (``receipt.json`` and ``checks.json`` at its root) is
   walked, and every ``store/large-pointer`` blob in it names a file under ``<C>/large/`` to keep. Then every
   live-job pin (:mod:`benchhand_core.project.pins`) whose owner still runs, or can't be judged here, names more.
   A ref or ``HEAD`` that can't be read or names an object the store lacks, a symbolic ref that can't be resolved,
   a parent the store lacks below a commit that is no shallow boundary, a build tree that can't be walked, a pin
   that can't be read, or a ``<C>`` folder that is a link or can't be listed stops the collection with
   ``gc.root_unreadable``, and nothing is deleted. A symbolic ref that names a ref that doesn't exist, such as a
   remote's ``HEAD`` after its branch went, names nothing; so does a shallow clone's boundary, whose parents it
   lacks.
2. **The sweep of gone worktrees** (:func:`~benchhand_core.project.sweep.sweep_gone_worktrees`), which reads its
   own roots first and stops the same way.
3. **Large files.** A regular file ``<C>/large/<sha256>`` that no root names, has one link and was last written
   more than :data:`LARGE_GRACE_SECONDS` ago (ADR-0026 cut 6) is removed, and so is an attach's temporary file of
   that age, which only a killed attach leaves, since attach holds the lock while it installs. Anything else under
   ``large/`` is left as it is.
4. **Stale pins**, whose owner is gone, are removed.

Then, after the lock is released, part-cache eviction runs over the whole cache, under the lock it takes itself
(:func:`~benchhand_core.kernel.part_cache.evict`). Part-cache entries hold their own bytes, never a pointer into
``<C>/large/`` (``kernel/part_cache.py``), so none is a root of step 1.

Nothing here touches ``.benchhand/recovered/``, which is the user's, a pending release's ref, or any ref but a gone
worktree's. ``git gc`` through system git is M6.12's."""

from __future__ import annotations

import contextlib
import os
import re
import stat
import time
from collections.abc import Set
from dataclasses import dataclass, field, replace
from typing import Final

import pygit2
from benchhand_contracts import Finding
from benchhand_contracts.models.common.finding_schema import Severity
from benchhand_contracts.models.store.large_pointer_schema import LargePointer
from pydantic import ValidationError

from benchhand_core.jobs.paths import RECEIPT_FILE
from benchhand_core.kernel.attach import LARGE_DIR
from benchhand_core.kernel.build_job import CHECKS_FILE
from benchhand_core.kernel.part_cache import Evicted, PartCache, evict
from benchhand_core.project.pins import PinUnreadableError, read_pins, remove_stale_pins
from benchhand_core.project.retention import SYMBOLIC_DEPTH, WorktreeRef, live_worktree_refs
from benchhand_core.project.store import Store, project_store_dir
from benchhand_core.project.sweep import ROOT_UNREADABLE, Swept, sweep_gone_worktrees
from benchhand_core.project.versions import object_header
from benchhand_core.project.write_stop import WriteStopped, write_stopped
from benchhand_core.storage.atomic import sync_fd
from benchhand_core.storage.inside import open_folder_below
from benchhand_core.storage.lock import hold_store_lock

__all__ = ["LARGE_GRACE_SECONDS", "Collected", "collect", "large_roots"]

LARGE_GRACE_SECONDS: Final = 24 * 3600
"""How long a large file no root names is kept after it was last written (design-v8.7 §9; ADR-0026 cut 6)."""
_POINTER_MAX: Final = 4096  # the most bytes of a large pointer, as attach reads one (kernel/attach.py)
_ATTACH_TEMPORARY: Final = ".attach-"
_SHA256: Final = re.compile(r"^[0-9a-f]{64}$")


@dataclass(frozen=True)
class Collected:
    """What a collection removed: ``swept``, the gone worktrees it cleared; ``large``, the name of each file under
    ``<C>/large/``; ``pins``, the file name of each stale pin; ``evicted``, the part-cache eviction's outcome."""

    swept: Swept
    large: tuple[str, ...] = ()
    pins: tuple[str, ...] = ()
    evicted: Evicted = field(default_factory=Evicted)

    @property
    def findings(self) -> list[Finding]:
        return self.swept.findings


class _Unreadable(Exception):
    """A root that can't be read: what it is."""


def _unreadable(what: str) -> Finding:
    return Finding(
        code=ROOT_UNREADABLE,
        severity=Severity.error,
        subject="repository",
        message=f"benchhand can't read {what}, a root of the project's large files, so gc deleted nothing",
    )


def collect(store: Store, project_id: str, *, now: float | None = None) -> Collected | Finding | WriteStopped:
    """Collect the project's local store by the module's steps; ``gc.root_unreadable`` with nothing deleted when a
    root can't be read, and a :class:`WriteStopped` with ``published: false`` when an ENOSPC, EIO or failed sync
    stops the sweep, with no large file or pin removed. ``now`` is the time files are aged against, the clock's by
    default. ``StorageBusyError`` when the store lock isn't free in time."""
    with hold_store_lock(store.common_dir, project_id):
        found = _collect_locked(store, project_id, time.time() if now is None else now)
    if not isinstance(found, Collected):
        return found
    return replace(found, evicted=evict(PartCache.of(store, project_id)))


def _collect_locked(store: Store, project_id: str, now: float) -> Collected | Finding | WriteStopped:
    roots = large_roots(store)
    if isinstance(roots, Finding):
        return roots
    try:
        pins = read_pins(store, project_id)
    except PinUnreadableError as failure:
        return _unreadable(f"the live-job pin {failure}")
    large = _open_large(store, project_id)
    if isinstance(large, Finding):
        return large
    try:
        names = () if large is None else _reclaimed(large, roots | pins.live, now)
    except OSError:
        names = None
    try:
        if names is None:
            return _unreadable(f"the folder {LARGE_DIR}/ of the project's local store")
        swept = _swept(store, project_id)
        if not isinstance(swept, Swept):
            return swept
        removed = () if large is None else _remove(large, names)
    finally:
        if large is not None:
            os.close(large)
    return Collected(swept, removed, remove_stale_pins(store, project_id, pins.stale))


def _swept(store: Store, project_id: str) -> Swept | Finding | WriteStopped:
    """The sweep of gone worktrees, or the write failure that stopped it: the sweep publishes nothing, so that is
    ``published: false``, and the gone state it left counts as live until the next sweep clears it."""
    try:
        return sweep_gone_worktrees(store, project_id)
    except OSError as failed:  # RefSyncError and GitWriteError included
        outcome = (
            "gc stopped and removed no large file; the next gc clears the gone worktree state that is left"
        )
        return write_stopped(failed, "repository", False, outcome)


def _open_large(store: Store, project_id: str) -> int | Finding | None:
    """A descriptor of ``<C>/large/``, None when it is missing; ``gc.root_unreadable`` when a folder on the way is
    a link or can't be opened."""
    relative = project_store_dir(store, project_id).relative_to(store.common_dir)
    try:
        return open_folder_below(store.common_dir, [*relative.parts, LARGE_DIR])
    except OSError:
        return _unreadable(f"the folder {LARGE_DIR}/ of the project's local store")


def _reclaimed(large: int, keep: Set[str], now: float) -> tuple[str, ...]:
    """The name of each entry of the open ``large`` folder that step 3 removes."""
    reclaimed: list[str] = []
    for name in sorted(os.listdir(large)):
        if name in keep or not (_SHA256.match(name) or name.startswith(_ATTACH_TEMPORARY)):
            continue
        try:
            found = os.stat(name, dir_fd=large, follow_symlinks=False)
        except FileNotFoundError:
            continue
        if stat.S_ISREG(found.st_mode) and found.st_nlink == 1 and found.st_mtime < now - LARGE_GRACE_SECONDS:
            reclaimed.append(name)
    return tuple(reclaimed)


def _remove(large: int, names: tuple[str, ...]) -> tuple[str, ...]:
    removed: list[str] = []
    for name in names:
        try:
            os.unlink(name, dir_fd=large)
        except OSError:  # gone meanwhile, or not removable: kept
            continue
        removed.append(name)
    if removed:
        sync_fd(large)
    return tuple(removed)


def large_roots(store: Store) -> set[str] | Finding:
    """The sha256 of each file under ``<C>/large/`` that a build tree reachable from a ref points to (step 1 of the
    module); ``gc.root_unreadable`` when a ref, an object it reaches or a build tree can't be read."""
    walk = _Walk(store.repo)
    try:
        for ref in live_worktree_refs(store):
            commit = _commit_of(store.repo, ref)
            if commit is not None:
                walk.reachable(commit)
    except _Unreadable as failure:
        return _unreadable(str(failure))
    except (pygit2.GitError, OSError, KeyError, ValueError) as failure:
        return _unreadable(f"the repository's refs ({failure})")
    return walk.found


def _target(ref: WorktreeRef) -> pygit2.Oid | None:
    """The object id ``ref`` names, through symbolic refs, which ``ref.repo`` resolves; None when one names a ref
    that doesn't exist, as a remote's ``HEAD`` after its branch went. A symbolic ref to a name no ref may have, or
    a chain longer than git's own limit, raises :class:`_Unreadable`; one that can't be read raises
    ``pygit2.GitError``."""
    target = ref.target
    for _ in range(SYMBOLIC_DEPTH + 1):
        if isinstance(target, pygit2.Oid):
            return target
        if not pygit2.reference_is_valid_name(target):
            raise _Unreadable(f"the symbolic ref {ref.name}, which names {target!r}, no name a ref may have")
        reference = ref.repo.references.get(target)
        if reference is None:
            return None
        target = reference.target
    raise _Unreadable(f"the symbolic ref {ref.name}, a chain longer than {SYMBOLIC_DEPTH}")


def _commit_of(repo: pygit2.Repository, ref: WorktreeRef) -> pygit2.Commit | None:
    """The commit ``ref`` names, its tags peeled; None for a symbolic ref that names no ref, or a ref that names no
    commit, such as a tag of a blob."""
    oid = _target(ref)
    if oid is None:
        return None
    found = repo.get(oid)
    while isinstance(found, pygit2.Tag):
        found = repo.get(found.target)
    if found is None:
        raise _Unreadable(f"the ref {ref.name}")
    return found if isinstance(found, pygit2.Commit) else None


class _Walk:
    """The build trees of every commit reachable from the commits it is given, each commit and tree walked once.
    A shallow clone's boundary commit has no parents here, as libgit2 grafts it; any other parent the store lacks
    raises :class:`_Unreadable`."""

    def __init__(self, repo: pygit2.Repository) -> None:
        self.repo = repo
        self.found: set[str] = set()
        self._commits: set[pygit2.Oid] = set()
        self._trees: set[pygit2.Oid] = set()

    def reachable(self, tip: pygit2.Commit) -> None:
        pending = [tip]
        while pending:
            commit = pending.pop()
            if commit.id in self._commits:
                continue
            self._commits.add(commit.id)
            self._build(commit)
            for parent_id in commit.parent_ids:
                if parent_id in self._commits:
                    continue
                parent = self.repo.get(parent_id)
                if not isinstance(parent, pygit2.Commit):
                    raise _Unreadable(f"the commit {parent_id}, a parent of {commit.id}")
                pending.append(parent)

    def _build(self, commit: pygit2.Commit) -> None:
        tree = self.repo.get(commit.tree_id)
        if not isinstance(tree, pygit2.Tree):
            raise _Unreadable(f"the tree of the commit {commit.id}")
        if RECEIPT_FILE in tree and CHECKS_FILE in tree:
            self._tree(tree)

    def _tree(self, tree: pygit2.Tree) -> None:
        if tree.id in self._trees:
            return
        self._trees.add(tree.id)
        for entry in tree:
            if entry.filemode == pygit2.enums.FileMode.TREE:
                sub = self.repo.get(entry.id)
                if not isinstance(sub, pygit2.Tree):
                    raise _Unreadable(f"the tree {entry.id}")
                self._tree(sub)
            elif entry.filemode in (pygit2.enums.FileMode.BLOB, pygit2.enums.FileMode.BLOB_EXECUTABLE):
                self._blob(entry.id)

    def _blob(self, oid: pygit2.Oid) -> None:
        kind, size = object_header(self.repo, oid)
        if kind is None:
            raise _Unreadable(f"the blob {oid}")
        if size > _POINTER_MAX:
            return
        blob = self.repo.get(oid)
        if not isinstance(blob, pygit2.Blob):
            raise _Unreadable(f"the blob {oid}")
        with contextlib.suppress(ValidationError):
            self.found.add(LargePointer.model_validate_json(blob.data, strict=True).sha256)
