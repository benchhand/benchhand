# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""What the kit can see of a provider's writes: before and after states of the directories it controls.

The kit watches the session's project root and the ``TMPDIR`` it gives the provider. It can't see writes
anywhere else: ``HOME`` (passed through, for caches), other absolute paths, or a file changed and restored
between two snapshots. Every run reports that write guarantee as ``unknown`` (``runner.WRITE_SCOPE``).

Nothing here follows a symlink or blocks: an entry's type comes from ``lstat``, and only a regular file is
opened, with ``O_NOFOLLOW | O_NONBLOCK``, and hashed only once ``fstat`` on the open descriptor confirms it
is still the same regular file. A FIFO, socket or device a provider leaves behind is recorded by type.
"""

from __future__ import annotations

import contextlib
import hashlib
import os
import stat
from collections.abc import Iterable
from pathlib import Path

HASH_LIMIT = 4 * 1024 * 1024
CHUNK = 1 << 16
OPEN_FLAGS = os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK | getattr(os, "O_CLOEXEC", 0)

Signature = tuple[object, ...]
Snapshot = dict[Path, Signature]


def snapshot(roots: Iterable[Path]) -> Snapshot:
    """Every entry under ``roots``, and each root itself, with what identifies its contents."""
    found: Snapshot = {}
    for root in roots:
        signature = _signature(root)
        if signature is None:
            continue
        found[root] = signature
        for directory, dirnames, filenames in os.walk(root):  # never follows a symlinked directory
            base = Path(directory)
            for name in (*dirnames, *filenames):
                entry = _signature(base / name)
                if entry is not None:
                    found[base / name] = entry
    return found


def _signature(path: Path) -> Signature | None:
    """``("dir",)``, ``("link", target)``, ``("file", size, mtime_ns, inode, sha256)`` or
    ``("special", type, inode)``; None if the entry is gone."""
    try:
        info = path.lstat()
    except FileNotFoundError:
        return None
    if stat.S_ISDIR(info.st_mode):
        return ("dir",)
    if stat.S_ISLNK(info.st_mode):
        with contextlib.suppress(OSError):
            return ("link", os.readlink(path))
        return ("link", None)
    if not stat.S_ISREG(info.st_mode):
        return ("special", stat.S_IFMT(info.st_mode), info.st_ino)
    data = read_regular(path, HASH_LIMIT) if info.st_size <= HASH_LIMIT else None
    digest = hashlib.sha256(data).hexdigest() if data is not None else ""
    return ("file", info.st_size, info.st_mtime_ns, info.st_ino, digest)


def read_regular(path: Path, limit: int | None = None) -> bytes | None:
    """The bytes of ``path`` if it is a regular file (not a symlink, FIFO or device), else None. Reads at
    most ``limit`` bytes; None if the file is longer."""
    try:
        fd = os.open(path, OPEN_FLAGS)
    except OSError:
        return None  # a symlink (ELOOP), gone, or not openable
    try:
        if not stat.S_ISREG(os.fstat(fd).st_mode):
            return None
        chunks, total = [], 0
        while chunk := os.read(fd, CHUNK):
            total += len(chunk)
            if limit is not None and total > limit:
                return None
            chunks.append(chunk)
        return b"".join(chunks)
    except OSError:
        return None
    finally:
        os.close(fd)


def changed(before: Snapshot, after: Snapshot) -> set[Path]:
    """Paths created, modified or deleted between two snapshots."""
    return {path for path in before.keys() | after.keys() if before.get(path) != after.get(path)}


def under(found: Snapshot, root: Path) -> Snapshot:
    """The part of a snapshot at or below ``root``."""
    return {path: signature for path, signature in found.items() if path.is_relative_to(root)}


def is_file_like(signature: Signature | None) -> bool:
    """Anything but a directory: a file, a symlink or a special file all count as output."""
    return signature is not None and signature[0] != "dir"


def how(before: Snapshot, after: Snapshot, path: Path) -> str:
    if path not in before:
        return "created"
    return "deleted" if path not in after else "modified"
