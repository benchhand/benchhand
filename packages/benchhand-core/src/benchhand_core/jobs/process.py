# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""A command in a process group of its own, under a supervisor that ends the group with it.

`SupervisedProcess` starts the supervisor (see supervisor.py), which starts the command and kills
the whole group when the command ends or this process does. The supervisor stays unreaped until
it exits, so its pid cannot be reused and signals to it never reach another process. This module
never signals a process group: the supervisor, which holds the group's id, does.
"""

from __future__ import annotations

import os
import re
import signal
import subprocess
import sys
from collections.abc import Mapping, Sequence
from contextlib import suppress
from dataclasses import dataclass
from pathlib import Path
from typing import IO

from benchhand_contracts.models.jobs.job_schema import ProcessIdentity

from benchhand_core.jobs.identity import Unsupported, process_identity, require_posix
from benchhand_core.jobs.supervisor import LOG_PREFIX, PIPES, PROVIDER_MODE, REFUSED, SUPERVISOR_SCRIPT
from benchhand_core.jobs.work import BoundedLog, WorkLaunch

RECORD_BYTES = 256  # the longest status record the supervisor sends, its newline included
_STARTED = re.compile(rb"started ([1-9][0-9]{0,9})\n")
_ERROR = re.compile(rb"error ([0-9]{1,5}) ([^\n]*)\n")
MALFORMED_RECORD = "the supervisor sent a malformed status record"
REFUSED_ENVIRONMENT = "the supervisor refused the provider's environment"

DEFAULT_GRACE_SECONDS = 2.0  # TERM to KILL
STOP_MARGIN_SECONDS = 5.0  # beyond the grace, for a stuck supervisor to end before it is killed


class SupervisedProcess:
    """A `JobWork` (work.py) that is a command under a supervisor. `identity` is the supervisor's pid and start
    identity, and `provider_id` is None: no provider runs it."""

    provider_id: None = None

    def __init__(
        self,
        command: Sequence[str],
        *,
        cwd: Path,
        env: Mapping[str, str],
        output: BoundedLog | None,
        grace_seconds: float = DEFAULT_GRACE_SECONDS,
    ) -> None:
        """The command's stdout and stderr go to `output` through the supervisor, or to pipes when it is None. Raises what `subprocess.Popen` raises when the command cannot be executed from `cwd`,
        for example FileNotFoundError or PermissionError."""
        require_posix()
        if not command:
            raise ValueError("a supervised process needs a command")
        self.command = tuple(command)
        self.grace_seconds = grace_seconds
        piped = subprocess.PIPE if output is None else None
        read_fd, write_fd = os.pipe()
        try:
            self._popen = subprocess.Popen(
                supervisor_argv(
                    grace_seconds,
                    write_fd,
                    PIPES if output is None else f"{LOG_PREFIX}{output.max_bytes}",
                    self.command,
                ),
                cwd=cwd,
                env=dict(env),
                stdin=subprocess.DEVNULL if output else piped,
                stdout=output.file if output else piped,
                stderr=subprocess.STDOUT if output else piped,
                pass_fds=(write_fd,),
                start_new_session=True,
            )
        except BaseException:
            os.close(read_fd)
            raise
        finally:
            os.close(write_fd)
        try:
            self._await_start(read_fd)
            start_identity = process_identity(self.pid)  # the unreaped supervisor still has it
            if start_identity is None:
                raise Unsupported(f"the supervisor {self.pid} ended before it could be identified")
            self.identity = ProcessIdentity(pid=self.pid, identity=start_identity)
        except BaseException:
            self.terminate()
            self._close_pipes()
            raise

    @property
    def stdin(self) -> IO[bytes] | None:
        """The command's stdin in pipes mode; None otherwise. The caller closes it, which sends the end of input.
        Closing it does not reap the process: use `exited()` or `terminate()` for that."""
        return self._popen.stdin

    @property
    def stdout(self) -> IO[bytes] | None:
        """The command's stdout in pipes mode; None otherwise. The caller drains it as needed (an unread full pipe
        blocks the command) and closes it. Closing it does not reap the process: use `exited()` or `terminate()`."""
        return self._popen.stdout

    @property
    def stderr(self) -> IO[bytes] | None:
        """The command's stderr in pipes mode; None otherwise. The caller drains it as needed (an unread full pipe
        blocks the command) and closes it. Closing it does not reap the process: use `exited()` or `terminate()`."""
        return self._popen.stderr

    def _close_pipes(self) -> None:
        for pipe in (self._popen.stdin, self._popen.stdout, self._popen.stderr):
            if pipe is not None:
                with suppress(OSError):
                    pipe.close()

    def _await_start(self, read_fd: int) -> None:
        # A job's start report, parsed exactly as before provider mode existed: provider mode has a
        # parser of its own, `read_start`, and changes nothing here.
        with os.fdopen(read_fd, encoding="utf-8", errors="replace") as status:
            line = status.readline().strip()
        if line == "started":
            return
        code = self._popen.wait()
        kind, _, rest = line.partition(" ")
        number, _, message = rest.partition(" ")
        if kind == "error" and number.isdecimal() and int(number) > 0:
            raise OSError(int(number), message, self.command[0])
        raise OSError(f"the supervisor ended with status {code} before it started {self.command[0]}")

    @property
    def pid(self) -> int:
        return self._popen.pid

    def exited(self) -> bool:
        """Whether the command is over and its group gone: the supervisor ended. Reaps it."""
        return self._popen.poll() is not None

    def terminate(self, grace_seconds: float | None = None) -> int:
        """Ask the supervisor to stop the command: TERM to its group, then KILL. The supervisor kills after the
        grace period it was started with, so pass that one; `grace_seconds` (default: that one) only sets how long
        this waits for it. Returns the command's exit status (a negative status is the signal that ended it).
        Idempotent."""
        grace = self.grace_seconds if grace_seconds is None else grace_seconds
        if self._popen.returncode is None:
            try:
                self._popen.send_signal(signal.SIGTERM)  # a no-op once the supervisor is reaped
                return self._popen.wait(timeout=grace + STOP_MARGIN_SECONDS)
            except subprocess.TimeoutExpired:
                self._popen.kill()  # the supervisor's anchor then kills the group
        return self._popen.wait()


@dataclass(frozen=True)
class CommandLauncher:
    """The `WorkLauncher` of a `JobSpec`: starts `argv` under a supervisor. `env` is added to the service's
    environment, and the job finds its id in BENCHHAND_JOB_ID and its result file in BENCHHAND_JOB_RESULT.
    `env_allowlist`, when set, names the only variables the command gets, from the service's environment or `env`,
    as a registered kind's command does (FR-054)."""

    argv: Sequence[str]
    env: Mapping[str, str]
    env_allowlist: frozenset[str] | None = None

    def __call__(self, launch: WorkLaunch) -> SupervisedProcess:
        env = {
            name: value
            for name, value in {**os.environ, **self.env}.items()
            if self.env_allowlist is None or name in self.env_allowlist
        }
        env |= {"BENCHHAND_JOB_ID": launch.job_id, "BENCHHAND_JOB_RESULT": str(launch.output)}
        return SupervisedProcess(
            self.argv,
            cwd=launch.cwd,
            env=env,
            output=launch.log,
            grace_seconds=launch.grace_seconds,
        )


def supervisor_argv(
    grace_seconds: float, status_fd: int, output: str, command: Sequence[str], *, provider: bool = False
) -> list[str]:
    """The command line that starts `command` under the supervisor, owned by this process, with
    `output` as the supervisor's output mode (`PIPES` or `log:<max bytes>`). With `provider`, the
    supervisor runs in provider mode and execs exactly the environment payload."""
    return [
        sys.executable,
        "-I",
        "-S",
        "-B",
        str(SUPERVISOR_SCRIPT),
        *([PROVIDER_MODE] if provider else []),
        str(os.getpid()),
        str(grace_seconds),
        str(status_fd),
        output,
        *command,
    ]


def read_start(supervisor: subprocess.Popen[bytes], status_fd: int, program: str) -> int:
    """Read the supervisor's start report from `status_fd` and leave the fd open. Returns the id of
    the process group the command runs in. Raises OSError, with the errno the supervisor reported
    when it has one, when the command did not start, and with a fixed message when the supervisor
    refused the environment or sent anything but an exact record of at most RECORD_BYTES."""
    line = _read_line(status_fd)
    if started := _STARTED.fullmatch(line):
        return int(started.group(1))
    if line and line != f"{REFUSED}\n".encode() and not _ERROR.fullmatch(line):
        raise OSError(MALFORMED_RECORD)  # the caller kills the supervisor; waiting could block
    code = supervisor.wait()
    if line == f"{REFUSED}\n".encode():
        raise OSError(REFUSED_ENVIRONMENT)
    if (error := _ERROR.fullmatch(line)) and int(error.group(1)) > 0:
        message = error.group(2).decode("utf-8", errors="replace")
        raise OSError(int(error.group(1)), message, program)
    raise OSError(f"the supervisor ended with status {code} before it started {program}")


def _read_line(fd: int) -> bytes:
    """One line from `fd` with its newline, read a byte at a time so that nothing after it is
    consumed, and at most RECORD_BYTES: a longer line is returned cut short, without a newline."""
    data = bytearray()
    while not data.endswith(b"\n") and len(data) < RECORD_BYTES and (byte := os.read(fd, 1)):
        data += byte
    return bytes(data)
