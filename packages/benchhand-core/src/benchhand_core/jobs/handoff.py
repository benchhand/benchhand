# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The one handoff of the jobs journal from spec 003's `.benchhand/state.sqlite` to `.benchhand/jobs.sqlite`
(design-v8.7 §13 `jobs/`; M3.7).

Before M3.7 the journal was the `jobs` table of the state database, so a project a supported benchhand used may hold
its finished jobs and their idempotency claims there, committed to the file or still in its WAL. The first open of
`jobs.sqlite` takes them over, in the same `BEGIN IMMEDIATE` transaction that settles its `jobs` table, and marks the
file handed off with `PRAGMA user_version = 2` in that transaction. A kill before the commit leaves neither the rows
nor the mark, so the next open does the handoff again; after it the mark is there and nothing is read again. Two
openers at once are serialised by that transaction: the second finds the mark and copies nothing.

Only the `jobs` table moves, and the state database is never changed: it is opened read-only, by its path, and closed
without a checkpoint, so its file and its WAL stay as they were. A row whose job id or claim `jobs.sqlite` already
holds is not copied. A state database that holds no `jobs` table, or one defined otherwise, which the old journal
couldn't use either, hands off nothing. One whose damage stops the read hands off the rows read before it and is
reported with `jobs.journal_reset`, since the journal lost what it couldn't read; the file keeps them.

Containment is the journal's own (database.py): `state.sqlite` and each of its sidecars must be absent or a regular
file in `.benchhand/`, never a link, checked and opened under the folder's open gate, shared. Contention leaves the
journal busy and the handoff for the next open; another failure turns the journal off for the session with its
reason, so a keyed start is refused rather than run again without its claim."""

from __future__ import annotations

import os
import sqlite3
import stat
from collections.abc import Callable
from contextlib import AbstractContextManager, suppress
from pathlib import Path
from urllib.parse import quote

from benchhand_contracts import Finding

from benchhand_core.jobs.journal import (
    DAMAGED_CODES,
    JournalOffReason,
    JournalUnavailable,
    failure_of,
    primary_code,
)
from benchhand_core.jobs.paths import LEGACY_STATE_DATABASE, LEGACY_STATE_NAME
from benchhand_core.record.finding import info

__all__ = ["HANDED_OFF", "JOURNAL_RESET", "LegacyJobs", "handed_off", "open_legacy"]

HANDED_OFF = 2
"""`jobs.sqlite`'s `user_version` once the handoff is done. 1 is a file an earlier build of M3.7 made, 0 a new one."""
JOURNAL_RESET = "jobs.journal_reset"
_SUFFIXES = ("", "-wal", "-shm", "-journal")
_BATCH = 256
_COLUMNS = "job_id, claim_key, status, finished_at, entry"


def handed_off(connection: sqlite3.Connection) -> bool:
    """Whether `jobs.sqlite` on `connection` holds the handoff's mark."""
    return int(connection.execute("PRAGMA user_version").fetchone()[0]) >= HANDED_OFF


class LegacyJobs:
    """A read transaction on the state database, held from before the jobs transaction begins to its end."""

    def __init__(self, connection: sqlite3.Connection | None) -> None:
        self._connection = connection

    def copy_into(self, jobs: sqlite3.Connection, registered: list[str]) -> Finding | None:
        """Copy every row of the state database's `jobs` table, defined as `registered`, into `jobs`, inside the
        caller's transaction there; the finding when damage stopped the read. A row `jobs` already holds by its
        id or its claim is passed over."""
        if self._connection is None:
            return None
        try:
            if _statements(self._connection) != registered:
                return None
            cursor = self._connection.execute(f"SELECT {_COLUMNS} FROM main.jobs")  # noqa: S608 - fixed names
        except sqlite3.Error as error:
            return _damaged(error)
        while True:
            try:
                batch = cursor.fetchmany(_BATCH)
            except sqlite3.Error as error:
                return _damaged(error)
            if not batch:
                return None
            jobs.executemany(f"INSERT OR IGNORE INTO main.jobs ({_COLUMNS}) VALUES (?, ?, ?, ?, ?)", batch)  # noqa: S608

    def close(self) -> None:
        if self._connection is not None:
            _close_as_found(self._connection)
            self._connection = None


def open_legacy(
    folder: Path, wait_s: float, shared_gate: Callable[[], AbstractContextManager[object]]
) -> LegacyJobs:
    """The state database in `folder`, read-only in a read transaction, or one that hands off nothing when it is
    absent or damaged; damage is reported by `copy_into`'s caller only through a read that fails. The checks and
    the open run under `shared_gate`. Raises the journal's error otherwise."""
    with shared_gate():
        if not _present(folder):
            return LegacyJobs(None)
        database = folder / LEGACY_STATE_NAME
        try:
            connection = sqlite3.connect(
                f"file:{quote(os.fsdecode(database))}?mode=ro", uri=True, timeout=wait_s, isolation_level=None
            )
        except sqlite3.Error as error:
            _raise_unless_damage(error)
            return _Unreadable()
        try:
            with suppress(sqlite3.Error):
                connection.setconfig(sqlite3.SQLITE_DBCONFIG_NO_CKPT_ON_CLOSE, True)
            # The read transaction starts at its first read, here, under the gate: it opens the WAL beside the file.
            connection.execute("BEGIN")
            connection.execute("SELECT count(*) FROM sqlite_schema").fetchone()
        except sqlite3.Error as error:
            _close_as_found(connection)
            _raise_unless_damage(error)
            return _Unreadable()
        return LegacyJobs(connection)


class _Unreadable(LegacyJobs):
    """A state database whose damage stops it being read at all."""

    def __init__(self) -> None:
        super().__init__(None)

    def copy_into(self, jobs: sqlite3.Connection, registered: list[str]) -> Finding | None:
        return _lost_to_damage()


def _present(folder: Path) -> bool:
    """Whether `state.sqlite` is in `folder`. It and each sidecar must be absent or a regular file, never a link."""
    found = False
    for suffix in _SUFFIXES:
        try:
            mode = os.lstat(folder / (LEGACY_STATE_NAME + suffix)).st_mode
        except FileNotFoundError:
            continue
        except OSError:
            raise JournalUnavailable(JournalOffReason.cannot_open) from None
        if stat.S_ISLNK(mode):
            raise JournalUnavailable(JournalOffReason.unsafe_file)
        if not stat.S_ISREG(mode):
            raise JournalUnavailable(JournalOffReason.cannot_open)
        found = found or suffix == ""
    return found


def _statements(connection: sqlite3.Connection) -> list[str]:
    rows = connection.execute(
        "SELECT sql FROM sqlite_schema WHERE tbl_name = 'jobs' COLLATE NOCASE AND sql IS NOT NULL"
    )
    return sorted(sql for (sql,) in rows)


def _raise_unless_damage(error: sqlite3.Error) -> None:
    if primary_code(error) not in DAMAGED_CODES:
        raise failure_of(error, opening=True) from None


def _damaged(error: sqlite3.Error) -> Finding:
    _raise_unless_damage(error)
    return _lost_to_damage()


def _lost_to_damage() -> Finding:
    message = (
        f"{LEGACY_STATE_DATABASE} is damaged, so the job journal couldn't take over all the jobs it held; "
        "the file keeps them."
    )
    return info(JOURNAL_RESET, LEGACY_STATE_DATABASE, message)


def _close_as_found(connection: sqlite3.Connection) -> None:
    with suppress(sqlite3.Error):
        connection.setconfig(sqlite3.SQLITE_DBCONFIG_NO_CKPT_ON_CLOSE, True)
    connection.close()
