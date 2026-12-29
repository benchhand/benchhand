# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The job service's open, hold, reap, cancel and close: the lock every call takes and the end of each job.

`JobService` binds each function here as its method of the same name (spec 004, FR-001, FR-005, FR-018)."""

from __future__ import annotations

import os
import stat
import threading
from collections.abc import Iterator
from contextlib import contextmanager, suppress
from typing import TYPE_CHECKING

from benchhand_contracts import Finding
from benchhand_contracts.models.jobs.job_schema import JobHandle, JobJournalEntry, JobStatus, ReRunCall

from benchhand_core.jobs.errors import JobUnverifiable, OwnedElsewhere, UnknownJob
from benchhand_core.jobs.journal import JournalBusy, JournalError, OutcomesUnwritten, UnverifiableEntry
from benchhand_core.jobs.paths import JOB_LOGS, LEGACY_RUNS
from benchhand_core.jobs.recovery import OwnerState, rerun_call
from benchhand_core.jobs.specs import (
    TERMINAL,
    LegacyRunFolder,
    StartReport,
    _answer,
    _handle,
    _UnconfirmedStart,
)
from benchhand_core.jobs.staging import remove_stale_staging
from benchhand_core.storage.inside import open_folder_below

if TYPE_CHECKING:
    from benchhand_core.jobs.service import JobService


@contextmanager
def _locked(self: JobService, *, cancelling: str | None = None) -> Iterator[None]:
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


def _launch_quietly(self: JobService, unconfirmed: _UnconfirmedStart) -> None:
    with suppress(Exception):  # _launch recorded the launch failure
        self._launch(unconfirmed.job, unconfirmed.launcher, unconfirmed.cwd)


def _dispatch(self: JobService, unconfirmed: _UnconfirmedStart) -> None:
    """Launch a reserved start on a thread of its own. It stays in `_launching` until the launch ends, so a
    close waits for it as for any launch."""
    try:
        threading.Thread(
            target=self._launch_quietly, args=(unconfirmed,), name="job-launch", daemon=True
        ).start()
    except RuntimeError:  # no thread to be had: launched here, then
        self._launch_quietly(unconfirmed)


def _await_launch(self: JobService, job_id: str | None = None) -> None:
    """Wait, the lock let go meanwhile, until the launch of `job_id`, or of every job when it is None, has
    ended. Bounded by the launchers' own bounds, a provider's `initialize` timer among them. The caller holds
    the lock and has reserved no launch under it, which only its own letting go would run."""
    self._launch_ended.wait_for(
        lambda: not self._launching if job_id is None else job_id not in self._launching
    )


def _open(self: JobService) -> StartReport:
    # Stale job directories are judged by their owner.json, under the project lock only when one is stale
    # (design-v8.7 §9, INV-11). The unfinished rows are judged before the pruning, so the rows written
    # `interrupted` count under the row cap (FR-055).
    unjudged_staging = remove_stale_staging(self.project_root, self._project_lock)
    with self._locked():
        judged_interrupted, unverifiable = self._judge_unfinished()
        pruning = self._journal.open()
        if not pruning.skipped:
            self._prune_due = False
    for job_id in pruning.pruned:
        self._delete_job_files(job_id)
    runs = self.project_root / LEGACY_RUNS
    return StartReport(
        journal_off_reason=self._journal.off_reason,
        pruned=pruning.pruned,
        interrupted=judged_interrupted,
        unverifiable=unverifiable,
        unjudged_staging=unjudged_staging,
        legacy_run_folder=LegacyRunFolder(runs) if runs.exists() else None,
        findings=self._journal.take_findings(),
    )


def take_findings(self: JobService) -> tuple[Finding, ...]:
    """The findings recorded since the last take, which the take clears: a reconnect after a busy start that
    resets the state file reports `jobs.journal_reset` here, not in `start_report`, which holds the start's."""
    with self._locked():
        return self._journal.take_findings()


def _judge_unfinished(self: JobService) -> tuple[tuple[str, ...], tuple[str, ...]]:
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


def _delete_job_files(self: JobService, job_id: str) -> None:
    """Delete the files the service writes for a pruned row, by its job id (a valid JobId) under
    .benchhand/logs/jobs/: its log, its default output and its kept result (FR-009, FR-055). A result path the
    caller chose is the caller's and stays. A link there is skipped, not deleted. A file that is gone, or can't be
    deleted, is left, and never fails the prune. The folder is opened with no link followed: a link at it, or at a
    folder on the way, leaves every file where it is."""
    try:
        folder = open_folder_below(self.project_root, JOB_LOGS.split("/"))
    except OSError:  # a linked or unreadable folder: nothing is deleted through it
        return
    if folder is None:
        return
    try:
        for name in (f"{job_id}.log", f"{job_id}.output.json", f"{job_id}.result.json"):
            with suppress(OSError):
                if not stat.S_ISLNK(os.stat(name, dir_fd=folder, follow_symlinks=False).st_mode):
                    os.unlink(name, dir_fd=folder)
    finally:
        os.close(folder)


def reap(self: JobService) -> list[JobHandle]:
    """Finish every job of this service whose process ended. Returns their handles."""
    with self._locked():
        self._catch_up()
        return [handle for job_id in list(self._jobs) if (handle := self._reap_job(job_id)) is not None]


def _reap_job(self: JobService, job_id: str) -> JobHandle | None:
    job = self._jobs.get(job_id)
    if job is None or job.work is None or not job.work.exited():
        return None
    return self._finish(job, cancelled=False)


def _prune_after_final(self: JobService) -> None:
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


def cancel(self: JobService, job_id: str) -> JobHandle:
    """Stop a job: SIGTERM to its process group, the grace period, then SIGKILL. A job that
    already ended keeps its status. Raises OwnedElsewhere (`jobs.owned_elsewhere`) for a job another live
    server owns. A stale job of another
    service is cancelled by its row alone, so a journal that went off before that write took it raises
    JournalUnavailable, and a write the journal only queued raises JournalBusy; the job stays as its row holds
    it, and the queued write is written at a later call (FR-008)."""
    return self.cancel_answer(job_id)[0]


def cancel_answer(self: JobService, job_id: str) -> tuple[JobHandle, ReRunCall | None]:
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


def _cancel_unowned(self: JobService, entry: JobJournalEntry) -> tuple[JobHandle, JobJournalEntry]:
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


def close(self: JobService) -> None:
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
