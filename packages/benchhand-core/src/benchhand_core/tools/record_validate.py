# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The ``record.validate`` tool body (spec 007, FR-028, FR-045; bead bhn-f9nh).

It runs ``record.validate.validate`` on the call's project against the packaged flow the record's
``product.yaml`` pins, or the legacy flow when it pins none or a profile no packaged flow has: the stage-output
map, each gate's ``asks_user`` and, for a known profile, the edges the flow declares through a gate. An unknown pin
keeps the legacy stage outputs and declares no edge, as the migration's own validation does (FR-016). The record is
never changed, and the sealed history under ``hw/`` is never read: the record-migration flag doesn't reach a tool
body yet, so the body validates as with the flag off, its default.

The findings are the envelope's, and the payload is empty (``NoPayload``). The verdict is ``fail`` when any
finding is an error, ``not_assessed`` when a check was skipped (``record.check_skipped``), else ``pass``. A call with
no project is an ``error``, and a packaged flow that doesn't read is an ``error`` with its flow-load code, never a
validation against no flow. Every file the call read is reported to the chain (FR-045): the record's, the packaged
flow and the shipped service-class table."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

from benchhand_contracts import Finding
from benchhand_contracts.models.envelope.envelope_schema import EnvelopeStatus, Verdict
from benchhand_contracts.models.record.product_schema import FlowDefinition

from benchhand_core.envelope.builder import ResultParts, build
from benchhand_core.flow.decision_writer import DeclaredEdges, declared_edges
from benchhand_core.flow.findings import NO_PROJECT
from benchhand_core.flow.policy import asks_user_by_gate
from benchhand_core.middleware import CallState, Envelope, ToolBody
from benchhand_core.record import documents, store
from benchhand_core.record.errors import RecordError
from benchhand_core.record.evidence import scope
from benchhand_core.record.finding import Severity, error
from benchhand_core.record.rules.stage_documents import (
    FLOW_FILE,
    FlowUnreadableError,
    StageOutputs,
    known_profile,
    shipped_flow,
    shipped_flow_resource,
    stage_outputs,
)
from benchhand_core.record.validate import CHECK_SKIPPED, validate
from benchhand_core.tools.reads import report_packaged, reporting

__all__ = ["TOOL", "record_validate_body"]

TOOL = "record.validate"

_NO_PROJECT = "the call names no project, so there is no record to validate"
_FLOW_UNREADABLE = "the packaged flow does not read, so the record is not validated against it"
_FLOW_ACTION = "Reinstall benchhand: its packaged flow is damaged."


@dataclass(frozen=True)
class _Flow:
    """What the rules read from the packaged flow: the profile pin it was chosen by, and the three inputs."""

    pin: FlowDefinition | None
    outputs: StageOutputs
    asks_user: dict[str, bool]
    edges: DeclaredEdges


def _pin(root: Path) -> tuple[FlowDefinition | None, bool]:
    """The flow profile ``product.yaml`` pins, None for none, and whether a packaged flow has it. A product record
    that doesn't read pins nothing: validate reports why."""
    try:
        product = store.read_document(root, documents.PRODUCT)
    except RecordError:
        return None, True
    pin = product.flow.definition if product.flow is not None else None
    return pin, pin is None or known_profile(pin)


def _flow(root: Path) -> _Flow:
    """The packaged flow the record runs on: the legacy flow for an unknown pin, with no declared edge, so every
    gate decision's transition is undeclared (FR-016). FlowUnreadableError when it doesn't read."""
    pin, known = _pin(root)
    flow = shipped_flow(pin if known else None)
    return _Flow(
        pin if known else None,
        stage_outputs(flow),
        asks_user_by_gate(flow),
        declared_edges(flow) if known else frozenset(),
    )


def _verdict(findings: list[Finding]) -> Verdict:
    if any(finding.severity is Severity.error for finding in findings):
        return Verdict.fail
    if any(finding.code == CHECK_SKIPPED for finding in findings):
        return Verdict.not_assessed
    return Verdict.pass_


def _unreadable_flow(failure: FlowUnreadableError) -> Envelope:
    finding = error(failure.code, FLOW_FILE, _FLOW_UNREADABLE, action=_FLOW_ACTION)
    return build(ResultParts(status=EnvelopeStatus.error, findings=[finding]))


def record_validate_body() -> ToolBody:
    """The body of ``record.validate``."""

    def body(call: CallState) -> Envelope:
        root = call.context.project_root
        if root is None:
            finding = error(NO_PROJECT, documents.DESIGN, _NO_PROJECT)
            return build(ResultParts(status=EnvelopeStatus.error, findings=[finding]))
        report_packaged(call, [scope.table_resource()])
        with reporting(call):
            try:
                flow = _flow(root)
            except FlowUnreadableError as failure:
                return _unreadable_flow(failure)
            report_packaged(call, [shipped_flow_resource(flow.pin)])
            findings = validate(root, stage_outputs=flow.outputs, asks_user=flow.asks_user, edges=flow.edges)
        return build(
            ResultParts(status=EnvelopeStatus.ok, findings=findings, payload={}, check=[_verdict(findings)])
        )

    return body
