# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The chain's result finaliser: spec 004's ``ResultFinaliser``, built for each job start (spec 011, FR-062;
research R11; plan.md, "The finaliser seam with spec 004").

A tool body that starts a job calls ``CallState.job_finaliser()`` and passes the finaliser in spec 004's
``JobStart``. The finaliser holds the starting call's context, descriptor, arguments digest and report. When the job
ends, ``finalise`` builds the envelope from the worker's output with spec 008's builder. It then runs the chain's
outbound steps and commit on that envelope once, with the held context and descriptor, and without the cut: the
kept bytes stay whole, and the ``jobs.result`` call that sends them is the one that gets cut. It returns the
envelope as RFC 8785 canonical JSON.

The worker's output is the tool's payload as JSON (lead decision on bhn-zjg6). Outbound validation checks it
against the tool's output schema. A body that starts a job whose success has findings of its own, such as a seal's
``storage.durability_unconfirmed`` warning, asks for a *success report* (``CallState.job_finaliser``'s
``success_report``): a succeeded job's output is then one JSON object holding only ``payload``, the tool's payload
(an object), and optionally ``findings``, an array of contract findings, which the ``ok`` envelope keeps, in severity
order and without ``after_cut``, as a failure report's are. Output of such a job that isn't a success report is
not used. The finaliser refuses these cases, each with status ``error``:

- a job whose tool or arguments digest differs from the start's, with ``chain.job.mismatch``;
- a job with no output, or output that isn't a payload, with ``chain.job.output_invalid``. A payload is one JSON
  value with an RFC 8785 form, isn't ``null``, repeats no member name in any object, and nests no deeper than
  ``MAX_OUTPUT_DEPTH``;
- a failed or cancelled job that has output, with ``chain.job.not_succeeded``. When the output is a *failure
  report*, one JSON object that holds only ``findings``, a non-empty array of contract findings, and optionally
  ``payload``, an object (``null`` is not one, and a missing ``payload`` is not ``null``), the envelope keeps
  both, and the payload is the tool's detail (spec 016's part outcomes). The findings are in severity order, as
  the builder sorts any envelope, with the worker's order kept within a severity. ``chain.job.not_succeeded`` is
  an error added after the worker's own, so it follows the worker's errors and comes before its warnings and
  infos. The chain owns ``after_cut``, so it is removed from the worker's findings. Any other output is not
  used.

Every refusal still takes the outbound and commit passes, so it is validated, stamped and audited with the job id.
A step that fails in those passes gives the outcome of FR-061's table, as on any call, so ``finalise`` doesn't
raise. The stamp comes from the starting call's report as frozen when its body returned, or from the job's own
report as the job froze it when it ended, when the body gave one. When that report isn't frozen yet, the result has
no stamp and carries ``chain.provenance.not_stamped``."""

from __future__ import annotations

import copy
import json
from collections.abc import Callable, Sequence
from dataclasses import replace
from typing import TYPE_CHECKING

from benchhand_contracts.models.envelope.envelope_schema import EnvelopeStatus
from benchhand_contracts.models.jobs.job_schema import JobStatus
from pydantic import JsonValue

from benchhand_core.envelope.builder import ResultParts, build
from benchhand_core.middleware import findings as codes
from benchhand_core.middleware.digest import arguments_digest, canonical_json
from benchhand_core.middleware.step import CallFacts, CallState, Envelope, ToolReport
from benchhand_core.record.finding import Finding, Severity

if TYPE_CHECKING:
    from benchhand_core.jobs.finalise import FinishedJob
    from benchhand_core.providers.residency import ProviderUse

FinalisePass = Callable[[CallState], Envelope]
"""The chain's outbound steps and commit, without the cut, on a call that already has its envelope."""

NOT_RETURNED = "the job ended before the call that started it returned, so its inputs are not known in full"
"""Why a job's result has no stamp when its starting call's report isn't frozen yet."""

MAX_OUTPUT_DEPTH = 64
"""How deep the arrays and objects of a job's output may nest. Deeper output would exhaust the stack in the
recursive copies and checks of the outbound pass, so it is refused before the envelope is built."""


class ChainResultFinaliser:
    """The finaliser of one job start. It keeps each job's bytes by job id, so a second call for the same job
    returns the first call's bytes and runs nothing. The job service drops the finaliser once it has kept the
    result, so those bytes aren't held in memory after the file is written (bhn-3rzy)."""

    def __init__(
        self,
        start: CallState,
        finish: FinalisePass,
        report: ToolReport | None = None,
        *,
        success_report: bool = False,
    ) -> None:
        """The finaliser of the job the body of ``start`` starts, over the chain's ``finish`` pass. With
        ``report``, the job's own report, the result is stamped from it and not from ``start``'s (as
        ``CallState.job_finaliser`` says). With ``success_report``, a succeeded job's output is a success report
        (the module says so). Raises ``RuntimeError`` for a call with no descriptor or no validated arguments,
        whose body never runs."""
        if start.descriptor is None or start.arguments is None:
            raise RuntimeError("only a call whose arguments passed validation can start a job")
        self._descriptor = start.descriptor.model_copy(deep=True)
        self._context = start.context
        self._arguments_sha256 = arguments_digest(start.arguments, self._descriptor.idempotency_key)
        # the live report, which the chain freezes as the body returns, or the job's, which the job freezes as it ends
        self._report = start.report if report is None else report
        self._finish = finish
        self._success_report = success_report
        self._kept: dict[str, bytes] = {}

    @property
    def report(self) -> ToolReport:
        """The live report the result is stamped from: the starting call's, or the job's own when the body gave one,
        which holds the inputs reported before the start (``reserve_input``) and takes the inputs the job opens after
        it (``open_reserved``)."""
        return self._report

    def finalise(self, finished: FinishedJob) -> bytes:
        """The RFC 8785 bytes of the job's finalised envelope; the kept bytes on a second call for the job."""
        kept = self._kept.get(finished.job_id)
        if kept is None:
            kept = self._finalised(finished)
            self._kept[finished.job_id] = kept
        return kept

    def _finalised(self, finished: FinishedJob) -> bytes:
        call = CallState(
            descriptor=self._descriptor.model_copy(deep=True),
            context=self._context,
            facts=CallFacts(finalised_job_id=finished.job_id),
        )
        call.report = self._held_report()
        if self._matches(finished):
            call.arguments = copy.deepcopy(dict(finished.arguments))
            call.envelope = _envelope_of(finished, success_report=self._success_report, uses=call.report.uses)
        else:
            message = (
                f"The job {finished.job_id} is not the job this call of {self._descriptor.name} started."
            )
            call.envelope = _refused(codes.JOB_MISMATCH, message, call.report.uses)
        return canonical_json(self._finish(call).to_wire())

    def _matches(self, finished: FinishedJob) -> bool:
        """Whether ``finished`` names the held tool and arguments whose digest is the held one. Arguments that
        have no RFC 8785 form have no digest, so they don't match."""
        if finished.tool != self._descriptor.name:
            return False
        try:
            digest = arguments_digest(finished.arguments, self._descriptor.idempotency_key)
        except ValueError:
            return False
        return digest == self._arguments_sha256

    def _held_report(self) -> ToolReport:
        """A copy of the held report, marked unstampable while it isn't frozen."""
        report = copy.deepcopy(self._report)
        if not self._report.frozen:
            report.unstampable = NOT_RETURNED
        return report


def _envelope_of(
    finished: FinishedJob, *, success_report: bool, uses: Sequence[ProviderUse] = ()
) -> Envelope:
    """The envelope the builder makes of the job's output, or the refusal of FR-062 that the output gives. With
    ``success_report``, a succeeded job's output is a success report. ``uses`` are the providers the job reported
    using (``ToolReport.used``): its ``warm`` and ``warm_reason`` say which of them started cold, or that none
    ran (spec 008, FR-003; bead bhn-qbxte), on every envelope, a refusal of the job's output included: a provider
    that started cold for a job whose worker then failed before writing its output still started cold."""
    status = finished.status.value
    if finished.output is None:
        message = f"The job {finished.job_id} ended {status} with no output."
        return _refused(codes.JOB_OUTPUT_INVALID, message, uses)
    payload = _payload_of(finished.output)
    if finished.status is not JobStatus.succeeded:
        return _failed(finished, payload, uses)
    parts = None if isinstance(payload, _NotPayload) else _succeeded(payload, success_report=success_report)
    if parts is not None:
        try:
            return build(replace(parts, provider_uses=tuple(uses)))
        except ValueError:
            pass  # a ContractRefusal: the output isn't a payload the envelope can hold
    message = f"The job {finished.job_id} wrote output that isn't one JSON value the tool's result can hold."
    return _refused(codes.JOB_OUTPUT_INVALID, message, uses)


def _failed(finished: FinishedJob, output: JsonValue | _NotPayload, uses: Sequence[ProviderUse]) -> Envelope:
    """The ``error`` envelope of a failed or cancelled job with output. A failure report keeps the job's findings
    and payload, with ``chain.job.not_succeeded`` added after them for the builder to sort by severity; any other
    output isn't used."""
    report = None if isinstance(output, _NotPayload) else _failure_report(output)
    status = finished.status.value
    if report is None:
        message = f"The job {finished.job_id} ended {status}, so its output is not used."
        return _refused(codes.JOB_NOT_SUCCEEDED, message, uses)
    reported, detail = report
    message = (
        f"The job {finished.job_id} ended {status}; the findings and detail before this one are its own."
    )
    last = codes.chain_finding(codes.JOB_NOT_SUCCEEDED, Severity.error, codes.JOB_SUBJECT, message)
    try:
        return build(
            ResultParts(
                status=EnvelopeStatus.error,
                findings=[*reported, last],
                payload=detail,
                provider_uses=tuple(uses),
            )
        )
    except ValueError:
        pass  # a ContractRefusal: the report doesn't fit the envelope
    message = f"The job {finished.job_id} ended {status}, so its output is not used."
    return _refused(codes.JOB_NOT_SUCCEEDED, message, uses)


def _succeeded(output: JsonValue, *, success_report: bool) -> ResultParts | None:
    """The ``ok`` result of a succeeded job's output: the output as the payload, or with ``success_report`` the
    payload and findings of a success report; None when the output isn't one."""
    if not success_report:
        return ResultParts(status=EnvelopeStatus.ok, payload=output)
    if not isinstance(output, dict) or not output.keys() <= {"findings", "payload"}:
        return None
    detail = output.get("payload")
    listed = output.get("findings", [])
    if not isinstance(detail, dict) or not isinstance(listed, list):
        return None
    try:
        findings = [_reported(item) for item in listed]
    except ValueError:  # a ContractRefusal: an item isn't a contract finding
        return None
    return ResultParts(status=EnvelopeStatus.ok, findings=findings, payload=detail)


def _failure_report(output: JsonValue) -> tuple[list[Finding], JsonValue] | None:
    """The findings and the payload (None when the report has none) of a failure report, or None when ``output``
    isn't one."""
    if not isinstance(output, dict) or not output.keys() <= {"findings", "payload"}:
        return None
    listed = output.get("findings")
    detail = output.get("payload")
    if not isinstance(listed, list) or not listed:
        return None
    # ``null`` is not an object, and is not a missing payload either
    if "payload" in output and not isinstance(detail, dict):
        return None
    try:
        return [_reported(item) for item in listed], detail
    except ValueError:  # a ContractRefusal: an item isn't a contract finding
        return None


def _reported(item: JsonValue) -> Finding:
    """The contract finding a worker reported, without ``after_cut``, which only the chain sets."""
    if isinstance(item, dict):
        item = {name: value for name, value in item.items() if name != "after_cut"}
    return Finding.model_validate(item)


class _NotPayload:
    """Output that isn't a payload: not one JSON value with an RFC 8785 form, ``null``, or nested deeper than
    ``MAX_OUTPUT_DEPTH``."""


def _payload_of(output: bytes) -> JsonValue | _NotPayload:
    """The JSON value of ``output``. Every tool's payload is an object, so ``null`` is not one."""
    try:
        value = json.loads(output, object_pairs_hook=_unique_members)
        if value is None or not _within_depth(value):
            return _NotPayload()
        canonical_json(value)  # refuses NaN, an infinity, an integer past 2^53 and a lone surrogate
    except (ValueError, RecursionError):
        return _NotPayload()
    return value


def _unique_members(pairs: list[tuple[str, JsonValue]]) -> dict[str, JsonValue]:
    """An object of ``pairs``, refusing a repeated member name, which a plain decode would collapse."""
    members = dict(pairs)
    if len(members) != len(pairs):
        raise ValueError("an object repeats a member name")
    return members


def _within_depth(value: JsonValue) -> bool:
    """Whether the arrays and objects of ``value`` nest no deeper than ``MAX_OUTPUT_DEPTH``, checked without
    recursion."""
    pending: list[tuple[JsonValue, int]] = [(value, 1)]
    while pending:
        item, depth = pending.pop()
        if isinstance(item, dict):
            children = list(item.values())
        elif isinstance(item, list):
            children = item
        else:
            continue
        if depth > MAX_OUTPUT_DEPTH:
            return False
        pending.extend((child, depth + 1) for child in children)
    return True


def _refused(code: str, message: str, uses: Sequence[ProviderUse] = ()) -> Envelope:
    """The ``error`` envelope of the refusal ``code``, whose ``warm`` says which of ``uses`` started cold."""
    finding = codes.chain_finding(code, Severity.error, codes.JOB_SUBJECT, message)
    return build(ResultParts(status=EnvelopeStatus.error, findings=[finding], provider_uses=tuple(uses)))
