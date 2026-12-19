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
``synthetic``, so spec 008's join leaves them out. Everything else stays in the saved result.

When the chain cuts a result again because the steps after the cut made it too large (``bounding.refit``), the
fallback also gets the findings those steps added, which the saved result doesn't hold. It shows as many of them as
fit, in their order, each still ``after_cut``, and its ``chain.result.over_bound`` finding counts the others, so
none is dropped unsaid.

So that a large result can still say why it failed, the ``chain.result.over_bound`` finding also names the findings
the fallback leaves out by code, in their order, each with its count and its first ``SUMMARY_PATHS`` paths: the
saved findings (``left``), then the findings of ``later`` it doesn't show. The summary gives up its paths first:
it keeps one path per code, then none. In that shortest form it outranks the last of ``later`` shown, which it
then names too; it is left out when it doesn't fit even with none of ``later`` shown, so the fallback never grows
past its budget."""

from __future__ import annotations

from collections import Counter
from collections.abc import Sequence
from typing import TYPE_CHECKING, Any, cast

from benchhand_contracts import Envelope
from benchhand_contracts.models.common.finding_schema import Finding as GeneratedFinding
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
_UNSAVED = (
    " The steps after the cut added {errors}, {warnings} and {info} that neither this result nor the saved one "
    "holds; run the call on the command line to see them."
)
_OVER_BOUND_ACTION = (
    "Call result.retrieve with the handle in the next actions for the findings and payload, in order."
)
_STAMP_SAVED = "The provenance stamp is too large to send with this result. The saved result holds it."
_STAMP_SAVED_ACTION = (
    "Call result.retrieve with the handle in the next actions; its first parts return the stamp."
)
_SUBJECT = "chain.result"
SUMMARY_PATHS = 3
"""The paths the ``chain.result.over_bound`` finding names for each code it summarises, when they fit."""


def _count(number: int, noun: str) -> str:
    return f"{number} {noun}" if number == 1 else f"{number} {noun}s"


def _counted(template: str, counts: EnvelopeLeftOutFindings) -> str:
    return template.format(
        errors=_count(counts.error, "error"),
        warnings=_count(counts.warning, "warning"),
        info=_count(counts.info, "information finding"),
    )


def over_bound_finding(
    left_out: EnvelopeLeftOutFindings, unsaved: EnvelopeLeftOutFindings | None = None
) -> Finding:
    """The one finding of a fallback: it counts the findings left out by severity, and is an error when a left-out
    finding is one. ``unsaved`` counts the findings the steps after the cut added that the fallback doesn't show and
    the saved result doesn't hold. ``synthetic``, so the join of the shown and retrieved findings leaves it out."""
    message = _counted(_OVER_BOUND, left_out)
    if unsaved is not None and unsaved.error + unsaved.warning + unsaved.info:
        message += _counted(_UNSAVED, unsaved)
    errors = left_out.error + (0 if unsaved is None else unsaved.error)
    return Finding.model_validate(
        {
            "code": codes.RESULT_OVER_BOUND,
            "severity": Severity.error if errors else Severity.warning,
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


def fallback(
    whole: Envelope,
    truncated: EnvelopeTruncation,
    budget: int,
    later: Sequence[GeneratedFinding] = (),
    *,
    left: Sequence[GeneratedFinding] = (),
) -> Envelope:
    """The fallback for ``whole``, which ``bound()`` saved whole under ``truncated.handle``, within ``budget``
    bytes. ``later`` are findings the steps after the cut added, which the saved whole doesn't hold: the fallback
    shows the longest prefix of them that fits, and counts the rest. ``left`` are the saved whole's findings, which
    the fallback leaves out: its ``chain.result.over_bound`` finding names them by code, then the findings of
    ``later`` it doesn't show. To make room for that summary in its shortest form, the fallback shows fewer of
    ``later``, the last first, each one it gives up named in the summary; when the summary doesn't fit even with
    none of ``later`` shown, it is left out and the fallback shows the most of ``later`` that fit. Raises
    ``ValueError`` when even the fallback without a stamp and with none of ``later`` is over ``budget``; the caller
    then sends ``chain.result.cut_failed`` instead."""
    sent, kept = _fitted(whole, truncated, budget, later)
    if not _by_code([*left, *later[kept:]]):
        return sent
    for shown in range(kept, -1, -1):  # the summary's shortest form outranks the last of ``later`` shown
        fewer = sent if shown == kept else _built(whole, truncated, budget, later, shown)
        summarised = None if fewer is None else _summarised(fewer, [*left, *later[shown:]], budget)
        if summarised is not None and summarised is not fewer:
            return summarised
    return sent


def _fitted(
    whole: Envelope, truncated: EnvelopeTruncation, budget: int, later: Sequence[GeneratedFinding]
) -> tuple[Envelope, int]:
    """The fallback with the stamp and the most of ``later`` that fit, and no summary by code, with how many of
    ``later`` it shows."""
    base = _built(whole, truncated, budget, later, 0)
    if base is None:
        raise ValueError("the fallback doesn't fit the budget")
    kept = _prefix(later, budget - _size(base))
    while kept > 0:  # sized from each finding's bytes, then measured whole
        sent = _built(whole, truncated, budget, later, kept)
        if sent is not None:
            return sent, kept
        kept -= 1
    return base, 0


def _by_code(left: Sequence[GeneratedFinding]) -> dict[str, tuple[int, list[str]]]:
    """Each code of the findings ``left`` that the chain didn't generate, in their order, with its count and the
    paths of its first findings that name one, at most ``SUMMARY_PATHS`` of them."""
    found: dict[str, tuple[int, list[str]]] = {}
    for item in left:
        if item.synthetic:
            continue
        count, paths = found.get(item.code, (0, []))
        path = item.model_dump(mode="json", exclude_none=True).get("path")
        if path is not None and len(paths) < SUMMARY_PATHS:
            paths.append(str(path))
        found[item.code] = (count + 1, paths)
    return found


def _summary(found: dict[str, tuple[int, list[str]]], shown: int) -> str:
    """The sentence that names each code with its count and its first ``shown`` paths."""
    parts: list[str] = []
    for code, (count, paths) in found.items():
        named = paths[:shown]
        more = f" and {count - len(named)} more" if named and count > len(named) else ""
        parts.append(f"{code} {count}" + (f" ({', '.join(named)}{more})" if named else ""))
    return f" By code: {'; '.join(parts)}."


def _summarised(sent: Envelope, left: Sequence[GeneratedFinding], budget: int) -> Envelope:
    """``sent`` with its ``chain.result.over_bound`` finding naming ``left`` by code, with as many paths per code
    as fit ``budget``; ``sent`` as it is when no summary fits."""
    found = _by_code(left)
    if not found:
        return sent
    for shown in (SUMMARY_PATHS, 1, 0):
        sentence = _summary(found, shown)
        findings = [
            item.model_copy(update={"message": item.message + sentence}) if _is_over_bound(item) else item
            for item in sent.findings
        ]
        summarised = sent.model_copy(update={"findings": findings})
        if _size(summarised) <= budget:
            return summarised
    return sent


def _is_over_bound(item: GeneratedFinding) -> bool:
    return item.code == codes.RESULT_OVER_BOUND and bool(item.synthetic)


def _prefix(later: Sequence[GeneratedFinding], room: int) -> int:
    """How many leading ``later`` findings fit ``room`` bytes, a comma each."""
    taken = 0
    for item in later:
        room -= len(to_json(item.model_dump(mode="json", by_alias=True, exclude_unset=True))) + 1
        if room < 0:
            break
        taken += 1
    return taken


def _severities(findings: Sequence[GeneratedFinding]) -> EnvelopeLeftOutFindings:
    by = Counter(item.severity for item in findings)
    return EnvelopeLeftOutFindings(
        error=by[Severity.error], warning=by[Severity.warning], info=by[Severity.info]
    )


def _built(
    whole: Envelope, truncated: EnvelopeTruncation, budget: int, later: Sequence[GeneratedFinding], kept: int
) -> Envelope | None:
    """The fallback that shows the first ``kept`` of ``later``, errors first and the rest after its own findings,
    with the stamp when that fits, else with the stamp-saved warning; None when that is over ``budget`` too."""
    shown = later[:kept]
    errors = [item for item in shown if item.severity is Severity.error]
    others = [item for item in shown if item.severity is not Severity.error]
    over = over_bound_finding(truncated.left_out.findings, _severities(later[kept:]))
    fields: dict[str, Any] = _fields(whole) | {
        "findings": [*errors, over, *others],
        "next_actions": _actions(whole, str(truncated.handle)),
        "truncated": truncated,
    }
    if whole.provenance is not None:
        with_stamp: dict[str, Any] = {**fields, "provenance": whole.provenance}
        stamped = Envelope(**with_stamp)
        if _size(stamped) <= budget:
            return stamped
        fields["findings"] = [*errors, over, stamp_saved_finding(), *others]
    sent = Envelope(**fields)
    return sent if _size(sent) <= budget else None
