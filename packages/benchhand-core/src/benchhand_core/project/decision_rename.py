# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The update of a decision, and its retitle as a write plan (design-v8.7 §5 Decisions, steps 3 and 4; bead
bhn-gp6tx.13) [INV-1].

An update whose slug stays is :func:`~benchhand_core.project.decision_write.update_in_place`. A new slug renames the
file and rewrites every relative Markdown link to the old name in ``spec.md`` and ``decisions/*.md``
(:func:`~benchhand_core.project.decision_links.rewrite_links`). Under the one store lock, as a restore runs:

- take draft D (:func:`~benchhand_core.project.drafts.take_draft_held`) and read every document from D's tree, so
  the plan's ``expect`` is the bytes the rewrite read; a decision whose bytes in D aren't the caller's start is
  ``write.conflict``;
- make T, a draft of D's tree with the plan applied, whose parent is D: the new file added first, then each linking
  document replaced, then the old file deleted, so no link points at a missing file while it runs;
- begin the plan (:func:`~benchhand_core.project.plan.begin_held`): its intent, ``decision.rename``, the paths, the
  result, ``<W>/head`` moved from D to T, and the intent deleted. ``--resume`` and ``--abort`` finish a killed one.

A retry finds the plan's result: :func:`plan_reply` reads the decision from the commit the result names, and on
resume the documents T changed against D, so it returns the first reply."""

from __future__ import annotations

from collections.abc import Iterator
from pathlib import PurePosixPath

import pygit2
from benchhand_contracts import Finding
from benchhand_contracts.models.store.intent_schema import PlanKind
from benchhand_contracts.models.store.result_schema import Direction, PlanReply, ResultRecord

from benchhand_core.project.decision_links import rewrite_links
from benchhand_core.project.decision_write import (
    Current,
    DecisionChange,
    DecisionSite,
    Written,
    locked,
    new_slug,
    parsed,
    read_current,
    reply_of,
    stored_reply,
    unknown_supersedes,
    update_in_place,
    updated_document,
)
from benchhand_core.project.decisions import decision_file, named, render, slug_of_name
from benchhand_core.project.drafts import DRAFT_MESSAGE, take_draft_held
from benchhand_core.project.load import DECISIONS_DIR
from benchhand_core.project.onepath import conflict, sha256_of
from benchhand_core.project.plan import Plan, PlanStep, begin_held
from benchhand_core.project.plan_records import read_result
from benchhand_core.record.finding import error
from benchhand_core.storage.lock import StorageBusyError

__all__ = ["SPEC", "plan_reply", "update_decision"]

SPEC = "spec.md"
_EXECUTABLE = pygit2.enums.FileMode.BLOB_EXECUTABLE
_SIGNATURE = ("benchhand", "benchhand@localhost")


def update_decision(call: DecisionSite, change: DecisionChange) -> Written:
    """Update the decision ``change`` names: in place, or by a retitle when its slug changes."""
    try:
        with locked(call):
            return _stored(call, change) or _update(call, change)
    except StorageBusyError as busy:
        return Written(None, (busy.finding(),))


def _stored(call: DecisionSite, change: DecisionChange) -> Written | None:
    """A stored reply of ``op_id``, a retitle's plan reply included, or the refusal of an interrupted plan."""
    found = stored_reply(call.site, change.op_id)
    if found is not None:
        return found
    stored = read_result(call.site, change.op_id)
    if isinstance(stored, ResultRecord) and isinstance(stored.reply, PlanReply):
        return plan_reply(call, stored.reply, change.decision_id)
    return None


def _update(call: DecisionSite, change: DecisionChange) -> Written:
    current = read_current(call.folder, change.decision_id, change.sha256)
    if isinstance(current, Finding):
        return Written(None, (current,))
    if change.supersedes and (
        unknown := unknown_supersedes(call.folder, change.supersedes, change.decision_id)
    ):
        return Written(None, (unknown,))
    slug = new_slug(current, change)
    if slug == current.slug:
        return update_in_place(call, current, change)
    return _retitle(call, current, change, slug)


# --- the retitle -----------------------------------------------------------------------------------------------


def _retitle(call: DecisionSite, current: Current, change: DecisionChange, slug: str) -> Written:
    new_path = decision_file(change.decision_id, slug)
    if (call.folder / new_path).exists() or (call.folder / new_path).is_symlink():
        return Written(None, (conflict(new_path, ()),))
    drafted = take_draft_held(call.site.store, call.opened)
    if isinstance(drafted, Finding):
        return Written(None, (drafted,))
    repo = call.site.store.repo
    d = repo[drafted.head].peel(pygit2.Commit)
    held = _entry(d.tree, call.site.project_path, current.path)
    if held is None or sha256_of(repo[held.id].peel(pygit2.Blob).data) != change.sha256:
        return Written(None, (conflict(current.path, ()),))
    document = updated_document(current, change)
    body = current.body if change.body is None else change.body
    text = rewrite_links(render(document, body).decode(), new_path, current.path, new_path)
    data = text.encode()
    steps = [PlanStep(new_path, None, repo.create_blob(data), None, _mode(held.filemode))]
    rewritten: list[str] = []
    for path, entry, rewrite in _linking(repo, d.tree, call.site.project_path, current.path, new_path):
        mode = _mode(entry.filemode)
        steps.append(PlanStep(path, entry.id, repo.create_blob(rewrite), mode, mode))
        rewritten.append(path)
    steps.append(PlanStep(current.path, held.id, None, _mode(held.filemode), None))
    t = _commit(repo, d, call.site.project_path, steps)
    replayed = begin_held(call.site, Plan(PlanKind.decision_rename, change.op_id, d.id, t, steps))
    if isinstance(replayed, Finding):
        return Written(None, (replayed,))
    if not replayed.finished:
        return Written(None, replayed.findings)
    goal = Current(new_path, slug, data, document, body)
    return Written(reply_of(goal, created=False, rewritten=rewritten), replayed.findings)


def _prefixed(project_path: str, path: str) -> str:
    return (PurePosixPath(project_path) / path).as_posix()


def _entry(tree: pygit2.Tree, project_path: str, path: str) -> pygit2.Object | None:
    """The blob entry at the project path ``path`` of ``tree``, or None; a link or a folder is no document."""
    try:
        entry = tree[_prefixed(project_path, path)]
    except KeyError:
        return None
    return entry if entry.filemode in (pygit2.enums.FileMode.BLOB, _EXECUTABLE) else None


def _mode(filemode: int) -> int:
    """The permission bits an install gives a file that git keeps with ``filemode``."""
    return 0o755 if filemode == _EXECUTABLE else 0o644


def _documents(tree: pygit2.Tree, project_path: str) -> Iterator[str]:
    """The project path of ``spec.md`` and of each ``decisions/*.md`` in ``tree``."""
    yield SPEC
    try:
        folder = tree[_prefixed(project_path, DECISIONS_DIR)]
    except KeyError:
        return
    if isinstance(folder, pygit2.Tree):
        yield from (f"{DECISIONS_DIR}/{entry.name}" for entry in folder if (entry.name or "").endswith(".md"))


def _linking(
    repo: pygit2.Repository, tree: pygit2.Tree, project_path: str, old_path: str, new_path: str
) -> Iterator[tuple[str, pygit2.Object, bytes]]:
    """Each document of D other than the decision whose links to ``old_path`` a rewrite changes, with its entry and
    its new bytes. A document that isn't UTF-8 text holds no link benchhand reads."""
    for path in _documents(tree, project_path):
        entry = _entry(tree, project_path, path)
        if path == old_path or entry is None:
            continue
        try:
            text = repo[entry.id].peel(pygit2.Blob).data.decode("utf-8")
        except UnicodeDecodeError:
            continue
        rewritten = rewrite_links(text, path, old_path, new_path)
        if rewritten != text:
            yield path, entry, rewritten.encode()


def _commit(
    repo: pygit2.Repository, d: pygit2.Commit, project_path: str, steps: list[PlanStep]
) -> pygit2.Oid:
    """T: a draft of D's tree with ``steps`` applied, whose parent is D."""
    index = pygit2.Index()
    index.read_tree(d.tree)
    for step in steps:
        path = _prefixed(project_path, step.path)
        if step.target is None:
            index.remove(path)
        else:
            mode = _EXECUTABLE if step.target_mode == 0o755 else pygit2.enums.FileMode.BLOB
            index.add(pygit2.IndexEntry(path, step.target, mode))
    signature = pygit2.Signature(*_SIGNATURE)
    return repo.create_commit(None, signature, signature, DRAFT_MESSAGE, index.write_tree(repo), [d.id])


# --- a retry ---------------------------------------------------------------------------------------------------


def plan_reply(call: DecisionSite, reply: PlanReply, identifier: str) -> Written:
    """The first reply of a retitle whose plan finished: the decision as the commit the result names holds it, and
    on resume the documents that commit changed against its parent, D."""
    repo = call.site.store.repo
    commit = repo[pygit2.Oid(hex=reply.to)].peel(pygit2.Commit)
    found = _held_decision(repo, commit.tree, call.site.project_path, identifier)
    if found is None:
        message = f"the stored reply of this op_id names a commit that holds no file of {identifier}"
        return Written(None, (error("write.record_invalid", DECISIONS_DIR, message),))
    rewritten: list[str] = []
    if reply.direction is Direction.resume and commit.parents:
        changed = _changed(repo, commit.parents[0].tree, commit.tree, call.site.project_path)
        rewritten = [path for path in changed if not named([PurePosixPath(path).name], identifier)]
    return Written(reply_of(found, created=False, rewritten=rewritten))


def _held_decision(
    repo: pygit2.Repository, tree: pygit2.Tree, project_path: str, identifier: str
) -> Current | None:
    for path in _documents(tree, project_path):
        name = PurePosixPath(path).name
        slug = slug_of_name(name)
        entry = _entry(tree, project_path, path)
        if slug is None or entry is None or not named([name], identifier):
            continue
        data = repo[entry.id].peel(pygit2.Blob).data
        current = parsed(path, slug, data, identifier)
        return None if isinstance(current, Finding) else current
    return None


def _changed(
    repo: pygit2.Repository, before: pygit2.Tree, after: pygit2.Tree, project_path: str
) -> list[str]:
    """The project paths of the documents whose bytes differ between ``before`` and ``after``."""
    return [
        path
        for path in sorted({*_documents(before, project_path), *_documents(after, project_path)})
        if _blob_id(before, project_path, path) != _blob_id(after, project_path, path)
    ]


def _blob_id(tree: pygit2.Tree, project_path: str, path: str) -> pygit2.Oid | None:
    entry = _entry(tree, project_path, path)
    return None if entry is None else entry.id
