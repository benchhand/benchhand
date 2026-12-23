# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""Drafts: the project's source as a commit under ``<P>/drafts/<wtid>/`` (design-v8.7 §§3, 5 Draft; beads
bhn-gp6tx.4, bhn-dvcjf.1).

:func:`take_draft`, under the project lock: capture against ``<W>/head`` H (:mod:`~benchhand_core.project.capture`),
and stop with H when the captured tree is H's: equal to H's whole tree when H is a draft, whose tree is source
only, and for every captured path as H holds it when H is a named save, whose tree holds the repository's other
files too. Otherwise commit that tree of the captured source only,
whose parent is the commit ``HEAD`` names, the base the next named save builds on, or none in an unborn
repository (RI-5). Then B1, create ``<P>/drafts/<wtid>/<ulid>``, move ``<W>/head`` from H to the draft by matching
update (create-only when H is absent), and B2; the ref helpers run both barriers. ``<wtid>`` is the worktree's id
(:mod:`~benchhand_core.project.retention`). Nothing is parsed, so a file that isn't valid TOML is drafted as it is.

Before anything else, under the lock, :func:`take_draft` checks that the folder still holds what was opened: the
same worktree, by its id, the same project path in it, which ``<W>/location`` still records, and no other project's
``benchhand.toml``. A folder that moved, or that now holds another worktree or project, gives
``project.stale_open`` and nothing is written, so an :class:`~benchhand_core.project.open.Opened` kept across a
``git worktree move`` never drafts another worktree's files into its own head. A ``benchhand.toml`` that can't be
read, or that names no project id, is no other project, and is drafted as it is.

While ``<W>/intent`` exists, :func:`take_draft` refuses with the plan's ``write.interrupted`` and writes nothing
(design-v8.7 §5 Write plans: every mutator, the autosaver included, refuses while an intent exists).

Each :func:`take_draft` that reaches the capture, whether it drafts or skips, then runs
:func:`~benchhand_core.project.retention.prune_drafts` over its own worktree's bucket under the same lock; a root
it can't read adds its ``gc.root_unreadable`` to the findings, and nothing is pruned.

The pending-save recovery every mutator runs first arrives with M2.8."""

from __future__ import annotations

import os
from dataclasses import dataclass, replace
from pathlib import Path

import pygit2
from benchhand_contracts import Finding
from benchhand_contracts.models.common.finding_schema import Severity

from benchhand_core.project.capture import Captured, capture
from benchhand_core.project.open import ROOT_PATH, Opened
from benchhand_core.project.plan import interrupted
from benchhand_core.project.plan_records import PlanSite
from benchhand_core.project.refs import WorktreeState, create_ref, update_ref
from benchhand_core.project.retention import draft_refs, prune_drafts
from benchhand_core.project.settings import load_project_settings
from benchhand_core.project.store import Store, find_store, location_ref, read_location, read_worktree_id
from benchhand_core.project.ulid import new_ulid
from benchhand_core.storage.lock import hold_store_lock

__all__ = ["DRAFT_MESSAGE", "STALE_OPEN", "Drafted", "take_draft"]

DRAFT_MESSAGE = "benchhand: draft\n"
STALE_OPEN = "project.stale_open"
_SIGNATURE = ("benchhand", "benchhand@localhost")  # when the repository's config names no user


@dataclass(frozen=True)
class Drafted:
    """A draft taken, or skipped: ``draft`` is the new commit, or None when the source was H's; ``head`` is what
    ``<W>/head`` names now; ``findings`` are the capture's warnings and retention's ``gc.root_unreadable``;
    ``pruned`` names the draft refs retention deleted."""

    draft: pygit2.Oid | None
    head: pygit2.Oid
    findings: tuple[Finding, ...] = ()
    pruned: tuple[str, ...] = ()


def take_draft(opened: Opened) -> Drafted | Finding:
    """Take a draft of the project ``opened``, then prune this worktree's drafts. A folder that no longer holds
    what was opened gives ``project.stale_open``; a capture that refuses (source that changes on every attempt, a
    linked folder, a file past its cap, a folder that can't be read) gives its finding, and so does an existing
    ``<W>/intent``; no ref is written then. A store lock held past its wait raises ``StorageBusyError``."""
    store = find_store(opened.folder)
    if not isinstance(store, Store):
        return _stale(opened, "is no longer in a git repository")
    state = WorktreeState(opened.project_id, opened.worktree_id)
    with hold_store_lock(store.common_dir, opened.project_id):
        refused = _changed(store, opened) or interrupted(
            PlanSite(store, state, opened.folder, opened.project_path)
        )
        if refused is not None:
            return refused
        drafted = _draft(store, state, opened)
        if isinstance(drafted, Finding):
            return drafted
        pruned = prune_drafts(store, opened.project_id, opened.worktree_id)
    if isinstance(pruned, Finding):
        return replace(drafted, findings=(*drafted.findings, pruned))
    return replace(drafted, pruned=pruned)


def _stale(opened: Opened, what: str) -> Finding:
    message = (
        f"the folder {opened.folder} {what}, so it no longer holds the project as it was opened, and nothing was "
        "written; open the project again"
    )
    return Finding(code=STALE_OPEN, severity=Severity.error, subject="project", message=message)


def _changed(store: Store, opened: Opened) -> Finding | None:
    """``project.stale_open`` when the folder no longer holds what ``opened`` opened: another worktree, another
    path in it, a location ``<W>/location`` no longer records, or another project's ``benchhand.toml``."""
    if read_worktree_id(store) != opened.worktree_id:
        return _stale(opened, "now holds another worktree")
    if _path_in(store, opened.folder) != opened.project_path:
        return _stale(opened, "is at another place in its worktree")
    if read_location(store, location_ref(opened.project_id, opened.worktree_id)) != opened.project_path:
        return _stale(opened, "is no longer where this worktree records the project")
    model = load_project_settings(opened.folder).model
    named = None if model is None or model.project is None else model.project.id
    if named not in (None, opened.project_id):
        return _stale(opened, "now holds another project")
    return None


def _path_in(store: Store, folder: Path) -> str | None:
    try:
        relative = Path(os.path.realpath(folder)).relative_to(store.workdir)
    except ValueError:
        return None
    return relative.as_posix() if relative.parts else ROOT_PATH


def _draft(store: Store, state: WorktreeState, opened: Opened) -> Drafted | Finding:
    head_ref = state.ref("head")
    reference = store.repo.references.get(head_ref)
    head = None if reference is None else store.repo[reference.target].peel(pygit2.Commit)
    captured = capture(store.repo, opened.folder, opened.project_path, None if head is None else head.tree)
    if isinstance(captured, Finding):
        return captured
    tree = _tree(store.repo, captured)
    if head is not None and _unchanged(captured, tree, head):
        return Drafted(None, head.id, captured.findings)
    draft, written = _commit(store.repo, captured, tree)
    ref = f"{draft_refs(opened.project_id, opened.worktree_id)}{new_ulid()}"
    create_ref(store, ref, draft, written=written)
    if head is None:
        create_ref(store, head_ref, draft)
    else:
        update_ref(store, head_ref, head.id, draft)
    return Drafted(draft, draft, captured.findings)


def _unchanged(captured: Captured, tree: pygit2.Oid, head: pygit2.Commit) -> bool:
    """Whether the captured tree ``tree`` is H's. A draft's tree holds the source only, so the whole trees are
    compared, and a path a draft carried that no config makes source any more counts as a change."""
    if head.message == DRAFT_MESSAGE:
        return tree == head.tree_id
    return _as_in(captured, head.tree)


def _as_in(captured: Captured, tree: pygit2.Tree) -> bool:
    """Whether every path of the capture is as ``tree`` holds it: the same blob and mode, or absent from both."""
    for path, file in captured.files.items():
        try:
            entry = tree[path]
        except KeyError:
            entry = None
        held = None if entry is None or isinstance(entry, pygit2.Tree) else (entry.id, entry.filemode)
        if held != (None if file is None else (file.oid, file.mode)):
            return False
    return True


def _tree(repo: pygit2.Repository, captured: Captured) -> pygit2.Oid:
    """Write the tree of the captured files."""
    index = pygit2.Index()
    for path, file in captured.files.items():
        if file is not None:
            index.add(pygit2.IndexEntry(path, file.oid, file.mode))
    return index.write_tree(repo)


def _commit(
    repo: pygit2.Repository, captured: Captured, tree: pygit2.Oid
) -> tuple[pygit2.Oid, list[pygit2.Oid]]:
    """Write the draft's commit of ``tree``; give the commit and every other object it names."""
    parents = [] if repo.head_is_unborn else [repo.head.peel(pygit2.Commit).id]
    signature = _signature(repo)
    commit = repo.create_commit(None, signature, signature, DRAFT_MESSAGE, tree, parents)
    return commit, [*captured.blobs(), *_trees(repo, tree)]


def _trees(repo: pygit2.Repository, oid: pygit2.Oid) -> list[pygit2.Oid]:
    tree = repo[oid]
    if not isinstance(tree, pygit2.Tree):
        return []
    found = [oid]
    for entry in tree:
        if isinstance(entry, pygit2.Tree):
            found.extend(_trees(repo, entry.id))
    return found


def _signature(repo: pygit2.Repository) -> pygit2.Signature:
    try:
        return repo.default_signature
    except KeyError:
        return pygit2.Signature(*_SIGNATURE)
