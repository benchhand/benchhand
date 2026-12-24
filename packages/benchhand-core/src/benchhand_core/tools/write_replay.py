# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The body of ``write.replay``, which ``benchhand replay --resume`` and ``--abort`` run through the chain (design-v8.7
§5 Write plans; bead bhn-y0fx9).

It finds the project as ``recovered.list`` does, from what an earlier open recorded in the folder the call names,
and hands the direction to :func:`~benchhand_core.project.plan.replay`, which takes the project lock and finishes
the plan of ``<W>/intent``. A replay that finished is ``ok``. One that stopped, on a ``write.conflict``, keeps its
intent and is an ``error`` with the plan's findings, and a refusal of the core, such as ``write.not_interrupted``
or ``write.result_recorded``, is an ``error`` with that finding. It is an admin tool, so no MCP client picks a
direction."""

from __future__ import annotations

from benchhand_contracts import Finding
from benchhand_contracts.models.envelope.envelope_schema import EnvelopeStatus
from benchhand_contracts.models.store.replay_schema import WriteReplayInput

from benchhand_core.envelope.builder import ResultParts, build
from benchhand_core.middleware import CallState, Envelope, ToolBody
from benchhand_core.middleware.build import RunInputs
from benchhand_core.project.plan import Replayed, replay
from benchhand_core.tools.recovered import folder_site

__all__ = ["write_replay_body"]


def _refused(finding: Finding) -> Envelope:
    return build(ResultParts(status=EnvelopeStatus.error, findings=[finding]))


def _replayed(done: Replayed) -> Envelope:
    """The envelope of a replay: its direction, whether the plan finished and the commit ``<W>/head`` names then."""
    payload = {
        "direction": done.direction,
        "finished": done.finished,
        "to": done.to if done.finished else None,
    }
    status = EnvelopeStatus.ok if done.finished else EnvelopeStatus.error
    return build(ResultParts(status=status, findings=[*done.findings, *done.notes], payload=payload))


def write_replay_body(inputs: RunInputs) -> ToolBody:
    """The body of ``write.replay``: the interrupted plan of the project the call names, finished in the direction
    it names."""
    del inputs

    def body(call: CallState) -> Envelope:
        arguments = call.input
        if not isinstance(arguments, WriteReplayInput):
            raise TypeError("write.replay runs only on its validated arguments")
        site = folder_site(arguments.folder)
        if isinstance(site, Finding):
            return _refused(site)
        done = replay(site, arguments.direction.value)
        return _refused(done) if isinstance(done, Finding) else _replayed(done)

    return body
