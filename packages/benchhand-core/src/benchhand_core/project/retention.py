# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""Draft retention (design-v8.7 §9; ADR-0032 decision 42; bead bhn-dvcjf.1).

A worktree's drafts live in its own bucket, ``<P>/drafts/<wtid>/<ulid>``: ``<wtid>`` is the worktree's id, which
``git worktree move`` keeps and no two live worktrees share, so one worktree's drafts never count against
another's quota, whatever the worktrees' folders are called.

:func:`prune_drafts`, under the project lock, reads its roots first and stops on the first that can't be read,
with ``gc.root_unreadable`` and nothing deleted:

- every ``<W>`` ref of the project, each worktree's: a ref under ``<P>/wt/`` that is no ``<W>/<kind>`` of
  :data:`~benchhand_core.project.refs.WORKTREE_REF_KINDS`, or that names no object the store holds, stops it; a
  ``head`` must name a commit and keeps it, an ``intent`` must name a commit and keeps its parents, the plan's
  ``from`` and ``to``, and a ``pending-save`` keeps what it names and, when that is a commit, its parents;
- every ref of every live worktree, ``HEAD`` included: a draft whose commit a ref outside the bucket names is kept,
  and so is a draft ref that a symbolic ref names, directly or through other symbolic refs, so a user's symbolic
  bookmark of a draft never dangles. A chain longer than git's own limit, or a ref that can't be read, stops it.

Then, of the bucket's drafts, newest first by ULID, one past the newest :data:`DRAFT_LIMIT` or older than
:data:`DRAFT_MAX_AGE_DAYS` is reclaimed unless a root keeps it. A draft ref whose name ends in no ULID, that is
symbolic, or that names anything but a commit the store holds, is kept. At most :data:`PRUNE_BATCH` are deleted in
one pass, oldest first, each by matching delete; the rest wait for the next pass, so a backlog never holds the lock
for long. A kill between deletes leaves a smaller backlog, which the next pass goes on with."""

from __future__ import annotations

import time
from dataclasses import dataclass, field
from pathlib import Path

import pygit2
from benchhand_contracts import Finding
from benchhand_contracts.models.common.finding_schema import Severity
from pygit2.enums import ReferenceType

from benchhand_core.project.refs import REF_ROOT, RefMovedError, WorktreeState, delete_ref, worktree_states
from benchhand_core.project.store import Store
from benchhand_core.project.ulid import is_ulid, ulid_ms
from benchhand_core.storage.inside import read_regular

__all__ = ["DRAFT_LIMIT", "DRAFT_MAX_AGE_DAYS", "PRUNE_BATCH", "draft_refs", "prune_drafts"]

DRAFT_LIMIT = 200
DRAFT_MAX_AGE_DAYS = 14
PRUNE_BATCH = 50
"""The most draft refs one pass deletes. Each delete of a packed ref rewrites and syncs ``packed-refs``."""
ROOT_UNREADABLE = "gc.root_unreadable"
_DAY_MS = 86_400_000
_SYMBOLIC_DEPTH = 5  # git's own limit on a chain of symbolic refs (refs.c, SYMREF_MAXDEPTH)
_HEAD_CAP = 4096  # bytes of a worktree's HEAD file read; one holds a ref name or an object id
_SYMBOLIC_PREFIX = "ref: "


def draft_refs(project_id: str, worktree_id: str) -> str:
    """``<P>/drafts/<wtid>/``: the bucket of refs that holds the drafts of the worktree ``worktree_id``."""
    return f"{REF_ROOT}{project_id}/drafts/{worktree_id}/"


@dataclass
class _Roots:
    """What retention keeps: commits that a root names, and draft ref names that a symbolic ref names."""

    commits: set[pygit2.Oid] = field(default_factory=set)
    names: set[str] = field(default_factory=set)


class _Unreadable(Exception):
    """A root that can't be read; ``what`` names it."""

    def __init__(self, what: str) -> None:
        super().__init__(what)
        self.what = what


def prune_drafts(
    store: Store, project_id: str, worktree_id: str, *, now_ms: int | None = None
) -> tuple[str, ...] | Finding:
    """Delete the drafts of the worktree ``worktree_id`` that retention reclaims (the module's rules), and give
    their ref names, oldest first; ``gc.root_unreadable`` when a root can't be read, with nothing deleted. The
    caller holds the project lock. ``now_ms`` is the time the age is measured at, by default now."""
    prefix = draft_refs(project_id, worktree_id)
    try:
        roots = _roots(store, project_id, prefix)
    except _Unreadable as unreadable:
        return _unreadable(unreadable.what)
    oldest = (time.time_ns() // 1_000_000 if now_ms is None else now_ms) - DRAFT_MAX_AGE_DAYS * _DAY_MS
    reclaimed = _reclaimed(store, prefix, roots, oldest)
    return tuple(name for name, target in reclaimed[:PRUNE_BATCH] if _deleted(store, name, target))


def _unreadable(what: str) -> Finding:
    message = f"benchhand can't read {what}, a root of the store, so retention pruned no draft"
    return Finding(code=ROOT_UNREADABLE, severity=Severity.warning, subject="repository", message=message)


def _reclaimed(store: Store, prefix: str, roots: _Roots, oldest: int) -> list[tuple[str, pygit2.Oid]]:
    """The bucket's drafts that retention reclaims and no root keeps, oldest first."""
    drafts = sorted(
        ((name, reference.target) for name, reference in _bucket(store, prefix)),
        reverse=True,
    )
    reclaimed: list[tuple[str, pygit2.Oid]] = []
    for rank, (name, target) in enumerate(drafts):
        if rank < DRAFT_LIMIT and ulid_ms(name[len(prefix) :]) >= oldest:
            continue
        if name in roots.names or not isinstance(target, pygit2.Oid) or target in roots.commits:
            continue
        if isinstance(store.repo.get(target), pygit2.Commit):
            reclaimed.append((name, target))
    return list(reversed(reclaimed))


def _bucket(store: Store, prefix: str) -> list[tuple[str, pygit2.Reference]]:
    return [
        (reference.name, reference)
        for reference in store.repo.references.iterator()
        if reference.name.startswith(prefix) and is_ulid(reference.name[len(prefix) :])
    ]


def _deleted(store: Store, name: str, target: pygit2.Oid) -> bool:
    """Delete the draft ref ``name`` while it names ``target``; one that moved is left as it is."""
    try:
        delete_ref(store, name, target)
    except RefMovedError:
        return False
    return True


def _roots(store: Store, project_id: str, prefix: str) -> _Roots:
    """Every root retention keeps a draft for (the module's rules); raises :class:`_Unreadable`."""
    roots = _Roots()
    try:
        _state_roots(store, project_id, roots)
        for git_dir in _live_git_dirs(store):
            _ref_roots(store, git_dir, prefix, roots)
    except (pygit2.GitError, OSError, KeyError, ValueError) as failed:
        raise _Unreadable(f"the repository's refs ({failed})") from failed
    return roots


def _state_roots(store: Store, project_id: str, roots: _Roots) -> None:
    """The commits each ``<W>`` ref of the project keeps, every worktree's."""
    states = worktree_states(project_id)
    for reference in store.repo.references.iterator():
        if not reference.name.startswith(states):
            continue
        parsed = WorktreeState.of(reference.name, project_id)
        if parsed is None:
            raise _Unreadable(f"the ref {reference.name}, which is no worktree state benchhand knows")
        target = reference.target
        held = store.repo.get(target) if isinstance(target, pygit2.Oid) else None
        if held is None:
            raise _Unreadable(f"the ref {reference.name}")
        roots.commits.update(_kept_by(reference.name, parsed[1], held))


def _kept_by(name: str, kind: str, held: pygit2.Object) -> list[pygit2.Oid]:
    """The commits the ``<W>/<kind>`` ref ``name``, naming ``held``, keeps."""
    if kind == "location":
        return []
    if not isinstance(held, pygit2.Commit):
        if kind == "pending-save":
            return [held.id]
        raise _Unreadable(f"the ref {name}, which names no commit")
    if kind == "head":
        return [held.id]
    return [held.id, *held.parent_ids]


def _live_git_dirs(store: Store) -> list[Path]:
    """The git dir of each live worktree: the main one's, the common dir, and each linked one git lists."""
    return [
        store.common_dir,
        *(store.common_dir / "worktrees" / name for name in store.repo.list_worktrees()),
    ]


def _ref_roots(store: Store, git_dir: Path, prefix: str, roots: _Roots) -> None:
    """What the refs that the worktree whose git dir is ``git_dir`` sees keep: its ``HEAD``, the refs of the common
    dir and its own per-worktree refs."""
    repo = store.repo if git_dir == store.git_dir else pygit2.Repository(str(git_dir))
    for reference in repo.references.iterator():
        if reference.type == ReferenceType.SYMBOLIC:
            roots.names.update(_chain(repo, str(reference.target)))
        elif not reference.name.startswith(prefix) and isinstance(reference.target, pygit2.Oid):
            roots.commits.add(reference.target)
    head = read_regular(git_dir / "HEAD", _HEAD_CAP).decode("utf-8", errors="strict").strip()
    if head.startswith(_SYMBOLIC_PREFIX):
        roots.names.update(_chain(repo, head[len(_SYMBOLIC_PREFIX) :]))
    else:
        roots.commits.add(pygit2.Oid(hex=head))


def _chain(repo: pygit2.Repository, name: str) -> list[str]:
    """The ref names a symbolic ref to ``name`` depends on: ``name`` and, while it is symbolic itself, each name it
    leads to. A chain longer than git's limit raises :class:`_Unreadable`."""
    names: list[str] = []
    for _ in range(_SYMBOLIC_DEPTH):
        names.append(name)
        reference = repo.references.get(name)
        if reference is None:
            return names
        if reference.type != ReferenceType.SYMBOLIC:
            return names
        name = str(reference.target)
    raise _Unreadable(f"the symbolic ref to {names[0]}, a chain longer than {_SYMBOLIC_DEPTH}")
