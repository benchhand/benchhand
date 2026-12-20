# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""One provider process: a `SupervisedProcess` in pipes mode with an exact environment, and its stderr ring.

`ProviderProcess` starts the provider under the job supervisor (`benchhand_core.jobs.supervisor`), which
runs it in a process group of its own and ends that group when the provider ends, when this process ends
however abruptly, or when it is asked to stop: TERM, a grace period, then KILL, and a reap (FR-024,
research R3). The host signals no group itself, and a descendant that leaves the group isn't tracked.
The provider runs in the project root with the environment of FR-002: the inherited names of the fixed
set, the user's passthrough names and `BENCHHAND_*`, then the variables the host sets, which win. The
supervisor execs it with exactly that mapping. Standard error is read continuously into a ring of its last
bytes (FR-004) and shown as it is (ADR-0026).

Shutdown never waits for the pipe's end of file (FR-024): `close()` stops the supervisor within a bound,
stops the stderr reader and closes the caller's pipes. Every wait here is bounded.
"""

from __future__ import annotations

import os
import select
import threading
from collections.abc import Callable, Iterable, Mapping, Sequence
from contextlib import suppress
from pathlib import Path
from types import TracebackType
from typing import IO, Protocol

from benchhand_contracts.models.jobs.job_schema import ProcessIdentity

from benchhand_core.config.provider_limits import ENTRIES
from benchhand_core.jobs.process import DEFAULT_GRACE_SECONDS, ExactEnvironment, SupervisedProcess

STDERR_RING_BYTES = ENTRIES["providers.stderr_ring_bytes"].default  # FR-004, the registry's entry
STDERR_TAIL_BYTES = ENTRIES["providers.stderr_tail_bytes"].default  # FR-004, the registry's entry
READER_STOP_SECONDS = 5.0  # for the stderr reader to end once it is told to stop
# FR-002: inherited from the host's own environment when set. Prefixes cover LC_*, XDG_* and BENCHHAND_*.
INHERITED_NAMES = frozenset({
    "PATH", "HOME", "USER", "LANG", "TZ", "TMPDIR", "TERM", "DISPLAY", "WAYLAND_DISPLAY",
    "SSL_CERT_FILE", "SSL_CERT_DIR",
})  # fmt: skip
INHERITED_PREFIXES = ("LC_", "XDG_", "BENCHHAND_")


def provider_environment(
    host: Mapping[str, str],
    passthrough: Iterable[str] = (),
    inherited: Mapping[str, str] | None = None,
) -> dict[str, str]:
    """A provider's whole environment (FR-002): from `inherited` (by default this process's environment) the
    names of INHERITED_NAMES, the prefixes of INHERITED_PREFIXES and the user's `passthrough` names that are
    set, then the variables `host` sets, which override an inherited one of the same name."""
    source = os.environ if inherited is None else inherited
    wanted = INHERITED_NAMES | set(passthrough)
    environment = {
        name: value for name, value in source.items() if name in wanted or name.startswith(INHERITED_PREFIXES)
    }
    environment.update(host)
    return environment


def _check_sizes(ring_bytes: int, tail_bytes: int) -> None:
    if not 0 < tail_bytes <= ring_bytes:
        raise ValueError(
            f"the stderr tail ({tail_bytes} B) must be positive and fit the ring ({ring_bytes} B)"
        )


class StderrRing:
    """The last `ring_bytes` bytes a pipe delivered, read on a thread of its own until end of file
    or until `stop()`.

    The bytes are the provider's own output, shown as it is (ADR-0026)."""

    def __init__(self, pipe: IO[bytes], ring_bytes: int, tail_bytes: int) -> None:
        _check_sizes(ring_bytes, tail_bytes)
        self._pipe = pipe
        self._ring_bytes = ring_bytes
        self._tail_bytes = tail_bytes
        self._buffer = bytearray()
        self._lock = threading.Lock()
        self._stopped = False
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
            with suppress(OSError):  # the pipe broke; what was read stays
                while self._read_some(poller):
                    pass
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

    @property
    def tail_bytes(self) -> int:
        """The configured size of the failure tail."""
        return self._tail_bytes

    def tail(self) -> bytes:
        """The failure tail: the last `tail_bytes` bytes."""
        with self._lock:
            return bytes(self._buffer[-self._tail_bytes :])

    def wait_closed(self, timeout: float) -> bool:
        """Wait up to `timeout` seconds for the reader to end: at end of file, which comes once every
        process holding the pipe is gone, or after `stop()`. Whether it ended."""
        self._thread.join(timeout)
        return not self._thread.is_alive()

    def stop(self, timeout: float = READER_STOP_SECONDS) -> bool:
        """End the reader now, whether or not the pipe is at end of file, and wait up to `timeout`
        seconds for it. Whether it ended. Idempotent."""
        self._stopped = True
        self._close_wake()
        return self.wait_closed(timeout)


class Cancellation(Protocol):
    """What a start publishes as soon as the supervisor runs, before the provider has started: the way to end it."""

    def signal_kill(self) -> None:
        """Send the supervisor's group SIGKILL now, without waiting, and nothing once the supervisor is reaped."""
        ...

    def kill(self, timeout: float | None = None) -> int:
        """Kill the group now, within `timeout` seconds in all when it is given. Bounded; raises
        subprocess.TimeoutExpired when the supervisor outlives its own KILL, or the budget."""
        ...


class ProviderProcess:
    """A provider started under the job supervisor, with pipes on its standard input, output and error.
    `pid` is the supervisor's.

    `stdin` and `stdout` are unbuffered and belong to the caller, who speaks the protocol over them. Closing
    `stdin` is the provider's cue to exit (FR-022). Standard error goes to `stderr`, a `StderrRing` of
    `providers.stderr_ring_bytes`; its `tail()` is the failure tail of `providers.stderr_tail_bytes`."""

    stdin: IO[bytes]
    stdout: IO[bytes]
    stderr: StderrRing

    def __init__(  # noqa: PLR0913 - the host's own inputs to one provider, each keyword-only
        self,
        command: Sequence[str],
        *,
        project_root: Path,
        host_variables: Mapping[str, str] | None = None,
        env_passthrough: Iterable[str] = (),
        grace_seconds: float = DEFAULT_GRACE_SECONDS,
        stderr_sizes: tuple[int, int] | None = None,
        on_spawn: Callable[[Cancellation], None] | None = None,
    ) -> None:
        """`env_passthrough` is `providers.env_passthrough` of the settings. `stderr_sizes` is the resolved
        `providers.stderr_ring_bytes` and `providers.stderr_tail_bytes`, in that order (`stderr_sizes` of
        `config.provider_limits` reads them from the resolved limits); the registry's defaults when None. Raises ValueError when the tail is not positive or does not fit the ring, and what
        `SupervisedProcess` raises: what `subprocess.Popen` raises when the command cannot be executed, for
        example FileNotFoundError or PermissionError, and TimeoutError when the supervisor reports nothing in time.
        `on_spawn` is given the way to kill the group as soon as the supervisor runs, before it reports that the
        provider started, so a host that closes meanwhile can end it."""
        ring_bytes, tail_bytes = stderr_sizes or (STDERR_RING_BYTES, STDERR_TAIL_BYTES)
        _check_sizes(ring_bytes, tail_bytes)
        environment = provider_environment(host_variables or {}, env_passthrough)
        # STUB(bhn-iqe2): none; the swap onto SupervisedProcess's pipes mode is made here.
        self._process = SupervisedProcess(
            command,
            cwd=project_root,
            env=ExactEnvironment(environment),
            output=None,
            grace_seconds=grace_seconds,
            on_spawn=on_spawn,
        )
        stdin, stdout, stderr = self._process.stdin, self._process.stdout, self._process.stderr
        assert stdin is not None and stdout is not None and stderr is not None  # pipes mode
        self.stdin, self.stdout = stdin, stdout
        try:
            self.stderr = StderrRing(stderr, ring_bytes, tail_bytes)
        except BaseException:
            self._process.terminate()
            for pipe in (stdin, stdout, stderr):
                pipe.close()
            raise

    @property
    def pid(self) -> int:
        return self._process.pid

    @property
    def identity(self) -> ProcessIdentity:
        """The supervisor's pid and start identity, which the row of a provider-backed job records."""
        return self._process.identity

    def wait(self, timeout: float) -> int:
        """Wait up to `timeout` seconds for the provider to end. Returns its status (a negative status is the
        signal that ended it). Raises subprocess.TimeoutExpired when it has not ended by then."""
        return self._process.wait(timeout)

    def command_exited(self, timeout: float = 0.0) -> bool:
        """Whether the provider itself has ended, waiting up to `timeout` seconds for it. Unlike `wait()` this is
        true as soon as the provider is gone, while the supervisor is still ending its helpers."""
        return self._process.command_exited(timeout)

    def terminate(self) -> int:
        """Stop the provider: TERM to its group, KILL after the grace period, by the supervisor's rules, and
        reap the supervisor within a bound. Returns the provider's status. Raises subprocess.TimeoutExpired when
        the supervisor outlives its own KILL. Idempotent."""
        return self._process.terminate()

    def kill(self, timeout: float | None = None) -> int:
        """Stop the provider now, for a protocol deadline that ran out: the supervisor kills the group at once, with
        no TERM and no grace, and this reaps it within a bound, `timeout` seconds in all when it is given. Returns
        the provider's status (-SIGKILL). Raises subprocess.TimeoutExpired when the supervisor outlives its own KILL,
        or the budget. Idempotent."""
        return self._process.kill(timeout)

    def ended_on_its_own(self) -> bool:
        """Whether the provider ended before the supervisor signalled its group, whatever the host asked for
        meanwhile: after a `kill()`, whether the kill found the provider gone already."""
        return self._process.ended_on_its_own()

    def close(self) -> None:
        """`terminate()`, then close the caller's pipes and stop the stderr reader. The reader is stopped, not
        waited on for the pipe's end of file (FR-024), whatever `terminate()` did."""
        try:
            self.terminate()
        finally:
            for pipe in (self.stdin, self.stdout):
                with suppress(OSError):  # the provider is gone
                    pipe.close()
            self.stderr.stop()

    def __enter__(self) -> ProviderProcess:
        return self

    def __exit__(
        self, kind: type[BaseException] | None, error: BaseException | None, traceback: TracebackType | None
    ) -> None:
        self.close()
