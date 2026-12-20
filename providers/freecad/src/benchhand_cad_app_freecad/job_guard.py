# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The job watchdog: it leads one FreeCAD job's process group and ends that group (spec 015, FR-031, FR-043, FR-047,
FR-051, FR-066; research R8).

It is a program, not a library: the runner starts it as ``python -I job_guard.py <fd> <program> [args ...]`` with
``start_new_session=True`` and ``pass_fds=(fd,)``, where ``fd`` is the read end of a pipe whose write end only the
provider holds. It imports nothing from FreeCAD and nothing of this package, so it runs before FreeCAD does and
whatever FreeCAD does (a test fails when it imports ``FreeCAD`` or ``benchhand_cad_app_freecad.job_main``).

The watchdog is the leader of its process group and its session. It holds ``fd`` from before it starts ``program``,
and starts ``program`` in its own group, with no descriptor above 2 (the pipe's end isn't passed on, so no FreeCAD
process or helper of it keeps the pipe open). Then it waits for the first of three events, and ends the whole group
the same way for each:

- end-of-file on ``fd``: the provider is gone, killed outright or not. This holds whether FreeCAD has reached
  ``job_main.py`` or not;
- ``SIGTERM`` (or ``SIGINT`` or ``SIGHUP``) to the watchdog: the provider asks it to stop;
- ``program`` exits.

Ending the group is ``SIGTERM`` to the group, ``GRACE_SECONDS`` for ``program`` to exit (it is reaped when it does),
and then ``SIGKILL`` to the group. The watchdog is a member of its own group, and a process can't leave the group it
leads, so that last signal ends the watchdog too: it dies of ``SIGKILL`` and the provider reaps it. A stop is
therefore never a quiet exit; only an exit before ``program`` runs has a status of its own.

Exit status: ``EXIT_START_FAILED`` with the reason on standard error when ``program`` can't be started;
``EXIT_USAGE`` for wrong arguments; ``0`` when the pipe was already at end-of-file before ``program`` started, so
nothing was started.
"""

from __future__ import annotations

import os
import select
import signal
import subprocess
import sys
from collections.abc import Sequence

GRACE_SECONDS = 2.0
"""How long ``program`` has to exit after ``SIGTERM`` before the group gets ``SIGKILL``."""
EXIT_USAGE = 2
EXIT_START_FAILED = 127
EXIT_NOT_KILLED = 1
"""Only if ``SIGKILL`` to the group returns: it should end this process."""

_STOP_SIGNALS = (signal.SIGTERM, signal.SIGINT, signal.SIGHUP)
_WAKE_SIGNALS = (*_STOP_SIGNALS, signal.SIGCHLD)
_SELECT_TIMEOUT = 1.0


def main(argv: Sequence[str]) -> int:
    """Run the watchdog; ``argv`` is ``[script, fd, program, *args]``. See the module's text."""
    try:
        pipe_fd, command = int(argv[1]), list(argv[2:])
        os.fstat(pipe_fd)
    except (IndexError, ValueError, OSError):
        command = []
    if not command:
        print("usage: job_guard.py <pipe fd> <program> [args ...]", file=sys.stderr)
        return EXIT_USAGE
    try:
        _lead_session()
    except OSError as error:
        return _start_failed("a new session", error)
    wake = _WakeUp()
    if _at_end_of_file(pipe_fd):
        return 0  # the provider went before anything started
    try:
        child = subprocess.Popen(command)  # close_fds (the default) keeps the pipe's end out of the child
    except (OSError, ValueError) as error:
        return _start_failed(command[0], error)
    _wait(pipe_fd, wake, child)
    return _end_group(child)


def _lead_session() -> None:
    """Lead a session and so a group of this process's own, unless the runner's ``start_new_session`` already did."""
    if os.getsid(0) != os.getpid():
        os.setsid()


def _start_failed(what: str, error: Exception) -> int:
    print(f"job_guard: cannot start {what}: {error}", file=sys.stderr)
    return EXIT_START_FAILED


class _WakeUp:
    """A pipe that a signal writes its number to, so ``select`` wakes for a signal as for the provider's pipe."""

    def __init__(self) -> None:
        self.read_fd, write_fd = os.pipe()
        os.set_blocking(self.read_fd, False)
        os.set_blocking(write_fd, False)
        signal.set_wakeup_fd(write_fd)
        for number in _WAKE_SIGNALS:
            signal.signal(
                number, _ignore_in_python
            )  # a Python handler is what makes the C one write the byte

    def stop_requested(self) -> bool:
        """Drain the numbers written so far; whether one of them asks for a stop."""
        try:
            numbers = os.read(self.read_fd, 64)
        except BlockingIOError:
            return False
        return any(number in _STOP_SIGNALS for number in numbers)


def _ignore_in_python(_number: int, _frame: object) -> None:
    """The handler does nothing: the wake-up descriptor carries the signal to the loop."""


def _at_end_of_file(pipe_fd: int) -> bool:
    """Whether the provider's pipe is already at end-of-file, without waiting."""
    ready, _, _ = select.select([pipe_fd], [], [], 0)
    return bool(ready) and _read_ends(pipe_fd)


def _read_ends(pipe_fd: int) -> bool:
    """Whether a read of the pipe returns end-of-file. Data on it, which the provider doesn't send, is dropped."""
    try:
        return not os.read(pipe_fd, 4096)
    except OSError:
        return True  # a pipe that can't be read can't hold the job up


def _wait(pipe_fd: int, wake: _WakeUp, child: subprocess.Popen[bytes]) -> None:
    """Return at the first of: end-of-file on the pipe, a stop signal, the child's exit."""
    while child.poll() is None:
        ready, _, _ = select.select([pipe_fd, wake.read_fd], [], [], _SELECT_TIMEOUT)
        if pipe_fd in ready and _read_ends(pipe_fd):
            return
        if wake.read_fd in ready and wake.stop_requested():
            return


def _end_group(child: subprocess.Popen[bytes]) -> int:
    """``SIGTERM`` to the group, the grace for ``child``, then ``SIGKILL`` to the group, this process included."""
    group = os.getpgrp()
    os.killpg(group, signal.SIGTERM)  # this process handles it (it does nothing)
    try:
        child.wait(timeout=GRACE_SECONDS)
    except subprocess.TimeoutExpired:
        pass
    os.killpg(group, signal.SIGKILL)
    return EXIT_NOT_KILLED


if __name__ == "__main__":
    sys.exit(main(sys.argv))
