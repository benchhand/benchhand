# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The job service's answers about one job or all of them: status, the re-run call, the list, the row and progress.

`JobService` binds each function here as its method of the same name (spec 004, FR-001, FR-011, FR-012)."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING

from benchhand_contracts.models.jobs.job_schema import (
    JobHandle,
    JobJournalEntry,
    JobProgress,
    JobStatus,
    ReRunCall,
)

from benchhand_core.jobs.changes import JOB_CHANGES
from benchhand_core.jobs.errors import JobError, JobNotSucceeded, JobUnverifiable, UnknownJob
from benchhand_core.jobs.journal import Admitted
from benchhand_core.jobs.recovery import OwnerState
from benchhand_core.jobs.recovery import rerun_call as recorded_rerun_call
from benchhand_core.jobs.specs import TERMINAL, _answer, _handle, _handle_of, _Job

if TYPE_CHECKING:
    from benchhand_core.jobs.service import JobService


@dataclass(frozen=True)
class Attempts:
    """The newest jobs of one kind and starting argument (`newest_attempts`): the committed rows of the journal,
    newest admitted first, and the ids of this service's jobs of the same kind and argument, in memory, each with
    the `seq` its committed row was admitted with, None while it has none."""

    committed: tuple[Admitted, ...]
    in_session: tuple[tuple[str, int | None], ...]


def newest_attempts(self: JobService, kind: str, argument: tuple[str, str], count: int) -> Attempts:
    """The `count` committed rows of the newest admitted jobs of `kind` whose starting call's argument `argument[0]`
    is `argument[1]` (`JobJournal.newest_committed`), read from the journal file and never from memory or the queue,
    and this service's jobs of that kind and argument. Nothing is written. Raises `JournalError` when the read fails,
    `JournalUnavailable` when the journal is off."""
    name, value = argument
    with self._locked():
        committed = self._journal.newest_committed(kind, argument, count)
        own = tuple(
            job_id
            for job_id, job in self._jobs.items()
            if job.entry.kind == kind and job.entry.arguments.get(name) == value
        )
        seqs = self._journal.admitted(own)
    return Attempts(committed, tuple((job_id, seqs.get(job_id)) for job_id in own))


def status(self: JobService, job_id: str) -> JobHandle:
    """The job's handle. A job of another service is answered from its row, judged first (FR-011): its owner
    gone, it answers `interrupted`. Raises UnknownJob for an id in neither memory nor the journal (FR-017), and
    JobUnverifiable for a job whose owner can't be checked from here: an unfinished one, or another host's,
    finished or not (FR-016)."""
    with self._locked():
        job, entry = self._asked(job_id)
        return _handle_of(job) if job is not None else _handle(entry)


def status_answer(self: JobService, job_id: str) -> tuple[JobHandle, ReRunCall | None]:
    """`status`, with the next action of an interrupted job (FR-012) built from the same judged entry, so a prune
    of that row after the judging can't turn the answer into an unknown job (#308 r3)."""
    with self._locked():
        job, entry = self._asked(job_id)
        return _answer(job, entry)


def rerun_call(self: JobService, job_id: str) -> ReRunCall:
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
    return recorded_rerun_call(entry)


def _asked(self: JobService, job_id: str) -> tuple[_Job | None, JobJournalEntry]:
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


def list_jobs(self: JobService) -> list[JobHandle]:
    """The handles of every job this service started in this session (FR-001)."""
    with self._locked():
        self.reap()
        return [_handle_of(job) for job in self._jobs.values()]


def own_row(self: JobService, job_id: str) -> JobJournalEntry:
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


def _delivered_result(self: JobService, job_id: str) -> Path:
    handle = self.status(job_id)
    if handle.status is not JobStatus.succeeded:
        raise JobNotSucceeded(f"job {job_id} is {handle.status.value}, not succeeded")
    if handle.result_path is None:
        raise JobNotSucceeded(f"job {job_id} succeeded without writing its result")
    return Path(handle.result_path)


def report_progress(
    self: JobService, job_id: str, *, fraction: float | None = None, message: str | None = None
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
            JOB_CHANGES.progressed(job_id, job.progress.fraction, job.progress.message)
        return _handle_of(job)
