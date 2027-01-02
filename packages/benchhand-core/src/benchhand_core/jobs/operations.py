# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The operations behind jobs.start, jobs.status, jobs.cancel and jobs.result (spec 004 FR-029 to FR-032, FR-046,
FR-047, FR-049; research R7; critique C3, C4, C8).

Each operation returns a typed outcome, and spec 24 turns it into an envelope. The service raises internally; this
boundary turns each error of the finding table (data-model.md, Finding codes) into an outcome whose finding carries
the table's code, and never raises for one. An error outside that table, such as a `JobStart` the host built wrong,
is a bug and still raises.

- `start_job` and `start_kind_job` answer `Started` for a job this call started, and `Replayed` for one an earlier
  call started. `Replayed.status` tells spec 24 to answer `pending` for a `queued` or `running` job, and `ok` with a
  `jobs.result` next action for a `succeeded` one (critique C4). A refusal or error is `Refused`.
- `job_status` and `cancel_job` answer `Answered`, with the re-run call of an `interrupted` job (FR-012). An id in
  neither memory nor the journal is `Unknown`, and a job whose owner can't be checked from here is `Unverifiable`.
- `job_result` answers `Delivered` with the JobResult payload of a finished job: its handle and its kept result, as
  kept. A job with none is `Refused` with `jobs.not_finalised`, `jobs.result_missing` or `jobs.result_too_large`.
"""

from __future__ import annotations

from dataclasses import dataclass, replace
from typing import Protocol

from benchhand_contracts.models.envelope.envelope_schema import EnvelopeNextAction, EnvelopeStatus
from benchhand_contracts.models.jobs.job_schema import JobHandle, JobStatus, ReRunCall
from benchhand_contracts.models.jobs.tools_schema import JobResult, JobStartInput
from pydantic import ValidationError

from benchhand_core.jobs.errors import (
    JOURNAL_UNAVAILABLE,
    UNVERIFIABLE,
    ExecutableNotApproved,
    JobResultTooLarge,
    JobUnverifiable,
    KindRequiresOwnTool,
    LaunchFailed,
    LogFolderRefused,
    NotFinalised,
    OwnedElsewhere,
    ProviderNotApproved,
    RecordError,
    ResultMissing,
    TooManyRunning,
    UnknownJob,
    UnknownKind,
)
from benchhand_core.jobs.finalise import ResultFinaliser
from benchhand_core.jobs.journal import (
    JournalBusy,
    JournalError,
    JournalOffReason,
    JournalUnavailable,
    StartUndetermined,
)
from benchhand_core.jobs.keys import JOBS_STATUS_TOOL, JournalUnavailableRefusal, KeyConflict
from benchhand_core.jobs.kinds import JobKinds
from benchhand_core.jobs.service import JobService, JobStart
from benchhand_core.jobs.specs import _retry_call
from benchhand_core.middleware.findings import VALIDATION_ARGUMENT_INVALID
from benchhand_core.record.finding import Finding, Severity

JOBS_START_TOOL = "jobs.start"
JOBS_CANCEL_TOOL = "jobs.cancel"
JOBS_RESULT_TOOL = "jobs.result"
UNKNOWN_JOB = "jobs.unknown_job"
JOURNAL_BUSY = "jobs.journal_busy"
_BUSY_RETRY = "the journal's writer was busy and nothing was started: make the same call again"

# The errors the finding table answers `refused`; every other one it answers `error`.
_REFUSALS = (
    KindRequiresOwnTool,
    ExecutableNotApproved,
    ProviderNotApproved,
    LogFolderRefused,
    KeyConflict,
    JournalUnavailableRefusal,
    OwnedElsewhere,
    NotFinalised,
    ResultMissing,
    JobResultTooLarge,
    TooManyRunning,
)
# The errors these operations turn into outcomes: each case of the finding table that they reach. The service
# classifies a launch that failed after the row was committed as LaunchFailed, at the launch, and writes the row
# `failed` (FR-050); any other OSError, such as one stopping a running job's work, is a bug and raises.
_ANSWERED = (*_REFUSALS, UnknownKind, JournalError, RecordError, JobUnverifiable, UnknownJob, LaunchFailed)


@dataclass(frozen=True)
class Started:
    """A job this call started; spec 24 answers `pending` with its handle."""

    handle: JobHandle


@dataclass(frozen=True)
class Replayed:
    """The job an earlier call started with the same key and inputs, or an earlier unconfirmed start of the same call;
    nothing was started. Its status decides the answer: `pending` for `queued` or `running`, `ok` with a `jobs.result`
    next action for `succeeded` (critique C4)."""

    handle: JobHandle

    @property
    def status(self) -> JobStatus:
        return self.handle.status


@dataclass(frozen=True)
class Answered:
    """A job's handle. `rerun_call` is the call that started an `interrupted` job, None for any other status
    (FR-012)."""

    handle: JobHandle
    rerun_call: ReRunCall | None = None


@dataclass(frozen=True)
class Unknown:
    """An id in neither memory nor the journal: an `error` with `jobs.unknown_job` (FR-017, research R7)."""

    finding: Finding

    @property
    def code(self) -> str:
        return self.finding.code


@dataclass(frozen=True)
class Unverifiable:
    """A job journaled on another host, or whose row fails a read rule: an `error` with `jobs.unverifiable`. Its row
    stays as written (FR-016)."""

    finding: Finding

    @property
    def code(self) -> str:
        return self.finding.code


@dataclass(frozen=True)
class Refused:
    """A call the operation didn't do. `status` is the finding table's result, `refused` or `error`, and
    `next_actions` the calls it names."""

    status: EnvelopeStatus
    finding: Finding
    next_actions: tuple[EnvelopeNextAction, ...] = ()

    @property
    def code(self) -> str:
        return self.finding.code


@dataclass(frozen=True)
class Delivered:
    """A finished job's kept result; spec 24 answers `ok` with `payload`, the job's handle beside the result as the
    service kept it (FR-049)."""

    payload: JobResult


type StartOutcome = Started | Replayed | Refused
type JobOutcome = Answered | Unknown | Unverifiable | Refused
type ResultOutcome = Delivered | Unknown | Unverifiable | Refused


def start_job(service: JobService, start: JobStart) -> StartOutcome:
    """Start `start` through `service` (FR-050), or replay the job its key names (FR-021)."""
    try:
        handle, replayed = service.start_or_replay(start)
    except JournalBusy as busy:
        # Nothing was written or spawned, so the same validated call can be made again (bhn-ewpkx).
        return replace(_refused(busy, start.tool), next_actions=(_action(_retry_call(start), _BUSY_RETRY),))
    except _ANSWERED as error:
        return _refused(error, start.tool)
    return Replayed(handle) if replayed else Started(handle)


def start_kind_job(
    service: JobService, kinds: JobKinds, request: JobStartInput, finaliser: ResultFinaliser
) -> StartOutcome:
    """The jobs.start call `request`: the kind checks of `kinds` (FR-048, FR-054), then `start_job` with the
    `finaliser` of the starting call, which is `CallState.job_finaliser()` (spec 011 FR-062). Arguments the
    kind's model refuses are an `error` with `chain.validation.argument_invalid`, which names each failing field
    and never its value."""
    try:
        start = kinds.start_of(
            request.kind,
            request.arguments,
            project_root=service.project_root,
            finaliser=finaliser,
            idempotency_key=request.idempotency_key,
        )
    except _ANSWERED as error:
        return _refused(error, JOBS_START_TOOL)
    except ValidationError as error:
        return Refused(
            EnvelopeStatus.error, _finding(VALIDATION_ARGUMENT_INVALID, JOBS_START_TOOL, _invalid(error))
        )
    return start_job(service, start)


class StatusReads(Protocol):
    """What ``job_status`` reads: a job service, or the read-only ``JournalLookup`` of ``benchhand jobs watch``."""

    @property
    def journal_off_reason(self) -> JournalOffReason | None: ...

    def status_answer(self, job_id: str) -> tuple[JobHandle, ReRunCall | None]: ...


def job_status(service: StatusReads, job_id: str) -> JobOutcome:
    """The handle of `job_id`, from this session's memory or the job's judged row (FR-011, FR-030, FR-032)."""
    try:
        return _answered(*service.status_answer(job_id))
    except _ANSWERED as error:
        return _not_answered(service, error, JOBS_STATUS_TOOL)


def cancel_job(service: JobService, job_id: str) -> JobOutcome:
    """Stop `job_id`: TERM to its group, the grace period, then KILL, which answers `cancelled`. A job that already
    ended keeps its status, so a second cancel answers the first's. A job another live server owns is refused with
    `jobs.owned_elsewhere` (FR-047)."""
    try:
        return _answered(*service.cancel_answer(job_id))
    except _ANSWERED as error:
        return _not_answered(service, error, JOBS_CANCEL_TOOL)


class KeptResults(Protocol):
    """What ``job_result`` reads: a job service, or the read-only ``JournalLookup`` of ``benchhand jobs timing``."""

    @property
    def journal_off_reason(self) -> JournalOffReason | None: ...

    def kept_result(self, job_id: str) -> JobResult: ...


def job_result(service: KeptResults, job_id: str) -> ResultOutcome:
    """The kept result of `job_id`, a `succeeded`, `failed` or `cancelled` job, beside its handle (FR-049, FR-051,
    FR-059). It reads the kept file and never finalises again, so repeated lookups, and lookups after a restart,
    return the same result. A job with no result to serve is `Refused`, with a next action (FR-032)."""
    try:
        return Delivered(service.kept_result(job_id))
    except _ANSWERED as error:
        return _not_answered(service, error, JOBS_RESULT_TOOL)


def _answered(handle: JobHandle, rerun: ReRunCall | None) -> Answered:
    return Answered(handle) if rerun is None else Answered(handle, rerun)


def _not_answered(
    service: KeptResults | StatusReads, error: BaseException, tool: str
) -> Unknown | Unverifiable | Refused:
    if isinstance(error, UnknownJob):
        return Unknown(_finding(UNKNOWN_JOB, tool, _unknown(service, error)))
    if isinstance(error, JobUnverifiable | RecordError):
        return Unverifiable(_finding(UNVERIFIABLE, tool, str(error)))
    return _refused(error, tool)


def _unknown(service: KeptResults | StatusReads, error: UnknownJob) -> str:
    """The unknown job's message. With the journal off it says so, since the id may have been journaled (R7)."""
    reason = service.journal_off_reason
    if reason is None:
        return str(error)
    return f"{error}; the job journal is unavailable ({reason}), so a job journaled earlier can't be found"


def _refused(error: BaseException, tool: str) -> Refused:
    status = EnvelopeStatus.refused if isinstance(error, _REFUSALS) else EnvelopeStatus.error
    return Refused(status, _finding_of(error, tool), _next_actions(error))


def _finding_of(error: BaseException, tool: str) -> Finding:
    """The finding table's finding for `error`: its own `code`, or the one the table gives its kind."""
    message = _message(error)
    code = getattr(error, "code", None)
    if isinstance(code, str):
        return _finding(code, tool, message)
    if isinstance(error, UnknownJob):
        return _finding(UNKNOWN_JOB, tool, message)
    if isinstance(error, RecordError):
        return _finding(UNVERIFIABLE, tool, message)
    if isinstance(error, JournalUnavailable):
        return _finding(JOURNAL_UNAVAILABLE, tool, message)
    # JournalBusy, and a write that failed and rolled back with the journal still on
    return _finding(JOURNAL_BUSY, tool, message)


def _message(error: BaseException) -> str:
    if isinstance(error, JournalError) and not isinstance(
        error, JournalBusy | JournalUnavailable | StartUndetermined
    ):
        return f"{error}; nothing was started or changed, so the same call can be made again"
    return str(error)


def _next_actions(error: BaseException) -> tuple[EnvelopeNextAction, ...]:
    if isinstance(error, KeyConflict | JournalUnavailableRefusal | NotFinalised | ResultMissing):
        return error.next_actions
    if isinstance(error, KindRequiresOwnTool):
        return (_action(error.next_action, f"start the {error.kind} job through its own tool, {error.tool}"),)
    if isinstance(error, StartUndetermined) and error.retry is not None:
        reason = (
            "make the same call again with the same idempotency key: it starts the job once if its row exists"
        )
        return (_action(error.retry, reason),)
    if isinstance(error, OwnedElsewhere):
        status = ReRunCall(tool=JOBS_STATUS_TOOL, arguments={"job_id": error.job_id})
        return (_action(status, f"see job {error.job_id}, which the server that owns it stops"),)
    if isinstance(error, TooManyRunning):
        status = ReRunCall(tool=JOBS_STATUS_TOOL, arguments={"job_id": error.running_job_id})
        return (_action(status, f"see job {error.running_job_id}, which runs; start again once one ends"),)
    return ()


def _action(call: ReRunCall, reason: str) -> EnvelopeNextAction:
    return EnvelopeNextAction(tool=call.tool, arguments=dict(call.arguments), reason=reason, needs_user=False)


def _invalid(error: ValidationError) -> str:
    fields = "; ".join(
        f"/{'/'.join(str(part) for part in detail['loc'])}: {detail['msg']}"
        for detail in error.errors(include_input=False, include_url=False)
    )
    return f"the job kind's arguments fail its model: {fields}"


def _finding(code: str, tool: str, message: str) -> Finding:
    """A blocking finding whose subject is the called `tool`; it names no project file."""
    return Finding(code=code, severity=Severity.error, subject=tool, message=message)
