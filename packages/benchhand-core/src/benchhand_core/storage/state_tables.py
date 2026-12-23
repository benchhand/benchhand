# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The state database's table registry: the tables, their statements and how a stored table is settled.

Split out of `benchhand_core.storage.state`, which re-exports every name here (spec 003, FR-040, FR-041)."""

from __future__ import annotations

import re
import sqlite3
from dataclasses import dataclass
from pathlib import Path

import platformdirs
from benchhand_contracts import Finding

from benchhand_core.storage.state_refusals import StateUnavailable, _kept_table_changed, _Location

_TABLE_NAME = re.compile(r"[a-z_][a-z0-9_]*")


@dataclass(frozen=True)
class StateLimits:
    """The state database's limits. Each is a fixed bound, not a setting (ADR-0026)."""

    # A fixed bound, not a setting: SQLite's busy_timeout (research R18).
    busy_timeout_s: float = 5.0
    # A fixed bound, not a setting: the integrity check's deadline. A check past it leaves the database
    # unavailable, never reset.
    quick_check_s: float = 10.0
    # A fixed bound, not a setting: 65,536 pages (256 MiB at SQLite's 4 KiB default page), an estimate.
    # A larger file skips the integrity check, with a note.
    quick_check_max_pages: int = 65_536


@dataclass(frozen=True, eq=False)
class StateDatabase:
    """An open connection, in WAL mode and in autocommit, so an owner begins its own transactions."""

    connection: sqlite3.Connection
    path: Path
    tables: tuple[str, ...]

    @property
    def available(self) -> bool:
        return True

    def close(self) -> None:
        self.connection.close()


@dataclass(frozen=True)
class StateOpening:
    """The outcome of one open: the state, and the findings that report a reset, a refusal or no database."""

    state: StateDatabase | StateUnavailable
    findings: tuple[Finding, ...]


@dataclass(frozen=True)
class TableSchema:
    """A table's name and the statements that create it, registered by the table's owner (FR-043).

    The statements are the table's version. A disposable table is dropped and created again when the file holds
    other statements for it; a `kept` one is never dropped (FR-040, FR-041).
    """

    name: str
    statements: tuple[str, ...]
    kept: bool = False

    def __post_init__(self) -> None:
        if not _TABLE_NAME.fullmatch(self.name):
            raise ValueError(f"a table name must match {_TABLE_NAME.pattern}, got {self.name!r}")
        if "audit" in self.name:
            raise ValueError("the state database holds no audit table (FR-043); the audit is spec 011's log")
        if not self.statements:
            raise ValueError(f"table {self.name} has no statements")
        object.__setattr__(self, "statements", tuple(self.statements))
        for statement in self.statements:
            if not _ddl_of(self.name).fullmatch(statement):
                raise ValueError(f"table {self.name}: each statement is one CREATE TABLE or INDEX on it")


def _ddl_of(table: str) -> re.Pattern[str]:
    """The allowlist of a TableSchema statement: one CREATE TABLE or CREATE INDEX on `table`, no `;`."""
    name = re.escape(table)
    return re.compile(rf"CREATE (TABLE {name} \(|(UNIQUE )?INDEX [a-z_][a-z0-9_]* ON {name} ?\()[^;]*")


# Spec 003's own tables (data-model.md, The state database's tables). Spec 004 registers `jobs` through
# the same registry when its journal lands.
STORAGE_TABLES = (
    TableSchema(
        "objects_index",
        (
            "CREATE TABLE objects_index (sha256 TEXT PRIMARY KEY, size INTEGER NOT NULL,"
            " media_type TEXT, last_use REAL NOT NULL) STRICT",
        ),
    ),
    TableSchema(
        "object_uses",
        (
            "CREATE TABLE object_uses (sha256 TEXT NOT NULL, path TEXT NOT NULL,"
            " PRIMARY KEY (sha256, path)) STRICT",
        ),
    ),
    TableSchema(
        "staged_results",
        (
            "CREATE TABLE staged_results (build_digest TEXT NOT NULL, kind TEXT NOT NULL,"
            " subject TEXT NOT NULL, manifest_sha256 TEXT NOT NULL, job_id TEXT NOT NULL,"
            " published_at REAL NOT NULL, PRIMARY KEY (build_digest, kind, subject)) STRICT",
        ),
    ),
)

_APP_NAME = "benchhand"


@dataclass(frozen=True)
class UserFolders:
    """The user state folder and the user cache folder (FR-042). Naming them creates nothing."""

    state: Path  # the project subfolders (hex names) and spec 011's `logs/audit/`
    cache: Path  # spec 010's provider environments and CLI output folders


def user_folders(state_dir: Path | None = None, cache_dir: Path | None = None) -> UserFolders:
    """Name the user state and cache folders: each is the folder the edge passes, else its platform default.

    The edge reads the state and cache directory variables and passes them here; the core reads no
    environment variable of its own. The two folders are independent: neither is derived from the other.
    """
    return UserFolders(
        state=platformdirs.user_state_path(_APP_NAME) if state_dir is None else state_dir,
        cache=platformdirs.user_cache_path(_APP_NAME) if cache_dir is None else cache_dir,
    )


@dataclass(frozen=True)
class _Tables:
    names: tuple[str, ...]
    schemas: tuple[TableSchema, ...]


def _settle_schema(location: _Location, connection: sqlite3.Connection, tables: _Tables) -> None:
    """Inside the write, each registered table on its own: created when the file lacks it, dropped and created
    again when it is disposable and the file holds other statements for it, and refused when it is kept and
    differs, which rolls the write back and keeps the file (FR-041). A table no registered owner names is left
    as it is."""
    for schema in tables.schemas:
        found = _stored_statements(connection, schema.name)
        if found == _registered_form(schema):
            continue
        if found and schema.kept:
            raise _kept_table_changed(location, schema.name)
        # The owners' own names and DDL from their TableSchema constants; no value from outside reaches them.
        if found:
            connection.execute(_drop_statement(schema.name))
        for statement in schema.statements:
            connection.execute(statement)
    # A write even when no table changes, so a file that can't be written is found by the open and not by the
    # first owner. The header field it sets is no longer read.
    connection.execute("PRAGMA user_version = 1")


def _drop_statement(table: str) -> str:
    """`DROP TABLE`, which takes no parameter, for a registered name that matches `_TABLE_NAME`."""
    if not _TABLE_NAME.fullmatch(table):
        raise ValueError(f"a table name must match {_TABLE_NAME.pattern}, got {table!r}")
    return f"DROP TABLE IF EXISTS {table}"


def _stored_statements(connection: sqlite3.Connection, table: str) -> list[str]:
    """The statements the file holds for `table` and its indexes, sorted; empty when it has no such table. The
    name is matched without regard to case, as SQLite matches table names, so a `Jobs` table is the `jobs`
    table."""
    rows = connection.execute(
        "SELECT sql FROM sqlite_schema WHERE tbl_name = ? COLLATE NOCASE AND sql IS NOT NULL", (table,)
    )
    return sorted(sql for (sql,) in rows)


def _registered_form(schema: TableSchema) -> list[str]:
    """`schema`'s statements as SQLite stores them, read back from a scratch database built from them, so a
    table compares equal to its own registration whatever SQLite trims from the text, such as a trailing
    space."""
    scratch = sqlite3.connect(":memory:")
    try:
        # The owner's DDL from its TableSchema constant, checked by `_ddl_of`; no value from outside reaches it.
        for statement in schema.statements:
            scratch.execute(statement)
        return _stored_statements(scratch, schema.name)
    finally:
        scratch.close()
