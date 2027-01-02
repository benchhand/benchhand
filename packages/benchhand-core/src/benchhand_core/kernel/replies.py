# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""What a kernel tool takes of a hook's reply (spec 016, FR-034, FR-035, FR-053; research R12).

The host checks the reply's ``output`` against the hook's contract itself, since the connection validates only the
result's envelope. ``Answer`` is the reply as a tool uses it: the validated ``output`` when there is a usable one, and
the findings the reply gives. A failure of the call, an output that breaks its contract, an output of another
operation than the one asked, and a ``fail`` coverage with no output naming why are each one ``error`` finding and
no output: never a result the provider didn't give.

A ``fail`` coverage that carries ``output.invalid`` is the provider's one named refusal (``kernel.query_invalid``,
or ``kernel.input_missing``, ``kernel.input_unreadable``, ``kernel.input_too_large`` and
``kernel.geometry_mismatch`` for a file it couldn't use): its code and message are the finding. A coverage of
``unknown`` with an output is kept, with a warning that carries the reason, so the tool still says what wasn't
judged.

A request the host stopped at its hook deadline is its ``infra.provider.timeout`` finding about the subject asked,
whose message names the operation, the hook, the deadline and the ``benchhand.toml`` key that raises it, and
keeps the tail of the provider's standard error (:func:`deadline_finding`; bead bhn-kfh1w): never a reply that
breaks its contract."""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Any

from benchhand_contracts import Finding
from benchhand_contracts.models.provider.protocol_schema import (
    KernelDrawSheetOutput,
    KernelExportOutput,
    KernelInspectOutput,
    KernelSheetRefused,
)
from pydantic import BaseModel, ValidationError

from benchhand_core.kernel.link import KernelReply
from benchhand_core.providers.deadlines import deadline_advice, passed_deadline
from benchhand_core.providers.diagnostics import ProviderFailure
from benchhand_core.providers.findings import failure_finding, stderr_note
from benchhand_core.record.finding import Severity

__all__ = ["REPLY_INVALID", "Answer", "answer_export", "answer_inspect", "deadline_finding", "finding_of"]

REPLY_INVALID = "kernel.reply_invalid"
COVERAGE_UNKNOWN = "kernel.coverage_unknown"
EXPORT_FAILED = "kernel.export_failed"
KERNEL = "kernel"
_CODE = re.compile(r"^(kernel\.[a-z_]+):(?:\s+(.*))?$", re.DOTALL)
"""A coverage reason that opens with its code, as the kernel provider writes one."""


@dataclass(frozen=True)
class Answer:
    """The reply of one request as a tool uses it. ``output`` is the validated output model, None when the call
    gave none that can be used, and ``findings`` hold the error that says so, or a warning that goes with an
    output. ``refused`` is the provider's one refusal of an inspection, in ``findings`` too."""

    output: BaseModel | None
    findings: tuple[Finding, ...] = ()
    refused: bool = False


def finding_of(code: str, severity: Severity, subject: str, message: str) -> Finding:
    return Finding.model_validate(
        {"code": code, "severity": severity, "subject": subject, "message": message}
    )


def deadline_finding(
    failure: ProviderFailure | None, provider: str, method: str, operation: str, subject: str
) -> Finding | None:
    """The error of a request of ``operation`` on ``provider``'s hook ``method`` (``<kind>/<id>``) that the host
    stopped at its deadline, about ``subject``: its ``infra.provider.timeout`` code, with a message that names the
    operation, the hook, the deadline and the key that raises it, then the tail of the provider's standard error
    it carries, as :func:`failure_finding` keeps it. None for any other ``failure``, or none."""
    seconds = passed_deadline(failure)
    if failure is None or seconds is None:
        return None
    message = deadline_advice(provider, method, seconds, operation) + stderr_note(failure)
    return finding_of(failure.code, Severity.error, subject, message)


def _error(code: str, subject: str, message: str) -> Answer:
    return Answer(None, (finding_of(code, Severity.error, subject, message),))


def _reason_error(reply: KernelReply, subject: str, code: str, operation: str) -> Answer:
    """The error of a ``fail`` or ``unknown`` coverage with no output: the code its reason opens with, else the
    ``code`` given. A reason that is only a code has no text after it, so the message names the code and the
    ``operation`` instead of being empty, which a finding refuses."""
    reason = (reply.outcome.reason or "").strip()
    found = _CODE.match(reason)
    if found is not None:
        code, reason = found.group(1), (found.group(2) or "").strip()
        if not reason:
            reason = f"the {operation} reply gave {code} with no reason"
    return _error(code, subject, reason or "the provider gave no reason")


def _output(
    reply: KernelReply, subject: str, hook_id: str, model: type[BaseModel], operation: str
) -> Answer | BaseModel:
    """The validated output of a reply that has one, else the ``Answer`` that ends the call."""
    outcome = reply.outcome
    if outcome.failure is not None:
        timed_out = deadline_finding(
            outcome.failure, reply.provider, f"{KERNEL}/{hook_id}", operation, subject
        )
        found = timed_out or failure_finding(outcome.failure, reply.provider or None, KERNEL, hook_id)
        return Answer(None, (found,))
    raw: Any = (outcome.result or {}).get("output")
    if raw is None:
        return _reason_error(reply, subject, REPLY_INVALID, operation)
    try:
        return model.model_validate(raw)
    except ValidationError:
        return _error(REPLY_INVALID, subject, f"the {hook_id} reply's output breaks its contract")


def _unknown_warning(reply: KernelReply, subject: str) -> tuple[Finding, ...]:
    if reply.outcome.coverage == "pass":
        return ()
    reason = reply.outcome.reason or "the provider gave no reason"
    return (finding_of(COVERAGE_UNKNOWN, Severity.warning, subject, reason),)


def answer_inspect(reply: KernelReply, subject: str, operation: str) -> Answer:
    """The answer of a ``kernel/inspect`` reply to the ``operation`` asked."""
    found = _output(reply, subject, "inspect", KernelInspectOutput, operation)
    if isinstance(found, Answer):
        return found
    root = found.root  # type: ignore[attr-defined]
    answered = getattr(root.operation, "value", root.operation)
    if answered != operation:
        return _error(REPLY_INVALID, subject, f"the reply answers {answered}, not {operation}")
    invalid = getattr(root, "invalid", None)
    if invalid is not None:
        message = Finding.model_validate(
            {"code": invalid.code, "severity": Severity.error, "subject": subject, "message": invalid.message}
        )
        return Answer(None, (message,), refused=True)
    refusal = _sheet_refusal(root, subject)
    if refusal:
        return Answer(None, refusal, refused=True)
    if reply.outcome.coverage == "fail":
        return _error(REPLY_INVALID, subject, "the reply fails with no finding that names why")
    return Answer(root, _unknown_warning(reply, subject))


def _sheet_refusal(root: Any, subject: str) -> tuple[Finding, ...]:
    """The findings of a ``draw_sheet`` reply that refused its sheet (``KernelSheetRefused``), each an error, else
    none: a refused sheet names why in its values, not in an ``invalid`` (design-v8.7 §10 Part sheets)."""
    if not isinstance(root, KernelDrawSheetOutput) or not isinstance(root.values, KernelSheetRefused):
        return ()
    return tuple(
        finding_of(each.code, Severity.error, subject, each.message) for each in root.values.findings
    )


def answer_export(reply: KernelReply, subject: str) -> Answer:
    """The answer of a ``kernel/export`` reply. A ``fail`` coverage that lists files is kept: each mesh check says
    which file broke what."""
    found = _output(reply, subject, "export", KernelExportOutput, "export")
    if isinstance(found, Answer):
        return found
    listed = bool(getattr(found, "files", None))
    if reply.outcome.coverage != "pass" and not listed:
        return _reason_error(reply, subject, EXPORT_FAILED, "export")
    return Answer(
        found, _unknown_warning(reply, subject) if listed and reply.outcome.coverage == "unknown" else ()
    )
