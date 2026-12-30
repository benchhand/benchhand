# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The ``record.validate`` tool body (spec 007, FR-028, FR-045; bead bhn-f9nh).

It runs ``record.validate.validate`` on the call's project. No flow is read: the old layout's packaged flow, its
stage-output map, its gates' ``asks_user`` and their declared edges went with the gate machinery (M5.7 slice (e)),
so a missing document is named as not assessed, never as missing. The record is never changed, and the sealed
history under ``hw/`` is never read: the record-migration flag doesn't reach a tool body yet, so the body validates
as with the flag off, its default.

The findings are the envelope's, and the payload is empty (``NoPayload``). The verdict is ``fail`` when any
finding is an error, ``not_assessed`` when a check was skipped (``record.check_skipped``), else ``pass``. A call with
no project is an ``error``. Every file the call read is reported to the chain (FR-045)."""

from __future__ import annotations

from benchhand_contracts import Finding
from benchhand_contracts.models.envelope.envelope_schema import EnvelopeStatus, Verdict

from benchhand_core.envelope.builder import ResultParts, build
from benchhand_core.flow.findings import NO_PROJECT
from benchhand_core.middleware import CallState, Envelope, ToolBody
from benchhand_core.record import documents
from benchhand_core.record.finding import Severity, error
from benchhand_core.record.validate import CHECK_SKIPPED, validate
from benchhand_core.tools.reads import reporting

__all__ = ["TOOL", "record_validate_body"]

TOOL = "record.validate"

_NO_PROJECT = "the call names no project, so there is no record to validate"


def _verdict(findings: list[Finding]) -> Verdict:
    if any(finding.severity is Severity.error for finding in findings):
        return Verdict.fail
    if any(finding.code == CHECK_SKIPPED for finding in findings):
        return Verdict.not_assessed
    return Verdict.pass_


def record_validate_body() -> ToolBody:
    """The body of ``record.validate``."""

    def body(call: CallState) -> Envelope:
        root = call.context.project_root
        if root is None:
            finding = error(NO_PROJECT, documents.DESIGN, _NO_PROJECT)
            return build(ResultParts(status=EnvelopeStatus.error, findings=[finding]))
        with reporting(call):
            findings = validate(root)
        return build(
            ResultParts(status=EnvelopeStatus.ok, findings=findings, payload={}, check=[_verdict(findings)])
        )

    return body
