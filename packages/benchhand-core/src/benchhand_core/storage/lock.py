# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The project lock: one exclusive `fcntl.flock` on `.benchhand/lock` (spec 003, FR-069; spec 005, FR-081;
ADR-0026 decision 2).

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
import fcntl
import os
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


class StorageBusyError(Exception):
    """Another holder kept the project lock for longer than `LOCK_WAIT_SECONDS`."""

    code = BUSY

    def __init__(self) -> None:
        super().__init__(
            f"{LOCK_PATH}: another benchhand step held the project lock for {LOCK_WAIT_SECONDS:g} s"
        )

    def finding(self) -> Finding:
        message = f"another benchhand step held the project lock for {LOCK_WAIT_SECONDS:g} s; try again"
        return Finding(code=BUSY, severity=Severity.error, path=LOCK_PATH, message=message)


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
