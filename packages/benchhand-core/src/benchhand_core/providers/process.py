# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""One provider process: the job service's supervisor, the provider under it, and three pipes.

`ProviderProcess` starts the job supervisor (`benchhand_core.jobs.supervisor`) in provider mode,
which starts the provider in a process group of its own and kills that group when the provider
ends, when this process ends however abruptly, or when it is asked to stop; should the supervisor
itself be killed, its anchor kills the group (research R3, FR-024). The provider runs in the project
root (FR-002) with exactly the allowlisted environment of research R17 (A-4): the supervisor execs
it with that mapping and refuses any other. Standard error is read continuously into a ring of its
last bytes (FR-004) and never parsed.

Teardown (FR-024, FR-025). `kill()` and `close()` send SIGKILL to the provider's group and to the
supervisor's, by the two group ids recorded at start, and reap the supervisor without blocking.
Every signal and every reap runs under one lock, and no signal follows the supervisor's reap. A
teardown returns only once the provider's exit is confirmed, and two facts confirm it: the status
fd read to its own end of file, with every record after the start parsed and exactly `ended` or
none, and the supervisor's reap within `TEARDOWN_SECONDS` of the kill. Closing the status fd is not
its end of file, and a poll that returns a status after the deadline is late: neither confirms
anything. On top of both, standard error must reach its end of file within `TEARDOWN_SECONDS` of
the reap, which comes once every process holding the pipe is gone; that end of file alone confirms
nothing. Anything else raises `ExitUnconfirmed`; a deadline that runs out
means that something outlived the teardown, never a clean end. A failure of the stderr reader
itself raises `StderrReaderFailed`, a kind of `ExitUnconfirmed`.

The provider's group is signalled only while its id is the provider's: while the supervisor runs,
or once the supervisor died without reporting that it ended the group, while the provider's
standard error is still open. Ownership of the group is unfixed until bead bhn-arv0: these checks
rest on the status and stderr pipes, not on the operating system, and this module does not claim
them closed. A process that left the group with `setsid` is outside them too (bead bhn-arv0).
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
from collections.abc import Mapping, Sequence
from contextlib import suppress
from pathlib import Path
from types import TracebackType
from typing import IO

from benchhand_core.jobs.identity import Unsupported, require_posix
from benchhand_core.jobs.process import (
    DEFAULT_GRACE_SECONDS,
    RECORD_BYTES,
    STOP_MARGIN_SECONDS,
    read_start,
    supervisor_argv,
)
from benchhand_core.jobs.supervisor import (
    ENVIRONMENT_VARIABLE,
    HOST_VARIABLES,
    INHERITED_VARIABLES,
    PIPES,
    executable,
)

STDERR_RING_BYTES = 64 * 1024  # STUB(bhn-mol-psm3.7): providers.stderr_ring_bytes, research R9's default
STDERR_TAIL_BYTES = 4 * 1024  # STUB(bhn-mol-psm3.7): providers.stderr_tail_bytes, research R9's default
# STUB(bhn-mol-psm3.7): the teardown deadline, for the reap after the kill and for the end of file
# after the reap; past it the provider's exit is unconfirmed.
TEARDOWN_SECONDS = 5.0
_POLL_SECONDS = 0.01  # between two non-blocking reaps
# STUB(bhn-arv0.1): native provider launch on macOS waits for OS-backed group ownership.
DARWIN_REFUSAL = (
    "benchhand does not start a provider natively on macOS yet; run benchhand in its container, "
    "the safe default."
)
UNUSABLE_COMMAND = "a provider command argument holds a NUL or an unencodable character"


def _on_macos() -> bool:
    """A call rather than a comparison, so a type checker running on macOS does not take the rest of
    `ProviderProcess.__init__` for unreachable."""
    return sys.platform == "darwin"


class ExitUnconfirmed(RuntimeError):
    """The provider's exit could not be confirmed: a process may have outlived the teardown."""

    message = "the provider's exit is unconfirmed: a process may have outlived the teardown"

    def __init__(self) -> None:
        super().__init__(self.message)


class StderrReaderFailed(ExitUnconfirmed):
    """The stderr reader failed or did not end, so it could not confirm the provider's exit."""

    message = "the provider's stderr reader failed, so its exit is unconfirmed"


def provider_environment(
    host: Mapping[str, str], inherited: Mapping[str, str] | None = None
) -> dict[str, str]:
    """A provider's whole environment: the allowlisted variables of `inherited` (by default this
    process's environment) that are set, and the host-set variables `host`. Raises ValueError for
    a name in `host` that research R17 does not list, so nothing else can reach a provider."""
    unknown = sorted(set(host) - HOST_VARIABLES)
    if unknown:
        raise ValueError(f"not a host-set provider variable: {', '.join(unknown)}")
    source = os.environ if inherited is None else inherited
    environment = {name: source[name] for name in INHERITED_VARIABLES if name in source}
    environment.update(host)
    unusable = sorted(name for name, value in environment.items() if not executable(value))
    if unusable:  # names only: the values may be the host's own
        raise ValueError(
            f"a provider variable holds a NUL or an unencodable character: {', '.join(unusable)}"
        )
    return environment


def _check_sizes(ring_bytes: int, tail_bytes: int) -> None:
    if not 0 < tail_bytes <= ring_bytes:
        raise ValueError(
            f"the stderr tail ({tail_bytes} B) must be positive and fit the ring ({ring_bytes} B)"
        )


class StderrRing:
    """The last `ring_bytes` bytes a pipe delivered, read on a thread of its own until end of file
    or until `stop()`.

    The bytes are raw provider output and may hold anything, secrets included. They are for host
    code only: no sink (a log, a finding, a tool result) may show them before FR-073's filter has
    run over them."""

    def __init__(self, pipe: IO[bytes], ring_bytes: int, tail_bytes: int) -> None:
        _check_sizes(ring_bytes, tail_bytes)
        self._pipe = pipe
        self._ring_bytes = ring_bytes
        self._tail_bytes = tail_bytes
        self._buffer = bytearray()
        self._lock = threading.Lock()
        self._stopped = False
        self._end_of_file = False
        self._failed = False
        self._wake_read, self._wake_write = os.pipe()  # closing the write end wakes the reader
        self._wake_open = True
        self._thread = threading.Thread(target=self._drain, name="provider-stderr", daemon=True)
        try:
            self._thread.start()
        except BaseException:
            os.close(self._wake_read)
            self._close_wake()
            raise

    def _drain(self) -> None:
        poller = select.poll()
        poller.register(self._pipe.fileno(), select.POLLIN)
        poller.register(self._wake_read, select.POLLIN)
        try:
            while self._read_some(poller):
                pass
        except OSError:
            self._failed = True  # the pipe broke; what was read stays
        finally:
            self._pipe.close()
            os.close(self._wake_read)
            self._close_wake()

    def _read_some(self, poller: select.poll) -> bool:
        """Read one chunk when the pipe has one. Whether to go on: not at end of file, not stopped."""
        ready = dict(poller.poll())
        if self._stopped:
            return False
        if self._pipe.fileno() not in ready:
            return True
        chunk = os.read(self._pipe.fileno(), self._ring_bytes)
        if not chunk:
            self._end_of_file = True
            return False
        with self._lock:
            self._buffer += chunk
            del self._buffer[: -self._ring_bytes]
        return True

    def _close_wake(self) -> None:
        """Close the wake pipe's write end, exactly once, whichever path comes first."""
        with self._lock:
            if self._wake_open:
                self._wake_open = False
                os.close(self._wake_write)

    def contents(self) -> bytes:
        """Everything the ring holds: at most the last `ring_bytes` bytes."""
        with self._lock:
            return bytes(self._buffer)

    def tail(self) -> bytes:
        """The failure tail: the last `tail_bytes` bytes."""
        with self._lock:
            return bytes(self._buffer[-self._tail_bytes :])

    @property
    def reached_end_of_file(self) -> bool:
        """Whether the reader saw the pipe's end of file: every process holding it was gone."""
        return self._end_of_file

    @property
    def failed(self) -> bool:
        """Whether reading the pipe failed."""
        return self._failed

    def wait_closed(self, timeout: float) -> bool:
        """Wait up to `timeout` seconds for the reader to end: at end of file, which comes once every
        process holding the pipe is gone, or after `stop()`. Whether it ended."""
        self._thread.join(timeout)
        return not self._thread.is_alive()

    def stop(self, timeout: float = TEARDOWN_SECONDS) -> bool:
        """End the reader now, whether or not the pipe is at end of file, and wait up to `timeout`
        seconds for it. Whether it ended. Idempotent."""
        self._stopped = True
        self._close_wake()
        return self.wait_closed(timeout)


class ProviderProcess:
    """A provider started under the job supervisor, with pipes on its standard input, output and
    error. `pid` is the supervisor's.

    `stdin` and `stdout` are unbuffered and belong to the caller, who speaks the protocol over them.
    Standard error goes to `stderr`, a `StderrRing` of `providers.stderr_ring_bytes`; its `tail()`
    is the failure tail of `providers.stderr_tail_bytes`. That tail is raw: host code may read it,
    but no sink may show it unfiltered (FR-073's filter, a later bead)."""

    stdin: IO[bytes]
    stdout: IO[bytes]
    stderr: StderrRing

    def __init__(
        self,
        command: Sequence[str],
        *,
        project_root: Path,
        host_variables: Mapping[str, str] | None = None,
        grace_seconds: float = DEFAULT_GRACE_SECONDS,
    ) -> None:
        """Raises Unsupported on macOS, before any process starts (bead bhn-arv0.1); ValueError for
        a variable `provider_environment` refuses; and what `subprocess.Popen` raises when the
        command cannot be executed, for example FileNotFoundError or PermissionError."""
        if _on_macos():  # STUB(bhn-arv0.1)
            raise Unsupported(DARWIN_REFUSAL)
        require_posix()
        if not command:
            raise ValueError("a provider process needs a command")
        if not all(executable(argument) for argument in command):
            raise ValueError(UNUSABLE_COMMAND)
        ring_bytes, tail_bytes = STDERR_RING_BYTES, STDERR_TAIL_BYTES
        _check_sizes(ring_bytes, tail_bytes)
        self.command = tuple(command)
        self.grace_seconds = grace_seconds
        environment = provider_environment(host_variables or {})
        read_fd, write_fd = os.pipe()
        try:
            # STUB(bhn-iqe2): SupervisedProcess has a pipes mode now, but not provider mode's status
            # records and exact environment, so this starts the supervisor itself in its PIPES output
            # mode; swap to SupervisedProcess once it offers them.
            self._popen = subprocess.Popen(
                supervisor_argv(grace_seconds, write_fd, PIPES, self.command, provider=True),
                cwd=project_root,
                env={**environment, ENVIRONMENT_VARIABLE: json.dumps(environment)},
                stdin=subprocess.PIPE,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                bufsize=0,
                pass_fds=(write_fd,),
                start_new_session=True,
            )
        except BaseException:
            os.close(read_fd)
            raise
        finally:
            os.close(write_fd)
        self._lock = threading.Lock()  # every signal and every reap
        self._status_fd: int | None = read_fd  # open until the supervisor's end of file
        self._status_eof = False  # whether that end of file was read: a forced close is none
        self._status = b""  # what the supervisor reported after its start, at most RECORD_BYTES
        self._status_overflow = False
        self._supervisor_group = self._popen.pid  # it leads its own session
        self._provider_group: int | None = None
        self._ring: StderrRing | None = None
        try:
            self._start(ring_bytes, tail_bytes)
        except BaseException:
            self._abandon()
            raise

    def _start(self, ring_bytes: int, tail_bytes: int) -> None:
        stdin, stdout, stderr = self._popen.stdin, self._popen.stdout, self._popen.stderr
        assert stdin is not None and stdout is not None and stderr is not None  # three pipes asked for
        self.stdin, self.stdout = stdin, stdout
        assert self._status_fd is not None
        self._provider_group = read_start(self._popen, self._status_fd, self.command[0])
        os.set_blocking(self._status_fd, False)
        self._ring = self.stderr = StderrRing(stderr, ring_bytes, tail_bytes)

    def _abandon(self) -> None:
        """Undo a start that failed after the spawn: kill, reap, and close every fd."""
        with suppress(ExitUnconfirmed):
            self._kill_and_reap()
        for pipe in (self._popen.stdin, self._popen.stdout):
            if pipe is not None:
                pipe.close()
        if self._ring is not None:
            self._ring.stop()
        elif self._popen.stderr is not None:
            self._popen.stderr.close()
        self._close_status()

    @property
    def pid(self) -> int:
        return self._popen.pid

    def wait(self, timeout: float | None = None) -> int:
        """Wait for the provider to end and its exit to be confirmed, reaping without blocking.
        Returns the provider's status (a negative status is the signal that ended it). Raises
        subprocess.TimeoutExpired when the supervisor is not reaped within `timeout` seconds, and
        ExitUnconfirmed when its exit is not confirmed within TEARDOWN_SECONDS of the reap."""
        deadline = None if timeout is None else time.monotonic() + timeout
        if (code := self._reap(deadline)) is None:
            raise subprocess.TimeoutExpired("provider", timeout or 0.0)
        self._confirm()
        return code

    def terminate(self) -> int:
        """Stop the provider: TERM to its group, KILL after the grace period, by the supervisor's
        rules, then `kill()` should the supervisor not end in time. Returns the provider's status
        once its exit is confirmed; raises ExitUnconfirmed otherwise. Idempotent."""
        with self._lock:
            if self._popen.returncode is None:
                with suppress(ProcessLookupError):
                    os.kill(self._supervisor_group, signal.SIGTERM)  # unreaped, so still ours
        try:
            return self.wait(self.grace_seconds + STOP_MARGIN_SECONDS)
        except subprocess.TimeoutExpired:
            return self.kill()

    def kill(self) -> int:
        """End the provider now: SIGKILL to its group and the supervisor's, a non-blocking reap of
        the supervisor, and the confirmation of its exit: the stderr end of file, which comes once
        the provider's whole group has exited, and an exact `ended` record or none. Holds the lock
        only for a signal or a reap, writes nothing and waits for no protocol reader, so a provider
        that never reads its input and has filled its output cannot hold it up (security review S6).
        Returns the supervisor's status. Raises ExitUnconfirmed when the supervisor is not reaped
        within TEARDOWN_SECONDS, leaving the reader running so that a later call can confirm the
        exit; and ExitUnconfirmed, or StderrReaderFailed, when the exit is not confirmed after the
        reap, ending the reader. Idempotent."""
        code = self._kill_and_reap()
        self._confirm()
        return code

    def close(self) -> None:
        """`kill()`, closing the caller's pipes before the exit is confirmed and ending the stderr
        reader whatever happened. Raises what `kill()` raises, and StderrReaderFailed when the
        reader does not end."""
        try:
            try:
                self._kill_and_reap()
            finally:
                for pipe in (self.stdin, self.stdout):
                    with suppress(OSError):
                        pipe.close()
            self._confirm()
        finally:
            reader_ended = self.stderr.stop()
            with self._lock:
                self._read_status()  # every record that came in, so none is discarded unread
                self._close_status()  # not an end of file: a later call cannot confirm from it
        if not reader_ended:
            raise StderrReaderFailed()

    def _kill_and_reap(self) -> int:
        with self._lock:
            if self._popen.returncode is None:
                self._kill_provider_group()
                with suppress(ProcessLookupError):
                    os.killpg(self._supervisor_group, signal.SIGKILL)  # its unreaped leader holds it
        if (code := self._reap(time.monotonic() + TEARDOWN_SECONDS)) is None:
            raise ExitUnconfirmed()
        return code

    def _reap(self, deadline: float | None) -> int | None:
        """Reap the supervisor without blocking until `deadline`. Its status, or None at the deadline.
        A status the supervisor had before this call counts; one a poll returns after the deadline
        does not: it is late, and the exit it reports is unconfirmed."""
        if (code := self._popen.returncode) is not None:
            return code
        while True:
            code = self._poll()
            if deadline is not None and time.monotonic() > deadline:
                return None
            if code is not None:
                return code
            time.sleep(_POLL_SECONDS)

    def _confirm(self) -> None:
        """Confirm the reaped supervisor's exit within TEARDOWN_SECONDS: the stderr reader at end of
        file, the status fd read to its own end of file (a forced close is none), and the status
        records after the start exactly `ended` or none. Otherwise end the reader and raise."""
        ring = self.stderr
        if not ring.wait_closed(TEARDOWN_SECONDS):
            if not ring.stop():
                raise StderrReaderFailed()
            raise ExitUnconfirmed()  # something still holds the pipe: it outlived the teardown
        if ring.failed:
            raise StderrReaderFailed()
        with self._lock:
            self._read_status()
            confirmed = self._status_eof and self._status in (b"", b"ended\n")
        if not (ring.reached_end_of_file and confirmed and not self._status_overflow):
            raise ExitUnconfirmed()

    def _poll(self) -> int | None:
        """Reap the supervisor without blocking. One that died without ending the provider's group
        has the group killed first."""
        with self._lock:
            if self._popen.returncode is None:
                running, ended = self._read_status()
                if not running and not ended:
                    self._kill_provider_group()
            return self._popen.poll()

    def _kill_provider_group(self) -> None:
        """SIGKILL to the provider's group while its id is the provider's. Under the lock."""
        if self._provider_group is not None and self._provider_group_held():
            with suppress(ProcessLookupError):
                os.killpg(self._provider_group, signal.SIGKILL)

    def _provider_group_held(self) -> bool:
        running, ended = self._read_status()
        if running:
            return True  # the anchor holds the id until the supervisor has killed the group
        return not ended and self._ring is not None and not self._ring.wait_closed(0)

    def _read_status(self) -> tuple[bool, bool]:
        """Whether the supervisor still runs (its status fd is open) and whether it reported, in one
        exact record, that it ended the provider's group. Reads without blocking, and keeps at most
        RECORD_BYTES: more than that is malformed and confirms nothing."""
        if self._status_fd is not None:
            with suppress(BlockingIOError):
                while chunk := os.read(self._status_fd, RECORD_BYTES):
                    self._status = (self._status + chunk)[: RECORD_BYTES + 1]
                self._status_eof = True  # the read returned the end of file itself
                self._close_status()
            self._status_overflow = self._status_overflow or len(self._status) > RECORD_BYTES
        return self._status_fd is not None, self._status == b"ended\n" and not self._status_overflow

    def _close_status(self) -> None:
        if self._status_fd is not None:
            os.close(self._status_fd)
            self._status_fd = None

    def __enter__(self) -> ProviderProcess:
        return self

    def __exit__(
        self, kind: type[BaseException] | None, error: BaseException | None, traceback: TracebackType | None
    ) -> None:
        self.close()
