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

Ending the group is ``SIGTERM`` to the group, then up to ``GRACE_SECONDS`` for every other process in it to end:
``program``, which is reaped when it does, and any helper it started, which may still be running its own ``SIGTERM``
handler after ``program`` has gone, or after ``program`` exited on its own. Only then, or once the group holds no
other process, comes ``SIGKILL`` to the group. Whether another process is left is read from ``/proc`` on Linux and
from ``ps`` elsewhere; when neither can be read, the watchdog waits out the whole grace. The watchdog is a member of
its own group, and a process can't leave the group it leads, so that last signal ends the watchdog too: it dies of
``SIGKILL`` and the provider reaps it. A stop is therefore never a quiet exit; only an exit before ``program`` runs
has a status of its own.

When ``program`` exits on its own, before the group is ended, and ``EXIT_STATUS_VARIABLE`` names a file, the watchdog
first writes its exit status there, as decimal text: the status itself is lost with the watchdog's own ``SIGKILL``,
and a caller such as the probe, which needs a clean exit, reads it there. The runner names a file in the job's scratch
folder; with no name, nothing is written. It writes to a temporary name beside it and renames it, so a reader sees the
whole status or none. A job ended by the provider or a signal to the watchdog leaves no file.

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
import time
from collections.abc import Sequence

GRACE_SECONDS = 2.0
"""How long the group's processes have to end after ``SIGTERM`` before the group gets ``SIGKILL``."""
EXIT_STATUS_VARIABLE = "BENCHHAND_FREECAD_JOB_EXIT_STATUS"
"""The variable that names the file the watchdog writes the exit status of a ``program`` that exited on its own to."""
EXIT_USAGE = 2
EXIT_START_FAILED = 127
EXIT_NOT_KILLED = 1
"""Only if ``SIGKILL`` to the group returns: it should end this process."""

_STOP_SIGNALS = (signal.SIGTERM, signal.SIGINT, signal.SIGHUP)
_WAKE_SIGNALS = (*_STOP_SIGNALS, signal.SIGCHLD)
_SELECT_TIMEOUT = 1.0
_GROUP_POLL_SECONDS = 0.02
_PS_SECONDS = 1.0
_UNREAPED = frozenset("ZX")
"""The states of a process that has ended but isn't reaped yet: a zombie, or one being torn down."""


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
    target = os.environ.get(EXIT_STATUS_VARIABLE)
    if child.returncode is not None and target:
        _record_exit(target, child.returncode)
    return _end_group(child)


def _record_exit(target: str, code: int) -> None:
    """Write ``code`` to ``target``, whole or not at all. A folder that can't be written leaves no file, which a
    reader takes for no clean exit."""
    partial = f"{target}.partial"
    try:
        with open(partial, "w", encoding="ascii") as handle:
            handle.write(str(code))
        os.replace(partial, target)
    except OSError:
        pass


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
    """``SIGTERM`` to the group, the grace for every other process in it, then ``SIGKILL`` to the group, this
    process included."""
    group = os.getpgrp()
    os.killpg(group, signal.SIGTERM)  # this process handles it (it does nothing)
    deadline = time.monotonic() + GRACE_SECONDS
    try:
        child.wait(timeout=GRACE_SECONDS)
    except subprocess.TimeoutExpired:
        pass
    while time.monotonic() < deadline and _others_in_group(group):
        time.sleep(_GROUP_POLL_SECONDS)
    os.killpg(group, signal.SIGKILL)
    return EXIT_NOT_KILLED


def _others_in_group(group: int) -> bool:
    """Whether a process of ``group`` other than this one is still running; True when that can't be read."""
    found = _members_from_proc(group)
    if found is None:
        found = _members_from_ps(group)
    return True if found is None else bool(found - {os.getpid()})


def _members_from_proc(group: int) -> set[int] | None:
    """The running processes of ``group``, from Linux's ``/proc``; None where there is no ``/proc``."""
    try:
        names = os.listdir("/proc")
    except OSError:
        return None
    found: set[int] = set()
    for name in names:
        if name.isdigit() and _proc_in_group(name, group):
            found.add(int(name))
    return found if "self" in names else None


def _proc_in_group(pid: str, group: int) -> bool:
    """Whether ``/proc/<pid>/stat`` names a running process of ``group``. Its name, in parentheses, may hold spaces
    and parentheses, so the fields are read after the last ``)``: the state, the parent and the group."""
    try:
        with open(f"/proc/{pid}/stat", "rb") as handle:
            fields = handle.read().rsplit(b")", 1)[-1].split()
    except OSError:
        return False  # it ended meanwhile
    return len(fields) > 2 and fields[2] == str(group).encode() and fields[0].decode() not in _UNREAPED


def _members_from_ps(group: int) -> set[int] | None:
    """The running processes of ``group``, from ``ps``, which is itself left out; None when ``ps`` can't tell."""
    try:
        ps = subprocess.Popen(
            ["ps", "-A", "-o", "pid=,pgid=,stat="], stdout=subprocess.PIPE, stderr=subprocess.DEVNULL
        )
        out, _ = ps.communicate(timeout=_PS_SECONDS)
    except (OSError, subprocess.TimeoutExpired):
        return None
    if ps.returncode != 0:
        return None
    found: set[int] = set()
    for line in out.decode(errors="replace").splitlines():
        fields = line.split()
        if len(fields) >= 3 and fields[1] == str(group) and fields[2][0] not in _UNREAPED:
            found.add(int(fields[0]))
    return found - {ps.pid}


if __name__ == "__main__":
    sys.exit(main(sys.argv))
