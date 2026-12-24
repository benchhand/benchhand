# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""Benchhand's own git locks: ``HEAD.lock`` and ``index.lock`` with its token (design-v8.7 §§5 Named save, 12;
bead bhn-gp6tx.9).

- **The token** is one line, ``benchhand <project-id> <op_id>``. Git and libgit2 test only whether a lock file
  exists, so while it is there every git command in this worktree that moves ``HEAD`` (or writes the index) fails
  with ``cannot lock ref 'HEAD'`` [M, E6], and readers such as ``git status`` still work.
- **Take** (:func:`take_lock`): write the token to a synced temporary file in ``<gitdir>/benchhand/``, ``link()`` it
  to ``<gitdir>/<name>``, remove the temporary name and sync ``<gitdir>``. ``link()`` is create-only, so the lock
  never exists without its token, and a lock that is there already (git's own, or another save's) is left alone.
  A removal of the temporary name or a sync that fails after the ``link()`` unlinks the lock again before the
  error is raised, so a take that fails leaves no lock.
- **Release** (:func:`release_lock`): unlink the lock only while it still holds this token, then sync ``<gitdir>``.
  Benchhand never renames its lock over the file it guards, so the token stays readable for the lock's whole life.
- **Reads** open the lock with ``O_NONBLOCK`` and no link followed, and read only a regular file, at most a token's
  length, so a lock that is a FIFO or a link reads as a lock that isn't benchhand's and never blocks.
- **The hold** of each lock this process took, from just before its ``link()`` to just after its unlink, is appended
  to the file ``BENCHHAND_HOLD_LOG`` names when this process unlinks the lock, one JSON line of the lock's name and the
  two ``time.monotonic_ns()`` readings (design-v8.7 §14 M2.8, §21, the lock-cost measurement). With the variable unset
  nothing is read or written. The line is written after the unlink, so the log adds nothing to the hold, and the
  readings start before the ``link()`` and end after the unlink, so the hold is never understated. No duration is
  claimed.
- **Index copies** (:func:`remove_index_copies`): a save's step 2 copies the index to
  ``<gitdir>/benchhand/index-<project-id>-<ulid>.new``, and its step 5 renames the written copy over the index; a
  kill leaves one, which the project's settlement removes under the project lock. Each project removes only its own
  copies: another project's save in the same worktree takes another project lock, and may be between its steps.
- **The branch's own lock** (:func:`branch_lock`): a save holds git's lock of the branch's loose ref,
  ``<common>/refs/heads/<b>.lock``, with its token, from the last check that the branch holds the version to the
  mark, so no git command in any worktree moves the branch in between. It is taken as the others are, its temporary
  file in ``<gitdir>/benchhand/``, since no folder of benchhand's may be under ``refs/``.
- **Stray tokens** (:func:`stray_tokens`): a lock of this worktree that holds a benchhand token of a project, which
  Open step 3 removes once no pending save names it: the project lock is held, so its writer is gone.

``<gitdir>`` is the worktree's own git dir, never git's common dir, so a linked worktree's locks are
``.git/worktrees/<wt>/HEAD.lock`` and ``index.lock``."""

from __future__ import annotations

import contextlib
import json
import logging
import os
import secrets
import stat
import time
from pathlib import Path

from benchhand_core.storage.atomic import sync_fd, sync_folder

__all__ = [
    "HEAD_LOCK",
    "HOLD_LOG_ENV",
    "INDEX_LOCK",
    "INDEX",
    "INDEX_COPY_PREFIX",
    "INDEX_COPY_SUFFIX",
    "TEMPORARY_FOLDER",
    "IndexStat",
    "branch_lock",
    "holds",
    "index_copy_prefix",
    "index_stat",
    "read_token",
    "release_lock",
    "remove_index_copies",
    "stray_tokens",
    "take_lock",
    "token",
]

HEAD_LOCK = "HEAD.lock"
INDEX_LOCK = "index.lock"
INDEX = "index"
TEMPORARY_FOLDER = "benchhand"
INDEX_COPY_PREFIX = "index-"
INDEX_COPY_SUFFIX = ".new"
_TOKEN_CAP = 256  # bytes of a lock read; a token is about 70
_CREATE = os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_CLOEXEC
_PREFIX = "benchhand "
_READ = os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK | os.O_CLOEXEC
HOLD_LOG_ENV = "BENCHHAND_HOLD_LOG"
_log = logging.getLogger(__name__)
# Each lock this process holds under a hold log: its clock reading from before the link(), and the log's path.
_linked: dict[tuple[Path, str, bytes], tuple[int, Path]] = {}


def token(project_id: str, op_id: str) -> bytes:
    """The line a lock of the save ``op_id`` of project ``project_id`` holds."""
    return f"{_PREFIX}{project_id} {op_id}\n".encode()


def take_lock(git_dir: Path, name: str, held: bytes, *, scratch: Path | None = None) -> bool:
    """Create ``<git_dir>/<name>`` holding ``held``, create-only; False, with nothing written, when a lock is
    there already. The temporary file is in ``scratch``, ``<git_dir>/benchhand/`` unless given, such as for a lock
    in ``refs/heads/``, where no folder of benchhand's may be. A take that raises leaves no lock of its own: a
    removal of the temporary name or a sync that fails after the ``link()`` unlinks the lock again first."""
    folder = git_dir / TEMPORARY_FOLDER if scratch is None else scratch
    folder.mkdir(exist_ok=True)
    temporary = folder / f"{name}-{secrets.token_hex(8)}.tmp"
    fd = os.open(temporary, _CREATE, 0o644)
    try:
        os.write(fd, held)
        sync_fd(fd)
    finally:
        os.close(fd)
    hold_log = os.environ.get(HOLD_LOG_ENV)
    started = time.monotonic_ns()
    try:
        os.link(temporary, git_dir / name)
    except FileExistsError:
        temporary.unlink(missing_ok=True)
        return False
    except BaseException:
        temporary.unlink(missing_ok=True)
        raise
    try:
        temporary.unlink(missing_ok=True)
        sync_folder(git_dir)
    except BaseException:
        with contextlib.suppress(OSError):
            (git_dir / name).unlink()
        raise
    if hold_log:
        _linked[(git_dir, name, held)] = (started, Path(hold_log))
    return True


def read_token(git_dir: Path, name: str) -> bytes | None:
    """What ``<git_dir>/<name>`` holds, at most a token's length, or None when it is absent. A lock that can't be
    read reads as empty, a lock that isn't benchhand's."""
    try:
        fd = os.open(git_dir / name, _READ)
    except FileNotFoundError:
        return None
    except OSError:
        return b""
    try:
        return os.read(fd, _TOKEN_CAP) if stat.S_ISREG(os.fstat(fd).st_mode) else b""
    except OSError:
        return b""
    finally:
        os.close(fd)


def holds(git_dir: Path, name: str, held: bytes) -> bool:
    """Whether ``<git_dir>/<name>`` holds exactly the token ``held``."""
    return read_token(git_dir, name) == held


def release_lock(git_dir: Path, name: str, held: bytes) -> None:
    """Unlink ``<git_dir>/<name>`` while it holds ``held``, then sync ``<git_dir>``; a lock that holds anything else,
    or is gone, is left as it is. A failed unlink or sync raises ``OSError``."""
    if not holds(git_dir, name, held):
        return
    with contextlib.suppress(FileNotFoundError):
        (git_dir / name).unlink()
    released = time.monotonic_ns()
    linked = _linked.pop((git_dir, name, held), None)
    if linked is not None:
        _log_hold(linked[1], name, linked[0], released)
    sync_folder(git_dir)


def _log_hold(hold_log: Path, name: str, linked_ns: int, unlinked_ns: int) -> None:
    """Append the hold of lock ``name`` to ``hold_log`` as one line, in one ``write()``. A log that can't be written
    is a warning, not a failed save; the measurement then finds a line missing."""
    line = json.dumps({"lock": name, "link_ns": linked_ns, "unlink_ns": unlinked_ns}) + "\n"
    try:
        fd = os.open(hold_log, os.O_WRONLY | os.O_CREAT | os.O_APPEND | os.O_CLOEXEC, 0o644)
        try:
            os.write(fd, line.encode())
        finally:
            os.close(fd)
    except OSError as error:
        _log.warning("benchhand could not log the hold of %s to %s: %s", name, hold_log, error)


def stray_tokens(git_dir: Path, project_id: str) -> list[tuple[str, bytes]]:
    """Each lock of this worktree that holds a benchhand token of project ``project_id``, with the token."""
    found: list[tuple[str, bytes]] = []
    for name in (HEAD_LOCK, INDEX_LOCK):
        held = read_token(git_dir, name)
        if held is not None and _of_project(held, project_id):
            found.append((name, held))
    return found


def branch_lock(common_dir: Path, branch: str) -> tuple[Path, str]:
    """The folder and the name of git's own lock of the loose ref ``branch``, ``<common>/refs/heads/<b>.lock``,
    which every git command and libgit2 call that moves the branch creates first."""
    path = common_dir.joinpath(*branch.split("/"))
    return path.parent, f"{path.name}.lock"


def index_copy_prefix(project_id: str) -> str:
    """The start of the name of each index copy a save of project ``project_id`` makes in ``<gitdir>/benchhand/``."""
    return f"{INDEX_COPY_PREFIX}{project_id}-"


def remove_index_copies(git_dir: Path, project_id: str) -> None:
    """Remove each leftover index copy of project ``project_id`` in ``<gitdir>/benchhand/``, and libgit2's lock of
    one. The caller holds the project lock, which every save of the project in this worktree holds from its
    step 1 to its step 7, so no copy of the project is in use; another project's copies are left."""
    folder = git_dir / TEMPORARY_FOLDER
    if not folder.is_dir():
        return
    prefix = index_copy_prefix(project_id)
    for path in folder.iterdir():
        if path.name.startswith(prefix) and INDEX_COPY_SUFFIX in path.name:
            path.unlink(missing_ok=True)


def _of_project(held: bytes, project_id: str) -> bool:
    parts = held.decode(errors="replace").rstrip("\n").split(" ")
    return len(parts) == 3 and f"{parts[0]} " == _PREFIX and parts[1] == project_id and held.endswith(b"\n")


IndexStat = tuple[int, int, int] | None
"""The index file's (inode, size, mtime_ns), or None when it is absent, as in an unborn repository."""


def index_stat(git_dir: Path) -> IndexStat:
    """The stat of ``<git_dir>/index`` that a save compares across its capture."""
    try:
        found = os.stat(git_dir / INDEX, follow_symlinks=False)
    except FileNotFoundError:
        return None
    return found.st_ino, found.st_size, found.st_mtime_ns
