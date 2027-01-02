# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The job journal: the `jobs` table of `.benchhand/jobs.sqlite` (spec 004, FR-003 to FR-010, FR-016, FR-018,
FR-023, FR-050; research R2, R3, R14, R15; design-v8.7 §13 `jobs/`, M3.7). database.py opens the file.

A row holds four columns that SQL indexes or constrains, and `entry`, the JSON of one `JobJournalEntry` of
`contracts/jobs/job.tsp`, the row's one shape (ADR-0017). `_columns` copies `job_id`, `status` and
`finished_at` from the validated entry. `claim_key` isn't a copy: it holds the entry's `idempotencyKey` while
the row holds that key's claim, and is cleared when the claim moves to a fresh run. The entry's request key
never changes, so the old entry keeps the key it was started with (critique C1). Every write validates the
entry, and every read validates it again. A row that fails a read rule, its bytes undecodable included, is
unverifiable: it is reported by its rule and left as written (FR-016).

The journal can be lost (FR-007), though its table is kept: a schema change never drops it (spec 003 FR-040). A
durable failure (a folder that can't be created, a read-only or unsafe file, a schema mismatch, or a damaged file
that couldn't be moved aside) turns it off for the session, with the reason. Contention, the writer busy or
locked past `writer_wait_ms`, and any other failed write keep it on: a failed `write` waits in a first-in,
first-out queue, and every later call writes the queue first, in order (FR-008, critique C5). A call that would
write while the queue can't be written raises `JournalBusy` instead of overtaking it.

Each start's row is admitted in its start transaction: `job_admissions`, beside `jobs` in the same file, gives
its job id the next `seq`, the order the journal admitted the rows in, which no clock or job id gives (M3.8,
bead bhn-ni4ib.9). The journal creates that table when its first connection finds none, so a file an earlier
build wrote, or a file whose rows the handoff copied, still opens; a row of either has no `seq`, and counts as
admitted before every row that has one. The `jobs` table's form is unchanged, so `schema_mismatch` never
looks at it. The prune keeps the order it gives: for each kind and starting-call argument the service names
(`ordered`), it never deletes the newest admitted row of one argument's value while an older row of it stays.

Nothing here quotes a row's values or a host path: errors and reports carry a rule or a reason, and a job id
only once it matches the contract's `JobId`. One `JobJournal` serves one thread; the job service calls it
under its lock.
"""

from __future__ import annotations

import json
import sqlite3
import time
from collections import deque
from collections.abc import Callable, Iterator
from contextlib import contextmanager, suppress
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from enum import StrEnum
from functools import partial
from typing import Any, Protocol

from benchhand_contracts import ContractViolation, Finding, validate
from benchhand_contracts.models.jobs.job_schema import (
    JobJournalEntry,
    JobSettings,
    JobStatus,
    ProcessIdentity,
    ReRunCall,
)
from benchhand_contracts.schema_ids import contract_id

from benchhand_core.jobs.errors import JobError
from benchhand_core.middleware.limits import ENTRIES as ARGUMENT_ENTRIES
from benchhand_core.middleware.parse import MAX_ARGUMENTS_DEPTH, nests_deeper_than

JOB_CONTRACT = contract_id("jobs/job.schema.json")
_ENTRY_SCHEMA = f"{JOB_CONTRACT}#/$defs/JobJournalEntry"
_JOB_ID_SCHEMA = f"{JOB_CONTRACT}#/$defs/JobId"

FINAL_STATUSES = frozenset(
    {JobStatus.succeeded, JobStatus.failed, JobStatus.cancelled, JobStatus.interrupted}
)
_FINAL_VALUES = tuple(sorted(status.value for status in FINAL_STATUSES))
# A key's claim moves to a fresh run only off a row that ended so (FR-028, research R5).
_CLAIM_MOVES_FROM = frozenset({JobStatus.failed, JobStatus.cancelled, JobStatus.interrupted})

# An entry nests a call's arguments one level down, and a recovery action's arguments two, so an entry of
# arguments the chain accepted (spec 011 FR-069) is at most this deep. A deeper entry is refused, and a deeper
# row is unverifiable, before the recursive JSON parser sees it.
_MAX_ENTRY_DEPTH = MAX_ARGUMENTS_DEPTH + 2

# SQLite's primary result codes (https://sqlite.org/rescode.html); the low byte of the extended code.
_BUSY_CODES = frozenset({5, 6})  # SQLITE_BUSY, SQLITE_LOCKED: contention, never unavailability (C5)
_READ_ONLY_CODES = frozenset({3, 8, 23})  # SQLITE_PERM, SQLITE_READONLY, SQLITE_AUTH
DAMAGED_CODES = frozenset({11, 26})  # SQLITE_CORRUPT, SQLITE_NOTADB
_CANT_OPEN = 14  # SQLITE_CANTOPEN
_INTERRUPTED = 9  # SQLITE_INTERRUPT: only the start transaction's hold limit interrupts a statement
# The virtual machine steps between two looks at the start transaction's hold deadline; during its COMMIT the
# deadline is looked at on every step.
_PROGRESS_STEPS = 1000
# A fixed bound, not a setting. The writes held for the next call; past it a write raises JournalBusy, and none
# held is dropped.
JOURNAL_QUEUE_MAX = 256
ENTRY_MAX_BYTES = 2 * ARGUMENT_ENTRIES["chain.max_arguments_bytes"].ceiling + (1 << 20)
"""The most bytes of a row's entry a read takes: the arguments of its call and of its recovery action, each at most
the ceiling of ``chain.max_arguments_bytes``, and 1 MiB for the rest. SQLite hands a longer entry over as NULL, so
no read holds more than this of one row, and the row is unverifiable (``valid_entry``)."""
_ENTRY_READ = f"CASE WHEN length(CAST(entry AS BLOB)) <= {ENTRY_MAX_BYTES} THEN CAST(entry AS BLOB) END"
_ROW_COLUMNS = (
    "SELECT CAST(job_id AS BLOB), CAST(claim_key AS BLOB), CAST(status AS BLOB), CAST(finished_at AS BLOB),"
    f" {_ENTRY_READ}"
)
Ordered = tuple[tuple[str, str], ...]
"""The attempts whose order the prune keeps: pairs of a job kind and the name of its starting call's argument
whose value is the attempt's subject, such as `("model/build", "version")`."""


class JournalOffReason(StrEnum):
    """Why the journal is off for the session: a durable failure (FR-007, research R14)."""

    read_only = "read_only"
    torn = "torn"  # the file is damaged and couldn't be moved aside under the project lock
    unsafe_file = "unsafe_file"  # `.benchhand` is a link, or the database or a sidecar isn't a regular file
    schema_mismatch = "schema_mismatch"  # the file holds a jobs table with other statements
    sqlite_too_old = "sqlite_too_old"  # the SQLite library predates STRICT tables (3.37.0)
    cannot_open = "cannot_open"


class RowRule(StrEnum):
    """A row rule of data-model.md (Row rules) that a write or a read broke, or what a write needs of a row."""

    valid_entry = "valid_entry"  # the entry doesn't decode or validate against JobJournalEntry
    columns_agree = "columns_agree"  # a copied column differs from the entry, or the claim from its key
    request_key_fixed = "request_key_fixed"  # a write would change the entry's idempotencyKey (critique C1)
    one_live_claim = "one_live_claim"  # another row holds the key's claim (UNIQUE claim_key, FR-023)
    final_stays_final = "final_stays_final"  # FR-018
    no_row = "no_row"  # the job has no row to change
    duplicate_job = "duplicate_job"  # the job already has a row
    row_unverifiable = "row_unverifiable"  # the row to change fails a read rule, so it stays as written
    not_queued = "not_queued"  # a start inserts a queued entry (FR-050 step 1)
    claim_not_movable = "claim_not_movable"  # the old row doesn't hold the claim, hasn't ended so, or differs


class JournalError(JobError):
    """The journal couldn't do what was asked."""


class JournalUnavailable(JournalError):
    """The journal is off for the session; the service answers from memory (FR-007)."""

    def __init__(self, reason: JournalOffReason) -> None:
        super().__init__(f"the job journal is unavailable: {reason}")
        self.reason = reason


class JournalBusy(JournalError):
    """The writer was busy past `writer_wait_ms`, a start held it past `writer_hold_ms`, or earlier queued
    writes couldn't be written first. Nothing new was written, and the journal stays on (FR-055, critique C5)."""

    def __init__(self) -> None:
        super().__init__("the job journal's writer was busy past its limit; nothing was written")


class JournalWriteFailed(JournalError):
    """A write failed and rolled back, for a reason that leaves the journal on (critique C5)."""

    def __init__(self) -> None:
        super().__init__("a job journal write failed and was rolled back")


class StartUndetermined(JournalError):
    """A start's commit raised, or its reread didn't confirm the row, so whether the row exists is unknown.
    Nothing may be spawned (FR-050). `retry` is the next action, the same call with its key, which the service
    sets; the journal, which doesn't know the call, leaves it None."""

    code = "jobs.start_undetermined"

    def __init__(self, retry: ReRunCall | None = None) -> None:
        super().__init__("the start's commit could not be confirmed; nothing was spawned")
        self.retry = retry


class OutcomesUnwritten(JournalError):
    """A service closed with writes the journal hasn't taken, listed in `job_ids`. They stay queued in that
    service's memory, and closing it again writes them (FR-008). A write the journal turned off before taking
    is listed too; its outcome lives in that service's memory only (FR-007)."""

    def __init__(self, job_ids: tuple[str, ...]) -> None:
        super().__init__(f"the job journal hasn't taken the outcome of jobs {', '.join(job_ids)}")
        self.job_ids = job_ids


class RowRefused(JournalError):
    """A write broke a row rule; nothing was written."""

    def __init__(self, rule: RowRule) -> None:
        super().__init__(f"the job journal refused the write: {rule}")
        self.rule = rule


@dataclass(frozen=True)
class UnverifiableEntry:
    """A row that fails a read rule (FR-016): its job id, only when that is a valid `JobId`, and the rule."""

    job_id: str | None
    rule: RowRule


@dataclass(frozen=True)
class Admitted:
    """A committed row and the `seq` the journal admitted it with, None for a row admitted before the journal
    kept the order, or by a build that didn't."""

    seq: int | None
    entry: JobJournalEntry | UnverifiableEntry


@dataclass(frozen=True)
class RefusedWrite:
    """A queued write that a row rule refused when it was written again; the service still holds its outcome."""

    job_id: str
    rule: RowRule


@dataclass(frozen=True)
class Pruning:
    """One prune (FR-009, research R15). `pruned`: the job ids deleted, whose files the caller deletes.
    `kept_unverifiable`: final rows past the retention or the row cap that fail a read rule, kept as written and
    reported without their payload (FR-016). `skipped`: no prune ran, because the writer was busy or the journal
    is off, which `JobJournal.available` tells apart."""

    pruned: tuple[str, ...] = ()
    kept_unverifiable: tuple[UnverifiableEntry, ...] = ()
    skipped: bool = False


class JournalWrite(StrEnum):
    """What became of one `JobJournal.write`."""

    written = "written"
    queued = "queued"  # contention or a failed write: written again at the next call (FR-008)
    unavailable = "unavailable"  # the journal is off; the outcome lives in memory only (FR-007)


class JobsDatabase(Protocol):
    """The jobs database as the journal uses it (FR-010): database.py's `JobsDatabaseFile`."""

    def take_findings(self) -> tuple[Finding, ...]:
        """The findings of the opens since the last take, `jobs.journal_reset` among them, which the take
        clears."""
        ...

    def connect(self, wait_ms: int) -> sqlite3.Connection:
        """A new autocommit connection, which the journal owns and closes, to a WAL database whose `jobs` table is
        database.py's `JOBS_STATEMENTS`, waiting up to `wait_ms` for a lock. Raises `JournalUnavailable` for a
        durable failure and `JournalBusy` for contention."""
        ...


def primary_code(error: sqlite3.Error) -> int:
    """SQLite's primary result code of `error`: the low byte of its extended code, 0 when it has none."""
    return (getattr(error, "sqlite_errorcode", None) or 0) & 0xFF


def failure_of(error: sqlite3.Error, *, opening: bool = False) -> JournalError:
    """The journal's error for a SQLite error: contention, a durable failure, or a failed write."""
    primary = primary_code(error)
    if primary in _BUSY_CODES or primary == _INTERRUPTED:
        return JournalBusy()
    if primary in _READ_ONLY_CODES:
        return JournalUnavailable(JournalOffReason.read_only)
    if primary in DAMAGED_CODES:
        return JournalUnavailable(JournalOffReason.torn)
    if opening or primary == _CANT_OPEN:
        return JournalUnavailable(JournalOffReason.cannot_open)
    return JournalWriteFailed()


@contextmanager
def _immediate(connection: sqlite3.Connection) -> Iterator[None]:
    """One `BEGIN IMMEDIATE` transaction: it commits when the block ends, and rolls back when it raises."""
    connection.execute("BEGIN IMMEDIATE")
    try:
        yield
    except BaseException:
        _rollback(connection)
        raise
    try:
        connection.execute("COMMIT")
    except BaseException:
        _rollback(connection)
        raise


def _rollback(connection: sqlite3.Connection) -> None:
    if connection.in_transaction:
        with suppress(sqlite3.Error):
            connection.execute("ROLLBACK")


def _rolled_back(connection: sqlite3.Connection) -> bool:
    """After a failed COMMIT: whether its transaction was still open, so it never committed, and a ROLLBACK
    then closed it. False when SQLite had already ended the transaction, whose outcome is then unknown."""
    if not connection.in_transaction:
        return False
    try:
        connection.execute("ROLLBACK")
    except sqlite3.Error:
        return False
    return not connection.in_transaction


def _parsed(raw: bytes) -> JobJournalEntry:
    """The entry in `raw`, UTF-8 JSON that validates against the contract. Raises `ValueError` (a
    `UnicodeDecodeError`, a `ContractViolation` or pydantic's error) or `RecursionError` otherwise."""
    text = raw.decode("utf-8")
    if nests_deeper_than(text, _MAX_ENTRY_DEPTH):
        raise ValueError("the entry is nested too deep")
    wire = json.loads(text)
    validate(_ENTRY_SCHEMA, wire)
    return JobJournalEntry.model_validate(wire)


@dataclass(frozen=True)
class _Columns:
    """One row to write: the key columns copied from a validated entry, the entry's JSON, and the entry."""

    job_id: str
    status: str
    finished_at: str | None
    idempotency_key: str | None
    entry: str
    checked: JobJournalEntry


def _columns(entry: JobJournalEntry) -> _Columns:
    """The one copy of the key columns, taken from the entry once its JSON passes the same check a read makes
    (data-model.md, Row rules). A model built without validation is checked here too."""
    try:
        text = json.dumps(
            entry.model_dump(mode="json", by_alias=True), ensure_ascii=False, separators=(",", ":")
        )
        checked = _parsed(text.encode("utf-8"))
    except (RecursionError, TypeError, ValueError):  # ContractViolation and pydantic's errors are ValueErrors
        raise RowRefused(RowRule.valid_entry) from None
    return _Columns(
        checked.job_id, checked.status.value, checked.finished_at, checked.idempotency_key, text, checked
    )


def _is_job_id(value: object) -> bool:
    try:
        validate(_JOB_ID_SCHEMA, value)
    except ContractViolation:
        return False
    return True


def _decoded(value: bytes | None) -> str | None:
    """A column read as bytes, as text; raises `UnicodeDecodeError` for bytes that aren't UTF-8."""
    return None if value is None else value.decode("utf-8")


def _shown_job_id(value: bytes | None) -> str | None:
    """The row's job id for a report, only when it decodes and is a valid `JobId`."""
    try:
        job_id = _decoded(value)
    except UnicodeDecodeError:
        return None
    return job_id if _is_job_id(job_id) else None


def _verified(row: tuple[Any, ...]) -> JobJournalEntry | UnverifiableEntry:
    """A row's entry once it passes the read rules, or the rule it fails (FR-016). Every column is read as
    bytes, so a row SQLite can't decode as text is a report too, never an error."""
    shown = _shown_job_id(row[0])
    if row[4] is None:  # an entry over ENTRY_MAX_BYTES, which SQLite never handed over
        return UnverifiableEntry(shown, RowRule.valid_entry)
    try:
        entry = _parsed(row[4])
    except (RecursionError, TypeError, ValueError):
        return UnverifiableEntry(shown, RowRule.valid_entry)
    try:
        job_id, claim_key, status, finished_at = (_decoded(value) for value in row[:4])
    except UnicodeDecodeError:
        return UnverifiableEntry(shown, RowRule.columns_agree)
    copied = (entry.job_id, entry.status.value, entry.finished_at)
    if (job_id, status, finished_at) != copied or claim_key not in (None, entry.idempotency_key):
        return UnverifiableEntry(shown, RowRule.columns_agree)
    return entry


def _row(connection: sqlite3.Connection, job_id: str) -> tuple[Any, ...] | None:
    return connection.execute(
        f"{_ROW_COLUMNS} FROM jobs WHERE job_id = ?",
        (job_id,),
    ).fetchone()


def _claim_row(connection: sqlite3.Connection, key: str) -> tuple[Any, ...] | None:
    return connection.execute(
        f"{_ROW_COLUMNS} FROM jobs WHERE claim_key = ?",
        (key,),
    ).fetchone()


def _changeable(connection: sqlite3.Connection, job_id: str) -> tuple[str | None, JobJournalEntry]:
    """The claim and the entry of `job_id`'s row, for a write that changes it; a row that fails a read rule
    stays as written."""
    row = _row(connection, job_id)
    if row is None:
        raise RowRefused(RowRule.no_row)
    entry = _verified(row)
    if isinstance(entry, UnverifiableEntry):
        raise RowRefused(RowRule.row_unverifiable)
    return _decoded(row[1]), entry


def _legal(old_key: str | None, old_status: str, new: _Columns) -> None:
    """Refuse a write that would change the entry's request key, move a final status to another, or write over an
    `interrupted` row, so the first judgement and its `finishedAt` stay (FR-018)."""
    if old_key != new.idempotency_key:
        raise RowRefused(RowRule.request_key_fixed)
    if old_status in _FINAL_VALUES and old_status != new.status:
        raise RowRefused(RowRule.final_stays_final)
    if old_status == JobStatus.interrupted.value:
        raise RowRefused(RowRule.final_stays_final)


def _update(connection: sqlite3.Connection, columns: _Columns) -> None:
    """Write `columns` over the row of its job, keeping the row's claim (data-model.md, Row rules). A write that
    makes the row final also moves it to the end of the rowid order, so the rowid breaks a tie of `finished_at`
    by the order the rows turned final, which the prune keeps (FR-055)."""
    claim_key, old = _changeable(connection, columns.job_id)
    if claim_key is not None and claim_key != columns.idempotency_key:
        raise RowRefused(RowRule.columns_agree)
    _legal(old.idempotency_key, old.status.value, columns)
    connection.execute(
        "UPDATE jobs SET status = ?, finished_at = ?, entry = ? WHERE job_id = ?",
        (columns.status, columns.finished_at, columns.entry, columns.job_id),
    )
    if columns.status in _FINAL_VALUES and old.status.value not in _FINAL_VALUES:
        connection.execute(
            "UPDATE jobs SET rowid = (SELECT max(rowid) FROM jobs) + 1 WHERE job_id = ?", (columns.job_id,)
        )


def _write(connection: sqlite3.Connection, columns: _Columns) -> None:
    with _immediate(connection):
        _update(connection, columns)


def _over_limits(connection: sqlite3.Connection, cutoff: str, max_rows: int) -> bool:
    """Whether the final rows are more than `max_rows`, or the oldest of them finished before `cutoff`, read
    from the `jobs_finished` index without sorting the rows (FR-055)."""
    final, aged = connection.execute(
        "SELECT COUNT(*), coalesce(min(finished_at) < ?, 0) FROM jobs WHERE status IN (?, ?, ?, ?)",
        (cutoff, *_FINAL_VALUES),
    ).fetchone()
    return final > max_rows or bool(aged)


def _prune(connection: sqlite3.Connection, cutoff: str, max_rows: int, ordered: Ordered = ()) -> Pruning:
    """Delete the final rows that finished before `cutoff`, then, while more than `max_rows` final rows are left,
    the oldest final rows, by `finished_at` as a time and then by the order they turned final (FR-009, FR-055).
    The cap counts final rows only (data-model.md): a queued or running row is never a candidate and takes no
    place under it. A row is deleted only when it passes the read rules; one that doesn't is kept and reported.
    The newest admitted attempt of an `ordered` subject stays while an older row of that subject does
    (`_superseding`), so the table may stay over `max_rows` by those rows until the older rows go.
    A prune with neither limit passed returns before it takes the writer or sorts a row. The candidates are
    read as rowids, aged ones first and each part oldest first, and a row's entry is read only once the loop
    takes it, so the prune reads no entry it doesn't delete or report."""
    if not _over_limits(connection, cutoff, max_rows):
        return Pruning()
    with _immediate(connection):
        (total,) = connection.execute(
            "SELECT COUNT(*) FROM jobs WHERE status IN (?, ?, ?, ?)", (*_FINAL_VALUES,)
        ).fetchone()
        candidates = connection.execute(
            # julianday() returns NULL for second 60; the service writes finished_at from datetime, which never does
            "SELECT rowid, coalesce(finished_at < ?, 0) AS aged FROM jobs WHERE status IN (?, ?, ?, ?)"
            " ORDER BY aged DESC, julianday(finished_at), finished_at, rowid",
            (cutoff, *_FINAL_VALUES),
        )
        pruned: list[str] = []
        kept: list[UnverifiableEntry] = []
        for rowid, aged in candidates:
            if not aged and total - len(pruned) <= max_rows:
                break
            entry = _verified(_row_at(connection, rowid))
            if isinstance(entry, UnverifiableEntry):
                kept.append(entry)
            else:
                pruned.append(entry.job_id)
        candidates.close()
        kept_newest = _superseding(connection, frozenset(pruned), ordered)
        pruned = [job_id for job_id in pruned if job_id not in kept_newest]
        connection.executemany("DELETE FROM jobs WHERE job_id = ?", [(job_id,) for job_id in pruned])
        connection.executemany(
            "DELETE FROM job_admissions WHERE job_id = ?", [(job_id,) for job_id in pruned]
        )
    return Pruning(tuple(pruned), tuple(kept))


def _superseding(connection: sqlite3.Connection, pruned: frozenset[str], ordered: Ordered) -> set[str]:
    """The rows of `pruned` that are the newest admitted row of an `ordered` subject while a row of that subject
    that isn't in `pruned` stays: deleting one would leave an older attempt as the subject's newest. A row with
    no `seq` is older than every row with one; a subject with none has no newest to keep."""
    if not pruned:
        return set()
    kept: set[str] = set()
    for kind, name in ordered:
        for members in _subjects(connection, kind, name).values():
            sequenced = [(seq, job_id) for seq, job_id in members if seq is not None]
            if not sequenced:
                continue
            _seq, newest = max(sequenced)
            if newest in pruned and any(job_id not in pruned for _seq, job_id in members):
                kept.add(newest)
    return kept


def _subjects(
    connection: sqlite3.Connection, kind: str, name: str
) -> dict[str, list[tuple[int | None, str]]]:
    """The `seq` and job id of each row whose entry is of `kind`, by the JSON of its starting call's argument
    `name`. A row whose entry isn't JSON names no subject, and the read rules report it anyway."""
    rows = connection.execute(
        "SELECT job_admissions.seq, jobs.job_id, json_quote(json_extract(jobs.entry, ?)) FROM jobs"
        " LEFT JOIN job_admissions ON job_admissions.job_id = jobs.job_id"
        " WHERE json_valid(jobs.entry) AND json_extract(jobs.entry, '$.kind') IS ?",
        (f"$.arguments.{json.dumps(name)}", kind),
    )
    subjects: dict[str, list[tuple[int | None, str]]] = {}
    for seq, job_id, subject in rows:
        subjects.setdefault(subject, []).append((seq, job_id))
    return subjects


def _row_at(connection: sqlite3.Connection, rowid: int) -> tuple[Any, ...]:
    return connection.execute(
        f"{_ROW_COLUMNS} FROM jobs WHERE rowid = ?",
        (rowid,),
    ).fetchone()


def _newest_of(connection: sqlite3.Connection, kind: str, argument: tuple[str, str], count: int) -> list[Any]:
    """The `seq` and the row of the `count` newest admitted rows, highest `seq` first and those with none last, whose
    entry is of ``kind`` with ``argument``, a name and its value, or whose entry isn't JSON, so that it may be one.
    The CASE reads an entry as JSON only once ``json_valid`` takes it."""
    name, value = argument
    return connection.execute(
        "SELECT job_admissions.seq, CAST(jobs.job_id AS BLOB), CAST(claim_key AS BLOB), CAST(status AS BLOB),"
        f" CAST(finished_at AS BLOB), {_ENTRY_READ} FROM jobs"
        " LEFT JOIN job_admissions ON job_admissions.job_id = jobs.job_id"
        " WHERE CASE WHEN json_valid(entry)"
        " THEN json_extract(entry, '$.kind') IS ? AND json_extract(entry, ?) IS ? ELSE 1 END"
        " ORDER BY job_admissions.seq IS NULL, job_admissions.seq DESC LIMIT ?",
        (kind, f"$.arguments.{json.dumps(name)}", value, count),
    ).fetchall()


def _seqs_of(connection: sqlite3.Connection, job_ids: tuple[str, ...]) -> dict[str, int]:
    rows = connection.execute(
        "SELECT job_id, seq FROM job_admissions WHERE job_id IN (SELECT value FROM json_each(?))",
        (json.dumps(job_ids),),
    )
    return dict(rows.fetchall())


def _unfinished_rows(connection: sqlite3.Connection) -> list[tuple[Any, ...]]:
    return connection.execute(
        f"{_ROW_COLUMNS} FROM jobs WHERE status IN (?, ?) ORDER BY job_id",
        (JobStatus.queued.value, JobStatus.running.value),
    ).fetchall()


def _cutoff(retention_days: int) -> str:
    """The prune cutoff in whole seconds, written `.000Z`. Contract timestamps are fixed-width UTC with at
    most three fractional digits, and `.` sorts before every digit and `Z` after, so comparing a timestamp's
    text with this form orders the two as times."""
    moment = datetime.now(UTC).replace(microsecond=0) - timedelta(days=retention_days)
    return moment.strftime("%Y-%m-%dT%H:%M:%S.000Z")


# A replay or a fresh run needs the same request: the same tool and inputs digest (research R4). keys.py's table
# reads it, and the claim move checks it again inside the start transaction, so one request's claim never moves
# to another request's run.
def same_request(old: JobJournalEntry, new: JobJournalEntry) -> bool:
    return old.tool == new.tool and old.inputs_digest == new.inputs_digest


def confirms_start(
    entry: JobJournalEntry | UnverifiableEntry | None, job_id: str, owner: ProcessIdentity
) -> bool:
    """Whether a reread row confirms a start (FR-050 step 2): `queued`, of `job_id`, with `owner` as its owner."""
    return (
        isinstance(entry, JobJournalEntry)
        and entry.job_id == job_id
        and entry.status is JobStatus.queued
        and entry.owner == owner
    )


class _Hold:
    """`writer_hold_ms` over one start transaction (FR-055): SQLite's progress handler interrupts a statement
    that runs past it, and during the COMMIT it is looked at on every virtual machine step, the last point at
    which SQLite can still abort. The limit is cooperative for the commit's own I/O: once SQLite writes and
    syncs the WAL, the commit runs to its end, so one begun just before the deadline may end after it. SQLite
    looks at the handler once more after the commit ended the transaction, and an interrupt there would report
    a commit that reached the file as failed, so during the COMMIT only an open transaction is interrupted
    (bhn-ewm0h)."""

    def __init__(self, connection: sqlite3.Connection, hold_ms: int) -> None:
        self._connection = connection
        self._deadline = time.monotonic() + hold_ms / 1000
        connection.set_progress_handler(self.passed, _PROGRESS_STEPS)

    def passed(self) -> int:
        return int(time.monotonic() > self._deadline)

    def at_commit(self) -> None:
        self._connection.set_progress_handler(self._aborts_commit, 1)

    def _aborts_commit(self) -> int:
        return int(self._connection.in_transaction and self.passed())

    def release(self) -> None:
        self._connection.set_progress_handler(None, 0)


class StartTransaction:
    """One start's `BEGIN IMMEDIATE` transaction (FR-050 step 1, research R3). It spawns nothing: the caller
    spawns only once `JobJournal.confirm_queued` has read the committed row back.

    A step that fails spoils the transaction: every later step raises the same error, and leaving the block
    rolls all of it back and raises it, even when the block caught it. So a refused insert never commits the
    claim it cleared first (FR-024, FR-028). The transaction ends with its block."""

    def __init__(self, connection: sqlite3.Connection) -> None:
        self._connection = connection
        self._spoiled: BaseException | None = None
        self._ended = False

    def claim_holder(self, key: str) -> JobJournalEntry | UnverifiableEntry | None:
        """The row that holds `key`'s claim, or None when no row does."""
        with self._step():
            row = _claim_row(self._connection, key)
        return None if row is None else _verified(row)

    def write(self, entry: JobJournalEntry) -> None:
        """Write `entry` over its job's row inside this transaction, such as the claim holder judged
        `interrupted` (FR-018)."""
        with self._step():
            _update(self._connection, _columns(entry))

    def insert_queued(self, entry: JobJournalEntry, *, move_claim_from: str | None = None) -> None:
        """Insert `entry`, queued, holding its key's claim. With `move_claim_from`, first clear that row's claim,
        in this transaction: SQLite checks the UNIQUE column per statement, so the clear comes before the insert
        (FR-028). The old entry keeps its request key (critique C1)."""
        with self._step():
            columns = _columns(entry)
            if columns.status != JobStatus.queued.value:
                raise RowRefused(RowRule.not_queued)
            if move_claim_from is not None:
                self._clear_claim(move_claim_from, columns)
            self._insert(columns)

    def ensure_unspoiled(self) -> None:
        if self._spoiled is not None:
            raise self._spoiled

    def end(self) -> None:
        self._ended = True

    @contextmanager
    def _step(self) -> Iterator[None]:
        if self._ended:
            raise JournalError("the start transaction has ended")
        self.ensure_unspoiled()
        try:
            yield
        except BaseException as error:
            self._spoiled = error
            raise

    def _insert(self, columns: _Columns) -> None:
        try:
            self._connection.execute(
                "INSERT INTO jobs (job_id, claim_key, status, finished_at, entry) VALUES (?, ?, ?, ?, ?)",
                (columns.job_id, columns.idempotency_key, columns.status, columns.finished_at, columns.entry),
            )
        except sqlite3.IntegrityError as error:
            unique = getattr(error, "sqlite_errorname", "") == "SQLITE_CONSTRAINT_UNIQUE"
            raise RowRefused(RowRule.one_live_claim if unique else RowRule.duplicate_job) from None
        # Admitted in the same transaction: a row a kill leaves always has its seq. A seq left by a row an earlier
        # build pruned without its admission is replaced, so the newest start always holds the highest seq.
        self._connection.execute(
            "INSERT OR REPLACE INTO job_admissions (job_id) VALUES (?)", (columns.job_id,)
        )

    def _clear_claim(self, job_id: str, new: _Columns) -> None:
        claim_key, old = _changeable(self._connection, job_id)
        movable = old.status in _CLAIM_MOVES_FROM and same_request(old, new.checked)
        if new.idempotency_key is None or claim_key != new.idempotency_key or not movable:
            raise RowRefused(RowRule.claim_not_movable)
        self._connection.execute("UPDATE jobs SET claim_key = NULL WHERE job_id = ?", (job_id,))


class JobJournal:
    """The `jobs` table over a `JobsDatabase`, or off for the session with the reason (research R2, R3, R14).

    Every call but `confirm_queued` and `reread` first writes the writes that an earlier call queued, in order
    (FR-008)."""

    def __init__(
        self,
        database: JobsDatabase,
        settings: JobSettings | None = None,
        *,
        queue_max: int = JOURNAL_QUEUE_MAX,
        ordered: Ordered = (),
    ) -> None:
        """`ordered` names the attempts whose order the prune keeps (`Ordered`, the module's rules)."""
        if queue_max < 1:
            raise ValueError("the journal's queue holds at least one write")
        self._database = database
        self._ordered = tuple(ordered)
        # Without settings, each field takes its default, the default of its registry entry (jobs/limits.py).
        self._settings = settings.model_copy() if settings is not None else JobSettings()
        self._queue_max = queue_max
        self._connection: sqlite3.Connection | None = None
        self._off: JournalOffReason | None = None
        self._pending: deque[_Columns] = deque()
        self._refused: list[RefusedWrite] = []
        self._dropped: list[str] = []

    @property
    def available(self) -> bool:
        return self._off is None

    @property
    def off_reason(self) -> JournalOffReason | None:
        return self._off

    def take_findings(self) -> tuple[Finding, ...]:
        """The jobs database's findings from the opens since the last take, which the take clears: a reset by a
        reconnect after a busy start waits here for the next take."""
        return self._database.take_findings()

    @property
    def queued_writes(self) -> tuple[str, ...]:
        """The job ids of the writes that wait for the next call, in the order they will be written."""
        return tuple(columns.job_id for columns in self._pending)

    @property
    def refused_writes(self) -> tuple[RefusedWrite, ...]:
        return tuple(self._refused)

    @property
    def dropped_writes(self) -> tuple[str, ...]:
        """The job ids of queued writes that turning the journal off dropped; their outcome lives in the service's
        memory only (FR-007)."""
        return tuple(dict.fromkeys(self._dropped))

    def has_queued(self, job_id: str) -> bool:
        return self._latest_pending(job_id) is not None

    def open(self) -> Pruning:
        """Connect and prune, at the service's start (FR-009). Contention leaves the journal on and the pruning
        skipped; a durable failure turns the journal off and skips it too."""
        try:
            return self.prune()
        except JournalError:
            return Pruning(skipped=True)

    def close(self) -> None:
        if self._connection is not None:
            self._connection.close()
            self._connection = None

    def flush(self) -> bool:
        """Write the queued writes, first in first out, as every other call does first (FR-008). False when
        contention or a failed write stopped it, with the rest still queued; True once the queue is empty, which
        turning the journal off also makes it."""
        try:
            return self._flush()
        except JournalUnavailable:
            return True

    def read(self, job_id: str) -> JobJournalEntry | UnverifiableEntry | None:
        """The entry of `job_id`, the rule its row fails, or None when it has no row. A job with a queued write
        answers its latest queued entry, the outcome the service holds (FR-008)."""
        if not _is_job_id(job_id):
            return None
        self._flush()
        latest = self._latest_pending(job_id)
        if latest is not None:
            return latest.checked.model_copy(deep=True)
        row = self._run(partial(_row, job_id=job_id))
        return None if row is None else _verified(row)

    def claim_holder(self, key: str) -> JobJournalEntry | UnverifiableEntry | None:
        """The committed row that holds `key`'s claim, read outside any transaction, or None when no row does. A
        keyed start judges this row's owner here, so a slow probe never holds the writer (FR-055); the start
        transaction reads the holder again before it acts."""
        self._flush()
        row = self._run(partial(_claim_row, key=key))
        return None if row is None else _verified(row)

    def unfinished(self) -> tuple[JobJournalEntry | UnverifiableEntry, ...]:
        """The entry of every `queued` or `running` row, or the rule its row fails, for the service to judge at its
        start (FR-011). Raises `JournalBusy` when the queued writes can't be written first."""
        if not self._flush():
            raise JournalBusy()
        return tuple(_verified(row) for row in self._run(_unfinished_rows))

    def write(self, entry: JobJournalEntry) -> JournalWrite:
        """Write `entry` over its job's row: `running` with its process, or a final status. A broken row rule
        raises `RowRefused`, checked against the job's latest queued write too; contention or a failed write
        queues it behind the writes already queued (FR-008). An identical repeat of the job's latest queued write
        adds nothing. With `queue_max` writes already queued it raises `JournalBusy`, and every queued write stays."""
        columns = _columns(entry)
        latest = self._latest_pending(columns.job_id)
        if latest is not None:
            _legal(latest.idempotency_key, latest.status, columns)
        try:
            if self._flush():
                self._run(partial(_write, columns=columns))
                return JournalWrite.written
        except JournalUnavailable:
            return JournalWrite.unavailable
        except (JournalBusy, JournalWriteFailed):
            pass  # queued below, behind the writes already waiting
        return self._enqueue(columns)

    def _enqueue(self, columns: _Columns) -> JournalWrite:
        latest = self._latest_pending(columns.job_id)
        if latest is not None and latest.entry == columns.entry:
            return JournalWrite.queued
        if len(self._pending) >= self._queue_max:
            raise JournalBusy()
        self._pending.append(columns)
        return JournalWrite.queued

    @contextmanager
    def start(self) -> Iterator[StartTransaction]:
        """One start transaction (FR-050 step 1). The block reads the key's claim and inserts the queued row;
        leaving it commits. A block that raises, or whose step failed, rolls all of it back, so no row is left
        and the claim is where it was (FR-024, FR-028). Raises `JournalBusy` when the queued writes can't be
        written first or past `writer_wait_ms` or `writer_hold_ms`, and `StartUndetermined` when the commit
        raised for another reason."""
        if not self._flush():
            raise JournalBusy()
        connection = self._conn()
        self._run(lambda opened: opened.execute("BEGIN IMMEDIATE"))
        transaction = StartTransaction(connection)
        hold = _Hold(connection, self._settings.writer_hold_ms)
        try:
            yield transaction
            transaction.ensure_unspoiled()
            if hold.passed():
                raise JournalBusy()
        except BaseException as error:
            hold.release()
            _rollback(connection)
            if isinstance(error, sqlite3.Error):
                raise self._failed(error) from None
            raise
        finally:
            transaction.end()
        self._commit(connection, hold)

    def confirm_queued(self, job_id: str, owner: ProcessIdentity) -> JobJournalEntry:
        """Read the committed start back (FR-050 step 2) with `reread`. Its row must be `queued`, of `job_id`, with
        `owner` as its owner. Anything else, a failed read included, raises `StartUndetermined`, and nothing may
        be spawned."""
        try:
            entry = self.reread(job_id)
        except JournalError:
            raise StartUndetermined() from None
        if not isinstance(entry, JobJournalEntry) or not confirms_start(entry, job_id, owner):
            raise StartUndetermined()
        return entry

    def reread(self, job_id: str) -> JobJournalEntry | UnverifiableEntry | None:
        """The committed row of `job_id`: a direct read of the file, outside any transaction and never from the
        queue, so a start's unconfirmed row can be told from no row (FR-050). Raises `JournalError` when the read
        fails, `JournalUnavailable` when the journal is off."""
        connection = self._conn()
        if connection.in_transaction:
            raise JournalError("the journal's connection is still inside a transaction")
        row = self._run(partial(_row, job_id=job_id))
        return None if row is None else _verified(row)

    def newest_committed(self, kind: str, argument: tuple[str, str], count: int) -> tuple[Admitted, ...]:
        """The committed rows of the ``count`` newest admitted rows whose entry is of ``kind`` and whose starting
        call's argument ``argument[0]`` is ``argument[1]``, highest `seq` first and those with none last, each read
        as `reread` reads a row: never from the queue, and writing nothing. A row whose entry isn't JSON may be one,
        so it is among them, unverifiable. Raises `JournalError` when the read fails, `JournalUnavailable` when the
        journal is off."""
        rows = self._run(partial(_newest_of, kind=kind, argument=argument, count=count))
        return tuple(Admitted(row[0], _verified(row[1:])) for row in rows)

    def admitted(self, job_ids: tuple[str, ...]) -> dict[str, int]:
        """The committed `seq` of each of ``job_ids`` that has one, read as `newest_committed` reads."""
        return self._run(partial(_seqs_of, job_ids=job_ids)) if job_ids else {}

    def prune(self) -> Pruning:
        """Delete the finished rows whose `finishedAt` is older than `journal_retention_days`, then the oldest
        finished rows while the table holds more than `journal_max_rows` (FR-009, FR-055, research R15); the
        caller deletes their files. A queued or running row is never pruned, so the table may stay over
        `journal_max_rows`, and a row that fails a read rule stays as written and is reported (FR-016). Raises
        `JournalBusy` when the queued writes can't be written first."""
        if not self._flush():
            raise JournalBusy()
        settings = self._settings
        cutoff = _cutoff(settings.journal_retention_days)
        return self._run(
            partial(_prune, cutoff=cutoff, max_rows=settings.journal_max_rows, ordered=self._ordered)
        )

    def _conn(self) -> sqlite3.Connection:
        if self._off is not None:
            raise JournalUnavailable(self._off)
        if self._connection is None:
            try:
                connection = self._database.connect(self._settings.writer_wait_ms)
            except JournalUnavailable as off:
                self._turn_off(off.reason)
                raise
            try:
                # The order the journal admitted its rows in (the module's rules); a file an earlier build wrote has
                # none yet.
                connection.execute(
                    "CREATE TABLE IF NOT EXISTS job_admissions"
                    " (seq INTEGER PRIMARY KEY, job_id TEXT UNIQUE NOT NULL) STRICT"
                )
            except sqlite3.Error as error:
                connection.close()
                raise self._failed(error) from None
            self._connection = connection
        return self._connection

    def _run[T](self, operation: Callable[[sqlite3.Connection], T]) -> T:
        connection = self._conn()
        try:
            return operation(connection)
        except sqlite3.Error as error:
            raise self._failed(error) from None

    def _failed(self, error: sqlite3.Error) -> JournalError:
        failure = failure_of(error)
        if isinstance(failure, JournalUnavailable):
            self._turn_off(failure.reason)
        return failure

    def _commit(self, connection: sqlite3.Connection, hold: _Hold) -> None:
        """COMMIT under the hold. The hold is released before anything else touches the connection, which a
        durable failure closes. A COMMIT the deadline interrupted, whose rollback is confirmed, is busy (FR-055);
        any other raised COMMIT is undetermined (FR-050)."""
        hold.at_commit()
        try:
            connection.execute("COMMIT")
        except sqlite3.Error as error:
            interrupted = primary_code(error) == _INTERRUPTED and bool(hold.passed())
            hold.release()
            rolled_back = _rolled_back(connection)
            self._failed(error)
            if interrupted and rolled_back:
                raise JournalBusy() from None
            raise StartUndetermined() from None
        hold.release()

    def _turn_off(self, reason: JournalOffReason) -> None:
        self._off = reason
        self._dropped.extend(columns.job_id for columns in self._pending)
        self._pending.clear()  # the service holds each outcome in memory (FR-007)
        if self._connection is not None:
            with suppress(sqlite3.Error):
                self._connection.close()
            self._connection = None

    def _latest_pending(self, job_id: str) -> _Columns | None:
        return next((columns for columns in reversed(self._pending) if columns.job_id == job_id), None)

    def _flush(self) -> bool:
        """Write the queued writes, first in first out. False when contention or a failed write stopped it, with
        the rest still queued in order; raises `JournalUnavailable` when the journal is off."""
        while self._pending:
            columns = self._pending[0]
            try:
                self._run(partial(_write, columns=columns))
            except RowRefused as refused:
                self._refused.append(RefusedWrite(columns.job_id, refused.rule))
            except (JournalBusy, JournalWriteFailed):
                return False
            self._pending.popleft()
        return True
