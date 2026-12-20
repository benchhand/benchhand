# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The guard that leads one worker's process group (spec 016, FR-068; spec 015 research R8).

``python -I -m benchhand_kernel.guard DEATH REQUESTS REPLIES`` is started by the pool with ``start_new_session``, so
it leads a session and a process group of its own, and it starts the worker in that group. It holds the read end of
a pipe whose write end only the provider holds. At end-of-file, which also comes when the provider is killed
outright, it kills the whole group, the worker and anything the model started, and exits. The guard is a process of
its own, so a model that holds the worker's interpreter in a long native call can't keep it from reading the pipe.
It imports nothing of any kernel. When the worker exits it kills what the worker left in the group and exits.

The pool, never the guard, ends a worker that is still alive, on a discard, a crash and a cancel."""

from __future__ import annotations

import os
import select
import signal
import subprocess
import sys

POLL_S = 0.2


def _kill_group() -> None:
    """Kill the group this guard leads. A guard that isn't its group's leader, run by hand, kills nothing."""
    if os.getpgrp() == os.getpid():
        os.killpg(os.getpgrp(), signal.SIGKILL)


def watch(death: int, worker: subprocess.Popen[bytes]) -> None:
    """Block until the pipe reaches end-of-file or the worker exits, then kill the group."""
    while worker.poll() is None:
        ready, _, _ = select.select([death], [], [], POLL_S)
        if ready and not os.read(death, 1):
            break
    _kill_group()


def main(argv: list[str]) -> None:
    death, requests, replies = (int(each) for each in argv)
    worker = subprocess.Popen(  # noqa: S603 - this interpreter's own worker module
        [sys.executable, "-I", "-m", "benchhand_kernel.worker", str(requests), str(replies)],
        pass_fds=(requests, replies),
        stdin=subprocess.DEVNULL,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )
    os.close(requests)
    os.close(replies)
    watch(death, worker)


if __name__ == "__main__":
    main(sys.argv[1:])
