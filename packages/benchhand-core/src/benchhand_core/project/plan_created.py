# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The witness of each file a write plan created, so its abort removes only those (PR #1243 review r1, P1).

A plan's install of a path its plan expects absent links the synced goal, before it is published, to a second name
``.benchhand/tmp/created-<plan-ulid>/<path>``: the witness, benchhand's own name of the very file it publishes.
An abort that finds the plan's bytes at such a path removes the file only when it is the witness's, the same
file by device and inode: a file an editor made there with the same bytes, by a copy or a save, is another file,
and stays. A kill between the witness and the publication leaves a witness of a file no path holds, which grants
nothing. Witnesses only hold for the plan that runs: each is removed once no intent is there, and none survives
the next plan's start. A file system that refuses a hard link gets no witness, so an abort keeps what it created
there, never the other way round.

A ``benchhand.intent/2`` plan witnesses the rounds it rewrites too, and its abort displaces a rewritten round only
from its witness's file. Where the link is refused, :func:`witness` with ``mark_refusal`` first creates
``.benchhand/tmp/unlinked-<plan-ulid>``, synced, before the file is published, so the abort knows the witness of a
rewrite may never have been made, and runs it as a ``benchhand.intent/1`` abort does (:func:`links_refused`; PR
#1268 review r1, P1). It goes with the witnesses."""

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

__all__ = ["drop_witnesses", "is_witnessed", "links_refused", "witness"]

_PREFIX = "created-"
_UNLINKED = "unlinked-"
_TMP_PARTS = tuple(PurePosixPath(TMP_DIR).parts)
_NO_LINK = frozenset({errno.EPERM, errno.EOPNOTSUPP, errno.EMLINK, errno.EXDEV})


def _parts(plan_id: str, path: str) -> tuple[str, ...]:
    return (*_TMP_PARTS, f"{_PREFIX}{plan_id}", *PurePosixPath(path).parts[:-1])


def witness(
    folder: Path, plan_id: str, path: str, folder_fd: int, *, mark_refusal: bool = False
) -> Callable[[str], None]:
    """What links the synced temporary file of ``path`` in its folder ``folder_fd`` to its witness, synced, right
    before the install publishes it. A witness an earlier attempt left is of a file never published, since a path
    that holds the goal is never installed again, and is replaced. With ``mark_refusal``, a link the file system
    refuses creates the plan's mark of it first (:func:`links_refused`)."""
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
                if mark_refusal:
                    _mark_refused(folder, plan_id)
                return  # no witness: an abort keeps the file, or, once marked, runs a rewrite as /1 does
            sync_fd(fd)

    return link


def _mark_refused(folder: Path, plan_id: str) -> None:
    """Create ``.benchhand/tmp/unlinked-<plan_id>``, synced, before the file whose witness's link was refused is
    published."""
    with contained(folder, _TMP_PARTS, TMP_DIR, create=True, sync_above=True) as fd:
        assert fd is not None  # each missing folder was made
        flags = os.O_WRONLY | os.O_CREAT | os.O_NOFOLLOW | os.O_CLOEXEC
        os.close(os.open(f"{_UNLINKED}{plan_id}", flags, 0o600, dir_fd=fd))
        sync_fd(fd)


def links_refused(folder: Path, plan_id: str) -> bool:
    """Whether plan ``plan_id``'s resume met a file system that refused a witness's link (:func:`witness` with
    ``mark_refusal``), so a file it rewrote may have no witness."""
    try:
        with contained(folder, _TMP_PARTS, TMP_DIR) as fd:
            if fd is None:
                return False
            info = os.stat(f"{_UNLINKED}{plan_id}", dir_fd=fd, follow_symlinks=False)
    except (PathOutsideError, FileNotFoundError):
        return False
    return stat.S_ISREG(info.st_mode)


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
    """Remove every plan's witnesses and marks of a refused link, for a caller under the project lock with no intent
    there: each witness is only a second name, benchhand's own, of a file a path holds or of benchhand's own bytes,
    and each mark an empty file of benchhand's own."""
    try:
        with contained(folder, _TMP_PARTS, TMP_DIR) as fd:
            if fd is None:
                return
            for name in os.listdir(fd):
                if name.startswith(_PREFIX) and is_ulid(name.removeprefix(_PREFIX)):
                    shutil.rmtree(name, dir_fd=fd, ignore_errors=True)
                elif name.startswith(_UNLINKED) and is_ulid(name.removeprefix(_UNLINKED)):
                    with contextlib.suppress(OSError):
                        os.unlink(name, dir_fd=fd)
    except PathOutsideError:
        return
