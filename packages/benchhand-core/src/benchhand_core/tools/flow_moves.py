# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The bodies of ``flow.advance`` and ``flow.loop_back`` on the v8 layout (design-v8.7 §5 Flow graph; O3; M3.8;
bead bhn-ni4ib.38), over :mod:`~benchhand_core.project.stage_moves`.

A move that ran is ``ok`` with its payload and its warnings, ``flow.condition_unmet`` among them: no condition
refuses anything. A refusal of the call, such as ``flow.no_transition``, ``flow.not_earlier``,
``flow.reason_missing`` or ``write.conflict``, is ``refused`` with a next action, ``flow.guide``, which names the
transitions out of the stage; a held lock, a record benchhand can't read, or a call with no project is an
``error``. Nothing is written by either.

A move that wrote ``benchhand.toml`` tells the run's ``settings_written`` the folder and the write, under the store
lock (:mod:`~benchhand_core.project.stage_moves`; bead bhn-l33a3)."""

from __future__ import annotations

import datetime
from collections.abc import Callable, Sequence

from benchhand_contracts import Finding
from benchhand_contracts.models.envelope.envelope_schema import EnvelopeNextAction, EnvelopeStatus
from benchhand_contracts.models.flow.advance_schema import FlowAdvanceArguments
from benchhand_contracts.models.flow.loop_back_schema import FlowLoopBackArguments

from benchhand_core.envelope.builder import ResultParts, build
from benchhand_core.flow.advisory import BuildChecks
from benchhand_core.flow.findings import NO_PROJECT
from benchhand_core.middleware import CallState, Envelope, ProjectSession, ToolBody
from benchhand_core.project.decision_write import DecisionSite
from benchhand_core.project.open import SettingsWritten
from benchhand_core.project.settings import CONFIG_FILE
from benchhand_core.project.stage_moves import LoopBack, Moved, advance, loop_back
from benchhand_core.record.finding import error
from benchhand_core.tools.op_ids import op_id_of
from benchhand_core.tools.record_write_decision import NO_PROJECT as DECISION_NO_PROJECT
from benchhand_core.tools.record_write_decision import decision_site

__all__ = ["flow_advance_body", "flow_loop_back_body"]

_GUIDE = "flow.guide"
_NO_PROJECT = "the call names no open project, so there is no benchhand.toml whose stage could move"
_REFUSED = "The stage didn't move; the finding says why"
_AGAIN = "See the stage and the transitions out of it, then call again"
_ERROR_CODES = frozenset(
    {
        "storage.busy",
        "store.format_unknown",
        "store.sync_failed",
        "write.record_invalid",
        "write.cross_device",
        "write.path_outside",
        "write.interrupted",
        "record.unreadable",
        NO_PROJECT,
    }
)
"""The codes of a result that is no refusal of the call: it can't run, or benchhand can't read its own record."""


def _site(call: CallState, session: ProjectSession) -> DecisionSite | Finding:
    """The call's open project; ``project.stale_open`` for a session folder that now holds another project or
    worktree than the session bound, so no move reaches it."""
    site = decision_site(call.context.project_root, session)
    if isinstance(site, Finding) and site.code == DECISION_NO_PROJECT:
        return error(NO_PROJECT, CONFIG_FILE, _NO_PROJECT)
    return site


def _answer(moved: Moved) -> Envelope:
    if moved.payload is not None:
        return build(ResultParts(status=EnvelopeStatus.ok, payload=moved.payload, findings=moved.findings))
    return _failed(moved.findings)


def _failed(findings: Sequence[Finding]) -> Envelope:
    if any(finding.code in _ERROR_CODES for finding in findings):
        return build(ResultParts(status=EnvelopeStatus.error, findings=findings))
    action = EnvelopeNextAction(tool=_GUIDE, reason=_AGAIN, needs_user=False)
    return build(
        ResultParts(status=EnvelopeStatus.refused, findings=findings, reason=_REFUSED, next_actions=[action])
    )


def flow_advance_body(
    session: ProjectSession, builds: BuildChecks | None = None, written: SettingsWritten | None = None
) -> ToolBody:
    """The body of ``flow.advance`` over the call's open project, the one ``session`` bound, whose reply reads the
    newest version's build with ``builds``, telling ``written`` of the move's write of ``benchhand.toml``."""

    def body(call: CallState) -> Envelope:
        arguments = call.input
        if not isinstance(arguments, FlowAdvanceArguments):
            raise TypeError("flow.advance runs only on its validated arguments")
        site = _site(call, session)
        if isinstance(site, Finding):
            return _failed([site])
        return _answer(advance(site, op_id_of(arguments), arguments.to, builds, written))

    return body


def flow_loop_back_body(
    session: ProjectSession,
    today: Callable[[], datetime.date] = datetime.date.today,
    written: SettingsWritten | None = None,
) -> ToolBody:
    """The body of ``flow.loop_back`` over the call's open project, the one ``session`` bound, dating its decision
    with the day ``today`` gives and telling ``written`` of the move's write of ``benchhand.toml``."""

    def body(call: CallState) -> Envelope:
        arguments = call.input
        if not isinstance(arguments, FlowLoopBackArguments):
            raise TypeError("flow.loop_back runs only on its validated arguments")
        site = _site(call, session)
        if isinstance(site, Finding):
            return _failed([site])
        move = LoopBack(op_id_of(arguments), arguments.stage, arguments.reason, today())
        return _answer(loop_back(site, move, written))

    return body
