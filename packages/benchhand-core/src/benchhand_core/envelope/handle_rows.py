# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The ``result_handles`` table: the rows that let a refused handle offer to run its call again (spec 008, FR-040,
FR-048; research R12; security review S5; bead bhn-z864).

With a project open, each cut result gets one row in the project's state database (spec 003, FR-040, FR-043): the
project, the session, the handle of its first part, the tool, the arguments and the time. The table is disposable:
losing it only weakens a refusal, which then points to ``flow.guide`` as it does when there is no row.

The arguments are kept only for a tool the caller's ``ReplayTools`` says is ``read`` on the call's surface, and
as given: they aren't scanned for values (ADR-0026). A write or admin tool's row holds none, so the table never
offers to run one again. A row is removed at each write when it is older than ``envelope.handle_retention_days`` (14 days) or past the
newest ``envelope.handle_max_rows`` (1,000), and a lookup applies the same two limits itself, so a row no write has removed yet still
counts as no row.

A row alone proves nothing about the current call. ``HandleRows.replayable`` checks, for the call that asks, that
the tool is still registered for its surface with access ``read`` and that the saved arguments validate against its
current input contract. Nothing here runs the call: the refusal only names it.

A table that can't be opened, read or written is the no-row outcome, never an error, and nothing is logged but the
kind of the failure: no argument value reaches a log."""

from __future__ import annotations

import json
import logging
import os
import sqlite3
import time
from collections.abc import Callable, Iterator
from contextlib import contextmanager, suppress
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING, Any, Protocol

from benchhand_contracts import violations
from benchhand_contracts.models.tool.descriptor_schema import Access

from benchhand_core.config import in_force
from benchhand_core.envelope.limits import ENTRIES
from benchhand_core.storage.layout import ProjectLayout
from benchhand_core.storage.state import StateDatabase, TableRegistry, TableSchema, read_database

if TYPE_CHECKING:
    from benchhand_core.middleware.registry import ToolRegistry
    from benchhand_core.middleware.step import CallContext, JsonObject, Surface

log = logging.getLogger("benchhand.envelope")

_SECONDS_PER_DAY = 86_400

RESULT_HANDLES_TABLE = TableSchema(
    "result_handles",
    (
        "CREATE TABLE result_handles (handle TEXT PRIMARY KEY NOT NULL, project TEXT NOT NULL,"
        " session TEXT NOT NULL, tool TEXT NOT NULL, arguments TEXT, written_at REAL NOT NULL) STRICT",
        "CREATE INDEX result_handles_written ON result_handles (written_at)",
    ),
)
"""The table, disposable: the file's table is dropped and made again when its statements differ."""

_INSERT = (
    "INSERT OR REPLACE INTO result_handles (handle, project, session, tool, arguments, written_at)"
    " VALUES (?, ?, ?, ?, ?, ?)"
)
_DELETE_OLD = "DELETE FROM result_handles WHERE written_at < ?"
_DELETE_PAST_NEWEST = (
    "DELETE FROM result_handles WHERE rowid <="
    " (SELECT rowid FROM result_handles ORDER BY rowid DESC LIMIT 1 OFFSET ?)"
)
_SELECT = (
    "SELECT project, session, tool, arguments FROM result_handles AS r WHERE handle = ? AND written_at >= ?"
    " AND (SELECT COUNT(*) FROM result_handles WHERE rowid > r.rowid) < ?"
)


class ReplayTools(Protocol):
    """What the rows ask of the tool registry."""

    def is_read(self, tool: str, surface: Surface) -> bool:
        """Whether ``tool`` is registered for ``surface`` with access ``read``."""
        ...

    def accepts(self, tool: str, arguments: JsonObject) -> bool:
        """Whether ``arguments`` validate against ``tool``'s current input contract."""
        ...


class RegistryTools:
    """``ReplayTools`` over the real tool registry."""

    def __init__(self, registry: ToolRegistry) -> None:
        self._registry = registry

    def is_read(self, tool: str, surface: Surface) -> bool:
        descriptor = self._registry.view(surface).get(tool)
        return descriptor is not None and descriptor.access == Access.read

    def accepts(self, tool: str, arguments: JsonObject) -> bool:
        try:
            schemas = self._registry.schemas(tool)
            return not violations(schemas.input.id, arguments)
        except (KeyError, ValueError):
            return False


@dataclass(frozen=True)
class HandleRow:
    """A row of ``result_handles``."""

    project: str
    session: str
    tool: str
    arguments: JsonObject | None
    """The saved arguments, or None when the row holds none."""


def project_id(root: Path) -> str:
    """The project's id in a row: its absolute folder path."""
    return str(Path(os.path.abspath(root)))


class HandleRows:
    """The ``result_handles`` table of the call's project. Each call opens the project's state database, uses it
    and closes it, so no connection outlives a call and none is shared between threads."""

    def __init__(
        self,
        tools: ReplayTools | None = None,
        *,
        retention_days: int | None = None,
        max_rows: int | None = None,
        clock: Callable[[], float] = time.time,
    ) -> None:
        self._tools = tools
        # A limit given here is the table's own; one left out is the limit in force for the call (``config.in_force``:
        # the project's, as bound), else its default (bead bhn-04j49).
        self._given = (retention_days, max_rows)
        self._clock = clock

    @property
    def _retention_s(self) -> int:
        days = self._given[0]
        return (
            in_force.value(ENTRIES["envelope.handle_retention_days"]) if days is None else days
        ) * _SECONDS_PER_DAY

    @property
    def _max_rows(self) -> int:
        rows = self._given[1]
        return in_force.value(ENTRIES["envelope.handle_max_rows"]) if rows is None else rows

    def write(
        self, context: CallContext, handle: str, tool: str | None, arguments: JsonObject | None
    ) -> None:
        """Save the row of a cut result, and remove the rows past the retention or past the newest. Nothing is
        written without an open project or a tool name; a failure leaves no row and raises nothing."""
        if tool is None or context.project_root is None:
            return
        kept = self._kept_arguments(context, tool, arguments)
        now = self._clock()
        row = (handle, project_id(context.project_root), context.session_id, tool, kept, now)
        try:
            with _opened(context) as connection:
                if connection is not None:
                    self._store(connection, row, now)
        except (sqlite3.Error, OSError, ValueError) as error:
            log.debug("result_handles write failed: %s", type(error).__name__)

    def read(self, context: CallContext, handle: str) -> HandleRow | None:
        """The row of ``handle``, or None when there is none: no project, no table, no database, a row past the
        retention or past the newest rows, whether or not a write has removed it. A read creates nothing: it opens
        no write transaction and makes no table, file or folder."""
        if context.project_root is None:
            return None
        try:
            found = self._found(context.project_root, context.state_dir, handle)
        except (sqlite3.Error, OSError, ValueError) as error:
            log.debug("result_handles read failed: %s", type(error).__name__)
            return None
        return None if found is None else _row(*found)

    def _found(
        self, root: Path, state_dir: Path | None, handle: str
    ) -> tuple[str, str, str, str | None] | None:
        """The columns of ``handle``'s row, read from the existing database without creating anything."""
        connection = read_database(ProjectLayout(Path(os.path.abspath(root))), state_dir)
        if connection is None:
            return None
        try:
            return connection.execute(
                _SELECT, (handle, self._clock() - self._retention_s, self._max_rows)
            ).fetchone()
        finally:
            connection.close()

    def replayable(self, context: CallContext, row: HandleRow) -> bool:
        """Whether the call of ``row`` may be offered again to the call's surface now: the row holds arguments,
        the row names the current project, the tool is registered for the surface with access ``read``, and the
        arguments validate against its current input contract (security review S5)."""
        if self._tools is None or row.arguments is None or context.project_root is None:
            return False
        return (
            row.project == project_id(context.project_root)
            and self._tools.is_read(row.tool, context.surface)
            and self._tools.accepts(row.tool, row.arguments)
        )

    def _kept_arguments(self, context: CallContext, tool: str, arguments: JsonObject | None) -> str | None:
        """The arguments' JSON as the row keeps it, or None: only a ``read`` tool's arguments are kept."""
        if arguments is None or self._tools is None or not self._tools.is_read(tool, context.surface):
            return None
        try:
            return json.dumps(arguments, ensure_ascii=False, allow_nan=False)
        except (TypeError, ValueError):
            return None

    def _store(self, connection: sqlite3.Connection, row: tuple[Any, ...], now: float) -> None:
        connection.execute("BEGIN IMMEDIATE")
        try:
            connection.execute(_INSERT, row)
            connection.execute(_DELETE_OLD, (now - self._retention_s,))
            connection.execute(_DELETE_PAST_NEWEST, (self._max_rows,))
        except BaseException:
            with suppress(sqlite3.Error):
                connection.execute("ROLLBACK")
            raise
        connection.execute("COMMIT")


def _row(project: str, session: str, tool: str, arguments: str | None) -> HandleRow:
    return HandleRow(project, session, tool, _decoded(arguments))


def _decoded(arguments: str | None) -> JsonObject | None:
    """The saved arguments, or None when the column is empty or doesn't hold a JSON object."""
    if arguments is None:
        return None
    try:
        value = json.loads(arguments)
    except ValueError:
        return None
    return value if isinstance(value, dict) else None


@contextmanager
def _opened(context: CallContext) -> Iterator[sqlite3.Connection | None]:
    """The open state database of the call's project as a connection, or None when none is open: the project
    folder is missing, or spec 003 leaves the database unavailable (its findings stay with its own callers)."""
    root = context.project_root
    if root is None or not root.is_dir():
        yield None
        return
    registry = TableRegistry((RESULT_HANDLES_TABLE,))
    opening = registry.open(ProjectLayout(Path(os.path.abspath(root))), context.state_dir)
    if not isinstance(opening.state, StateDatabase):
        yield None
        return
    try:
        yield opening.state.connection
    finally:
        opening.state.close()
