# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The logs zone the chain appends to: the chain log and the audit (spec 011, FR-034, FR-045; plan.md, Storage).

A call with a project writes under ``.benchhand/logs/`` in the project. A call with no project writes under
``logs/`` in the user state directory: the one the edge read from ``BENCHHAND_STATE_DIR``, or else the platform's
user state folder for ``benchhand`` (FR-045; spec 003, FR-042). The folders are made with the process's own
umask and no mode is set (ADR-0026)."""

from __future__ import annotations

from pathlib import Path

from benchhand_core.middleware.step import CallContext
from benchhand_core.storage.atomic import make_dirs as make_dirs_synced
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
    """A folder of the call's logs zone, from the project's ``.benchhand/`` or the state directory's ``logs/`` down,
    is a link, so nothing is made, appended or removed through it and the files it leads to stay as they are."""


def _refuse_links(anchor: Path, folder: Path) -> None:
    """Raise :class:`RedirectedError` when a folder between ``anchor``, left out, and ``folder`` is a link."""
    current = anchor
    for part in folder.relative_to(anchor).parts:
        current = current / part
        if current.is_symlink():
            raise RedirectedError


def make_dirs(context: CallContext, *private: str, refused: Path | None = None) -> Path:
    """The call's logs zone, or the folder ``private`` names inside it, made when missing. Raises ``OSError`` when a
    folder can't be made, and :class:`RedirectedError`, before anything is made, when a folder of the zone is a link.
    A project root at or below ``refused``, a folder the call refused to open as a project
    (``CallState.refused_folder``), gets nothing: the zone is then the user state directory's. When that directory
    lies at or below ``refused`` too, such as a refused open of the home folder, nothing is made and
    :class:`InsideRefusedError` is raised, so a refused open writes nothing into its folder. The final folder,
    ``private`` included, is resolved before any of it is made, so a link that leads into ``refused`` is refused too."""
    root = context.project_root
    if root is not None and refused is not None and root.resolve().is_relative_to(refused):
        root = None
    if root is not None:
        anchor = root
        folder = root / PROJECT_LOGS
    else:
        # STUB(bhn-mol-fvtx.5): the MCP edge still has to resolve BENCHHAND_STATE_DIR into CallContext.state_dir;
        # until it does, a no-project MCP call writes under the platform user state folder.
        anchor = user_folders(context.state_dir).state
        folder = anchor / STATE_LOGS
    folder = folder.joinpath(*private)
    if refused is not None and folder.resolve().is_relative_to(refused):
        raise InsideRefusedError
    _refuse_links(anchor, folder)
    make_dirs_synced(folder)
    return folder
