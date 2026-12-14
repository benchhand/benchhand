# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The fallback the chain sends when spec 008's cut can't keep the parts it keeps whole inside the budget (spec 011,
FR-063; research R17), and the reserve and reason bounds it relies on.

The fallback holds the status, the verdict, ``warm`` and ``warm_reason``, ``truncated``, the retrieve handle and its
next action, the stamp, and one ``chain.result.over_bound`` finding. It also holds what its status requires: the
reason of a ``refused`` result (the fixed ``FALLBACK_REASON`` when the tool's own is over ``FALLBACK_REASON_BYTES``),
the whole job handle and the job follow-up call of a ``pending`` one. A stamp that keeps the fallback over the
budget stays in the saved result, and ``chain.provenance.stamp_saved`` takes its place. Both findings are
``synthetic``, so spec 008's join leaves them out. Everything else stays in the saved result."""

from __future__ import annotations

from typing import TYPE_CHECKING, Any, cast

from benchhand_contracts import Envelope
from benchhand_contracts.models.envelope.envelope_schema import (
    EnvelopeLeftOutFindings,
    EnvelopeNextAction,
    EnvelopeStatus,
    EnvelopeTruncation,
)
from pydantic_core import to_json

from benchhand_core.envelope.builder import job_follow_up
from benchhand_core.middleware import findings as codes
from benchhand_core.middleware.findings import FALLBACK_REASON, FALLBACK_REASON_BYTES
from benchhand_core.record.finding import Finding, Severity

if TYPE_CHECKING:
    from benchhand_core.envelope.store import RetrieveHandle

_OVER_BOUND = (
    "The result is too large to send. The part left out holds {errors}, {warnings} and {info}. "
    "The whole result is saved."
)
_OVER_BOUND_ACTION = (
    "Call result.retrieve with the handle in the next actions for the findings and payload, in order."
)
_STAMP_SAVED = "The provenance stamp is too large to send with this result. The saved result holds it."
_STAMP_SAVED_ACTION = (
    "Call result.retrieve with the handle in the next actions; its first parts return the stamp."
)
_SUBJECT = "chain.result"


def _count(number: int, noun: str) -> str:
    return f"{number} {noun}" if number == 1 else f"{number} {noun}s"


def over_bound_finding(left_out: EnvelopeLeftOutFindings) -> Finding:
    """The one finding of a fallback: it counts the findings left out by severity, and is an error when a left-out
    finding is one. ``synthetic``, so the join of the shown and retrieved findings leaves it out."""
    message = _OVER_BOUND.format(
        errors=_count(left_out.error, "error"),
        warnings=_count(left_out.warning, "warning"),
        info=_count(left_out.info, "information finding"),
    )
    return Finding.model_validate(
        {
            "code": codes.RESULT_OVER_BOUND,
            "severity": Severity.error if left_out.error else Severity.warning,
            "subject": _SUBJECT,
            "message": message,
            "action": _OVER_BOUND_ACTION,
            "synthetic": True,
        }
    )


def stamp_saved_finding() -> Finding:
    """The warning that stands in for a stamp the fallback can't hold (FR-048); ``synthetic``, since the fallback
    generates it."""
    return Finding.model_validate(
        {
            "code": codes.PROVENANCE_STAMP_SAVED,
            "severity": Severity.warning,
            "subject": codes.PROVENANCE_SUBJECT,
            "message": _STAMP_SAVED,
            "action": _STAMP_SAVED_ACTION,
            "synthetic": True,
        }
    )


def _size(envelope: Envelope) -> int:
    """The bytes of compact UTF-8 JSON of ``envelope``, as spec 008 counts a result."""
    return len(to_json(envelope.to_wire()))


def _reason(whole: Envelope) -> str:
    reason = whole.reason
    if reason is None or len(to_json(reason)) > FALLBACK_REASON_BYTES:
        return FALLBACK_REASON
    return reason


def _fields(whole: Envelope) -> dict[str, Any]:
    """The parts of ``whole`` the fallback keeps, as the envelope's own fields."""
    fields: dict[str, Any] = {"status": whole.status, "warm": whole.warm}
    if whole.status is EnvelopeStatus.ok and whole.verdict is not None:
        fields["verdict"] = whole.verdict
    if whole.warm_reason is not None:
        fields["warm_reason"] = whole.warm_reason
    if whole.status is EnvelopeStatus.refused:
        fields["reason"] = _reason(whole)
    if whole.status is EnvelopeStatus.pending:
        fields["job"] = whole.job
    return fields


def _actions(whole: Envelope, handle: str) -> list[EnvelopeNextAction]:
    from benchhand_core.envelope.bounded import retrieve_action  # noqa: PLC0415 - bounded imports the store, which imports this package

    retrieve = retrieve_action(cast("RetrieveHandle", handle))
    if whole.status is EnvelopeStatus.pending and whole.job is not None:
        return [job_follow_up(whole.job), retrieve]
    return [retrieve]


def fallback(whole: Envelope, truncated: EnvelopeTruncation, budget: int) -> Envelope:
    """The fallback for ``whole``, which ``bound()`` saved whole under ``truncated.handle``, within ``budget``
    bytes. Raises ``ValueError`` when even the fallback without a stamp is over ``budget``; the caller then sends
    ``chain.result.cut_failed`` instead."""
    fields: dict[str, Any] = _fields(whole) | {
        "findings": [over_bound_finding(truncated.left_out.findings)],
        "next_actions": _actions(whole, str(truncated.handle)),
        "truncated": truncated,
    }
    if whole.provenance is not None:
        with_stamp: dict[str, Any] = {**fields, "provenance": whole.provenance}
        stamped = Envelope(**with_stamp)
        if _size(stamped) <= budget:
            return stamped
        fields["findings"] = [*fields["findings"], stamp_saved_finding()]
    sent = Envelope(**fields)
    if _size(sent) > budget:
        raise ValueError("the fallback doesn't fit the budget")
    return sent
