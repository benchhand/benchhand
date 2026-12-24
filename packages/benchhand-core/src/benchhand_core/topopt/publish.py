# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The publication of a topology field and its record (design-v8.7 §6 Topology optimisation, Output; M3.21).

Both go to the project's topology cache, ``.benchhand/cache/topopt/<run>/``, which is evictable and never part of a
version, a build tree or a zip. Every folder of that path is opened from the project folder with no link followed,
and made when it is missing, so a link at any of them is refused and nothing is written through it. The two files are
written into a new staging folder beside the run's, ``.<run>.<hex>.tmp``, each whole and synced, and the staging
folder is then renamed to ``<run>`` by the platform's no-replace rename (:func:`~benchhand_core.storage.atomic.\
rename_new_at`): the field and its record appear together, or not at all, and a run folder that is there already,
with a good field of an earlier run or anything else, is never replaced. Where the file system has no no-replace
rename, ``<run>`` is made with ``mkdir``, which fails on any name that is there, and the field, then the record, are
renamed into it. A failure before the rename removes the staging folder and the files the run wrote in it, and
nothing else."""

from __future__ import annotations

import contextlib
import os
import secrets
from pathlib import Path

from benchhand_core.storage.atomic import rename_new_at, sync_fd
from benchhand_core.topopt.errors import Stopped

__all__ = ["CACHE", "FIELD_NAME", "RECORD_NAME", "publish"]

CACHE = (".benchhand", "cache", "topopt")
"""The topology cache below the project folder."""
FIELD_NAME = "density.vtu"
RECORD_NAME = "density.record.json"
_ROOT = os.O_RDONLY | os.O_DIRECTORY | os.O_CLOEXEC
_FOLDER = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW | os.O_CLOEXEC
_NEW = os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW | os.O_CLOEXEC


def publish(root: Path, run: str, files: tuple[bytes, bytes]) -> Path:
    """Publish the field's and the record's bytes ``files`` as the new folder ``run`` of the topology cache below
    the project folder ``root``, and return that folder. Raises :class:`~benchhand_core.topopt.errors.Stopped` when
    a folder on the way is a link, the run's folder is there already or a write fails; nothing is then published."""
    shown = "/".join((*CACHE, run))
    try:
        cache = _cache(root)
    except OSError as error:
        raise Stopped.write_failed(
            f"the topology cache {'/'.join(CACHE)} can't be opened below the project with no link followed: "
            f"{error.strerror}"
        ) from error
    try:
        _publish_in(cache, run, files)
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


def _cache(root: Path) -> int:
    """A descriptor of the topology cache, each folder made when missing and opened with no link followed."""
    fd = os.open(root, _ROOT)
    try:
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
            _move_into_new(cache, (staging, folder), run)
            written.clear()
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


def _move_into_new(cache: int, staging: tuple[str, int], run: str) -> None:
    """Where there is no no-replace rename: make ``run``, which fails on any name there, and rename the field, then
    the record, into it from the staging folder, which is then removed."""
    name, folder = staging
    os.mkdir(run, 0o755, dir_fd=cache)
    target = os.open(run, _FOLDER, dir_fd=cache)
    try:
        for each in (FIELD_NAME, RECORD_NAME):
            os.rename(each, each, src_dir_fd=folder, dst_dir_fd=target)
        sync_fd(target)
    finally:
        os.close(target)
    os.rmdir(name, dir_fd=cache)
