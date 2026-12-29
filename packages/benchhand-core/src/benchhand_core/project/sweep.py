# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The sweep of gone worktrees (design-v8.7 §§3, 9; bead bhn-gp6tx.1) [E13].

A worktree is *live* while git keeps its admin dir: the main worktree, and each name ``Repository.list_worktrees()``
returns, a worktree whose folder was deleted by hand included, until ``git worktree prune`` removes its admin dir.
A live worktree holds its id in ``<gitdir>/benchhand/worktree-id``, or no id before its first open. A ``<W>`` whose
``<wtid>`` no live worktree holds is *gone*: ``git worktree remove`` or ``git worktree prune`` deleted the id file
with the admin dir.

:func:`sweep_gone_worktrees` deletes each ref of a gone ``<W>`` (``location``, ``head``, ``intent``,
``pending-save``) by matching delete, each followed by B2, and writes nothing else: a pending save of a gone
worktree is never resumed, and the version tag it published, if any, stays a tag-only version. Before its first
delete it reads every root it rests on: the worktree list, each live worktree's id file, and each ``<W>`` ref of the
project, a live worktree's too, which must name an object the store holds. If one can't be read, it stops with
``gc.root_unreadable`` and deletes nothing. Its caller holds the project lock (Open step 3, Delete,
``benchhand gc``).

STUB(M2.8): a cleared pending save's published version, and STUB(M2.2a): a cleared intent's ``from`` draft, join
``worktree.gone_cleared`` with the beads that write those records."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

import pygit2
from benchhand_contracts import Finding
from benchhand_contracts.models.common.finding_schema import Severity

from benchhand_core.project.faults import fault_point
from benchhand_core.project.refs import WorktreeRef, WorktreeState, delete_ref
from benchhand_core.project.store import Store, read_worktree_id_in

__all__ = ["GONE_CLEARED", "ROOT_UNREADABLE", "ClearedWorktree", "Swept", "sweep_gone_worktrees"]

GONE_CLEARED = "worktree.gone_cleared"
ROOT_UNREADABLE = "gc.root_unreadable"


@dataclass(frozen=True)
class ClearedWorktree:
    """The state of the gone worktree ``worktree_id`` that a sweep deleted: the name of each ref, in name order."""

    worktree_id: str
    refs: tuple[str, ...]

    def finding(self) -> Finding:
        """``worktree.gone_cleared``, naming the worktree id and its refs."""
        message = (
            f"git no longer has the worktree {self.worktree_id}, so benchhand cleared its state: "
            f"{', '.join(self.refs)}"
        )
        return Finding(code=GONE_CLEARED, severity=Severity.info, subject=self.worktree_id, message=message)


@dataclass(frozen=True)
class Swept:
    """What a sweep cleared: one entry per gone worktree, in id order, and none when no worktree was gone."""

    cleared: tuple[ClearedWorktree, ...]

    @property
    def findings(self) -> list[Finding]:
        return [entry.finding() for entry in self.cleared]


def sweep_gone_worktrees(store: Store, project_id: str) -> Swept | Finding:
    """Delete the state of each gone worktree of the project ``project_id`` by matching delete, and say what was
    cleared; ``gc.root_unreadable`` when a root can't be read, with nothing deleted."""
    live = _live_ids(store)
    if isinstance(live, Finding):
        return live
    gone = _gone_refs(store, project_id, live)
    if isinstance(gone, Finding):
        return gone
    cleared: list[ClearedWorktree] = []
    for worktree_id in sorted(gone):
        refs = sorted(gone[worktree_id])
        for name, target in refs:
            fault_point("sweep.clearing")  # the refs before this one are deleted and synced
            delete_ref(store, name, target)
        cleared.append(ClearedWorktree(worktree_id, tuple(name for name, _ in refs)))
    return Swept(tuple(cleared))


def _unreadable(what: str, path: Path | None = None) -> Finding:
    message = f"benchhand can't read {what}, a root of the store, so the sweep deleted nothing"
    if path is None:
        return Finding(code=ROOT_UNREADABLE, severity=Severity.error, subject="repository", message=message)
    return Finding(
        code=ROOT_UNREADABLE,
        severity=Severity.error,
        subject="repository",
        host_path=str(path),
        message=message,
    )


def _live_ids(store: Store) -> set[str] | Finding:
    """The id of each live worktree that has one: the main worktree's, whose git dir is the common dir, and each
    linked worktree's that git lists."""
    try:
        names = store.repo.list_worktrees()
    except pygit2.GitError:
        return _unreadable("the repository's list of worktrees", store.common_dir / "worktrees")
    live: set[str] = set()
    for git_dir in [store.common_dir, *(store.common_dir / "worktrees" / name for name in names)]:
        try:
            found = read_worktree_id_in(git_dir)
        except OSError:
            return _unreadable("a live worktree's id file", git_dir)
        if isinstance(found, Finding):
            return _unreadable("a live worktree's id file", git_dir)
        if found is not None:
            live.add(found)
    return live


def _gone_refs(
    store: Store, project_id: str, live: set[str]
) -> dict[str, list[tuple[WorktreeRef, pygit2.Oid]]] | Finding:
    """Each ref of a gone worktree's state of the project, with the target it names, by worktree id. Every ``<W>``
    ref of the project is read first, a live worktree's too: one that names no object the store holds is
    ``gc.root_unreadable``."""
    gone: dict[str, list[tuple[WorktreeRef, pygit2.Oid]]] = {}
    try:
        for name in list(store.repo.references):
            parsed = WorktreeState.of(name, project_id)
            if parsed is None:
                continue
            target = _held_target(store, name)
            if target is None:
                return _unreadable(f"the ref {name}")
            state, kind = parsed
            if state.worktree_id not in live:
                gone.setdefault(state.worktree_id, []).append((state.ref(kind), target))
    except pygit2.GitError:
        return _unreadable("the repository's refs")
    return gone


def _held_target(store: Store, name: str) -> pygit2.Oid | None:
    """The object the ref ``name`` names, or None when it is gone, symbolic, or names an object the store lacks."""
    reference = store.repo.references.get(name)
    target = None if reference is None else reference.target
    if not isinstance(target, pygit2.Oid) or target not in store.repo:
        return None
    return target
