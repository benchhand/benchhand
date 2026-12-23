# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""Explicit drafts: the project's source as a commit under ``<P>/drafts/<wt>/`` (design-v8.7 §§3, 5 Draft; bead
bhn-gp6tx.4).

:func:`take_draft`, under the project lock: capture against ``<W>/head`` H (:mod:`~benchhand_core.project.capture`),
and stop with H when the captured tree is H's: equal to H's whole tree when H is a draft, whose tree is source
only, and for every captured path as H holds it when H is a named save, whose tree holds the repository's other
files too. Otherwise commit that tree of the captured source only,
whose parent is the commit ``HEAD`` names, the base the next named save builds on, or none in an unborn
repository (RI-5). Then B1, create ``<P>/drafts/<wt>/<ulid>``, move ``<W>/head`` from H to the draft by matching
update (create-only when H is absent), and B2; the ref helpers run both barriers. ``<wt>`` is the worktree's name:
``main`` for the main worktree, and its folder under ``.git/worktrees/`` for a linked one. Nothing is parsed, so a
file that isn't valid TOML is drafted as it is.

While ``<W>/intent`` exists, :func:`take_draft` refuses with the plan's ``write.interrupted`` and writes nothing
(design-v8.7 §5 Write plans: every mutator, the autosaver included, refuses while an intent exists).

**Retention** (design-v8.7 §9; bead bhn-dvcjf.1). Each :func:`take_draft` that reaches the capture, whether it
drafts or skips, then runs :func:`prune_drafts` under the same lock: of this worktree's drafts, newest first by
ULID, one past the newest :data:`DRAFT_LIMIT` or older than :data:`DRAFT_MAX_AGE_DAYS` is deleted by matching
delete, unless it names a commit that a ``<W>/head`` of the project names, or that a ``<W>/intent`` names as its
plan's ``from`` or ``to`` (the intent commit's parents). A ``<W>`` ref that can't be read as one of those stops the
prune, and nothing is deleted.

The pending-save recovery every mutator runs first arrives with M2.8."""

from __future__ import annotations

import time
from dataclasses import dataclass, replace

import pygit2
from benchhand_contracts import Finding

from benchhand_core.project.capture import Captured, capture
from benchhand_core.project.open import Opened
from benchhand_core.project.plan import interrupted
from benchhand_core.project.plan_records import PlanSite
from benchhand_core.project.refs import (
    REF_ROOT,
    RefMovedError,
    WorktreeState,
    create_ref,
    delete_ref,
    update_ref,
    worktree_states,
)
from benchhand_core.project.store import Store, find_store
from benchhand_core.project.ulid import is_ulid, new_ulid, ulid_ms
from benchhand_core.storage.lock import hold_store_lock

__all__ = [
    "DRAFT_LIMIT",
    "DRAFT_MAX_AGE_DAYS",
    "DRAFT_MESSAGE",
    "Drafted",
    "draft_refs",
    "prune_drafts",
    "take_draft",
    "worktree_name",
]

DRAFT_MESSAGE = "benchhand: draft\n"
DRAFT_LIMIT = 200
DRAFT_MAX_AGE_DAYS = 14
MAIN_WORKTREE = "main"
_DAY_MS = 86_400_000
_SIGNATURE = ("benchhand", "benchhand@localhost")  # when the repository's config names no user


@dataclass(frozen=True)
class Drafted:
    """A draft taken, or skipped: ``draft`` is the new commit, or None when the source was H's; ``head`` is what
    ``<W>/head`` names now; ``findings`` are the capture's warnings; ``pruned`` names the draft refs retention
    deleted."""

    draft: pygit2.Oid | None
    head: pygit2.Oid
    findings: tuple[Finding, ...] = ()
    pruned: tuple[str, ...] = ()


def draft_refs(project_id: str, worktree: str) -> str:
    """``<P>/drafts/<wt>/``: the folder of refs that holds the worktree ``worktree``'s drafts of ``project_id``."""
    return f"{REF_ROOT}{project_id}/drafts/{worktree}/"


def worktree_name(store: Store) -> str:
    """``<wt>``: ``main`` for the main worktree, and a linked worktree's name, its folder under ``.git/worktrees/``."""
    return MAIN_WORKTREE if store.git_dir == store.common_dir else store.git_dir.name


def take_draft(opened: Opened) -> Drafted | Finding:
    """Take a draft of the project ``opened``, then prune this worktree's drafts. A capture that refuses (source
    that changes on every attempt, a linked folder, a file past its cap, a folder that can't be read) gives its
    finding, and so does an existing ``<W>/intent``; no ref is written then. A store lock held past its wait raises
    ``StorageBusyError``."""
    store = find_store(opened.folder)
    if not isinstance(store, Store):
        raise RuntimeError(f"{opened.folder} is no longer in the repository it was opened in")
    state = WorktreeState(opened.project_id, opened.worktree_id)
    with hold_store_lock(store.common_dir, opened.project_id):
        waiting = interrupted(PlanSite(store, state, opened.folder, opened.project_path))
        if waiting is not None:
            return waiting
        drafted = _draft(store, state, opened)
        if isinstance(drafted, Finding):
            return drafted
        pruned = prune_drafts(store, opened.project_id, worktree_name(store))
    return replace(drafted, pruned=pruned)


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
    ref = f"{draft_refs(opened.project_id, worktree_name(store))}{new_ulid()}"
    create_ref(store, ref, draft, written=written)
    if head is None:
        create_ref(store, head_ref, draft)
    else:
        update_ref(store, head_ref, head.id, draft)
    return Drafted(draft, draft, captured.findings)


def prune_drafts(
    store: Store, project_id: str, worktree: str, *, now_ms: int | None = None
) -> tuple[str, ...]:
    """Delete the drafts of ``worktree`` that retention reclaims (the module's Retention), and give their ref
    names, oldest first. The caller holds the project lock. ``now_ms`` is the time the age is measured at, by
    default now. A draft ref whose name ends in no ULID, or that names no commit directly, is kept."""
    kept = _named_by_state(store, project_id)
    if kept is None:
        return ()
    prefix = draft_refs(project_id, worktree)
    drafts = sorted(
        (
            (reference.name, reference.target)
            for reference in store.repo.references.iterator()
            if reference.name.startswith(prefix) and is_ulid(reference.name[len(prefix) :])
        ),
        reverse=True,
    )
    oldest = (time.time_ns() // 1_000_000 if now_ms is None else now_ms) - DRAFT_MAX_AGE_DAYS * _DAY_MS
    pruned: list[str] = []
    for rank, (name, target) in enumerate(drafts):
        reclaimed = rank >= DRAFT_LIMIT or ulid_ms(name[len(prefix) :]) < oldest
        if (
            reclaimed
            and isinstance(target, pygit2.Oid)
            and target not in kept
            and _deleted(store, name, target)
        ):
            pruned.append(name)
    return tuple(reversed(pruned))


def _deleted(store: Store, name: str, target: pygit2.Oid) -> bool:
    """Delete the draft ref ``name`` while it names ``target``; one that moved is left as it is."""
    try:
        delete_ref(store, name, target)
    except RefMovedError:
        return False
    return True


def _named_by_state(store: Store, project_id: str) -> set[pygit2.Oid] | None:
    """Every commit that a ``<W>/head`` of the project names, and each ``from`` and ``to`` that a ``<W>/intent``
    names, or None when one of those refs can't be read so."""
    named: set[pygit2.Oid] = set()
    prefix = worktree_states(project_id)
    for reference in store.repo.references.iterator():
        found = WorktreeState.of(reference.name, project_id) if reference.name.startswith(prefix) else None
        if found is None or found[1] not in ("head", "intent"):
            continue
        target = reference.target
        if not isinstance(target, pygit2.Oid):
            return None
        if found[1] == "head":
            named.add(target)
            continue
        intent = store.repo.get(target)
        if not isinstance(intent, pygit2.Commit):
            return None
        named.update(intent.parent_ids)
    return named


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
