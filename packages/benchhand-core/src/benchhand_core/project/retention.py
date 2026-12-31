# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""Draft retention (design-v8.7 §9; ADR-0032 decision 42; bead bhn-dvcjf.1).

A worktree's drafts live in its own bucket, ``<P>/drafts/<wtid>/<ulid>``: ``<wtid>`` is the worktree's id, which
``git worktree move`` keeps and no two live worktrees share, so one worktree's drafts never count against
another's quota, whatever the worktrees' folders are called.

Of the bucket's drafts, newest first by ULID, one past the newest :data:`DRAFT_LIMIT` or older than
:data:`DRAFT_MAX_AGE_DAYS` is eligible; a draft ref whose name ends in no ULID, that is symbolic, or that names
anything but a commit the store holds, never is. When none is, :func:`prune_drafts`, under the project lock, reads
no root and deletes nothing. Otherwise it reads its roots, and stops on the first that can't be read, with
``gc.root_unreadable``:

- every ``<W>`` ref of the project, each worktree's: a ref under ``<P>/wt/`` that is no ``<W>/<kind>`` of
  :data:`~benchhand_core.project.refs.WORKTREE_REF_KINDS`, or that names no object the store holds, stops it; a
  ``head`` must name a commit, through annotated tags, and keeps it, an ``intent`` must name one and keeps its
  parents too, the plan's ``from`` and ``to``, and a ``pending-save`` keeps the commit it names, if it names one,
  and its parents;
- every ref of every live worktree, ``HEAD`` included: a draft whose commit a ref outside the bucket names, through
  annotated tags, is kept, and so is a draft ref that a symbolic ref names, directly or through other symbolic refs,
  so a user's symbolic bookmark of a draft never dangles. A direct ref that names no object the store holds, a
  chain longer than git's own limit, or a ref that can't be read, stops it.

An eligible draft no root keeps is reclaimed. At most :data:`PRUNE_BATCH` are deleted in one pass, oldest first,
each by matching delete; the rest wait for the next pass, so a backlog never holds the lock for long. The roots are
read again right before each delete after the first, and a draft that a root found since keeps, such as a bookmark
a user made during the pass, is skipped; a root that can't be read then stops the pass with the drafts deleted so
far. A kill between deletes leaves a smaller backlog, which the next pass goes on with.

**Results** (design-v8.7 §9; bead bhn-g6blk). :func:`prune_results` deletes a result of the worktree's own bucket,
``<P>/results/by-id/wt-<wtid>/<op_id>``, once its ``op_id``'s ULID time is more than :data:`RESULT_MAX_AGE_DAYS` old,
by matching delete, at most :data:`PRUNE_BATCH` a pass, oldest first. Only a result whose retry refuses an expired
``op_id`` goes: a named save's (``save.result_expired``) and a restore's (``op.expired``). A decision write's, a flow
move's or an exploration round's is kept, since its retry has no such refusal and would write again. Nothing goes
while the worktree's ``<W>/intent`` or ``<W>/pending-save`` exists, whose replay or settlement reads its result.
The results rc.8 stored under a worktree's folder name, ``<P>/results/<name>/<op_id>``, are never pruned: no
worktree can tell which are its own, and each one is what refuses a retry of its ``op_id``."""

from __future__ import annotations

import json
import time
from collections.abc import Iterator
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

__all__ = [
    "DRAFT_LIMIT",
    "DRAFT_MAX_AGE_DAYS",
    "PRUNE_BATCH",
    "RESULT_MAX_AGE_DAYS",
    "Pruned",
    "WorktreeRef",
    "draft_refs",
    "live_worktree_refs",
    "prune_drafts",
    "prune_results",
    "results_bucket",
]

DRAFT_LIMIT = 200
DRAFT_MAX_AGE_DAYS = 14
PRUNE_BATCH = 50
"""The most draft refs one pass deletes. Each delete of a packed ref rewrites and syncs ``packed-refs``."""
RESULT_MAX_AGE_DAYS = 30
"""Days a call's stored result is kept (design-v8.7 §9); a retry of an older ``op_id`` gets no reply."""
ROOT_UNREADABLE = "gc.root_unreadable"
# The (format, kind) of each result whose retry refuses an expired op_id, so retention may prune it.
_EXPIRING = {("benchhand.save-result/1", "save"), ("benchhand.result/1", "restore")}
_RESULT_READ_CAP = 64 * 1024  # bytes of a result blob read to learn its kind; a larger one is never pruned
_DAY_MS = 86_400_000
SYMBOLIC_DEPTH = 5  # git's own limit on a chain of symbolic refs (refs.c, SYMREF_MAXDEPTH)
_HEAD_CAP = 4096  # bytes of a worktree's HEAD file read; one holds a ref name or an object id
_SYMBOLIC_PREFIX = "ref: "


def draft_refs(project_id: str, worktree_id: str) -> str:
    """``<P>/drafts/<wtid>/``: the bucket of refs that holds the drafts of the worktree ``worktree_id``."""
    return f"{REF_ROOT}{project_id}/drafts/{worktree_id}/"


def results_bucket(project_id: str, worktree_id: str) -> str:
    """``<P>/results/by-id/wt-<wtid>/``: the bucket of refs that holds the results of the worktree ``worktree_id``,
    one segment deeper than rc.8's ``<P>/results/<name>/``, and ``wt-`` before the id, which no ULID starts with, so
    no name of one is a name of the other, even under a worktree whose folder is ``by-id``."""
    return f"{REF_ROOT}{project_id}/results/by-id/wt-{worktree_id}/"


def prune_results(
    store: Store, project_id: str, worktree_id: str, *, now_ms: int | None = None
) -> tuple[str, ...]:
    """Delete the results of the worktree ``worktree_id`` that retention reclaims (the module's **Results**), and
    give their names, oldest first. The caller holds the project lock. ``now_ms`` is the time the age is measured
    at, by default now."""
    state = f"{REF_ROOT}{project_id}/wt/{worktree_id}/"
    references = store.repo.references
    if any(references.get(f"{state}{kind}") is not None for kind in ("intent", "pending-save")):
        return ()
    prefix = results_bucket(project_id, worktree_id)
    oldest = (time.time_ns() // 1_000_000 if now_ms is None else now_ms) - RESULT_MAX_AGE_DAYS * _DAY_MS
    aged = sorted(
        (ulid_ms(name[len(prefix) :]), name, reference.target)
        for name, reference in _bucket(store, prefix)
        if ulid_ms(name[len(prefix) :]) < oldest
    )
    deleted: list[str] = []
    for _, name, target in aged:
        if len(deleted) == PRUNE_BATCH:
            break
        if isinstance(target, pygit2.Oid) and _expiring(store.repo, target) and _deleted(store, name, target):
            deleted.append(name)
    return tuple(deleted)


def _expiring(repo: pygit2.Repository, target: pygit2.Oid) -> bool:
    """Whether the blob ``target`` is a result whose retry refuses an expired ``op_id``; one that can't be read
    never is."""
    try:
        kind, size = repo.odb.read_header(target)
    except (KeyError, pygit2.GitError):
        return False
    if kind != pygit2.enums.ObjectType.BLOB or size > _RESULT_READ_CAP:
        return False
    try:
        record = json.loads(repo[target].peel(pygit2.Blob).data)
    except (ValueError, RecursionError):
        return False
    return isinstance(record, dict) and (record.get("format"), record.get("kind")) in _EXPIRING


@dataclass(frozen=True)
class Pruned:
    """A pass of retention: the draft refs it deleted, oldest first, and its ``gc.root_unreadable`` when a root
    couldn't be read, which stopped it."""

    names: tuple[str, ...] = ()
    finding: Finding | None = None


@dataclass
class _Roots:
    """What retention keeps: commits that a root names, and draft ref names that a symbolic ref names."""

    commits: set[pygit2.Oid] = field(default_factory=set)
    names: set[str] = field(default_factory=set)

    def keep(self, name: str, target: pygit2.Oid) -> bool:
        """Whether a root keeps the draft ref ``name``, which names ``target``."""
        return name in self.names or target in self.commits


class _Unreadable(Exception):
    """A root that can't be read; ``what`` names it."""

    def __init__(self, what: str) -> None:
        super().__init__(what)
        self.what = what


def prune_drafts(store: Store, project_id: str, worktree_id: str, *, now_ms: int | None = None) -> Pruned:
    """Delete the drafts of the worktree ``worktree_id`` that retention reclaims (the module's rules). The caller
    holds the project lock. ``now_ms`` is the time the age is measured at, by default now."""
    prefix = draft_refs(project_id, worktree_id)
    oldest = (time.time_ns() // 1_000_000 if now_ms is None else now_ms) - DRAFT_MAX_AGE_DAYS * _DAY_MS
    eligible = _eligible(store, prefix, oldest)
    if not eligible:
        return Pruned()
    deleted: list[str] = []
    try:
        roots = _roots(store, project_id, prefix)
        reclaimed = [(name, target) for name, target in eligible if not roots.keep(name, target)]
        for index, (name, target) in enumerate(reclaimed[:PRUNE_BATCH]):
            if index and _roots(store, project_id, prefix).keep(name, target):
                continue
            if _deleted(store, name, target):
                deleted.append(name)
    except _Unreadable as unreadable:
        return Pruned(tuple(deleted), _unreadable(unreadable.what))
    return Pruned(tuple(deleted))


def _unreadable(what: str) -> Finding:
    message = f"benchhand can't read {what}, a root of the store, so retention pruned no more drafts"
    return Finding(code=ROOT_UNREADABLE, severity=Severity.warning, subject="repository", message=message)


def _eligible(store: Store, prefix: str, oldest: int) -> list[tuple[str, pygit2.Oid]]:
    """The bucket's drafts past the quota or the age, each a direct ref to a commit the store holds, oldest
    first."""
    drafts = sorted(
        ((name, reference.target) for name, reference in _bucket(store, prefix)),
        reverse=True,
    )
    eligible: list[tuple[str, pygit2.Oid]] = []
    for rank, (name, target) in enumerate(drafts):
        if rank < DRAFT_LIMIT and ulid_ms(name[len(prefix) :]) >= oldest:
            continue
        if isinstance(target, pygit2.Oid) and isinstance(store.repo.get(target), pygit2.Commit):
            eligible.append((name, target))
    return list(reversed(eligible))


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
        _ref_roots(store, prefix, roots)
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
        held = _held(store.repo, reference.name, reference.target)
        roots.commits.update(_kept_by(reference.name, parsed[1], held))


def _held(repo: pygit2.Repository, name: str, target: object) -> pygit2.Object:
    """The object the direct ref ``name`` names; one the store doesn't hold raises :class:`_Unreadable`."""
    held = repo.get(target) if isinstance(target, pygit2.Oid) else None
    if held is None:
        raise _Unreadable(f"the ref {name}, which names no object the store holds")
    return held


def _commit_of(held: pygit2.Object) -> pygit2.Commit | None:
    """The commit ``held`` is, or names through annotated tags; None when it leads to no commit."""
    while isinstance(held, pygit2.Tag):
        held = held.get_object()
    return held if isinstance(held, pygit2.Commit) else None


def _kept_by(name: str, kind: str, held: pygit2.Object) -> list[pygit2.Oid]:
    """The commits the ``<W>/<kind>`` ref ``name``, naming ``held``, keeps."""
    if kind == "location":
        return []
    commit = _commit_of(held)
    if commit is None:
        if kind == "pending-save":
            return []
        raise _Unreadable(f"the ref {name}, which names no commit")
    if kind == "head":
        return [commit.id]
    return [commit.id, *commit.parent_ids]


def _live_git_dirs(store: Store) -> list[Path]:
    """The git dir of each live worktree: the main one's, the common dir, and each linked one git lists."""
    return [
        store.common_dir,
        *(store.common_dir / "worktrees" / name for name in store.repo.list_worktrees()),
    ]


@dataclass(frozen=True)
class WorktreeRef:
    """A ref a live worktree sees: ``repo``, the repository opened on that worktree's git dir, which resolves the
    worktree's own refs; ``name``; ``target``, the object id a direct ref names or the ref name a symbolic one
    names. A worktree's ``HEAD`` is named by the path of its file."""

    repo: pygit2.Repository
    name: str
    target: pygit2.Oid | str


def live_worktree_refs(store: Store) -> Iterator[WorktreeRef]:
    """Every ref of every live worktree (:func:`_live_git_dirs`): the refs of the common dir, each worktree's own
    refs (``refs/worktree/``, ``refs/bisect/`` and the like) and its ``HEAD``, detached or not. Shared by draft
    retention and ``benchhand gc``, whose roots they are. A ref or ``HEAD`` that can't be read raises
    ``pygit2.GitError``, ``OSError``, ``KeyError`` or ``ValueError``; a caller reads them all before it deletes
    anything."""
    for git_dir in _live_git_dirs(store):
        repo = store.repo if git_dir == store.git_dir else pygit2.Repository(str(git_dir))
        for reference in repo.references.iterator():
            symbolic = reference.type == ReferenceType.SYMBOLIC
            yield WorktreeRef(repo, reference.name, str(reference.target) if symbolic else reference.target)
        head = read_regular(git_dir / "HEAD", _HEAD_CAP).decode("utf-8", errors="strict").strip()
        if head.startswith(_SYMBOLIC_PREFIX):
            yield WorktreeRef(repo, str(git_dir / "HEAD"), head[len(_SYMBOLIC_PREFIX) :])
        else:
            yield WorktreeRef(repo, str(git_dir / "HEAD"), pygit2.Oid(hex=head))


def _ref_roots(store: Store, prefix: str, roots: _Roots) -> None:
    """What the refs every live worktree sees keep (:func:`live_worktree_refs`), but a draft ref of the bucket
    ``prefix`` itself."""
    for ref in live_worktree_refs(store):
        if isinstance(ref.target, str):
            roots.names.update(_chain(ref.repo, ref.target))
        elif not ref.name.startswith(prefix):
            roots.commits.update(_named(ref.repo, ref.name, ref.target))


def _named(repo: pygit2.Repository, name: str, target: object) -> list[pygit2.Oid]:
    """What the direct ref ``name`` to ``target`` keeps: the object it names and, when that is an annotated tag,
    the commit the tag leads to."""
    held = _held(repo, name, target)
    commit = _commit_of(held)
    return [held.id] if commit is None or commit.id == held.id else [held.id, commit.id]


def _chain(repo: pygit2.Repository, name: str) -> list[str]:
    """The ref names a symbolic ref to ``name`` depends on: ``name`` and, while it is symbolic itself, each name it
    leads to. A chain longer than git's limit raises :class:`_Unreadable`."""
    names: list[str] = []
    for _ in range(SYMBOLIC_DEPTH):
        names.append(name)
        reference = repo.references.get(name)
        if reference is None:
            return names
        if reference.type != ReferenceType.SYMBOLIC:
            return names
        name = str(reference.target)
    raise _Unreadable(f"the symbolic ref to {names[0]}, a chain longer than {SYMBOLIC_DEPTH}")
