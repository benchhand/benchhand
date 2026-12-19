# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""Atomic file writes and durable folder creation (spec 003, FR-064; ADR-0026 decision 2).

`write_atomic` writes a temporary file in the target's folder, syncs it, renames it over the target and syncs
the folder, so a crash leaves the old bytes or the new ones, never a mix. Any failure before the rename, a full
disk included, publishes nothing and removes the temporary file. `write_new` creates a file the same way but links
the temporary file to its name, so it never replaces one that is there. `make_dirs` creates each missing folder of a
path and syncs the parent of each one it creates, so a new folder is on disk before anything is written into it.

On macOS a sync is `F_FULLFSYNC`, since `fsync` there doesn't flush the drive's cache; where the file system
refuses it, plain `fsync` is used.
"""

from __future__ import annotations

import contextlib
import fcntl
import os
import secrets
import stat
from collections.abc import Callable, Iterable
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

_TEMPORARY = os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_CLOEXEC
_FOLDER = os.O_RDONLY | os.O_DIRECTORY | os.O_CLOEXEC
_NEW_FILE_MODE = 0o666  # narrowed by the umask, as any file the user's tools create
# Syncs at once; measured on NVMe, 1,290 files of 1.1 GB: 9.2 s one by one, 3.7 s eight at once (bhn-ze7o9).
_SYNC_WORKERS = 8


def _sync(fd: int) -> None:
    """Flush the open file or folder `fd` to the disk."""
    full = getattr(fcntl, "F_FULLFSYNC", None)
    if full is not None:
        with contextlib.suppress(OSError):  # a file system without it: plain fsync below
            fcntl.fcntl(fd, full)
            return
    os.fsync(fd)


def sync_fd(fd: int) -> None:
    """Flush the open file `fd` to the disk."""
    _sync(fd)


def sync_folder(folder: Path) -> None:
    """Flush the folder `folder`, so the names created, renamed or removed in it are on disk."""
    fd = os.open(folder, _FOLDER)
    try:
        _sync(fd)
    finally:
        os.close(fd)


def sync_file(path: Path) -> None:
    """Flush the data of the file `path` to the disk."""
    fd = os.open(path, os.O_RDONLY | os.O_CLOEXEC)
    try:
        _sync(fd)
    finally:
        os.close(fd)


def sync_files(paths: Iterable[Path]) -> None:
    """Flush the data of each file of `paths` to the disk, `_SYNC_WORKERS` at a time: a drive flushes several
    files at once faster than one after another. The first failure raises, once every started sync has ended."""
    with ThreadPoolExecutor(max_workers=_SYNC_WORKERS) as pool:
        for _ in pool.map(sync_file, paths):
            pass


def _write_all(fd: int, data: bytes) -> None:
    view = memoryview(data)
    while view:
        view = view[os.write(fd, view) :]


def _synced_temporary(path: Path, data: bytes, *, keep_mode: bool) -> Path:
    """A temporary file beside `path` holding `data`, synced; it takes `path`'s permission bits when `keep_mode`
    and `path` is there. A failure removes it, then raises."""
    temporary = path.parent / f".{path.name}.{secrets.token_hex(8)}.tmp"
    fd = os.open(temporary, _TEMPORARY, _NEW_FILE_MODE)
    try:
        if keep_mode:
            with contextlib.suppress(FileNotFoundError):
                os.fchmod(fd, stat.S_IMODE(os.stat(path).st_mode))
        _write_all(fd, data)
        _sync(fd)
    except BaseException:
        os.close(fd)
        temporary.unlink(missing_ok=True)
        raise
    os.close(fd)
    return temporary


class PublishedSyncError(OSError):
    """The folder sync that follows a rename or a link failed: the file is already in place under its name, though
    it may not be on disk. A subclass of `OSError`, so a caller that catches `OSError` behaves as before."""


def _sync_published(folder: Path) -> None:
    try:
        sync_folder(folder)
    except OSError as error:
        # The original's errno stays, so a caller that reads it (ENOENT, ENOSPC) still sees it.
        published = (
            PublishedSyncError(error.errno, error.strerror)
            if error.errno
            else PublishedSyncError(*error.args)
        )
        raise published from error


def write_atomic(path: Path, data: bytes, *, before_replace: Callable[[], None] | None = None) -> None:
    """Replace `path` with `data` whole: a temporary file in the same folder, synced, renamed over `path`, then
    the folder synced. A replaced file keeps its permission bits; a new one gets the user's default. Any failure
    before the rename leaves `path` as it was and removes the temporary file, then raises.

    `before_replace`, when given, runs after the temporary file is written and synced and immediately before the
    rename; when it raises, nothing is published and the temporary file is removed. A failure of the folder sync
    after the rename raises `PublishedSyncError`: the new bytes are in place."""
    temporary = _synced_temporary(path, data, keep_mode=True)
    try:
        if before_replace is not None:
            before_replace()
        os.replace(temporary, path)
    except BaseException:
        temporary.unlink(missing_ok=True)
        raise
    _sync_published(path.parent)


def write_new(path: Path, data: bytes) -> None:
    """Create `path` holding `data` whole, never replacing anything there: a temporary file in the same folder,
    synced, hard-linked to `path`, then removed, and the folder synced. A name that anything holds already,
    a link included, raises `FileExistsError` and leaves it as it was; the temporary file is removed either
    way. A failure of the folder sync after the link raises `PublishedSyncError`. `create_unsynced` creates a
    file in a folder nobody reads yet, leaving the syncs to its caller."""
    temporary = _synced_temporary(path, data, keep_mode=False)
    try:
        os.link(temporary, path)
    finally:
        temporary.unlink(missing_ok=True)
    _sync_published(path.parent)


def create_unsynced(path: Path, data: bytes) -> None:
    """Create `path` holding `data`, never replacing anything there, and don't sync it: for a file in a folder that
    nothing reads before its writer syncs the file and the folder, such as a bundle assembly under staging. A name
    that anything holds already raises `FileExistsError`. A failure leaves what was written; the caller removes
    the folder."""
    fd = os.open(path, _TEMPORARY, _NEW_FILE_MODE)
    try:
        _write_all(fd, data)
    finally:
        os.close(fd)


def make_dirs(path: Path) -> None:
    """Create the folder `path` and each missing folder above it, top down, and sync the parent of each one
    created, so it is on disk before anything goes into it. A folder that already exists is left as it is; a
    file or anything else at one of the names raises `FileExistsError`."""
    missing: list[Path] = []
    current = path
    while not current.is_dir():
        missing.append(current)
        current = current.parent
    for folder in reversed(missing):
        try:
            folder.mkdir()
        except FileExistsError:
            if not folder.is_dir():  # another process made it first, or something else holds the name
                raise
        sync_folder(folder.parent)
