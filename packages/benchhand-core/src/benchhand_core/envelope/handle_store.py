# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The result-handle cache's own SQLite file, ``.benchhand/cache/handles.sqlite`` (design-v8.7 §13 ``storage/``,
M5.7 slice (f)).

The ``result_handles`` rows (``envelope.handle_rows``) were a table of spec 003's state database, which M5.7 deletes.
They are a cache: losing them only weakens a refusal, which then points to ``flow.guide`` (constitution VI), so they
live in a file of their own under ``.benchhand/cache/``, which never holds the only copy of anything. SQLite stays for
jobs only (RC-15); this file holds one disposable table, and nothing else reads it.

- **A write** opens ``.benchhand/`` and ``cache/`` one folder at a time with no link followed, making a missing one,
  and refuses a folder that is a link or not a folder. The database and each of its sidecars must be absent or a
  regular file. The table is made when the file lacks it, and dropped and made again when its statements differ: the
  table is disposable. A file SQLite reports corrupt or not a database is removed, with its sidecars, and made again
  once: it holds only this cache. Two writers can find the same damaged file, so the reset runs under a lock file
  beside the database, ``handles.sqlite.lock``, and opens the file again under it: a writer that finds a healthy
  replacement keeps it, and removes nothing.
- **A read** creates nothing: no folder, no file, no table. It opens an existing file read-only, and a missing folder,
  file or table is no connection, or a query that fails.
- **Bounds.** Each connection waits at most ``BUSY_TIMEOUT_S`` for a lock, and a reset waits at most
  ``storage.lock.LOCK_WAIT_SECONDS`` for the reset lock; a wait past it is a ``sqlite3.OperationalError``. The caller
  closes the connection.

Every failure is an ``OSError`` or a ``sqlite3.Error`` for the caller to turn into no row, or None."""

from __future__ import annotations

import contextlib
import os
import re
import sqlite3
import stat
from collections.abc import Iterator, Sequence
from dataclasses import dataclass
from pathlib import Path
from urllib.parse import quote

from benchhand_core.storage.inside import LinkedFolderError, open_folder_below
from benchhand_core.storage.lock import StorageBusyError, hold_file_lock

__all__ = [
    "BUSY_TIMEOUT_S",
    "CACHE_FOLDER",
    "DATABASE",
    "DATABASE_NAME",
    "RESET_LOCK_NAME",
    "CacheTable",
    "readable",
    "writable",
]

CACHE_FOLDER = (".benchhand", "cache")
"""The project's cache folder, below the project folder."""
DATABASE_NAME = "handles.sqlite"
DATABASE = "/".join((*CACHE_FOLDER, DATABASE_NAME))
"""The cache's file, relative to the project folder."""
RESET_LOCK_NAME = DATABASE_NAME + ".lock"
"""The file whose lock serialises the reset of a damaged cache, beside the database. It holds nothing and is never
removed."""
BUSY_TIMEOUT_S = 5.0
"""How long a connection waits for another's lock before its statement fails."""
_SIDECARS = ("-journal", "-wal", "-shm")
_CORRUPT = (sqlite3.SQLITE_CORRUPT, sqlite3.SQLITE_NOTADB)
_TABLE_NAME = re.compile(r"[a-z_][a-z0-9_]*")


@dataclass(frozen=True)
class CacheTable:
    """A disposable table of the cache: its ``name`` and the ``statements`` that make it, its own DDL constants."""

    name: str
    statements: tuple[str, ...]

    def __post_init__(self) -> None:
        if not _TABLE_NAME.fullmatch(self.name):
            raise ValueError(f"a cache table's name is a plain SQL identifier, got {self.name!r}")


def _cache_folder(root: Path, *, create: bool) -> Path | None:
    """``.benchhand/cache/`` of ``root``, walked with no link followed and made when ``create``; None when a folder
    is missing (without ``create``), a link or not a folder."""
    try:
        fd = open_folder_below(root, CACHE_FOLDER, create=create)
    except (ValueError, LinkedFolderError):
        return None
    if fd is None:
        return None
    os.close(fd)
    return root.joinpath(*CACHE_FOLDER)


def _plain_files(folder: Path) -> bool:
    """Whether the database and each sidecar in ``folder`` is absent or a regular file, never a link."""
    for name in (DATABASE_NAME, *(DATABASE_NAME + suffix for suffix in _SIDECARS)):
        try:
            mode = os.lstat(folder / name).st_mode
        except FileNotFoundError:
            continue
        if not stat.S_ISREG(mode):
            return False
    return True


def _connect(path: Path, mode: str) -> sqlite3.Connection:
    return sqlite3.connect(
        f"file:{quote(os.fsdecode(path))}?mode={mode}",
        uri=True,
        timeout=BUSY_TIMEOUT_S,
        isolation_level=None,
        check_same_thread=False,
    )


def readable(root: Path) -> sqlite3.Connection | None:
    """The cache of the project folder ``root``, opened read-only, or None when there is none to read: a folder is
    missing, a link or not a folder, the file is absent or not a regular file, or SQLite can't open it. Nothing is
    created. The caller closes the connection; a missing table fails its query with ``sqlite3.Error``."""
    folder = _cache_folder(root, create=False)
    if folder is None or not _plain_files(folder):
        return None
    path = folder / DATABASE_NAME
    try:
        if not stat.S_ISREG(os.lstat(path).st_mode):
            return None
        return _connect(path, "ro")
    except (OSError, sqlite3.Error):
        return None


def _stored(connection: sqlite3.Connection, table: str) -> list[str]:
    rows = connection.execute(
        "SELECT sql FROM sqlite_master WHERE tbl_name = ? AND sql IS NOT NULL ORDER BY type DESC, name",
        (table,),
    ).fetchall()
    return [row[0] for row in rows]


def _registered(table: CacheTable) -> list[str]:
    scratch = sqlite3.connect(":memory:")
    try:
        for statement in table.statements:
            scratch.execute(statement)
        return _stored(scratch, table.name)
    finally:
        scratch.close()


def _settle(connection: sqlite3.Connection, tables: Sequence[CacheTable]) -> None:
    """Make each table the file lacks, and drop and make again one whose statements differ, in one transaction."""
    connection.execute("BEGIN IMMEDIATE")
    try:
        for table in tables:
            found = _stored(connection, table.name)
            if found == _registered(table):
                continue
            if found:
                # The table's name, checked as a plain identifier when the table was declared.
                connection.execute(f"DROP TABLE IF EXISTS {table.name}")
            for statement in table.statements:
                connection.execute(statement)
    except BaseException:
        with contextlib.suppress(sqlite3.Error):
            connection.execute("ROLLBACK")
        raise
    connection.execute("COMMIT")


def _opened(folder: Path, tables: Sequence[CacheTable]) -> sqlite3.Connection:
    connection = _connect(folder / DATABASE_NAME, "rwc")
    try:
        _settle(connection, tables)
    except BaseException:
        connection.close()
        raise
    return connection


def _remove_damaged(folder: Path) -> None:
    for name in (DATABASE_NAME, *(DATABASE_NAME + suffix for suffix in _SIDECARS)):
        with contextlib.suppress(FileNotFoundError):
            os.unlink(folder / name)


def _reset(folder: Path, tables: Sequence[CacheTable]) -> sqlite3.Connection:
    """Open the cache again under the reset lock after a first open found it damaged. Another writer may have made
    it again since, so the file is opened once more under the lock and removed only when it is still damaged."""
    try:
        with hold_file_lock(folder / RESET_LOCK_NAME):
            try:
                return _opened(folder, tables)
            except sqlite3.DatabaseError as damaged:
                if damaged.sqlite_errorcode not in _CORRUPT:
                    raise
            _remove_damaged(folder)
            return _opened(folder, tables)
    except StorageBusyError as busy:
        raise sqlite3.OperationalError(f"the cache's reset lock stayed held: {busy}") from None


@contextlib.contextmanager
def writable(root: Path, tables: Sequence[CacheTable]) -> Iterator[sqlite3.Connection | None]:
    """The cache of the project folder ``root`` with ``tables`` settled, open for the block, or None when a folder
    of ``.benchhand/cache/`` is a link or not a folder, or the file or a sidecar is not a regular file. A file SQLite
    reports corrupt or not a database is removed, with its sidecars, and made again once, under the reset lock and
    only if it is still damaged then. Raises ``OSError`` or ``sqlite3.Error`` for any other failure, a reset lock held
    past its bound included."""
    folder = _cache_folder(root, create=True)
    if folder is None or not _plain_files(folder):
        yield None
        return
    try:
        connection = _opened(folder, tables)
    except sqlite3.DatabaseError as damaged:
        if damaged.sqlite_errorcode not in _CORRUPT:
            raise
        connection = _reset(folder, tables)
    try:
        yield connection
    finally:
        connection.close()
