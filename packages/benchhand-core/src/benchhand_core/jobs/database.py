# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The jobs journal's own SQLite file, `.benchhand/jobs.sqlite` (design-v8.7 §13 `jobs/`, §19 INV-8, INV-11; M3.7).

The journal no longer shares spec 003's state database: SQLite stays for jobs only (RC-15), in a file of its own that
holds the `jobs` table and, beside it, the journal's `job_admissions`, the order it admitted the rows in, which the
journal creates itself (journal.py). The rules of that database that the journal relies on move here with it:

- **WAL.** The file is opened by its path in WAL mode, with `synchronous=FULL`, so a committed start survives a power
  cut too (spec 004 FR-004). Each journal write is one `BEGIN IMMEDIATE` transaction with a bounded busy wait
  (journal.py): SQLite's own write lock serialises the journal, and no write takes the project lock (INV-11).
- **A kept table.** A file without a `jobs` table gets one. A `jobs` table whose statements differ from
  `JOBS_STATEMENTS`, a schema change, is never dropped: the file is kept as it is and the journal is off for the
  session with `schema_mismatch` (spec 003 FR-040, FR-041).
- **The handoff.** The first open takes over the jobs that spec 003's `state.sqlite` holds, in the transaction that
  settles the table (handoff.py).
- **The open gate.** Every opener checks the names and opens the file under the open gate, `flock` on `.benchhand/`
  shared, and a reset holds it exclusively while it diagnoses the file again, moves it and opens the fresh one, so no
  opener checks or opens a name while a reset moves it. It is the gate spec 003's state database takes on the same
  folder. Journal writes never take it; it is waited for up to the open's busy wait, then the journal is busy.
- **Damage.** A file SQLite reports corrupt or not a database, a `quick_check` that fails again on a fresh connection
  under the project lock and whose file then reads back whole, or sidecars left without their database are moved
  aside to `jobs.sqlite.corrupt-<UTC stamp>`, with each sidecar under its own suffix, and a fresh journal starts. The
  move runs only under the project lock (`storage.lock`'s store lock, which the caller names as `project_lock`) and
  the open gate, and only while no other connection has the file open: it holds the file in SQLite's exclusive locking
  mode, which an idle WAL connection or a reader also refuses. Every destination is checked before the first rename.
  Nothing is deleted. A lock held past its bound, or a file another connection holds, leaves the file in place and the
  journal busy; a database with no project lock to take is off for the session with `torn`, never moved. A reset, or
  the end of one a kill cut short, that lost jobs reports them with `jobs.journal_reset`.
- **The reset's intent.** Before its first rename a reset writes `.benchhand/jobs.reset`, the kept name, whole and
  synced, and removes it only once it has reported what the kept copy holds and a fresh journal is open. An opener
  that finds it takes the reset path: the renames a kill cut short are finished, the copy's jobs reported, and only
  then the intent removed, so a kill after the last rename, with no sidecar left live, still reports the lost claims.
  An intent whose copy was never made is removed, and one that can't be read is reported.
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
import fcntl
import os
import re
import sqlite3
import stat
import time
from collections.abc import Callable, Iterator
from contextlib import AbstractContextManager, contextmanager, nullcontext, suppress
from datetime import UTC, datetime
from functools import cache, partial
from pathlib import Path
from urllib.parse import quote

from benchhand_contracts import Finding

from benchhand_core.jobs.handoff import HANDED_OFF, JOURNAL_RESET, LegacyJobs, handed_off, open_legacy
from benchhand_core.jobs.journal import (
    DAMAGED_CODES,
    JournalBusy,
    JournalError,
    JournalOffReason,
    JournalUnavailable,
    failure_of,
    primary_code,
)
from benchhand_core.jobs.paths import DATABASE_NAME, JOBS_DATABASE, JOBS_RESET, RESET_NAME, STATE_FOLDER
from benchhand_core.record.finding import info
from benchhand_core.storage.atomic import rename_new, sync_folder, write_atomic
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
LockHold = Callable[[], AbstractContextManager[object]]
"""How to take the project lock: a call that returns its context manager, which raises `StorageBusyError` past the
lock's bound. A caller that already holds the lock passes `contextlib.nullcontext`."""
_Gate = Callable[[], AbstractContextManager[object]]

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
# The most a damage confirmation reads of `jobs.sqlite`: a longer file whose check fails is left in place, off.
_CONFIRM_READ_MAX_BYTES = 64 << 20
_READ_CHUNK = 1 << 20
_GATE_POLL_S = 0.01
_SQLITE_HEADER = b"SQLite format 3\x00"
_FOLDER_FLAGS = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW | os.O_CLOEXEC
_READ_FLAGS = os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK | os.O_CLOEXEC
_KEPT = re.compile(re.escape(DATABASE_NAME) + r"\.corrupt-[0-9]{8}T[0-9]{6}Z")
_INTENT_MAX_BYTES = 128  # one kept name and its newline
_READ_ONLY_ERRNOS = frozenset({errno.EACCES, errno.EPERM, errno.EROFS})


class _Damaged(Exception):
    """Positive evidence that the file is damaged: what a move-aside needs."""


class _CheckFailed(_Damaged):
    """A `quick_check` that returned diagnostics: damage only once the file reads back whole, since SQLite reports
    some read failures as diagnostic rows."""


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
            return _attempt(folder, wait_ms / 1000, self._findings)
        except _Damaged:
            return self._reset(wait_ms / 1000)

    def _reset(self, wait_s: float) -> sqlite3.Connection:
        """Under the project lock, then the open gate held exclusively: the folder and the file checked again, since
        another opener may have reset it first, then a file still damaged moved aside and a fresh one opened."""
        if self._lock is None:
            raise JournalUnavailable(JournalOffReason.torn)
        try:
            with self._lock():
                folder = _machine_folder(self._root)
                with _gate(folder, fcntl.LOCK_EX, wait_s):
                    return _reset_gated(folder, wait_s, self._findings)
        except StorageBusyError:
            raise JournalBusy() from None
        except OSError:  # a lock that can't be taken at all: the damaged file stays where it is
            raise JournalUnavailable(JournalOffReason.torn) from None


def _reset_gated(folder: Path, wait_s: float, findings: list[Finding]) -> sqlite3.Connection:
    """The reset's diagnosis and move, the caller holding the project lock and the open gate, exclusive. A reset
    whose intent is there, and whose kept copy is, is finished first, from that copy."""
    kept = _intent(folder, findings)
    if kept is not None and os.path.lexists(folder / kept):
        return _finish_reset(folder, kept, wait_s, findings)
    _clear_intent(folder)  # none, or one whose renames never began: the file is where it was
    try:
        return _attempt(folder, wait_s, findings, gate_held=True)
    except _CheckFailed:
        _confirm_readable(folder / DATABASE_NAME)
    except _Damaged:
        pass
    with _held_file(folder / DATABASE_NAME, wait_s) as jobs:
        kept, completed = _move_aside(folder)
    if completed:  # the end of a move a kill cut short: the copy it made whole holds what the journal lost
        jobs = _kept_jobs(folder / kept, wait_s)
    if jobs is not False:
        findings.append(_reset_finding(kept, jobs))
    return _fresh(folder, wait_s, findings)


def _finish_reset(folder: Path, kept: str, wait_s: float, findings: list[Finding]) -> sqlite3.Connection:
    """The end of a reset a kill cut short after its first rename: the sidecars it left without their database moved
    after `kept`, unless a fresh journal is there already, then the jobs `kept` holds reported, then the fresh
    journal opened and the intent removed."""
    if not os.path.lexists(folder / DATABASE_NAME):
        _rename_all(folder, kept)
    jobs = _kept_jobs(folder / kept, wait_s)
    if jobs is not False:
        findings.append(_reset_finding(kept, jobs))
    return _fresh(folder, wait_s, findings)


def _fresh(folder: Path, wait_s: float, findings: list[Finding]) -> sqlite3.Connection:
    """The fresh journal after a move-aside, then the reset's intent removed: a kill before that leaves it for the
    next opener, which reports the kept copy again."""
    try:
        connection = _attempt(folder, wait_s, findings, gate_held=True)
    except _Damaged:
        raise JournalUnavailable(JournalOffReason.torn) from None
    try:
        _clear_intent(folder)
    except BaseException:
        _close_as_found(connection)
        raise
    return connection


def _intent(folder: Path, findings: list[Finding]) -> str | None:
    """The kept name a reset's intent in `folder` records; None when there is none, or when it can't be read as one
    kept name, which is reported with `jobs.journal_reset`."""
    try:
        data = _read_regular(folder / RESET_NAME, _INTENT_MAX_BYTES + 1)
    except FileNotFoundError:
        return None
    except OSError:
        data = b""
    name = data.removesuffix(b"\n").decode("ascii", "replace")
    if data.endswith(b"\n") and _KEPT.fullmatch(name):
        return name
    message = (
        f"A reset of {JOBS_DATABASE} was cut short and {JOBS_RESET}, which names the copy it kept, can't be read; "
        f"the {DATABASE_NAME}.corrupt-* copies keep whatever the journal held."
    )
    findings.append(info(JOURNAL_RESET, JOBS_RESET, message))
    return None


def _read_regular(path: Path, size: int) -> bytes:
    """At most `size` bytes of the regular file `path`, opened with no link followed; OSError for another kind."""
    fd = os.open(path, _READ_FLAGS)
    try:
        if not stat.S_ISREG(os.fstat(fd).st_mode):
            raise OSError(errno.EINVAL, "not a regular file", str(path))
        return os.read(fd, size)
    finally:
        os.close(fd)


def _write_intent(folder: Path, kept: str) -> None:
    """Before a reset's first rename: its intent, the kept name, written whole and synced, with the folder."""
    try:
        write_atomic(folder / RESET_NAME, f"{kept}\n".encode())
    except OSError:
        raise JournalUnavailable(JournalOffReason.cannot_open) from None


def _clear_intent(folder: Path) -> None:
    """The reset's intent removed, once what it kept is reported and a fresh journal is open."""
    try:
        os.unlink(folder / RESET_NAME)
    except FileNotFoundError:
        return
    except OSError as error:
        raise _os_off(error) from None
    with suppress(OSError):
        sync_folder(folder)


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


@contextmanager
def _gate(folder: Path, operation: int, wait_s: float) -> Iterator[None]:
    """The open gate of `folder`: `flock` on a handle of it, `operation` shared or exclusive, waited for up to
    `wait_s`, then `JournalBusy`. A folder that can't be opened or locked is the journal's error for it."""
    try:
        fd = os.open(folder, _FOLDER_FLAGS)
    except OSError as error:
        raise _os_off(error) from None
    try:
        deadline = time.monotonic() + wait_s
        while True:
            try:
                fcntl.flock(fd, operation | fcntl.LOCK_NB)
                break
            except BlockingIOError:
                if time.monotonic() >= deadline:
                    raise JournalBusy() from None
                time.sleep(_GATE_POLL_S)
            except OSError as error:
                raise _os_off(error) from None
        try:
            yield
        finally:
            fcntl.flock(fd, fcntl.LOCK_UN)
    finally:
        os.close(fd)


def _present(folder: Path) -> dict[str, bool]:
    """Each of the database's names in `folder`, by suffix, and whether it is there. An entry that is a link is
    `unsafe_file`, since SQLite would open what it leads to, and any other entry that isn't a regular file, such as
    a FIFO SQLite would block on, is `cannot_open`."""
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


def _attempt(
    folder: Path, wait_s: float, findings: list[Finding], *, gate_held: bool = False
) -> sqlite3.Connection:
    """One checked open and its preparation, the checks and the open under the open gate, shared, unless the caller
    holds it exclusively. Raises `_Damaged` only on positive evidence of damage."""
    shared: _Gate = nullcontext if gate_held else partial(_gate, folder, fcntl.LOCK_SH, wait_s)
    with shared():
        if not gate_held and os.path.lexists(folder / RESET_NAME):
            raise _Damaged  # a reset a kill cut short: the reset path reports what it kept, then opens
        present = _present(folder)
        if not present[""] and any(present[suffix] for suffix in SIDECARS):
            raise _Damaged  # a move-aside cut short, or a database deleted by hand: never open beside a stale WAL
        connection = _connected(folder / DATABASE_NAME, wait_s)
    try:
        _prepare(connection, folder, wait_s, shared, findings)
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


def _prepare(
    connection: sqlite3.Connection, folder: Path, wait_s: float, shared: _Gate, findings: list[Finding]
) -> None:
    """The integrity check, then the `jobs` table settled, and the handoff made once, in one write that also proves
    the file writable. The state database is read in a transaction of its own, opened before this one begins, and
    the handoff's marker written once it has committed (handoff.py)."""
    _quick_check(connection)
    legacy = open_legacy(folder, wait_s, shared, copy=not handed_off(connection))
    try:
        note = _settle(connection, legacy)
    finally:
        legacy.close()
    if note is not None:
        findings.append(note)
    try:
        legacy.mark(
            folder
        )  # after the commit: a kill before it leaves the file's mark, which marks it next time
    except OSError as error:
        raise _os_off(error) from None
    connection.execute("PRAGMA synchronous=FULL")


def _settle(connection: sqlite3.Connection, legacy: LegacyJobs) -> Finding | None:
    """One `BEGIN IMMEDIATE` transaction: the `jobs` table created or matched, the state database's jobs copied
    unless the file holds the handoff's mark already, and the mark written. A write even when there is nothing to
    copy, so a file that can't be written is found here."""
    connection.execute("BEGIN IMMEDIATE")
    try:
        found = _stored_statements(connection)
        if not found:
            for statement in JOBS_STATEMENTS:
                connection.execute(statement)
        elif found != _registered_form():
            raise JournalUnavailable(JournalOffReason.schema_mismatch)
        note = None if handed_off(connection) else legacy.copy_into(connection, _registered_form())
        connection.execute(f"PRAGMA user_version = {HANDED_OFF}")
        connection.execute("COMMIT")
    finally:
        if connection.in_transaction:
            connection.execute("ROLLBACK")
    return note


def _quick_check(connection: sqlite3.Connection) -> None:
    """`PRAGMA quick_check`, skipped past the page budget. A check past its deadline leaves the file and the
    journal busy; a check that fails is `_CheckFailed`, which the reset checks once more under the project lock on
    a fresh connection, and confirms by reading the file whole, before it moves anything."""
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
        raise _CheckFailed


def _confirm_readable(database: Path) -> None:
    """A failed check is damage only if the file also reads back whole: read end to end, opened without following
    a link and only as a regular file, up to `_CONFIRM_READ_MAX_BYTES`. A failed read, another kind of file or a
    longer one leaves the file in place and the journal off with `cannot_open`."""
    try:
        fd = os.open(database, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK | os.O_CLOEXEC)
    except OSError:
        raise JournalUnavailable(JournalOffReason.cannot_open) from None
    try:
        if not stat.S_ISREG(os.fstat(fd).st_mode):
            raise JournalUnavailable(JournalOffReason.cannot_open)
        left = _CONFIRM_READ_MAX_BYTES + 1
        while left > 0 and (chunk := os.read(fd, min(_READ_CHUNK, left))):
            left -= len(chunk)
    except OSError:
        raise JournalUnavailable(JournalOffReason.cannot_open) from None
    finally:
        os.close(fd)
    if left <= 0:
        raise JournalUnavailable(JournalOffReason.cannot_open)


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
    """Before a move-aside: the damaged file held in SQLite's exclusive locking mode, until the move is done, and
    whether its `jobs` table held a row. In WAL mode `BEGIN EXCLUSIVE` alone shuts out writers only; the exclusive
    locking mode takes the file's own exclusive lock, which every other connection to it, a reader or an idle one,
    holds off, so the file stays and the journal is busy. True when a row is found, False when there is no file, no
    table or no row, None when the damage leaves it unknown."""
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
        connection.setconfig(sqlite3.SQLITE_DBCONFIG_NO_CKPT_ON_CLOSE, True)
        connection.execute("PRAGMA locking_mode = EXCLUSIVE")
        # Schema entries past a truncated file's end are passed over, so a `jobs` table on intact pages is found.
        connection.execute("PRAGMA writable_schema = ON")
        connection.execute("BEGIN EXCLUSIVE")
    except sqlite3.Error as error:
        _raise_unless_damage(error)
        return None
    return _jobs_present(connection)


def _jobs_present(connection: sqlite3.Connection) -> bool | None:
    """Whether the file's `jobs` table has a row, probed on the table itself, since its index may be the damaged
    page, and stopped at the first row: False with no such table, None when damage stops the read. Contention is
    the journal's error for it."""
    try:
        found = connection.execute(
            "SELECT 1 FROM sqlite_schema WHERE type = 'table' AND name = 'jobs' COLLATE NOCASE"
        ).fetchone()
        if found is None:
            return False
        return connection.execute("SELECT 1 FROM main.jobs NOT INDEXED LIMIT 1").fetchone() is not None
    except sqlite3.Error as error:
        _raise_unless_damage(error)
        return None


def _kept_jobs(kept: Path, wait_s: float) -> bool | None:
    """`_jobs_present` on a kept copy that finishing a cut-short move made whole, read with its WAL, opened
    read-only and closed without a checkpoint, so nothing in the copy or its sidecars changes; None when it can't be
    read. A copy without SQLite's header isn't opened at all, so SQLite makes no index file beside it."""
    if not _has_header(kept):
        return None
    try:
        connection = sqlite3.connect(
            f"file:{quote(os.fsdecode(kept))}?mode=ro", uri=True, timeout=wait_s, isolation_level=None
        )
    except sqlite3.Error:
        return None
    try:
        connection.setconfig(sqlite3.SQLITE_DBCONFIG_NO_CKPT_ON_CLOSE, True)
        connection.execute("PRAGMA writable_schema = ON")
        return _jobs_present(connection)
    except (sqlite3.Error, JournalError):
        return None
    finally:
        _close_as_found(connection)


def _has_header(path: Path) -> bool:
    """Whether the regular file `path` starts with SQLite's header string."""
    try:
        fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK | os.O_CLOEXEC)
    except OSError:
        return False
    try:
        return stat.S_ISREG(os.fstat(fd).st_mode) and os.read(fd, len(_SQLITE_HEADER)) == _SQLITE_HEADER
    except OSError:
        return False
    finally:
        os.close(fd)


def _raise_unless_damage(error: sqlite3.Error) -> None:
    if primary_code(error) not in DAMAGED_CODES:
        raise failure_of(error, opening=True) from None


def _move_aside(folder: Path) -> tuple[str, bool]:
    """Rename the database and each sidecar in `folder` to `jobs.sqlite.corrupt-<UTC stamp>`, each sidecar with its
    own suffix, and return that name and whether it was an existing copy that this move made whole. Every destination
    is checked before the first rename, so a name already taken moves nothing and leaves the journal off; then the
    reset's intent, the kept name, is written and synced, so a kill at any later point leaves the next opener the
    copy to report. The database goes first, so a move cut short leaves sidecars without their file, which the next
    open moves after it, never a live file without its WAL. Sidecars left without their database and with no intent
    go after the newest kept copy that lacks them, so a copy whose move a kill cut short is whole again. Nothing is
    deleted."""
    kept, completed = _kept_name(folder)
    moving = _moving(folder, kept)
    _write_intent(folder, kept)
    _rename(folder, kept, moving)
    return kept, completed


def _rename_all(folder: Path, kept: str) -> None:
    """Each of the database's names still in `folder` renamed after `kept`, every destination checked first."""
    _rename(folder, kept, _moving(folder, kept))


def _moving(folder: Path, kept: str) -> list[str]:
    """The suffixes of the database's names in `folder`, once each destination after `kept` is checked free."""
    moving = [suffix for suffix in ("", *SIDECARS) if os.path.lexists(folder / (DATABASE_NAME + suffix))]
    if any(os.path.lexists(folder / (kept + suffix)) for suffix in moving):
        raise JournalUnavailable(JournalOffReason.cannot_open)
    return moving


def _rename(folder: Path, kept: str, moving: list[str]) -> None:
    for suffix in moving:
        try:
            _rename_new(folder / (DATABASE_NAME + suffix), folder / (kept + suffix))
        except FileNotFoundError:
            continue
        except OSError:
            raise JournalUnavailable(JournalOffReason.cannot_open) from None
    with suppress(OSError):
        sync_folder(folder)


def _kept_name(folder: Path) -> tuple[str, bool]:
    """The kept name for what `folder` holds now, and whether it is an existing copy: a fresh stamp while the
    database is there, else the newest kept copy that has the database but lacks each of the sidecars present, or a
    fresh stamp when none does, as for a database deleted by hand."""
    fresh = f"{DATABASE_NAME}.corrupt-{datetime.now(UTC).strftime(_KEPT_STAMP)}"
    if os.path.lexists(folder / DATABASE_NAME):
        return fresh, False
    present = [suffix for suffix in SIDECARS if os.path.lexists(folder / (DATABASE_NAME + suffix))]
    try:
        copies = sorted((name for name in os.listdir(folder) if _KEPT.fullmatch(name)), reverse=True)
    except OSError:
        return fresh, False
    for copy in copies:
        if all(not os.path.lexists(folder / (copy + suffix)) for suffix in present):
            return copy, True
    return fresh, False


def _rename_new(source: Path, target: Path) -> None:
    """`source` to `target`, never over anything there. Where the system has no no-replace rename, a target that
    exists is refused before a plain rename; the caller holds the project lock and the open gate."""
    if not os.path.lexists(source):
        raise FileNotFoundError(errno.ENOENT, os.strerror(errno.ENOENT), str(source))
    if rename_new(source, target):
        return
    if os.path.lexists(target):
        raise FileExistsError(errno.EEXIST, os.strerror(errno.EEXIST), str(target))
    os.rename(source, target)
