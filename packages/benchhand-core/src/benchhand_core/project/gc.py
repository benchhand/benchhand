# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""``benchhand gc``'s collection of a project's local store (design-v8.7 §9 Ownership, Roots; M5.2, bead
bhn-dvcjf.2; bead bhn-4u4ii) [C-07, RI-8].

:func:`collect` runs from any worktree of the repository, on the project's ``<C>`` in git's common dir. It takes the
project's store lock once, which attach, every part-cache store and every pin writer take too, and holds it for
every step, so no benchhand step runs between one deletion and the next:

1. **Roots, read before anything is deleted.** Every ref each live worktree sees
   (:func:`~benchhand_core.project.retention.live_worktree_refs`, which draft retention reads too): the common
   dir's refs, tags, ``<P>`` refs (pending releases, builds, every ``<W>``, a gone worktree's included) and the
   user's own, each worktree's own refs and its ``HEAD``, detached or not, names a commit. Every commit reachable
   from one, through all its ancestors, that is a build tree (``receipt.json`` and ``checks.json`` at its root) is
   walked, and every ``store/large-pointer`` blob in it names a file under ``<C>/large/`` to keep. Then every
   live-job pin (:mod:`benchhand_core.project.pins`) whose owner still runs, or can't be judged here, names more.
   A ref or ``HEAD`` that can't be read or names an object the store lacks, a symbolic ref that can't be resolved,
   a parent the store lacks below a commit that is no shallow boundary, a build tree that can't be walked, a pin
   that can't be read, or a ``<C>`` folder on the way to ``large/``, its quarantine, ``part-cache/`` or ``result-cache/`` that is a
   link or can't be listed stops the collection with ``gc.root_unreadable``, and nothing is deleted. A symbolic
   ref that names a ref that doesn't exist, such as a remote's ``HEAD`` after its branch went, names nothing; so
   does a shallow clone's boundary, whose parents it lacks. The files each later step removes are chosen here too.
2. **The sweep of gone worktrees** (:func:`~benchhand_core.project.sweep.sweep_gone_worktrees`), which reads its
   own roots first and stops the same way, before it deletes anything.
3. **The quarantine, ``<C>/large/.gc-trash/``.** A file there that a root of step 1 names is put back under
   ``<C>/large/``; one no root names that went there more than :data:`LARGE_GRACE_SECONDS` ago is deleted.
4. **Large files.** A regular file ``<C>/large/<sha256>`` that no root names, has one link and was last written
   more than :data:`LARGE_GRACE_SECONDS` ago (ADR-0026 cut 6) is stamped with the time now and moved to the
   quarantine, never deleted at once: the project lock binds benchhand, not Git, so a ref that Git makes after
   step 1, a restored tag or a fetch, may name it, and a reader finds it there
   (:func:`~benchhand_core.kernel.attach.open_large_file`). An attach's temporary file of that age, which only a
   killed attach leaves, since attach holds the lock while it installs, is deleted. Anything else under ``large/``
   is left as it is.
5. **Stale pins**, whose owner is gone, are removed.
6. **Part-cache eviction** over the whole cache (:func:`~benchhand_core.kernel.part_cache.evict_held`). Part-cache
   entries hold their own bytes, never a pointer into ``<C>/large/`` (``kernel/part_cache.py``), so none is a
   root of step 1.
7. **Result-cache eviction** over the whole cache (:func:`~benchhand_core.kernel.result_cache.evict_held`), whose
   entries hold their own bytes too.

Only a file or folder that is already gone counts as gone. Any other failure of a removal or a sync stops the
collection with :class:`Stopped`, which holds what it had removed by then; a part-cache folder eviction couldn't
remove or the result cache couldn't remove stops it the same way, at the end. Nothing here touches ``.benchhand/recovered/``, which is the user's, a
pending release's ref, or any ref but a gone worktree's. ``git gc`` through system git is M6.12's."""

from __future__ import annotations

import contextlib
import os
import re
import stat
import time
from collections.abc import Iterator, Set
from dataclasses import dataclass, field
from typing import Final

import pygit2
from benchhand_contracts import Finding
from benchhand_contracts.models.common.finding_schema import Severity
from benchhand_contracts.models.store.large_pointer_schema import LargePointer
from pydantic import ValidationError

from benchhand_core.jobs.paths import RECEIPT_FILE
from benchhand_core.kernel import result_cache
from benchhand_core.kernel.attach import LARGE_DIR, LARGE_QUARANTINE
from benchhand_core.kernel.build_job import CHECKS_FILE
from benchhand_core.kernel.part_cache import CACHE_DIR, Evicted, Eviction, PartCache, evict_held
from benchhand_core.kernel.result_cache import RESULT_CACHE_DIR, ResultCache
from benchhand_core.project.faults import fault_point
from benchhand_core.project.pins import Pins, PinUnreadableError, read_pins, remove_stale_pins
from benchhand_core.project.retention import SYMBOLIC_DEPTH, WorktreeRef, live_worktree_refs
from benchhand_core.project.store import Store, project_store_dir
from benchhand_core.project.sweep import ROOT_UNREADABLE, ClearedWorktree, Swept, sweep_gone_worktrees
from benchhand_core.project.versions import object_header
from benchhand_core.project.write_stop import WRITE_FAILED, WriteStopped, write_stopped
from benchhand_core.record.finding import error
from benchhand_core.storage.atomic import sync_fd
from benchhand_core.storage.inside import open_folder_below
from benchhand_core.storage.lock import hold_store_lock

__all__ = ["LARGE_GRACE_SECONDS", "Collected", "Stopped", "collect", "large_roots"]

LARGE_GRACE_SECONDS: Final = 24 * 3600
"""How long a large file no root names is kept after it was last written, and then in the quarantine after it went
there (design-v8.7 §9; ADR-0026 cut 6)."""
_POINTER_MAX: Final = 4096  # the most bytes of a large pointer, as attach reads one (kernel/attach.py)
_ATTACH_TEMPORARY: Final = ".attach-"
_SHA256: Final = re.compile(r"^[0-9a-f]{64}$")
_STOPPED: Final = "gc stopped; the reply's done counts what it did before, and the next gc goes on"


@dataclass(frozen=True)
class Collected:
    """What a collection did: ``swept``, the gone worktrees it cleared; ``large``, each file under ``<C>/large/`` it
    moved to the quarantine; ``purged``, each file it deleted, from the quarantine or an attach's temporary file;
    ``restored``, each file it put back from the quarantine, a root naming it again; ``pins``, the file name of each
    stale pin; ``evicted``, the part-cache eviction's outcome; ``results``, the result-cache eviction's."""

    swept: Swept
    large: tuple[str, ...] = ()
    purged: tuple[str, ...] = ()
    restored: tuple[str, ...] = ()
    pins: tuple[str, ...] = ()
    evicted: Evicted = field(default_factory=Evicted)
    results: result_cache.Evicted = field(default_factory=result_cache.Evicted)

    @property
    def findings(self) -> list[Finding]:
        return self.swept.findings


@dataclass(frozen=True)
class Stopped:
    """A collection that a failed removal or sync stopped after it began to delete: ``done``, what it had done by
    then, and ``stopped``, the failure, never published, since a sweep publishes nothing."""

    done: Collected
    stopped: WriteStopped


@dataclass
class _Progress:
    """What the destructive steps have done so far, and the area they are in."""

    area: str = "repository"
    cleared: list[ClearedWorktree] = field(default_factory=list)
    large: list[str] = field(default_factory=list)
    purged: list[str] = field(default_factory=list)
    restored: list[str] = field(default_factory=list)
    pins: list[str] = field(default_factory=list)
    eviction: Eviction = field(default_factory=Eviction)
    results: result_cache.Eviction = field(default_factory=result_cache.Eviction)

    def collected(self) -> Collected:
        return Collected(
            Swept(tuple(self.cleared)),
            tuple(self.large),
            tuple(self.purged),
            tuple(self.restored),
            tuple(self.pins),
            self.eviction.done(),
            self.results.done(),
        )


@dataclass
class _Plan:
    """What step 1 read and chose, with the folders it opened, which :meth:`close` closes."""

    keep: Set[str]
    pins: Pins
    reclaim: tuple[str, ...] = ()
    quarantined: tuple[tuple[str, float], ...] = ()
    large: int | None = None
    quarantine: int | None = None
    cache: int | None = None
    results: int | None = None

    def close(self) -> None:
        for fd in (self.large, self.quarantine, self.cache, self.results):
            if fd is not None:
                os.close(fd)


class _Unreadable(Exception):
    """A root that can't be read: what it is."""


def _unreadable(what: str) -> Finding:
    return Finding(
        code=ROOT_UNREADABLE,
        severity=Severity.error,
        subject="repository",
        message=f"benchhand can't read {what}, a root of the project's large files, so gc deleted nothing",
    )


def collect(store: Store, project_id: str, *, now: float | None = None) -> Collected | Finding | Stopped:
    """Collect the project's local store by the module's steps, under its store lock, taken once; ``gc.root_unreadable``
    with nothing deleted when a root can't be read, and :class:`Stopped` when a removal or a sync failed, holding
    what was done before. ``now`` is the time files are aged against, the clock's by default. ``StorageBusyError``
    when the store lock isn't free in time, with nothing deleted."""
    with hold_store_lock(store.common_dir, project_id):
        at = time.time() if now is None else now
        with _planned(store, project_id, at) as plan:
            if isinstance(plan, Finding):
                return plan
            return _apply(store, project_id, plan, at)


@contextlib.contextmanager
def _planned(store: Store, project_id: str, now: float) -> Iterator[_Plan | Finding]:
    plan = _Plan(set(), Pins())
    try:
        yield _plan(store, project_id, now, plan)
    finally:
        plan.close()


def _plan(store: Store, project_id: str, now: float, plan: _Plan) -> _Plan | Finding:
    """Step 1 into ``plan``: the roots, the files later steps remove and the folders they remove them from."""
    roots = large_roots(store)
    if isinstance(roots, Finding):
        return roots
    try:
        plan.pins = read_pins(store, project_id)
    except PinUnreadableError as failure:
        return _unreadable(f"the live-job pin {failure}")
    plan.keep = roots | plan.pins.live
    where = f"the folder {LARGE_DIR}/ of the project's local store"
    try:
        relative = project_store_dir(store, project_id).relative_to(store.common_dir)
        plan.large = open_folder_below(store.common_dir, [*relative.parts, LARGE_DIR])
        if plan.large is not None:
            plan.reclaim = _reclaimed(plan.large, plan.keep, now)
            where = f"the folder {LARGE_DIR}/{LARGE_QUARANTINE}/ of the project's local store"
            plan.quarantine = open_folder_below(plan.large, [LARGE_QUARANTINE])
            plan.quarantined = () if plan.quarantine is None else _aged(plan.quarantine)
        where = f"the folder {CACHE_DIR}/ of the project's local store"
        plan.cache = PartCache.of(store, project_id).open(create=False)
        where = f"the folder {RESULT_CACHE_DIR}/ of the project's local store"
        plan.results = ResultCache.of(store, project_id).open(create=False)
    except OSError:
        return _unreadable(where)
    return plan


def _apply(store: Store, project_id: str, plan: _Plan, now: float) -> Collected | Finding | Stopped:
    """Steps 2 to 6 of the module, in order."""
    fault_point("gc.selected")  # every root is read and every removal chosen; nothing is deleted yet
    progress = _Progress()
    try:
        swept = sweep_gone_worktrees(store, project_id, progress.cleared)
        if isinstance(swept, Finding):
            return swept
        if plan.large is not None:
            progress.area = "large files"
            _settle_quarantine(plan, plan.large, now, progress)
            _quarantine(plan, plan.large, now, progress)
        progress.area = "pins"
        remove_stale_pins(store, project_id, plan.pins.stale, progress.pins)
        fault_point("gc.evicting")
        if plan.cache is not None:
            progress.area = "part cache"
            evict_held(plan.cache, progress.eviction)
        if plan.results is not None:
            progress.area = "result cache"
            result_cache.evict_held(plan.results, progress.results)
    except OSError as failed:  # RefSyncError and GitWriteError included
        return Stopped(progress.collected(), write_stopped(failed, progress.area, False, _STOPPED))
    done = progress.collected()
    for failed, folder, subject in (
        (done.evicted.failed, CACHE_DIR, "part cache"),
        (done.results.failed, RESULT_CACHE_DIR, "result cache"),
    ):
        if failed:
            message = (
                f"benchhand couldn't remove {len(failed)} {subject} folders whole; the next gc tries again"
            )
            return Stopped(done, WriteStopped(error(WRITE_FAILED, folder, message, subject=subject), False))
    return done


def _reclaimed(large: int, keep: Set[str], now: float) -> tuple[str, ...]:
    """The name of each entry of the open ``large`` folder that step 4 removes."""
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


def _aged(quarantine: int) -> tuple[tuple[str, float], ...]:
    """Each regular file of the open quarantine named as a large file, with the time it went there."""
    aged: list[tuple[str, float]] = []
    for name in sorted(os.listdir(quarantine)):
        if not _SHA256.match(name):
            continue
        try:
            found = os.stat(name, dir_fd=quarantine, follow_symlinks=False)
        except FileNotFoundError:
            continue
        if stat.S_ISREG(found.st_mode):
            aged.append((name, found.st_mtime))
    return tuple(aged)


def _settle_quarantine(plan: _Plan, large: int, now: float, progress: _Progress) -> None:
    """Step 3: put back each quarantined file a root names, and delete each no root names that went there more
    than :data:`LARGE_GRACE_SECONDS` ago."""
    quarantine = plan.quarantine
    if quarantine is None:
        return
    restored, purged = len(progress.restored), len(progress.purged)
    for name, moved in plan.quarantined:
        if name in plan.keep:
            if _restore(quarantine, large, name):
                progress.restored.append(name)
        elif moved < now - LARGE_GRACE_SECONDS and _unlink(quarantine, name):
            progress.purged.append(name)
    if len(progress.restored) > restored:
        sync_fd(large)
    if len(progress.restored) > restored or len(progress.purged) > purged:
        sync_fd(quarantine)


def _restore(quarantine: int, large: int, name: str) -> bool:
    """Put ``name`` back from the quarantine under ``large``: linked back, or dropped when ``large`` holds it again,
    as an attach that installed it afresh leaves it. Whether this call put it back; False when it was gone."""
    try:
        os.link(name, name, src_dir_fd=quarantine, dst_dir_fd=large, follow_symlinks=False)
    except FileNotFoundError:
        return False
    except FileExistsError:
        _unlink(quarantine, name)
        return False
    _unlink(quarantine, name)
    return True


def _quarantine(plan: _Plan, large: int, now: float, progress: _Progress) -> None:
    """Step 4: stamp each chosen large file with ``now`` and move it to the quarantine, made when missing; delete
    each chosen temporary file."""
    names = [name for name in plan.reclaim if _SHA256.match(name)]
    purged = len(progress.purged)
    progress.purged.extend(name for name in plan.reclaim if not _SHA256.match(name) and _unlink(large, name))
    if names and plan.quarantine is None:
        plan.quarantine = open_folder_below(large, [LARGE_QUARANTINE], create=True)
    quarantine = plan.quarantine
    moved = len(progress.large)
    for name in names:
        assert quarantine is not None  # made above
        try:
            os.utime(name, (now, now), dir_fd=large, follow_symlinks=False)
            os.rename(name, name, src_dir_fd=large, dst_dir_fd=quarantine)
        except FileNotFoundError:
            continue
        progress.large.append(name)
    if len(progress.large) > moved:
        assert quarantine is not None
        sync_fd(quarantine)
    if len(progress.large) > moved or len(progress.purged) > purged:
        sync_fd(large)


def _unlink(folder: int, name: str) -> bool:
    """Remove the file ``name`` of the open ``folder``: True when this call removed it, False when it was gone.
    Any other failure raises ``OSError``."""
    try:
        os.unlink(name, dir_fd=folder)
    except FileNotFoundError:
        return False
    return True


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
