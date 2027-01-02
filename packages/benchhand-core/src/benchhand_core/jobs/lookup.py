# SPDX-FileCopyrightText: 2027 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""A read of one job's status or kept result from the project's journal that changes nothing (beads bhn-b6npy,
bhn-ttpum).

``benchhand jobs timing`` reads a finished job, and ``benchhand jobs watch`` follows one, through
:class:`JournalLookup`, never through a
:class:`~benchhand_core.jobs.service.JobService`: opening a service runs its start's maintenance, which prunes the
journal past its retention and deletes the pruned jobs' logs and kept results, judges unfinished rows and may move a
damaged file aside. A lookup of an old job would then delete the very result it was asked for.

The lookup opens ``.benchhand/jobs.sqlite`` read-only (SQLite's ``mode=ro``), under the open gate shared as every
opener takes it, after the same containment checks: ``.benchhand`` a folder and each database name absent or a regular
file, never a link. It creates no file, settles no table, makes no handoff, prunes nothing and writes no row. It reads
one row, by its job id, with its entry bounded at ``ENTRY_MAX_BYTES`` inside SQLite, then the kept result, bounded at
``RESULT_MAX_BYTES``, as the service reads it.

A project with no journal file holds no job, so every id is unknown. A journal that can't be read, damaged, unsafe or
mid-reset, is ``JournalUnavailable`` or ``JournalBusy``, never an unknown job. A status answer judges an unfinished
row's owner as a service judges it (FR-011), in memory only: a job whose owner and process are gone answers
``interrupted``, with the call that started it next (FR-012), and its row stays as written for the next service to
judge and finalise, and its result is refused with that call, as a service refuses it. The row is read again once its
owner is judged gone, so a terminal status the owner committed just before it exited stands. ``benchhand jobs
timing`` and ``benchhand jobs watch`` both read through this judgement, so neither calls a job whose owner died
running. A row of another host, or an owner that can't be
checked from here, is unverifiable, as the service answers it (FR-016)."""

from __future__ import annotations

import fcntl
import os
import sqlite3
import stat
from pathlib import Path
from urllib.parse import quote

from benchhand_contracts.models.jobs.job_schema import JobHandle, JobJournalEntry, ReRunCall
from benchhand_contracts.models.jobs.tools_schema import JobResult

from benchhand_core.jobs.database import _gate, _present
from benchhand_core.jobs.errors import JobUnverifiable, UnknownJob
from benchhand_core.jobs.journal import (
    DAMAGED_CODES,
    JournalBusy,
    JournalOffReason,
    JournalUnavailable,
    UnverifiableEntry,
    _is_job_id,
    _row,
    _verified,
    failure_of,
    primary_code,
)
from benchhand_core.jobs.paths import DATABASE_NAME, RESET_NAME, STATE_FOLDER, job_logs
from benchhand_core.jobs.recovery import INTERRUPTS, OwnerState, interrupted, judge_owner, of_another_host
from benchhand_core.jobs.service import _now, kept_of_entry
from benchhand_core.jobs.specs import TERMINAL, _answer, _handle
from benchhand_core.jobs.timing import job_timing

__all__ = ["LOOKUP_WAIT_S", "JournalLookup"]

LOOKUP_WAIT_S = 5.0
"""How long the lookup waits for the open gate and for SQLite's locks, then the journal is busy."""


class JournalLookup:
    """The statuses and kept results of the project at ``project_root``, read from its journal without changing it.
    It answers ``status_answer`` and ``kept_result`` as ``JobService`` does, so the ``jobs.status`` and ``jobs.result``
    operations run on it unchanged."""

    def __init__(self, project_root: Path) -> None:
        self.project_root = Path(os.path.abspath(project_root))

    @property
    def journal_off_reason(self) -> JournalOffReason | None:
        """Always None: a journal the lookup can't read raises, so an unknown job is one no readable journal holds."""
        return None

    def kept_result(self, job_id: str) -> JobResult:
        """The handle of ``job_id`` beside its kept result and its timing, its owner judged as ``status_answer``
        judges it. Raises UnknownJob for an id no row holds,
        JobUnverifiable for a row that fails a read rule or was written on another host, what ``kept_of_entry`` raises
        for a job with no result to serve, and JournalUnavailable or JournalBusy for a journal that can't be read."""
        found = self._judged(job_id)
        kept_path = job_logs(self.project_root) / f"{job_id}.result.json"
        kept = kept_of_entry(found, kept_path)
        named = _handle(found).model_copy(update={"result_path": str(kept_path)})
        return JobResult(job=named, result=kept, timing=job_timing(named, kept))

    def status_answer(self, job_id: str) -> tuple[JobHandle, ReRunCall | None]:
        """The handle of ``job_id`` and, for an interrupted job, the call that started it. Raises what
        ``kept_result`` raises for a row."""
        return _answer(None, self._judged(job_id))

    def _judged(self, job_id: str) -> JobJournalEntry:
        """The verified row of ``job_id``, of this host, with an unfinished row's owner judged in memory: one whose
        owner and process are gone is ``interrupted``, and nothing is written. Raises UnknownJob for an id no row
        holds, JobUnverifiable for a row that fails a read rule, was written on another host or has an owner that
        can't be checked from here, and JournalUnavailable or JournalBusy for a journal that can't be read."""
        found = self._read(job_id) if _is_job_id(job_id) else None
        if found is None:
            raise UnknownJob(f"no job {job_id!r} is known")
        if isinstance(found, UnverifiableEntry):
            raise JobUnverifiable(f"job {job_id}'s journal row fails the read rule {found.rule.value}")
        if of_another_host(found):
            raise JobUnverifiable(f"job {job_id} cannot be checked from this host")
        if found.status in TERMINAL:
            return found
        state = judge_owner(found)
        if state is OwnerState.unverifiable:
            raise JobUnverifiable(f"job {job_id} cannot be checked from this host")
        return self._settled(job_id, found) if state in INTERRUPTS else found

    def _settled(self, job_id: str, found: JobJournalEntry) -> JobJournalEntry:
        """The row of ``job_id`` once its owner was judged gone, read again: an owner that committed a terminal
        status and exited between the first read and the judgement left that status, which stands; a row still
        unfinished is ``interrupted``, in memory (bead bhn-v0dfw). The owner was gone before this read began, so
        it commits nothing after it."""
        again = self._read(job_id)
        if isinstance(again, JobJournalEntry) and again.status in TERMINAL:
            return again
        return interrupted(again if isinstance(again, JobJournalEntry) else found, _now())

    def _read(self, job_id: str) -> JobJournalEntry | UnverifiableEntry | None:
        """The row of ``job_id``, verified, or None when there is no journal or no such row."""
        folder = self.project_root / STATE_FOLDER
        try:
            info = os.lstat(folder)
        except FileNotFoundError:
            return None
        except OSError:
            raise JournalUnavailable(JournalOffReason.cannot_open) from None
        if stat.S_ISLNK(info.st_mode):
            raise JournalUnavailable(JournalOffReason.unsafe_file)
        if not stat.S_ISDIR(info.st_mode):
            return None  # no folder, so no journal: nothing was ever journaled here
        with _gate(folder, fcntl.LOCK_SH, LOOKUP_WAIT_S):
            if os.path.lexists(folder / RESET_NAME):
                raise JournalBusy()  # a reset under way, or one a kill cut short, which the next service finishes
            present = _present(folder)
            if not present[""]:
                if any(present.values()):
                    raise JournalUnavailable(JournalOffReason.torn)  # sidecars without their database
                return None
            connection = _read_only(folder / DATABASE_NAME)
        try:
            row = _row(connection, job_id)
        except sqlite3.Error as error:
            raise _failure(error) from None
        finally:
            connection.close()
        return None if row is None else _verified(row)


def _read_only(path: Path) -> sqlite3.Connection:
    """``path`` opened by SQLite read-only, so no read creates, migrates or checkpoints it."""
    try:
        return sqlite3.connect(
            f"file:{quote(os.fsdecode(path))}?mode=ro", uri=True, timeout=LOOKUP_WAIT_S, isolation_level=None
        )
    except sqlite3.Error as error:
        raise _failure(error) from None


def _failure(error: sqlite3.Error) -> Exception:
    """A damaged file is ``torn``, since the lookup never moves it; any other failure is the journal's for it."""
    if primary_code(error) in DAMAGED_CODES:
        return JournalUnavailable(JournalOffReason.torn)
    return failure_of(error, opening=True)
