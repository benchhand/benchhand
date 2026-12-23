# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""Restore a saved version over a write plan, without autosave: ``version.restore(version, op_id)`` (design-v8.7
§5 Restore; bead bhn-gp6tx.11) [RI-1, C-18, FI-3, FI-4, FI-8].

:func:`restore_version`, under the project's store lock:

1. **The op_id first [FI-8].** The folder must still be where this worktree records the project (a copy is
   ``project.moved``). A stored result of the ``op_id`` is returned as it was stored, and nothing is touched: a
   retry after a lost reply, or after a ``--resume`` or ``--abort`` finished the restore, gets that outcome. A stored
   result of another kind of call under the ``op_id`` is ``write.record_invalid``. Then every mutator's admission:
   an interrupted plan, this ``op_id``'s included, is ``write.interrupted``, and a named save a crash interrupted is
   settled. An ``op_id`` whose ULID time is more than :data:`RESULT_MAX_AGE_DAYS` old, when results are pruned, is
   ``op.expired``: it can only be a retry whose result is gone, so no second restore starts.
2. **Draft D over the union [RI-1].** The version is the saved version of this project with that name, else
   ``restore.version_unknown``. Its commit T joins the capture's history, so the path set is the union of the source
   paths under the current ``benchhand.toml``, under ``<W>/head``'s and under T's: a file only T's config makes
   source, such as a ``jig.step`` its ``[build.inputs]`` adds, is captured, and D holds its bytes before the plan
   moves them. The capture is drafted after ``<W>/head`` as any draft is.
3. **The plan.** Each path of the capture whose blob differs from T's: ``expect`` is D's file, ``target`` is T's, or
   absent. A side whose path had a captured file installs that file's mode as captured; an addition installs 0644,
   or 0755 when T's tree entry is executable, less the process umask. A link on either side is
   ``restore.link_unsupported`` before the intent, since a plan installs regular files only. The plan runs through
   the write-plan engine (:func:`~benchhand_core.project.plan.run_plan`): ``<W>/intent`` with D and T as parents,
   each path, the result under the ``op_id``, ``<W>/head`` from D to T, and the intent deleted.

Git's ``HEAD``, the branch and the index are never touched, and no git lock is taken. Each step boundary pauses
(:func:`~benchhand_core.project.pause.pause`) for the kill tests; ``restore.intent_deleted`` is the last, after the
intent is gone and before the reply."""

from __future__ import annotations

import os
import time
from dataclasses import replace

import pygit2
from benchhand_contracts import Finding
from benchhand_contracts.models.common.finding_schema import Severity
from benchhand_contracts.models.store.intent_schema import PlanKind
from benchhand_contracts.models.store.result_schema import Kind
from pygit2.enums import FileMode

from benchhand_core.project.admission import admit
from benchhand_core.project.capture import Captured, CapturedFile, Widened, capture
from benchhand_core.project.drafts import captured_project_id, draft_captured
from benchhand_core.project.open import STALE_OPEN, Opened, handle_site, recheck_site
from benchhand_core.project.pause import pause
from benchhand_core.project.plan import Plan, PlanStep, Replayed, run_plan, stored_reply
from benchhand_core.project.plan_records import RECORD_INVALID, PlanSite, read_result, result_ref
from benchhand_core.project.ulid import is_ulid, ulid_ms
from benchhand_core.project.versions import saved_versions, tree_prefix
from benchhand_core.storage.lock import StorageBusyError, hold_store_lock

__all__ = ["EXPIRED", "LINK_UNSUPPORTED", "RESULT_MAX_AGE_DAYS", "VERSION_UNKNOWN", "restore_version"]

EXPIRED = "op.expired"
VERSION_UNKNOWN = "restore.version_unknown"
LINK_UNSUPPORTED = "restore.link_unsupported"
RESULT_MAX_AGE_DAYS = 30
"""Days a call's stored result is kept (design-v8.7 §9): an older ``op_id`` with no result is ``op.expired``."""
_DAY_MS = 86_400_000
_ADDED_MODE = 0o644
_ADDED_EXECUTABLE_MODE = 0o755
_NARROW_UMASK = (
    0o077  # set for the instant the umask is read: a file another thread creates then only gets narrower
)


def _finding(code: str, message: str, *, path: str | None = None) -> Finding:
    if path is None:
        return Finding(code=code, severity=Severity.error, subject="project", message=message)
    return Finding(code=code, severity=Severity.error, subject="project", message=message, path=path)


def restore_version(
    opened: Opened, version: str, op_id: str, *, now_ms: int | None = None
) -> Replayed | Finding:
    """Restore the project ``opened`` to its saved version ``version``, under ``op_id``, a ULID the caller makes
    for each new call; ``now_ms`` stands for the clock in the ``op.expired`` check. An ``op_id`` that is no ULID
    raises ``ValueError``, the caller's bug. With a conflict the intent stays, and ``--resume`` or ``--abort``
    (:func:`~benchhand_core.project.plan.replay`) finishes it."""
    if not is_ulid(op_id):
        raise ValueError("a restore's op_id is a ULID the caller makes for each new call")
    site = handle_site(opened)
    if isinstance(site, Finding):
        return site
    try:
        with hold_store_lock(site.store.common_dir, site.project_id):
            return _restore(site, opened, version, op_id, now_ms)
    except StorageBusyError as busy:
        return busy.finding()


def _restore(
    site: PlanSite, opened: Opened, version: str, op_id: str, now_ms: int | None
) -> Replayed | Finding:
    changed = recheck_site(site.store, opened)
    if changed is not None:
        return changed
    retried = _retried(site, op_id)
    if retried is not None:
        return retried
    admitted = admit(site)
    if isinstance(admitted, Finding):
        return admitted
    if _expired(op_id, now_ms):
        message = (
            f"the op_id {op_id} was made more than {RESULT_MAX_AGE_DAYS} days ago and no reply of it is kept, so "
            "this is a retry whose reply is gone; nothing was restored, and a new restore takes a new op_id"
        )
        return _finding(EXPIRED, message)
    target = _target(site, version)
    if isinstance(target, Finding):
        return target
    planned = _planned(site, opened, op_id, target)
    if isinstance(planned, Finding):
        return planned
    plan, findings = planned
    outcome = run_plan(site, plan)
    if isinstance(outcome, Finding):
        return outcome
    if outcome.finished:
        pause("restore.intent_deleted")
    return replace(outcome, findings=(*admitted, *findings, *outcome.findings))


def _retried(site: PlanSite, op_id: str) -> Replayed | Finding | None:
    """The stored reply of ``op_id``, or None when none is stored. A result another kind of call stored under it
    is ``write.record_invalid``."""
    stored = read_result(site, op_id)
    if stored is None or isinstance(stored, Finding):
        return stored
    if stored.kind != Kind.restore:
        name = result_ref(site, op_id)
        message = (
            f"{name} is the reply of a {stored.kind.value} call, not of a restore, so nothing was changed"
        )
        return Finding(code=RECORD_INVALID, severity=Severity.error, subject=name, message=message)
    return stored_reply(site, stored)


def _expired(op_id: str, now_ms: int | None) -> bool:
    now = time.time_ns() // 1_000_000 if now_ms is None else now_ms
    return ulid_ms(op_id) < now - RESULT_MAX_AGE_DAYS * _DAY_MS


def _target(site: PlanSite, version: str) -> pygit2.Commit | Finding:
    """The commit of this project's saved version ``version``."""
    repo = site.store.repo
    saved = saved_versions(repo, site.project_id, site.project_path)
    tag = next((tag for tag in saved.tags if tag.version == version and tag.commit is not None), None)
    if tag is None or tag.commit is None:
        message = f"this project has no saved version {version}, so nothing was restored"
        return _finding(VERSION_UNKNOWN, message)
    return repo[tag.commit].peel(pygit2.Commit)


def _planned(
    site: PlanSite, opened: Opened, op_id: str, target: pygit2.Commit
) -> tuple[Plan, tuple[Finding, ...]] | Finding:
    """Capture over the union, draft D, and the plan from D to T, with the capture's warnings."""
    repo = site.store.repo
    reference = repo.references.get(site.state.ref("head"))
    head = None if reference is None else repo[reference.target].peel(pygit2.Commit)
    captured = capture(
        repo,
        site.folder,
        site.project_path,
        None if head is None else head.tree,
        Widened(history=(target.tree,)),
    )
    if isinstance(captured, Finding):
        return captured
    if captured_project_id(repo, captured, site.project_path) not in (None, opened.project_id):
        message = (
            f"the folder {site.folder} now holds another project, so nothing was restored; open it again"
        )
        return _finding(STALE_OPEN, message)
    steps = _steps(captured, target.tree, tree_prefix(site.project_path))
    if isinstance(steps, Finding):
        return steps
    drafted = draft_captured(site.store, site.state, head, captured)
    return Plan(PlanKind.restore, op_id, drafted.head, target.id, steps), drafted.findings


def _steps(captured: Captured, tree: pygit2.Tree, prefix: str) -> list[PlanStep] | Finding:
    """A step for each captured path whose blob differs from the version's, in path order, with paths relative to
    the project folder."""
    umask = _umask()
    steps: list[PlanStep] = []
    for path, file in captured.files.items():
        entry = _blob_entry(tree, path)
        expect = None if file is None else file.oid
        target = None if entry is None else entry.id
        if expect == target:
            continue
        relative = path.removeprefix(prefix)
        if _is_link(file) or (entry is not None and entry.filemode == FileMode.LINK):
            message = (
                f"{relative} is a symbolic link here or in the version, and a restore writes regular files only, "
                "so nothing was restored"
            )
            return _finding(LINK_UNSUPPORTED, message, path=relative)
        expect_mode = None if file is None else file.permissions
        steps.append(PlanStep(relative, expect, target, expect_mode, _target_mode(file, entry, umask)))
    return steps


def _is_link(file: CapturedFile | None) -> bool:
    return file is not None and file.mode == FileMode.LINK


def _target_mode(file: CapturedFile | None, entry: pygit2.Object | None, umask: int) -> int | None:
    """The mode the install of T's side gives the path: the captured file's, so a replaced file keeps its mode, or
    for an addition 0644, or 0755 when T's entry is executable, less the umask; None when T holds no file."""
    if entry is None:
        return None
    if file is not None:
        return file.permissions
    added = _ADDED_EXECUTABLE_MODE if entry.filemode == FileMode.BLOB_EXECUTABLE else _ADDED_MODE
    return added & ~umask


def _blob_entry(tree: pygit2.Tree, path: str) -> pygit2.Object | None:
    """The version's file at ``path``, or None when it holds none there; a folder or a submodule counts as none."""
    try:
        entry = tree[path]
    except KeyError:
        return None
    return None if entry.filemode not in (FileMode.BLOB, FileMode.BLOB_EXECUTABLE, FileMode.LINK) else entry


def _umask() -> int:
    """The process umask. Python reads it only by setting it, so it is narrowed for that instant and put back."""
    current = os.umask(_NARROW_UMASK)
    os.umask(current)
    return current
