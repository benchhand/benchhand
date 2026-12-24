# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The body of ``write.replay``, which ``benchhand replay --resume`` and ``--abort`` run through the chain (design-v8.7
§5 Write plans; bead bhn-y0fx9).

It finds the project as ``recovered.list`` does, from what an earlier open recorded in the folder the call names,
and hands the direction to :func:`~benchhand_core.project.plan.replay`, which takes the project lock, checks the
folder's site again under it (:func:`~benchhand_core.project.open.recheck_handle`), so a folder that became
another worktree's while the call waited is ``project.stale_open`` and nothing moves, settles a pending named save,
and finishes the plan of ``<W>/intent``. A replay that finished is ``ok``. One that stopped, on a
``write.conflict``, keeps its intent and is an ``error`` with the plan's findings, and a refusal of the core, such
as ``write.not_interrupted`` or ``write.result_recorded``, is an ``error`` with that finding. A barrier that fails
is ``store.sync_failed``, and no success is reported. The findings of the settlement of a named save come with
each reply. It is an admin tool, so no MCP client picks a direction."""

from __future__ import annotations

from pathlib import Path

from benchhand_contracts import Finding
from benchhand_contracts.models.common.finding_schema import Severity
from benchhand_contracts.models.envelope.envelope_schema import EnvelopeStatus
from benchhand_contracts.models.store.replay_schema import WriteReplayInput

from benchhand_core.envelope.builder import ResultParts, build
from benchhand_core.middleware import CallState, Envelope, ToolBody
from benchhand_core.middleware.build import RunInputs
from benchhand_core.project.open import Refused, handle_site, inspect_project, recheck_handle
from benchhand_core.project.pending_save import SYNC_FAILED
from benchhand_core.project.plan import Replayed, replay
from benchhand_core.project.refs import RefSyncError

__all__ = ["write_replay_body"]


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


def _run(folder: str, direction: str) -> Envelope:
    opened = inspect_project(Path(folder))
    if isinstance(opened, Refused):
        return _refused(opened.finding, [])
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
    it names."""
    del inputs

    def body(call: CallState) -> Envelope:
        arguments = call.input
        if not isinstance(arguments, WriteReplayInput):
            raise TypeError("write.replay runs only on its validated arguments")
        return _run(arguments.folder, arguments.direction.value)

    return body
