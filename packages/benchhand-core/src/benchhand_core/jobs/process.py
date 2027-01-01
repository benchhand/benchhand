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

import json
import os
import select
import signal
import subprocess
import sys
import threading
import time
from collections.abc import Callable, Mapping, Sequence
from contextlib import suppress
from dataclasses import dataclass
from pathlib import Path
from typing import IO

from benchhand_contracts.models.jobs.job_schema import ProcessIdentity

from benchhand_core.jobs.identity import Unsupported, process_identity, require_posix
from benchhand_core.jobs.supervisor import (
    ENVIRONMENT_VARIABLE,
    KILL_SIGNAL,
    LOG_PREFIX,
    PIPES,
    PROVIDER_MODE,
    SUPERVISOR_SCRIPT,
)
from benchhand_core.jobs.work import BoundedLog, WorkLaunch

DEFAULT_GRACE_SECONDS = 2.0  # TERM to KILL
STOP_MARGIN_SECONDS = (
    5.0  # beyond the grace, for a stuck supervisor to end before it is killed, and again to reap it
)
KILL_SECONDS = STOP_MARGIN_SECONDS * 2
"""The bound of a `kill()` given no budget: the supervisor's end, and the reap of a supervisor killed itself."""
START_SECONDS = 30.0  # for the supervisor to report that the command started; past it the start fails
START_POLL_SECONDS = 0.1  # one locked slice of the start wait: a concurrent close waits at most this long


@dataclass(frozen=True)
class ExactEnvironment:
    """A command's whole environment, which may be empty: the supervisor execs the command with exactly these
    variables and adds none of its own (provider mode, FR-002). Pass it as `env` of a `SupervisedProcess`."""

    variables: Mapping[str, str]


class SupervisedProcess:
    """A `JobWork` (work.py) that is a command under a supervisor. `identity` is the supervisor's pid and start
    identity, and `provider_id` is None: no provider runs it."""

    provider_id: None = None
    _command_over = False
    _ended_on_its_own: bool | None = None  # what the supervisor said of the command's end, once it did

    def __init__(  # noqa: PLR0913 - the command's own inputs, each keyword-only
        self,
        command: Sequence[str],
        *,
        cwd: Path,
        env: Mapping[str, str] | ExactEnvironment,
        output: BoundedLog | None,
        grace_seconds: float = DEFAULT_GRACE_SECONDS,
        on_spawn: Callable[[SupervisedProcess], None] | None = None,
        held_fds: Sequence[int] = (),
    ) -> None:
        """The command's stdout and stderr go to `output` through the supervisor, or to pipes when it is None.
        `held_fds` are open descriptors the supervisor and its anchor inherit, and the command does not: they stay
        open until the group is gone, so a `flock` on one is released only then, even if this process is killed.
        `on_spawn` is given this process as soon as the supervisor runs, before it has reported that the command
        started, so a caller that gives up meanwhile can `kill()` it; only `kill()`, `terminate()` and `wait()`
        work until the constructor returns. Raises what `subprocess.Popen` raises when the command cannot be executed from `cwd`, for example
        FileNotFoundError or PermissionError, and TimeoutError when the supervisor reports nothing within
        START_SECONDS."""
        require_posix()
        if not command:
            raise ValueError("a supervised process needs a command")
        self.command = tuple(command)
        self.grace_seconds = grace_seconds
        self._status_fd: int | None = None  # the supervisor's report, until it is over
        self._status_buffer = b""
        self._status_lock = threading.Lock()
        self._command_over = False
        piped = subprocess.PIPE if output is None else None
        exact = isinstance(env, ExactEnvironment)
        if isinstance(env, ExactEnvironment):
            variables = {**env.variables, ENVIRONMENT_VARIABLE: json.dumps(env.variables)}
        else:
            variables = dict(env)
        read_fd, write_fd = os.pipe()
        try:
            self._popen = subprocess.Popen(
                [
                    sys.executable,
                    "-I",
                    "-S",
                    "-B",
                    str(SUPERVISOR_SCRIPT),
                    *([PROVIDER_MODE] if exact else []),
                    str(os.getpid()),
                    str(grace_seconds),
                    str(write_fd),
                    PIPES if output is None else f"{LOG_PREFIX}{output.max_bytes}",
                    *command,
                ],
                cwd=cwd,
                env=variables,
                stdin=subprocess.DEVNULL if output else piped,
                stdout=output.file if output else piped,
                stderr=subprocess.STDOUT if output else piped,
                bufsize=0,
                pass_fds=(write_fd, *held_fds),
                start_new_session=True,
            )
        except BaseException:
            os.close(read_fd)
            raise
        finally:
            os.close(write_fd)
        self._status_fd = read_fd
        try:
            if on_spawn is not None:
                on_spawn(self)
            self._await_start()
            start_identity = process_identity(self.pid)  # the unreaped supervisor still has it
            if start_identity is None:
                raise Unsupported(f"the supervisor {self.pid} ended before it could be identified")
            self.identity = ProcessIdentity(pid=self.pid, identity=start_identity)
        except BaseException:
            try:
                self.terminate()
            finally:
                self._close_status()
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

    def _await_start(self) -> None:
        line = self._start_line()
        if line is None:
            raise TimeoutError(f"the supervisor reported nothing within {START_SECONDS:g} s")
        if line == "started":
            return
        self._close_status()
        code = self._popen.wait(START_SECONDS)  # the report ended: the supervisor is ending too
        kind, _, rest = line.partition(" ")
        number, _, message = rest.partition(" ")
        if kind == "error" and number.isdecimal() and int(number) > 0:
            raise OSError(int(number), message, self.command[0])
        raise OSError(f"the supervisor ended with status {code} before it started {self.command[0]}")

    def _start_line(self) -> str | None:
        """The supervisor's first line, read in short slices under `_status_lock`, so a concurrent `kill()` (which
        `on_spawn` makes possible) never closes the fd mid-read and the fd number is never read once reused. The
        signal is sent without the lock; only the close waits, for one slice. A report closed meanwhile reads as "":
        the supervisor ended."""
        due = time.monotonic() + START_SECONDS
        while True:
            remaining = due - time.monotonic()
            with self._status_lock:
                line = self._status_line(min(START_POLL_SECONDS, max(0.0, remaining)))
            if line is not None or remaining <= 0:
                return line

    def _status_line(self, timeout: float) -> str | None:
        """The next line of the supervisor's report, or "" at its end; None when none came within `timeout`
        seconds. The caller holds `_status_lock`, or is the constructor."""
        due = time.monotonic() + timeout
        while b"\n" not in self._status_buffer:
            fd = self._status_fd
            if fd is None:
                break
            if not select.select([fd], [], [], max(0.0, due - time.monotonic()))[0]:
                return None
            chunk = os.read(fd, 256)
            if not chunk:
                self._close_status_fd()
                break
            self._status_buffer += chunk
        line, _, self._status_buffer = self._status_buffer.partition(b"\n")
        return line.decode("utf-8", "replace").strip()

    def _close_status_fd(self) -> None:
        if self._status_fd is not None:
            os.close(self._status_fd)
            self._status_fd = None

    def _close_status(self) -> None:
        """Close the supervisor's report once the supervisor is reaped or its start failed."""
        with self._status_lock:
            self._close_status_fd()

    def command_exited(self, timeout: float = 0.0) -> bool:
        """Whether the command itself has ended, waiting up to `timeout` seconds for it. The supervisor reports it
        before it ends the command's helpers, so this is true while the group's cleanup is still running; it is also
        true once the supervisor is gone, whatever it reported."""
        if self._command_over:
            return True
        with self._status_lock:
            if self._popen.poll() is None:
                self._read_exit(timeout)
                return self._command_over
            self._read_exit(0.0)  # what the supervisor said before it ended
            self._command_over = True
            self._close_status_fd()
        return True

    def _read_exit(self, timeout: float) -> None:
        """Read the supervisor's report up to the command's end, waiting up to `timeout` seconds for it. The caller
        holds `_status_lock`."""
        while not self._command_over:
            line = self._status_line(timeout)
            if line is None:
                return
            timeout = 0.0
            kind = line.partition(" ")[0]
            if kind in ("exited", "ended"):
                self._ended_on_its_own = kind == "exited"
            self._command_over = kind in ("exited", "ended") or not line and self._status_fd is None

    def ended_on_its_own(self) -> bool:
        """Whether the supervisor saw the command end before it had signalled the group: an exit that was the
        command's own, though a stop or a kill was asked for meanwhile. False when the supervisor said it had
        signalled first, or said nothing: a supervisor that was killed before it reported."""
        with self._status_lock:
            self._read_exit(0.0)
        return self._ended_on_its_own is True

    @property
    def pid(self) -> int:
        return self._popen.pid

    def exited(self) -> bool:
        """Whether the command is over and its group gone: the supervisor ended. Reaps it."""
        if self._popen.poll() is None:
            return False
        self._close_status()
        return True

    def wait_exited(self, timeout: float) -> bool:
        """Whether the supervisor ended, waiting up to `timeout` seconds for it (watch.py). Nothing is reaped or
        closed here: `exited()`, on the service's thread, does that."""
        try:
            self._popen.wait(timeout)
        except subprocess.TimeoutExpired:
            return False
        return True

    def accept_cancel(self) -> bool:
        """Accept a cancel while the command runs: its outcome is decided only once it exited."""
        return not self.exited()

    def wait(self, timeout: float) -> int:
        """Wait up to `timeout` seconds for the supervisor to end, and reap it. Returns the command's exit status.
        Raises subprocess.TimeoutExpired when it has not ended by then."""
        code = self._popen.wait(timeout)
        self._close_status()
        return code

    def kill(self, timeout: float | None = None) -> int:
        """Have the supervisor kill the group now, with no TERM and no grace: it is sent SIGUSR1.
        Returns the command's exit status. Bounded:
        a supervisor that has not ended within STOP_MARGIN_SECONDS is killed itself, and its anchor kills the group.
        `timeout`, when given, is the budget of the whole call, which each of its waits
        takes what is left of. Raises subprocess.TimeoutExpired when the supervisor outlives that. Idempotent."""
        due = time.monotonic() + (KILL_SECONDS if timeout is None else timeout)
        try:
            return self._kill(due)
        finally:
            with self._status_lock:
                self._read_exit(0.0)  # whether the command's end was its own, before the report is closed
            self._close_status()

    def signal_kill(self) -> None:
        """SIGKILL to the supervisor's own group now, with no wait: its anchor then kills the command's group. It is
        sent under the lock every reap of the supervisor holds, so a supervisor reaped already, whose pid may be
        another process's by now, is sent nothing."""
        reaping: threading.Lock = self._popen._waitpid_lock  # noqa: SLF001  # pyright: ignore[reportAttributeAccessIssue]
        with reaping:  # Popen's reap lock: every wait and poll takes it
            if self._popen.returncode is None:
                with suppress(ProcessLookupError):
                    os.killpg(self._popen.pid, signal.SIGKILL)

    def _kill(self, due: float) -> int:
        if self._popen.returncode is None:
            try:
                self._popen.send_signal(KILL_SIGNAL)  # a no-op once the supervisor is reaped
                return self._popen.wait(timeout=_within(STOP_MARGIN_SECONDS, due))
            except subprocess.TimeoutExpired:
                # A stalled supervisor is killed alone: the group's id is not ours to signal, since the supervisor
                # reaps the anchor, which pins it, before it joins its log writer. Accepted gap: the anchor kills the
                # group asynchronously, at its next poll after the supervisor is gone.
                self._popen.kill()
        return self._popen.wait(timeout=_within(STOP_MARGIN_SECONDS, due))

    def terminate(self, grace_seconds: float | None = None) -> int:
        """Ask the supervisor to stop the command: TERM to its group, then KILL. The supervisor kills after the
        grace period it was started with, so pass that one; `grace_seconds` (default: that one) only sets how long
        this waits for it. Returns the command's exit status (a negative status is the signal that ended it).
        Every wait is bounded: raises subprocess.TimeoutExpired when the supervisor outlives its own KILL by
        STOP_MARGIN_SECONDS. Idempotent."""
        code = self._terminate(self.grace_seconds if grace_seconds is None else grace_seconds)
        self._close_status()
        return code

    def _terminate(self, grace: float) -> int:
        if self._popen.returncode is None:
            try:
                self._popen.send_signal(signal.SIGTERM)  # a no-op once the supervisor is reaped
                return self._popen.wait(timeout=grace + STOP_MARGIN_SECONDS)
            except subprocess.TimeoutExpired:
                # A stalled supervisor is killed alone: the group's id is not ours to signal, since the supervisor
                # reaps the anchor, which pins it, before it joins its log writer. Accepted gap: the anchor kills the
                # group asynchronously, at its next poll after the supervisor is gone.
                self._popen.kill()
        return self._popen.wait(timeout=STOP_MARGIN_SECONDS)


def _within(margin: float, due: float) -> float:
    """`margin` seconds, or what is left until `due` when that is less."""
    return max(0.0, min(margin, due - time.monotonic()))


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
