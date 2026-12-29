# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The job service: long jobs as private process groups, with live state in memory and one journal row each.

A job is a command started under a supervisor (supervisor.py) that runs it in a process group of its own and kills
the whole group when the command ends or the service process does. Each job of the session is held in memory, and
every answer about it comes from there (spec 004 FR-001). Its journal row in the `jobs` table of
`.benchhand/jobs.sqlite` (journal.py, database.py) is committed as `queued` before the worker is spawned, then written `running`
and then final (FR-003 to FR-005, FR-050). A journal that is off or busy at a start leaves that job in memory only
(FR-007), but a `model.build` of a version is refused then, since every reader orders builds by its admission. A write the journal can't take waits for the next call, and the answer keeps the real outcome (FR-008).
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
import os
import socket
import stat
import threading
from collections.abc import Callable
from contextlib import suppress
from datetime import UTC, datetime
from functools import partial
from pathlib import Path
from types import TracebackType
from typing import Any, NoReturn

from benchhand_contracts.models.jobs.job_schema import (
    JobHandle,
    JobJournalEntry,
    JobSettings,
    JobStatus,
    OwnToolJobKind,
    ProcessIdentity,
)
from benchhand_contracts.models.jobs.tools_schema import JobResult

from benchhand_core.jobs import service_journal, service_lifecycle, service_reads
from benchhand_core.jobs.database import JobsDatabaseFile, LockHold
from benchhand_core.jobs.errors import (
    LAUNCH_FAILED,
    JobNotSucceeded,
    JobResultTooLarge,
    LaunchFailed,
    LogFolderRefused,
    NotFinalised,
    ResultMissing,
)
from benchhand_core.jobs.finalise import FINISHED_STATUSES, FinishedJob
from benchhand_core.jobs.identity import Unsupported, process_identity, require_posix
from benchhand_core.jobs.journal import (
    JobJournal,
    JournalBusy,
    JournalOffReason,
    JournalUnavailable,
    JournalWrite,
    Ordered,
    RowRefused,
    RowRule,
    StartTransaction,
    StartUndetermined,
    same_request,
)
from benchhand_core.jobs.kept_output import (  # noqa: F401 - re-exported after the split
    _kept_object,
    _OutputOverCap,
    _Unreadable,
)
from benchhand_core.jobs.keys import IDEMPOTENCY_KEY_FIELD, KeyOutcome, key_outcome
from benchhand_core.jobs.limits import DEFAULT_LOG_MAX_BYTES, DEFAULT_MAX_RUNNING_JOBS, RESULT_MAX_BYTES
from benchhand_core.jobs.log_folder import (
    check_log_folder,
    open_log_folder,
    project_identity,
    write_log_file,
)
from benchhand_core.jobs.paths import job_logs
from benchhand_core.jobs.process import DEFAULT_GRACE_SECONDS, CommandLauncher
from benchhand_core.jobs.recovery import (
    INTERRUPTS,
    OwnerState,
    interrupted,
    judge_owner,
    of_another_host,
    rerun_call,
)
from benchhand_core.jobs.service_journal import _claim_holder
from benchhand_core.jobs.specs import (  # noqa: F401 - re-exported after the split
    ERROR_MAX_CHARS,
    JOB_ID_LENGTH,
    OWN_TOOL_KINDS,
    TERMINAL,
    JobSpec,
    JobStart,
    LegacyRunFolder,
    StartReport,
    WorkSpec,
    _answer,
    _call_of,
    _check_job_file_paths,
    _check_spec,
    _handle,
    _handle_of,
    _Job,
    _not_finalised,
    _recovery_call,
    _retry_call,
    _revised,
    _StartCall,
    _unchanged,
    _UnconfirmedStart,
    _with_process,
)
from benchhand_core.jobs.work import BoundedLog, JobWork, WaitTimedOut, WorkLaunch, WorkLauncher
from benchhand_core.middleware.digest import arguments_digest
from benchhand_core.storage.atomic import write_atomic

ORDERED_ATTEMPTS: Ordered = ((OwnToolJobKind.model_build.value, "version"),)
"""The attempts whose order the journal's prune keeps (journal.py, `Ordered`): a `model.build` of one version, whose
newest admitted attempt is that version's build fact (M3.8, tools/build_facts.py)."""


def _launcher_of(spec: JobSpec | WorkSpec) -> WorkLauncher:
    return spec.launcher if isinstance(spec, WorkSpec) else CommandLauncher(spec.argv, spec.env)


def _ordered(entry: JobJournalEntry) -> bool:
    """Whether `entry` is an attempt whose order the journal keeps (`ORDERED_ATTEMPTS`): its kind's, with the
    argument it is ordered by."""
    return any(entry.kind == kind and name in entry.arguments for kind, name in ORDERED_ATTEMPTS)


def _now() -> str:
    """The current time as a UtcTimestamp: whole seconds and Z."""
    return datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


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


def _too_large(job_id: str) -> JobResultTooLarge:
    return JobResultTooLarge(f"job {job_id}'s result is over {RESULT_MAX_BYTES} bytes, so it isn't read")


_LOG_FLAGS = os.O_WRONLY | os.O_APPEND | os.O_CREAT | os.O_NOFOLLOW | os.O_CLOEXEC
"""How a job's log is opened in the job logs folder: appended to, made when missing, and never through a link."""


def _worker_output(path: Path | str, dir_fd: int | None = None) -> bytes | None:
    """The bytes the worker wrote to its output file, as written, or None when there is no regular file there or it
    can't be read. The open doesn't block, so a FIFO isn't waited on. Raises _OutputOverCap for a file over
    RESULT_MAX_BYTES, by the size the open handle reports, before any of it is read; the read is bounded too, for a
    file that grows (FR-055). With `dir_fd`, `path` is a name in that open folder, and a link at it isn't followed."""
    flags = os.O_RDONLY | os.O_NONBLOCK | (os.O_NOFOLLOW if dir_fd is not None else 0)
    try:
        with open(os.open(path, flags, dir_fd=dir_fd), "rb") as stream:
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


def _output_over_cap(entry: JobJournalEntry) -> JobJournalEntry:
    """`entry` once its worker's output was over the result cap (FR-055): a job that would have succeeded ends
    `failed`, and the error names the cap, after the job's own error if there is one."""
    note = f"the job's output was over the fixed {RESULT_MAX_BYTES}-byte result cap, so it wasn't read"
    if entry.status is JobStatus.succeeded:
        return _revised(entry, status=JobStatus.failed, error=note)
    described = note if entry.error is None else f"{entry.error}; {note}"
    return _revised(entry, error=described[:ERROR_MAX_CHARS])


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


class JobService:
    # A method bound as `name = module.name` is defined in service_lifecycle, service_journal or service_reads
    # with `self` typed JobService: the class keeps every method under its name, so callers and patches see one
    # class.

    def __init__(  # noqa: PLR0913 - the project and the service's five keyword-only settings, each named
        self,
        project_root: Path,
        *,
        grace_seconds: float = DEFAULT_GRACE_SECONDS,
        log_max_bytes: int = DEFAULT_LOG_MAX_BYTES,
        max_running_jobs: int = DEFAULT_MAX_RUNNING_JOBS,
        project_lock: LockHold | None = None,
        journal_settings: JobSettings | None = None,
    ) -> None:
        """`journal_settings` is the journal's four limits, `jobs.writer_hold_ms`, `jobs.writer_wait_ms`,
        `jobs.journal_max_rows` and `jobs.journal_retention_days`: the registry's defaults when None.
        `log_max_bytes` is `jobs.log_max_bytes` (FR-055): a job's log holds at most that many bytes of the
        worker's output, as written, then one fixed line. The supervisor stops writing at the bound while the
        job runs on. `max_running_jobs` is `jobs.max_running_jobs`: a start while that many jobs run raises
        TooManyRunning. `project_lock` takes the project lock, the store lock of `storage.lock`, for the two steps
        that move files: a damaged journal moved aside and a stale job directory removed (design-v8.7 §13 `jobs/`,
        INV-11); no journal write takes it. With none, neither step runs. Raises ValueError, before any I/O, unless each is an int of at least 1 (the contract's
        minimum)."""
        for name, value in (("log_max_bytes", log_max_bytes), ("max_running_jobs", max_running_jobs)):
            if type(value) is not int or value < 1:
                raise ValueError(f"{name} must be an int of at least 1, not {value!r}")
        require_posix()
        self.project_root = Path(project_root).resolve()
        self.grace_seconds = grace_seconds
        self._log_max_bytes = log_max_bytes
        self._max_running_jobs = max_running_jobs
        self._project_lock = project_lock
        self._job_logs = job_logs(self.project_root)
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
        database = JobsDatabaseFile(self.project_root, project_lock=project_lock)
        self._journal = (
            JobJournal(database, ordered=ORDERED_ATTEMPTS)
            if journal_settings is None
            else JobJournal(database, settings=journal_settings, ordered=ORDERED_ATTEMPTS)
        )
        self.start_report = self._open()

    _locked = service_lifecycle._locked
    _launch_quietly = service_lifecycle._launch_quietly
    _dispatch = service_lifecycle._dispatch
    _await_launch = service_lifecycle._await_launch
    _open = service_lifecycle._open
    take_findings = service_lifecycle.take_findings

    @property
    def journal_off_reason(self) -> JournalOffReason | None:
        """Why the journal is off for the session now, None while it is available (FR-007)."""
        return self._journal.off_reason

    _judge_unfinished = service_lifecycle._judge_unfinished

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

    _delete_job_files = service_lifecycle._delete_job_files

    # -- starting ------------------------------------------------------------------------------

    start = service_journal.start

    def start_or_replay(self, start: JobStart) -> tuple[JobHandle, bool]:
        """`start`'s handle, and whether it is of a job an earlier call started: the replay of a keyed start, or the
        job of an earlier unconfirmed start of the same call (data-model.md, StartOutcome). A launch that fails
        raises LaunchFailed (`jobs.launch_failed`) with what the launch raised, and so does a retry whose earlier
        unconfirmed start's job failed to launch (FR-050). Raises what `start` raises otherwise."""
        spec = start.spec
        _check_spec(spec, self._job_logs)
        identity = project_identity(self.project_root)  # held to the job's last write
        check_log_folder(self.project_root, identity)  # a link there is refused before any row is written
        cwd = Path(spec.cwd) if spec.cwd is not None else self.project_root
        with self._locked():
            retry_of = self._unconfirmed_start_of(start)
            self._catch_up()  # a start it confirms is launched as this hold ends, before the retry's answer
        with self._locked():
            if retry_of is not None and (retried := self._retried(retry_of, start)) is not None:
                if retried.status is JobStatus.failed and retried.error == LAUNCH_FAILED:
                    raise LaunchFailed(retried, None)
                return retried, True
            self._reap_before_start(start)
            job = self._queue(start, identity)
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

    _reap_before_start = service_journal._reap_before_start
    _check_capacity = service_journal._check_capacity
    _running = service_journal._running
    _unconfirmed_start_of = service_journal._unconfirmed_start_of
    _retried = service_journal._retried
    _new_job_id = service_journal._new_job_id

    def _queue(self, start: JobStart, identity: tuple[int, int]) -> _Job:
        job_id = self._new_job_id()
        logs = self._job_logs
        spec = start.spec
        # The default output isn't resolved: the folder it is in is opened with no link followed, and a link there
        # is refused, so it must not be followed here.
        output = (
            Path(spec.result_path).resolve()
            if spec.result_path is not None
            else logs / f"{job_id}.output.json"
        )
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
        return _Job(entry, output, journaled=False, finaliser=start.finaliser, identity=identity)

    _kept_path = service_journal._kept_path

    def _commit_queued(self, job: _Job, start: JobStart, cwd: Path) -> JobHandle | None:
        """Commit the `queued` row and read it back (FR-050 steps 1 and 2), then mark the job journaled. Returns the
        replayed handle of a keyed start, which commits nothing. A journal that is off leaves an unkeyed job in memory
        only (FR-007), and so does a busy one; a keyed start raises JournalUnavailableRefusal or JournalBusy, since
        without its claim another start of the key could spawn too (FR-025). An ordered start (`_ordered`) raises
        JournalBusy too: its admission is what every service's reader orders its attempts by, so one that no reader
        sees would leave another service crediting an older attempt while it runs, so it raises
        JournalUnavailableRefusal for an off journal too (M3.8, bhn-0yt90). A commit or a
        reread that fails keeps the start as unconfirmed and raises StartUndetermined."""
        entry = job.entry
        try:
            gone = self._gone_holder(entry)
            with self._journal.start() as transaction:
                replayed = self._claim(transaction, entry, gone)
            if replayed is None:
                self._journal.confirm_queued(entry.job_id, self._owner)
        except JournalUnavailable as off:
            if entry.idempotency_key is not None or _ordered(entry):
                raise self._journal_unavailable(start, entry.idempotency_key, off.reason) from None
            return None
        except JournalBusy:
            if entry.idempotency_key is not None or _ordered(entry):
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

    _journal_unavailable = service_journal._journal_unavailable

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
        holder = _claim_holder(transaction, entry)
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

    _launch = service_journal._launch

    def _run_launcher(self, job: _Job, launcher: WorkLauncher, cwd: Path, launched: list[JobWork]) -> None:
        """Call the launcher, without the lock. The work it returns is put in `launched` at once, so a log whose
        close raises still leaves it to be stopped."""
        entry = job.entry
        folder = open_log_folder(self.project_root, job.identity)
        assert folder is not None  # a missing folder was made
        try:
            if self._in_logs(job):
                self._clear_output(job, folder)
            else:
                self._clear_chosen_output(job.output)
            with open(os.open(f"{entry.job_id}.log", _LOG_FLAGS, 0o644, dir_fd=folder), "ab") as log:
                launch = WorkLaunch(
                    job_id=entry.job_id,
                    cwd=cwd,
                    output=job.output,
                    log=BoundedLog(log, self._log_max_bytes),
                    grace_seconds=self.grace_seconds,
                    write_output=self._output_writer(job),
                )
                launched.append(launcher(launch))
        finally:
            os.close(folder)

    def _in_logs(self, job: _Job) -> bool:
        """Whether the job's output is the default one, a file of the job logs folder (a chosen path is never
        inside it: `_check_spec`)."""
        return job.output.parent == self._job_logs

    @staticmethod
    def _clear_output(job: _Job, folder: int) -> None:
        """Delete the default output a reused job id might leave, through the open job logs folder. A folder there is
        no result, and stays (see _worker_output)."""
        with suppress(FileNotFoundError, IsADirectoryError, PermissionError):
            os.unlink(job.output.name, dir_fd=folder)

    @staticmethod
    def _clear_chosen_output(output: Path) -> None:
        if not output.is_dir():  # a folder there is no result, and stays (see _worker_output)
            with suppress(FileNotFoundError):
                output.unlink()

    def _output_writer(self, job: _Job) -> Callable[[bytes], None]:
        """How the job's in-process work writes its output: into the job logs folder as opened and held to the project
        at the write, when the output is the default one, and by its path when the caller chose it."""
        output = job.output
        if not self._in_logs(job):
            return partial(write_atomic, output)
        return partial(write_log_file, self.project_root, job.identity, output.name)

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

    _record = service_journal._record
    _write = service_journal._write
    _catch_up = service_journal._catch_up
    _resolve_unconfirmed = service_journal._resolve_unconfirmed
    _spawn_confirmed = service_journal._spawn_confirmed
    _row = service_journal._row

    # -- asking --------------------------------------------------------------------------------

    status = service_reads.status
    status_answer = service_reads.status_answer
    rerun_call = service_reads.rerun_call
    _asked = service_reads._asked
    list_jobs = service_reads.list_jobs
    own_row = service_reads.own_row
    newest_attempts = service_reads.newest_attempts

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

    _delivered_result = service_reads._delivered_result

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
        kept = self.kept_of(entry)
        # The handle names the kept file it was read from (data-model.md, JobHandle), in session and after a restart.
        return JobResult(
            job=handle.model_copy(update={"result_path": str(self._kept_path(job_id))}), result=kept
        )

    def kept_of(self, entry: JobJournalEntry) -> dict[str, Any]:
        """The result the service kept for the job whose entry is ``entry``, judged by that entry alone, as
        ``kept_result`` reads it: ``entry`` may be a committed row read from the journal, so nothing in memory
        stands in for it. Raises what ``kept_result`` raises for a job that isn't finished or whose kept result is
        over the cap or can't be read."""
        job_id = entry.job_id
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
            return _kept_object(_kept_bytes(self._kept_path(job_id), job_id))
        except _Unreadable as unreadable:
            raise ResultMissing(job_id, str(unreadable), _recovery_call(entry)) from None

    report_progress = service_reads.report_progress

    # -- ending --------------------------------------------------------------------------------

    reap = service_lifecycle.reap
    _reap_job = service_lifecycle._reap_job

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

    _prune_after_final = service_lifecycle._prune_after_final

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
            output = self._output_read(job)
        except _OutputOverCap:
            output, entry = None, _output_over_cap(entry)
        except (
            LogFolderRefused
        ) as refused:  # the folder or the project isn't the job's: nothing is read or kept
            return _revised(entry, error=_not_finalised(entry, refused))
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
                write_log_file(self.project_root, job.identity, kept.name, result)
        except Exception as error:  # noqa: BLE001 - the job keeps its final status
            return _revised(entry, error=_not_finalised(entry, error))
        return _revised(
            entry,
            result_path=None if kept is None else str(kept),
            result_sha256=hashlib.sha256(result).hexdigest(),
        )

    def _output_read(self, job: _Job) -> bytes | None:
        """The bytes the job's worker wrote to its output file. The default output is read through the job logs
        folder as opened now with no link followed and held to the project the job started in, which raises
        `LogFolderRefused` when it isn't; a chosen path is read by its path."""
        if not self._in_logs(job):
            return _worker_output(job.output)
        folder = open_log_folder(self.project_root, job.identity, create=False)
        if folder is None:
            return None
        try:
            return _worker_output(job.output.name, folder)
        finally:
            os.close(folder)

    cancel = service_lifecycle.cancel
    cancel_answer = service_lifecycle.cancel_answer
    _cancel_unowned = service_lifecycle._cancel_unowned
    close = service_lifecycle.close

    def __enter__(self) -> JobService:
        return self

    def __exit__(
        self, exc_type: type[BaseException] | None, exc: BaseException | None, tb: TracebackType | None
    ) -> None:
        self.close()
