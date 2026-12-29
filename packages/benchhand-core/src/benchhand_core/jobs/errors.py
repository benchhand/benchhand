# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""Errors of the job service."""

from __future__ import annotations

import copy
from collections.abc import Mapping

from benchhand_contracts.models.envelope.envelope_schema import EnvelopeNextAction
from benchhand_contracts.models.jobs.job_schema import JobHandle, JobStatus, ReRunCall
from pydantic import JsonValue

UNVERIFIABLE = "jobs.unverifiable"
"""The code of `JobUnverifiable`, and of the operations' answer for a row that fails a read rule."""

LAUNCH_FAILED = "jobs.launch_failed: the job's program could not be started"  # FR-050
"""The `error` of a row whose launch failed. Its work may outlive the row when the launch's stop couldn't be
confirmed, so the row records the supervisor it knew, and a seal waits until that one is gone (`job_ended`)."""

JOURNAL_UNAVAILABLE = "jobs.journal_unavailable"
"""The code of `JournalUnavailableRefusal`, and of the operations' answer for a journal that can't be used."""

SHUTTING_DOWN = "jobs.shutting_down"
"""The code of the ``refused`` answer to a job operation the job thread's queue closed on before it started."""


class JobError(RuntimeError):
    """A job cannot be started, found, or asked to do what was requested."""


class UnknownJob(JobError):
    """No job of that id in this session or the journal."""


class LogFolderRefused(JobError):
    """A refusal: a folder on the way to ``.benchhand/logs/jobs`` is a link or not a folder, or the project folder
    isn't the one the job started in, so no job file is written there (bhn-iwpkv)."""

    code = "jobs.log_folder_refused"


class JobNotSucceeded(JobError):
    """A result was requested of a job that has not succeeded."""


class RecordError(JobError):
    """A job's journal row fails a read rule of the job contract."""


class JobUnverifiable(JobError):
    """An unfinished job journaled on another host, or whose owner can't be checked from here. It answers neither
    running nor interrupted, and its row stays as written (spec 004 FR-016)."""

    code = UNVERIFIABLE


class JobResultTooLarge(JobError):
    """A refusal: a result over the fixed result cap (``RESULT_MAX_BYTES``), refused before it is read, or a
    finalised result that was over it and so wasn't kept (FR-049, FR-055)."""

    code = "jobs.result_too_large"


class NotFinalised(JobError):
    """A refusal: a jobs.result of a `queued`, `running` or `interrupted` job, which has no kept result (FR-049,
    critique C4). The next action is jobs.status of the job, or for an `interrupted` one the call that started it
    (FR-012)."""

    code = "jobs.not_finalised"

    def __init__(self, job_id: str, status: JobStatus, rerun: ReRunCall | None) -> None:
        super().__init__(f"job {job_id} is {status.value}, so it has no finalised result")
        if rerun is None:
            call = ReRunCall(tool="jobs.status", arguments={"job_id": job_id})
            reason = f"see job {job_id}, which has a result once it has finished"
        else:
            call = rerun
            reason = f"make the call that started job {job_id} again: it was interrupted and has no result"
        self.next_actions = (_next_action(call, reason),)


class ResultMissing(JobError):
    """A refusal: a jobs.result of a finished job whose kept result is gone, isn't a regular file or can't be read
    (FR-032, FR-051). `recovery` is the call that makes the result again: the row's `recoveryAction`, or the
    original call under a fresh key when that is null (critique C3)."""

    code = "jobs.result_missing"

    def __init__(self, job_id: str, cause: str, recovery: ReRunCall) -> None:
        super().__init__(f"job {job_id}'s kept result {cause}")
        reason = f"make job {job_id}'s result again, since its kept result can't be served"
        self.next_actions = (_next_action(recovery, reason),)


def _next_action(call: ReRunCall, reason: str) -> EnvelopeNextAction:
    return EnvelopeNextAction(
        tool=call.tool, arguments=copy.deepcopy(dict(call.arguments)), reason=reason, needs_user=False
    )


class OwnedElsewhere(JobError):
    """A refusal: a cancel of a job that another live server owns, which nothing here signals (FR-047)."""

    code = "jobs.owned_elsewhere"

    def __init__(self, job_id: str, owner_pid: int) -> None:
        self.job_id = job_id
        super().__init__(f"job {job_id} is owned by process {owner_pid}, which still runs")


class TooManyRunning(JobError):
    """A refusal: the service already runs `limit` jobs (`jobs.max_running_jobs`, FR-055). The start leaves no row
    and spawns nothing. `running_job_id` is one job that runs, which the next action asks about."""

    code = "jobs.too_many_running"

    def __init__(self, limit: int, running_job_id: str) -> None:
        self.limit = limit
        self.running_job_id = running_job_id
        super().__init__(
            f"this service already runs {limit} jobs, the most it runs at once; no job was started"
        )


class LaunchFailed(JobError):
    """An error: the program of a start's job could not be started after its row was committed, so `handle` is
    `failed` with `jobs.launch_failed`, as is its row (FR-024, FR-050). `launch_error` is what the launch raised, or
    None for the job of an earlier unconfirmed start, whose launch error isn't kept. The message names the error's
    type, never its text."""

    code = "jobs.launch_failed"

    def __init__(self, handle: JobHandle, launch_error: Exception | None) -> None:
        self.handle = handle
        self.launch_error = launch_error
        cause = "" if launch_error is None else f" ({type(launch_error).__name__})"
        super().__init__(f"{handle.error}{cause}; job {handle.job_id} is recorded failed")


class KindRequiresOwnTool(JobError):
    """A refusal: a jobs.start of an `OwnToolJobKind`, which only its own tool starts (FR-048). The tool is the kind
    with `/` read as `.`, and `next_action` calls it with the arguments given for the kind."""

    code = "jobs.kind_requires_own_tool"

    def __init__(self, kind: str, arguments: Mapping[str, JsonValue]) -> None:
        self.kind = kind
        self.tool = kind.replace("/", ".")
        super().__init__(f"a {kind} job starts only through its own tool, {self.tool}, not jobs.start")
        self.next_action = ReRunCall(tool=self.tool, arguments=copy.deepcopy(dict(arguments)))


class UnknownKind(JobError):
    """An error: a jobs.start of a kind no host code registered (FR-054, research R13)."""

    code = "jobs.unknown_kind"

    def __init__(self, kind: str) -> None:
        self.kind = kind
        super().__init__(f"no job kind {kind} is registered")


class ExecutableNotApproved(JobError):
    """A refusal: a kind's factory returned a command whose executable its registration doesn't list (FR-054)."""

    code = "jobs.executable_not_approved"

    def __init__(self, kind: str, executable: str) -> None:
        self.kind = kind
        self.executable = executable
        super().__init__(f"the {kind} kind's registration doesn't approve the executable {executable}")


class ProviderNotApproved(JobError):
    """A refusal: a kind's factory returned work whose provider id its registration doesn't list (FR-054)."""

    code = "jobs.provider_not_approved"

    def __init__(self, kind: str, provider_id: str | None) -> None:
        self.kind = kind
        self.provider_id = provider_id
        super().__init__(f"the {kind} kind's registration doesn't approve the provider {provider_id}")
