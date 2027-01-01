# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The handover zip: its deterministic bytes and its publication in ``exports/`` (design-v8.7 §5 Release, step 3;
§10; VI-N2; bead bhn-hdcaj.6, M4.6).

:func:`write_zip` writes the entries, sorted by path, each dated 1980-01-01 00:00, with mode 0644, made on Unix and
deflated at level 9, so the same entries give the same bytes with the same zlib. Each entry is a path and the call
that loads its bytes. The call runs only when that entry is written, and the bytes are dropped after it, so at most
one entry's bytes are held, never the whole payload (PR #1426 review r1, P2). :func:`publish_zip` writes the zip to
a temporary file in ``exports/``, syncs it, links it to its name and syncs ``exports/``. The link is create-only: a
name that something holds already is accepted only when it is a regular file of the new zip's size whose sha256
equals the new zip's, read within that size, and anything else there is :class:`ZipConflict`, left as it is.
``exports/`` and the file are opened with no link followed, so nothing is written through a link. The temporary
name is removed on every outcome but a kill. A run under the project lock first removes the temporary files a
killed run left, which only a compose of this project writes."""

from __future__ import annotations

import contextlib
import hashlib
import os
import secrets
import stat
import sys
import zipfile
from collections.abc import Callable, Iterable
from dataclasses import dataclass
from pathlib import Path
from typing import BinaryIO

from benchhand_core.freecad.document_input import project_name
from benchhand_core.project.pause import pause
from benchhand_core.storage.atomic import sync_fd
from benchhand_core.storage.inside import open_folder_below

__all__ = [
    "EXPORTS",
    "ZIP_NAME_MAX",
    "Entry",
    "Published",
    "ZipConflict",
    "publish_zip",
    "write_zip",
    "zip_name_size",
    "zip_stem",
]

EXPORTS = "exports"
ZIP_NAME_MAX = 255
"""The longest file name, in bytes, that a file system holds: the zip's name, ``<stem>-<sha8>.zip``, must fit."""
_UNNAMED = "project"
_SHA8 = "0" * 8
_EPOCH = (1980, 1, 1, 0, 0, 0)
_MODE = (stat.S_IFREG | 0o644) << 16
_UNIX = 3
_LEVEL = 9
_LEVEL_ATTRIBUTE = "compress_level" if sys.version_info >= (3, 13) else "_compresslevel"
"""The ``ZipInfo`` attribute that holds an entry's deflate level: ``compress_level`` from Python 3.13."""
_CHUNK = 1 << 20
_NEW = os.O_RDWR | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW | os.O_CLOEXEC
_READ = os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK | os.O_CLOEXEC

Entry = tuple[str, Callable[[], bytes]]
"""A zip entry: its path, and the call that loads its bytes, which raises to stop the zip."""


def zip_stem(project_path: str, tag_name: str) -> str:
    """The zip's name up to its ``-<sha8>.zip``: the last segment of the project path a version's manifest recorded
    (``project`` for one with no plain name), a dash and the version's tag name."""
    return f"{project_name(project_path) or _UNNAMED}-{tag_name}"


def zip_name_size(stem: str) -> int:
    """The bytes of the zip's file name, ``<stem>-<sha8>.zip``."""
    return len(f"{stem}-{_SHA8}.zip".encode())


class ZipConflict(Exception):
    """``exports/<name>`` holds something other than the zip composed now: it is left as it is."""

    def __init__(self, name: str) -> None:
        super().__init__(
            f"{EXPORTS}/{name} holds other bytes than the zip composed now, so it is left as it is"
        )
        self.name = name


@dataclass(frozen=True)
class Published:
    """The zip in ``exports/``: its name, its sha256, and whether that name held the same bytes already."""

    name: str
    sha256: str
    existed: bool


def write_zip(out: BinaryIO, entries: Iterable[Entry]) -> None:
    """Write the deterministic zip of ``entries`` to ``out``, sorted by path, loading each entry's bytes only as it is
    written."""
    with zipfile.ZipFile(out, "w", compression=zipfile.ZIP_DEFLATED, compresslevel=_LEVEL) as archive:
        for path, load in sorted(entries, key=lambda each: each[0]):
            info = zipfile.ZipInfo(path, date_time=_EPOCH)
            info.create_system = _UNIX
            info.external_attr = _MODE
            info.compress_type = zipfile.ZIP_DEFLATED
            _deflate_level(info)
            data = load()
            info.file_size = len(data)  # as writestr sets it, so the same bytes come out
            with archive.open(info, "w") as entry:
                view = memoryview(data)
                for start in range(0, len(view), _CHUNK):
                    entry.write(view[start : start + _CHUNK])
            del data, view


def _deflate_level(info: zipfile.ZipInfo) -> None:
    """Set the entry's deflate level as ``writestr`` sets it, which ``ZipFile.open`` of a ``ZipInfo`` leaves unset."""
    setattr(info, _LEVEL_ATTRIBUTE, _LEVEL)


def _sha256_fd(fd: int, limit: int) -> tuple[str, int]:
    """The sha256 of at most ``limit`` plus one bytes of ``fd`` from its start, and how many bytes that is."""
    digest, read = hashlib.sha256(), 0
    os.lseek(fd, 0, os.SEEK_SET)
    while read <= limit and (chunk := os.read(fd, min(_CHUNK, limit + 1 - read))):
        read += len(chunk)
        digest.update(chunk)
    return digest.hexdigest(), read


def _existing_sha256(folder: int, name: str, size: int) -> str | None:
    """The sha256 of the regular file ``name`` in ``folder`` of ``size`` bytes, read within that size; None when it is
    anything else."""
    try:
        fd = os.open(name, _READ, dir_fd=folder)
    except OSError:
        return None
    try:
        held = os.fstat(fd)
        if not stat.S_ISREG(held.st_mode) or held.st_size != size:
            return None
        sha256, read = _sha256_fd(fd, size)
        return sha256 if read == size else None
    finally:
        os.close(fd)


def _temporary(folder: int, entries: Iterable[Entry]) -> tuple[str, str, int]:
    """A synced temporary file in ``folder`` holding the zip of ``entries``: its name, sha256 and size."""
    name = f".release-{secrets.token_hex(8)}.zip.tmp"
    fd = os.open(name, _NEW, 0o644, dir_fd=folder)
    try:
        with os.fdopen(os.dup(fd), "w+b") as out:
            write_zip(out, entries)
            out.flush()
        sync_fd(fd)
        size = os.fstat(fd).st_size
        sha256, read = _sha256_fd(fd, size)
        return name, sha256, read
    except BaseException:
        with contextlib.suppress(FileNotFoundError):
            os.unlink(name, dir_fd=folder)
        raise
    finally:
        os.close(fd)


def publish_zip(project: Path, stem: str, entries: Iterable[Entry]) -> Published:
    """Write the zip of ``entries`` to ``<project>/exports/<stem>-<sha8>.zip`` (the module's rules), under the
    project lock. Raises :class:`ZipConflict` when that name holds other bytes, ``OSError`` when ``exports/`` is a
    link or can't be written, and what an entry's load raises, with no zip left."""
    folder = open_folder_below(project, [EXPORTS], create=True)
    if folder is None:  # create=True makes it
        raise FileNotFoundError(f"{EXPORTS}/ can't be made")
    try:
        temporary, sha256, size = _temporary(folder, entries)
        name = f"{stem}-{sha256[:8]}.zip"
        try:
            existed = _link(folder, temporary, name, (sha256, size))
        finally:
            with contextlib.suppress(FileNotFoundError):
                os.unlink(temporary, dir_fd=folder)
        sync_fd(folder)
    finally:
        os.close(folder)
    pause("release.zip_linked")
    return Published(name, sha256, existed)


def _link(folder: int, temporary: str, name: str, digest: tuple[str, int]) -> bool:
    """Link ``temporary`` to ``name``, create-only; True when ``name`` held these very bytes, ``digest``'s sha256 and
    size, already."""
    sha256, size = digest
    try:
        os.link(temporary, name, src_dir_fd=folder, dst_dir_fd=folder, follow_symlinks=False)
    except FileExistsError:
        if _existing_sha256(folder, name, size) == sha256:
            return True
        raise ZipConflict(name) from None
    return False
