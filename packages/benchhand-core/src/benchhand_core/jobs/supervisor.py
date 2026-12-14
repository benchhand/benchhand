# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The job supervisor: runs one command in a process group of its own and ends that group with it.

Stdlib only, and run by path (`python -I -S -B supervisor.py [--provider] <owner> <grace> <status fd> <output> <command...>`),
so a job starts without importing benchhand.

The supervisor leads its own session. It forks an anchor that leads a second process group and does
nothing but stay in it, then starts the command in that group, so everything the command starts
stays there. The supervisor reaps the anchor only after it has killed the group. Until then the
anchor, alive or a zombie, holds the group id, so no signal to the group can reach another process.

The supervisor reports on the status fd: `group <id>` as soon as the anchor leads the group, so that its owner can kill
the group itself should the supervisor stall, then whether the command started: `started`, or
`error <errno> <message>` when it could not be executed. It then waits for the command and reports when the command
has ended, before the group's cleanup, which may take the rest of the grace: the owner learns that the command itself
is over while the supervisor is still ending its helpers. The report is `exited <status>` when the supervisor saw the
command end before it had signalled the group, and `ended <status>` when it had, for a stop or kill request or the
loss of the owner: the owner tells a command that ended on its own, whatever request was in flight, from one that was
ended. It kills
the whole group when the command ends, when its owner ends, however abruptly, and `grace` seconds
after it was asked to stop; at the first request it sends TERM to the group. It exits with the
command's status, or dies of the same signal. Should the supervisor itself be killed outright, the
anchor sees it go and kills the group; the anchor ignores TERM, INT and HUP so that a stop request
to the group cannot take the anchor away before then.

With `PIPES` as the output mode the supervisor keeps no log: the command inherits the supervisor's stdin, stdout and
stderr, which are the owner's pipes, and nothing is copied or bounded. The anchor closes its copies of those pipes
right after the fork and the supervisor closes its own once the command is running (both replace them with
/dev/null), so the command holds the only ends the owner does not: when it closes one, the owner sees the end.

With `log:<max bytes>` as the output mode the command's stdin is the supervisor's (the owner starts it from /dev/null), and its stdout and stderr
come to the supervisor through one pipe, and a thread copies them to the
supervisor's own stdout, the job's log. It writes the first `log max bytes` bytes. When more follows it
writes `LOG_TRUNCATED_LINE` once, after a newline if the cut fell inside a line, and then reads and discards
to the end, so the command runs on and never blocks on a full pipe. The log never grows past the bound and
the line.

When it is started with `--provider` before its owner, the supervisor is in provider mode (FR-002, FR-024).
The variable `BENCHHAND_SUPERVISED_ENVIRONMENT` holds the command's whole environment as a JSON object of
strings to strings, and the supervisor execs the command with exactly that mapping, which may be empty, and
never merges it with its own environment: nothing its own interpreter added (a coerced `LC_CTYPE`, the macOS
`__CF_USER_TEXT_ENCODING`) reaches the command. The owner chooses the names, so the supervisor checks none.
Losing the owner is a stop request in provider mode: TERM to the group, `grace` seconds, then KILL, so a
provider can clean up. The group gets that grace even when the provider is the first to end: its helpers
are sent TERM and have the rest of the grace, or until the group is empty, before the KILL. SIGUSR1 from the
owner skips the grace: the group is killed now. A job's group is killed at once, as before. Without `--provider` (a job) the supervisor
never reads the variable, and the command inherits the supervisor's environment as it is.
"""

from __future__ import annotations

import json
import math
import os
import resource
import signal
import subprocess
import sys
import threading
import time
from contextlib import suppress
from pathlib import Path
from typing import IO, NamedTuple

SUPERVISOR_SCRIPT = Path(__file__).resolve()
POLL_SECONDS = 0.1  # how often the supervisor checks its owner and the stop request
ANCHOR_POLL_SECONDS = 0.25  # how often the anchor checks its supervisor
START_FAILED = 127
LOG_TRUNCATED_LINE = "benchhand: log truncated at {} bytes"
PIPES = "pipes"  # mode: the command keeps the supervisor's own stdin, stdout and stderr
LOG_PREFIX = (
    "log:"  # mode `log:<max bytes>`: the command's output is copied to the supervisor's stdout, bounded
)
COPY_CHUNK_BYTES = 65536
READER_JOIN_SECONDS = 2.0  # a grandchild outside the group may keep the pipe open; wait this long for it
STOP_SIGNALS = (signal.SIGTERM, signal.SIGINT, signal.SIGHUP)
KILL_SIGNAL = signal.SIGUSR1  # from the owner: kill the group now, with no grace (provider mode)
PS_SECONDS = 5.0  # bound on one look at the process table
ENVIRONMENT_VARIABLE = "BENCHHAND_SUPERVISED_ENVIRONMENT"
PROVIDER_MODE = "--provider"


def _install_stop_handler() -> list[float]:
    """Record when the first stop request came in; the wait loop acts on it."""
    stopping: list[float] = []

    def stop(_signum: int, _frame: object) -> None:
        if not stopping:
            stopping.append(time.monotonic())

    def kill_now(_signum: int, _frame: object) -> None:
        stopping[:] = [-math.inf]  # the grace ran out before it began

    for sig in STOP_SIGNALS:
        signal.signal(sig, stop)
    signal.signal(KILL_SIGNAL, kill_now)
    return stopping


def _end_like(code: int) -> None:
    """End the same way the command did, so the owner reads the command's own status."""
    if code < 0:
        with suppress(OSError, ValueError):  # the command's crash left its own core; add none
            resource.setrlimit(resource.RLIMIT_CORE, (0, 0))
        with suppress(OSError, ValueError):
            signal.signal(-code, signal.SIG_DFL)
        os.kill(os.getpid(), -code)
        os._exit(128 - code)
    os._exit(code)


def _release_stdio() -> None:
    """Replace this process's stdin, stdout and stderr with /dev/null, so it holds no end of the owner's pipes."""
    null = os.open(os.devnull, os.O_RDWR)
    try:
        for fd in (0, 1, 2):
            os.dup2(null, fd)
    finally:
        os.close(null)


def _hold_group(supervisor: int, status_fd: int, released_fd: int, *, piped: bool) -> None:
    """The anchor: lead a process group, and kill it when the supervisor is gone. In pipes mode it lets go of
    the owner's pipes first and says so on `released_fd`, which the supervisor waits for before it launches."""
    os.close(status_fd)
    if piped:
        _release_stdio()
    os.close(released_fd)  # the supervisor reads end-of-file once every anchor copy of the pipes is gone
    for sig in STOP_SIGNALS:
        signal.signal(sig, signal.SIG_IGN)  # a stop request to the group must not end the anchor
    os.setpgid(0, 0)
    while os.getppid() == supervisor:
        time.sleep(ANCHOR_POLL_SECONDS)
    os.killpg(0, signal.SIGKILL)


def _fork_anchor(status_fd: int, *, piped: bool) -> int:
    supervisor = os.getpid()
    wait_fd, released_fd = os.pipe()
    anchor = os.fork()
    if anchor == 0:
        try:
            os.close(wait_fd)
            _hold_group(supervisor, status_fd, released_fd, piped=piped)
        finally:
            os._exit(0)
    os.close(released_fd)
    with suppress(OSError):  # the anchor does this too; whoever is first wins the race
        os.setpgid(anchor, anchor)
    with suppress(OSError):
        os.read(
            wait_fd, 1
        )  # end-of-file: the anchor has released its copies of the owner's pipes, or is gone
    os.close(wait_fd)
    return anchor


def _report(status_fd: int, line: str) -> None:
    with suppress(OSError):  # the owner stopped listening
        os.write(status_fd, f"{line}\n".encode())


def _end_group(anchor: int) -> None:
    """Kill everything in the anchor's group, the anchor included, and reap the anchor. The
    anchor is unreaped until now, so its id is still the group's."""
    with suppress(OSError):
        os.killpg(anchor, signal.SIGKILL)
    with suppress(OSError):
        os.kill(anchor, signal.SIGKILL)
    with suppress(ChildProcessError):
        os.waitpid(anchor, 0)


def _write_all(fd: int, data: bytes) -> None:
    view = memoryview(data)
    while view:
        view = view[os.write(fd, view) :]


def _copy_bounded(source_fd: int, log_fd: int, max_bytes: int) -> None:
    """Copy `source_fd` to `log_fd` until the end of the source: at most `max_bytes` bytes, then the
    truncation line once, and the rest is read and dropped. A log that cannot be written is dropped too."""
    written = 0
    last = b""
    done = False  # the bound is reached, or the log cannot be written
    while chunk := os.read(source_fd, COPY_CHUNK_BYTES):
        if done:
            continue
        keep = chunk[: max_bytes - written]
        notice = b""
        if len(keep) < len(chunk):
            separator = b"" if (keep or last) and (keep or last)[-1:] == b"\n" else b"\n"
            notice = separator + f"{LOG_TRUNCATED_LINE.format(max_bytes)}\n".encode()
        try:
            _write_all(log_fd, keep + notice)
        except OSError:
            done = True
            continue
        written += len(keep)
        last = keep[-1:] or last
        done = bool(notice)


def _copy_then_close(source: IO[bytes], log_fd: int, max_bytes: int) -> None:
    """Run the bounded copy, and close the source however it ends. A reader that fails gives the worker a broken
    pipe, never a full one that blocks it."""
    try:
        _copy_bounded(source.fileno(), log_fd, max_bytes)
    finally:
        source.close()


def _start_command(
    command: list[str], anchor: int, *, logged: bool, environment: dict[str, str] | None
) -> subprocess.Popen[bytes]:
    """`environment` is the command's whole environment, or None for the supervisor's own (a job)."""
    if not logged:
        return subprocess.Popen(command, process_group=anchor, env=environment)
    return subprocess.Popen(
        command, process_group=anchor, env=environment, stdout=subprocess.PIPE, stderr=subprocess.STDOUT
    )


def _start_copy(child: subprocess.Popen[bytes], max_bytes: int) -> threading.Thread:
    assert child.stdout is not None
    reader = threading.Thread(
        target=_copy_then_close, args=(child.stdout, sys.stdout.fileno(), max_bytes), daemon=True
    )
    reader.start()
    return reader


class Watch(NamedTuple):
    """What `_wait_for` watches: the owner, the group and the stop request, and how a stop goes. `owner_gets_grace`:
    losing the owner is a stop request (TERM, then KILL after the grace), as in provider mode, not an immediate KILL."""

    owner: int
    grace_seconds: float
    group: int
    stopping: list[float]
    owner_gets_grace: bool
    termed: list[bool]  # whether the group got its TERM: a second one would cut a helper's cleanup short
    signalled: list[bool]  # whether the wait signalled the group at all: the command's end is then not its own


def _wait_for(child: subprocess.Popen[bytes], watch: Watch) -> int:
    while True:
        try:
            return child.wait(POLL_SECONDS)
        except subprocess.TimeoutExpired:
            pass
        owner_gone = os.getppid() != watch.owner
        if owner_gone and watch.owner_gets_grace and not watch.stopping:
            watch.stopping.append(time.monotonic())
        if watch.stopping and not watch.termed:
            watch.termed.append(True)
            watch.signalled[:] = [True]
            with suppress(OSError):
                os.killpg(watch.group, signal.SIGTERM)
        grace_over = bool(watch.stopping) and time.monotonic() - watch.stopping[0] > watch.grace_seconds
        if grace_over or (owner_gone and not watch.owner_gets_grace):
            watch.signalled[:] = [True]
            with suppress(OSError):
                os.killpg(watch.group, signal.SIGKILL)


def _helpers_in_group(group: int) -> bool:
    """Whether a live process other than the anchor, which leads the group, is in `group`. A table that cannot
    be read counts as yes, so the grace is waited out."""
    try:
        table = subprocess.run(
            ["ps", "-A", "-o", "pid=,pgid=,stat="],
            capture_output=True,
            text=True,
            timeout=PS_SECONDS,
            check=True,
        )
    except (OSError, subprocess.SubprocessError):
        return True
    rows = (line.split() for line in table.stdout.splitlines())
    return any(
        len(row) == 3 and int(row[1]) == group and int(row[0]) != group and not row[2].startswith("Z")
        for row in rows
    )


def _wind_down(watch: Watch) -> None:
    """Provider mode: the provider is over, but its helpers in the group get TERM and the rest of the grace, counted
    from the stop request when there was one, until the group is empty. The caller then kills what is left."""
    started = watch.stopping[0] if watch.stopping else time.monotonic()
    if not watch.termed:
        watch.termed.append(True)
        with suppress(OSError):
            os.killpg(watch.group, signal.SIGTERM)
    while time.monotonic() - started <= watch.grace_seconds and _helpers_in_group(watch.group):
        time.sleep(POLL_SECONDS)


class Start(NamedTuple):
    """What to run: the output mode (`PIPES` or `log:<max bytes>`), the command, and whether it is a provider."""

    output: str
    command: list[str]
    provider: bool = False


def supervise(owner: int, grace_seconds: float, status_fd: int, start: Start) -> None:
    stopping = _install_stop_handler()
    if os.getppid() != owner:
        os._exit(START_FAILED)
    output, command = start.output, start.command
    # The owner's payload, possibly empty: a provider's whole environment. A job has none.
    environment = json.loads(os.environ[ENVIRONMENT_VARIABLE]) if start.provider else None
    piped = output == PIPES
    log_max_bytes = 0 if piped else int(output.removeprefix(LOG_PREFIX))
    anchor = _fork_anchor(status_fd, piped=piped)
    _report(status_fd, f"group {anchor}")
    try:
        child = _start_command(command, anchor, logged=not piped, environment=environment)
    except OSError as error:
        _report(status_fd, f"error {error.errno or 0} {str(error.strerror or error).splitlines()[0]}")
        _end_group(anchor)
        os._exit(START_FAILED)
    if piped:
        _release_stdio()  # before "started": the command has its own copies, and ours would hold the pipes open
    _report(status_fd, "started")
    reader = None if piped else _start_copy(child, log_max_bytes)
    watch = Watch(owner, grace_seconds, anchor, stopping, owner_gets_grace=start.provider, termed=[], signalled=[])
    code = _wait_for(child, watch)
    # the command is over; what follows is the group's cleanup
    _report(status_fd, f"{'ended' if watch.signalled else 'exited'} {code}")
    os.close(status_fd)
    if start.provider:
        _wind_down(watch)
    _end_group(anchor)  # closes the pipe's write end in every process of the group
    if reader is not None:
        reader.join(READER_JOIN_SECONDS)
    _end_like(code)


if __name__ == "__main__":
    arguments = sys.argv[1:]
    provider_mode = arguments[:1] == [PROVIDER_MODE]
    if provider_mode:
        arguments = arguments[1:]
    supervise(
        int(arguments[0]),
        float(arguments[1]),
        int(arguments[2]),
        Start(arguments[3], arguments[4:], provider_mode),
    )
