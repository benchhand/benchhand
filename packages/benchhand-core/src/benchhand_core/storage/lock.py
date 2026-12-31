# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The project lock: one exclusive `fcntl.flock` on `.benchhand/lock` (spec 003, FR-069; spec 005, FR-081;
ADR-0026 decision 2), and v8's store lock on `<git-common-dir>/benchhand/<project-id>.lock` (design-v8.7 §5, The
project lock; bead bhn-yxm1r.6), which every worktree of the project shares. Both wait at most `LOCK_WAIT_SECONDS`.

Every mutating step holds it: a record transaction, a flow write, and the storage steps FR-045 lists. A CAD run
and an ordinary reader never take it. A step that can't take it within `LOCK_WAIT_SECONDS` is refused with
`storage.busy`. Any other failure to take it, such as a file system without advisory locks, raises its `OSError`
and changes nothing but the lock file's existence.

`flock` blocks across two open handles in one process, so a step never takes the lock while it holds it. The
held `ProjectLock` is passed down to each nested step instead, and a step given a lock takes none of its own.

The lock names no owner and the kernel drops it when its process exits, so a crash leaves nothing to clear.
Processes of the previous release don't honour this lock: the user stops them before the first run of a build
that contains it (ADR-0026 decision 5).
"""

from __future__ import annotations

import contextlib
import errno
import fcntl
import os
import stat
import time
from collections.abc import Iterator
from pathlib import Path

from benchhand_contracts import Finding
from benchhand_contracts.models.common.finding_schema import Severity

from benchhand_core.storage.atomic import sync_folder
from benchhand_core.storage.inside import inside

LOCK_WAIT_SECONDS = 10.0  # FR-069's bound on the wait for another holder
BUSY = "storage.busy"
LOCK_PATH = ".benchhand/lock"  # the lock file, relative to the project folder, as a finding names it
_MACHINE_PATH = Path(LOCK_PATH).parent
_POLL_SECONDS = 0.05
_OPEN = os.O_RDWR | os.O_CREAT | os.O_CLOEXEC
_LOCK_FILE_MODE = 0o666  # narrowed by the umask; the file holds no data


STORE_LOCK_FOLDER = "benchhand"  # the store lock's folder in git's common dir
STORE_LOCK_SUFFIX = ".lock"


class StorageBusyError(Exception):
    """Another holder kept the project lock for longer than `LOCK_WAIT_SECONDS`. `host_path` is the store lock's
    file, which lies outside the project; None for `.benchhand/lock`."""

    code = BUSY

    def __init__(self, host_path: Path | None = None) -> None:
        self.host_path = host_path
        super().__init__(
            f"{host_path or LOCK_PATH}: another benchhand step held the project lock for {LOCK_WAIT_SECONDS:g} s"
        )

    def finding(self) -> Finding:
        message = f"another benchhand step held the project lock for {LOCK_WAIT_SECONDS:g} s; try again"
        if self.host_path is not None:
            return Finding(
                code=BUSY,
                severity=Severity.error,
                host_path=str(self.host_path),
                subject="project lock",
                message=message,
            )
        return Finding(code=BUSY, severity=Severity.error, path=LOCK_PATH, message=message)


def store_lock_path(common_dir: Path, project_id: str) -> Path:
    """The store lock's file of project `project_id` in git's common dir `common_dir`."""
    return common_dir / STORE_LOCK_FOLDER / f"{project_id}{STORE_LOCK_SUFFIX}"


@contextlib.contextmanager
def hold_store_lock(common_dir: Path, project_id: str) -> Iterator[Path]:
    """Take the store lock of project `project_id`, waiting at most `LOCK_WAIT_SECONDS`, and hold it for the block;
    yields the lock file. `<common_dir>/benchhand/` and the file are created when missing, and `common_dir` never
    is: a missing one raises `FileNotFoundError`. A wait past the bound raises `StorageBusyError` naming the file.
    Like `ProjectLock`, it binds benchhand processes only, and a step never takes it while it holds it."""
    with _hold_common(common_dir, store_lock_path(common_dir, project_id)) as path:
        yield path


TAG_LOCK = (
    "tags.lock"  # the tag publication lock's file in `<common_dir>/benchhand/`; no project id is this name
)


@contextlib.contextmanager
def hold_tag_lock(common_dir: Path) -> Iterator[Path]:
    """Take the repository's tag publication lock, `<common_dir>/benchhand/tags.lock`, as `hold_store_lock` takes a
    project's, and hold it for the block: version tags are one namespace that every project of the repository
    shares, so a save checks the tags under its prefix again and creates its tag under this lock (design-v8.7 §4).
    It is taken while a project's store lock is held, and never the other way round, so the two can't deadlock."""
    with _hold_common(common_dir, common_dir / STORE_LOCK_FOLDER / TAG_LOCK) as path:
        yield path


@contextlib.contextmanager
def _hold_common(common_dir: Path, path: Path) -> Iterator[Path]:
    if not path.parent.is_dir():
        with contextlib.suppress(FileExistsError):  # another process made it first
            path.parent.mkdir()
        sync_folder(common_dir)
    with _held(os.open(path, _OPEN, _LOCK_FILE_MODE), path):
        yield path


@contextlib.contextmanager
def hold_existing_store_lock(common_dir: Path, project_id: str) -> Iterator[Path | None]:
    """Take the store lock of project `project_id` as `hold_store_lock` does, but only when its file exists: with no
    file, nothing is created and the block runs unlocked, yielding None. For a step that only refuses, which must
    write nothing, not even the lock file."""
    path = store_lock_path(common_dir, project_id)
    try:
        fd = os.open(path, os.O_RDWR | os.O_CLOEXEC)
    except FileNotFoundError:
        yield None
        return
    with _held(fd, path):
        yield path


@contextlib.contextmanager
def hold_file_lock(path: Path) -> Iterator[Path]:
    """Take an exclusive `flock` on the file `path`, waiting at most `LOCK_WAIT_SECONDS`, and hold it for the block;
    yields the file. The file is created when missing and its folder never is: a missing folder raises
    `FileNotFoundError`. A wait past the bound raises `StorageBusyError` naming the file. For a file of its own
    beside a disposable one, such as a cache's reset lock; a step never takes it while it holds it."""
    fd = os.open(path, _OPEN | os.O_NOFOLLOW, _LOCK_FILE_MODE)
    if not stat.S_ISREG(os.fstat(fd).st_mode):
        os.close(fd)
        raise OSError(errno.EINVAL, "lock file is not a regular file", str(path))
    with _held(fd, path):
        yield path


LIBRARY_LOCK = "machines.lock"  # the machine library's lock file, beside machines.toml


@contextlib.contextmanager
def hold_library_lock(directory: Path) -> Iterator[Path]:
    """Take the machine library's lock, `machines.lock` in the library folder `directory`, waiting at most
    `LOCK_WAIT_SECONDS`, and hold it for the block; yields the lock file. The folder and the file are created when
    missing. A wait past the bound raises `StorageBusyError` naming the file. A step never takes it while it holds
    a project's lock, so the two can't deadlock (design-v8.7 §7, Library writes)."""
    path = directory / LIBRARY_LOCK
    directory.mkdir(parents=True, exist_ok=True)
    with _held(os.open(path, _OPEN, _LOCK_FILE_MODE), path):
        yield path


@contextlib.contextmanager
def hold_folder_lock(folder: Path) -> Iterator[Path]:
    """Take an exclusive `flock` on the folder `folder` itself, waiting at most `LOCK_WAIT_SECONDS`, and hold it for
    the block; yields the folder. It creates and writes nothing, so it can serialise the steps that run before a
    project has an id or a repository, such as Open's discovery and first init (design-v8.7 §5 Open). Every
    caller on the same folder, by any path to it, shares it. A missing folder raises `FileNotFoundError`, and a
    wait past the bound `StorageBusyError` naming the folder."""
    with _held(os.open(folder, os.O_RDONLY | os.O_DIRECTORY | os.O_CLOEXEC), folder):
        yield folder


@contextlib.contextmanager
def _held(fd: int, path: Path) -> Iterator[None]:
    """Take the lock on the open handle `fd` of `path`, hold it for the block, and close the handle after."""
    try:
        try:
            _take(fd)
        except StorageBusyError:
            raise StorageBusyError(path) from None
        try:
            yield
        finally:
            fcntl.flock(fd, fcntl.LOCK_UN)
    finally:
        os.close(fd)


class ProjectLock:
    """The project lock of `root`, held. `hold` takes it; the value is passed down to nested steps."""

    def __init__(self, root: Path) -> None:
        self.root = root.resolve()
        self._held = False

    @classmethod
    @contextlib.contextmanager
    def hold(cls, root: Path) -> Iterator[ProjectLock]:
        """Take the lock of the project at `root`, waiting at most `LOCK_WAIT_SECONDS`, and hold it for the block.
        `.benchhand/` and the lock file are created when missing; a missing project folder raises
        `FileNotFoundError` and is never created. Each path is resolved first, and one that resolves outside the
        project folder raises `PathOutsideRootError` before anything is created or opened (spec 003, FR-063); a
        link that resolves inside it is followed."""
        machine = inside(root, _MACHINE_PATH)
        if not machine.is_dir():
            with contextlib.suppress(FileExistsError):  # another process made it first
                machine.mkdir()
            sync_folder(machine.parent)
        fd = os.open(inside(root, LOCK_PATH), _OPEN, _LOCK_FILE_MODE)
        try:
            _take(fd)
            lock = cls(root)
            lock._held = True
            try:
                yield lock
            finally:
                lock._held = False
                fcntl.flock(fd, fcntl.LOCK_UN)
        finally:
            os.close(fd)

    def check(self, root: Path) -> None:
        """Refuse, as a programming error, a lock passed down that isn't held or is another project's."""
        if not self._held:
            raise ValueError("a project lock is passed down only while its holder holds it")
        if root.resolve() != self.root:
            raise ValueError("a project lock is passed down only to a step of its own project")


def _take(fd: int) -> None:
    """Take the lock on `fd`, retrying only while the deadline hasn't passed; each sleep stops at the deadline."""
    deadline = time.monotonic() + LOCK_WAIT_SECONDS
    while True:
        try:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            time.sleep(max(0.0, min(_POLL_SECONDS, deadline - time.monotonic())))
            if time.monotonic() >= deadline:
                raise StorageBusyError from None
        else:
            return
