# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""Atomic file writes and durable folder creation (spec 003, FR-064; ADR-0026 decision 2).

`write_atomic` writes a temporary file in the target's folder, syncs it, renames it over the target and syncs
the folder, so a crash leaves the old bytes or the new ones, never a mix. Any failure before the rename, a full
disk included, publishes nothing and removes the temporary file. `write_new` creates a file the same way but moves
the temporary file to its name by `rename_new`, the platform's atomic no-replace rename, so it never replaces one that
is there and the file it publishes has no second name. `make_dirs` creates each missing folder of a path and syncs
the parent of each one it creates, so a new folder is on disk before anything is written into it.

`rename_new` is ``renameat2(RENAME_NOREPLACE)`` on Linux and ``renameatx_np(RENAME_EXCL)`` on macOS, called through
ctypes on folder handles (design-v8.7 §5, One-path writes; beads bhn-gp6tx.2, bhn-gp6tx.3) [FI-1]. Nothing checks the
target first, so nothing an editor or a checkout makes there in between is replaced. Where neither call works,
`write_new` publishes by a hard link instead, and never unlinks the temporary file's name once the link is made: a
file published by a link and then unlinked from its other name loses the bytes an editor saved in place before a
rename-save over it. The second name stays, as the caller's kept name or beside the file. `write_new_at` does the same
through an open folder's descriptor, for a caller that checked the folders above it and holds the last one open.

On macOS a sync is `F_FULLFSYNC`, since `fsync` there doesn't flush the drive's cache; where the file system
refuses it, plain `fsync` is used.
"""

from __future__ import annotations

import contextlib
import ctypes
import errno
import fcntl
import functools
import itertools
import os
import secrets
import stat
import sys
from collections.abc import Callable, Iterable
from concurrent.futures import Future, ThreadPoolExecutor, wait
from dataclasses import dataclass
from pathlib import Path

_TEMPORARY = os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_CLOEXEC
_FOLDER = os.O_RDONLY | os.O_DIRECTORY | os.O_CLOEXEC
_NEW_FILE_MODE = 0o666  # narrowed by the umask, as any file the user's tools create
# Syncs at once; measured on NVMe, 1,290 files of 1.1 GB: 9.2 s one by one, 3.7 s eight at once (bhn-ze7o9).
_SYNC_WORKERS = 8
# Files written before their descriptors are synced, which bounds the descriptors open at once. Writing each file
# and syncing it at once, eight at a time, took twice as long: a file's flush starts only at its sync.
_HELD_FILES = 64
# The errors of a file system that doesn't support F_FULLFSYNC, where plain fsync is the sync.
_FULLSYNC_UNSUPPORTED = frozenset({errno.ENOTSUP, errno.EOPNOTSUPP, errno.EINVAL, errno.ENOTTY})
_RENAME_NOREPLACE = 1  # linux/fs.h
_RENAME_EXCL = 0x00000004  # macOS sys/stdio.h
# What a no-replace rename that exists gives when the file system can't honour its flag.
_RENAME_UNSUPPORTED = frozenset({errno.ENOSYS, errno.EINVAL, errno.ENOTSUP, errno.EOPNOTSUPP})
_KEPT_SUFFIX = (
    ".kept"  # a file `write_new` published by a link keeps its temporary file's name with this suffix
)

_Rename = Callable[[int, bytes, int, bytes], int]


def _sync(fd: int) -> None:
    """Flush the open file or folder `fd` to the disk."""
    full = getattr(fcntl, "F_FULLFSYNC", None)
    if full is not None:
        try:
            fcntl.fcntl(fd, full)
        except OSError as problem:
            if (
                problem.errno not in _FULLSYNC_UNSUPPORTED
            ):  # a real failure, such as EIO, is the sync's failure
                raise
        else:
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


def _write_all(fd: int, data: bytes) -> None:
    view = memoryview(data)
    while view:
        view = view[os.write(fd, view) :]


def _synced_temporary(path: Path, data: bytes, *, keep_mode: bool, mode: int | None = None) -> Path:
    """A temporary file beside `path` holding `data`, synced; it takes `path`'s permission bits when `keep_mode`
    and `path` is there, and exactly `mode` when that is given. A failure removes it, then raises."""
    temporary = path.parent / f".{path.name}.{secrets.token_hex(8)}.tmp"
    fd = os.open(temporary, _TEMPORARY, _NEW_FILE_MODE)
    try:
        if keep_mode:
            with contextlib.suppress(FileNotFoundError):
                os.fchmod(fd, stat.S_IMODE(os.stat(path).st_mode))
        if mode is not None:
            os.fchmod(fd, mode)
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


def write_atomic_at(folder_fd: int, name: str, data: bytes) -> None:
    """`write_atomic` of `name` through the open folder `folder_fd`, which holds it: the temporary file, its rename
    over `name` and the folder's sync all go through the descriptor, so a folder of the path swapped for a link
    after the caller opened it sends nothing elsewhere. A link at `name` is replaced, never followed; a new file
    gets the user's default mode. A failure of the folder sync after the rename raises `PublishedSyncError`."""
    temporary = f".{name}.{secrets.token_hex(8)}.tmp"
    _synced_temporary_at(folder_fd, temporary, data, None)
    try:
        os.replace(temporary, name, src_dir_fd=folder_fd, dst_dir_fd=folder_fd)
    except BaseException:
        _unlink_at(folder_fd, temporary)  # never published: benchhand's own name
        raise
    try:
        _sync(folder_fd)
    except OSError as error:
        raise PublishedSyncError(error.errno, error.strerror) from error


@functools.cache
def _load_rename_new() -> _Rename | None:
    """The platform's no-replace rename, bound to its flag, or None where libc has neither call."""
    libc = ctypes.CDLL(None, use_errno=True)
    name, flag = (
        ("renameatx_np", _RENAME_EXCL) if sys.platform == "darwin" else ("renameat2", _RENAME_NOREPLACE)
    )
    function = getattr(libc, name, None)
    if function is None:
        return None
    function.argtypes = [ctypes.c_int, ctypes.c_char_p, ctypes.c_int, ctypes.c_char_p, ctypes.c_uint]
    function.restype = ctypes.c_int

    def rename(source_fd: int, source: bytes, target_fd: int, target: bytes) -> int:
        return int(function(source_fd, source, target_fd, target, flag))

    return rename


def rename_new_at(source_fd: int, source: str, target_fd: int, target: str) -> bool:
    """Rename ``source`` in the open folder ``source_fd`` to ``target`` in the open folder ``target_fd``, in one
    step, never over anything at ``target``. True once renamed; False when this system or file system has no
    no-replace rename, and nothing moved. Anything at ``target``, a file, a link or a folder, empty or not, gives
    ``FileExistsError`` and stays; any other failure, ``EXDEV`` included, gives ``OSError`` with its errno."""
    rename = _load_rename_new()
    if rename is None:
        return False
    if rename(source_fd, os.fsencode(source), target_fd, os.fsencode(target)) == 0:
        return True
    failure = ctypes.get_errno()
    if failure in _RENAME_UNSUPPORTED:
        return False
    if failure == errno.EEXIST:
        raise FileExistsError(failure, os.strerror(failure), target)
    raise OSError(failure, os.strerror(failure), source)


def rename_new(source: Path, target: Path) -> bool:
    """:func:`rename_new_at` by path: ``source`` to ``target``, never over anything there. True once renamed, False
    where there is no no-replace rename and nothing moved; ``FileExistsError`` when ``target`` is taken."""
    source_fd = os.open(source.parent, _FOLDER)
    try:
        target_fd = os.open(target.parent, _FOLDER)
        try:
            return rename_new_at(source_fd, source.name, target_fd, target.name)
        finally:
            os.close(target_fd)
    finally:
        os.close(source_fd)


PUBLISH_UNSUPPORTED = "storage.publish_unsupported"


class PublishUnsupportedError(OSError):
    """This system or file system has no no-replace rename; the rename is refused, never done plainly."""

    code = PUBLISH_UNSUPPORTED


def rename_noreplace(src_dir_fd: int, src: str, dst_dir_fd: int, dst: str) -> None:
    """Rename `src` in the folder `src_dir_fd` to `dst` in the folder `dst_dir_fd`, never over an existing `dst`.

    An existing `dst`, a file or a folder, empty or not, gives `FileExistsError` and is left as it was. Any
    other failure gives `OSError` with its errno and no file name. A system without the call, or a file system
    that refuses its flag, gives `PublishUnsupportedError`: unlike :func:`rename_new_at`, a caller that has no
    other way to publish is refused rather than told nothing moved."""
    rename = _load_rename_new()
    if rename is None:
        raise PublishUnsupportedError(errno.ENOSYS, "no no-replace rename on this system")
    if rename(src_dir_fd, os.fsencode(src), dst_dir_fd, os.fsencode(dst)) == 0:
        return
    failure = ctypes.get_errno()
    if failure == errno.EEXIST:
        raise FileExistsError(failure, os.strerror(failure))
    if failure in _RENAME_UNSUPPORTED:
        raise PublishUnsupportedError(failure, "the file system has no no-replace rename")
    raise OSError(failure, os.strerror(failure))


def write_new(
    path: Path, data: bytes, *, mode: int | None = None, keep: Callable[[], Path] | None = None
) -> Path | None:
    """Create `path` holding `data` whole, never replacing anything there: a temporary file in the same folder,
    synced, moved to `path` by `rename_new`, then the folder synced. A name that anything holds already, a link
    included, raises `FileExistsError` and leaves it as it was, and the temporary file, never published, is
    removed. A failure of the folder sync after the file is in place raises `PublishedSyncError`. `mode`, when
    given, is the file's exact permission bits; otherwise it gets the user's default. Returns None.

    Where there is no no-replace rename, the temporary file is published by a hard link and keeps a second name,
    which is returned: the new name `keep` makes, or `.<name>.<hex>.kept` beside `path`. The second name is made
    before the link, and neither is unlinked once the link is made, so an editor that saves the file in place and
    then saves over it by a rename never loses the first save [FI-1]. `create_synced_files` creates files in a folder
    nobody reads yet, leaving the folder's sync to its caller."""
    temporary = _synced_temporary(path, data, keep_mode=False, mode=mode)
    try:
        published = rename_new(temporary, path)
    except BaseException:
        temporary.unlink(missing_ok=True)  # never published: benchhand's own name, and the file's only one
        raise
    kept = None if published else _link_keeping(temporary, path, keep)
    _sync_published(path.parent)
    return kept


@dataclass(frozen=True)
class NewFileHooks:
    """What :func:`write_new_at` runs around a publication: ``keep`` makes the second name a link install keeps,
    where there is no no-replace rename, ``before`` gets the synced temporary file's name before the file is
    published, such as to link a witness of the file the write publishes, and ``publishing`` runs right before the
    rename that publishes it, or the link where there is none, such as to check the folder is still in place. When
    ``before`` or ``publishing`` raises, nothing is published and benchhand's own names of the file are removed."""

    keep: Callable[[], Path] | None = None
    before: Callable[[str], None] | None = None
    publishing: Callable[[], None] | None = None


def write_new_at(
    folder_fd: int,
    path: Path,
    data: bytes,
    *,
    mode: int | None = None,
    hooks: NewFileHooks | None = None,
) -> Path | None:
    """`write_new` of `path` through the open folder `folder_fd`, which holds it: the temporary file, its move to
    the name and the folder's sync all go through the descriptor, so a folder of the path swapped for a link after
    the caller opened it sends nothing elsewhere. Where there is no no-replace rename, the second name is the
    `hooks`' `keep`'s, or `.<name>.<hex>.kept` in the same folder, returned beside `path`. The `hooks`' `before`
    runs with the temporary file's name in `folder_fd` once it is synced and before it is published; when it
    raises, the temporary file is removed and nothing is published."""
    folder, name = path.parent, path.name
    hooks = hooks or NewFileHooks()
    temporary = f".{name}.{secrets.token_hex(8)}.tmp"
    _synced_temporary_at(folder_fd, temporary, data, mode)
    try:
        if hooks.before is not None:
            hooks.before(temporary)
        if hooks.publishing is not None:
            hooks.publishing()
        published = rename_new_at(folder_fd, temporary, folder_fd, name)
    except BaseException:
        _unlink_at(folder_fd, temporary)  # never published: benchhand's own name, and the file's only one
        raise
    kept = None if published else _link_keeping_at(folder_fd, folder, temporary, name, hooks)
    try:
        _sync(folder_fd)
    except OSError as error:
        raise PublishedSyncError(error.errno, error.strerror) from error
    return kept


def _synced_temporary_at(folder_fd: int, temporary: str, data: bytes, mode: int | None) -> None:
    fd = os.open(temporary, _TEMPORARY, _NEW_FILE_MODE, dir_fd=folder_fd)
    try:
        if mode is not None:
            os.fchmod(fd, mode)
        _write_all(fd, data)
        _sync(fd)
    except BaseException:
        os.close(fd)
        _unlink_at(folder_fd, temporary)
        raise
    os.close(fd)


def _unlink_at(folder_fd: int | None, name: str) -> None:
    """Unlink ``name`` in the open folder ``folder_fd``, or by its own path when that is None; gone is fine."""
    with contextlib.suppress(FileNotFoundError):
        os.unlink(name, dir_fd=folder_fd)


def _link_keeping_at(folder_fd: int, folder: Path, temporary: str, name: str, hooks: NewFileHooks) -> Path:
    """`_link_keeping` through the folder's descriptor: the kept name first, then the link of `name` to it, with the
    `hooks`' `publishing` run right before that link. The kept name is relative to the descriptor when it is beside
    the file, and `keep`'s own path otherwise."""
    beside = temporary.removesuffix(".tmp") + _KEPT_SUFFIX
    kept = folder / beside if hooks.keep is None else hooks.keep()
    kept_fd, kept_name = (folder_fd, beside) if hooks.keep is None else (None, str(kept))
    try:
        os.link(temporary, kept_name, src_dir_fd=folder_fd, dst_dir_fd=kept_fd, follow_symlinks=False)
    finally:
        _unlink_at(folder_fd, temporary)  # never published: the kept name, when made, is the file's other one
    try:
        if kept_fd is None:
            sync_folder(kept.parent)
        else:
            _sync(kept_fd)
    except BaseException:
        _unlink_at(kept_fd, kept_name)  # never published, so the kept name is its only one
        raise
    try:
        if hooks.publishing is not None:
            hooks.publishing()
    except BaseException:
        _unlink_at(kept_fd, kept_name)  # never begun, so the file was never published
        raise
    try:
        os.link(kept_name, name, src_dir_fd=kept_fd, dst_dir_fd=folder_fd, follow_symlinks=False)
    except OSError:
        _unlink_at(kept_fd, kept_name)  # the link was refused, so the file was never published
        raise
    return kept


def kept_names(path: Path) -> list[Path]:
    """The second names `write_new` left beside `path` where it published by a link, for a caller that removes the
    file itself, such as a record it is done with: they name the same file, and nothing else."""
    try:
        names = os.listdir(path.parent)
    except FileNotFoundError:
        return []
    return [path.parent / name for name in kept_names_in(path.name, names)]


def kept_names_in(name: str, names: Iterable[str]) -> list[str]:
    """`kept_names` of the file `name` among `names`, the names listed in its folder, for a caller that holds the
    folder open."""
    prefix = f".{name}."
    return sorted(
        each
        for each in names
        if each.startswith(prefix)
        and each.endswith(_KEPT_SUFFIX)
        and len(each) == len(prefix) + 16 + len(_KEPT_SUFFIX)
    )


def _link_keeping(temporary: Path, path: Path, keep: Callable[[], Path] | None) -> Path:
    """Publish the unpublished `temporary` at `path` by a hard link, after moving it to its kept name, which then
    stays. A failure before the link starts, or the link's own refusal, an `OSError`, removes the kept name, the
    file's only one, and raises. Anything else raised once the link started, such as `KeyboardInterrupt`, may come
    after the kernel made it, so the kept name stays: it can be the only name of an editor's first save [FI-1]."""
    kept = (
        keep()
        if keep is not None
        else temporary.with_name(temporary.name.removesuffix(".tmp") + _KEPT_SUFFIX)
    )
    try:
        os.link(temporary, kept, follow_symlinks=False)
    finally:
        temporary.unlink(
            missing_ok=True
        )  # never published: the kept name, when made, is the file's other one
    try:
        sync_folder(kept.parent)
    except BaseException:
        kept.unlink(missing_ok=True)  # never published, so the kept name is its only one
        raise
    try:
        os.link(kept, path, follow_symlinks=False)
    except OSError:
        kept.unlink(missing_ok=True)  # the link was refused, so the file was never published
        raise
    return kept


def create_synced_files(files: Iterable[tuple[Path, bytes]]) -> None:
    """Create each `(path, data)` of `files`, never replacing anything there, each synced on the descriptor that
    wrote it before that is closed: a write-back error is reported to a descriptor open when it happened, and one
    opened later may never see it, so no file is opened again to be synced. For files in a folder that nothing reads
    before its writer syncs the folder, such as a bundle assembly under staging.

    The files are taken `_HELD_FILES` at a time: each is written, then their descriptors are synced `_SYNC_WORKERS`
    at a time, then closed. A drive flushes several files at once faster than one after another, and a file written
    before the syncs start is already being flushed. `files` is read a batch at a time, so a caller's check between
    files still runs. A name that anything holds already raises `FileExistsError`. The failure of the earliest file
    of a batch raises once every sync of the batch has ended, and no later batch is started; a failure leaves what
    was written, for the caller to remove."""
    iterator = iter(files)
    with ThreadPoolExecutor(max_workers=_SYNC_WORKERS) as pool:
        while batch := list(itertools.islice(iterator, _HELD_FILES)):
            _create_batch(pool, batch)


def _create_batch(pool: ThreadPoolExecutor, batch: list[tuple[Path, bytes]]) -> None:
    """Write each file of `batch`, sync each descriptor in `pool`, and close each once every sync has ended."""
    fds: list[int] = []
    syncs: list[Future[None]] = []
    try:
        for path, data in batch:
            fds.append(os.open(path, _TEMPORARY, _NEW_FILE_MODE))
            _write_all(fds[-1], data)
        for fd in fds:
            syncs.append(pool.submit(_sync, fd))
    finally:
        wait(syncs)  # no descriptor is closed while a sync still holds it
        closing = _close_all(fds)
    for sync in syncs:
        sync.result()
    if closing is not None:
        raise closing


def _close_all(fds: list[int]) -> OSError | None:
    """Close every descriptor of `fds`, and return the first close error, or None."""
    first: OSError | None = None
    for fd in fds:
        try:
            os.close(fd)
        except OSError as problem:
            first = first or problem
    return first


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
