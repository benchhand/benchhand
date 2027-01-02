# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""Contained, bounded reads of one source file for capture (design-v8.7 §5 Capture; ADR-0026 decision 2; bead
bhn-gp6tx.4).

Every read starts at a descriptor of the project folder and opens each folder of the path from the one before it,
with no link followed, so a path never leaves the project through a link at any of its folders: a folder that is a
link is :class:`LinkedFolder`. The leaf is taken as git keeps it: a regular file by its bytes, read up to a cap, a
link by its target, which is never followed, and anything else as no file. Only a confirmed missing path is
absent: no entry at a name, or a file where a folder of the path would be. Any other failure of the operating
system is :class:`Unreadable`, so a folder that can't be searched is never taken for a deletion.

Each entry carries its stamp (device, inode, size, mtime, ctime, mode) from before the read, and whether the stamps
taken after the read, of the open file and of the name, still equal it."""

from __future__ import annotations

import errno
import os
import stat
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path

__all__ = [
    "Entry",
    "LinkedFolder",
    "Moved",
    "NotAFile",
    "Stamp",
    "TooLarge",
    "Unreadable",
    "entries",
    "kind_of",
    "load",
    "probe",
    "project_root",
]

Stamp = tuple[int, int, int, int, int, int]

_FOLDER = getattr(os, "O_PATH", os.O_RDONLY) | os.O_DIRECTORY | os.O_NOFOLLOW | os.O_CLOEXEC
_ROOT = getattr(os, "O_PATH", os.O_RDONLY) | os.O_DIRECTORY | os.O_CLOEXEC
_READ = os.O_RDONLY | os.O_NONBLOCK | os.O_NOFOLLOW | os.O_CLOEXEC  # a FIFO swapped in opens at once
_CHUNK = 1 << 20


class LinkedFolder(Exception):
    """A folder of a source path, ``path`` below the project folder, is a link."""

    def __init__(self, path: str) -> None:
        super().__init__(path)
        self.path = path


class Unreadable(Exception):
    """The operating system refused to search or read ``path`` for a reason other than its absence."""

    def __init__(self, path: str, error: OSError) -> None:
        super().__init__(path)
        self.path = path
        self.reason = error.strerror or type(error).__name__


class TooLarge(Exception):
    """The regular file ``path`` is past ``cap`` bytes, or grew past it while it was read."""

    def __init__(self, path: str, cap: int) -> None:
        super().__init__(path)
        self.path = path
        self.cap = cap


class Moved(Exception):
    """``path`` was replaced between its stat and its open, so it is read again."""

    def __init__(self, path: str) -> None:
        super().__init__(path)
        self.path = path


class NotAFile(Exception):
    """``path``, which the record keeps as a regular file, holds ``what`` instead: a folder, a FIFO or another entry
    that isn't a file or a link, so it is neither read nor taken as absent."""

    def __init__(self, path: str, what: str) -> None:
        super().__init__(path)
        self.path = path
        self.what = what


def kind_of(mode: int) -> str:
    """What an ``st_mode`` that isn't a regular file or a link is, in words: a folder, a FIFO, a socket or a device."""
    if stat.S_ISDIR(mode):
        return "a folder"
    if stat.S_ISFIFO(mode):
        return "a FIFO"
    if stat.S_ISSOCK(mode):
        return "a socket"
    return "a device"


@dataclass(frozen=True)
class Entry:
    """What is at a source path: ``kind`` ``file`` with its bytes, ``link`` with its target, or ``other`` (a
    folder, a FIFO) with none; its stamp before the read, and whether the stamps after it still equal that."""

    kind: str
    stamp: Stamp
    data: bytes = b""
    steady: bool = True

    @property
    def mode(self) -> int:
        """The entry's ``st_mode``."""
        return self.stamp[5]


def stamp(info: os.stat_result) -> Stamp:
    """The fields of a stat that a write, a replacement or a mode change moves."""
    return (info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns, info.st_ctime_ns, info.st_mode)


@contextmanager
def project_root(folder: Path) -> Iterator[int]:
    """A descriptor of the project folder ``folder``, the start of every read below it."""
    try:
        fd = os.open(folder, _ROOT)
    except OSError as error:
        raise Unreadable(".", error) from error
    try:
        yield fd
    finally:
        os.close(fd)


def entries(root: int) -> frozenset[str]:
    """The names the project folder lists, each as the volume spells it: the exact directory entries, so a name that a
    case- or normalisation-insensitive volume would open as another is not among them."""
    try:
        fd = os.open(".", os.O_RDONLY | os.O_DIRECTORY | os.O_CLOEXEC, dir_fd=root)
    except OSError as error:
        raise Unreadable(".", error) from error
    try:
        return frozenset(os.listdir(fd))
    except OSError as error:
        raise Unreadable(".", error) from error
    finally:
        os.close(fd)


def load(root: int, path: str, cap: int, expect: Stamp | None = None) -> Entry | None:
    """The entry at ``path`` below the project folder ``root``, or None when the path is absent. A regular file past
    ``cap`` bytes is :class:`TooLarge`, and no more than ``cap + 1`` of its bytes are read. With ``expect``, what is
    there must have that stamp, when stat'd and once opened, or it is :class:`Moved` before any byte is read."""
    parent, name = _parent(root, path)
    if parent is None:
        return None
    try:
        before = _lstat(parent, name, path)
        if before is None:
            return None
        if expect is not None and stamp(before) != expect:
            raise Moved(path)
        if stat.S_ISLNK(before.st_mode):
            target = _readlink(parent, name, path)
            return Entry(
                "link", stamp(before), os.fsencode(target), _same(before, _lstat(parent, name, path))
            )
        if not stat.S_ISREG(before.st_mode):
            return Entry("other", stamp(before))
        return _read_file(parent, name, path, before, cap, expect)
    finally:
        os.close(parent)


def probe(root: int, path: str) -> Stamp | None:
    """The stamp of what is at ``path`` below ``root`` now, unread, or None when the path is absent."""
    parent, name = _parent(root, path)
    if parent is None:
        return None
    try:
        info = _lstat(parent, name, path)
    finally:
        os.close(parent)
    return None if info is None else stamp(info)


def _read_file(  # noqa: PLR0913 - the parent, the leaf and its path, its stat, the cap and the stamp it must have
    parent: int, name: str, path: str, before: os.stat_result, cap: int, expect: Stamp | None
) -> Entry:
    try:
        fd = os.open(name, _READ, dir_fd=parent)
    except (FileNotFoundError, NotADirectoryError) as error:
        raise Moved(path) from error
    except OSError as error:
        if error.errno == errno.ELOOP:  # a link swapped in since the stat
            raise Moved(path) from error
        raise Unreadable(path, error) from error
    try:
        opened = os.fstat(fd)
        if expect is not None and stamp(opened) != expect:
            raise Moved(path)
        if opened.st_size > cap:
            raise TooLarge(path, cap)
        data = _bounded(fd, path, cap)
        steady = _same(before, opened) and _same(before, os.fstat(fd))
    except OSError as error:
        raise Unreadable(path, error) from error
    finally:
        os.close(fd)
    return Entry("file", stamp(before), data, steady and _same(before, _lstat(parent, name, path)))


def _bounded(fd: int, path: str, cap: int) -> bytes:
    chunks: list[bytes] = []
    size = 0
    while chunk := os.read(fd, min(_CHUNK, cap + 1 - size)):
        chunks.append(chunk)
        size += len(chunk)
        if size > cap:
            raise TooLarge(path, cap)
    return b"".join(chunks)


def _same(before: os.stat_result, after: os.stat_result | None) -> bool:
    return after is not None and stamp(before) == stamp(after)


def _parent(root: int, path: str) -> tuple[int | None, str]:
    """A new descriptor of the folder that holds ``path``'s leaf, opened folder by folder from ``root`` with no link
    followed, and the leaf's name; None when a folder of the path is missing or isn't a folder."""
    parts = path.split("/")
    fd = os.dup(root)
    try:
        for depth, name in enumerate(parts[:-1], start=1):
            folder = "/".join(parts[:depth])
            info = _lstat(fd, name, folder)
            if info is not None and stat.S_ISLNK(info.st_mode):
                raise LinkedFolder(folder)
            if info is None or not stat.S_ISDIR(info.st_mode):  # no folder there: nothing below it exists
                os.close(fd)
                return None, parts[-1]
            child = _open_folder(fd, name, folder)
            os.close(fd)
            fd = child
    except BaseException:
        os.close(fd)
        raise
    return fd, parts[-1]


def _open_folder(fd: int, name: str, folder: str) -> int:
    try:
        return os.open(name, _FOLDER, dir_fd=fd)
    except OSError as error:
        if error.errno in (errno.ELOOP, errno.ENOTDIR, errno.ENOENT):  # replaced since its stat
            raise Moved(folder) from error
        raise Unreadable(folder, error) from error


def _lstat(fd: int, name: str, path: str) -> os.stat_result | None:
    try:
        return os.stat(name, dir_fd=fd, follow_symlinks=False)
    except (FileNotFoundError, NotADirectoryError):
        return None
    except OSError as error:
        raise Unreadable(path, error) from error


def _readlink(fd: int, name: str, path: str) -> str:
    try:
        return os.readlink(name, dir_fd=fd)
    except OSError as error:
        if isinstance(error, FileNotFoundError) or error.errno == errno.EINVAL:  # gone, or no longer a link
            raise Moved(path) from error
        raise Unreadable(path, error) from error
