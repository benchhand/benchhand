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

The supervisor reports on the status fd whether the command started, or `error <errno> <message>`
when it could not be executed. A job's supervisor reports `started` and closes the fd. A provider's
supervisor reports `started <group>`, with the id of the process group the command runs in, keeps the
fd open until it exits, so its end of file tells the owner that the supervisor is gone, and reports
`ended` once the group is gone and its anchor reaped. It then waits for the command and kills the
whole group when the command ends, when its owner ends, however abruptly, and `grace` seconds after
it was asked to stop; at the first request it sends TERM to the group. It exits with the command's
status, or dies of the same signal. Should the supervisor itself be killed outright, the anchor sees
it go and kills the group; the anchor ignores TERM, INT and HUP so that a stop request to the group
cannot take the anchor away before then.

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

When it is started with `--provider` before its owner, the supervisor is in provider mode: the
variable `BENCHHAND_SUPERVISED_ENVIRONMENT` must hold the command's whole environment as a JSON
object of strings to strings, every name in `PROVIDER_VARIABLES` (research R17). The supervisor
execs the command with exactly that mapping, never merged with its own environment, so nothing its
own interpreter added (a coerced `LC_CTYPE`, the macOS `__CF_USER_TEXT_ENCODING`) reaches the
command. A missing, empty or malformed payload, one that names the variable itself, a name outside
the allowlist, or a value or command argument an exec cannot take (a NUL, or a character the
filesystem encoding cannot encode) is refused before anything is forked: the supervisor reports
`refused` and exits with START_FAILED. Without `--provider` (a job) the supervisor never reads the variable, and
the command inherits the supervisor's environment as it is.
"""

from __future__ import annotations

import json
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
ENVIRONMENT_VARIABLE = "BENCHHAND_SUPERVISED_ENVIRONMENT"
PROVIDER_MODE = "--provider"
REFUSED = "refused"
# Research R17: passed on to a provider when set in the host's own environment.
INHERITED_VARIABLES = ("PATH", "HOME", "LANG", "LC_ALL", "LC_CTYPE", "TZ", "TMPDIR")
# Research R17: the variables the host sets for a provider. No proxy variable and no secret (A-4).
HOST_VARIABLES = frozenset({"BENCHHAND_ENV_KEY", "BENCHHAND_PROVIDER_FILES", "FREECADCMD", "QT_QPA_PLATFORM"})
PROVIDER_VARIABLES = frozenset(INHERITED_VARIABLES) | HOST_VARIABLES


def executable(text: str) -> bool:
    """Whether `text` can reach an exec: no NUL, and encodable in the filesystem encoding."""
    if "\0" in text:
        return False
    try:
        os.fsencode(text)
    except UnicodeError:
        return False
    return True


def provider_payload(encoded: str | None) -> dict[str, str] | None:
    """The provider's environment decoded from `encoded`, or None when it must be refused: missing,
    not JSON, not a non-empty object of strings to strings, naming a variable outside
    PROVIDER_VARIABLES (the payload's own variable is never in it), or holding a value an exec
    cannot take (a NUL, or a character the filesystem encoding cannot encode)."""
    if not encoded:
        return None
    try:
        decoded = json.loads(encoded)
    except ValueError:
        return None
    if not isinstance(decoded, dict) or not decoded:
        return None
    for name, value in decoded.items():
        if name not in PROVIDER_VARIABLES or not isinstance(value, str) or not executable(value):
            return None
    return decoded


def provider_start(encoded: str | None, command: list[str]) -> dict[str, str] | None:
    """The environment a provider is started with, or None when its start must be refused: a
    payload `provider_payload` refuses, or a command argument an exec cannot take."""
    if not command or not all(executable(argument) for argument in command):
        return None
    return provider_payload(encoded)


def _install_stop_handler() -> list[float]:
    """Record when the first stop request came in; the wait loop acts on it."""
    stopping: list[float] = []

    def stop(_signum: int, _frame: object) -> None:
        if not stopping:
            stopping.append(time.monotonic())

    for sig in STOP_SIGNALS:
        signal.signal(sig, stop)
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


def _wait_for(
    child: subprocess.Popen[bytes], owner: int, grace_seconds: float, group: int, stopping: list[float]
) -> int:
    asked_to_stop = False
    while True:
        try:
            return child.wait(POLL_SECONDS)
        except subprocess.TimeoutExpired:
            pass
        if stopping and not asked_to_stop:
            asked_to_stop = True
            with suppress(OSError):
                os.killpg(group, signal.SIGTERM)
        grace_over = bool(stopping) and time.monotonic() - stopping[0] > grace_seconds
        if os.getppid() != owner or grace_over:
            with suppress(OSError):
                os.killpg(group, signal.SIGKILL)


class Start(NamedTuple):
    """What to run: the output mode (`PIPES` or `log:<max bytes>`), the command, and whether it is a provider."""

    output: str
    command: list[str]
    provider: bool = False


def supervise(owner: int, grace_seconds: float, status_fd: int, start: Start) -> None:
    stopping = _install_stop_handler()
    if os.getppid() != owner:
        os._exit(START_FAILED)
    output, command, environment = start.output, start.command, None
    if start.provider:
        environment = provider_start(os.environ.get(ENVIRONMENT_VARIABLE), command)
        if environment is None:
            _report(status_fd, REFUSED)
            os._exit(START_FAILED)
    piped = output == PIPES
    log_max_bytes = 0 if piped else int(output.removeprefix(LOG_PREFIX))
    anchor = _fork_anchor(status_fd, piped=piped)
    try:
        child = _start_command(command, anchor, logged=not piped, environment=environment)
    except OSError as error:
        _report(status_fd, f"error {error.errno or 0} {str(error.strerror or error).splitlines()[0]}")
        _end_group(anchor)
        os._exit(START_FAILED)
    if piped:
        _release_stdio()  # before "started": the command has its own copies, and ours would hold the pipes open
    _report_started(status_fd, anchor, provider=start.provider)
    reader = None if piped else _start_copy(child, log_max_bytes)
    code = _wait_for(child, owner, grace_seconds, anchor, stopping)
    _end_group(anchor)  # closes the pipe's write end in every process of the group
    if reader is not None:
        reader.join(READER_JOIN_SECONDS)
    if start.provider:
        _report(status_fd, "ended")
    _end_like(code)


def _report_started(status_fd: int, anchor: int, *, provider: bool) -> None:
    """A provider's owner learns the group and keeps the fd to its end; a job's owner gets
    `started` and the fd's end at once, as before provider mode existed."""
    if provider:
        _report(status_fd, f"started {anchor}")
        return
    _report(status_fd, "started")
    os.close(status_fd)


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
