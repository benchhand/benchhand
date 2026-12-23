# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The state database's folders: the machine folder, the state subfolder's marker and the files SQLite opens.

Split out of `benchhand_core.storage.state`, which re-exports every name here (spec 003, FR-042, FR-063)."""

from __future__ import annotations

import fcntl
import os
import stat
import time
from collections.abc import Iterator
from contextlib import ExitStack, contextmanager
from pathlib import Path

from benchhand_core.storage.atomic import make_dirs
from benchhand_core.storage.inside import (
    FileOverCapError,
    NotRegularFileError,
    PathOutsideRootError,
    inside,
    read_regular,
)
from benchhand_core.storage.state_refusals import (
    _LINKED,
    _NOT_REGULAR,
    _OUTSIDE,
    StateUnavailableReason,
    _bare_refusal,
    _foreign_project,
    _guard,
    _Location,
    _os_refusal,
    _path_refused,
    _unavailable,
)
from benchhand_core.storage.state_tables import StateLimits

# SQLite's own sidecars of a database file, moved aside with it by a reset.
_SIDECAR_SUFFIXES = ("-wal", "-shm", "-journal")

# A fixed bound, not a setting: one byte past Linux's PATH_MAX (4096), the longest project path a state
# subfolder's `project` marker can record; a longer marker is no path.
_MARKER_MAX_BYTES = 4096 + 1

_GATE_POLL_S = 0.01


def _contained(location: _Location, folder: Path, name: str) -> Path:
    """`name` in the checked `folder`, resolved inside it (FR-063); a refusal when it leads out."""
    shown = location.shown(name)
    try:
        return inside(folder, name)
    except PathOutsideRootError:
        raise _path_refused(location, shown, _OUTSIDE) from None
    except (OSError, RuntimeError):
        raise _unavailable(location, StateUnavailableReason.io_error, shown) from None


def _checked_folder(location: _Location) -> Path:
    """The database's folder, resolved once inside its allowed root, the project or the state directory.

    The machine folder `.benchhand` must not be a link, by `os.lstat` on its own path, so it can't alias another
    folder of the project. A state subfolder must also lie outside the project (FR-042). The marker, the
    database and its sidecars are each checked against this one folder, so none can reach another project's
    subfolder or the project.
    """
    shown = location.shown()
    if location.in_project:
        _refuse_linked_folder(location)
    try:
        folder = inside(location.anchor, Path(*location.folder))
    except PathOutsideRootError:
        raise _path_refused(location, shown, _OUTSIDE) from None
    except (OSError, RuntimeError):
        raise _unavailable(location, StateUnavailableReason.io_error, shown) from None
    if not location.in_project and folder.is_relative_to(location.root):
        message = "The state subfolder resolves inside the project, so no database was opened there (FR-042)."
        raise _bare_refusal(StateUnavailableReason.inside_project, "storage.path_refused", message)
    return folder


def _refuse_linked_folder(location: _Location) -> None:
    """Refuse `.benchhand` when its own entry is a link; an absent one is created later."""
    shown = location.shown()
    try:
        found = os.lstat(location.anchor.joinpath(*location.folder))
    except FileNotFoundError:
        return
    except OSError as exc:
        raise _os_refusal(location, shown, exc) from None
    if stat.S_ISLNK(found.st_mode):
        raise _path_refused(location, shown, _LINKED)


def _made_folder(location: _Location) -> Path:
    """The checked folder of the database, created when it is absent."""
    folder = _checked_folder(location)
    with _guard(location, location.shown()):
        make_dirs(folder)
    return folder


def _check_files(location: _Location, folder: Path) -> None:
    """The database and each sidecar that exists resolve inside `folder` and are regular files there by
    `os.lstat`, so SQLite never opens a link, a FIFO or a file elsewhere (FR-063).
    """
    for name in (location.name, *(location.name + suffix for suffix in _SIDECAR_SUFFIXES)):
        shown = location.shown(name)
        _contained(location, folder, name)
        try:
            found = os.lstat(folder / name)
        except FileNotFoundError:
            continue
        except OSError as exc:
            raise _os_refusal(location, shown, exc) from None
        if not stat.S_ISREG(found.st_mode):
            raise _unavailable(location, StateUnavailableReason.io_error, shown)


class OpenGateBusyError(Exception):
    """Another opener or a reset held the database folder's open gate past the wait."""


@contextmanager
def open_gate(folder: Path, operation: int, wait_s: float) -> Iterator[None]:
    """The open gate of the database in `folder`: `fcntl.flock` on a handle of the folder, waited for up to
    `wait_s`, then released.

    Every opener holds it shared (`fcntl.LOCK_SH`) from its checks to its open, and a reset, or an opener that
    finishes one cut short, holds it exclusively (`fcntl.LOCK_EX`) while it moves names and opens the fresh
    file, so no opener checks or opens a name while a reset is moving it. Raises `OpenGateBusyError` past the
    wait, and `OSError` when the folder can't be opened or locked.
    """
    fd = os.open(folder, os.O_RDONLY | os.O_DIRECTORY | os.O_CLOEXEC)
    try:
        deadline = time.monotonic() + wait_s
        while True:
            try:
                fcntl.flock(fd, operation | fcntl.LOCK_NB)
                break
            except BlockingIOError:
                if time.monotonic() >= deadline:
                    raise OpenGateBusyError from None
                time.sleep(_GATE_POLL_S)
        try:
            yield
        finally:
            fcntl.flock(fd, fcntl.LOCK_UN)
    finally:
        os.close(fd)


@contextmanager
def _gate(location: _Location, folder: Path, operation: int, limits: StateLimits) -> Iterator[None]:
    """`open_gate` for the busy timeout; a gate that can't be taken leaves the database unavailable."""
    shown = location.shown(location.name)
    stack = ExitStack()
    try:
        stack.enter_context(open_gate(folder, operation, limits.busy_timeout_s))
    except OpenGateBusyError:
        raise _unavailable(location, StateUnavailableReason.locked, shown) from None
    except OSError:
        raise _unavailable(location, StateUnavailableReason.io_error, shown) from None
    with stack:
        yield


def _claim_subfolder(location: _Location, folder: Path) -> None:
    """Record the project path in a new, empty subfolder, or refuse one that isn't this project's (FR-042).

    A subfolder whose marker is absent or empty is claimed only if it holds nothing else: state with no
    record of its project is never adopted.
    """
    assert location.project_file is not None
    marker = _contained(location, folder, location.project_file)
    shown = location.shown(location.project_file)
    with _guard(location, shown):
        entries = set(os.listdir(folder))
        exists = location.project_file in entries
        if exists:
            recorded = _read_marker(location, marker, _MARKER_MAX_BYTES)
            if recorded == location.project:
                return
            if recorded:
                raise _foreign_project(location, "records another project's path")
        if entries - {location.project_file}:
            raise _foreign_project(location, "holds state but no record of its project")
        # Create the marker, or fill the empty one a stopped create left.
        with marker.open("wb" if exists else "xb") as file:
            file.write(location.project)


def _read_marker(location: _Location, marker: Path, cap: int) -> bytes | None:
    """The marker's bytes, or None when it is longer than any path it could record."""
    try:
        return read_regular(marker, cap)
    except NotRegularFileError:
        raise _path_refused(location, location.shown(marker.name), _NOT_REGULAR) from None
    except FileOverCapError:
        return None
