# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The job service's journal side of a start: capacity, the unconfirmed start, the row writes and the catch-up.

`JobService` binds each function here as its method of the same name (spec 004, FR-003 to FR-008, FR-050)."""

from __future__ import annotations

from pathlib import Path
from typing import TYPE_CHECKING

from benchhand_contracts.models.jobs.job_schema import JobHandle, JobJournalEntry, JobStatus

from benchhand_core import telemetry
from benchhand_core.jobs.changes import JOB_CHANGES
from benchhand_core.jobs.errors import LaunchFailed, RecordError, TooManyRunning, UnknownJob
from benchhand_core.jobs.journal import (
    JournalBusy,
    JournalError,
    JournalOffReason,
    JournalUnavailable,
    JournalWrite,
    StartTransaction,
    StartUndetermined,
    UnverifiableEntry,
    confirms_start,
)
from benchhand_core.jobs.keys import (
    IDEMPOTENCY_KEY_FIELD,
    JournalUnavailableRefusal,
    KeyConflict,
    KeyOutcome,
    key_outcome,
)
from benchhand_core.jobs.paths import JOBS_DATABASE
from benchhand_core.jobs.specs import (
    JOB_ID_LENGTH,
    TERMINAL,
    JobStart,
    _call_of,
    _handle_of,
    _Job,
    _retry_call,
    _UnconfirmedStart,
)
from benchhand_core.jobs.work import JobWork, WorkLauncher
from benchhand_core.project.ulid import new_ulid

if TYPE_CHECKING:
    from benchhand_core.jobs.service import JobService


def _reap_before_start(self: JobService, start: JobStart) -> None:
    """Reap the jobs that ended but weren't reaped yet: at the running-job limit, so they don't count, and before a
    keyed start, so the claim it reads is an ended job's final row, never the `running` that no poll replaced: a
    key whose job failed starts fresh, below the limit too (PR #1158 delta review, P2). It runs before the start
    transaction, which a reap's own journal write must not overlap."""
    if (
        start.arguments.get(IDEMPOTENCY_KEY_FIELD) is not None
        or len(self._running()) >= self._max_running_jobs
    ):
        self.reap()


def _check_capacity(self: JobService) -> None:
    """Refuse a start that would create a job while `max_running_jobs` jobs of this service run (FR-055). It
    looks at memory only, so it holds with the journal off or busy, and it writes nothing. Raises TooManyRunning."""
    running = self._running()
    if len(running) >= self._max_running_jobs:
        raise TooManyRunning(self._max_running_jobs, running[-1])


def _running(self: JobService) -> list[str]:
    """The ids of this service's jobs that haven't ended, oldest first."""
    return [job_id for job_id, job in self._jobs.items() if job.entry.status not in TERMINAL]


def _unconfirmed_start_of(self: JobService, start: JobStart) -> str | None:
    """The job id of this session's unconfirmed or late-confirmed start of the same call, matched on the
    identity each start captured when it was recorded (`_call_of`)."""
    held = {job_id: unconfirmed.call for job_id, unconfirmed in self._unconfirmed.items()}
    held.update(self._confirmed_late)
    if not held:
        return None
    call = _call_of(start)
    return next((job_id for job_id, held_call in held.items() if held_call == call), None)


def _retried(self: JobService, job_id: str, start: JobStart) -> JobHandle | None:
    """A retry's answer once `_catch_up` resolved the unconfirmed start `job_id`: its handle when it was
    spawned, by this call's `_catch_up` or an earlier call's, None when it was dropped, so the retry starts
    fresh. One still unresolved raises StartUndetermined again."""
    if job_id in self._unconfirmed:
        raise StartUndetermined(_retry_call(start))
    self._confirmed_late.pop(job_id, None)
    self._await_launch(job_id)  # another call may be launching it
    job = self._jobs.get(job_id)
    return None if job is None else _handle_of(job)


def _new_job_id(self: JobService) -> str:
    while True:
        job_id = new_ulid()
        assert len(job_id) == JOB_ID_LENGTH
        if job_id not in self._jobs:
            return job_id


def _kept_path(self: JobService, job_id: str) -> Path:
    """Where the job's kept result is written: .benchhand/logs/jobs/<jobId>.result.json (FR-051)."""
    return self._job_logs / f"{job_id}.result.json"


def _journal_unavailable(
    self: JobService, start: JobStart, key: str | None, reason: JournalOffReason
) -> JournalUnavailableRefusal:
    """The refusal of a keyed start while the journal is off (FR-025), with the status of this session's latest
    running job started with the key, when it holds one. An unkeyed ordered start (`key` None) holds none."""
    held = [
        job_id
        for job_id, job in self._jobs.items()
        if key is not None and job.entry.idempotency_key == key and job.entry.status is JobStatus.running
    ]
    return JournalUnavailableRefusal(
        start.tool,
        start.arguments,
        database=self.project_root / JOBS_DATABASE,
        reason=reason,
        held_job_id=held[-1] if held else None,
    )


def _launch(self: JobService, job: _Job, launcher: WorkLauncher, cwd: Path) -> None:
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


def _record(self: JobService, job: _Job, entry: JobJournalEntry) -> None:
    """Make `entry` the job's state, then journal it. A write the journal can't take now waits in its queue, or,
    with that queue full, here; the next call writes it again (FR-008). A write the journal, turned off, never
    takes is remembered for `close` to name (FR-007). A queued, running or ended job is marked so in ``JOB_CHANGES``, for
    a ``jobs.status`` that waits on it (bead bhn-etzaf). The step into a final state, a failed launch's too, is
    counted in ``jobs.ended`` by kind and status (:func:`~benchhand_core.telemetry.job_ended`); a later revision of
    a final row isn't."""
    ends = entry.status in TERMINAL and job.entry.status not in TERMINAL
    job.entry = entry
    if entry.status in (JobStatus.queued, JobStatus.running):
        JOB_CHANGES.started(entry.job_id, entry.status.value)
    elif entry.status in TERMINAL:
        JOB_CHANGES.ended(entry.job_id)
    if ends:  # counted once, at the step into a final state, however the job got there
        telemetry.job_ended(entry.kind, entry.status.value)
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


def _write(self: JobService, entry: JobJournalEntry) -> JournalWrite:
    """`JobJournal.write`, every write of a row outside a start transaction. A final row that the journal wrote
    or queued makes a prune due (FR-055)."""
    written = self._journal.write(entry)
    if entry.status in TERMINAL and written is not JournalWrite.unavailable:
        self._prune_due = True
    return written


def _catch_up(self: JobService) -> None:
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


def _resolve_unconfirmed(self: JobService) -> None:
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


def _spawn_confirmed(self: JobService, unconfirmed: _UnconfirmedStart) -> None:
    """Reserve the launch of a start that a later reread confirmed: the hold of the lock it was confirmed under
    launches it once it lets go (`_locked`). A failed launch leaves the row and the job `failed` with
    `jobs.launch_failed`, which its handle answers; the call that resolved it is about another job."""
    job = unconfirmed.job
    job.journaled = True
    self._jobs[job.entry.job_id] = job
    self._launching.add(job.entry.job_id)
    self._reserved.append(unconfirmed)


def _row(self: JobService, job_id: str) -> JobJournalEntry:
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


def _claim_holder(transaction: StartTransaction, entry: JobJournalEntry) -> JobJournalEntry | None:
    """The row that holds the claim of `entry`'s key, None for a start without a key or a key nobody holds.
    Raises RecordError for a holder that fails a row rule, and KeyConflict for the claim of another request."""
    key = entry.idempotency_key
    holder = None if key is None else transaction.claim_holder(key)
    if isinstance(holder, UnverifiableEntry):
        raise RecordError(f"the journal row that holds the key's claim fails the rule {holder.rule.value}")
    if holder is not None and key_outcome(holder, entry) is KeyOutcome.conflict:
        raise KeyConflict(holder)
    return holder


def start(self: JobService, start: JobStart) -> JobHandle:
    """Start a job in its own process group and journal it (FR-050). One start transaction reads the key's claim
    and inserts the row as `queued`, moving the claim off an old row of the same request that ended `failed`,
    `cancelled` or `interrupted` (FR-028). It commits, and a reread confirms the row before the worker is
    spawned. A keyed start whose claim a `queued`, `running` or `succeeded` row of the same request holds
    replays that job's handle and spawns nothing; one whose claim another request holds, another tool or inputs
    digest, raises KeyConflict (`jobs.key_conflict`), and a claim row that fails a read rule raises RecordError;
    neither leaves a row (keys.py). A keyed start whose journal is off raises JournalUnavailableRefusal
    (`jobs.journal_unavailable`, FR-025), and one whose journal is busy raises JournalBusy; neither spawns
    anything. A busy journal raises JournalBusy for an unkeyed start too, and spawns nothing: a job without its
    row would lose its record at a restart. An unkeyed one whose journal is off runs from memory (FR-007), unless
    it is a `model.build` of a version: an off journal raises JournalUnavailableRefusal, since no reader could
    see its admission (bhn-0yt90). A start while `max_running_jobs` jobs run raises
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
