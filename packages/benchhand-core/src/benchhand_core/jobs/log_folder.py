# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The job logs folder, ``.benchhand/logs/jobs/``, opened below the project with no link followed and held to the
folder the job started in (bhn-iwpkv).

Each job's log, its default output and its kept result are written into this folder. Every folder from the project
down is opened with ``O_NOFOLLOW`` and each file is made or replaced through the folder's descriptor, so a link at
``.benchhand``, ``logs`` or ``jobs`` sends no write elsewhere. The project folder is held to its device and inode as
the job started (:func:`~benchhand_core.storage.inside.folder_identity`): a project moved while the job ran, with a
link or another folder put at its old path, is refused too, for the writes at the job's end as for those at its
launch. Both are ``jobs.log_folder_refused``, and nothing is written."""

from __future__ import annotations

import os
from pathlib import Path

from benchhand_core.jobs.errors import LogFolderRefused
from benchhand_core.jobs.paths import JOB_LOGS
from benchhand_core.storage.atomic import write_atomic_at
from benchhand_core.storage.inside import folder_identity, open_folder_below

__all__ = ["check_log_folder", "open_log_folder", "project_identity", "write_log_file"]

_PARTS = tuple(JOB_LOGS.split("/"))


def project_identity(root: Path) -> tuple[int, int]:
    """The device and inode of the project folder ``root`` as a job starts, which every write of the job is held to.
    Raises ``LogFolderRefused`` when the folder can't be read."""
    try:
        return folder_identity(root)
    except OSError as unreadable:
        raise LogFolderRefused(f"the project folder can't be read: {unreadable.strerror}") from None


def open_log_folder(root: Path, identity: tuple[int, int], *, create: bool = True) -> int | None:
    """A descriptor of the job logs folder below the project folder ``root``, which the caller closes: each folder
    opened with no link followed, a missing one made with ``create``, and ``root`` held to ``identity``. None when
    a folder is missing and ``create`` is false. Raises ``LogFolderRefused`` for a link, a file where a folder is
    needed, a project that isn't the job's, or a folder that can't be opened."""
    try:
        return open_folder_below(root, _PARTS, create=create, sync_above=create, identity=identity)
    except OSError as refused:  # LinkedFolderError and RootMovedError among them
        message = (
            f"the job logs folder {JOB_LOGS} isn't a folder below the project the job started in, with no link, "
            f"so nothing is written there: {refused}"
        )
        raise LogFolderRefused(message[:4000]) from None


def check_log_folder(root: Path, identity: tuple[int, int]) -> None:
    """Raise ``LogFolderRefused`` when the job logs folder, or a folder on the way, is a link or not a folder, before
    a job is queued. A folder that is missing passes: the launch makes it."""
    fd = open_log_folder(root, identity, create=False)
    if fd is not None:
        os.close(fd)


def write_log_file(root: Path, identity: tuple[int, int], name: str, data: bytes) -> None:
    """Replace ``name`` in the job logs folder with ``data`` whole, through the folder as opened now. Raises
    ``LogFolderRefused`` when the folder can't be opened as above."""
    fd = open_log_folder(root, identity)
    assert fd is not None  # a missing folder was made
    try:
        write_atomic_at(fd, name, data)
    finally:
        os.close(fd)
