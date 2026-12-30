# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The state database: one SQLite file of disposable and kept tables (spec 003, FR-039 to FR-043, research R11).

Each table is disposable unless its owner registers it as kept; spec 004's `jobs` is kept (FR-040). A table's
version is the statements that create it. A disposable table whose statements in the file differ is dropped and
created again on its own; a kept one that differs is never dropped: the file is kept and the work runs without
it (FR-041). Only confirmed corruption, a corrupt or not-a-database error or a `quick_check` that fails twice,
moves the whole file aside to `state.sqlite.corrupt-<UTC stamp>` with its sidecars, and starts a fresh one, under
the project lock and only when no other connection holds the file. A reset deletes nothing, so a file it moves
by mistake is still there under its new name. A file that is locked, read-only, can't be opened or checks too
slowly leaves the work running without it, and is kept. Either way the open returns a state and findings, never
an exception.

stdlib `sqlite3` opens `state.sqlite` by its path, through `connect`, in WAL mode (FR-039). The database's
folder is resolved once inside its allowed root, the project or the state directory, and a state subfolder
must also lie outside the project (FR-042). The machine folder `.benchhand` must not be a link. The marker, the
database and each sidecar must resolve inside that folder, and the database and its sidecars must be regular
files there, never links: SQLite opens only those entries (FR-063). Every opener, the job journal's included,
checks and opens under the folder's open gate, shared, and a reset diagnoses the file again and moves it under
the gate exclusively. Folders and files get the default modes, and no owner, mode or identity check is made
(ADR-0026).
"""

from __future__ import annotations

import fcntl
import os
import re
import sqlite3
import stat
import time
from collections.abc import Iterable, Iterator
from contextlib import ExitStack, contextmanager, suppress
from datetime import UTC, datetime
from pathlib import Path
from urllib.parse import quote

from benchhand_contracts import Finding

from benchhand_core.storage.inside import PathOutsideRootError
from benchhand_core.storage.layout import ProjectLayout
from benchhand_core.storage.lock import ProjectLock, StorageBusyError
from benchhand_core.storage.state_folders import (  # noqa: F401 - re-exported after the split
    _MARKER_MAX_BYTES,
    _SIDECAR_SUFFIXES,
    OpenGateBusyError,
    _check_files,
    _checked_folder,
    _claim_subfolder,
    _gate,
    _made_folder,
    open_gate,
)
from benchhand_core.storage.state_refusals import (  # noqa: F401 - re-exported after the split
    _LINKED,
    _NOT_REGULAR,
    _OUTSIDE,
    StateUnavailable,
    StateUnavailableReason,
    _bare_refusal,
    _check_skipped,
    _foreign_project,
    _guard,
    _journal_reset,
    _kept_table_changed,
    _Location,
    _location,
    _lock_refused,
    _os_reason,
    _os_refusal,
    _path_refused,
    _Refusal,
    _Reset,
    _ResetReason,
    _sqlite_outcome,
    _state_reset,
    _unavailable,
)
from benchhand_core.storage.state_tables import (  # noqa: F401 - re-exported after the split
    STORAGE_TABLES,
    StateDatabase,
    StateLimits,
    StateOpening,
    TableSchema,
    _settle_schema,
    _Tables,
)
from benchhand_core.storage.user_folders import UserFolders, user_folders

__all__ = [
    "STORAGE_TABLES",
    "OpenGateBusyError",
    "StateConnectRefusedError",
    "StateDamagedError",
    "StateDatabase",
    "StateLimits",
    "StateOpening",
    "StateUnavailable",
    "StateUnavailableReason",
    "TableRegistry",
    "TableSchema",
    "UserFolders",
    "connect",
    "connect_project_database",
    "open_gate",
    "read_database",
    "storage_registry",
    "user_folders",
]

# A reset's kept copy: `state.sqlite.corrupt-<UTC stamp>`, its sidecars with the same suffixes.
_KEPT_STAMP = "%Y%m%dT%H%M%SZ"
_NEW_FILE_MODE = 0o666  # narrowed by the umask, as any file the user's tools create
# The virtual machine steps between two looks at the integrity check's deadline.
_PROGRESS_STEPS = 100
_READ_CHUNK = 1 << 20
# The most a damage confirmation reads of `state.sqlite`; a longer file is left unavailable and intact.
_CONFIRM_READ_MAX_BYTES = 64 << 20
# `_check_rows`' answer for an integrity check that returned after its deadline.
_TIMED_OUT: list[tuple[str]] = [("timed out",)]


class TableRegistry:
    """The one registry of the state database's tables (FR-043, ledger 004-M7).

    Each owner registers its table before the open, and learns from `available` whether the database is
    open, or the reason it isn't. Each table is settled on its own (FR-041): a table the file lacks is created,
    and one whose statements differ is created again, or refused when it is kept.
    """

    def __init__(self, schemas: Iterable[TableSchema] = ()) -> None:
        self._schemas: dict[str, TableSchema] = {}
        self._state: StateDatabase | StateUnavailable | None = None
        for schema in schemas:
            self.register(schema)

    def register(self, schema: TableSchema) -> None:
        if self._state is not None:
            raise RuntimeError(f"table {schema.name} registered after the state database was opened")
        if schema.name in self._schemas:
            raise ValueError(f"table {schema.name} is already registered")
        self._schemas[schema.name] = schema

    @property
    def names(self) -> tuple[str, ...]:
        return tuple(self._schemas)

    def open(
        self,
        layout: ProjectLayout,
        state_dir: Path | None = None,
        limits: StateLimits | None = None,
        *,
        project_lock: ProjectLock | None = None,
    ) -> StateOpening:
        """Open the database of `layout`'s project, in `.benchhand/` or in the state directory `state_dir`.

        A caller that already holds the project lock passes it as `project_lock`, and a reset then runs under
        it instead of taking the lock again (FR-069).
        """
        tables = _Tables(self.names, tuple(self._schemas.values()))
        try:
            location = _location(layout, state_dir)
        except _Refusal as refusal:
            opening = StateOpening(StateUnavailable(refusal.reason), (refusal.finding,))
        else:
            opening = _open(location, tables, limits or StateLimits(), project_lock)
        self._state = opening.state
        return opening

    def available(self, table: str) -> StateDatabase | StateUnavailable:
        """The open database that holds `table`, or the reason there is none."""
        if table not in self._schemas:
            raise KeyError(f"table {table} is not registered")
        if self._state is None:
            raise RuntimeError("the state database has not been opened")
        return self._state


def storage_registry() -> TableRegistry:
    """A registry that holds spec 003's tables, for the edge to open after the other owners register."""
    return TableRegistry(STORAGE_TABLES)


# The user folders.


# Where the database lies.


# The outcomes that end an open attempt.


# Opening.


def connect(path: Path, busy_timeout_s: float) -> sqlite3.Connection:
    """Open the state database at `path` by its path, in WAL mode and in autocommit, waiting up to
    `busy_timeout_s` for a lock. An absent file is created with the default modes.

    The file is opened read-write first, because SQLite's `mode=rw` falls back to read-only on a
    write-protected file, and a WAL file then still reads as WAL, so a read-only database with another version
    would otherwise look damaged. Raises `OSError` when the file can't be created or written, and
    `sqlite3.Error` from SQLite, the switch to WAL included.
    """
    os.close(os.open(path, os.O_RDWR | os.O_CREAT | os.O_NONBLOCK | os.O_CLOEXEC, _NEW_FILE_MODE))
    connection = sqlite3.connect(
        f"file:{quote(os.fsdecode(path))}?mode=rw",
        uri=True,
        timeout=busy_timeout_s,
        isolation_level=None,
        check_same_thread=False,  # the job service calls its journal from any thread, under its own lock
    )
    try:
        if connection.execute("PRAGMA journal_mode=WAL").fetchone()[0] != "wal":
            raise sqlite3.OperationalError("the database can't use WAL")
    except BaseException:
        _close_as_found(connection)
        raise
    return connection


def _close_as_found(connection: sqlite3.Connection) -> None:
    """Close without the checkpoint SQLite makes at a last close, which copies the WAL into the file and deletes
    it, so a file that failed its open, and its WAL, stay as they were found for a reset to keep (FR-041)."""
    connection.setconfig(sqlite3.SQLITE_DBCONFIG_NO_CKPT_ON_CLOSE, True)
    connection.close()


def _open(
    location: _Location, tables: _Tables, limits: StateLimits, project_lock: ProjectLock | None
) -> StateOpening:
    findings: list[Finding] = []
    try:
        return _open_in(location, tables, limits, findings, project_lock)
    except _Refusal as refusal:
        return StateOpening(StateUnavailable(refusal.reason), (*findings, refusal.finding))


def _open_in(
    location: _Location,
    tables: _Tables,
    limits: StateLimits,
    findings: list[Finding],
    project_lock: ProjectLock | None,
) -> StateOpening:
    """One attempt, and after positive evidence of damage a reset and one more on the fresh file (FR-041)."""
    folder = _made_folder(location)
    if location.project_file is not None:
        _claim_subfolder(location, folder)
    try:
        connection, notes = _attempt(location, folder, tables, limits)
    except _Reset:
        connection, notes = _reset(location, tables, limits, findings, project_lock)
    path = location.anchor.joinpath(*location.folder, location.name)
    return StateOpening(StateDatabase(connection, path, tables.names), (*findings, *notes))


def _reset(
    location: _Location,
    tables: _Tables,
    limits: StateLimits,
    findings: list[Finding],
    project_lock: ProjectLock | None,
) -> tuple[sqlite3.Connection, tuple[Finding, ...]]:
    """Under the project lock: the folder and its marker checked again, as either may have changed during the
    wait. Then under the open gate, exclusive: the file diagnosed again, as another opener may have reset it
    first or a sync client replaced it during the wait; a file still damaged is moved aside with its sidecars,
    the reset reported, and the fresh one opened, all before the gate is let go."""
    with _project_lock(location, project_lock):
        folder = _checked_folder(location)
        if location.project_file is not None:
            _claim_subfolder(location, folder)
        with _gate(location, folder, fcntl.LOCK_EX, limits):
            try:
                return _attempt(location, folder, tables, limits, gate_held=True)
            except _Reset as reset:
                reason = reset.reason
            with _held_jobs(location, folder / location.name, limits) as jobs:
                kept = _move_aside(location, folder)
            findings.append(_state_reset(location, reason, kept))
            if jobs is not False:
                findings.append(_journal_reset(location, kept, jobs))
            try:
                return _attempt(location, folder, tables, limits, gate_held=True)
            except _Reset:
                raise _unavailable(
                    location, StateUnavailableReason.io_error, location.shown(location.name)
                ) from None


@contextmanager
def _project_lock(location: _Location, held: ProjectLock | None) -> Iterator[None]:
    """Hold spec 003's project lock for a reset, or check the one the caller holds and passes down. A lock
    that can't be taken leaves the database unavailable, reported against the lock's path."""
    if held is not None:
        held.check(location.root)
        yield
        return
    stack = ExitStack()
    try:
        stack.enter_context(ProjectLock.hold(location.root))
    except StorageBusyError:
        raise _lock_refused(StateUnavailableReason.locked) from None
    except PathOutsideRootError:
        raise _lock_refused(StateUnavailableReason.path_refused) from None
    except RuntimeError:  # Python 3.12's `Path.resolve` on a link loop
        raise _lock_refused(StateUnavailableReason.io_error) from None
    except OSError as exc:
        raise _lock_refused(_os_reason(exc)) from None
    with stack:
        yield


def _attempt(
    location: _Location, folder: Path, tables: _Tables, limits: StateLimits, *, gate_held: bool = False
) -> tuple[sqlite3.Connection, tuple[Finding, ...]]:
    """A checked open, then its preparation; it raises `_Reset` only on affirmative damage (FR-041). A reset
    that holds the open gate exclusively passes `gate_held`, and no open takes the gate again. The findings of a
    move-aside the open finished come first."""
    connection, finished = _checked_connect(location, folder, limits, gate_held=gate_held)
    try:
        return connection, (*finished, *_prepared(location, connection, tables, limits))
    except _Reset as reset:
        if reset.reason is _ResetReason.integrity:
            _confirm_damage(location, folder, limits, gate_held=gate_held)
        raise


def _checked_connect(
    location: _Location, folder: Path, limits: StateLimits, *, gate_held: bool = False
) -> tuple[sqlite3.Connection, tuple[Finding, ...]]:
    """Under the open gate, shared, unless the caller holds it: the file checks, then the open, so no reset
    moves a file between them. Sidecars left without their database are first moved aside under the gate,
    exclusive, as finishing that move renames names another opener could be checking; the findings report the
    reset that finishing completed. The registry and the job journal both open through it."""
    if gate_held:
        return _finished_connect(location, folder, limits)
    with _gate(location, folder, fcntl.LOCK_SH, limits):
        _check_files(location, folder)
        if not _orphaned_sidecars(location, folder):
            return _connected(location, folder / location.name, limits), ()
    with _gate(location, folder, fcntl.LOCK_EX, limits):
        return _finished_connect(location, folder, limits)


def _finished_connect(
    location: _Location, folder: Path, limits: StateLimits
) -> tuple[sqlite3.Connection, tuple[Finding, ...]]:
    """The file checks, any move-aside cut short finished and reported as the reset it completes, then the open;
    the caller holds the gate, exclusive."""
    _check_files(location, folder)
    notes: list[Finding] = []
    for kept in _finish_move_aside(location, folder):
        notes.append(_state_reset(location, _ResetReason.found_earlier, kept))
        jobs = _kept_jobs(folder / kept, limits)
        if jobs is not False:
            notes.append(_journal_reset(location, kept, jobs))
    return _connected(location, folder / location.name, limits), tuple(notes)


class StateConnectRefusedError(Exception):
    """`connect_project_database` opened nothing: the reason, and whether the database's folder itself was
    refused or couldn't be created, rather than an entry in it or the open."""

    def __init__(self, reason: StateUnavailableReason, *, folder: bool) -> None:
        super().__init__(reason.value)
        self.reason = reason
        self.folder = folder


class StateDamagedError(Exception):
    """SQLite found the file corrupt or not a database on the open (SQLITE_CORRUPT, SQLITE_NOTADB)."""


def connect_project_database(
    root: Path, busy_timeout_s: float, *, findings: list[Finding] | None = None
) -> sqlite3.Connection:
    """The project's `.benchhand/state.sqlite`, opened as the registry opens it: the folder checked and
    created, then the entry checks and `connect` under the open gate, shared. It never resets the file, but it
    finishes a move-aside cut short, as the registry does, and appends the `state.reset` and `jobs.journal_reset`
    findings that report it to `findings`. Raises `StateConnectRefusedError` or `StateDamagedError` when nothing
    was opened."""
    location = _location(ProjectLayout(root), None)
    limits = StateLimits(busy_timeout_s=busy_timeout_s)
    try:
        folder = _made_folder(location)
    except _Refusal as refusal:
        raise StateConnectRefusedError(refusal.reason, folder=True) from None
    try:
        connection, finished = _checked_connect(location, folder, limits)
    except _Refusal as refusal:
        raise StateConnectRefusedError(refusal.reason, folder=False) from None
    except _Reset:
        raise StateDamagedError from None
    if findings is not None:
        findings.extend(finished)
    return connection


def read_database(layout: ProjectLayout, state_dir: Path | None = None) -> sqlite3.Connection | None:
    """The project's existing state database, opened read-only, or None when there is none to read: the file
    is absent, the folder or the file is refused by the checks of an open, or SQLite can't open it.

    A read creates nothing and writes nothing: no folder, no database, no table, no transaction, and no
    reset or repair of a damaged file. Schema setup belongs to the open that writes. The caller closes the
    connection, and a table it needs may be missing: the read then raises `sqlite3.Error`."""
    try:
        location = _location(layout, state_dir)
        folder = _checked_folder(location)
        _check_files(location, folder)
        path = folder / location.name
        if not stat.S_ISREG(os.lstat(path).st_mode):
            return None
        return sqlite3.connect(
            f"file:{quote(os.fsdecode(path))}?mode=ro",
            uri=True,
            timeout=StateLimits().busy_timeout_s,
            isolation_level=None,
            check_same_thread=False,
        )
    except (_Refusal, OSError, sqlite3.Error):
        return None


def _connected(location: _Location, database: Path, limits: StateLimits) -> sqlite3.Connection:
    """`connect`, with an OS error mapped to a refusal and an SQLite error to its outcome."""
    shown = location.shown(location.name)
    try:
        return connect(database, limits.busy_timeout_s)
    except OSError as exc:
        raise _os_refusal(location, shown, exc) from None
    except sqlite3.Error as exc:
        raise _sqlite_outcome(location, exc) from None


def _prepared(
    location: _Location, connection: sqlite3.Connection, tables: _Tables, limits: StateLimits
) -> tuple[Finding, ...]:
    """`_prepare`, with the connection closed on any failure and an SQLite error mapped to its outcome."""
    try:
        return _prepare(location, connection, tables, limits)
    except BaseException as exc:
        _close_as_found(connection)
        if isinstance(exc, sqlite3.Error):
            raise _sqlite_outcome(location, exc) from None
        raise


def _confirm_damage(location: _Location, folder: Path, limits: StateLimits, *, gate_held: bool) -> None:
    """A failed `quick_check` is damage only if it fails again on a fresh connection and the whole file
    reads back. SQLite reports some read failures as diagnostic rows, so a row alone could turn an I/O error
    into a reset; such a file is unavailable instead. A second check past its deadline is `check_timeout`, and
    the file stays in place.
    """
    shown = location.shown(location.name)
    try:
        connection, _ = _checked_connect(location, folder, limits, gate_held=gate_held)
    except _Reset:
        return
    try:
        rows = _check_rows(connection, limits)
    except sqlite3.Error as exc:
        outcome = _sqlite_outcome(location, exc)
        if isinstance(outcome, _Reset):
            return
        raise outcome from None
    finally:
        _close_as_found(connection)
    if rows == _TIMED_OUT:
        raise _unavailable(location, StateUnavailableReason.check_timeout, shown)
    if rows is None or rows == [("ok",)]:
        raise _unavailable(location, StateUnavailableReason.io_error, shown)
    _read_whole(location, folder / location.name)


def _read_whole(location: _Location, database: Path) -> None:
    """Read `state.sqlite` end to end, opened without following a link and read only as a regular file, up to
    `_CONFIRM_READ_MAX_BYTES`. An OSError, another kind of file or a longer file leaves it unavailable."""
    shown = location.shown(location.name)
    with _guard(location, shown):
        fd = os.open(database, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK | os.O_CLOEXEC)
        try:
            if not stat.S_ISREG(os.fstat(fd).st_mode):
                raise _unavailable(location, StateUnavailableReason.io_error, shown)
            left = _CONFIRM_READ_MAX_BYTES + 1
            while left > 0 and (chunk := os.read(fd, min(_READ_CHUNK, left))):
                left -= len(chunk)
            if left <= 0:
                raise _unavailable(location, StateUnavailableReason.io_error, shown)
        finally:
            os.close(fd)


def _prepare(
    location: _Location, connection: sqlite3.Connection, tables: _Tables, limits: StateLimits
) -> tuple[Finding, ...]:
    """The integrity check, then each table settled in one write that also proves the file writable."""
    notes = _quick_check(location, connection, limits)
    connection.execute("BEGIN IMMEDIATE")
    try:
        _settle_schema(location, connection, tables)
        connection.execute("COMMIT")
    finally:
        if connection.in_transaction:
            connection.execute("ROLLBACK")
    return notes


def _quick_check(
    location: _Location, connection: sqlite3.Connection, limits: StateLimits
) -> tuple[Finding, ...]:
    """The integrity check, or a note that the file is past its page budget; a failed check is `_Reset`."""
    rows = _check_rows(connection, limits)
    if rows is None:
        return (_check_skipped(location),)
    if rows == _TIMED_OUT:
        raise _unavailable(location, StateUnavailableReason.check_timeout, location.shown(location.name))
    if rows != [("ok",)]:
        raise _Reset(_ResetReason.integrity)
    return ()


def _check_rows(connection: sqlite3.Connection, limits: StateLimits) -> list[tuple[str]] | None:
    """`PRAGMA quick_check`'s rows, None past the page budget, or `_TIMED_OUT` past the deadline.

    The deadline is cooperative: SQLite's progress handler stops the scan with SQLITE_INTERRUPT, and the
    elapsed time is looked at again when the PRAGMA returns. The page budget bounds the scan's size first.
    """
    if connection.execute("PRAGMA page_count").fetchone()[0] > limits.quick_check_max_pages:
        return None
    deadline = time.monotonic() + limits.quick_check_s
    connection.set_progress_handler(lambda: time.monotonic() > deadline, _PROGRESS_STEPS)
    try:
        rows = connection.execute("PRAGMA quick_check").fetchall()
    finally:
        connection.set_progress_handler(None, 0)
    return _TIMED_OUT if time.monotonic() > deadline else rows


@contextmanager
def _held_jobs(location: _Location, database: Path, limits: StateLimits) -> Iterator[bool | None]:
    """Before a move-aside: `BEGIN EXCLUSIVE` on the damaged file, held until the move is done, and whether its
    `jobs` table, which the reset takes from the job journal, holds a row. Busy means another connection holds
    the file, so the reset is skipped and the file kept; a file that isn't a database can't be held, so the reset
    goes on. True when a row is found, False when the file has no `jobs` table or an empty one, None when an
    error or corruption leaves that unknown. `BEGIN EXCLUSIVE` doesn't exclude a WAL-mode reader."""
    try:
        connection = sqlite3.connect(
            f"file:{quote(os.fsdecode(database))}?mode=rw",
            uri=True,
            timeout=limits.busy_timeout_s,
            isolation_level=None,
        )
    except sqlite3.Error as exc:
        _raise_unless_damage(location, exc)
        yield None
        return
    try:
        yield _exclusive_jobs(location, connection)
    finally:
        _close_as_found(connection)


def _exclusive_jobs(location: _Location, connection: sqlite3.Connection) -> bool | None:
    """`BEGIN EXCLUSIVE` on `connection`, then `_jobs_present`; None when damage stops the transaction."""
    try:
        # Schema entries that point past a truncated file's end are passed over, not refused, so a `jobs` table
        # on intact pages is still found. Nothing here writes.
        connection.execute("PRAGMA writable_schema = ON")
        connection.execute("BEGIN EXCLUSIVE")
    except sqlite3.Error as exc:
        _raise_unless_damage(location, exc)
        return None
    return _jobs_present(connection)


def _raise_unless_damage(location: _Location, exc: sqlite3.Error) -> None:
    """Raise the refusal of an SQLite error that isn't corruption, such as a busy file."""
    outcome = _sqlite_outcome(location, exc)
    if isinstance(outcome, _Refusal):
        raise outcome from None


def _jobs_present(connection: sqlite3.Connection) -> bool | None:
    """Whether the held file's `jobs` table, spec 004's journal, has a row, probed on the table itself, since its
    indexes may be the damaged pages, and stopped at the first row: False when the file has no such table, None
    when its schema or the table can't be read."""
    try:
        found = connection.execute(
            "SELECT 1 FROM sqlite_schema WHERE type = 'table' AND name = 'jobs' COLLATE NOCASE"
        ).fetchone()
        if found is None:
            return False
        return connection.execute("SELECT 1 FROM main.jobs NOT INDEXED LIMIT 1").fetchone() is not None
    except sqlite3.Error:
        return None


def _kept_jobs(kept: Path, limits: StateLimits) -> bool | None:
    """`_jobs_present` on a kept copy a finished move-aside completed, opened read-only, so closing it
    checkpoints nothing into the copy and deletes none of its sidecars; None when it can't be read."""
    try:
        connection = sqlite3.connect(
            f"file:{quote(os.fsdecode(kept))}?mode=ro",
            uri=True,
            timeout=limits.busy_timeout_s,
            isolation_level=None,
        )
    except sqlite3.Error:
        return None
    try:
        # As in `_exclusive_jobs`: schema entries past a truncated file's end are passed over. Nothing here writes.
        connection.execute("PRAGMA writable_schema = ON")
        return _jobs_present(connection)
    except sqlite3.Error:
        return None
    finally:
        connection.close()


def _move_aside(location: _Location, folder: Path) -> str:
    """Rename the database and each sidecar in the checked `folder` to `state.sqlite.corrupt-<UTC stamp>`, each
    sidecar with its own suffix, and return that name. The database goes first, so a move cut short leaves
    sidecars without their file, which the next open moves after it (`_finish_move_aside`), and never a live
    file without its WAL. Nothing is deleted, and a name already taken leaves the database unavailable. The
    caller holds the project lock and the open gate, exclusive."""
    kept = f"{location.name}.corrupt-{datetime.now(UTC).strftime(_KEPT_STAMP)}"
    suffixes = ("", *_SIDECAR_SUFFIXES)
    shown_main = location.shown(location.name)
    with _guard(location, shown_main):
        # Every destination is checked before the first rename, so a taken name moves nothing.
        if any(os.path.lexists(folder / (kept + suffix)) for suffix in suffixes):
            raise _unavailable(location, StateUnavailableReason.io_error, shown_main)
    for suffix in suffixes:
        shown = location.shown(location.name + suffix)
        with _guard(location, shown), suppress(FileNotFoundError):
            os.rename(folder / (location.name + suffix), folder / (kept + suffix))
    return kept


def _orphaned_sidecars(location: _Location, folder: Path) -> tuple[str, ...]:
    """The suffixes of the sidecars in `folder` when the database itself is absent: a move-aside cut short, or
    a database deleted by hand (FR-040, FR-041)."""
    if os.path.lexists(folder / location.name):
        return ()
    return tuple(suffix for suffix in _SIDECAR_SUFFIXES if os.path.lexists(folder / (location.name + suffix)))


def _finish_move_aside(location: _Location, folder: Path) -> tuple[str, ...]:
    """Move each sidecar left without its database after the newest kept copy that lacks it, so that copy is
    whole again, or to a fresh kept name when none does. The fresh file never meets a stale sidecar, and
    nothing is deleted. Returns the existing kept copies it completed, whose reset the caller reports; sidecars
    filed under a fresh name, as from a database deleted by hand, complete none. The caller has checked the
    entries and holds the open gate, exclusive."""
    orphaned = _orphaned_sidecars(location, folder)
    if not orphaned:
        return ()
    shown_main = location.shown(location.name)
    stamped = re.compile(re.escape(location.name) + r"\.corrupt-\d{8}T\d{6}Z")
    with _guard(location, shown_main):
        copies = sorted((name for name in os.listdir(folder) if stamped.fullmatch(name)), reverse=True)
    fresh = f"{location.name}.corrupt-{datetime.now(UTC).strftime(_KEPT_STAMP)}"
    targets = {
        suffix: next((name for name in copies if not os.path.lexists(folder / (name + suffix))), fresh)
        for suffix in orphaned
    }
    # Every destination is checked before the first rename, so a taken name moves nothing.
    if any(os.path.lexists(folder / (kept + suffix)) for suffix, kept in targets.items()):
        raise _unavailable(location, StateUnavailableReason.io_error, shown_main)
    for suffix, kept in targets.items():
        with _guard(location, location.shown(location.name + suffix)), suppress(FileNotFoundError):
            os.rename(folder / (location.name + suffix), folder / (kept + suffix))
    return tuple(dict.fromkeys(kept for kept in targets.values() if kept in copies))
