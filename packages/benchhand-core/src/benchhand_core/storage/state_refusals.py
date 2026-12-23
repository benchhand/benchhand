# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The state database's refusals and findings: why an open leaves the work without the file, and what it says.

Split out of `benchhand_core.storage.state`, which re-exports every name here (spec 003, FR-039 to FR-043)."""

from __future__ import annotations

import errno
import os
import sqlite3
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass, replace
from enum import StrEnum
from pathlib import Path

from benchhand_contracts import Finding
from benchhand_contracts.models.common.finding_schema import Severity

from benchhand_core.storage.inside import resolve_refusing_loops
from benchhand_core.storage.layout import ProjectLayout
from benchhand_core.storage.lock import LOCK_PATH

_SUBJECT = "state database"

# SQLite's primary result codes (https://sqlite.org/rescode.html). `sqlite_errorcode` is the extended code;
# its low byte is the primary one, so SQLITE_IOERR_CORRUPTFS (an I/O error) never counts as damage.
_BUSY_CODES = frozenset({5, 6})  # SQLITE_BUSY, SQLITE_LOCKED
_READ_ONLY_CODES = frozenset({3, 8, 23})  # SQLITE_PERM, SQLITE_READONLY, SQLITE_AUTH
_DAMAGED_CODES = frozenset({11, 26})  # SQLITE_CORRUPT, SQLITE_NOTADB: the only codes that allow a reset
_INTERRUPTED = 9  # SQLITE_INTERRUPT, from the integrity check's deadline

_READ_ONLY_ERRNOS = frozenset({errno.EACCES, errno.EPERM, errno.EROFS})


class StateUnavailableReason(StrEnum):
    """Why no database is open; the work runs without it (FR-040, FR-042, FR-063)."""

    locked = "locked"
    read_only = "read_only"
    io_error = "io_error"
    check_timeout = "check_timeout"
    kept_table_changed = "kept_table_changed"
    foreign_project = "foreign_project"
    inside_project = "inside_project"
    path_refused = "path_refused"


@dataclass(frozen=True)
class StateUnavailable:
    """No database: the reason none could be opened."""

    reason: StateUnavailableReason

    @property
    def available(self) -> bool:
        return False


@dataclass(frozen=True)
class _Location:
    root: Path  # the project folder, whose project lock a reset holds
    anchor: Path  # the allowed root: the project, or the state directory; the user's choice
    folder: tuple[str, ...]  # the parts from the anchor to the database's folder
    name: str  # the database file in that folder
    project_file: str | None  # in a state subfolder, the file that records the project path
    project: bytes  # the resolved project path, as the project file holds it

    @property
    def in_project(self) -> bool:
        """Findings name a project path; outside the project only the state subfolder's hex name."""
        return self.project_file is None

    def shown(self, *names: str) -> str:
        return "/".join((*self.folder, *names))


def _location(layout: ProjectLayout, state_dir: Path | None) -> _Location:
    if state_dir is None:
        root = Path(os.path.abspath(layout.root))
        database = replace(layout, root=root).state_database
        folder = database.parent.relative_to(root).parts
        return _Location(root, root, folder, database.name, None, b"")
    try:
        root = resolve_refusing_loops(layout.root)
        # One resolved path for the containment check and the open, so a link followed by `..` can't pass
        # the check as one folder and open as another.
        anchor = resolve_refusing_loops(state_dir)
    except (OSError, RuntimeError):
        # The error names host paths, so the finding doesn't carry it (FR-065).
        message = "The project path or the state directory can't be resolved, so no database was opened."
        raise _bare_refusal(StateUnavailableReason.path_refused, "storage.path_refused", message) from None
    if anchor.is_relative_to(root):
        message = "The state directory lies inside the project, so no database was opened there (FR-042)."
        raise _bare_refusal(StateUnavailableReason.inside_project, "storage.path_refused", message)
    resolved = replace(layout, root=root)
    database = resolved.moved_state_database(anchor)
    folder = database.parent.relative_to(anchor).parts
    project_file = resolved.state_project_file(anchor).name
    return _Location(root, anchor, folder, database.name, project_file, os.fsencode(root) + b"\n")


class _Refusal(Exception):
    """No database: the reason and the finding that reports it."""

    def __init__(self, reason: StateUnavailableReason, finding: Finding) -> None:
        super().__init__(reason.value)
        self.reason = reason
        self.finding = finding


class _ResetReason(StrEnum):
    unreadable = "it couldn't be read as a database"
    integrity = "it failed its integrity check"
    found_earlier = "an earlier open found it damaged and was cut short while moving it aside"


class _Reset(Exception):
    """Confirmed corruption."""

    def __init__(self, reason: _ResetReason) -> None:
        super().__init__(reason.value)
        self.reason = reason


_UNAVAILABLE_MESSAGES = {
    StateUnavailableReason.locked: "is locked by another process",
    StateUnavailableReason.read_only: "can't be written",
    StateUnavailableReason.io_error: "can't be opened",
    StateUnavailableReason.check_timeout: "took longer than its integrity check's deadline",
}
_OUTSIDE = "resolves outside its allowed folder"
_NOT_REGULAR = "isn't a regular file"
_LINKED = "is a link"


def _finding(location: _Location, severity: Severity, code: str, shown: str, message: str) -> Finding:
    fields = {"code": code, "severity": severity, "subject": _SUBJECT, "message": message}
    if location.in_project:
        fields["path"] = shown
    return Finding.model_validate(fields)


def _bare_refusal(reason: StateUnavailableReason, code: str, message: str) -> _Refusal:
    """A refusal before any location is known; it names no path at all."""
    finding = Finding.model_validate(
        {"code": code, "severity": Severity.error, "subject": _SUBJECT, "message": message}
    )
    return _Refusal(reason, finding)


def _unavailable(location: _Location, reason: StateUnavailableReason, shown: str) -> _Refusal:
    message = (
        f"{_where(location, shown)} {_UNAVAILABLE_MESSAGES[reason]}; the work runs without the database."
    )
    return _Refusal(reason, _finding(location, Severity.info, "state.unavailable", shown, message))


def _path_refused(location: _Location, shown: str, why: str) -> _Refusal:
    message = f"{_where(location, shown)} {why}, so it wasn't used."
    finding = _finding(location, Severity.error, "storage.path_refused", shown, message)
    return _Refusal(StateUnavailableReason.path_refused, finding)


def _foreign_project(location: _Location, why: str) -> _Refusal:
    shown = location.shown()
    message = f"{_where(location, shown)} {why}, so it was left unread."
    finding = _finding(location, Severity.info, "state.foreign_project", shown, message)
    return _Refusal(StateUnavailableReason.foreign_project, finding)


def _check_skipped(location: _Location) -> Finding:
    shown = location.shown(location.name)
    message = (
        f"{_where(location, shown)} is past its integrity check's page budget, so the check was skipped."
    )
    return _finding(location, Severity.info, "state.check_skipped", shown, message)


def _state_reset(location: _Location, reason: _ResetReason, kept: str) -> Finding:
    shown = location.shown(location.name)
    message = (
        f"{_where(location, shown)} was moved aside to {kept} and replaced by a fresh database,"
        f" because {reason.value}."
    )
    return _finding(location, Severity.info, "state.reset", shown, message)


def _journal_reset(location: _Location, kept: str, held: bool | None) -> Finding:
    """The jobs a reset moved aside with the file: `held` is True when the file held some, None when that
    couldn't be checked."""
    shown = location.shown(location.name)
    if held is None:
        message = f"The jobs in {_where(location, shown)} couldn't be checked; {kept} keeps whatever it held."
    else:
        message = f"{_where(location, shown)} held jobs; the job journal lost them, and {kept} keeps them."
    return _finding(location, Severity.info, "jobs.journal_reset", shown, message)


def _kept_table_changed(location: _Location, table: str) -> _Refusal:
    shown = location.shown(location.name)
    message = (
        f"{_where(location, shown)} holds a {table} table that this benchhand defines differently. A kept"
        " table is never dropped, so the file was kept and the work runs without the database."
    )
    finding = _finding(location, Severity.warning, "state.kept_table_changed", shown, message)
    return _Refusal(StateUnavailableReason.kept_table_changed, finding)


def _where(location: _Location, shown: str) -> str:
    """How a message names `shown`: the project path, or a name in the state subfolder named by its hex."""
    if location.in_project:
        return shown
    subfolder = "/".join(location.folder)
    name = shown[len(subfolder) + 1 :]
    return f"{name} in state subfolder {subfolder}" if name else f"State subfolder {subfolder}"


def _os_refusal(location: _Location, shown: str, exc: OSError) -> _Refusal:
    return _unavailable(location, _os_reason(exc), shown)


def _os_reason(exc: OSError) -> StateUnavailableReason:
    if exc.errno in _READ_ONLY_ERRNOS:
        return StateUnavailableReason.read_only
    return StateUnavailableReason.io_error


def _lock_refused(reason: StateUnavailableReason) -> _Refusal:
    """A refusal of the project lock. It names the lock's project-relative path, which lies in the project
    whichever folder holds the database."""
    if reason is StateUnavailableReason.path_refused:
        severity = Severity.error
        code = "storage.path_refused"
        message = f"{LOCK_PATH} {_OUTSIDE}, so it wasn't used."
    else:
        severity = Severity.info
        code = "state.unavailable"
        message = f"{LOCK_PATH} {_UNAVAILABLE_MESSAGES[reason]}; the work runs without the database."
    fields = {"code": code, "severity": severity, "subject": _SUBJECT, "path": LOCK_PATH, "message": message}
    return _Refusal(reason, Finding.model_validate(fields))


@contextmanager
def _guard(location: _Location, shown: str) -> Iterator[None]:
    """Turn an OS error on `shown` into a refusal: a write refused, or none possible."""
    try:
        yield
    except OSError as exc:
        raise _os_refusal(location, shown, exc) from None


def _sqlite_outcome(location: _Location, exc: sqlite3.Error) -> _Refusal | _Reset:
    """Only a corrupt or not-a-database code is evidence for a reset; every other code leaves the file be."""
    extended = getattr(exc, "sqlite_errorcode", None)
    primary = extended & 0xFF if isinstance(extended, int) else None
    shown = location.shown(location.name)
    if primary in _DAMAGED_CODES:
        return _Reset(_ResetReason.unreadable)
    if primary in _BUSY_CODES:
        return _unavailable(location, StateUnavailableReason.locked, shown)
    if primary in _READ_ONLY_CODES:
        return _unavailable(location, StateUnavailableReason.read_only, shown)
    if primary == _INTERRUPTED:
        return _unavailable(location, StateUnavailableReason.check_timeout, shown)
    # SQLITE_CANTOPEN, SQLITE_IOERR and the rest say nothing about the file's bytes.
    return _unavailable(location, StateUnavailableReason.io_error, shown)
