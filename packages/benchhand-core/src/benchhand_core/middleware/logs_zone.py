# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The logs zone the chain appends to: the chain log and the audit (spec 011, FR-034, FR-045; plan.md, Storage).

A call with a project writes under ``.benchhand/logs/`` in the project. A call with no project writes under
``logs/`` in the user state directory: the one the edge read from ``BENCHHAND_STATE_DIR``, or else the platform's
user state folder for ``benchhand`` (FR-045; spec 003, FR-042). The folders are made with the process's own
umask and no mode is set (ADR-0026).

The zone is walked one folder at a time from its anchor, the project root or the user state directory, each folder
opened by its name in the one above with ``O_NOFOLLOW`` and held by its descriptor. The caller prunes and appends
through the descriptor of the last one, so a folder swapped for a link after the walk can't send either
elsewhere. A project root is opened with ``O_NOFOLLOW`` too, so a root swapped for a link after the edge resolved
it is refused, and it is never made: a project root that has gone gets no logs. The folders above the root, and
the user state directory, are taken as they are (ADR-0026)."""

from __future__ import annotations

import errno
import os
import stat
from collections.abc import Iterable, Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path

from benchhand_core.middleware.step import CallContext
from benchhand_core.storage.atomic import make_dirs as make_dirs_synced
from benchhand_core.storage.atomic import sync_fd
from benchhand_core.storage.layout import ProjectLayout
from benchhand_core.storage.state import user_folders

_LAYOUT = ProjectLayout(Path())
"""A layout rooted at the empty path, so that its zone paths are the parts below any anchor."""
PROJECT_LOGS = _LAYOUT.logs
"""The logs zone, relative to the project root (spec 003's layout)."""
AUDIT_LOGS = _LAYOUT.audit_logs
"""The audit folder inside it, relative to the project root (spec 003's layout)."""
STATE_LOGS = Path("logs")  # FR-045: fixed at <state>/logs/audit/, independent of the project layout.
"""The logs zone of a call with no project, relative to the user state directory (FR-045)."""


class InsideRefusedError(OSError):
    """The call's logs zone lies at or below the folder it refused to open, so nothing is written there."""


class RedirectedError(OSError):
    """A folder of the call's logs zone, from the project root or the state directory's ``logs/`` down, is a link, so nothing is made, appended or removed through it and the files it leads to stay as they are."""


_ANCHOR_FLAGS = os.O_RDONLY | os.O_DIRECTORY | os.O_CLOEXEC
_FOLDER_FLAGS = _ANCHOR_FLAGS | os.O_NOFOLLOW
_NOT_A_FOLDER = (errno.ELOOP, errno.ENOTDIR)
"""What opening a link with ``O_DIRECTORY | O_NOFOLLOW`` raises: ``ENOTDIR`` on Linux, ``ELOOP`` on macOS."""


@dataclass(frozen=True)
class ZoneFolder:
    """A folder of the logs zone: the path it was reached by, and the descriptor that holds it open."""

    path: Path
    descriptor: int


@contextmanager
def open_zone(context: CallContext, *private: str, refused: Path | None = None) -> Iterator[ZoneFolder]:
    """The call's logs zone, or the folder ``private`` names inside it, made when missing and held open while the
    block runs. Raises ``OSError`` when a folder can't be made or opened, and :class:`RedirectedError`, before
    anything is made below it, when a folder of the zone is a link. A project root at or below ``refused``, a
    folder the call refused to open as a project (``CallState.refused_folder``), gets nothing: the zone is then
    the user state directory's. When that directory lies at or below ``refused`` too, such as a refused open of
    the home folder, nothing is made and :class:`InsideRefusedError` is raised, so a refused open writes nothing
    into its folder. The final folder, ``private`` included, is resolved before any of it is made, so a link that
    leads into ``refused`` is refused too."""
    root = context.project_root
    if root is not None and refused is not None and root.resolve().is_relative_to(refused):
        root = None
    if root is not None:
        anchor, anchor_flags = root, _FOLDER_FLAGS  # the project root: never made, and a link is refused
        folder = root / PROJECT_LOGS
    else:
        # STUB(bhn-mol-fvtx.5): the MCP edge still has to resolve BENCHHAND_STATE_DIR into CallContext.state_dir;
        # until it does, a no-project MCP call writes under the platform user state folder.
        anchor, anchor_flags = user_folders(context.state_dir).state, _ANCHOR_FLAGS
        folder = anchor / STATE_LOGS
    folder = folder.joinpath(*private)
    if refused is not None and folder.resolve().is_relative_to(refused):
        raise InsideRefusedError
    if root is None:
        make_dirs_synced(anchor)
    descriptor = _walk(anchor, anchor_flags, folder.relative_to(anchor).parts)
    try:
        yield ZoneFolder(folder, descriptor)
    finally:
        os.close(descriptor)


def _walk(anchor: Path, anchor_flags: int, parts: Iterable[str]) -> int:
    """The descriptor of the folder ``parts`` name below ``anchor``, each opened in the one above and made when
    missing. ``anchor`` is opened with ``anchor_flags``: a link there raises :class:`RedirectedError` when they
    hold ``O_NOFOLLOW``. Links above ``anchor`` are followed; one below it raises :class:`RedirectedError`."""
    descriptor = _open_anchor(anchor, anchor_flags)
    try:
        for part in parts:
            parent, descriptor = descriptor, _open_or_make(descriptor, part)
            os.close(parent)
    except BaseException:
        os.close(descriptor)
        raise
    return descriptor


def _open_anchor(anchor: Path, flags: int) -> int:
    try:
        return os.open(anchor, flags)
    except OSError as failed:
        if failed.errno in _NOT_A_FOLDER and anchor.is_symlink():
            raise RedirectedError from None
        raise


def _open_or_make(parent: int, name: str) -> int:
    """The folder ``name`` in the folder open at ``parent``, made and the parent synced when it is missing."""
    try:
        return _open_folder(parent, name)
    except FileNotFoundError:
        pass
    try:
        os.mkdir(name, dir_fd=parent)
    except FileExistsError:
        pass  # another process made it first; the open says what holds the name
    else:
        sync_fd(parent)
    return _open_folder(parent, name)


def _open_folder(parent: int, name: str) -> int:
    try:
        return os.open(name, _FOLDER_FLAGS, dir_fd=parent)
    except OSError as failed:
        if failed.errno in _NOT_A_FOLDER and _is_link(parent, name):
            raise RedirectedError from None
        raise


def _is_link(parent: int, name: str) -> bool:
    try:
        return stat.S_ISLNK(os.stat(name, dir_fd=parent, follow_symlinks=False).st_mode)
    except OSError:
        return False
