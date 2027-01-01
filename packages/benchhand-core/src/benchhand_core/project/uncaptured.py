# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The documents a save leaves out (bead bhn-lnuka): files below the project folder that look like something the
owner keeps, a Markdown page, a PDF, a picture or a spreadsheet, and that the capture didn't take.

A version holds the source a capture takes (:mod:`~benchhand_core.project.capture`): the named paths, ``lib/**``,
``assets/**``, ``docs/**``, ``explorations/**`` and the ``[source] extra`` globs. A document anywhere else, such as
a ``guides/print.md`` or a ``README.md`` beside ``benchhand.toml``, is in no version, so :func:`left_out_documents`
names it in one ``save.documents_left_out`` warning with the fix: move it under ``docs/``, or add a glob for it to
``[source] extra``. The warning never stops the save.

The walk is contained and bounded. It opens each folder from the project folder's descriptor with no link followed,
lists a link as nothing (the capture keeps a link it takes as its target text, never as a document), and enters no
folder that is never source (``.benchhand/``, ``exports/``), no hidden folder (``.git``, ``.venv`` and other caches),
no ``node_modules`` or ``__pycache__``, no nested repository and no folder a git ignore rule hides; a file an ignore
rule hides is left out on purpose, so it isn't named either. A folder the operating system won't list is skipped.
It looks at :data:`SCAN_ENTRIES_CAP` entries at most, and a warning of a walk that stopped there says so."""

from __future__ import annotations

import os
from collections.abc import Collection
from dataclasses import dataclass, field
from pathlib import Path, PurePosixPath

import pygit2
from benchhand_contracts import Finding

from benchhand_core.project.source_read import Unreadable, project_root
from benchhand_core.record.finding import warning
from benchhand_core.record.ignore import is_junk

__all__ = ["DOCUMENTS_LEFT_OUT", "DOCUMENT_SUFFIXES", "NAMES_SHOWN", "SCAN_ENTRIES_CAP", "left_out_documents"]

DOCUMENTS_LEFT_OUT = "save.documents_left_out"
DOCUMENT_SUFFIXES = frozenset(
    {
        ".md",
        ".markdown",
        ".pdf",
        ".png",
        ".jpg",
        ".jpeg",
        ".gif",
        ".webp",
        ".svg",
        ".tif",
        ".tiff",
        ".heic",
        ".bmp",
        ".csv",
        ".ods",
        ".xls",
        ".xlsx",
        ".odt",
        ".docx",
    }
)
"""The suffixes of a file that looks like a document the owner keeps: text pages, PDFs, pictures, spreadsheets."""
SCAN_ENTRIES_CAP = 20_000
"""The most folder entries one walk looks at, so a project folder that holds a large tree stays cheap to save."""
NAMES_SHOWN = 10
"""The most paths the warning names; it counts the rest."""
_NEVER_SOURCE = frozenset({".benchhand", "exports"})
_CACHES = frozenset({"node_modules", "__pycache__"})
_SEARCH = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW | os.O_CLOEXEC


@dataclass
class _Walk:
    repo: pygit2.Repository
    prefix: str
    held: Collection[str]
    found: list[str] = field(default_factory=list)
    seen: int = 0

    @property
    def stopped(self) -> bool:
        return self.seen >= SCAN_ENTRIES_CAP

    def scan(self, fd: int, base: str) -> None:
        try:
            with os.scandir(fd) as listed:
                children = sorted(listed, key=lambda entry: entry.name)
        except OSError:
            return
        for child in children:
            if self.stopped:
                return
            self.seen += 1
            path = f"{base}{child.name}"
            if child.is_symlink() or is_junk(PurePosixPath(path)):
                continue
            if child.is_dir(follow_symlinks=False):
                self._folder(fd, child.name, path)
            elif self._document(path):
                self.found.append(path)

    def _document(self, path: str) -> bool:
        if PurePosixPath(path).suffix.lower() not in DOCUMENT_SUFFIXES or path in self.held:
            return False
        return not self.repo.path_is_ignored(self.prefix + path)

    def _folder(self, parent: int, name: str, path: str) -> None:
        if (path in _NEVER_SOURCE or name.startswith(".") or name in _CACHES) or self.repo.path_is_ignored(
            f"{self.prefix}{path}/"
        ):
            return
        try:
            fd = os.open(name, _SEARCH, dir_fd=parent)
        except OSError:
            return
        try:
            if not _nested_repository(fd):
                self.scan(fd, f"{path}/")
        finally:
            os.close(fd)


def _nested_repository(fd: int) -> bool:
    try:
        os.stat(".git", dir_fd=fd, follow_symlinks=False)
    except OSError:
        return False
    return True


def left_out_documents(
    repo: pygit2.Repository, folder: Path, project_path: str, captured: Collection[str]
) -> Finding | None:
    """The ``save.documents_left_out`` warning of the project in ``folder``, at ``project_path`` in the worktree of
    ``repo``, whose capture holds the worktree-relative paths ``captured``; None when no document is left out."""
    prefix = "" if project_path == "." else f"{project_path}/"
    held = frozenset(path.removeprefix(prefix) for path in captured if path.startswith(prefix))
    walk = _Walk(repo, prefix, held)
    try:
        with project_root(folder) as root:
            top = os.open(".", _SEARCH, dir_fd=root)
            try:
                walk.scan(top, "")
            finally:
                os.close(top)
    except (OSError, Unreadable):
        return None
    if not walk.found:
        return None
    return _warning(walk.found, stopped=walk.stopped)


def _warning(found: list[str], *, stopped: bool) -> Finding:
    shown = ", ".join(found[:NAMES_SHOWN])
    rest = len(found) - NAMES_SHOWN
    more = f" and {rest:,} more" if rest > 0 else ""
    partial = (
        f"; the look stopped after {SCAN_ENTRIES_CAP:,} entries, so there may be more" if stopped else ""
    )
    count = "1 file" if len(found) == 1 else f"{len(found):,} files"
    message = (
        f"{count} below the project folder look like documents and are in no version: {shown}{more}{partial}. "
        "A version keeps the project files, lib/, assets/, docs/, explorations/ and the [source] extra globs"
    )
    action = (
        "Move each document you want kept under docs/, or add a glob for it to [source] extra in benchhand.toml, "
        "then save again"
    )
    return warning(DOCUMENTS_LEFT_OUT, found[0], message, action=action)
