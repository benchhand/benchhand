# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The job service: long jobs as private process groups, with live state in memory and one journal row each.

A job is a command started under a supervisor (supervisor.py) that runs it in a process group of its own and kills
the whole group when the command ends or the service process does. Each job of the session is held in memory, and
every answer about it comes from there (spec 004 FR-001). Its journal row in the `jobs` table of
`.benchhand/state.sqlite` (journal.py) is committed as `queued` before the worker is spawned, then written `running`
and then final (FR-003 to FR-005, FR-050). A journal that is off or busy at a start leaves that job in memory only
(FR-007). A write the journal can't take waits for the next call, and the answer keeps the real outcome (FR-008).
Rows and handles are the JobJournalEntry and JobHandle models generated from contracts/jobs/job.schema.json.

A job's log and, by default, the output file its worker writes are under `.benchhand/logs/jobs/` (FR-006, research
R9). Nothing is written under `.benchhand/runs/`, the old per-job folder: when it exists, the start report names it
with the action to delete it, and it is never read or deleted (FR-002, research R17).

The service has no threads. `status`, `list_jobs`, `cancel`, `report_progress` and `reap` notice jobs that ended,
reap the work and write the final status. The host calls `reap` periodically so ended jobs do not wait for the
next question about them.

The service runs each job's work through the `JobWork` protocol (work.py) and names no process type. This service
signals only the work it started and still holds; no process id read from a row is ever signalled, since the id
may have been reused, and jobs that share one identity are judged each by its own row. A job another service started is answered from its row,
and its owner is judged at the service's start and again when the job is asked about (recovery.py): a row whose owner
is gone is written `interrupted` and answers the call that started it (FR-011, FR-012, FR-018).
"""

from __future__ import annotations

import copy
import hashlib
import json
import math
import os
import socket
import stat
import threading
import uuid
from collections.abc import Iterator, Mapping, Sequence
from contextlib import contextmanager, suppress
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from types import TracebackType
from typing import Any, NoReturn

from benchhand_contracts import ContractRefusal, ContractViolation, Finding, violations
from benchhand_contracts.models.jobs.job_schema import (
    JobHandle,
    JobJournalEntry,
    JobProgress,
    JobStatus,
    OwnToolJobKind,
    ProcessIdentity,
    ReRunCall,
)
from benchhand_contracts.models.jobs.tools_schema import JobResult
from pydantic import JsonValue

from benchhand_core.jobs.errors import (
    LAUNCH_FAILED,
    JobError,
    JobNotSucceeded,
    JobResultTooLarge,
    JobUnverifiable,
    LaunchFailed,
    NotFinalised,
    OwnedElsewhere,
    RecordError,
    ResultMissing,
    TooManyRunning,
    UnknownJob,
)
from benchhand_core.jobs.finalise import FINISHED_STATUSES, FinishedJob, ResultFinaliser
from benchhand_core.jobs.identity import Unsupported, process_identity, require_posix
from benchhand_core.jobs.journal import (
    JobJournal,
    JobsStateDatabase,
    JournalBusy,
    JournalError,
    JournalOffReason,
    JournalUnavailable,
    JournalWrite,
    OutcomesUnwritten,
    RowRefused,
    RowRule,
    StartTransaction,
    StartUndetermined,
    UnverifiableEntry,
    confirms_start,
    same_request,
)
from benchhand_core.jobs.keys import (
    IDEMPOTENCY_KEY_FIELD,
    JournalUnavailableRefusal,
    KeyConflict,
    KeyOutcome,
    key_outcome,
)
from benchhand_core.jobs.limits import DEFAULT_LOG_MAX_BYTES, DEFAULT_MAX_RUNNING_JOBS, RESULT_MAX_BYTES
from benchhand_core.jobs.process import DEFAULT_GRACE_SECONDS, CommandLauncher
from benchhand_core.jobs.recovery import (
    INTERRUPTS,
    OwnerState,
    interrupted,
    judge_owner,
    of_another_host,
    rerun_call,
)
from benchhand_core.jobs.staging import UnjudgedStaging, remove_stale_staging
from benchhand_core.jobs.work import BoundedLog, JobWork, WaitTimedOut, WorkLaunch, WorkLauncher
from benchhand_core.middleware.digest import arguments_digest
from benchhand_core.middleware.validation import I_JSON_INTEGER_LIMIT
from benchhand_core.storage.atomic import make_dirs, write_atomic
from benchhand_core.storage.layout import ProjectLayout

TERMINAL = frozenset({JobStatus.succeeded, JobStatus.failed, JobStatus.cancelled, JobStatus.interrupted})
JOB_ID_LENGTH = 12
JOB_CONTRACT = "https://benchhand.github.io/benchhand/contracts/jobs/job.schema.json"
JOB_HANDLE_SCHEMA = f"{JOB_CONTRACT}#/$defs/JobHandle"
JOB_FILE_PATH_SCHEMA = f"{JOB_CONTRACT}#/$defs/JobFilePath"
# The kinds only their own tool starts. Every other kind is started through jobs.start, whose caller can't choose
# where the worker's output goes (FR-051).
OWN_TOOL_KINDS = frozenset(kind.value for kind in OwnToolJobKind)
ERROR_MAX_CHARS = 500  # the contract's bound on a row's `error`
LEGACY_RUN_FOLDER_ACTION = (
    "delete .benchhand/runs/ by hand once no server runs for the project; nothing reads it"
)


@dataclass(frozen=True)
class JobSpec:
    """What to run. `env` is added to the service's environment. The job writes its output to `result_path`, which
    defaults to .benchhand/logs/jobs/<jobId>.output.json, and finds it in BENCHHAND_JOB_RESULT (its id is in
    BENCHHAND_JOB_ID). Only a kind its own tool starts (OwnToolJobKind) may choose `result_path`. The kept result is
    always .benchhand/logs/jobs/<jobId>.result.json (FR-051)."""

    kind: str
    argv: Sequence[str]
    cwd: Path | None = None
    env: Mapping[str, str] = field(default_factory=dict)
    result_path: Path | None = None


@dataclass(frozen=True)
class WorkSpec:
    """Work that is not a command: `launcher` builds the job's `JobWork` once the row is committed (FR-050). It
    has the other fields of a `JobSpec`, and the launcher gets the cwd, result file and log through `WorkLaunch`.
    `provider_id` is the provider its work sends requests to, None for none. A kind's registration approves it
    before anything is journaled, since the work it names exists only after (FR-054, kinds.py)."""

    kind: str
    launcher: WorkLauncher
    cwd: Path | None = None
    result_path: Path | None = None
    provider_id: str | None = None


@dataclass(frozen=True)
class JobStart:
    """One start (data-model.md): the tool whose call starts the job, that call's arguments with the idempotency key
    included, what to run (a `JobSpec` command, or a `WorkSpec`), and the call to name when the kept result is gone, None for a re-run of the original call
    under a fresh key (FR-032). The key is the arguments' `idempotency_key`, and the row's `inputsDigest` is the
    arguments digest without it, as spec 011's audit computes it (FR-020, middleware.digest)."""

    tool: str
    arguments: Mapping[str, JsonValue]
    spec: JobSpec | WorkSpec
    recovery_action: ReRunCall | None = None
    finaliser: ResultFinaliser = field(kw_only=True)


@dataclass(frozen=True)
class LegacyRunFolder:
    """A `.benchhand/runs/` left by an earlier version, and what to do with it (research R17)."""

    path: Path
    action: str = LEGACY_RUN_FOLDER_ACTION


@dataclass(frozen=True)
class StartReport:
    """What the service found when it started (FR-007, research R6, R17). `journal_off_reason` is None while the
    journal is available. `pruned`: the job ids whose finished rows the journal pruned, by age and by its row cap;
    their log, default output and kept result under .benchhand/logs/jobs/ are deleted. `interrupted`: the job ids
    of the unfinished rows whose owner was gone, now written `interrupted`; one whose write the journal only
    queued isn't listed, and answers from the queued write until the journal takes it (FR-008). `unverifiable`: the
    job ids of the
    unfinished rows whose owner can't be checked from here, such as another host's, left as written.
    `unjudged_staging`: the staging folders the start kept without judging them, or whose removal failed, each
    with its reason and the operator's action (FR-035). `legacy_run_folder`: a leftover `.benchhand/runs/`, named
    once, never read or deleted. `findings`: spec 003's findings from opening the state database, such as
    `state.reset` and `jobs.journal_reset`, as of the start; a later reconnect's come from `take_findings`."""

    journal_off_reason: JournalOffReason | None
    pruned: tuple[str, ...] = ()
    interrupted: tuple[str, ...] = ()
    unverifiable: tuple[str, ...] = ()
    unjudged_staging: tuple[UnjudgedStaging, ...] = ()
    legacy_run_folder: LegacyRunFolder | None = None
    findings: tuple[Finding, ...] = ()

    @property
    def journal_available(self) -> bool:
        return self.journal_off_reason is None


@dataclass
class _Job:
    """One job of this session. `entry` is its state, which every answer comes from; it is journaled when
    `journaled`. `output` is the file its worker writes its result to. `work` is the job's work until reaped.
    `finaliser` turns it into its kept result when it is reaped (FR-057); the reap detaches it for that one call,
    so a reaped job holds none. `cancelled` is set once the service accepted a cancel of the running work, before
    its `terminate`, so a terminate that raises still leaves the job `cancelled` at the reap that ends it."""

    entry: JobJournalEntry
    output: Path
    journaled: bool
    finaliser: ResultFinaliser | None
    progress: JobProgress = field(default_factory=lambda: JobProgress(fraction=None, message=None))
    work: JobWork | None = None
    cancelled: bool = False


_StartCall = tuple[str, str]  # a start's tool and its full arguments digest (`_call_of`)


@dataclass(frozen=True)
class _UnconfirmedStart:
    """A start whose commit raised or whose reread failed (FR-050): nothing was spawned, and its row may exist.
    It holds the call's identity, captured when the start was recorded, and what the spawn needs once a reread
    confirms the row."""

    call: _StartCall
    launcher: WorkLauncher
    job: _Job
    cwd: Path


def _launcher_of(spec: JobSpec | WorkSpec) -> WorkLauncher:
    return spec.launcher if isinstance(spec, WorkSpec) else CommandLauncher(spec.argv, spec.env)


def _call_of(start: JobStart) -> _StartCall:
    """A start's identity for the retry match: its tool and the canonical digest of its arguments, the key
    included, so `true` and `1` are different calls."""
    return (start.tool, arguments_digest(start.arguments, None))


def _retry_call(start: JobStart) -> ReRunCall:
    """The next action of an undetermined start: the same call, its key included (FR-050). A deep copy, so a
    caller that edits its own nested arguments after the start can't change the call the action repeats."""
    return ReRunCall(tool=start.tool, arguments=copy.deepcopy(dict(start.arguments)))


def _now() -> str:
    """The current time as a UtcTimestamp: whole seconds and Z."""
    return datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


def _too_large(job_id: str) -> JobResultTooLarge:
    return JobResultTooLarge(f"job {job_id}'s result is over {RESULT_MAX_BYTES} bytes, so it isn't read")


def _check_job_file_paths(*paths: tuple[str, str]) -> None:
    """Refuse, before anything is recorded or spawned, a log or result path that the handle's JobFilePath
    would refuse: over 512 characters, with a control character, or not I-JSON. Each path comes with the name of
    the field that holds it. The ContractRefusal names that field and the rule, never the path."""
    found = [
        ContractViolation(JOB_HANDLE_SCHEMA, f"/{name}", violation.schema_path, _rule(violation))
        for name, path in paths
        for violation in violations(JOB_FILE_PATH_SCHEMA, path)
    ]
    if found:
        raise ContractRefusal(JOB_HANDLE_SCHEMA, found)


def _rule(violation: ContractViolation) -> str:
    return violation.schema_path.rsplit("/", 1)[-1] if violation.schema_path else violation.message


def _handle(
    entry: JobJournalEntry, progress: JobProgress | None = None, output: Path | None = None
) -> JobHandle:
    """The handle of a job. `result_path` is set once the job succeeded and wrote its result to `output`; a row of
    another service holds no output path until the result finaliser (B5), so its handle has none."""
    delivered = output is not None and entry.status is JobStatus.succeeded and output.is_file()
    return JobHandle(
        job_id=entry.job_id,
        kind=entry.kind,
        idempotency_key=entry.idempotency_key,
        inputs_digest=entry.inputs_digest,
        status=entry.status,
        progress=(progress or JobProgress(fraction=None, message=None)).model_copy(),
        result_path=str(output) if delivered else None,
        log_path=entry.log_path,
        exit_code=entry.exit_code,
        error=entry.error,
        created_at=entry.created_at,
        started_at=entry.started_at,
        finished_at=entry.finished_at,
    )


def _answer(job: _Job | None, entry: JobJournalEntry) -> tuple[JobHandle, ReRunCall | None]:
    """A handle and, for an interrupted job, its next action, both from one entry (FR-012)."""
    handle = _handle_of(job) if job is not None else _handle(entry)
    if job is not None:
        entry = job.entry
    return handle, (rerun_call(entry) if entry.status is JobStatus.interrupted else None)


def _handle_of(job: _Job) -> JobHandle:
    return _handle(job.entry, job.progress, job.output)


def _unchanged(holder: JobJournalEntry, judged: JobJournalEntry) -> bool:
    """Whether the claim holder read inside the start transaction is still the row judged before it: the same job,
    status and process."""
    return (holder.job_id, holder.status, holder.process) == (judged.job_id, judged.status, judged.process)


def _revised(entry: JobJournalEntry, **changes: Any) -> JobJournalEntry:
    """A validated copy of `entry` with `changes`."""
    return JobJournalEntry.model_validate(entry.model_dump() | changes)


def _with_process(entry: JobJournalEntry, work: JobWork) -> JobJournalEntry:
    """`entry` naming `work`'s process when it names none yet, or `entry` when the identity doesn't read: the row
    then names no supervisor, which a seal's collection never counts as gone."""
    if entry.process is not None:
        return entry
    try:
        return _revised(entry, process=work.identity)
    except Exception:  # noqa: BLE001 - an identity that doesn't read leaves the row as it is
        return entry


def _ended(entry: JobJournalEntry, code: int | None, *, cancelled: bool) -> JobJournalEntry:
    """`entry` with its final status. `code` is None only for a job whose process is gone and whose status nobody
    saw."""
    if cancelled or code is None:
        status, error = JobStatus.cancelled, "the job was cancelled"
    elif code == 0:
        status, error = JobStatus.succeeded, None
    else:
        status, error = JobStatus.failed, _describe_exit(code)
    return _revised(entry, status=status, exit_code=code, error=error, finished_at=_now())


def _describe_exit(code: int) -> str:
    return f"the job was killed by signal {-code}" if code < 0 else f"the job exited with status {code}"


def _status_unread(entry: JobJournalEntry, error: Exception, *, cancelled: bool) -> JobJournalEntry:
    """`entry` final: its work is over, but `terminate`, which gives the exit status, raised `error`. It failed,
    or, when the service accepted its cancel, it was cancelled. The error names the exception's type only, never
    its text, which may carry an adapter's credentials (FR-053)."""
    ended = "the job was cancelled" if cancelled else "the job ended"
    described = f"{ended}, but its exit status could not be read: terminate raised {type(error).__name__}"
    status = JobStatus.cancelled if cancelled else JobStatus.failed
    return _revised(entry, status=status, error=described[:ERROR_MAX_CHARS], finished_at=_now())


def _not_finalised(entry: JobJournalEntry, error: Exception) -> str:
    """The row's error once the job's result couldn't be finalised or kept: the job's own error, if any, then the
    exception's type, never its text (FR-053)."""
    note = f"the job's result was not kept: finalising it raised {type(error).__name__}"
    described = note if entry.error is None else f"{entry.error}; {note}"
    return described[:ERROR_MAX_CHARS]


def _worker_output(path: Path) -> bytes | None:
    """The bytes the worker wrote to its output file, as written, or None when there is no regular file there or it
    can't be read. The open doesn't block, so a FIFO isn't waited on. Raises _OutputOverCap for a file over
    RESULT_MAX_BYTES, by the size the open handle reports, before any of it is read; the read is bounded too, for a
    file that grows (FR-055)."""
    try:
        with open(os.open(path, os.O_RDONLY | os.O_NONBLOCK), "rb") as stream:
            info = os.fstat(stream.fileno())
            if not stat.S_ISREG(info.st_mode):
                return None
            if info.st_size > RESULT_MAX_BYTES:
                raise _OutputOverCap()
            content = stream.read(RESULT_MAX_BYTES + 1)
    except OSError:
        return None
    if len(content) > RESULT_MAX_BYTES:
        raise _OutputOverCap()
    return content


class _OutputOverCap(Exception):
    """A worker output over RESULT_MAX_BYTES, which isn't read (FR-055)."""


def _output_over_cap(entry: JobJournalEntry) -> JobJournalEntry:
    """`entry` once its worker's output was over the result cap (FR-055): a job that would have succeeded ends
    `failed`, and the error names the cap, after the job's own error if there is one."""
    note = f"the job's output was over the fixed {RESULT_MAX_BYTES}-byte result cap, so it wasn't read"
    if entry.status is JobStatus.succeeded:
        return _revised(entry, status=JobStatus.failed, error=note)
    described = note if entry.error is None else f"{entry.error}; {note}"
    return _revised(entry, error=described[:ERROR_MAX_CHARS])


class _Unreadable(Exception):
    """A kept result that is gone, isn't a regular file or can't be read; the message says which."""


def _kept_bytes(path: Path, job_id: str) -> bytes:
    """The bytes of the kept result at `path`, read as a regular file without following a link, up to
    RESULT_MAX_BYTES (FR-051). Their sha256 isn't compared with the row's. Raises JobResultTooLarge for a file over
    the cap and _Unreadable for one that is gone, a link, not a regular file, or unreadable. The open doesn't block,
    so a FIFO isn't waited on."""
    try:
        with open(os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK), "rb") as stream:
            info = os.fstat(stream.fileno())
            if not stat.S_ISREG(info.st_mode):
                raise _Unreadable("isn't a regular file")
            if info.st_size > RESULT_MAX_BYTES:
                raise _too_large(job_id)
            content = stream.read(RESULT_MAX_BYTES + 1)
    except FileNotFoundError:
        raise _Unreadable("is gone") from None
    except OSError as error:  # a link refused by O_NOFOLLOW, or a read that failed
        raise _Unreadable(f"can't be read ({type(error).__name__})") from None
    if len(content) > RESULT_MAX_BYTES:
        raise _too_large(job_id)
    return content


def _kept_object(content: bytes) -> dict[str, Any]:
    """The kept result's JSON object, as the JobResult payload holds it, decoded so that it canonicalises to the
    kept bytes again. `NaN` and the infinities aren't JSON, so a file holding one isn't read."""
    try:
        kept = json.loads(
            content, parse_constant=_no_constant, parse_int=_kept_integer, parse_float=_finite_float
        )
    except ValueError:  # not UTF-8, not JSON, or a constant JSON has no form for
        raise _Unreadable("isn't JSON") from None
    if not isinstance(kept, dict):
        raise _Unreadable("isn't a JSON object")
    return kept


def _kept_integer(token: str) -> int | float:
    """An integer token of the kept result as the finaliser kept it. RFC 8785 writes only integers within
    ±(2^53 − 1), so a token past that was a binary64 float written in integer form (tests/middleware/test_digest.py),
    and it stays one."""
    value = int(token)
    return value if abs(value) <= I_JSON_INTEGER_LIMIT else _finite_float(token)


def _finite_float(token: str) -> float:
    """A number token as a binary64 float. One past its range, which would read as an infinity, isn't JSON that
    RFC 8785 can write, so the file isn't read (ValueError, as _kept_object reads it)."""
    value = float(token)
    if not math.isfinite(value):
        raise ValueError("a number past binary64's range")
    return value


def _no_constant(constant: str) -> NoReturn:
    raise ValueError(f"{constant} is not a JSON number")


def _recovery_call(entry: JobJournalEntry) -> ReRunCall:
    """The call that makes a lost result again (FR-032, critique C3): the row's `recoveryAction`, or for a
    repeatable kind, whose row holds null, the original call under a fresh key. The fresh key is derived from the
    job id, so each lookup names the same call. Following it twice replays the one re-run while that re-run is
    queued, running or succeeded; once it fails, is cancelled or is interrupted, the same key starts another attempt
    (keys.py, `KEY_TABLE`)."""
    if entry.recovery_action is not None:
        return entry.recovery_action.model_copy(deep=True)
    arguments = copy.deepcopy(entry.arguments) | {IDEMPOTENCY_KEY_FIELD: f"rerun-{entry.job_id}"}
    return ReRunCall(tool=entry.tool, arguments=arguments)


class JobService:
    def __init__(
        self,
        project_root: Path,
        *,
        grace_seconds: float = DEFAULT_GRACE_SECONDS,
        log_max_bytes: int = DEFAULT_LOG_MAX_BYTES,
        max_running_jobs: int = DEFAULT_MAX_RUNNING_JOBS,
    ) -> None:
        """`log_max_bytes` is `jobs.log_max_bytes` (FR-055): a job's log holds at most that many bytes of the
        worker's output, as written, then one fixed line. The supervisor stops writing at the bound while the
        job runs on. `max_running_jobs` is `jobs.max_running_jobs`: a start while that many jobs run raises
        TooManyRunning. Raises ValueError, before any I/O, unless each is an int of at least 1 (the contract's
        minimum)."""
        for name, value in (("log_max_bytes", log_max_bytes), ("max_running_jobs", max_running_jobs)):
            if type(value) is not int or value < 1:
                raise ValueError(f"{name} must be an int of at least 1, not {value!r}")
        require_posix()
        self.project_root = Path(project_root).resolve()
        self.grace_seconds = grace_seconds
        self._log_max_bytes = log_max_bytes
        self._max_running_jobs = max_running_jobs
        self._layout = ProjectLayout(self.project_root)
        self._jobs: dict[str, _Job] = {}
        self._unwritten: dict[
            str, JobJournalEntry
        ] = {}  # rows the journal's full queue refused, written next call
        self._off_outcomes: set[str] = set()  # jobs whose write the journal, turned off, never took (FR-007)
        self._unconfirmed: dict[str, _UnconfirmedStart] = {}  # starts the journal couldn't confirm (FR-050)
        self._confirmed_late: dict[str, _StartCall] = {}  # calls a later reread spawned, until retried
        self._prune_due = (
            False  # a final write was committed or queued since the last prune that ran (FR-055)
        )
        self._lock = threading.RLock()
        self._held = threading.local()  # `depth`: how many times this thread holds the lock (`_locked`)
        self._reserved: list[_UnconfirmedStart] = []  # late-confirmed launches, run once the lock is let go
        self._launching: set[str] = set()  # jobs whose launch is reserved or under way, outside the lock
        self._launch_ended = threading.Condition(self._lock)
        identity = process_identity(os.getpid())
        if identity is None:
            raise Unsupported("this process has no identity")
        self._owner = ProcessIdentity(pid=os.getpid(), identity=identity)
        self._journal = JobJournal(JobsStateDatabase(self.project_root))
        self.start_report = self._open()

    @contextmanager
    def _locked(self, *, cancelling: str | None = None) -> Iterator[None]:
        """Hold the service's lock. No launcher runs under it (FR-050; spec 010 SC-010): a launch that takes long,
        a provider's cold start, would hold up every other job's call. A start a reread confirmed under it is only
        reserved there, and the thread's outermost hold launches it once it lets go, whatever the call raised.
        A hold that is for the cancel of `cancelling` launches only that job's start on this thread, which the
        cancel may be about; every other reserved start is launched on a thread of its own, so a cold start
        that hangs can't hold the cancel past its bound (SC-010)."""
        reserved: list[_UnconfirmedStart] = []
        try:
            with self._lock:
                self._held.depth = getattr(self._held, "depth", 0) + 1
                try:
                    yield
                finally:
                    self._held.depth -= 1
                    if self._held.depth == 0:
                        reserved, self._reserved = self._reserved, []
        finally:
            for unconfirmed in reserved:
                if cancelling is None or unconfirmed.job.entry.job_id == cancelling:
                    self._launch_quietly(unconfirmed)
                else:
                    self._dispatch(unconfirmed)

    def _launch_quietly(self, unconfirmed: _UnconfirmedStart) -> None:
        with suppress(Exception):  # _launch recorded the launch failure
            self._launch(unconfirmed.job, unconfirmed.launcher, unconfirmed.cwd)

    def _dispatch(self, unconfirmed: _UnconfirmedStart) -> None:
        """Launch a reserved start on a thread of its own. It stays in `_launching` until the launch ends, so a
        close waits for it as for any launch."""
        try:
            threading.Thread(
                target=self._launch_quietly, args=(unconfirmed,), name="job-launch", daemon=True
            ).start()
        except RuntimeError:  # no thread to be had: launched here, then
            self._launch_quietly(unconfirmed)

    def _await_launch(self, job_id: str | None = None) -> None:
        """Wait, the lock let go meanwhile, until the launch of `job_id`, or of every job when it is None, has
        ended. Bounded by the launchers' own bounds, a provider's `initialize` timer among them. The caller holds
        the lock and has reserved no launch under it, which only its own letting go would run."""
        self._launch_ended.wait_for(
            lambda: not self._launching if job_id is None else job_id not in self._launching
        )

    def _open(self) -> StartReport:
        # Staging is judged before the pruning, which deletes the rows of old final jobs: a folder whose row is
        # pruned would otherwise be kept as having no entry, though its owner is gone (FR-033). The unfinished rows
        # are judged before it too, so the rows written `interrupted` count under the row cap (FR-055).
        unjudged_staging = remove_stale_staging(self._layout, self._journal, self._jobs)
        with self._locked():
            judged_interrupted, unverifiable = self._judge_unfinished()
            pruning = self._journal.open()
            if not pruning.skipped:
                self._prune_due = False
        for job_id in pruning.pruned:
            self._delete_job_files(job_id)
        runs = self._layout.machine / "runs"
        return StartReport(
            journal_off_reason=self._journal.off_reason,
            pruned=pruning.pruned,
            interrupted=judged_interrupted,
            unverifiable=unverifiable,
            unjudged_staging=unjudged_staging,
            legacy_run_folder=LegacyRunFolder(runs) if runs.exists() else None,
            findings=self._journal.take_findings(),
        )

    def take_findings(self) -> tuple[Finding, ...]:
        """The findings recorded since the last take, which the take clears: a reconnect after a busy start that
        resets the state file reports `jobs.journal_reset` here, not in `start_report`, which holds the start's."""
        with self._locked():
            return self._journal.take_findings()

    @property
    def journal_off_reason(self) -> JournalOffReason | None:
        """Why the journal is off for the session now, None while it is available (FR-007)."""
        return self._journal.off_reason

    def _judge_unfinished(self) -> tuple[tuple[str, ...], tuple[str, ...]]:
        """Judge every unfinished row at the start (FR-011, research R6). Returns the ids written `interrupted` and
        those of unverifiable rows. A journal that is off or busy judges nothing here, and a row whose write fails
        is skipped; each is judged again when it is asked about. A row whose `interrupted` the journal only queued
        isn't returned. A row that fails a read rule stays as written."""
        try:
            entries = self._journal.unfinished()
        except JournalError:
            return (), ()
        judged_interrupted: list[str] = []
        unverifiable: list[str] = []
        for entry in entries:
            if isinstance(entry, UnverifiableEntry):
                continue
            try:
                judged, state = self._judged(entry)
            except (JournalError, UnknownJob):  # unknown: another service pruned the row it lost to
                continue
            if judged.status is JobStatus.interrupted and not self._journal.has_queued(judged.job_id):
                judged_interrupted.append(judged.job_id)
            elif state is OwnerState.unverifiable:
                unverifiable.append(judged.job_id)
        return tuple(judged_interrupted), tuple(unverifiable)

    def _judged(self, entry: JobJournalEntry) -> tuple[JobJournalEntry, OwnerState | None]:
        """A row of a job this session doesn't hold, with its owner judged when it is unfinished (FR-011): one whose
        owner is orphaned or gone is written `interrupted`, final, with `finishedAt` set (FR-018). A row of another
        host is unverifiable, finished or not, and stays as written (FR-016). A write the journal only queued is
        the row's answer from here on (FR-008); one the journal, turned off, never took raises JournalUnavailable.
        A write refused because the row turned final since it was read, ended by its owner or judged by another
        service, answers that committed row. Returns the entry and its owner's state, None for a finished row."""
        if of_another_host(entry):
            return entry, OwnerState.unverifiable
        if entry.status in TERMINAL:
            return entry, None
        state = judge_owner(entry)
        if state not in INTERRUPTS:
            return entry, state
        judged = interrupted(entry, _now())
        try:
            written = self._write(judged)
        except RowRefused as refused:
            if refused.rule is not RowRule.final_stays_final:
                raise
            return self._row(entry.job_id), None
        if written is JournalWrite.unavailable:
            assert self._journal.off_reason is not None  # an unavailable write means the journal is off
            raise JournalUnavailable(self._journal.off_reason)
        return judged, state

    def _delete_job_files(self, job_id: str) -> None:
        """Delete the files the service writes for a pruned row, by its job id (a valid JobId) under
        .benchhand/logs/jobs/: its log, its default output and its kept result (FR-009, FR-055). A result path the
        caller chose is the caller's and stays. A link there is skipped, not deleted. A file that is gone, or can't
        be deleted, is left, and never fails the prune."""
        logs = self._layout.job_logs
        for name in (f"{job_id}.log", f"{job_id}.output.json", f"{job_id}.result.json"):
            path = logs / name
            with suppress(OSError):  # a linked logs/jobs inside .benchhand/ is an accepted gap (ADR-0026)
                if not path.is_symlink():
                    path.unlink()

    # -- starting ------------------------------------------------------------------------------

    def start(self, start: JobStart) -> JobHandle:
        """Start a job in its own process group and journal it (FR-050). One start transaction reads the key's claim
        and inserts the row as `queued`, moving the claim off an old row of the same request that ended `failed`,
        `cancelled` or `interrupted` (FR-028). It commits, and a reread confirms the row before the worker is
        spawned. A keyed start whose claim a `queued`, `running` or `succeeded` row of the same request holds
        replays that job's handle and spawns nothing; one whose claim another request holds, another tool or inputs
        digest, raises KeyConflict (`jobs.key_conflict`), and a claim row that fails a read rule raises RecordError;
        neither leaves a row (keys.py). A keyed start whose journal is off raises JournalUnavailableRefusal
        (`jobs.journal_unavailable`, FR-025), and one whose journal is busy raises JournalBusy; neither spawns
        anything. An unkeyed one runs from memory (FR-007). A start while `max_running_jobs` jobs run raises
        TooManyRunning (`jobs.too_many_running`) before any row exists, and leaves the journal as it was, once the
        call would create a job. A keyed replay of a job that runs still answers its handle at the limit.

        A program that cannot be executed from the job's cwd raises FileNotFoundError or PermissionError, as
        subprocess does, and its row ends `failed` with `jobs.launch_failed`. An invalid kind or tool raises
        pydantic's ValidationError (a ValueError). A result path for a kind that jobs.start starts, any kind but an
        OwnToolJobKind, raises ValueError (FR-051). A log or result path the job contract refuses raises
        ContractRefusal (a ValueError). None of those leaves a row. A transaction that fails before its
        commit raises its JournalError and leaves no row, with the claim where it was (FR-024).

        A commit that raised, or a reread that failed, raises StartUndetermined (`jobs.start_undetermined`), whose
        `retry` is this call, and spawns nothing. The service keeps the start as unconfirmed and resolves it at
        its next journal access: a confirmed `queued` row is spawned once, and no row drops it. A retry of the
        same call, the same tool and arguments, answers that job's handle once it is spawned, whichever call spawned
        it, raises StartUndetermined again while the row still can't be read, and starts fresh once the start was
        dropped."""
        try:
            return self.start_or_replay(start)[0]
        except LaunchFailed as failed:
            launch_failed = failed
        # Raised outside the handler, so the launch error keeps its own cause and context, as before LaunchFailed.
        if launch_failed.launch_error is None:
            return launch_failed.handle
        raise launch_failed.launch_error

    def start_or_replay(self, start: JobStart) -> tuple[JobHandle, bool]:
        """`start`'s handle, and whether it is of a job an earlier call started: the replay of a keyed start, or the
        job of an earlier unconfirmed start of the same call (data-model.md, StartOutcome). A launch that fails
        raises LaunchFailed (`jobs.launch_failed`) with what the launch raised, and so does a retry whose earlier
        unconfirmed start's job failed to launch (FR-050). Raises what `start` raises otherwise."""
        spec = start.spec
        if isinstance(spec, JobSpec) and not spec.argv:
            raise ValueError("a job needs a command")
        if spec.result_path is not None and spec.kind not in OWN_TOOL_KINDS:
            raise ValueError(f"a {spec.kind} job can't choose its result path: only its own tool's kinds can")
        if spec.result_path is not None and Path(spec.result_path).resolve().is_relative_to(
            self._layout.job_logs.resolve()
        ):
            # The service clears the output path before each spawn, and this folder holds the jobs' logs and
            # kept results, so an output there could delete another job's file.
            raise ValueError(
                "a job's result path can't be inside .benchhand/logs/jobs; choose a path of your own"
            )
        cwd = Path(spec.cwd) if spec.cwd is not None else self.project_root
        with self._locked():
            retry_of = self._unconfirmed_start_of(start)
            self._catch_up()  # a start it confirms is launched as this hold ends, before the retry's answer
        with self._locked():
            if retry_of is not None and (retried := self._retried(retry_of, start)) is not None:
                if retried.status is JobStatus.failed and retried.error == LAUNCH_FAILED:
                    raise LaunchFailed(retried, None)
                return retried, True
            self._reap_if_full()
            job = self._queue(start)
            if job.entry.idempotency_key is None:
                self._check_capacity()  # a keyed start is checked in its transaction, once its key resolves
            replayed = self._commit_queued(job, start, cwd)
            self._prune_after_final()  # a claim takeover may have written its old holder `interrupted`
            if replayed is not None:
                return replayed, True
            self._jobs[job.entry.job_id] = job
            self._launching.add(job.entry.job_id)  # reserved: it counts as running, and a cancel waits for it
        self._launch(job, _launcher_of(spec), cwd)
        with self._locked():
            return _handle_of(job), False

    def _reap_if_full(self) -> None:
        """At the running-job limit, reap the jobs that ended but weren't reaped yet, so they don't count. It runs
        before the start transaction, which a reap's own journal write must not overlap."""
        if len(self._running()) >= self._max_running_jobs:
            self.reap()

    def _check_capacity(self) -> None:
        """Refuse a start that would create a job while `max_running_jobs` jobs of this service run (FR-055). It
        looks at memory only, so it holds with the journal off or busy, and it writes nothing. Raises TooManyRunning."""
        running = self._running()
        if len(running) >= self._max_running_jobs:
            raise TooManyRunning(self._max_running_jobs, running[-1])

    def _running(self) -> list[str]:
        """The ids of this service's jobs that haven't ended, oldest first."""
        return [job_id for job_id, job in self._jobs.items() if job.entry.status not in TERMINAL]

    def _unconfirmed_start_of(self, start: JobStart) -> str | None:
        """The job id of this session's unconfirmed or late-confirmed start of the same call, matched on the
        identity each start captured when it was recorded (`_call_of`)."""
        held = {job_id: unconfirmed.call for job_id, unconfirmed in self._unconfirmed.items()}
        held.update(self._confirmed_late)
        if not held:
            return None
        call = _call_of(start)
        return next((job_id for job_id, held_call in held.items() if held_call == call), None)

    def _retried(self, job_id: str, start: JobStart) -> JobHandle | None:
        """A retry's answer once `_catch_up` resolved the unconfirmed start `job_id`: its handle when it was
        spawned, by this call's `_catch_up` or an earlier call's, None when it was dropped, so the retry starts
        fresh. One still unresolved raises StartUndetermined again."""
        if job_id in self._unconfirmed:
            raise StartUndetermined(_retry_call(start))
        self._confirmed_late.pop(job_id, None)
        self._await_launch(job_id)  # another call may be launching it
        job = self._jobs.get(job_id)
        return None if job is None else _handle_of(job)

    def _new_job_id(self) -> str:
        while True:
            job_id = uuid.uuid4().hex[:JOB_ID_LENGTH]
            if job_id not in self._jobs:
                return job_id

    def _queue(self, start: JobStart) -> _Job:
        job_id = self._new_job_id()
        logs = self._layout.job_logs
        spec = start.spec
        output = Path(spec.result_path) if spec.result_path is not None else logs / f"{job_id}.output.json"
        output = output.resolve()
        log_path = str(logs / f"{job_id}.log")
        # The worker's output and the kept result are both a resultPath: the handle's and the row's.
        _check_job_file_paths(
            ("logPath", log_path), ("resultPath", str(output)), ("resultPath", str(self._kept_path(job_id)))
        )
        # Deep copies: the entry is the journal's own, so a caller that edits its nested arguments or action
        # after the start can't change what a later write of this row serialises.
        arguments = copy.deepcopy(dict(start.arguments))
        entry = JobJournalEntry(
            job_id=job_id,
            tool=start.tool,
            kind=spec.kind,
            arguments=arguments,
            idempotency_key=arguments.get(IDEMPOTENCY_KEY_FIELD),  # type: ignore[arg-type]  # the model checks it
            inputs_digest=arguments_digest(arguments, IDEMPOTENCY_KEY_FIELD),
            status=JobStatus.queued,
            host=socket.gethostname(),
            owner=self._owner,
            process=None,
            log_path=log_path,
            result_path=None,  # set by the result finaliser (B5)
            result_sha256=None,
            recovery_action=copy.deepcopy(start.recovery_action),
            exit_code=None,
            error=None,
            created_at=_now(),
            started_at=None,
            finished_at=None,
        )
        return _Job(entry, output, journaled=False, finaliser=start.finaliser)

    def _kept_path(self, job_id: str) -> Path:
        """Where the job's kept result is written: .benchhand/logs/jobs/<jobId>.result.json (FR-051)."""
        return self._layout.job_logs / f"{job_id}.result.json"

    def _commit_queued(self, job: _Job, start: JobStart, cwd: Path) -> JobHandle | None:
        """Commit the `queued` row and read it back (FR-050 steps 1 and 2), then mark the job journaled. Returns the
        replayed handle of a keyed start, which commits nothing. A journal that is off leaves an unkeyed job in memory
        only (FR-007), and so does a busy one; a keyed start raises JournalUnavailableRefusal or JournalBusy, since
        without its claim another start of the key could spawn too (FR-025). A commit or a reread that fails keeps
        the start as unconfirmed and raises StartUndetermined."""
        entry = job.entry
        try:
            gone = self._gone_holder(entry)
            with self._journal.start() as transaction:
                replayed = self._claim(transaction, entry, gone)
            if replayed is None:
                self._journal.confirm_queued(entry.job_id, self._owner)
        except JournalUnavailable as off:
            if entry.idempotency_key is not None:
                raise self._journal_unavailable(start, entry.idempotency_key, off.reason) from None
            return None
        except JournalBusy:
            if entry.idempotency_key is not None:
                raise
            return None
        except StartUndetermined as undetermined:
            self._unconfirmed[entry.job_id] = _UnconfirmedStart(
                _call_of(start), _launcher_of(start.spec), job, cwd
            )
            raise StartUndetermined(_retry_call(start)) from undetermined
        if replayed is not None:
            return replayed
        job.journaled = True
        return None

    def _journal_unavailable(
        self, start: JobStart, key: str, reason: JournalOffReason
    ) -> JournalUnavailableRefusal:
        """The refusal of a keyed start while the journal is off (FR-025), with the status of this session's latest
        running job started with the key, when it holds one."""
        held = [
            job_id
            for job_id, job in self._jobs.items()
            if job.entry.idempotency_key == key and job.entry.status is JobStatus.running
        ]
        return JournalUnavailableRefusal(
            start.tool,
            start.arguments,
            database=self._layout.state_database,
            reason=reason,
            held_job_id=held[-1] if held else None,
        )

    def _gone_holder(self, entry: JobJournalEntry) -> JobJournalEntry | None:
        """The row that holds `entry`'s key claim when it has no finish, is of the same request, and its owner is
        `orphaned` or `gone`, the states every recovery path writes `interrupted` (research R5, R6; FR-011). It is
        read and judged before the start transaction, so a slow owner probe never holds the writer (FR-055). An
        `owned` or `unverifiable` owner is no death."""
        key = entry.idempotency_key
        holder = None if key is None else self._journal.claim_holder(key)
        if (
            not isinstance(holder, JobJournalEntry)
            or holder.status in TERMINAL
            or not same_request(holder, entry)
        ):
            return None
        return holder if judge_owner(holder) in INTERRUPTS else None

    def _claim(
        self, transaction: StartTransaction, entry: JobJournalEntry, gone: JobJournalEntry | None
    ) -> JobHandle | None:
        """Inside the start transaction: follow research R5's table for the row that holds the key's claim
        (keys.py; data-model.md, State of one keyed start). A claim of another request raises KeyConflict before
        anything is written. A holder judged `gone` before the transaction, and still unchanged, is written
        `interrupted`. Insert `entry` with the claim, moving it off an old row of the same request that ended
        without success, or return the handle of the row of the same request that holds it while queued, running
        or succeeded, inserting nothing. A start that creates a job is refused at `max_running_jobs` before it
        writes anything (TooManyRunning); a replay is not."""
        key = entry.idempotency_key
        holder = None if key is None else transaction.claim_holder(key)
        if isinstance(holder, UnverifiableEntry):
            raise RecordError(
                f"the journal row that holds the key's claim fails the rule {holder.rule.value}"
            )
        if holder is not None and key_outcome(holder, entry) is KeyOutcome.conflict:
            raise KeyConflict(holder)
        takes_over = holder is not None and gone is not None and _unchanged(holder, gone)
        if holder is not None and not takes_over and key_outcome(holder, entry) is not KeyOutcome.fresh_run:
            job = self._jobs.get(holder.job_id)
            return (
                _handle_of(job) if job is not None else _handle(holder)
            )  # a replay creates no job: no limit
        self._check_capacity()  # the call creates a job: before the claim changes or a row is inserted
        if holder is not None and takes_over:
            holder = interrupted(holder, _now())
            transaction.write(holder)
            self._prune_due = True  # pruned once the transaction commits, never inside it
        transaction.insert_queued(entry, move_claim_from=None if holder is None else holder.job_id)
        return None

    def _launch(self, job: _Job, launcher: WorkLauncher, cwd: Path) -> None:
        """Launch the reserved job's work outside the lock, then journal it running under it, and end the
        reservation. The service owns the work once the launcher returns it, so an error after that, closing the
        log, reading the identity or writing the running row, stops the work before the job is failed as a launch
        failure: LaunchFailed, once the failed row is written. A launcher's ValueError is raised as it is, after
        the same cleanup. A file already at the output path is deleted first, so a reused path can't hand an
        earlier job's output to this job's finaliser."""
        launched: list[JobWork] = []
        error: BaseException | None = None
        try:
            self._run_launcher(job, launcher, cwd, launched)
        except BaseException as raised:  # noqa: BLE001 - recorded under the lock, then raised
            error = raised
        with self._locked():
            try:
                self._adopt(job, launched[0] if launched else None, error)
            finally:
                self._launching.discard(job.entry.job_id)
                self._launch_ended.notify_all()

    def _run_launcher(self, job: _Job, launcher: WorkLauncher, cwd: Path, launched: list[JobWork]) -> None:
        """Call the launcher, without the lock. The work it returns is put in `launched` at once, so a log whose
        close raises still leaves it to be stopped."""
        entry = job.entry
        make_dirs(self._layout.job_logs)
        if not job.output.is_dir():  # a folder there is no result, and stays (see _worker_output)
            with suppress(FileNotFoundError):
                job.output.unlink()
        with open(entry.log_path, "ab") as log:
            launch = WorkLaunch(
                job_id=entry.job_id,
                cwd=cwd,
                output=job.output,
                log=BoundedLog(log, self._log_max_bytes),
                grace_seconds=self.grace_seconds,
            )
            launched.append(launcher(launch))

    def _adopt(self, job: _Job, work: JobWork | None, error: BaseException | None) -> None:
        """Own the launched `work` and journal it running, or fail the launch that raised `error`. The caller holds
        the lock."""
        job.work = work
        if error is None:
            assert work is not None
            try:
                # The running row is part of the launch: work whose row can't say it runs is stopped, never left
                # running behind an error that reads as nothing started.
                running = _revised(
                    job.entry, status=JobStatus.running, process=work.identity, started_at=_now()
                )
                self._record(job, running)
                return
            except BaseException as raised:  # noqa: BLE001 - the launch fails, below
                error = raised
        self._launch_failed(job, error)

    def _launch_failed(self, job: _Job, error: BaseException) -> NoReturn:
        """Stop the work the launch left, if any, record the job failed and raise. The caller holds the lock."""
        entry = job.entry
        if job.work is not None:
            # The failed row names the work's supervisor, so a seal's collection waits until it is gone: a stop
            # that raised can't confirm the work's group ended (`staging.job_ended`).
            entry = _with_process(entry, job.work)
            with suppress(Exception):  # the launch error is the one raised
                job.work.terminate(self.grace_seconds)
            job.work = None
        job.finaliser = None  # a failed launch is never reaped, so nothing else releases it, written or not
        # A refused write of the failed row raises here, as itself: then nothing runs, and nothing claims the row
        # says failed.
        self._record(job, _revised(entry, status=JobStatus.failed, error=LAUNCH_FAILED, finished_at=_now()))
        self._prune_after_final()
        if isinstance(error, ValueError) or not isinstance(error, Exception):
            raise error  # a launcher's refusal of its input is a caller's bug (FR-051), and an interrupt stays one
        raise LaunchFailed(_handle_of(job), error) from error

    # -- the journal ---------------------------------------------------------------------------

    def _record(self, job: _Job, entry: JobJournalEntry) -> None:
        """Make `entry` the job's state, then journal it. A write the journal can't take now waits in its queue, or,
        with that queue full, here; the next call writes it again (FR-008). A write the journal, turned off, never
        takes is remembered for `close` to name (FR-007)."""
        job.entry = entry
        if not job.journaled:
            return
        self._unwritten.pop(entry.job_id, None)
        try:
            written = self._write(entry)
        except JournalBusy:
            self._unwritten[entry.job_id] = entry
            return
        if written is JournalWrite.unavailable:
            self._off_outcomes.add(entry.job_id)

    def _write(self, entry: JobJournalEntry) -> JournalWrite:
        """`JobJournal.write`, every write of a row outside a start transaction. A final row that the journal wrote
        or queued makes a prune due (FR-055)."""
        written = self._journal.write(entry)
        if entry.status in TERMINAL and written is not JournalWrite.unavailable:
            self._prune_due = True
        return written

    def _catch_up(self) -> None:
        """Write what the journal couldn't take earlier: its own queue, then the rows kept here, in order. Then prune
        when a final write made it due, so a final write that a busy journal deferred, or whose prune was busy, is
        pruned after at the next call (FR-055). Then resolve the unconfirmed starts."""
        self._journal.flush()
        for job_id, entry in list(self._unwritten.items()):
            try:
                written = self._write(entry)
            except JournalBusy:
                break
            if written is JournalWrite.unavailable:
                self._off_outcomes.add(job_id)
            del self._unwritten[job_id]
        self._prune_after_final()
        self._resolve_unconfirmed()

    def _resolve_unconfirmed(self) -> None:
        """Reread the row of each unconfirmed start (FR-050). A confirmed `queued` row is spawned, once; any other
        answer, no row included, drops the start. A read that fails again keeps it unconfirmed. A journal that is
        off drops it too: nothing can confirm it, and nothing was spawned."""
        for job_id, unconfirmed in list(self._unconfirmed.items()):
            try:
                entry = self._journal.reread(job_id)
            except JournalUnavailable:
                entry = None
            except JournalError:
                continue
            del self._unconfirmed[job_id]
            if confirms_start(entry, job_id, self._owner):
                self._confirmed_late[job_id] = unconfirmed.call
                self._spawn_confirmed(unconfirmed)

    def _spawn_confirmed(self, unconfirmed: _UnconfirmedStart) -> None:
        """Reserve the launch of a start that a later reread confirmed: the hold of the lock it was confirmed under
        launches it once it lets go (`_locked`). A failed launch leaves the row and the job `failed` with
        `jobs.launch_failed`, which its handle answers; the call that resolved it is about another job."""
        job = unconfirmed.job
        job.journaled = True
        self._jobs[job.entry.job_id] = job
        self._launching.add(job.entry.job_id)
        self._reserved.append(unconfirmed)

    def _row(self, job_id: str) -> JobJournalEntry:
        """The journal row of a job this session doesn't hold."""
        try:
            entry = self._journal.read(job_id)
        except JournalUnavailable:
            entry = None
        if entry is None:
            raise UnknownJob(f"no job {job_id!r}")
        if isinstance(entry, UnverifiableEntry):
            raise RecordError(f"the journal row of job {job_id} fails the rule {entry.rule.value}")
        return entry

    # -- asking --------------------------------------------------------------------------------

    def status(self, job_id: str) -> JobHandle:
        """The job's handle. A job of another service is answered from its row, judged first (FR-011): its owner
        gone, it answers `interrupted`. Raises UnknownJob for an id in neither memory nor the journal (FR-017), and
        JobUnverifiable for a job whose owner can't be checked from here: an unfinished one, or another host's,
        finished or not (FR-016)."""
        with self._locked():
            job, entry = self._asked(job_id)
            return _handle_of(job) if job is not None else _handle(entry)

    def status_answer(self, job_id: str) -> tuple[JobHandle, ReRunCall | None]:
        """`status`, with the next action of an interrupted job (FR-012) built from the same judged entry, so a prune
        of that row after the judging can't turn the answer into an unknown job (#308 r3)."""
        with self._locked():
            job, entry = self._asked(job_id)
            return _answer(job, entry)

    def rerun_call(self, job_id: str) -> ReRunCall:
        """The next action of an interrupted job (FR-012): the call that started it, its tool with the arguments
        it recorded, the kind and the idempotency key included, or for a build's child its parent's recorded
        `model.build` call (`recovery.rerun_call`). Raises JobError for a job that isn't interrupted, and what
        `status` raises."""
        with self._locked():
            job, entry = self._asked(job_id)
        if job is not None:
            entry = job.entry
        if entry.status is not JobStatus.interrupted:
            raise JobError(f"job {job_id} is {entry.status.value}, not interrupted")
        return rerun_call(entry)

    def _asked(self, job_id: str) -> tuple[_Job | None, JobJournalEntry]:
        """The job of this session, or the judged row of another service's job, for an answer about it."""
        self._catch_up()
        self._reap_job(job_id)
        job = self._jobs.get(job_id)
        if job is not None:
            return job, job.entry
        entry, state = self._judged(self._row(job_id))
        # The answer is the judged entry, already in hand, so a prune of that row can't change it; the prune runs
        # in the same operation (FR-055), with the flag left set when the journal is busy.
        self._prune_after_final()
        if state is OwnerState.unverifiable:
            raise JobUnverifiable(f"job {job_id} cannot be checked from this host")
        return None, entry

    def list_jobs(self) -> list[JobHandle]:
        """The handles of every job this service started in this session (FR-001)."""
        with self._locked():
            self.reap()
            return [_handle_of(job) for job in self._jobs.values()]

    def own_row(self, job_id: str) -> JobJournalEntry:
        """The row of a job this service started in this session, reaped first, as a copy: its tool, kind, status
        and the arguments it was journaled with. Raises UnknownJob for any other id, a job of another service
        included."""
        with self._locked():
            self._catch_up()
            self._reap_job(job_id)
            job = self._jobs.get(job_id)
            if job is None:
                raise UnknownJob(f"no job {job_id!r} of this service")
            return job.entry.model_copy(deep=True)

    def result(self, job_id: str) -> Path:
        """The result file of a job that succeeded and wrote it. A file over ``RESULT_MAX_BYTES`` is refused with
        ``JobResultTooLarge`` (FR-055). Read the content with ``read_result``, which bounds the read itself."""
        result = self._delivered_result(job_id)
        if result.stat().st_size > RESULT_MAX_BYTES:
            raise _too_large(job_id)
        return result

    def read_result(self, job_id: str) -> bytes:
        """The content of the result of a job that succeeded and wrote it. The file is opened once: its size, as
        the open handle reports it, is checked against ``RESULT_MAX_BYTES`` before anything is read, and the read
        takes at most one byte more than the cap, so a file that grew or was replaced after the check is
        refused with ``JobResultTooLarge`` too (FR-055). The open doesn't block, so a path that isn't a regular
        file, such as a FIFO, is refused with ``JobNotSucceeded`` rather than waited on (FR-051)."""
        fd = os.open(self._delivered_result(job_id), os.O_RDONLY | os.O_NONBLOCK)
        try:
            info = os.fstat(fd)
            if not stat.S_ISREG(info.st_mode):
                raise JobNotSucceeded(f"job {job_id}'s result isn't a regular file")
            if info.st_size > RESULT_MAX_BYTES:
                raise _too_large(job_id)
            os.set_blocking(fd, True)
            stream = open(fd, "rb", closefd=True)
        except BaseException:
            os.close(fd)
            raise
        with stream:
            content = stream.read(RESULT_MAX_BYTES + 1)
        if len(content) > RESULT_MAX_BYTES:
            raise _too_large(job_id)
        return content

    def _delivered_result(self, job_id: str) -> Path:
        handle = self.status(job_id)
        if handle.status is not JobStatus.succeeded:
            raise JobNotSucceeded(f"job {job_id} is {handle.status.value}, not succeeded")
        if handle.result_path is None:
            raise JobNotSucceeded(f"job {job_id} succeeded without writing its result")
        return Path(handle.result_path)

    def kept_result(self, job_id: str) -> JobResult:
        """The jobs.result payload of a finished job: its handle beside the result that the service kept when it
        finalised the job, as kept (FR-049, FR-051, FR-059). The file is the fixed
        .benchhand/logs/jobs/<jobId>.result.json; the row only says whether it was kept. Nothing is finalised again.
        Raises NotFinalised for a `queued`, `running` or `interrupted` job, JobResultTooLarge for a result over
        RESULT_MAX_BYTES, kept or not, and ResultMissing for one that is gone, isn't a regular file or can't be read,
        with the call that makes it again (FR-032). A fresh service answers each from the journal alone. Raises what
        `status` raises."""
        with self._locked():
            job, entry = self._asked(job_id)
            handle = _handle_of(job) if job is not None else _handle(entry)
        if entry.status not in FINISHED_STATUSES:
            rerun = rerun_call(entry) if entry.status is JobStatus.interrupted else None
            raise NotFinalised(job_id, entry.status, rerun)
        if entry.result_path is None and entry.result_sha256 is not None:
            raise JobResultTooLarge(
                f"job {job_id}'s finalised result was over {RESULT_MAX_BYTES} bytes, so it wasn't kept"
            )
        try:
            if entry.result_path is None:
                raise _Unreadable("wasn't written when the job finished")
            kept = _kept_object(_kept_bytes(self._kept_path(job_id), job_id))
        except _Unreadable as unreadable:
            raise ResultMissing(job_id, str(unreadable), _recovery_call(entry)) from None
        # The handle names the kept file it was read from (data-model.md, JobHandle), in session and after a restart.
        return JobResult(
            job=handle.model_copy(update={"result_path": str(self._kept_path(job_id))}), result=kept
        )

    def report_progress(
        self, job_id: str, *, fraction: float | None = None, message: str | None = None
    ) -> JobHandle:
        """Hold the progress of a running job in memory, as a provider `$/progress` notification reports it; the
        row holds none. Progress that arrives after the job ended is dropped. Raises ValueError for a fraction
        outside 0..1 or a message the contract's JobProgress does not allow."""
        JobProgress(fraction=fraction, message=message)
        with self._locked():
            self._catch_up()
            self._reap_job(job_id)
            job = self._jobs.get(job_id)
            if job is None:
                entry = self._row(job_id)
                if entry.status in TERMINAL:
                    return _handle(entry)
                raise JobError(f"job {job_id} is not owned by this service")
            if job.entry.status not in TERMINAL:
                job.progress = JobProgress(
                    fraction=job.progress.fraction if fraction is None else fraction,
                    message=job.progress.message if message is None else message,
                )
            return _handle_of(job)

    # -- ending --------------------------------------------------------------------------------

    def reap(self) -> list[JobHandle]:
        """Finish every job of this service whose process ended. Returns their handles."""
        with self._locked():
            self._catch_up()
            return [handle for job_id in list(self._jobs) if (handle := self._reap_job(job_id)) is not None]

    def _reap_job(self, job_id: str) -> JobHandle | None:
        job = self._jobs.get(job_id)
        if job is None or job.work is None or not job.work.exited():
            return None
        return self._finish(job, cancelled=False)

    def _finish(self, job: _Job, *, cancelled: bool) -> JobHandle:
        """Stop the job if it still runs, reap its work, finalise it and record the final status with its result. The
        outcome is the job's state from here on, whatever becomes of its journal write (FR-008). A `terminate` that
        raises on work that still runs, or gave up waiting for it (`WaitTimedOut`), raises, and the job stays tracked
        for the next reap. On work that is over it
        can't hold the job back: the job is failed with an error that names the terminate failure. A job whose
        cancel the service accepted, `cancelled` here or at an earlier call, ends `cancelled` either way, with
        that error when the terminate raised. The work is dropped before the finaliser runs, so a job is finalised
        once. The journal is pruned after the final write (FR-055)."""
        assert job.work is not None
        # Kept before the terminate, which may raise and leave the job tracked for a later reap.
        job.cancelled = job.cancelled or cancelled
        exited = job.work.exited()
        try:
            code = job.work.terminate(self.grace_seconds)
        except WaitTimedOut:
            raise  # the work may have ended since: a later reap records how, not a status that couldn't be read
        except Exception as error:
            if not (exited or job.work.exited()):  # the terminate may have stopped the work before it raised
                raise
            job.work = None
            unread = _status_unread(job.entry, error, cancelled=job.cancelled)
            self._record(job, self._finalised(job, unread))
            self._prune_after_final()
            return _handle_of(job)
        job.work = None
        self._record(job, self._finalised(job, _ended(job.entry, code, cancelled=job.cancelled)))
        self._prune_after_final()
        return _handle_of(job)

    def _prune_after_final(self) -> None:
        """Prune the journal by `journal_retention_days` and `journal_max_rows` when a final write made it due, after
        that write and outside any write transaction, so a long session stays bounded (FR-055), and delete the
        pruned rows' files. A journal that is busy or off prunes nothing here and the prune stays due, so the next
        call tries again; only a prune that ran clears it."""
        if not self._prune_due:
            return
        try:
            pruning = self._journal.prune()
        except JournalError:
            return
        self._prune_due = False
        for job_id in pruning.pruned:
            self._delete_job_files(job_id)

    def _finalised(self, job: _Job, entry: JobJournalEntry) -> JobJournalEntry:
        """`entry`, final, with its kept result (FR-051, FR-057): the job's finaliser turns it into bytes, which are
        written to .benchhand/logs/jobs/<jobId>.result.json by atomic rename, and their sha256 goes in the row
        that records the final status. Bytes over RESULT_MAX_BYTES aren't kept: the row has their sha256 and no
        path (FR-049). A worker output over the cap isn't read: the finaliser gets no output, and a job that would
        have succeeded is failed with an error that names the cap (FR-055). A finaliser or a write that raises
        leaves the job its final status with no result, and the
        error names the exception's type only, never its text (FR-053). An `interrupted` job isn't finalised. The
        finaliser is detached from the job here, so neither it nor anything it caches outlives this call."""
        finaliser, job.finaliser = job.finaliser, None
        if finaliser is None or entry.status not in FINISHED_STATUSES:
            return entry
        try:
            output = _worker_output(job.output)
        except _OutputOverCap:
            output, entry = None, _output_over_cap(entry)
        finished = FinishedJob(
            job_id=entry.job_id,
            tool=entry.tool,
            arguments=copy.deepcopy(entry.arguments),
            status=entry.status,
            output=output,
        )
        try:
            result = finaliser.finalise(finished)
            kept = None
            if len(result) <= RESULT_MAX_BYTES:
                kept = self._kept_path(entry.job_id)
                write_atomic(kept, result)
        except Exception as error:  # noqa: BLE001 - the job keeps its final status
            return _revised(entry, error=_not_finalised(entry, error))
        return _revised(
            entry,
            result_path=None if kept is None else str(kept),
            result_sha256=hashlib.sha256(result).hexdigest(),
        )

    def cancel(self, job_id: str) -> JobHandle:
        """Stop a job: SIGTERM to its process group, the grace period, then SIGKILL. A job that
        already ended keeps its status. Raises OwnedElsewhere (`jobs.owned_elsewhere`) for a job another live
        server owns. A stale job of another
        service is cancelled by its row alone, so a journal that went off before that write took it raises
        JournalUnavailable, and a write the journal only queued raises JournalBusy; the job stays as its row holds
        it, and the queued write is written at a later call (FR-008)."""
        return self.cancel_answer(job_id)[0]

    def cancel_answer(self, job_id: str) -> tuple[JobHandle, ReRunCall | None]:
        """`cancel`, with the next action of a job that answers `interrupted` built from the same entry (FR-012). A
        job whose launch is under way is cancelled once its launch ends. A cancel of work that already settled, a
        provider request that has its answer or a thread's work past its commit point, leaves the job its own
        status: the work's `accept_cancel` decides it in one step with the work's own settling."""
        with self._locked(cancelling=job_id):
            self._catch_up()  # the start it confirms that is the one cancelled is launched as this hold ends
        with self._locked():
            job = self._jobs.get(job_id)
            if job is None:
                handle, entry = self._cancel_unowned(self._row(job_id))
                return handle, (rerun_call(entry) if entry.status is JobStatus.interrupted else None)
            self._await_launch(job_id)
            if job.work is not None:
                self._finish(job, cancelled=job.work.accept_cancel())
            return _answer(job, job.entry)

    def _cancel_unowned(self, entry: JobJournalEntry) -> tuple[JobHandle, JobJournalEntry]:
        """Cancel a job of another service, judged first: one whose owner is gone already ended with it, so it
        answers `interrupted` and is never signalled (research R6, FR-015). A row of another host, finished or not,
        is unverifiable (FR-016)."""
        entry, state = self._judged(entry)
        if state is OwnerState.unverifiable:
            raise JobUnverifiable(f"job {entry.job_id} cannot be checked from this host")
        if entry.status in TERMINAL:
            if self._journal.has_queued(entry.job_id):
                raise JournalBusy()  # the outcome is a queued write, not yet the row's; the next call prunes
            self._prune_after_final()  # after the queued check, so a flush can't drop the write it answers
            return _handle(entry), entry
        raise OwnedElsewhere(entry.job_id, entry.owner.pid)

    def close(self) -> None:
        """Stop every running job of this service, a job whose launch is under way once that launch ends. Each is
        stopped whatever its row holds, and one that fails does not spare the others. The errors are raised together afterwards; each outcome stays in memory. Then the
        queued journal writes are written and the journal's connection is closed; a later call opens it again.
        Writes the journal still can't take are raised among those errors as OutcomesUnwritten, naming their
        jobs; they stay queued, and closing again writes them (FR-008). Jobs whose write a journal that turned off
        never took are named there too; their outcome lives in memory only (FR-007)."""
        errors: list[Exception] = []
        with self._locked():
            self._unconfirmed.clear()  # never spawned; the close spawns nothing
            self._confirmed_late.clear()
            self._await_launch()  # a launch under way ends first, and its work is stopped with the others
            for job in list(self._jobs.values()):
                if job.work is None:
                    continue
                try:
                    self._finish(job, cancelled=job.work.accept_cancel())
                except Exception as error:  # noqa: BLE001 - every job gets its turn
                    errors.append(error)
            self._catch_up()
            unwritten = tuple(
                dict.fromkeys(
                    (
                        *self._journal.queued_writes,
                        *self._unwritten,
                        *sorted(self._off_outcomes),
                        *self._journal.dropped_writes,
                    )
                )
            )
            self._journal.close()
        if unwritten:
            errors.append(OutcomesUnwritten(unwritten))
        if errors:
            raise ExceptionGroup("jobs that could not be closed", errors)

    def __enter__(self) -> JobService:
        return self

    def __exit__(
        self, exc_type: type[BaseException] | None, exc: BaseException | None, tb: TracebackType | None
    ) -> None:
        self.close()
