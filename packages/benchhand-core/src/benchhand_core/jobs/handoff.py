# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The one handoff of the jobs journal from spec 003's `.benchhand/state.sqlite` to `.benchhand/jobs.sqlite`
(design-v8.7 §13 `jobs/`; M3.7).

Before M3.7 the journal was the `jobs` table of the state database, so a project a supported benchhand used may hold
its finished jobs and their idempotency claims there, committed to the file or still in its WAL. The first open of
`jobs.sqlite` takes them over, in the same `BEGIN IMMEDIATE` transaction that settles its `jobs` table, and marks the
file handed off with `PRAGMA user_version = 2` in that transaction. A kill before the commit leaves neither the rows
nor the mark, so the next open does the handoff again. Two openers at once are serialised by that transaction: the
second finds the mark and copies nothing.

The decision outlives the file. Once the transaction commits, the marker `.benchhand/jobs.handoff` beside it records
the identity of the `state.sqlite` handed off: its device, inode, size and modification time, in one line, written
whole and synced. A reset moves `jobs.sqlite` aside but leaves the marker, so the fresh journal never takes the same
jobs again: the journal may have pruned some of them since, and a claim taken again would replay a job whose kept
result is gone. The handoff runs only when neither the file's mark nor a marker of the same file, by device and inode,
is there; the size and the time are kept for the record, since spec 003 still writes `state.sqlite`'s other tables.
A file that holds the mark and no matching marker, from a kill between the commit and the marker, gets its marker at
its next open. A marker that can't be read as such a line hands off nothing and is reported with `jobs.journal_reset`,
since the jobs it may have retired can't be told apart: `state.sqlite` keeps them.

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
import re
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
from benchhand_core.jobs.paths import HANDOFF_NAME, JOBS_HANDOFF, LEGACY_STATE_DATABASE, LEGACY_STATE_NAME
from benchhand_core.record.finding import info
from benchhand_core.storage.atomic import write_atomic

__all__ = ["HANDED_OFF", "JOURNAL_RESET", "LegacyJobs", "handed_off", "open_legacy"]

HANDED_OFF = 2
"""`jobs.sqlite`'s `user_version` once the handoff is done. 1 is a file an earlier build of M3.7 made, 0 a new one."""
JOURNAL_RESET = "jobs.journal_reset"
_SUFFIXES = ("", "-wal", "-shm", "-journal")
_BATCH = 256
_COLUMNS = "job_id, claim_key, status, finished_at, entry"
_MARKER_MAX_BYTES = 128  # four integers and their separators
_MARKER = re.compile(rb"([0-9]{1,20}) ([0-9]{1,20}) ([0-9]{1,20}) ([0-9]{1,20})\n")
_MARKER_FLAGS = os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK | os.O_CLOEXEC
_Identity = tuple[int, int, int, int]


class _MarkerUnreadable(Exception):
    """A marker that is there but can't be read as one line of four integers, or isn't a regular file."""


def handed_off(connection: sqlite3.Connection) -> bool:
    """Whether `jobs.sqlite` on `connection` holds the handoff's mark."""
    return int(connection.execute("PRAGMA user_version").fetchone()[0]) >= HANDED_OFF


class LegacyJobs:
    """A read transaction on the state database, held from before the jobs transaction begins to its end."""

    def __init__(self, connection: sqlite3.Connection | None, identity: _Identity | None = None) -> None:
        self._connection = connection
        self._identity = identity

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

    def mark(self, folder: Path) -> None:
        """Once the jobs transaction has committed: the marker written with the state database's identity, when it
        has none of this file. Raises OSError when it can't be written."""
        if self._identity is not None:
            write_atomic(folder / HANDOFF_NAME, " ".join(map(str, self._identity)).encode() + b"\n")

    def close(self) -> None:
        if self._connection is not None:
            _close_as_found(self._connection)
            self._connection = None


def open_legacy(
    folder: Path, wait_s: float, shared_gate: Callable[[], AbstractContextManager[object]], *, copy: bool
) -> LegacyJobs:
    """The state database in `folder`, read-only in a read transaction, when `copy` says `jobs.sqlite` holds no mark
    and no marker of this state database is there. Otherwise one that copies nothing, and marks the file when it
    holds the mark but the marker is missing or names another file. It hands off nothing when the state database is
    absent or damaged; damage is reported by `copy_into`'s caller only through a read that fails, and a marker that
    can't be read, when the handoff would run, by `copy_into`. The checks and the open run under `shared_gate`.
    Raises the journal's error otherwise."""
    with shared_gate():
        try:
            marked = _marked(folder)
        except _MarkerUnreadable:
            return _MarkerLost() if copy else LegacyJobs(None)
        try:
            identity = _identity(folder)
        except JournalUnavailable:
            if copy:
                raise
            return LegacyJobs(None)  # a marked file reads nothing of a state database it can't use
        if identity is None or marked == identity[:2]:
            return LegacyJobs(None)
        if not copy:
            return LegacyJobs(None, identity)
        return _opened(folder / LEGACY_STATE_NAME, wait_s, identity)


def _opened(database: Path, wait_s: float, identity: _Identity) -> LegacyJobs:
    try:
        connection = sqlite3.connect(
            f"file:{quote(os.fsdecode(database))}?mode=ro", uri=True, timeout=wait_s, isolation_level=None
        )
    except sqlite3.Error as error:
        _raise_unless_damage(error)
        return _Unreadable(identity)
    try:
        with suppress(sqlite3.Error):
            connection.setconfig(sqlite3.SQLITE_DBCONFIG_NO_CKPT_ON_CLOSE, True)
        # The read transaction starts at its first read, here, under the gate: it opens the WAL beside the file.
        connection.execute("BEGIN")
        connection.execute("SELECT count(*) FROM sqlite_schema").fetchone()
    except sqlite3.Error as error:
        _close_as_found(connection)
        _raise_unless_damage(error)
        return _Unreadable(identity)
    return LegacyJobs(connection, identity)


def _identity(folder: Path) -> _Identity | None:
    """The state database's device, inode, size and modification time, in nanoseconds; None when it is absent."""
    if not _present(folder):
        return None
    try:
        found = os.lstat(folder / LEGACY_STATE_NAME)
    except FileNotFoundError:
        return None
    except OSError:
        raise JournalUnavailable(JournalOffReason.cannot_open) from None
    return found.st_dev, found.st_ino, found.st_size, found.st_mtime_ns


def _marked(folder: Path) -> tuple[int, int] | None:
    """The device and inode the marker in `folder` records; None when there is no marker. Raises
    `_MarkerUnreadable` for one that is a link, not a regular file, over its cap, or not one line of four integers."""
    try:
        fd = os.open(folder / HANDOFF_NAME, _MARKER_FLAGS)
    except FileNotFoundError:
        return None
    except OSError:
        raise _MarkerUnreadable from None
    try:
        if not stat.S_ISREG(os.fstat(fd).st_mode):
            raise _MarkerUnreadable
        data = os.read(fd, _MARKER_MAX_BYTES + 1)
    except OSError:
        raise _MarkerUnreadable from None
    finally:
        os.close(fd)
    found = _MARKER.fullmatch(data)
    if found is None:
        raise _MarkerUnreadable
    return int(found[1]), int(found[2])


class _Unreadable(LegacyJobs):
    """A state database whose damage stops it being read at all."""

    def __init__(self, identity: _Identity) -> None:
        super().__init__(None, identity)

    def copy_into(self, jobs: sqlite3.Connection, registered: list[str]) -> Finding | None:
        return _lost_to_damage()


class _MarkerLost(LegacyJobs):
    """A handoff that would run beside a marker that can't be read: nothing is copied, since the jobs the journal
    retired since an earlier handoff can't be told apart, and the marker is left as it is."""

    def __init__(self) -> None:
        super().__init__(None)

    def copy_into(self, jobs: sqlite3.Connection, registered: list[str]) -> Finding | None:
        message = (
            f"{JOBS_HANDOFF} can't be read, so the job journal didn't take over the jobs {LEGACY_STATE_DATABASE} "
            "holds, which it may have handed off and retired already; the file keeps them."
        )
        return info(JOURNAL_RESET, JOBS_HANDOFF, message)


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
