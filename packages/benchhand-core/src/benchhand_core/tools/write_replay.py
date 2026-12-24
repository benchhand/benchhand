# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The body of ``write.replay``, which ``benchhand replay --resume`` and ``--abort`` run through the chain, and which an
agent calls over MCP (design-v8.7 §5 Write plans; bead bhn-y0fx9; the owner's decision of 2026-12-24).

The folder is the one ``benchhand replay`` names, or on MCP the session's open project: a folder an agent names
that isn't that project is ``project.session_bound``, and with no open project the call is
``flow.migration.no_project``, so an agent never reaches past its session's binding. The session records the
project and worktree it bound, and a folder that holds another project or worktree now, such as another
project's folder moved to its path, is ``project.stale_open`` before anything moves. It finds the project as
``recovered.list`` does, from what an earlier open recorded in that folder, and hands the direction to
:func:`~benchhand_core.project.plan.replay`, which takes the project lock, checks the folder's site again under it
(:func:`~benchhand_core.project.open.recheck_handle`), so a folder that became another worktree's while the call
waited is ``project.stale_open`` and nothing moves, settles a pending named save, and finishes the plan of
``<W>/intent``. A replay that finished is ``ok``. One that stopped, on a
``write.conflict``, keeps its intent and is an ``error`` with the plan's findings, and a refusal of the core, such
as ``write.not_interrupted`` or ``write.result_recorded``, is an ``error`` with that finding. A barrier that fails
is ``store.sync_failed``, and no success is reported. The findings of the settlement of a named save come with
each reply. The direction is always the caller's: the contract gives it no default."""

from __future__ import annotations

import os
from pathlib import Path

from benchhand_contracts import Finding
from benchhand_contracts.models.common.finding_schema import Severity
from benchhand_contracts.models.envelope.envelope_schema import EnvelopeNextAction, EnvelopeStatus
from benchhand_contracts.models.store.replay_schema import WriteReplayInput

from benchhand_core.envelope.builder import ResultParts, build
from benchhand_core.flow.findings import NO_PROJECT
from benchhand_core.middleware import BoundProject, CallState, Envelope, ProjectSession, Surface, ToolBody
from benchhand_core.middleware.build import RunInputs
from benchhand_core.project.open import (
    STALE_OPEN,
    Opened,
    Refused,
    handle_site,
    inspect_project,
    recheck_handle,
)
from benchhand_core.project.pending_save import SYNC_FAILED
from benchhand_core.project.plan import Replayed, replay
from benchhand_core.project.refs import RefSyncError
from benchhand_core.tools.project_open import SESSION_BOUND
from benchhand_core.tools.project_open import TOOL as PROJECT_OPEN

__all__ = ["bound_project", "stale_binding", "write_replay_body"]


def _refused(finding: Finding, settled: list[Finding]) -> Envelope:
    return build(ResultParts(status=EnvelopeStatus.error, findings=[*settled, finding]))


def _replayed(done: Replayed, settled: list[Finding]) -> Envelope:
    """The envelope of a replay: its direction, whether the plan finished and the commit ``<W>/head`` names then."""
    payload = {
        "direction": done.direction,
        "finished": done.finished,
        "to": done.to if done.finished else None,
    }
    status = EnvelopeStatus.ok if done.finished else EnvelopeStatus.error
    findings = [*settled, *done.findings, *done.notes]
    return build(ResultParts(status=status, findings=findings, payload=payload))


def _unsynced(failed: RefSyncError) -> Finding:
    """A B2 that failed: no success is reported before that barrier holds (ADR-0032 decision 23), and a replay
    stopped by its intent's barrier moved no path."""
    message = (
        f"{failed.ref} couldn't be synced to disk, so the replay reports no success; run benchhand replay again, "
        "which syncs it again before it goes on"
    )
    return Finding(code=SYNC_FAILED, severity=Severity.error, subject=failed.ref, message=message)


def _elsewhere() -> Envelope:
    """A folder an agent names that isn't the session's open project: the session keeps its project."""
    message = (
        "this session works on another project, or on none, and keeps it; leave folder out to replay the "
        "open project's write plan"
    )
    finding = Finding(code=SESSION_BOUND, severity=Severity.error, subject="folder", message=message)
    action = EnvelopeNextAction(
        tool=PROJECT_OPEN, arguments={}, reason="report the project this session works on", needs_user=False
    )
    return build(
        ResultParts(status=EnvelopeStatus.refused, findings=[finding], reason=message, next_actions=[action])
    )


def _no_project() -> Envelope:
    message = "the call names no project, so it has no write plan to replay; open the project first"
    return _refused(Finding(code=NO_PROJECT, severity=Severity.error, subject=".", message=message), [])


def _folder(call: CallState, given: str | None) -> Path | Envelope:
    """The project folder the call replays: the one ``benchhand replay`` names, and otherwise, and on every
    surface but ``cli``, the call's project, which on MCP is the session's binding."""
    root = call.context.project_root
    if given is not None and call.context.surface is Surface.cli:
        return Path(given)
    if given is not None and (root is None or Path(os.path.realpath(given)) != root):
        return _elsewhere()
    return _no_project() if root is None else root


def stale_binding(opened: Opened, bound: BoundProject | None) -> Finding | None:
    """Read-only: ``project.stale_open`` when the session's folder holds another project or worktree than the one
    the session bound, ``bound``, such as another project's folder moved to its path: the session keeps its
    project, so nothing moves. None when it holds the bound one, or no open recorded one. ``write.replay`` refuses
    by it before anything moves, and ``flow.guide`` names no replay by it."""
    if bound is None or (opened.project_id, opened.worktree_id) == (bound.project_id, bound.worktree_id):
        return None
    message = (
        f"this session opened project {bound.project_id} in worktree {bound.worktree_id} at {opened.folder}, and "
        f"that folder now holds project {opened.project_id} in worktree {opened.worktree_id}, so nothing was "
        "written; start a new session in the folder to work on the project it holds"
    )
    return Finding(code=STALE_OPEN, severity=Severity.error, subject="project", message=message)


def bound_project(session: ProjectSession, folder: Path) -> BoundProject | None:
    """What the session bound in ``folder``, when the call works on the session's own folder; None otherwise, and
    while no open of it recorded a project."""
    binding = session.binding()
    return binding.project if binding is not None and binding.root == folder else None


def _run(folder: Path, direction: str, bound: BoundProject | None) -> Envelope:
    opened = inspect_project(folder)
    if isinstance(opened, Refused):
        return _refused(opened.finding, [])
    if (rebound := stale_binding(opened, bound)) is not None:
        return _refused(rebound, [])
    site = handle_site(opened)
    if isinstance(site, Finding):
        return _refused(site, [])
    settled: list[Finding] = []
    try:
        done = replay(site, direction, check=lambda: recheck_handle(opened), settled=settled)
    except RefSyncError as failed:
        return _refused(_unsynced(failed), settled)
    return _refused(done, settled) if isinstance(done, Finding) else _replayed(done, settled)


def write_replay_body(inputs: RunInputs) -> ToolBody:
    """The body of ``write.replay``: the interrupted plan of the project the call names, finished in the direction
    it names. On the session's own folder, a project or worktree there other than the one the session bound is
    ``project.stale_open``."""
    session = inputs.session

    def body(call: CallState) -> Envelope:
        arguments = call.input
        if not isinstance(arguments, WriteReplayInput):
            raise TypeError("write.replay runs only on its validated arguments")
        folder = _folder(call, arguments.folder)
        if not isinstance(folder, Path):
            return folder
        return _run(folder, arguments.direction.value, bound_project(session, folder))

    return body
