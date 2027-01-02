# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""Restore a saved version over a write plan, without autosave: ``version.restore(version, op_id)`` (design-v8.7
§5 Restore; bead bhn-gp6tx.11) [RI-1, C-18, FI-3, FI-4, FI-8].

:func:`restore_version`, under the project's store lock:

1. **The op_id first [FI-8].** The folder must still hold the worktree it was opened in, found again under the lock
   (``project.stale_open``), and be where this worktree records the project (a copy is ``project.moved``). A stored
   result of the ``op_id`` is returned as it was stored, and nothing is touched: a retry after a lost reply, or
   after a ``--resume`` or ``--abort`` finished the restore, gets that outcome. While ``<W>/intent`` still carries
   the ``op_id``, as a kill after the result and before the intent's deletion leaves it, the retry is
   ``write.interrupted`` instead, and nothing is touched: ``<W>/head`` isn't at T yet, and the intent blocks every
   write until a replay finishes it. With no intent, the B2 of its delete runs again before the stored result
   counts, since the run that deleted it may have failed that barrier; a B2 that fails, here or in the plan, is
   ``store.sync_failed``, and no success is reported. A stored result of another kind of
   call under the ``op_id``, a named save's included, is ``write.record_invalid``. An interrupted plan, this
   ``op_id``'s included, is ``write.interrupted``. An ``op_id`` whose ULID time is more than
   :data:`RESULT_MAX_AGE_DAYS` old, when results are pruned, is ``op.expired``: it can only be a retry whose result
   is gone, so no second restore starts, and nothing is settled. Only then is a named save a crash interrupted
   settled, and the ``op_id``'s result read again, since that settlement can store a save's reply under it.
2. **Draft D over the union [RI-1].** The version is the saved version of this project with that name, else
   ``restore.version_unknown``. T's own files are those its manifest lists as captured (``source``), never another
   entry of its tree, which a named save carries over from the commit it built on. Those paths are captured as named
   paths, and T's commit joins the capture's history, so the path set is the union of T's files and the source
   paths under the current ``benchhand.toml``, under ``<W>/head``'s and under T's: a file only T's config makes
   source, such as a ``jig.step`` its ``[build.inputs]`` adds, or one T captured under an earlier config, is
   captured, and D holds its bytes before the plan moves them. The folder is found again before D is published, and
   the capture is drafted after ``<W>/head`` as any draft is.
3. **The plan.** Each path of the capture whose blob differs from T's: ``expect`` is D's file, ``target`` is T's, or
   absent where T's tree holds no file. A path T's tree holds that its manifest doesn't list is no file of T's, so
   the restore leaves it alone. A live file at a path T's tree holds no file at, and that T never managed, because
   its save predates the path's capture (``docs/**`` came later) or its ``benchhand.toml`` made it no source
   (:meth:`~benchhand_core.project.capture.SourceRules.managed_then`), stays too: the call's notes name each in
   ``restore.paths_kept``, and only ``remove_newly_managed``, the user's request, plans its removal (bead bhn-lnuka).
   A blob of T whose sha256 isn't the one the manifest names is
   ``write.record_invalid``. A side whose path had a captured file installs that file's mode as captured; an
   addition installs 0644, or 0755 when T's tree entry is executable, less the process umask. A link on either side
   is ``restore.link_unsupported``, and a path a write plan can't record, such as one with a control character,
   ``restore.path_unsupported``, each before D is published, since a plan installs regular files at recordable
   paths only. The plan runs through the write-plan engine (:func:`~benchhand_core.project.plan.run_plan`):
   ``<W>/intent`` with D and T as parents, each path, the result under the ``op_id``, ``<W>/head`` from D to T, and
   the intent deleted. A plan with no path, the folder already at T, moves ``<W>/head`` and stores the result with
   no intent.

The reply's ``findings`` are the plan's, as a retry of the ``op_id`` gives them again; the settlement's and the
capture's warnings are the call's own ``notes``.

Git's ``HEAD``, the branch and the index are never touched, and no git lock is taken. Each step boundary pauses
(:func:`~benchhand_core.project.pause.pause`) for the kill tests; ``restore.intent_deleted`` is the last, after the
intent is gone and before the reply."""

from __future__ import annotations

import hashlib
import os
import time
from collections.abc import Mapping
from dataclasses import dataclass, replace

import pydantic
import pygit2
from benchhand_contracts import Finding
from benchhand_contracts.models.common.finding_schema import Severity
from benchhand_contracts.models.store.intent_schema import PlanKind, PlanPath
from benchhand_contracts.models.store.result_schema import Kind
from benchhand_contracts.models.store.save_result_schema import SaveResultRecord
from pygit2.enums import FileMode

from benchhand_core.project.admission import admit
from benchhand_core.project.capture import Captured, CapturedFile, SourceRules, Widened, capture, source_rules
from benchhand_core.project.committed import read_blob
from benchhand_core.project.drafts import captured_project_id, draft_captured, found_again
from benchhand_core.project.open import STALE_OPEN, Opened, handle_site, recheck_site
from benchhand_core.project.pause import pause
from benchhand_core.project.pending_save import SYNC_FAILED, read_save_result
from benchhand_core.project.plan import Plan, PlanStep, Replayed, interrupted, run_plan, stored_reply
from benchhand_core.project.plan_records import RECORD_INVALID, PlanSite, read_result, result_ref
from benchhand_core.project.read import Refused
from benchhand_core.project.refs import RefSyncError
from benchhand_core.project.retention import RESULT_MAX_AGE_DAYS
from benchhand_core.project.ulid import is_ulid, ulid_ms
from benchhand_core.project.versions import read_manifest, saved_versions, tree_prefix
from benchhand_core.storage.lock import StorageBusyError, hold_store_lock

__all__ = [
    "EXPIRED",
    "LINK_UNSUPPORTED",
    "PATH_UNSUPPORTED",
    "PATHS_KEPT",
    "RESULT_MAX_AGE_DAYS",
    "VERSION_UNKNOWN",
    "process_umask",
    "restore_version",
]

EXPIRED = "op.expired"
VERSION_UNKNOWN = "restore.version_unknown"
LINK_UNSUPPORTED = "restore.link_unsupported"
PATH_UNSUPPORTED = "restore.path_unsupported"
PATHS_KEPT = "restore.paths_kept"
_KEPT_LISTED = 20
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


@dataclass(frozen=True)
class _Target:
    """The version restored: its commit T, the prefix of the project folder in T's tree, and T's own files, the
    sha256 of each by its project-relative path, as its manifest lists them, the source rules of its
    ``benchhand.toml``, and whether the user asked to remove the files T never managed."""

    commit: pygit2.Commit
    prefix: str
    owned: Mapping[str, str]
    rules: SourceRules
    remove_newly_managed: bool = False

    def keeps(self, relative: str, entry: pygit2.Object | None) -> bool:
        """Whether the live file at ``relative``, which T's tree holds no file of, stays: T was saved before its
        path was source, by an earlier benchhand or under a ``benchhand.toml`` that didn't name it, and the user
        didn't ask to remove it (bead bhn-lnuka)."""
        if entry is not None or relative in self.owned or self.remove_newly_managed:
            return False
        return not self.rules.managed_then(relative, self.owned.keys())


def restore_version(
    opened: Opened,
    version: str,
    op_id: str,
    *,
    now_ms: int | None = None,
    remove_newly_managed: bool = False,
) -> Replayed | Finding:
    """Restore the project ``opened`` to its saved version ``version``, under ``op_id``, a ULID the caller makes
    for each new call; ``now_ms`` stands for the clock in the ``op.expired`` check, and ``remove_newly_managed``
    is the user's request to remove the files the version predates the capture of. An ``op_id`` that is no ULID
    raises ``ValueError``, the caller's bug. With a conflict the intent stays, and ``--resume`` or ``--abort``
    (:func:`~benchhand_core.project.plan.replay`) finishes it."""
    if not is_ulid(op_id):
        raise ValueError("a restore's op_id is a ULID the caller makes for each new call")
    site = handle_site(opened)
    if isinstance(site, Finding):
        return site
    try:
        with hold_store_lock(site.store.common_dir, site.project_id):
            return _restore(site, opened, _Asked(version, op_id, now_ms, remove_newly_managed))
    except StorageBusyError as busy:
        return busy.finding()
    except RefSyncError as failed:
        return _unsynced(failed)


def _unsynced(failed: RefSyncError) -> Finding:
    """A B2 that failed after its ref was written or deleted: no success is reported before that barrier holds
    (ADR-0032 decision 23). A retry with the ``op_id`` runs the barrier again, or a ``--resume`` does while the
    intent is kept."""
    message = (
        f"{failed.ref} couldn't be synced to disk, so the restore reports no success yet; a retry with the same op_id "
        "syncs it again, or benchhand replay --resume does while the write plan is kept"
    )
    return Finding(code=SYNC_FAILED, severity=Severity.error, subject=failed.ref, message=message)


@dataclass(frozen=True)
class _Asked:
    version: str
    op_id: str
    now_ms: int | None
    remove_newly_managed: bool


def _restore(site: PlanSite, opened: Opened, asked: _Asked) -> Replayed | Finding:
    admitted = _admitted(site, opened, asked.op_id, asked.now_ms)
    if isinstance(admitted, Replayed | Finding):
        return admitted
    target = _target(site, asked.version)
    if isinstance(target, Finding):
        return target
    target = replace(target, remove_newly_managed=asked.remove_newly_managed)
    planned = _planned(site, opened, asked.op_id, target)
    if isinstance(planned, Finding):
        return planned
    plan, findings = planned
    outcome = run_plan(site, plan)
    if isinstance(outcome, Finding):
        return outcome
    if outcome.finished:
        pause("restore.intent_deleted")
    return replace(outcome, notes=(*admitted, *findings, *outcome.notes))


def _admitted(
    site: PlanSite, opened: Opened, op_id: str, now_ms: int | None
) -> tuple[Finding, ...] | Replayed | Finding:
    """Step 1 under the lock: the settlement's findings once the restore may start, or the reply or refusal that
    ends it. Nothing is settled before a stored result, an interrupted plan and ``op.expired`` have had their say."""
    changed = recheck_site(site.store, opened)
    if changed is not None:
        return changed
    held = found_again(opened, site.store)
    if isinstance(held, Finding):
        return held
    retried = _retried(site, op_id)
    if retried is not None:
        return retried
    pending = interrupted(site)
    if pending is not None:
        return pending.model_copy(update={"severity": Severity.error})
    if _expired(op_id, now_ms):
        message = (
            f"the op_id {op_id} was made more than {RESULT_MAX_AGE_DAYS} days ago and no reply of it is kept, so "
            "this is a retry whose reply is gone; nothing was restored, and a new restore takes a new op_id"
        )
        return _finding(EXPIRED, message)
    admitted = admit(site)
    if isinstance(admitted, Finding):
        return admitted
    again = _retried(site, op_id)  # the settlement can have stored a named save's reply under the op_id
    return admitted if again is None else again


def _retried(site: PlanSite, op_id: str) -> Replayed | Finding | None:
    """The stored reply of ``op_id``, or None when none is stored. A result another kind of call stored under it,
    a named save's included, is ``write.record_invalid``."""
    stored = read_result(site, op_id)
    if stored is None:
        return None
    if isinstance(stored, Finding):
        saved = read_save_result(site, op_id)
        return _not_a_restore(site, op_id, "named save") if isinstance(saved, SaveResultRecord) else stored
    if stored.kind != Kind.restore:
        return _not_a_restore(site, op_id, f"{stored.kind.value} call")
    reply = stored_reply(site, stored)  # write.interrupted while the intent still carries the op_id
    return reply if isinstance(reply, Replayed) else reply.model_copy(update={"severity": Severity.error})


def _not_a_restore(site: PlanSite, op_id: str, what: str) -> Finding:
    name = result_ref(site, op_id)
    message = (
        f"{name} is the reply of a {what}, not of a restore, so nothing was changed; a new restore takes a new "
        "op_id"
    )
    return Finding(code=RECORD_INVALID, severity=Severity.error, subject=name, message=message)


def _expired(op_id: str, now_ms: int | None) -> bool:
    now = time.time_ns() // 1_000_000 if now_ms is None else now_ms
    return ulid_ms(op_id) < now - RESULT_MAX_AGE_DAYS * _DAY_MS


def _target(site: PlanSite, version: str) -> _Target | Finding:
    """The commit of this project's saved version ``version``, with the files its manifest lists."""
    repo = site.store.repo
    saved = saved_versions(repo, site.project_id, site.project_path)
    tag = next((tag for tag in saved.tags if tag.version == version and tag.commit is not None), None)
    manifest = (
        None if tag is None or tag.commit is None else read_manifest(repo, tag.commit, site.project_path)
    )
    if tag is None or tag.commit is None or manifest is None:
        message = f"this project has no saved version {version}, so nothing was restored"
        return _finding(VERSION_UNKNOWN, message)
    commit = repo[tag.commit].peel(pygit2.Commit)
    prefix = tree_prefix(site.project_path)
    config = read_blob(commit.tree, f"{prefix}benchhand.toml")
    rules = source_rules(None if isinstance(config, Refused) else config)
    return _Target(commit, prefix, dict(manifest.source), rules)


def _planned(
    site: PlanSite, opened: Opened, op_id: str, target: _Target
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
        Widened(also=tuple(sorted(target.owned)), history=(target.commit.tree,)),
        bounded=False,  # a recovery plan takes what is there, however much was added since the version
    )
    if isinstance(captured, Finding):
        return captured
    if captured_project_id(repo, captured, site.project_path) not in (None, opened.project_id):
        message = (
            f"the folder {site.folder} now holds another project, so nothing was restored; open it again"
        )
        return _finding(STALE_OPEN, message)
    steps = _steps(captured, target)
    if isinstance(steps, Finding):
        return steps
    held = found_again(opened, site.store)  # right before D is published, as a draft checks
    if isinstance(held, Finding):
        return held
    drafted = draft_captured(site.store, site.state, head, captured)
    kept = _kept(captured, target)
    notes = drafted.findings if kept is None else (*drafted.findings, kept)
    return Plan(PlanKind.restore, op_id, drafted.head, target.commit.id, steps), notes


def _kept(captured: Captured, target: _Target) -> Finding | None:
    """``restore.paths_kept`` naming each live file the restore leaves since T predates its capture, or None."""
    kept = [
        relative
        for path, file in captured.files.items()
        if file is not None
        and target.keeps(relative := path.removeprefix(target.prefix), _blob_entry(target.commit.tree, path))
    ]
    if not kept:
        return None
    shown = ", ".join(kept[:_KEPT_LISTED])
    more = f", and {len(kept) - _KEPT_LISTED:,} more" if len(kept) > _KEPT_LISTED else ""
    message = (
        f"the version was saved before {len(kept):,} file{'' if len(kept) == 1 else 's'} of the folder "
        f"{'was' if len(kept) == 1 else 'were'} source, so the restore kept {'it' if len(kept) == 1 else 'them'}: "
        f"{shown}{more}"
    )
    action = (
        "Tell the user. Call version.restore again with remove_newly_managed: true and a new op_id only when they "
        "ask to remove these files"
    )
    return Finding(
        code=PATHS_KEPT, severity=Severity.warning, subject="project", message=message, action=action
    )


def _steps(captured: Captured, target: _Target) -> list[PlanStep] | Finding:
    """A step for each captured path whose blob differs from the version's, in path order, with paths relative to
    the project folder. A path of T's tree that T's manifest doesn't list is left alone."""
    umask = process_umask()
    steps: list[PlanStep] = []
    for path, file in captured.files.items():
        step = _step(path.removeprefix(target.prefix), file, target, umask)
        if isinstance(step, Finding):
            return step
        if step is not None:
            steps.append(step)
    return steps


def _step(relative: str, file: CapturedFile | None, target: _Target, umask: int) -> PlanStep | Finding | None:
    """The step of the captured path ``relative``, None when it is at T's side already or no file of T's, or the
    refusal of a path the plan can't take."""
    entry = _blob_entry(target.commit.tree, f"{target.prefix}{relative}")
    owned = relative in target.owned
    if entry is not None and not owned:
        return None  # carried over from the commit T's save built on: no file of T's
    if file is not None and target.keeps(relative, entry):
        return None  # T predates this path's capture: its file stays unless the user asked to remove it
    expect = None if file is None else file.oid
    goal = None if entry is None else entry.id
    if expect == goal and not (owned and entry is None):
        return None
    refused = _unsupported(relative, file, entry) or _damaged(target, relative, entry)
    if refused is not None:
        return refused
    expect_mode = None if file is None else file.permissions
    return PlanStep(relative, expect, goal, expect_mode, _target_mode(file, entry, umask))


def _damaged(target: _Target, relative: str, entry: pygit2.Object | None) -> Finding | None:
    """``write.record_invalid`` when T's manifest lists ``relative`` and T's tree holds no blob of that sha256
    there; None when the two agree, or the manifest doesn't list the path."""
    digest = target.owned.get(relative)
    if digest is None:
        return None
    if isinstance(entry, pygit2.Blob) and hashlib.sha256(entry.data).hexdigest() == digest:
        return None
    message = (
        f"the version's manifest lists {relative} with bytes its commit {target.commit.id} doesn't hold there, so "
        "the version is damaged and nothing was restored"
    )
    return Finding(
        code=RECORD_INVALID, severity=Severity.error, subject="project", message=message, path=relative
    )


def _unsupported(relative: str, file: CapturedFile | None, entry: pygit2.Object | None) -> Finding | None:
    """``restore.link_unsupported`` for a link on either side, and ``restore.path_unsupported`` for a path the
    plan's contract can't record; None for a regular file at a recordable path."""
    if _is_link(file) or (entry is not None and entry.filemode == FileMode.LINK):
        message = (
            f"{relative} is a symbolic link here or in the version, and a restore writes regular files only, "
            "so nothing was restored"
        )
        return _finding(LINK_UNSUPPORTED, message, path=relative)
    try:
        PlanPath.model_validate(
            {
                "path": relative,
                "expect": "absent",
                "target": "absent",
                "expect_mode": None,
                "target_mode": None,
            }
        )
    except pydantic.ValidationError:
        message = (
            f"{relative!r} holds a character a write plan can't record, such as a control character, so nothing "
            "was restored; rename the file"
        )
        return _finding(PATH_UNSUPPORTED, message)
    return None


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


def process_umask() -> int:
    """The process umask. Python reads it only by setting it, so it is narrowed for that instant and put back."""
    current = os.umask(_NARROW_UMASK)
    os.umask(current)
    return current
