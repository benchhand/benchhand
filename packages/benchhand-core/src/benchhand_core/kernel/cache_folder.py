# SPDX-FileCopyrightText: 2027 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The folder mechanics the part cache (:mod:`~benchhand_core.kernel.part_cache`) and the result cache
(:mod:`~benchhand_core.kernel.result_cache`) share: one folder per key below a cache root that was opened with no link
followed, every read, rename and removal through a descriptor of it.

- :func:`read_stat` reads a file of an entry with no link followed, checked by type and size before it is opened
  (with ``O_NONBLOCK``, so a FIFO can't stall it) and again once it is open, and reads at most its cap;
  :func:`read_as` checks its sha256 too. Each raises :class:`Damaged`, saying why, for what doesn't verify.
- :func:`pending` tells whether an entry holds a pending conflict record, failing closed.
- :func:`still_published` checks, after a lookup verified an entry, that its key still names the folder read, with
  the same ``entry.json``, no pending record, and still the same file.
- :func:`claim` makes a store's temporary folder under the store lock and takes its ``flock``; :func:`abandoned`
  tells a crashed store's folder, which no process holds, from a live one.
- :func:`published` renames a temporary folder to its key, never over anything there.
- :func:`mark_unreusable` and :func:`finish_mark` mark an entry not reusable through a synced pending record, so a
  store killed between the two leaves a miss.
- :func:`moved_out` renames entries out of the key namespace before :func:`remove_at` removes them."""

from __future__ import annotations

import contextlib
import fcntl
import hashlib
import os
import shutil
import stat
from collections.abc import Callable, Sequence
from pathlib import Path
from typing import Final

from benchhand_core.project.ulid import new_ulid
from benchhand_core.storage.atomic import rename_new_at, sync_fd, write_new_at
from benchhand_core.storage.lock import hold_store_lock

__all__ = [
    "CONFLICT_FILE",
    "DISPLACED_PREFIX",
    "ENTRY_FILE",
    "EVICT_PREFIX",
    "FILE_FLAGS",
    "FOLDER_FLAGS",
    "REREAD_CAP",
    "STORE_PREFIX",
    "Damaged",
    "abandoned",
    "claim",
    "finish_mark",
    "generation",
    "mark_unreusable",
    "moved_out",
    "pending",
    "published",
    "read_as",
    "read_file",
    "read_stat",
    "remove_at",
    "still_published",
]

ENTRY_FILE: Final = "entry.json"
STORE_PREFIX: Final = ".store-"
DISPLACED_PREFIX: Final = ".displaced-"
EVICT_PREFIX: Final = ".evict-"
"""The name an evicted entry's folder is renamed to, out of the key namespace, before it is removed."""
CONFLICT_FILE: Final = ".conflict.json"
"""The pending conflict record in an entry's folder: the other store's entry, marked not reusable, written and
synced before the entry's ``entry.json`` is marked and removed once it is. While it is there the entry is a miss."""
_CLOEXEC: Final = getattr(os, "O_CLOEXEC", 0)
FOLDER_FLAGS: Final = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW | os.O_NONBLOCK | _CLOEXEC
FILE_FLAGS: Final = os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK | _CLOEXEC
REREAD_CAP: Final = 64 << 20
"""The most bytes of an ``entry.json`` :func:`still_published` reads again: 64 MiB, the part cache's cap, the
largest any cache's entry may be."""


class Damaged(Exception):
    """Why an entry doesn't stand in for its key."""


def read_file(folder: int, relative: str, size: int | None, cap: int) -> bytes:
    """The bytes of ``relative`` below the open ``folder``, as :func:`read_stat` reads them."""
    return read_stat(folder, relative, size, cap)[0]


def read_stat(folder: int, relative: str, size: int | None, cap: int) -> tuple[bytes, os.stat_result]:
    """The bytes of ``relative`` below the open ``folder`` and the status of the file they were read from, each
    component opened with no link followed: a regular file of its recorded ``size``, when there is one, and of at
    most ``cap`` bytes, checked before it is opened and again once it is open, else :class:`Damaged`."""
    *parents, name = relative.split("/")
    opened = [folder]
    try:
        for part in parents:
            opened.append(os.open(part, FOLDER_FLAGS, dir_fd=opened[-1]))
        _check_file(os.stat(name, dir_fd=opened[-1], follow_symlinks=False), relative, size, cap)
        descriptor = os.open(name, FILE_FLAGS, dir_fd=opened[-1])
    finally:
        for each in opened[1:]:
            os.close(each)
    with os.fdopen(descriptor, "rb") as file:
        found = os.fstat(file.fileno())
        _check_file(found, relative, size, cap)
        data = file.read(found.st_size + 1)
    if len(data) != found.st_size:
        raise Damaged(f"{relative} changed while it was read")
    return data, found


def _check_file(found: os.stat_result, relative: str, size: int | None, cap: int) -> None:
    if not stat.S_ISREG(found.st_mode):
        raise Damaged(f"{relative} isn't a regular file")
    if size is not None and found.st_size != size:
        raise Damaged(f"{relative} is {found.st_size} bytes, not its recorded {size}")
    if found.st_size > cap:
        raise Damaged(f"{relative} is over {cap} bytes")


def read_as(folder: int, relative: str, sha256: str, size: int | None, cap: int) -> bytes:
    """The bytes of ``relative`` in the open ``folder``, at most ``cap`` of them, else :class:`Damaged` when they
    aren't the ``sha256`` (and the ``size``, when given) its entry records."""
    data = read_file(folder, relative, size, cap)
    if hashlib.sha256(data).hexdigest() != sha256:
        raise Damaged(f"{relative} isn't the bytes its entry records")
    return data


def pending(folder: int) -> bool:
    """Whether the open entry ``folder`` holds a pending conflict record, which a store writes before it marks the
    entry not reusable; anything at its name, or a name that can't be checked, counts, so it fails closed."""
    try:
        os.stat(CONFLICT_FILE, dir_fd=folder, follow_symlinks=False)
    except FileNotFoundError:
        return False
    except OSError:
        return True
    return True


def still_published(
    root: int, folder: int, key: str, data: bytes, cross: Callable[[str], None] | None = None
) -> bool:
    """Whether ``key`` in the open ``root`` still names the open ``folder`` and its ``entry.json`` still holds
    ``data``, then it holds no pending conflict record, and then its ``entry.json`` is still the file read: a record
    synced before the reread, or a mark finished during it, gives ``False``. The reread reads at most
    :data:`REREAD_CAP` bytes. ``cross``, when given, is called with ``rechecking`` before the reread and
    ``rechecked`` after it. A file that can't be read raises as the lookup's other reads do."""
    try:
        published_folder = os.open(key, FOLDER_FLAGS, dir_fd=root)
    except FileNotFoundError:
        return False
    try:
        first, now = os.fstat(folder), os.fstat(published_folder)
        if (first.st_dev, first.st_ino) != (now.st_dev, now.st_ino):
            return False
        if cross is not None:
            cross("rechecking")
        reread, read = read_stat(published_folder, ENTRY_FILE, None, REREAD_CAP)
        if cross is not None:
            cross("rechecked")
        if reread != data or pending(published_folder):
            return False
        return generation(os.stat(ENTRY_FILE, dir_fd=published_folder, follow_symlinks=False)) == generation(
            read
        )
    finally:
        os.close(published_folder)


def generation(found: os.stat_result) -> tuple[int, int, int, int]:
    """What tells one ``entry.json`` from the file a store renames over it: its inode, size and modification time."""
    return found.st_dev, found.st_ino, found.st_size, found.st_mtime_ns


def claim(common_dir: Path, project_id: str, root: int, name: str) -> int:
    """Make the temporary folder ``name`` in the open ``root`` and take its ``flock``, under the project's store
    lock, so an eviction, which sweeps under that lock, never finds it unheld while its store runs. The descriptor
    holds the ``flock``; the caller closes it. The kernel drops the ``flock`` when the process dies."""
    with hold_store_lock(common_dir, project_id):
        os.mkdir(name, dir_fd=root)
        folder = os.open(name, FOLDER_FLAGS, dir_fd=root)
        try:
            fcntl.flock(folder, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BaseException:
            os.close(folder)
            raise
    return folder


def abandoned(root: int, name: str) -> bool:
    """Whether ``name`` in the open ``root`` is a temporary folder that a crashed store left: named as one, and
    held by no process's ``flock``. Called under the store lock, which every store takes to make and claim one."""
    if not name.startswith((STORE_PREFIX, DISPLACED_PREFIX)):
        return False
    try:
        folder = os.open(name, FOLDER_FLAGS, dir_fd=root)
    except FileNotFoundError:
        return False
    except OSError:
        return True  # a link or a file under a temporary name is nothing a store holds
    try:
        fcntl.flock(folder, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except BlockingIOError:
        return False
    finally:
        os.close(folder)
    return True


def published(root: int, temporary: str, key: str) -> bool:
    """Whether ``temporary`` was renamed to ``key`` in the open ``root``: False when anything is at ``key``. Where
    there is no no-replace rename, the check and the rename both run under the store lock."""
    try:
        if rename_new_at(root, temporary, root, key):
            return True
    except FileExistsError:
        return False
    try:
        os.stat(key, dir_fd=root, follow_symlinks=False)
    except FileNotFoundError:
        os.rename(temporary, key, src_dir_fd=root, dst_dir_fd=root)
        return True
    return False


def mark_unreusable(root: int, key: str, record: bytes, unreusable: bytes, cross: Callable[[], None]) -> None:
    """Mark the entry of ``key`` in the open ``root`` not reusable: first the pending conflict record ``record``,
    the other store's entry marked not reusable, synced with the folder, so from then on the entry is a miss
    whatever stops the store; then ``cross`` and :func:`finish_mark` with ``unreusable``, the entry's own
    ``entry.json`` marked not reusable. A store killed between the two leaves the record, and the next store of the
    key finishes the mark."""
    folder = os.open(key, FOLDER_FLAGS, dir_fd=root)
    try:
        if not pending(folder):
            write_new_at(folder, Path(CONFLICT_FILE), record)
        cross()
        finish_mark(folder, unreusable)
    finally:
        os.close(folder)


def finish_mark(folder: int, unreusable: bytes) -> None:
    """Replace the ``entry.json`` of the open ``folder`` with ``unreusable``, a synced new file renamed over it and
    the folder synced, so a reader finds the old or the new one whole; then remove the pending conflict record and
    sync the folder again."""
    temporary = f".{ENTRY_FILE}.{new_ulid()}"
    write_new_at(folder, Path(temporary), unreusable)
    os.replace(temporary, ENTRY_FILE, src_dir_fd=folder, dst_dir_fd=folder)
    sync_fd(folder)
    with contextlib.suppress(FileNotFoundError):
        os.unlink(CONFLICT_FILE, dir_fd=folder)
    sync_fd(folder)


def moved_out(root: int, keys: Sequence[str], entries: list[str], failed: list[str]) -> list[str]:
    """Rename each entry folder of ``keys`` in the open ``root`` to a new :data:`EVICT_PREFIX` name, then sync
    ``root``: the new names. Each key renamed joins ``entries``, and each that couldn't be renamed, which stays and
    isn't evicted, ``failed``."""
    moved: list[str] = []
    for key in keys:
        hidden = f"{EVICT_PREFIX}{new_ulid()}"
        try:
            os.rename(key, hidden, src_dir_fd=root, dst_dir_fd=root)
        except FileNotFoundError:
            continue
        except OSError:
            failed.append(key)
            continue
        entries.append(key)
        moved.append(hidden)
    if moved:
        sync_fd(root)
    return moved


def remove_at(root: int, name: str) -> bool | None:
    """Remove ``name`` in the open ``root``: a folder and what it holds, never through a link, or anything else
    by its own name. True when this call removed it, None when nothing was there to remove, and False when its
    removal failed, in part or whole."""
    try:
        mode = os.stat(name, dir_fd=root, follow_symlinks=False).st_mode
    except FileNotFoundError:
        return None
    except OSError:
        return False
    failures: list[BaseException] = []

    def failed(_function: object, _path: object, failure: BaseException) -> None:
        if not isinstance(failure, FileNotFoundError):
            failures.append(failure)

    try:
        if stat.S_ISDIR(mode):
            shutil.rmtree(name, dir_fd=root, onexc=failed)
        else:
            os.unlink(name, dir_fd=root)
    except FileNotFoundError:
        pass
    except OSError as failure:
        failures.append(failure)
    return not failures
