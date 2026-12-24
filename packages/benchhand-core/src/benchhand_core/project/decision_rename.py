# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The update of a decision, and its retitle as a write plan (design-v8.7 §5 Decisions, steps 3 and 4; bead
bhn-gp6tx.13) [INV-1].

An update whose slug stays is :func:`~benchhand_core.project.decision_write.update_in_place`. A new slug renames the
file and rewrites every relative Markdown link to the old name in ``spec.md`` and ``decisions/*.md``
(:func:`~benchhand_core.project.decision_links.rewrite_links`). Under the one store lock, as a restore runs:

- take draft D (:func:`~benchhand_core.project.drafts.take_draft_held`) and read every source document from D's
  tree, so the plan's ``expect`` is the bytes the rewrite read; a decision whose bytes in D aren't the caller's
  start is ``write.conflict``. A ``decisions/*.md`` that isn't source, such as ``decisions/notes.md``, is read from
  disk, contained and bounded, and both its blobs, the bytes read and the rewritten ones, are kept by the plan's
  intent, since neither D nor T holds them, so no ``git gc`` while the plan is interrupted prunes either side;
- rewrite only the Markdown body of a decision file: its front matter keeps its bytes, a ``spec.md`` or another
  file without front matter is rewritten whole. Each rendered file stays within the cap every reader of a decision
  reads, checked as each document is rewritten, the reads within :data:`MAX_LINKED_BYTES` and :data:`MAX_LINKED_FILES`, and the reply within its result's
  read cap, or the retitle is refused with nothing written;
- make T, a draft of D's tree with the plan applied, whose parent is D: the new file added first, then each linking
  document replaced, then the old file deleted, so no link points at a missing file while it runs. Each path's
  install takes the permission bits the capture read, not git's mode, so a file at ``0600`` stays ``0600``;
- begin the plan (:func:`~benchhand_core.project.plan.begin_held`): right before its intent, and again right before
  the new file's install, the decision is checked again, still the one file of its id and still the caller's bytes,
  and the new name still free, so a file an editor moved to another slug meanwhile is ``write.conflict`` with
  nothing written; B1 covers T and every object made for it. A move of the old file, or of a document the plan
  rewrites, once the new one is installed is ``write.conflict``: an absent file of the plan counts as its own only
  when a slot of the plan holds it, so nothing an editor moved is recreated, and the run takes the new file and its
  rewrites back at once and leaves the editor's file where it is, with no plan left interrupted. A replay of a
  killed retitle resumes only while no file but the old and the new one holds the decision's id. Then the intent, ``decision.rename``, the paths, the result, ``<W>/head`` moved from D to T, and the
  intent deleted. ``--resume`` and ``--abort`` finish a killed one.

The plan's result holds the decision's reply in the direction it finished, read from the blob it installed
(:mod:`~benchhand_core.project.plan`), so the first reply, a retry and ``record.read`` give the same digest, and a
retry after another draft needs no commit that git may prune."""

from __future__ import annotations

import os
import stat
from collections.abc import Iterator
from dataclasses import dataclass, field
from pathlib import PurePosixPath

import pygit2
from benchhand_contracts import Finding
from benchhand_contracts.models.common.finding_schema import Severity
from benchhand_contracts.models.store.intent_schema import PlanKind
from benchhand_contracts.models.store.result_schema import (
    DecisionReply,
    Direction,
    Kind,
    PlanReply,
    ResultRecord,
)

from benchhand_core.project.capture import Captured
from benchhand_core.project.decision_links import rewrite_links
from benchhand_core.project.decision_write import (
    DecisionChange,
    DecisionSite,
    Written,
    bounded,
    new_slug,
    read_current,
    settled_run,
    stored_reply,
    unknown_supersedes,
    update_in_place,
    updated_document,
)
from benchhand_core.project.decisions import (
    Current,
    decision_file,
    decision_names,
    named,
    render,
    reply_of,
)
from benchhand_core.project.drafts import DRAFT_MESSAGE, take_draft_held
from benchhand_core.project.load import DECISIONS_DIR, FRONT_MATTER
from benchhand_core.project.onepath import conflict, sha256_of
from benchhand_core.project.pending_save import SYNC_FAILED
from benchhand_core.project.plan import Plan, PlanStep, Replayed, begin_held
from benchhand_core.project.plan import stored_reply as finished_reply
from benchhand_core.project.plan_records import RECORD_INVALID, read_result, result_too_large, utc_now
from benchhand_core.project.read import TOML_CAP_BYTES, too_large_finding
from benchhand_core.project.refs import RefSyncError
from benchhand_core.project.slots import observe_below
from benchhand_core.record.finding import error
from benchhand_core.storage.inside import FileOverCapError, NotRegularFileError, read_regular_below

__all__ = [
    "MAX_LINKED_BYTES",
    "MAX_LINKED_FILES",
    "SPEC",
    "draft_with_steps",
    "plan_reply",
    "update_decision",
]

SPEC = "spec.md"
MAX_LINKED_FILES = 2000
"""The most documents one retitle reads for links to rewrite."""
MAX_LINKED_BYTES = 64 * 1024 * 1024
"""The most bytes of documents one retitle reads for links to rewrite, in all."""
_EXECUTABLE = pygit2.enums.FileMode.BLOB_EXECUTABLE
_SIGNATURE = ("benchhand", "benchhand@localhost")


def update_decision(call: DecisionSite, change: DecisionChange) -> Written:
    """Update the decision ``change`` names: in place, or by a retitle when its slug changes."""

    try:
        return settled_run(call, lambda: _stored(call, change) or _update(call, change))
    except RefSyncError as failed:
        return Written(None, (_unsynced(failed),))


def _unsynced(failed: RefSyncError) -> Finding:
    """A B2 of the retitle's plan that failed: no reply is given before that barrier holds (ADR-0032 decision 23).
    The refs are as they were, and a retry with the same ``op_id`` runs the barrier again."""
    message = (
        f"{failed.ref} couldn't be synced to disk, so the update reports no result yet; a retry with the same "
        "op_id syncs it again"
    )
    return error(SYNC_FAILED, DECISIONS_DIR, message, subject=failed.ref)


def _stored(call: DecisionSite, change: DecisionChange) -> Written | None:
    """A stored reply of ``op_id``, a retitle's plan reply included, or the refusal of an interrupted plan. A
    retitle's reply goes through :func:`~benchhand_core.project.plan.stored_reply`: while ``<W>/intent`` still
    carries its ``op_id``, the plan is unfinished and the call is ``write.interrupted``, never the stored reply. A
    kill at ``result.created`` leaves ``<W>/head`` at D, a later one at the goal; either way a replay finishes the
    plan. Once the intent is gone, its delete's B2 runs again first, and a failed sync raises ``RefSyncError``, which
    :func:`update_decision` reports as ``store.sync_failed``."""
    stored = read_result(call.site, change.op_id)
    if isinstance(stored, ResultRecord) and isinstance(stored.reply, PlanReply):
        return plan_reply(finished_reply(call.site, stored), change.decision_id)
    return stored_reply(call.site, change.op_id)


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


def plan_reply(replayed: Replayed | Finding, identifier: str) -> Written:
    """A retitle's reply as its plan gave it, run or stored: the refusal, as an error, of a plan that didn't run,
    such as ``write.interrupted``; the findings of one that stopped; ``write.record_invalid`` for a result of
    another plan, such as a restore's; else the decision's reply with the plan's findings."""
    if isinstance(replayed, Finding):
        return Written(None, (replayed.model_copy(update={"severity": Severity.error}),))
    if not replayed.finished:
        return Written(None, replayed.findings)
    if replayed.decision is None or replayed.decision.decision != identifier:
        message = f"the stored reply of this op_id is no retitle of {identifier}; name a new op_id"
        return Written(None, (error(RECORD_INVALID, DECISIONS_DIR, message), *replayed.findings))
    return Written(replayed.decision, replayed.findings)


# --- the retitle -----------------------------------------------------------------------------------------------


@dataclass(frozen=True)
class _Document:
    """A document the retitle rewrites: its path, the blob it reads as, its new bytes, and its permission bits.
    ``kept`` marks one read from disk, which D's tree doesn't hold."""

    path: str
    expect: pygit2.Oid
    data: bytes
    mode: int
    kept: bool = False


@dataclass
class _Budget:
    """The reads of one retitle's link scan, against :data:`MAX_LINKED_FILES` and :data:`MAX_LINKED_BYTES`."""

    files: int = 0
    size: int = 0

    def take(self, path: str, size: int) -> Finding | None:
        """Count one more document of ``size`` bytes, before it is read; the refusal once past a limit."""
        self.files += 1
        self.size += size
        if self.files > MAX_LINKED_FILES:
            return _past(path, MAX_LINKED_FILES, "files", "record.link_files")
        if self.size > MAX_LINKED_BYTES:
            return _past(path, MAX_LINKED_BYTES, "bytes", "record.link_bytes")
        return None


def _past(path: str, limit: int, counted: str, name: str) -> Finding:
    message = f"the documents a retitle reads for links are past the limit of {limit:,} {counted} ({name})"
    return error("record.too_large", path, message, subject=name)


@dataclass(frozen=True)
class _Retitle:
    """One retitle's inputs: the call, the decision as it reads now, the change, its new slug and path, and D."""

    call: DecisionSite
    current: Current
    change: DecisionChange
    slug: str
    new_path: str
    d: pygit2.Commit
    captured: Captured | None = None
    read: _Budget = field(default_factory=_Budget)

    @property
    def repo(self) -> pygit2.Repository:
        return self.call.site.store.repo

    @property
    def project_path(self) -> str:
        return self.call.site.project_path

    def mode(self, path: str, entry: pygit2.Object) -> int:
        """The permission bits the capture read at ``path``, else the ones git's mode ``entry`` implies."""
        file = None if self.captured is None else self.captured.files.get(_prefixed(self.project_path, path))
        if file is not None and file.permissions is not None:
            return file.permissions
        return 0o755 if entry.filemode == _EXECUTABLE else 0o644


def _retitle(call: DecisionSite, current: Current, change: DecisionChange, slug: str) -> Written:
    new_path = decision_file(change.decision_id, slug)
    if observe_below(call.folder, new_path, TOML_CAP_BYTES).sha256 is not None:
        return Written(None, (conflict(new_path, ()),))
    drafted = take_draft_held(call.site.store, call.opened)
    if isinstance(drafted, Finding):
        return Written(None, (drafted,))
    d = call.site.store.repo[drafted.head].peel(pygit2.Commit)
    retitle = _Retitle(call, current, change, slug, new_path, d, drafted.captured)
    held = _entry(d.tree, retitle.project_path, current.path)
    if held is None or sha256_of(retitle.repo[held.id].peel(pygit2.Blob).data) != change.sha256:
        return Written(None, (conflict(current.path, ()),))
    return _planned(retitle, held)


def _planned(retitle: _Retitle, held: pygit2.Object) -> Written:
    """Render the decision and its linking documents, check every bound, then begin the plan."""
    current, change, new_path = retitle.current, retitle.change, retitle.new_path
    document = updated_document(current, change)
    body = rewrite_links(
        current.body if change.body is None else change.body, new_path, current.path, new_path
    )
    data = render(document, body)
    documents = _linking(retitle)
    if isinstance(documents, Finding):
        return Written(None, (documents,))
    goal = Current(new_path, retitle.slug, data, document, body)
    reply = reply_of(goal, created=False, rewritten=[doc.path for doc in documents])
    refused = bounded(new_path, data) or _reply_too_large(change.op_id, reply)
    if refused is not None:
        return Written(None, (refused,))
    repo = retitle.repo
    mode = retitle.mode(current.path, held)
    blobs = [repo.create_blob(data)]
    steps = [PlanStep(new_path, None, blobs[0], None, mode)]
    for doc in documents:
        blobs.append(repo.create_blob(doc.data))
        steps.append(PlanStep(doc.path, doc.expect, blobs[-1], doc.mode, doc.mode))
    steps.append(PlanStep(current.path, held.id, None, mode, None))
    kept = [
        oid for doc, blob in zip(documents, blobs[1:], strict=True) if doc.kept for oid in (doc.expect, blob)
    ]
    return _begin(retitle, steps, [*blobs, *kept], kept)


def _begin(
    retitle: _Retitle, steps: list[PlanStep], blobs: list[pygit2.Oid], kept: list[pygit2.Oid]
) -> Written:
    t, trees = draft_with_steps(retitle.repo, retitle.d, retitle.project_path, steps)
    plan = Plan(
        PlanKind.decision_rename,
        retitle.change.op_id,
        retitle.d.id,
        t,
        steps,
        written=[t, *trees, *blobs],
        kept=kept,
        recheck=lambda: _moved(retitle),
    )
    return plan_reply(begin_held(retitle.call.site, plan), retitle.change.decision_id)


def _moved(retitle: _Retitle) -> Finding | None:
    """The check right before the plan's intent: ``write.conflict`` when the decision is no longer the one file
    of its id holding the caller's bytes, as when an editor moved it to another slug, or the new name is taken."""
    folder, current = retitle.call.folder, retitle.current
    names = named(decision_names(folder), retitle.change.decision_id)
    if names != [PurePosixPath(current.path).name]:
        return conflict(current.path, ())
    if observe_below(folder, current.path, TOML_CAP_BYTES).sha256 != retitle.change.sha256:
        return conflict(current.path, ())
    if observe_below(folder, retitle.new_path, TOML_CAP_BYTES).sha256 is not None:
        return conflict(retitle.new_path, ())
    return None


def _reply_too_large(op_id: str, reply: DecisionReply) -> Finding | None:
    """The result the plan would store, measured before anything is written."""
    plan_reply_ = PlanReply(
        direction=Direction.resume, to="0" * 40, recovered=[], recovered_omitted=0, decision=reply
    )
    result = ResultRecord(
        format="benchhand.result/1",
        op_id=op_id,
        kind=Kind.decision,
        plan_id=op_id,
        at=utc_now(),
        reply=plan_reply_,
    )
    return result_too_large(result)


def _prefixed(project_path: str, path: str) -> str:
    return (PurePosixPath(project_path) / path).as_posix()


def _entry(tree: pygit2.Tree, project_path: str, path: str) -> pygit2.Object | None:
    """The blob entry at the project path ``path`` of ``tree``, or None; a link or a folder is no document."""
    try:
        entry = tree[_prefixed(project_path, path)]
    except KeyError:
        return None
    return entry if entry.filemode in (pygit2.enums.FileMode.BLOB, _EXECUTABLE) else None


def _documents(tree: pygit2.Tree, project_path: str) -> Iterator[str]:
    """The project path of ``spec.md`` and of each ``decisions/*.md`` in ``tree``."""
    yield SPEC
    try:
        folder = tree[_prefixed(project_path, DECISIONS_DIR)]
    except KeyError:
        return
    if isinstance(folder, pygit2.Tree):
        yield from (f"{DECISIONS_DIR}/{entry.name}" for entry in folder if (entry.name or "").endswith(".md"))


def _linking(retitle: _Retitle) -> list[_Document] | Finding:
    """Each document other than the decision whose links to the old file a rewrite changes: those D holds, read
    from its tree, then each ``decisions/*.md`` on disk that D doesn't hold, read through descriptors. The reads
    are bounded in all; a document that isn't UTF-8 text holds no link benchhand reads."""
    found: list[_Document] = []
    in_tree: set[str] = set()
    for path in _documents(retitle.d.tree, retitle.project_path):
        entry = _entry(retitle.d.tree, retitle.project_path, path)
        in_tree.add(path)
        if path == retitle.current.path or entry is None:
            continue
        _kind, size = retitle.repo.odb.read_header(entry.id)
        if (past := retitle.read.take(path, size)) is not None:
            return past
        data = retitle.repo[entry.id].peel(pygit2.Blob).data
        rewritten = _rewritten(path, data, retitle)
        if isinstance(rewritten, Finding):
            return rewritten
        if rewritten is not None:
            found.append(_Document(path, entry.id, rewritten, retitle.mode(path, entry)))
    others = _on_disk(retitle, in_tree)
    return others if isinstance(others, Finding) else [*found, *others]


def _on_disk(retitle: _Retitle, in_tree: set[str]) -> list[_Document] | Finding:
    """The ``decisions/*.md`` files on disk that D's tree doesn't hold, whose links a rewrite changes."""
    found: list[_Document] = []
    for name in decision_names(retitle.call.folder):
        path = f"{DECISIONS_DIR}/{name}"
        if not name.endswith(".md") or path in in_tree or path == retitle.current.path:
            continue
        read = _read_disk(retitle, name, path)
        if read is None:
            continue
        if isinstance(read, Finding):
            return read
        data, mode = read
        rewritten = _rewritten(path, data, retitle)
        if isinstance(rewritten, Finding):
            return rewritten
        if rewritten is not None:
            found.append(_Document(path, retitle.repo.create_blob(data), rewritten, mode, kept=True))
    return found


def _read_disk(retitle: _Retitle, name: str, path: str) -> tuple[bytes, int] | Finding | None:
    """The bytes and permission bits of ``decisions/<name>``, read with no link followed and within the cap of a
    decision, its size counted against the scan's limits before the read; None for a link, a folder or a file gone
    since the listing, which hold no document."""
    folder = retitle.call.folder
    try:
        info = os.stat(folder / DECISIONS_DIR / name, follow_symlinks=False)
        if not stat.S_ISREG(info.st_mode):
            return None
        if (past := retitle.read.take(path, min(info.st_size, TOML_CAP_BYTES + 1))) is not None:
            return past
        data = read_regular_below(folder, (DECISIONS_DIR, name), TOML_CAP_BYTES)
    except (FileNotFoundError, NotRegularFileError):
        return None
    except FileOverCapError:
        return too_large_finding(path)
    return data, stat.S_IMODE(info.st_mode)


def _rewritten(path: str, data: bytes, retitle: _Retitle) -> bytes | Finding | None:
    """``data`` with its links to the old file pointing at the new one, or None when none changes; ``record.too_large``
    for new bytes past the cap every reader of a decision reads, checked as the document is rewritten. A decision's
    front matter keeps its bytes: only the Markdown body after it is read."""
    try:
        text = data.decode("utf-8")
    except UnicodeDecodeError:
        return None
    front = ""
    if path.startswith(f"{DECISIONS_DIR}/") and (matched := FRONT_MATTER.match(text)) is not None:
        front, text = text[: matched.start("body")], matched["body"]
    rewritten = rewrite_links(text, path, retitle.current.path, retitle.new_path)
    if rewritten == text:
        return None
    data = (front + rewritten).encode()
    return bounded(path, data) or data


def draft_with_steps(
    repo: pygit2.Repository, d: pygit2.Commit, project_path: str, steps: list[PlanStep]
) -> tuple[pygit2.Oid, list[pygit2.Oid]]:
    """T: a draft of D's tree with ``steps`` applied, whose parent is D; and the trees on the way to each step's
    path in T, which B1 covers with T. A step that D's tree doesn't hold, a document that isn't source, is no
    part of T."""
    index = pygit2.Index()
    index.read_tree(d.tree)
    for step in steps:
        path = _prefixed(project_path, step.path)
        if step.target is None:
            index.remove(path)
        elif step.expect is None or path in index:
            mode = _EXECUTABLE if (step.target_mode or 0) & stat.S_IXUSR else pygit2.enums.FileMode.BLOB
            index.add(pygit2.IndexEntry(path, step.target, mode))
    tree = index.write_tree(repo)
    signature = pygit2.Signature(*_SIGNATURE)
    t = repo.create_commit(None, signature, signature, DRAFT_MESSAGE, tree, [d.id])
    return t, _trees_to(repo, tree, [_prefixed(project_path, step.path) for step in steps])


def _trees_to(repo: pygit2.Repository, root: pygit2.Oid, paths: list[str]) -> list[pygit2.Oid]:
    """The root tree and every tree on the way to each of ``paths`` in it."""
    found = [root]
    for path in paths:
        tree = repo[root].peel(pygit2.Tree)
        for part in PurePosixPath(path).parts[:-1]:
            try:
                tree = repo[tree[part].id].peel(pygit2.Tree)
            except (KeyError, ValueError):
                break
            found.append(tree.id)
    return list(dict.fromkeys(found))
