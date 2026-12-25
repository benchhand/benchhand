# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The publication of a topology field and its record (design-v8.7 §6 Topology optimisation, Output; M3.21).

Both go to the project's topology cache, ``.benchhand/cache/topopt/<run>/``, which is evictable and never part of a
version, a build tree or a zip. Every folder of that path is opened from the project folder with no link followed,
and made when it is missing, so a link at any of them is refused and nothing is written through it. The project folder
itself is opened with no link followed too, and held to the folder the run started in by its device and inode
(:func:`project_identity`): a project moved while the run ran, with a link or another folder put at its old path, is
refused with ``topopt.write_failed``, and nothing is written there. The two files are
written into a new staging folder beside the run's, ``.<run>.<hex>.tmp``, each whole and synced, and the staging
folder is then renamed to ``<run>`` by the platform's no-replace rename (:func:`~benchhand_core.storage.atomic.\
rename_new_at`): the field and its record appear together, or not at all, and a run folder that is there already,
with a good field of an earlier run or anything else, is never replaced. Where the system or the file system has no
no-replace rename, the run is refused with ``topopt.write_failed``: there is no fallback of two moves, which a kill
or a full disk between them would leave as a run folder with a field and no record. A failure before the rename,
that refusal included, removes the staging folder and the files the run wrote in it, and nothing else, so no run
folder is made."""

from __future__ import annotations

import contextlib
import os
import secrets
from pathlib import Path

from benchhand_core.storage.atomic import rename_new_at, sync_fd
from benchhand_core.topopt.errors import Stopped

__all__ = ["CACHE", "FIELD_NAME", "RECORD_NAME", "project_identity", "publish"]

CACHE = (".benchhand", "cache", "topopt")
"""The topology cache below the project folder."""
FIELD_NAME = "density.vtu"
RECORD_NAME = "density.record.json"
_ROOT = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW | os.O_CLOEXEC
_FOLDER = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW | os.O_CLOEXEC
_NEW = os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW | os.O_CLOEXEC


class _NoAtomicRename(OSError):
    """The system or the file system of the topology cache has no no-replace rename, so nothing was published."""


class _Moved(OSError):
    """The project folder at the run's path is a link, is gone or isn't the folder the run started in, so nothing
    was published."""


def project_identity(root: Path) -> tuple[int, int]:
    """The device and inode of the project folder ``root`` as a run starts, which :func:`publish` holds the folder
    it publishes in to. Raises :class:`~benchhand_core.topopt.errors.Stopped` when the folder can't be read."""
    try:
        found = os.stat(root)
    except OSError as error:
        raise Stopped.write_failed(f"the project folder can't be read: {error.strerror}") from error
    return found.st_dev, found.st_ino


def publish(root: Path, run: str, files: tuple[bytes, bytes], identity: tuple[int, int]) -> Path:
    """Publish the field's and the record's bytes ``files`` as the new folder ``run`` of the topology cache below
    the project folder ``root``, and return that folder. ``identity`` is the folder's :func:`project_identity` as the
    run started. Raises :class:`~benchhand_core.topopt.errors.Stopped` when the project folder is a link or isn't the
    run's, a folder on the way is a link, the run's folder is there already or a write fails; nothing is then
    published."""
    shown = "/".join((*CACHE, run))
    try:
        cache = _cache(root, identity)
    except _Moved as error:
        raise Stopped.write_failed(
            f"the project folder isn't the one the run started in ({error.strerror}): it was moved or replaced while "
            "the run ran, so nothing was published; open the project again and run it again"
        ) from error
    except OSError as error:
        raise Stopped.write_failed(
            f"the topology cache {'/'.join(CACHE)} can't be opened below the project with no link followed: "
            f"{error.strerror}"
        ) from error
    try:
        _publish_in(cache, run, files)
    except _NoAtomicRename as error:
        raise Stopped.write_failed(
            f"the file system of {'/'.join(CACHE)} has no atomic no-replace rename, so {shown} can't be published "
            "with its field and its record together, and nothing was"
        ) from error
    except FileExistsError as error:
        raise Stopped.write_failed(
            f"{shown} is there already, and a run never replaces a run folder"
        ) from error
    except OSError as error:
        raise Stopped.write_failed(
            f"the field and its record couldn't be written to {shown}: {error.strerror}"
        ) from error
    finally:
        os.close(cache)
    return root.joinpath(*CACHE, run)


def _cache(root: Path, identity: tuple[int, int]) -> int:
    """A descriptor of the topology cache, each folder made when missing and opened with no link followed, below the
    project folder ``root``, opened with no link followed and held to ``identity``."""
    try:
        fd = os.open(root, _ROOT)
    except OSError as error:
        raise _Moved(error.errno, error.strerror) from error
    try:
        found = os.fstat(fd)
        if (found.st_dev, found.st_ino) != identity:
            raise _Moved(0, "another folder is at its path")
        for name in CACHE:
            with contextlib.suppress(FileExistsError):
                os.mkdir(name, dir_fd=fd)
            child = os.open(name, _FOLDER, dir_fd=fd)
            os.close(fd)
            fd = child
    except BaseException:
        os.close(fd)
        raise
    return fd


def _publish_in(cache: int, run: str, files: tuple[bytes, bytes]) -> None:
    staging = f".{run}.{secrets.token_hex(8)}.tmp"
    os.mkdir(staging, 0o755, dir_fd=cache)
    written: list[str] = []
    folder = os.open(staging, _FOLDER, dir_fd=cache)
    try:
        for name, data in zip((FIELD_NAME, RECORD_NAME), files, strict=True):
            written.append(name)  # before the write: a file it made and couldn't fill is the run's own too
            _write_new(folder, name, data)
        sync_fd(folder)
        if not rename_new_at(cache, staging, cache, run):
            raise _NoAtomicRename("no no-replace rename")
    except BaseException:
        for name in written:
            with contextlib.suppress(OSError):
                os.unlink(name, dir_fd=folder)
        with contextlib.suppress(OSError):
            os.rmdir(staging, dir_fd=cache)
        raise
    finally:
        os.close(folder)
    sync_fd(cache)


def _write_new(folder: int, name: str, data: bytes) -> None:
    fd = os.open(name, _NEW, 0o644, dir_fd=folder)
    try:
        view = memoryview(data)
        while view:
            view = view[os.write(fd, view) :]
        sync_fd(fd)
    finally:
        os.close(fd)
