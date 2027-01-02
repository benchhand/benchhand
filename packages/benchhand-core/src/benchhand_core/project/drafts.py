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

Once it holds the lock, :func:`take_draft` finds the repository of the folder again, so a worktree that moved
while it waited is never drafted from the one found before, and checks that the folder still holds what was
opened: the same repository as the lock it holds, the same worktree, by its id, the same project path in it, and
the one ``<W>/location`` still records. It checks that again right before it publishes the draft, and the
captured ``benchhand.toml`` must name no other project: its ``[project] id`` is read from the captured bytes on
their own, apart from the rest of the settings, so a valid id of another project counts whatever else the file
holds. A folder that moved, or that now holds another worktree or project, gives ``project.stale_open`` and no
ref is written, so an :class:`~benchhand_core.project.open.Opened` kept across a ``git worktree move`` never
drafts another worktree's files into its own head. A ``benchhand.toml`` that isn't TOML, or that names no project
id, is no other project, and is drafted as it is.

Before it writes, :func:`take_draft` runs every mutator's admission (:mod:`~benchhand_core.project.admission`):
while ``<W>/intent`` exists it refuses with the plan's ``write.interrupted`` and writes nothing (design-v8.7 §5
Write plans: every mutator, the autosaver included, refuses while an intent exists), and a named save a crash
interrupted is settled first (M2.8).

Each :func:`take_draft` that reaches the capture, whether it drafts or skips, then runs
:func:`~benchhand_core.project.retention.prune_drafts` over its own worktree's bucket under the same lock; a root
it can't read adds its ``gc.root_unreadable`` to the findings, and the pass prunes no more drafts. Then it runs
:func:`~benchhand_core.project.retention.prune_results` over the worktree's results bucket.

A named save's refusal drafts its capture through :func:`draft_captured`, under the locks and checks of the save."""

from __future__ import annotations

import os
import tomllib
from dataclasses import dataclass, replace
from pathlib import Path

import pygit2
from benchhand_contracts import Finding
from benchhand_contracts.models.common.finding_schema import Severity
from pygit2.enums import FileMode

from benchhand_core.project.admission import admit
from benchhand_core.project.capture import Captured, capture
from benchhand_core.project.open import ROOT_PATH, STALE_OPEN, Opened
from benchhand_core.project.plan_records import PlanSite
from benchhand_core.project.refs import WorktreeState, create_ref, update_ref
from benchhand_core.project.retention import draft_refs, prune_drafts, prune_results
from benchhand_core.project.settings import CONFIG_FILE
from benchhand_core.project.store import Store, find_store, location_ref, read_location, read_worktree_id
from benchhand_core.project.ulid import is_project_id, new_ulid
from benchhand_core.storage.lock import hold_store_lock

__all__ = [
    "DRAFT_MESSAGE",
    "STALE_OPEN",
    "Drafted",
    "captured_project_id",
    "draft_captured",
    "found_again",
    "take_draft",
    "take_draft_held",
]

DRAFT_MESSAGE = "benchhand: draft\n"
_SIGNATURE = ("benchhand", "benchhand@localhost")  # when the repository's config names no user


@dataclass(frozen=True)
class Drafted:
    """A draft taken, or skipped: ``draft`` is the new commit, or None when the source was H's; ``head`` is what
    ``<W>/head`` names now; ``findings`` are the capture's warnings and retention's ``gc.root_unreadable``;
    ``pruned`` names the draft refs retention deleted, and ``pruned_results`` the expired results it deleted
    (:func:`~benchhand_core.project.retention.prune_results`); ``captured`` is the capture it was taken from, with
    each file's permission bits."""

    draft: pygit2.Oid | None
    head: pygit2.Oid
    findings: tuple[Finding, ...] = ()
    pruned: tuple[str, ...] = ()
    pruned_results: tuple[str, ...] = ()
    captured: Captured | None = None


def take_draft(opened: Opened) -> Drafted | Finding:
    """Take a draft of the project ``opened``, then prune this worktree's drafts. A folder that no longer holds
    what was opened gives ``project.stale_open``; a capture that refuses (source that changes on every attempt, a
    linked folder, a file past its cap, a folder that can't be read) gives its finding, and so does an existing
    ``<W>/intent``; no ref is written then. A store lock held past its wait raises ``StorageBusyError``."""
    found = find_store(opened.folder)
    if not isinstance(found, Store):
        return _stale(opened, "is no longer in a git repository")
    with hold_store_lock(found.common_dir, opened.project_id):
        return take_draft_held(found, opened)


def take_draft_held(held: Store, opened: Opened) -> Drafted | Finding:
    """:func:`take_draft` for a caller that holds the project's store lock in ``held``, such as a decision retitle,
    which drafts and plans under one lock (design-v8.7 §5 Decisions, step 4). It admits the mutator first
    (:func:`~benchhand_core.project.admission.admit`)."""
    store = found_again(opened, held)
    if isinstance(store, Finding):
        return store
    state = WorktreeState(opened.project_id, opened.worktree_id)
    settled = admit(PlanSite(store, state, opened.folder, opened.project_path))
    if isinstance(settled, Finding):
        return settled
    drafted = _draft(store, state, opened)
    if isinstance(drafted, Finding):
        return drafted
    pruned = prune_drafts(store, opened.project_id, opened.worktree_id)
    expired = prune_results(store, opened.project_id, opened.worktree_id)
    findings = (*settled, *drafted.findings, *(() if pruned.finding is None else (pruned.finding,)))
    return replace(drafted, findings=findings, pruned=pruned.names, pruned_results=expired)


def _stale(opened: Opened, what: str) -> Finding:
    message = (
        f"the folder {opened.folder} {what}, so it no longer holds the project as it was opened, and nothing was "
        "written; open the project again"
    )
    return Finding(code=STALE_OPEN, severity=Severity.error, subject="project", message=message)


def found_again(opened: Opened, held: Store) -> Store | Finding:
    """The repository of the folder ``opened`` found again: ``project.stale_open`` unless it is still the
    repository and worktree of ``held``, the store whose lock is held or that the capture read, and the folder
    still holds what ``opened`` opened (:func:`_changed`)."""
    store = find_store(opened.folder)
    if not isinstance(store, Store):
        return _stale(opened, "is no longer in a git repository")
    if store.common_dir != held.common_dir:
        return _stale(opened, "is now in another repository")
    if store.git_dir != held.git_dir:
        return _stale(opened, "now holds another worktree")
    changed = _changed(store, opened)
    return store if changed is None else changed


def _changed(store: Store, opened: Opened) -> Finding | None:
    """``project.stale_open`` when the folder no longer holds what ``opened`` opened: another worktree, another
    path in it, or a location ``<W>/location`` no longer records."""
    if read_worktree_id(store) != opened.worktree_id:
        return _stale(opened, "now holds another worktree")
    if _path_in(store, opened.folder) != opened.project_path:
        return _stale(opened, "is at another place in its worktree")
    if read_location(store, location_ref(opened.project_id, opened.worktree_id)) != opened.project_path:
        return _stale(opened, "is no longer where this worktree records the project")
    return None


def captured_project_id(repo: pygit2.Repository, captured: Captured, project_path: str) -> str | None:
    """The project id the captured ``benchhand.toml`` names in ``[project] id``, read from its bytes on their own;
    None when it is absent, a link, not TOML, or names no project id."""
    file = captured.files.get(CONFIG_FILE if project_path == ROOT_PATH else f"{project_path}/{CONFIG_FILE}")
    blob = None if file is None or file.mode == FileMode.LINK else repo.get(file.oid)
    if not isinstance(blob, pygit2.Blob):
        return None
    try:
        document = tomllib.loads(blob.data.decode("utf-8"))
    except (UnicodeDecodeError, tomllib.TOMLDecodeError):
        return None
    project = document.get("project")
    named = project.get("id") if isinstance(project, dict) else None
    return named if is_project_id(named) else None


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
    # A draft takes what is there: no bound on the glob matches keeps a user from an autosave (a named save's is).
    captured = capture(
        store.repo, opened.folder, opened.project_path, None if head is None else head.tree, bounded=False
    )
    if isinstance(captured, Finding):
        return captured
    if captured_project_id(store.repo, captured, opened.project_path) not in (None, opened.project_id):
        return _stale(opened, "now holds another project")
    tree = _tree(store.repo, captured)
    if head is not None and _unchanged(captured, tree, head):
        return Drafted(None, head.id, captured.findings, captured=captured)
    draft, written = _commit(store.repo, captured, tree)
    moved = found_again(opened, store)
    if isinstance(moved, Finding):
        return moved
    _publish(store, state, head, draft, written)
    return Drafted(draft, draft, captured.findings, captured=captured)


def draft_captured(
    store: Store, state: WorktreeState, head: pygit2.Commit | None, captured: Captured
) -> Drafted:
    """Commit the capture ``captured`` as a draft after H, ``head``, and move ``<W>/head`` to it; a capture whose
    tree is H's is no draft. For a named save's refusal: the caller holds the project lock and has checked its
    site and the captured project id."""
    tree = _tree(store.repo, captured)
    if head is not None and _unchanged(captured, tree, head):
        return Drafted(None, head.id, captured.findings)
    draft, written = _commit(store.repo, captured, tree)
    _publish(store, state, head, draft, written)
    return Drafted(draft, draft, captured.findings)


def _publish(
    store: Store,
    state: WorktreeState,
    head: pygit2.Commit | None,
    draft: pygit2.Oid,
    written: list[pygit2.Oid],
) -> None:
    """Create the draft's ref under ``<P>/drafts/<wtid>/``, then move ``<W>/head`` from H to it."""
    head_ref = state.ref("head")
    ref = f"{draft_refs(state.project_id, state.worktree_id)}{new_ulid()}"
    create_ref(store, ref, draft, written=written)
    if head is None:
        create_ref(store, head_ref, draft)
    else:
        update_ref(store, head_ref, head.id, draft)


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
