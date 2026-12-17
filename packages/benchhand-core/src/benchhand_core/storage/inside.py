# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""Containment of user-named paths, and bounded reads of regular files (spec 003, FR-063; spec 005, FR-080;
ADR-0026 decision 2).

`inside` resolves a path below an allowed root and refuses one that resolves outside it. `read_regular` reads a
regular file up to a cap and refuses anything else, so a FIFO can't hang a read and a huge file can't exhaust
memory. `sha256_regular` digests a regular file by streaming it, for cited files with no size limit. Each caller
passes its own root and cap. Neither makes a link, owner, mode or identity check: a link that
resolves inside the root is followed (ADR-0026).
"""

from __future__ import annotations

import errno
import hashlib
import os
import stat
from pathlib import Path

_READ = os.O_RDONLY | os.O_NONBLOCK | os.O_CLOEXEC  # a FIFO opens at once instead of waiting for a writer


def resolve_refusing_loops(path: Path) -> Path:
    """`path` resolved, with a symbolic-link loop an OSError. Python 3.12 raised RuntimeError for a loop; 3.13
    returns the path unresolved, so a stat finds the loop."""
    path = path.resolve()
    try:
        path.stat()
    except OSError as error:
        if error.errno == errno.ELOOP:
            raise
    return path


class PathOutsideRootError(ValueError):
    """A path that resolves outside its allowed root."""

    def __init__(self, relative: str) -> None:
        super().__init__(f"{relative}: resolves outside its allowed root")
        self.relative = relative


class NotRegularFileError(OSError):
    """A path that names a folder, a FIFO, a device or anything else that isn't a regular file."""


class FileOverCapError(OSError):
    """A regular file larger than the cap its reader allows. `size` is its size when the reader knows it: the
    size `read_regular` found before reading, or the bytes it read of a file that grew past the cap."""

    def __init__(self, path: Path, cap: int, size: int | None = None) -> None:
        super().__init__(f"{path.name}: larger than {cap} bytes")
        self.cap = cap
        self.size = size


def inside(root: Path, relative: str | Path) -> Path:
    """`relative` under `root`, resolved; `PathOutsideRootError` when it resolves outside `root`, as `..`, an
    absolute path or a link that leads out does. A path that can't be resolved gives OSError, as an unreadable
    file does: Python 3.12 raises RuntimeError for a link loop."""
    try:
        top = root.resolve()
        resolved = (top / relative).resolve()
    except (RuntimeError, OSError) as error:
        raise OSError(f"{relative}: cannot be resolved: {error}") from error
    if not resolved.is_relative_to(top):
        raise PathOutsideRootError(str(relative))
    return resolved


def read_regular(path: Path, cap: int) -> bytes:
    """The bytes of the regular file `path`, at most `cap` of them. Anything that isn't a regular file gives
    `NotRegularFileError` without blocking, a larger file `FileOverCapError`, and an absent one
    `FileNotFoundError`. A file whose size is already past `cap` is refused unread; one that grows while it is
    read stops at `cap + 1` bytes."""
    fd = os.open(path, _READ)
    try:
        info = os.fstat(fd)
        if not stat.S_ISREG(info.st_mode):
            raise NotRegularFileError(f"{path.name}: not a regular file")
        if info.st_size > cap:
            raise FileOverCapError(path, cap, info.st_size)
        chunks: list[bytes] = []
        size = 0
        while size <= cap:
            chunk = os.read(fd, cap + 1 - size)
            if not chunk:
                break
            chunks.append(chunk)
            size += len(chunk)
    finally:
        os.close(fd)
    if size > cap:
        raise FileOverCapError(path, cap, size)
    return b"".join(chunks)


def sha256_regular(path: Path) -> str:
    """The sha256 of the regular file `path`, streamed so no size limit applies and memory stays bounded. Anything
    that isn't a regular file gives `NotRegularFileError` without blocking, and an absent one `FileNotFoundError`."""
    fd = os.open(path, _READ)
    try:
        if not stat.S_ISREG(os.fstat(fd).st_mode):
            raise NotRegularFileError(f"{path.name}: not a regular file")
        with os.fdopen(fd, "rb", closefd=False) as stream:
            return hashlib.file_digest(stream, "sha256").hexdigest()
    finally:
        os.close(fd)
