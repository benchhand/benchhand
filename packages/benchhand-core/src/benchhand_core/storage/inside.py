# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""Containment of user-named paths, and bounded reads of regular files (spec 003, FR-063; spec 005, FR-080;
ADR-0026 decision 2).

`inside` resolves a path below an allowed root and refuses one that resolves outside it. `read_regular` reads a
regular file up to a cap and refuses anything else, so a FIFO can't hang a read and a huge file can't exhaust
memory. `sha256_regular` digests a regular file by streaming it, for cited files with no size limit. Each caller
passes its own root and cap. Neither makes a link, owner, mode or identity check: a link that
resolves inside the root is followed (ADR-0026). `read_regular_below` reads a path already resolved below a real
folder, opening each component from the one before it with no link followed, so a component swapped for a link
after the resolution is refused rather than followed. Each folder is opened search-only where the OS has
O_PATH (Linux), so a folder with search but no read permission still gives a readable leaf. `refuse_links_below`
refuses a link at any folder of a path below a real folder, for the machine zone's own folders, which are never
links (FR-063). `open_folder_below` opens a folder below a real one the same way, making each missing folder with
`create`, for a write that renames, links and removes names relative to the folder it opened, so a folder swapped
for a link after the walk can't lead the write out (design-v8.7 §5, Write plans; bead bhn-gp6tx.2).
"""

from __future__ import annotations

import errno
import hashlib
import os
import stat
from collections.abc import Sequence
from pathlib import Path

from benchhand_core.storage.atomic import sync_fd
from benchhand_core.storage.observed import note_bytes, note_digest
from benchhand_core.storage.served import Opener, served_opener

_READ = os.O_RDONLY | os.O_NONBLOCK | os.O_CLOEXEC  # a FIFO opens at once instead of waiting for a writer
# A folder is only searched, never listed. With O_PATH (Linux) opening the folder needs no read permission, and the
# walk needs only search permission on each folder it looks a child up through, so a folder that can be traversed
# but not listed still gives its readable leaf. Elsewhere O_RDONLY is the fallback and needs read permission on each
# folder.
_FOLDER = getattr(os, "O_PATH", os.O_RDONLY) | os.O_DIRECTORY | os.O_NOFOLLOW | os.O_CLOEXEC


_CHUNK = 1 << 20
# A folder a write works in: opened for reading, so it can also be synced, and never through a link.
_WRITE_FOLDER = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW | os.O_CLOEXEC
# What opening a link or a file as a folder with no link followed gives: ELOOP for a link (EMLINK on FreeBSD),
# ENOTDIR for anything else that isn't a folder.
_NOT_A_FOLDER = frozenset({errno.ELOOP, errno.EMLINK, errno.ENOTDIR})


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


class LinkedFolderError(OSError):
    """A folder that is a link where a real folder is required."""


class RootMovedError(LinkedFolderError):
    """The folder at a root's path isn't the one whose device and inode the caller held: it was moved or replaced,
    or is now a link."""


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


def _refuse_special(mode: int, path: Path) -> None:
    """`NotRegularFileError` unless `mode` is a regular file's."""
    if not stat.S_ISREG(mode):
        raise NotRegularFileError(f"{path.name}: not a regular file")


def _read_open(fd: int, path: Path, cap: int) -> bytes:
    """The bytes of the open file `fd`, the file `path`, at most `cap`, as `read_regular` reads them; closes `fd`."""
    try:
        info = os.fstat(fd)
        _refuse_special(info.st_mode, path)  # the leaf replaced since its stat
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
    data = b"".join(chunks)
    note_bytes(path, data)
    return data


def _read_served(opener: Opener, path: Path, cap: int) -> bytes:
    """The bytes of the regular file `path`, at most `cap`, read through the handle `opener` gives (`serving`)."""
    with opener(path) as handle:
        data = handle.read(cap + 1)
    if len(data) > cap:
        raise FileOverCapError(path, cap, len(data))
    return data


def read_regular(path: Path, cap: int) -> bytes:
    """The bytes of the regular file `path`, at most `cap` of them. Anything that isn't a regular file gives
    `NotRegularFileError` before it is opened, a larger file `FileOverCapError`, and an absent one
    `FileNotFoundError`. A file whose size is already past `cap` is refused unread; one that grows while it is
    read stops at `cap + 1` bytes."""
    _refuse_special(os.stat(path).st_mode, path)
    opener = served_opener()
    if opener is not None:
        return _read_served(opener, path, cap)
    return _read_open(os.open(path, _READ), path, cap)


def read_regular_below(folder: Path, parts: Sequence[str], cap: int) -> bytes:
    """The bytes of the regular file `folder/parts`, read as `read_regular` reads, with no link followed:
    `LinkedFolderError` when `folder` itself is a link. Each folder of `parts` is opened from the one before it,
    so one that is a link, perhaps swapped in since `parts` was resolved, gives an OSError (ELOOP) and nothing
    below it is opened. The leaf's own type is checked before it is opened, and an empty `parts`, `folder`
    itself, is `NotRegularFileError`."""
    if stat.S_ISLNK(os.lstat(folder).st_mode):
        raise LinkedFolderError(f"{folder.name}: a link, not a folder")
    if not parts:
        raise NotRegularFileError(f"{folder.name}: not a regular file")
    opener = served_opener()
    if opener is not None:
        refuse_links_below(folder, parts[:-1])
        leaf = folder.joinpath(*parts)
        _refuse_special(os.lstat(leaf).st_mode, leaf)
        return _read_served(opener, leaf, cap)
    fd = os.open(folder, _FOLDER)
    try:
        for name in parts[:-1]:
            child = os.open(name, _FOLDER, dir_fd=fd)
            os.close(fd)
            fd = child
        leaf = parts[-1]
        _refuse_special(os.stat(leaf, dir_fd=fd, follow_symlinks=False).st_mode, Path(leaf))
        opened = os.open(leaf, _READ | os.O_NOFOLLOW, dir_fd=fd)
    finally:
        os.close(fd)
    return _read_open(opened, folder.joinpath(*parts), cap)


def refuse_links_below(folder: Path, parts: Sequence[str]) -> None:
    """Refuse a link at any folder of `parts` below the real folder `folder`: each one there is checked with
    `lstat` and opened from the one before it with `O_NOFOLLOW`, so a link gives `LinkedFolderError`, and one
    swapped for a link since its `lstat` an OSError (ELOOP). A missing folder ends the walk: whatever creates it
    there creates a real one. Something else than a folder at a name gives an OSError (ENOTDIR)."""
    fd = os.open(folder, _FOLDER)
    try:
        for name in parts:
            try:
                mode = os.stat(name, dir_fd=fd, follow_symlinks=False).st_mode
            except FileNotFoundError:
                return
            if stat.S_ISLNK(mode):
                raise LinkedFolderError(f"{name}: a link, not a folder")
            child = os.open(name, _FOLDER, dir_fd=fd)
            os.close(fd)
            fd = child
    finally:
        os.close(fd)


def folder_identity(path: Path) -> tuple[int, int]:
    """The device and inode of the folder `path`, as a request that writes below it starts: the identity that
    `open_folder_below` holds the root to. `OSError` when the folder can't be read."""
    found = os.stat(path)
    return found.st_dev, found.st_ino


def open_folder_below(
    root: Path,
    parts: Sequence[str],
    *,
    create: bool = False,
    sync_above: bool = False,
    identity: tuple[int, int] | None = None,
) -> int | None:
    """A descriptor of the folder `root/parts`, which the caller closes: `root` is opened as it is, and each folder
    of `parts` from the one before it with no link followed. `LinkedFolderError` when one is a link or not a folder,
    perhaps swapped in since the caller looked, and nothing below it is opened; a name of `parts` that is empty,
    `.` or `..` is refused the same way. None when one is missing; with `create` each missing one is made, and the
    folder above it synced, so it is on disk before anything goes into it. With `sync_above` each folder that holds
    the next one is synced too, `root` first, though that one was there already: an earlier write may have made it
    and failed that sync, so a write that then puts a file in it puts it on disk. The walk opens each folder once.
    With `identity`, the device and inode the caller held from the start of its request (`folder_identity`), `root`
    is opened with no link followed either, and `RootMovedError` is raised, before anything is made, when it isn't
    that folder: a project moved while the request ran, with a link or another folder put at its old path."""
    fd = _opened_root(root, identity)
    try:
        if identity is not None:
            _held_to(fd, root, identity)
        for name in parts:
            if name in ("", ".", "..") or "/" in name:
                raise LinkedFolderError(f"{name!r}: not a folder name")
            child = _open_child(fd, name, create=create, sync=sync_above)
            if child is None:
                os.close(fd)
                return None
            os.close(fd)
            fd = child
    except BaseException:
        os.close(fd)
        raise
    return fd


def _opened_root(root: Path, identity: tuple[int, int] | None) -> int:
    if identity is None:
        return os.open(root, _WRITE_FOLDER & ~os.O_NOFOLLOW)
    try:
        return os.open(root, _WRITE_FOLDER)
    except OSError as failed:
        if failed.errno in _NOT_A_FOLDER:
            raise RootMovedError(f"{root}: a link or not a folder") from failed
        raise


def _held_to(fd: int, root: Path, identity: tuple[int, int]) -> None:
    found = os.fstat(fd)
    if (found.st_dev, found.st_ino) != identity:
        raise RootMovedError(f"{root}: another folder is at its path")


def open_folder_at(fd: int, name: str) -> int | None:
    """A descriptor of the folder `name` in the open folder `fd`, which the caller closes, opened with no link
    followed; None when it is missing, and `LinkedFolderError` when it is a link or not a folder."""
    return _open_child(fd, name, create=False)


def _open_child(fd: int, name: str, *, create: bool, sync: bool = False) -> int | None:
    """The folder `name` in the open folder `fd`, opened with no link followed, and made first with `create`. With
    `sync`, `fd` is synced once the child is open, unless making the child synced it already."""
    child = _opened(fd, name)
    made = False
    if child is None and create:
        made = _made(fd, name)  # False when made meanwhile: the open that follows refuses a link
        child = _opened(fd, name)
    if child is not None and sync and not made:
        _sync_holding(fd, child)
    return child


def _opened(fd: int, name: str) -> int | None:
    """The folder `name` in the open folder `fd`, opened with no link followed; None when it is missing, and
    `LinkedFolderError` when it is a link or not a folder."""
    try:
        return os.open(name, _WRITE_FOLDER, dir_fd=fd)
    except FileNotFoundError:
        return None
    except OSError as failed:
        if failed.errno in _NOT_A_FOLDER:
            raise LinkedFolderError(f"{name}: a link or not a folder") from failed
        raise


def _made(fd: int, name: str) -> bool:
    """Make the folder `name` in the open folder `fd` and sync `fd`; False when `name` is there already."""
    try:
        os.mkdir(name, dir_fd=fd)
    except FileExistsError:
        return False
    sync_fd(fd)
    return True


def _sync_holding(fd: int, child: int) -> None:
    """Sync the open folder `fd`, which holds the open folder `child`; a failed sync closes `child`, then raises."""
    try:
        sync_fd(fd)
    except BaseException:
        os.close(child)
        raise


def _sha256_served(opener: Opener, path: Path) -> str:
    """The sha256 of the regular file `path`, streamed through the handle `opener` gives (`serving`)."""
    digest = hashlib.sha256()
    with opener(path) as handle:
        while chunk := handle.read(_CHUNK):
            digest.update(chunk)
    return digest.hexdigest()


def sha256_regular(path: Path) -> str:
    """The sha256 of the regular file `path`, streamed so no size limit applies and memory stays bounded. Anything
    that isn't a regular file gives `NotRegularFileError` before it is opened, and an absent one
    `FileNotFoundError`."""
    _refuse_special(os.stat(path).st_mode, path)
    opener = served_opener()
    if opener is not None:
        return _sha256_served(opener, path)
    fd = os.open(path, _READ)
    try:
        _refuse_special(os.fstat(fd).st_mode, path)
        with os.fdopen(fd, "rb", closefd=False) as stream:
            digest = hashlib.file_digest(stream, "sha256").hexdigest()
        note_digest(path, digest)
        return digest
    finally:
        os.close(fd)
