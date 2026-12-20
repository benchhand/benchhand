# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""Contained file access for the flow engine (spec 001, FR-062; ADR-0026).

A project file is read only when it resolves inside the project folder (`inside`), and only when it is a regular
file, up to the fixed text cap (`read_regular`). A path that resolves outside its root gives
`flow.file.outside_root`, and one that names anything but a regular file gives `flow.file.not_regular`, before any
byte of it is read. A link that resolves inside the root is followed (ADR-0026). A finding names the path and says
no more: no value of the file and no operating-system text.

Each read takes the record store's byte bound of its path, `store.byte_limit`: `record.yaml_max_bytes` for a YAML
file, else the fixed `MAX_DOCUMENT_BYTES`, so a record file past it gives `record.too_large`; a caller may pass a
byte bound of its own as well.

A root is a folder's path, or a `ProjectAnchor`: the project folder opened once, whose device and inode a caller
compares to tell that the path still names the same folder.
"""

from __future__ import annotations

import contextlib
import hashlib
import os
from collections.abc import Iterator
from dataclasses import dataclass
from pathlib import Path

from benchhand_contracts import Finding

from benchhand_core.flow.findings import NOT_REGULAR, OUTSIDE_ROOT
from benchhand_core.flow.records import safe_path
from benchhand_core.record import documents, store
from benchhand_core.record.errors import RecordTooLargeError
from benchhand_core.record.finding import error
from benchhand_core.record.store import DECISION_FILE
from benchhand_core.storage.inside import (
    FileOverCapError,
    NotRegularFileError,
    PathOutsideRootError,
    inside,
    read_regular,
)

_MESSAGES = {
    OUTSIDE_ROOT: "this path leaves its root",
    NOT_REGULAR: "this path names something other than a regular file",
}


class FlowFileError(Exception):
    """A path the flow engine refuses to open: `code` is `OUTSIDE_ROOT` or `NOT_REGULAR`."""

    def __init__(self, code: str, path: str) -> None:
        super().__init__(_MESSAGES[code])
        self.code = code
        self.path = path

    def finding(self) -> Finding:
        return error(self.code, safe_path(self.path), _MESSAGES[self.code])


class FileOverBoundError(Exception):
    """The file at `path` is over its caller's byte bound `max_bytes`: the read stopped at the bound, before the
    record store's own bound, and nothing of the file is given."""

    def __init__(self, path: str, max_bytes: int) -> None:
        super().__init__("this file is over its caller's byte bound")
        self.path = path
        self.max_bytes = max_bytes


def sha256_hex(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


@dataclass(frozen=True)
class ProjectAnchor:
    """The project folder at `path`, opened once as `fd`; a walk from it never reopens the path."""

    path: Path
    fd: int


Root = Path | ProjectAnchor


def root_path(root: Root) -> Path:
    return root.path if isinstance(root, ProjectAnchor) else root


@contextlib.contextmanager
def project_anchor(root: Root) -> Iterator[ProjectAnchor]:
    """`root` opened once, or the anchor it already is."""
    if isinstance(root, ProjectAnchor):
        yield root
        return
    fd = os.open(root, os.O_RDONLY | os.O_DIRECTORY | os.O_CLOEXEC)
    try:
        yield ProjectAnchor(root, fd)
    finally:
        os.close(fd)


def read_confined(root: Root, path: str, *, max_bytes: int | None = None) -> bytes | None:
    """The bytes of the regular file at the relative `path` inside the folder `root`, None when it or one of its
    folders is absent. A file past the record store's bound gives RecordTooLargeError. With the caller's bound
    `max_bytes` as well, a file past the caller's bound gives FileOverBoundError, whether or not it is also past
    the record store's, and only a file past the record store's bound alone gives RecordTooLargeError. The file's
    size is checked against both bounds before a byte of it is read, so the read stops at the smaller."""
    record = store.byte_limit(path)
    cap = record.value if max_bytes is None else min(max_bytes, record.value)
    try:
        return read_regular(inside(root_path(root), path), cap)
    except PathOutsideRootError:
        raise FlowFileError(OUTSIDE_ROOT, path) from None
    except (FileNotFoundError, NotADirectoryError):
        return None
    except NotRegularFileError:
        raise FlowFileError(NOT_REGULAR, path) from None
    except FileOverCapError as over:
        size = over.cap + 1 if over.size is None else over.size
        if max_bytes is not None and size > max_bytes:
            raise FileOverBoundError(path, max_bytes) from None
        raise RecordTooLargeError(path, record) from None


UNREADABLE = "unreadable"
"""What `current_digest` gives for a file that no longer reads: it is no sha256, so it never equals a digest taken
earlier."""


def current_digest(root: Root, path: str) -> str | None:
    """The sha256 of the file at `path` now, None when it is absent, and `UNREADABLE` when it no longer reads: it
    became a folder or another non-regular file, or grew past the record store's bound. The write boundary's last
    check asks this of a file it read earlier, where a file that no longer reads is a file that changed."""
    try:
        data = read_confined(root, path)
    except (FlowFileError, RecordTooLargeError):
        return UNREADABLE
    return None if data is None else sha256_hex(data)


def decision_files(root: Root) -> tuple[str, ...]:
    """The project path of each decision file, named DR-###-<slug>.md, in name order; none when the folder is
    absent."""
    try:
        names = os.listdir(inside(root_path(root), documents.DECISIONS_DIR))
    except PathOutsideRootError:
        raise FlowFileError(OUTSIDE_ROOT, documents.DECISIONS_DIR) from None
    except FileNotFoundError:
        return ()
    return tuple(documents.decision_path(name) for name in sorted(names) if DECISION_FILE.fullmatch(name))
