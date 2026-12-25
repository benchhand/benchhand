# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The witness of each file a write plan created, so its abort removes only those (PR #1243 review r1, P1).

A plan's install of a path its plan expects absent, and an exploration round's install of any path (bead
bhn-5trm5), links the synced goal, before it is published, to a second name
``.benchhand/tmp/created-<plan-ulid>/<path>``: the witness, benchhand's own name of the very file it publishes.
An abort that finds the plan's bytes at such a path removes or displaces the file only when it is the witness's, the same
file by device and inode: a file an editor made there with the same bytes, by a copy or a save, is another file,
and stays. A kill between the witness and the publication leaves a witness of a file no path holds, which grants
nothing. Witnesses only hold for the plan that runs: each is removed once no intent is there, and none survives
the next plan's start. A file system that refuses a hard link gets no witness, so an abort keeps what it created
there, never the other way round."""

from __future__ import annotations

import contextlib
import errno
import os
import shutil
import stat
from collections.abc import Callable
from pathlib import Path, PurePosixPath

from benchhand_core.project.slots import TMP_DIR, PathOutsideError, contained
from benchhand_core.project.ulid import is_ulid
from benchhand_core.storage.atomic import sync_fd

__all__ = ["drop_witnesses", "is_witnessed", "witness"]

_PREFIX = "created-"
_TMP_PARTS = tuple(PurePosixPath(TMP_DIR).parts)
_NO_LINK = frozenset({errno.EPERM, errno.EOPNOTSUPP, errno.EMLINK, errno.EXDEV})


def _parts(plan_id: str, path: str) -> tuple[str, ...]:
    return (*_TMP_PARTS, f"{_PREFIX}{plan_id}", *PurePosixPath(path).parts[:-1])


def witness(folder: Path, plan_id: str, path: str, folder_fd: int) -> Callable[[str], None]:
    """What links the synced temporary file of ``path`` in its folder ``folder_fd`` to its witness, synced, right
    before the install publishes it. A witness an earlier attempt left is of a file never published, since a path
    that holds the goal is never installed again, and is replaced."""
    name = PurePosixPath(path).name

    def link(temporary: str) -> None:
        with contained(folder, _parts(plan_id, path), path, create=True, sync_above=True) as fd:
            assert fd is not None  # each missing folder was made
            with contextlib.suppress(FileNotFoundError):
                os.unlink(name, dir_fd=fd)  # benchhand's own second name of a file never published
            try:
                os.link(temporary, name, src_dir_fd=folder_fd, dst_dir_fd=fd, follow_symlinks=False)
            except OSError as refused:
                if refused.errno not in _NO_LINK:
                    raise
                return  # no witness: an abort keeps the file
            sync_fd(fd)

    return link


def is_witnessed(folder: Path, plan_id: str, path: str, identity: tuple[int, int] | None) -> bool:
    """Whether the regular file of ``identity``, the device and inode at ``path``, is the one plan ``plan_id``
    published there: its witness is that same file."""
    if identity is None:
        return False
    try:
        with contained(folder, _parts(plan_id, path), path) as fd:
            if fd is None:
                return False
            info = os.stat(PurePosixPath(path).name, dir_fd=fd, follow_symlinks=False)
    except (PathOutsideError, FileNotFoundError):
        return False
    return stat.S_ISREG(info.st_mode) and (info.st_dev, info.st_ino) == identity


def drop_witnesses(folder: Path) -> None:
    """Remove every plan's witnesses, for a caller under the project lock with no intent there: each is only a
    second name, benchhand's own, of a file a path holds or of benchhand's own bytes."""
    try:
        with contained(folder, _TMP_PARTS, TMP_DIR) as fd:
            if fd is None:
                return
            for name in os.listdir(fd):
                if name.startswith(_PREFIX) and is_ulid(name.removeprefix(_PREFIX)):
                    shutil.rmtree(name, dir_fd=fd, ignore_errors=True)
    except PathOutsideError:
        return
