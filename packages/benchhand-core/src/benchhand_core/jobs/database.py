# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The jobs journal's own SQLite file, `.benchhand/jobs.sqlite` (design-v8.7 §13 `jobs/`, §19 INV-8, INV-11; M3.7).

The journal no longer shares spec 003's state database: SQLite stays for jobs only (RC-15), in a file of its own that
holds the `jobs` table alone. The rules of that database that the journal relies on move here with it:

- **WAL.** The file is opened by its path in WAL mode, with `synchronous=FULL`, so a committed start survives a power
  cut too (spec 004 FR-004). Each journal write is one `BEGIN IMMEDIATE` transaction with a bounded busy wait
  (journal.py): SQLite's own write lock serialises the journal, and no write takes the project lock (INV-11).
- **A kept table.** A file without a `jobs` table gets one. A `jobs` table whose statements differ from
  `JOBS_STATEMENTS`, a schema change, is never dropped: the file is kept as it is and the journal is off for the
  session with `schema_mismatch` (spec 003 FR-040, FR-041).
- **Damage.** A file SQLite reports corrupt or not a database, a `quick_check` that fails, or sidecars left without
  their database are moved aside to `jobs.sqlite.corrupt-<UTC stamp>`, with each sidecar under its own suffix, and a
  fresh journal starts. The move runs only under the project lock (`storage.lock`'s store lock, which the caller
  names as `project_lock`), after the file is diagnosed again under it, and only while no other connection holds the
  file. Nothing is deleted. A lock held past its bound leaves the file in place and the journal busy; a database with
  no project lock to take is off for the session with `torn`, never moved.
- **Off with a reason.** A read-only file or folder, an unsafe file, a schema mismatch, or a file that can't be
  opened turns the journal off for the session with that reason (`JournalOffReason`); jobs still run, from memory
  (spec 004 FR-007).
- **Containment.** `.benchhand` must be a folder, not a link, and `jobs.sqlite` and each of its sidecars, `-wal`,
  `-shm` and `-journal`, must be absent or a regular file there, never a link: SQLite opens only those entries, so
  each resolves inside `.benchhand/`. A link is `unsafe_file`, and another kind of entry, such as a FIFO, is
  `cannot_open`, before any open.

Threat model (ADR-0026): honest mistakes, crashes and ordinary concurrent opens; no owner, mode or identity checks."""

from __future__ import annotations

import errno
import os
import re
import sqlite3
import stat
import time
from collections.abc import Callable, Iterator
from contextlib import AbstractContextManager, contextmanager, suppress
from datetime import UTC, datetime
from functools import cache
from pathlib import Path
from urllib.parse import quote

from benchhand_contracts import Finding

from benchhand_core.jobs.journal import (
    DAMAGED_CODES,
    JournalBusy,
    JournalOffReason,
    JournalUnavailable,
    failure_of,
    primary_code,
)
from benchhand_core.jobs.paths import DATABASE_NAME, JOBS_DATABASE, STATE_FOLDER
from benchhand_core.record.finding import info
from benchhand_core.storage.atomic import rename_new, sync_folder
from benchhand_core.storage.lock import StorageBusyError

__all__ = [
    "JOBS_STATEMENTS",
    "JOURNAL_RESET",
    "SIDECARS",
    "JobsDatabaseFile",
    "LockHold",
]

JOBS_STATEMENTS = (
    "CREATE TABLE jobs (job_id TEXT PRIMARY KEY NOT NULL, claim_key TEXT UNIQUE,"
    " status TEXT NOT NULL, finished_at TEXT, entry TEXT NOT NULL) STRICT",
    "CREATE INDEX jobs_finished ON jobs (status, finished_at)",
)
"""The `jobs` table and its index. The table is kept: a file that defines it otherwise is never changed."""
SIDECARS = ("-wal", "-shm", "-journal")
"""The files SQLite keeps beside `jobs.sqlite`, by suffix."""
JOURNAL_RESET = "jobs.journal_reset"
LockHold = Callable[[], AbstractContextManager[object]]
"""How to take the project lock: a call that returns its context manager, which raises `StorageBusyError` past the
lock's bound. A caller that already holds the lock passes `contextlib.nullcontext`."""

# A STRICT table refuses a value of another storage type, such as a BLOB claim beside a TEXT one, which UNIQUE and
# every lookup would treat as a different key. SQLite has it since 3.37.0.
_STRICT_SINCE = (3, 37, 0)
_KEPT_STAMP = "%Y%m%dT%H%M%SZ"
_NEW_FILE_MODE = 0o666  # narrowed by the umask, as any file the user's tools create
# Fixed bounds, not settings: the integrity check's deadline, past which the journal is busy and the file stays, and
# its page budget (65,536 pages, 256 MiB at SQLite's 4 KiB default page), past which the check is skipped.
_QUICK_CHECK_S = 10.0
_QUICK_CHECK_MAX_PAGES = 65_536
_PROGRESS_STEPS = 100
_READ_ONLY_ERRNOS = frozenset({errno.EACCES, errno.EPERM, errno.EROFS})


class _Damaged(Exception):
    """Positive evidence that the file is damaged: what a move-aside needs."""


class JobsDatabaseFile:
    """`.benchhand/jobs.sqlite` below `project_root`, as the journal's `JobsDatabase` (the module's rules).
    `project_lock` takes the project lock for a move-aside of a damaged file; with none, a damaged file turns the
    journal off and is never moved."""

    def __init__(self, project_root: Path, *, project_lock: LockHold | None = None) -> None:
        self._root = Path(os.path.abspath(project_root))
        self._lock = project_lock
        self._findings: list[Finding] = []

    @property
    def path(self) -> Path:
        """The database's path."""
        return self._root / JOBS_DATABASE

    def take_findings(self) -> tuple[Finding, ...]:
        taken, self._findings = tuple(self._findings), []
        return taken

    def connect(self, wait_ms: int) -> sqlite3.Connection:
        if sqlite3.sqlite_version_info < _STRICT_SINCE:
            raise JournalUnavailable(JournalOffReason.sqlite_too_old)
        folder = _machine_folder(self._root)
        try:
            return _attempt(folder, wait_ms / 1000)
        except _Damaged:
            return self._reset(wait_ms / 1000)

    def _reset(self, wait_s: float) -> sqlite3.Connection:
        """Under the project lock: the folder and the file checked again, since another opener may have reset it
        first, then a file still damaged moved aside and a fresh one opened."""
        if self._lock is None:
            raise JournalUnavailable(JournalOffReason.torn)
        try:
            with self._lock():
                folder = _machine_folder(self._root)
                try:
                    return _attempt(folder, wait_s)
                except _Damaged:
                    pass
                with _held_file(folder / DATABASE_NAME, wait_s) as jobs:
                    kept = _move_aside(folder)
                if jobs is not False:
                    self._findings.append(_reset_finding(kept, jobs))
                try:
                    return _attempt(folder, wait_s)
                except _Damaged:
                    raise JournalUnavailable(JournalOffReason.torn) from None
        except StorageBusyError:
            raise JournalBusy() from None
        except OSError:  # a lock that can't be taken at all: the damaged file stays where it is
            raise JournalUnavailable(JournalOffReason.torn) from None


def _reset_finding(kept: str, held: bool | None) -> Finding:
    """What a move-aside lost to the journal: `held` is True when the moved file held jobs, None when that couldn't
    be checked."""
    if held is None:
        message = f"The jobs in {JOBS_DATABASE} couldn't be checked; {kept} keeps whatever it held."
    else:
        message = f"{JOBS_DATABASE} held jobs; the job journal lost them, and {kept} keeps them."
    return info(JOURNAL_RESET, JOBS_DATABASE, message)


def _os_off(error: OSError) -> JournalUnavailable:
    reason = JournalOffReason.read_only if error.errno in _READ_ONLY_ERRNOS else JournalOffReason.cannot_open
    return JournalUnavailable(reason)


def _machine_folder(root: Path) -> Path:
    """`.benchhand` below `root`, created when absent: a folder, never a link."""
    folder = root / STATE_FOLDER
    try:
        os.mkdir(folder)
    except FileExistsError:
        pass
    except OSError as error:
        raise _os_off(error) from None
    try:
        info_ = os.lstat(folder)
    except OSError as error:
        raise _os_off(error) from None
    if stat.S_ISLNK(info_.st_mode):
        raise JournalUnavailable(JournalOffReason.unsafe_file)
    if not stat.S_ISDIR(info_.st_mode):  # a file in its place: the folder can't be created
        raise JournalUnavailable(JournalOffReason.cannot_open)
    return folder


def _present(folder: Path) -> dict[str, bool]:
    """Each of the database's names in `folder`, by suffix, and whether it is there. An entry that is a link or
    a link is `unsafe_file`, since SQLite would open what it leads to, and any other entry that isn't a regular
    file, such as a FIFO SQLite would block on, is `cannot_open`."""
    found: dict[str, bool] = {}
    for suffix in ("", *SIDECARS):
        try:
            mode = os.lstat(folder / (DATABASE_NAME + suffix)).st_mode
        except FileNotFoundError:
            found[suffix] = False
            continue
        except OSError as error:
            raise _os_off(error) from None
        if stat.S_ISLNK(mode):
            raise JournalUnavailable(JournalOffReason.unsafe_file)
        if not stat.S_ISREG(mode):
            raise JournalUnavailable(JournalOffReason.cannot_open)
        found[suffix] = True
    return found


def _attempt(folder: Path, wait_s: float) -> sqlite3.Connection:
    """One checked open and its preparation. Raises `_Damaged` only on positive evidence of damage."""
    present = _present(folder)
    if not present[""] and any(present[suffix] for suffix in SIDECARS):
        raise _Damaged  # a move-aside cut short, or a database deleted by hand: never open beside a stale WAL
    connection = _connected(folder / DATABASE_NAME, wait_s)
    try:
        _prepare(connection)
    except sqlite3.Error as error:
        _close_as_found(connection)
        raise _mapped(error) from None
    except BaseException:
        _close_as_found(connection)
        raise
    return connection


def _mapped(error: sqlite3.Error) -> Exception:
    """`_Damaged` for a corrupt or not-a-database error, else the journal's error for it."""
    if primary_code(error) in DAMAGED_CODES:
        return _Damaged()
    return failure_of(error, opening=True)


def _connected(path: Path, wait_s: float) -> sqlite3.Connection:
    """The database at `path`, by its path, in WAL mode and autocommit, waiting up to `wait_s` for a lock. The file
    is created first and opened read-write, never through a link, since SQLite's `mode=rw` falls back to read-only
    on a write-protected file."""
    try:
        os.close(
            os.open(
                path, os.O_RDWR | os.O_CREAT | os.O_NOFOLLOW | os.O_NONBLOCK | os.O_CLOEXEC, _NEW_FILE_MODE
            )
        )
    except OSError as error:
        raise (
            JournalUnavailable(JournalOffReason.unsafe_file) if error.errno == errno.ELOOP else _os_off(error)
        ) from None
    try:
        connection = sqlite3.connect(
            f"file:{quote(os.fsdecode(path))}?mode=rw",
            uri=True,
            timeout=wait_s,
            isolation_level=None,
            check_same_thread=False,  # the job service calls its journal from any thread, under its own lock
        )
    except sqlite3.Error as error:
        raise _mapped(error) from None
    try:
        if connection.execute("PRAGMA journal_mode=WAL").fetchone()[0] != "wal":
            raise JournalUnavailable(JournalOffReason.cannot_open)
    except sqlite3.Error as error:
        _close_as_found(connection)
        raise _mapped(error) from None
    except BaseException:
        _close_as_found(connection)
        raise
    return connection


def _close_as_found(connection: sqlite3.Connection) -> None:
    """Close without the checkpoint SQLite makes at a last close, so a file that failed its open, and its WAL, stay
    as they were found for a move-aside to keep."""
    with suppress(sqlite3.Error):
        connection.setconfig(sqlite3.SQLITE_DBCONFIG_NO_CKPT_ON_CLOSE, True)
    connection.close()


def _prepare(connection: sqlite3.Connection) -> None:
    """The integrity check, then the `jobs` table settled in one write that also proves the file writable."""
    _quick_check(connection)
    connection.execute("BEGIN IMMEDIATE")
    try:
        found = _stored_statements(connection)
        if not found:
            for statement in JOBS_STATEMENTS:
                connection.execute(statement)
        elif found != _registered_form():
            raise JournalUnavailable(JournalOffReason.schema_mismatch)
        # A write even when the table is there, so a file that can't be written is found here.
        connection.execute("PRAGMA user_version = 1")
        connection.execute("COMMIT")
    finally:
        if connection.in_transaction:
            connection.execute("ROLLBACK")
    connection.execute("PRAGMA synchronous=FULL")


def _quick_check(connection: sqlite3.Connection) -> None:
    """`PRAGMA quick_check`, skipped past the page budget. A check past its deadline leaves the file and the
    journal busy; a check that fails is `_Damaged`, which the reset checks once more under the project lock on a
    fresh connection before it moves anything."""
    if connection.execute("PRAGMA page_count").fetchone()[0] > _QUICK_CHECK_MAX_PAGES:
        return
    deadline = time.monotonic() + _QUICK_CHECK_S
    connection.set_progress_handler(lambda: time.monotonic() > deadline, _PROGRESS_STEPS)
    try:
        rows = connection.execute("PRAGMA quick_check").fetchall()
    finally:
        connection.set_progress_handler(None, 0)
    if time.monotonic() > deadline:
        raise JournalBusy()
    if rows != [("ok",)]:
        raise _Damaged


def _stored_statements(connection: sqlite3.Connection) -> list[str]:
    """The statements the file holds for `jobs` and its indexes, sorted; empty when it has none. SQLite matches
    table names without regard to case, so a `Jobs` table is the `jobs` table."""
    rows = connection.execute(
        "SELECT sql FROM sqlite_schema WHERE tbl_name = 'jobs' COLLATE NOCASE AND sql IS NOT NULL"
    )
    return sorted(sql for (sql,) in rows)


@cache
def _registered_form() -> list[str]:
    """`JOBS_STATEMENTS` as SQLite stores them, read back from a scratch database, so the table compares equal to
    its own definition whatever SQLite trims from the text."""
    scratch = sqlite3.connect(":memory:")
    try:
        for statement in JOBS_STATEMENTS:
            scratch.execute(statement)
        return _stored_statements(scratch)
    finally:
        scratch.close()


@contextmanager
def _held_file(database: Path, wait_s: float) -> Iterator[bool | None]:
    """Before a move-aside: `BEGIN EXCLUSIVE` on the damaged file, held until the move is done, and whether its
    `jobs` table held a row. Another connection holding the file is `JournalBusy`, so the file stays. True when a
    row is found, False when there is no file or no row, None when the damage leaves it unknown."""
    if not os.path.lexists(database):
        yield False
        return
    try:
        connection = sqlite3.connect(
            f"file:{quote(os.fsdecode(database))}?mode=rw", uri=True, timeout=wait_s, isolation_level=None
        )
    except sqlite3.Error as error:
        _raise_unless_damage(error)
        yield None
        return
    try:
        yield _exclusive_jobs(connection)
    finally:
        _close_as_found(connection)


def _exclusive_jobs(connection: sqlite3.Connection) -> bool | None:
    try:
        # Schema entries past a truncated file's end are passed over, so a `jobs` table on intact pages is found.
        connection.execute("PRAGMA writable_schema = ON")
        connection.execute("BEGIN EXCLUSIVE")
    except sqlite3.Error as error:
        _raise_unless_damage(error)
        return None
    try:
        return connection.execute("SELECT 1 FROM main.jobs NOT INDEXED LIMIT 1").fetchone() is not None
    except sqlite3.Error:
        return None


def _raise_unless_damage(error: sqlite3.Error) -> None:
    if primary_code(error) not in DAMAGED_CODES:
        raise failure_of(error, opening=True) from None


def _move_aside(folder: Path) -> str:
    """Rename the database and each sidecar in `folder` to `jobs.sqlite.corrupt-<UTC stamp>`, each sidecar with its
    own suffix, and return that name. The database goes first, so a move cut short leaves sidecars without their
    file, which the next open moves after it, never a live file without its WAL. Nothing is deleted, and a name
    already taken moves nothing more and leaves the journal off. Sidecars left without their database go after the
    newest kept copy that lacks them, so a copy whose move a kill cut short is whole again."""
    kept = _kept_name(folder)
    for suffix in ("", *SIDECARS):
        source, target = folder / (DATABASE_NAME + suffix), folder / (kept + suffix)
        try:
            _rename_new(source, target)
        except FileNotFoundError:
            continue
        except OSError:
            raise JournalUnavailable(JournalOffReason.cannot_open) from None
    with suppress(OSError):
        sync_folder(folder)
    return kept


def _kept_name(folder: Path) -> str:
    """The kept name for what `folder` holds now: a fresh stamp while the database is there, else the newest kept
    copy that has the database but lacks one of the sidecars present, or a fresh stamp when none does."""
    fresh = f"{DATABASE_NAME}.corrupt-{datetime.now(UTC).strftime(_KEPT_STAMP)}"
    if os.path.lexists(folder / DATABASE_NAME):
        return fresh
    present = [suffix for suffix in SIDECARS if os.path.lexists(folder / (DATABASE_NAME + suffix))]
    stamped = re.compile(re.escape(DATABASE_NAME) + r"\.corrupt-\d{8}T\d{6}Z")
    try:
        copies = sorted((name for name in os.listdir(folder) if stamped.fullmatch(name)), reverse=True)
    except OSError:
        return fresh
    for copy in copies:
        if all(not os.path.lexists(folder / (copy + suffix)) for suffix in present):
            return copy
    return fresh


def _rename_new(source: Path, target: Path) -> None:
    """`source` to `target`, never over anything there. Where the system has no no-replace rename, a target that
    exists is refused before a plain rename; the caller holds the project lock."""
    if not os.path.lexists(source):
        raise FileNotFoundError(errno.ENOENT, os.strerror(errno.ENOENT), str(source))
    if rename_new(source, target):
        return
    if os.path.lexists(target):
        raise FileExistsError(errno.EEXIST, os.strerror(errno.EEXIST), str(target))
    os.rename(source, target)
