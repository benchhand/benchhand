# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The ``jobs.*`` tool bodies over the run's job service (spec 004, FR-029 to FR-032, FR-046 to FR-049; design-v8.7
§14 M3.7, bead bhn-ni4ib.8).

Each body runs one operation of :mod:`benchhand_core.jobs.operations` on the job thread and turns its typed outcome
into the envelope:

- ``jobs.status`` and ``jobs.cancel``: ``ok`` with the job's handle as the payload. An ``interrupted`` job, one whose
  server stopped while it ran, names the call that started it as the next action, so the agent can run it again.
  A build this server runs that is still queued or running adds, in ``jobs.status``'s payload, ``provisional``: the
  findings of its ended stages so far (:mod:`benchhand_core.jobs.provisional`, bead bhn-8uino), which credit nothing.
- ``jobs.result``: ``ok`` with the ``JobResult``, the handle beside the kept, finalised result as kept.
- ``jobs.start``: ``pending`` with the handle of the job it started, or of the queued or running job the same key
  started; a finished job the key started is ``ok`` with a ``jobs.result`` next action. The kinds are the ones the
  host registers, none in this release, so every kind is ``jobs.unknown_kind`` or, for a kind only its own tool
  starts, such as ``model/build``, ``jobs.kind_requires_own_tool``.

A succeeded ``model/build`` job is credited only from its evidence: each of the three reads, and ``model.build``'s
replay of a succeeded job its key started, checks, with
:func:`~benchhand_core.kernel.build_evidence.build_evidence`, that its job directory holds the receipt and the checks
of that job and the outputs the receipt names, and answers ``error`` with ``build.evidence_missing`` when it
doesn't, so a journal row alone never reads as a built version.

A call whose operation the job thread's queue refused at the first end signal, so it never ran, is ``refused`` with
``jobs.shutting_down``, and its next action is the same call, once the server runs again.

An id in neither memory nor the journal is an ``error`` with ``jobs.unknown_job``, and a job whose owner can't be
checked from here an ``error`` with ``jobs.unverifiable``; every other refusal takes the status, finding and next
actions the operation gives. A run with no job service, such as a command line call, answers each call with an ``error`` with
``jobs.journal_unavailable``."""

from __future__ import annotations

from collections.abc import Callable

from benchhand_contracts.models.envelope.envelope_schema import EnvelopeNextAction, EnvelopeStatus
from benchhand_contracts.models.jobs.job_schema import JobHandle, JobStatus
from benchhand_contracts.models.jobs.tools_schema import (
    JobCancelInput,
    JobResult,
    JobResultInput,
    JobStartInput,
    JobStatusInput,
)

from benchhand_core.envelope.builder import ResultParts, build
from benchhand_core.jobs import (
    Answered,
    Delivered,
    JobKinds,
    JobService,
    Refused,
    Replayed,
    cancel_job,
    job_result,
    job_status,
    start_kind_job,
)
from benchhand_core.jobs.errors import JOURNAL_UNAVAILABLE, SHUTTING_DOWN
from benchhand_core.jobs.provisional import PROVISIONAL
from benchhand_core.kernel.build_checks_read import checks_read
from benchhand_core.kernel.build_evidence import build_evidence, credited_checks
from benchhand_core.kernel.jobs import PARENT_KIND
from benchhand_core.middleware import (
    CallState,
    Envelope,
    JobServicePort,
    JobServiceShuttingDown,
    JobServiceUnavailable,
    JournalReadPort,
    ToolBody,
)
from benchhand_core.record.finding import Finding, error

__all__ = [
    "jobs_cancel_body",
    "jobs_result_body",
    "jobs_start_body",
    "jobs_status_body",
    "refused_envelope",
    "uncredited_build",
]

_RERUN = "the job was interrupted when its server stopped; make the call that started it again"
_RESULT = "the job already finished; read its kept result"
_SHUTTING_DOWN = "the server is shutting down, so the job operation didn't run"
_AGAIN = "the call didn't run; start the server again and make it again"
_NO_SERVICE = "this surface runs no job service, so no job can be started, followed or read"


def _unavailable(tool: str) -> Envelope:
    finding = error(JOURNAL_UNAVAILABLE, tool, _NO_SERVICE, subject=tool)
    return build(ResultParts(status=EnvelopeStatus.error, findings=[finding]))


def _shutting_down(call: CallState, tool: str) -> Envelope:
    """``refused`` for an operation the job thread never took: nothing ran, so the same call is the next action."""
    arguments = call.input.model_dump(mode="json", by_alias=True, exclude_unset=True)  # type: ignore[union-attr]
    again = EnvelopeNextAction(tool=tool, arguments=arguments, reason=_AGAIN, needs_user=True)
    finding = error(SHUTTING_DOWN, tool, _SHUTTING_DOWN, subject=tool)
    parts = ResultParts(
        status=EnvelopeStatus.refused, findings=[finding], reason=_SHUTTING_DOWN, next_actions=[again]
    )
    return build(parts)


def refused_envelope(outcome: Refused) -> Envelope:
    """The envelope of an operation's refusal: ``refused`` with its reason and the calls that go on, or ``error``
    when it names none, since a refusal with no call to make is an error the user can't act on in a call."""
    refused = outcome.status is EnvelopeStatus.refused and bool(outcome.next_actions)
    parts = ResultParts(
        status=EnvelopeStatus.refused if refused else EnvelopeStatus.error,
        findings=[outcome.finding],
        reason=outcome.finding.message if refused else None,
        next_actions=list(outcome.next_actions),
    )
    return build(parts)


def _not_answered(outcome: object) -> Envelope:
    """The envelope of an outcome that holds no answer: its finding, with the status and actions it names."""
    if isinstance(outcome, Refused):
        return refused_envelope(outcome)
    finding = outcome.finding  # type: ignore[attr-defined] - Unknown and Unverifiable
    return build(ResultParts(status=EnvelopeStatus.error, findings=[finding]))


def uncredited_build(
    call: CallState, jobs: JobServicePort, handle: JobHandle, kept: JobResult | None
) -> Envelope | None:
    """The ``error`` of a succeeded build whose job directory doesn't hold its evidence, None for any other job and
    for a build whose evidence holds. ``kept`` is the job's kept result when the caller read it already. A read of the
    kept result that the job thread refused at shutdown is the ``refused`` of the call, which didn't run, never a
    missing evidence."""
    if handle.kind != PARENT_KIND or handle.status is not JobStatus.succeeded:
        return None
    if kept is None:
        try:
            delivered = jobs.run(lambda service: job_result(service, handle.job_id))
        except JobServiceShuttingDown:
            if call.descriptor is None:
                raise TypeError("a tool body runs only on a call of a known tool") from None
            return _shutting_down(call, call.descriptor.name)
        except JobServiceUnavailable:
            delivered = None
        kept = delivered.payload if isinstance(delivered, Delivered) else None
    finding = build_evidence(call.context.project_root, handle.job_id, None if kept is None else kept.result)
    if finding is None:
        return None
    return build(ResultParts(status=EnvelopeStatus.error, findings=[finding]))


def _handle(outcome: object, call: CallState, jobs: JobServicePort, *, provisional: bool = False) -> Envelope:
    if not isinstance(outcome, Answered):
        return _not_answered(outcome)
    uncredited = uncredited_build(call, jobs, outcome.handle, None)
    if uncredited is not None:
        return uncredited
    actions = []
    if outcome.rerun_call is not None:
        rerun = outcome.rerun_call
        actions.append(
            EnvelopeNextAction(
                tool=rerun.tool, arguments=dict(rerun.arguments), reason=_RERUN, needs_user=False
            )
        )
    payload = outcome.handle.model_dump(mode="json", by_alias=True, exclude_unset=True)
    if provisional:
        payload.update(_provisional(outcome.handle))
    return build(ResultParts(status=EnvelopeStatus.ok, payload=payload, next_actions=actions))


def _provisional(handle: JobHandle) -> dict[str, object]:
    """The ``provisional`` of ``jobs.status``'s payload: what the ended stages of a build of this server still queued
    or running found so far, with the progress the build reported with them, both from one snapshot; nothing for a
    job that ended, whose final result alone counts."""
    if handle.status not in (JobStatus.queued, JobStatus.running):
        return {}
    found = PROVISIONAL.of(handle.job_id)
    return {} if found is None else {"provisional": found.to_wire(), "progress": found.progress()}


def _on_service[T](
    call: CallState, tool: str, jobs: JobServicePort, operation: Callable[[JobService], T]
) -> T | Envelope:
    try:
        return jobs.run(operation)
    except JobServiceShuttingDown:
        return _shutting_down(call, tool)
    except JobServiceUnavailable:
        return _unavailable(tool)


def jobs_status_body(*, jobs: JobServicePort) -> ToolBody:
    """``jobs.status``: the handle of a job, from this server's memory or its judged journal row."""

    def body(call: CallState) -> Envelope:
        arguments = call.input
        if not isinstance(arguments, JobStatusInput):
            raise TypeError("jobs.status runs only on its validated arguments")
        outcome = _on_service(
            call, "jobs.status", jobs, lambda service: job_status(service, arguments.job_id)
        )
        return outcome if isinstance(outcome, Envelope) else _handle(outcome, call, jobs, provisional=True)

    return body


def jobs_cancel_body(*, jobs: JobServicePort) -> ToolBody:
    """``jobs.cancel``: stop a job of this server; a job that already ended keeps its status."""

    def body(call: CallState) -> Envelope:
        arguments = call.input
        if not isinstance(arguments, JobCancelInput):
            raise TypeError("jobs.cancel runs only on its validated arguments")
        outcome = _on_service(
            call, "jobs.cancel", jobs, lambda service: cancel_job(service, arguments.job_id)
        )
        return outcome if isinstance(outcome, Envelope) else _handle(outcome, call, jobs)

    return body


def jobs_result_body(*, jobs: JobServicePort) -> ToolBody:
    """``jobs.result``: a finished job's kept result beside its handle."""

    def body(call: CallState) -> Envelope:
        arguments = call.input
        if not isinstance(arguments, JobResultInput):
            raise TypeError("jobs.result runs only on its validated arguments")
        outcome = (
            job_result(jobs.lookup, arguments.job_id)
            if isinstance(jobs, JournalReadPort)
            else _on_service(call, "jobs.result", jobs, lambda service: job_result(service, arguments.job_id))
        )
        if isinstance(outcome, Envelope):
            return outcome
        if not isinstance(outcome, Delivered):
            return _not_answered(outcome)
        return _delivered(call, outcome.payload)

    return body


def _delivered(call: CallState, kept: JobResult) -> Envelope:
    """The ``ok`` of a job's kept result; for a credited build, with the verdict and findings of its checks, so a
    build whose checks fail never reads as a clean success (bead bhn-69j78)."""
    payload = kept.model_dump(mode="json", by_alias=True, exclude_unset=True)
    handle = kept.job
    if handle.kind != PARENT_KIND or handle.status is not JobStatus.succeeded:
        return build(ResultParts(status=EnvelopeStatus.ok, payload=payload))
    checks = credited_checks(call.context.project_root, handle.job_id, kept.result)
    if isinstance(checks, Finding):
        return build(ResultParts(status=EnvelopeStatus.error, findings=[checks]))
    read = checks_read(handle.job_id, checks)
    return build(
        ResultParts(
            status=EnvelopeStatus.ok, payload=payload, check=[read.verdict], findings=list(read.findings)
        )
    )


def jobs_start_body(*, jobs: JobServicePort, kinds: JobKinds) -> ToolBody:
    """``jobs.start``: start a kind the host registered in ``kinds``, or replay the job the same key started."""

    def body(call: CallState) -> Envelope:
        request = call.input
        if not isinstance(request, JobStartInput):
            raise TypeError("jobs.start runs only on its validated arguments")
        finaliser = call.job_finaliser()
        outcome = _on_service(
            call, "jobs.start", jobs, lambda service: start_kind_job(service, kinds, request, finaliser)
        )
        if isinstance(outcome, Envelope):
            return outcome
        if isinstance(outcome, Refused):
            return _not_answered(outcome)
        handle = outcome.handle
        if isinstance(outcome, Replayed) and handle.status not in (JobStatus.queued, JobStatus.running):
            action = EnvelopeNextAction(
                tool="jobs.result", arguments={"job_id": handle.job_id}, reason=_RESULT, needs_user=False
            )
            return build(ResultParts(status=EnvelopeStatus.ok, payload={}, next_actions=[action]))
        return build(ResultParts(status=EnvelopeStatus.pending, job=handle))

    return body
