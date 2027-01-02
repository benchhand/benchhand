# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The ``record.approve_decision`` tool body (design-v8.7 §5 Decisions, step 6; O18; bead bhn-gp6tx.13) [C-13].

It records the user's approval of a decision, ``accepted`` or ``rejected``, with who gave it, the channel and their
words, bound to the decision's content by ``decision_sha256``, the digest ``record.read`` returned
(:func:`~benchhand_core.project.decision_write.approve_decision`). A blank ``by`` or ``quote``, or a channel other
than ``chat`` or ``app``, never reaches the body: its contract refuses it, as ``release.approve``'s does. A call
that omits ``by`` takes the user's configured name, else git's ``user.name``, and the approval records which
(:mod:`~benchhand_core.project.approver`; bead bhn-41rth). A digest
of content that changed since is ``decision.stale``, and nothing is written. A retry with the same ``op_id``
returns the first reply. The approval records the user's attestation and catches an omitted field; it is not a
security control (ADR-0026 decision 1) [C-39]."""

from __future__ import annotations

from benchhand_contracts import Finding
from benchhand_contracts.models.record.approve_decision_schema import (
    RecordApproveDecisionArguments as Arguments,
)

from benchhand_core.envelope.bounded import process_store
from benchhand_core.middleware import CallState, Envelope, ProjectSession, ToolBody
from benchhand_core.middleware.step import Surface
from benchhand_core.project.decision_write import STALE, Approval, Written, approve_decision
from benchhand_core.record.finding import error
from benchhand_core.tools.op_ids import op_id_of
from benchhand_core.tools.record_read import TOOL as READ_TOOL
from benchhand_core.tools.record_write_decision import answer, decision_site

__all__ = ["TOOL", "UNREAD", "record_approve_decision_body"]

TOOL = "record.approve_decision"
_AGAIN = (
    "Show the user the decision again with record.read, then record their answer with its decision_sha256"
)
_READ = (
    "Read the decision's file with record.read, show the user its text, and record their answer with its "
    "decision_sha256"
)


UNREAD = "decision.unread"
_UNREAD = (
    "record.read hasn't delivered this decision_sha256 with the decision's whole text in this session, so the user "
    "can't have read this decision through it; call record.read on the decision's file, show the user what it "
    "returned, and record their answer with the decision_sha256 of that read"
)
_READ_AGAIN = frozenset({UNREAD, STALE})
"""The refusals whose next action is ``record.read``: the user has to see the decision's current text first."""


def _unserved(call: CallState, arguments: Arguments) -> Finding | None:
    """On the MCP surface, ``decision.unread`` when the chain never noted a ``record.read`` reply that delivered
    ``decision_sha256`` whole, with its text, to the call's project and session (``middleware.delivery``); None
    when it did, and elsewhere, where the caller is the user at a command."""
    if call.context.surface is not Surface.mcp:
        return None
    store = call.reply.store if call.reply is not None else None
    held = process_store() if store is None else store
    if held.delivered.served(call.context, READ_TOOL, arguments.decision_sha256):
        return None
    return error(UNREAD, arguments.id, _UNREAD)


def _answer(written: Written) -> Envelope:
    """The envelope of an approval; an unread or stale digest's next action reads the decision again."""
    if any(finding.code in _READ_AGAIN for finding in written.findings) and written.reply is None:
        return answer(written, READ_TOOL, _READ)
    return answer(written, TOOL, _AGAIN)


def record_approve_decision_body(
    session: ProjectSession | None = None, configured_by: str | None = None
) -> ToolBody:
    """The body of ``record.approve_decision``; a session's folder that holds another project or worktree than
    ``session`` bound is ``project.stale_open``. ``configured_by`` is the user's configured name, which a call
    that omits ``by`` takes before git's ``user.name``. Over MCP, an approval of a digest that no ``record.read``
    reply delivered whole to the session is ``decision.unread`` and writes nothing, unless its ``op_id`` already
    stored a reply, which comes back (bead bhn-dkzc5)."""

    def body(call: CallState) -> Envelope:
        arguments = call.input
        if not isinstance(arguments, Arguments):
            raise TypeError("record.approve_decision runs only on its validated arguments")
        site = decision_site(call.context.project_root, session)
        if isinstance(site, Finding):
            return answer(Written(None, (site,)), TOOL, _AGAIN)
        approval = Approval(
            op_id=op_id_of(arguments),
            decision_id=arguments.id,
            decision_sha256=arguments.decision_sha256,
            status=arguments.status.value,
            by=arguments.by,
            channel=arguments.channel.value,
            quote=arguments.quote,
        )
        return _answer(approve_decision(site, approval, configured_by, _unserved(call, arguments)))

    return body
