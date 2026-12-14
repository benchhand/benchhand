# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The ``record.write_decision`` tool body (spec 012, FR-013 and FR-050; bead ``bhn-qnui``).

It writes a new design decision through spec 001's write boundary, or updates one that exists with spec 012's
``update_decision``: a retitle, a status change, a supersede, a slug rename and a new body. Either way the call
reads the decision back from disk and returns what it read as the payload. A refusal of the writer is
``refused`` with its findings, and nothing is written. A lock another holder keeps, a journal that can't be
settled, a work limit, a commit not known to be on disk, a read-back that differs, or a call with no project
is an ``error``. The tool writes design decisions only: a gate decision is ``flow.transition``'s.

A new decision with ``confirm`` also confirms a selection candidate: ``selection_confirmation`` writes the decision
and the confirmed ``selection.yaml`` in one commit (spec 013, FR-046, FR-049 and FR-051; bead ``bhn-zqzeo``)."""

from __future__ import annotations

import datetime
from collections.abc import Callable
from pathlib import Path
from typing import Any

from benchhand_contracts import Finding
from benchhand_contracts.models.envelope.envelope_schema import EnvelopeNextAction, EnvelopeStatus
from benchhand_contracts.models.record.common_schema import Decision as CommonDecision
from benchhand_contracts.models.record.write_decision_schema import (
    BenchhandRecordWriteDecisionArgumentsProvisional as Arguments,
)
from benchhand_contracts.models.record.write_decision_schema import (
    DesignDecisionStatus,
    RecordWriteDecisionPayload,
)

from benchhand_core.envelope.builder import ResultParts, build
from benchhand_core.flow.boundary import JournalRefusedError, WriteBoundary, WriteOutcome
from benchhand_core.flow.decision_writer import FlowDecisionWriter
from benchhand_core.flow.decisions import DecisionUpdate, UpdateOutcome, slug_of, update_decision
from benchhand_core.flow.files import FlowFileError
from benchhand_core.flow.findings import NO_PROJECT, READ_BACK
from benchhand_core.middleware import CallState, Envelope, ToolBody
from benchhand_core.record import documents
from benchhand_core.record.errors import RecordError
from benchhand_core.record.finding import error
from benchhand_core.record.formats import join_front_matter
from benchhand_core.record.model import Decision, as_json
from benchhand_core.record.store import (
    COMMIT_UNCONFIRMED,
    decision_from_text,
    read_decision,
)
from benchhand_core.tools.selection_confirmation import confirm_and_commit

__all__ = ["NOT_DESIGN", "TOOL", "record_write_decision_body"]

TOOL = "record.write_decision"
NOT_DESIGN = "decision.not_design"
"""The code of the refusal to update a gate decision, which only ``flow.transition`` writes."""

_NO_PROJECT = "the call names no project, so there is no decision folder to write"
_NOT_DESIGN = "this is a gate decision, and only flow.transition writes a gate decision; nothing was written"
_READ_BACK = "the decision was committed, but the file read back after it differs from what the call wrote"
_REFUSED = "The decision wasn't written; the finding says why"
_AGAIN = "Call again once the finding is resolved: change the arguments, or fix the decision file it names"
_GATE = "A gate decision is written by the flow engine, through a transition"
_ERROR_CODES = frozenset(
    {
        "storage.busy",
        "record.too_large",
        "record.transaction_too_large",
        "record.transaction_unrecoverable",
        COMMIT_UNCONFIRMED,
        READ_BACK,
    }
)
"""The codes of a result that is no refusal of the arguments: the call can't say what is on disk, or it can't
run. Every other finding of the writer is a refusal."""


def _fail(findings: tuple[Finding, ...]) -> Envelope:
    if any(finding.code in _ERROR_CODES for finding in findings):
        return build(ResultParts(status=EnvelopeStatus.error, findings=findings))
    if any(finding.code == NOT_DESIGN for finding in findings):
        again = EnvelopeNextAction(tool="flow.transition", reason=_GATE, needs_user=False)
    else:
        again = EnvelopeNextAction(tool=TOOL, reason=_AGAIN, needs_user=False)
    return build(
        ResultParts(status=EnvelopeStatus.refused, findings=findings, reason=_REFUSED, next_actions=[again])
    )


def _payload(decision: Decision, *, created: bool, rewritten: tuple[str, ...]) -> dict[str, Any]:
    """The payload of the contract's model, which checks every field of it, as the wire carries it."""
    front = as_json(decision.front)
    replaced = front.get("superseded_by")
    payload = RecordWriteDecisionPayload(
        decision=decision.id,
        path=documents.decision_path(decision.file_name),
        title=front["title"],
        status=DesignDecisionStatus(front["status"]),
        superseded_by=None if replaced is None else [CommonDecision(root=found) for found in replaced],
        created=created,
        rewritten=sorted(rewritten),
    )
    return payload.model_dump(mode="json", exclude_none=True)


def _gate_refusal(decision: Decision) -> Finding | None:
    """The refusal of an update of a gate decision, which the update reads under the lock; None for any other."""
    if as_json(decision.front)["kind"] != "gate":
        return None
    return error(NOT_DESIGN, documents.decision_path(decision.file_name), _NOT_DESIGN)


def _update(boundary: WriteBoundary, arguments: Arguments) -> Envelope:
    decision_id = arguments.decision_id
    if decision_id is None:
        raise TypeError("an update names the decision it changes")
    update = DecisionUpdate(
        decision_id,
        title=arguments.title,
        status=None if arguments.status is None else arguments.status.value,
        superseded_by=None
        if arguments.superseded_by is None
        else tuple(i.root for i in arguments.superseded_by),
        slug=arguments.slug,
        body=arguments.body,
    )
    return _answered(update_decision(boundary, update, refuse=_gate_refusal), created=False)


def _answered(outcome: UpdateOutcome, *, created: bool, notes: tuple[Finding, ...] = ()) -> Envelope:
    if outcome.decision is None or outcome.findings:
        return _fail(outcome.findings)
    payload = _payload(outcome.decision, created=created, rewritten=outcome.rewritten)
    return build(ResultParts(status=EnvelopeStatus.ok, payload=payload, findings=notes))


def _new(boundary: WriteBoundary, root: Path, arguments: Arguments, today: datetime.date) -> Envelope:
    data: dict[str, Any] = {
        "id": "DR-001",  # the boundary replaces it with the number it allocates
        "kind": "design",
        "title": arguments.title,
        "date": today.isoformat(),
        "status": None if arguments.status is None else arguments.status.value,
    }
    body = arguments.body or ""
    try:
        slug = slug_of(arguments.title or "")
        decision = decision_from_text(f"DR-001-{slug}.md", join_front_matter(data, body))
        written = _commit(boundary, root, decision, arguments, today)
    except JournalRefusedError as refusal:
        return _fail(tuple(refusal.findings()))
    except RecordError as refusal:
        return _fail(tuple(refusal.findings()))
    except FlowFileError as refusal:
        return _fail((refusal.finding(),))
    if written.decision_id is None:
        return _fail(written.findings)
    return _answered(_read_back(root, decision, written.decision_id), created=True, notes=written.findings)


def _commit(
    boundary: WriteBoundary, root: Path, decision: Decision, arguments: Arguments, today: datetime.date
) -> WriteOutcome:
    """The one commit of a new decision: alone, or with the selection it confirms (spec 013, FR-051)."""
    confirm = arguments.confirm
    if confirm is None:
        with boundary.write([]) as session:
            return session.commit(decision, {})
    return confirm_and_commit(
        boundary,
        root,
        decision,
        reviewed_sha256=confirm.report_sha256,
        part=confirm.part,
        candidate=confirm.candidate,
        today=today,
    )


def _read_back(root: Path, written: Decision, decision_id: str) -> UpdateOutcome:
    """The decision as its file reads now, when it is what the call wrote under the number it was given."""
    try:
        read = read_decision(root, f"{decision_id}-{written.slug}.md")
    except (RecordError, FlowFileError, OSError):
        read = None
    expected = as_json(written.front) | {"id": decision_id}
    if read is None or as_json(read.front) != expected or read.body != written.body:
        path = documents.decision_path(f"{decision_id}-{written.slug}.md")
        return UpdateOutcome(None, (error(READ_BACK, path, _READ_BACK),))
    return UpdateOutcome(read)


def record_write_decision_body(today: Callable[[], datetime.date] = datetime.date.today) -> ToolBody:
    """The body of ``record.write_decision``, dating a new decision with the day ``today`` gives."""

    def body(call: CallState) -> Envelope:
        arguments = call.input
        if not isinstance(arguments, Arguments):
            raise TypeError("record.write_decision runs only on its validated arguments")
        root = call.context.project_root
        if root is None:
            finding = error(NO_PROJECT, documents.DECISIONS_DIR, _NO_PROJECT)
            return build(ResultParts(status=EnvelopeStatus.error, findings=[finding]))
        boundary = WriteBoundary(root, FlowDecisionWriter())
        if arguments.decision_id is not None:
            return _update(boundary, arguments)
        return _new(boundary, root, arguments, today())

    return body
