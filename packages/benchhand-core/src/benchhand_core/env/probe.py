# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""One named local probe of a doctor check, run under a time limit and an output cap (spec 009, FR-066;
security S6; CWE-400, CWE-426).

A probe is a program looked up on the absolute entries of ``PATH`` and run with fixed arguments, no input but
the bytes its caller gives up front, a minimal environment and a session of its own. It ends within its time
limit, and its stdout and stderr are read as they fill, up to one output cap they share; past either limit, its
whole process group is killed. Only stdout reaches the result, and the runner never interprets it: the check
does. Stderr is counted and dropped."""

from __future__ import annotations

import contextlib
import os
import selectors
import shutil
import signal
import subprocess
import tempfile
import threading
import time
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from enum import Enum

from benchhand_core.env.limits import PROBE_MAX_OUTPUT_BYTES, PROBE_TIMEOUT_S

__all__ = [
    "DEFAULT_PROBE_LIMITS",
    "PROBE_MAX_OUTPUT_BYTES",
    "PROBE_TIMEOUT_S",
    "Probe",
    "ProbeLimits",
    "ProbeOutcome",
    "ProbeResult",
    "probe_environment",
    "resolve_program",
    "run_probe",
]

_READ_CHUNK = 8192
_REAP_S = 1.0
"""How long the runner waits for a killed probe and its reader to end."""
_ENVIRONMENT_NAMES = ("HOME",)
"""The only names a probe's environment copies, beside ``PATH``: no secret and no tool configuration."""


@dataclass(frozen=True)
class ProbeLimits:
    """A probe's time limit and output cap (FR-066). ``max_stdout_entries``, when set, also ends the probe once
    its stdout holds that many NUL-terminated entries, however short they are."""

    timeout_s: float
    max_output_bytes: int
    max_stdout_entries: int | None = None

    def __post_init__(self) -> None:
        if not self.timeout_s > 0 or self.max_output_bytes < 1:
            raise ValueError("a probe limit must be positive")
        if self.max_stdout_entries is not None and self.max_stdout_entries < 1:
            raise ValueError("a probe limit must be positive")

    def within(self, budget: ProbeLimits) -> ProbeLimits:
        """These limits, lowered to ``budget`` where it is smaller: a check keeps a smaller limit it declares."""
        return ProbeLimits(
            timeout_s=min(self.timeout_s, budget.timeout_s),
            max_output_bytes=min(self.max_output_bytes, budget.max_output_bytes),
            max_stdout_entries=_stricter(self.max_stdout_entries, budget.max_stdout_entries),
        )


def _stricter(first: int | None, second: int | None) -> int | None:
    """The smaller of two entry limits where both are set, else the one that is."""
    if first is None or second is None:
        return first if second is None else second
    return min(first, second)


DEFAULT_PROBE_LIMITS = ProbeLimits(timeout_s=PROBE_TIMEOUT_S, max_output_bytes=PROBE_MAX_OUTPUT_BYTES)


@dataclass(frozen=True)
class Probe:
    """The one named local probe a check declares: its program, its fixed arguments and, optionally, limits of
    its own below the doctor's budget."""

    program: str
    args: tuple[str, ...] = ()
    limits: ProbeLimits | None = None

    def limits_within(self, budget: ProbeLimits) -> ProbeLimits:
        return budget if self.limits is None else self.limits.within(budget)


class ProbeOutcome(Enum):
    done = "done"
    """The probe ended within both limits."""
    timeout = "timeout"
    """The probe didn't end within its time limit."""
    output = "output"
    """The probe wrote more than its output cap, on stdout and stderr together, or its stdout reached its
    entry limit."""


@dataclass(frozen=True)
class ProbeResult:
    outcome: ProbeOutcome
    returncode: int | None = None
    output: bytes = b""
    """The probe's stdout; its stderr never leaves the runner."""


def search_path(environ: Mapping[str, str]) -> str:
    """The absolute entries of ``environ``'s ``PATH``: an empty or relative entry would search the working
    directory (CWE-426)."""
    entries = environ.get("PATH", "").split(os.pathsep)
    return os.pathsep.join(entry for entry in entries if os.path.isabs(entry))


def resolve_program(program: str, environ: Mapping[str, str]) -> str | None:
    """The absolute path of ``program`` on ``environ``'s absolute ``PATH`` entries, or ``None``."""
    return shutil.which(program, path=search_path(environ))


def probe_environment(environ: Mapping[str, str]) -> dict[str, str]:
    """A probe's minimal environment: the absolute ``PATH`` entries and the home folder, nothing else."""
    minimal = {name: environ[name] for name in _ENVIRONMENT_NAMES if name in environ}
    minimal["PATH"] = search_path(environ)
    return minimal


def _start(
    command: Sequence[str], environment: Mapping[str, str], stdin: bytes, cwd: str | None
) -> subprocess.Popen[bytes]:
    """Start ``command`` in ``cwd`` (this process's folder when None), in a session of its own. Its stdin is
    ``/dev/null``, or a temporary file that holds ``stdin`` when that is non-empty: the child reads it at its own
    pace, so no writer can block on a full pipe."""
    feed = tempfile.TemporaryFile() if stdin else None  # noqa: SIM115 - closed below, after the child's start
    try:
        if feed is not None:
            feed.write(stdin)
            feed.seek(0)
        return subprocess.Popen(  # noqa: S603 - a fixed, resolved argv, never a shell.
            list(command),
            stdin=subprocess.DEVNULL if feed is None else feed,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            env=dict(environment),
            cwd=cwd,
            start_new_session=True,
            close_fds=True,
        )
    finally:
        if feed is not None:
            feed.close()


def run_probe(
    command: Sequence[str],
    limits: ProbeLimits,
    environment: Mapping[str, str],
    *,
    stdin: bytes = b"",
    cwd: str | None = None,
) -> ProbeResult:
    """Run ``command`` in ``cwd`` (this process's folder when None) and give its outcome; ``stdin``, when given,
    is its whole input. ``OSError`` from starting it propagates; the doctor service turns it into the check's
    ``unknown`` with the errno name, and so does any failure of the output reader."""
    process = _start(command, environment, stdin, cwd)
    assert process.stdout is not None and process.stderr is not None
    deadline = time.monotonic() + limits.timeout_s
    output = _Output(max_entries=limits.max_stdout_entries)
    reader = threading.Thread(
        target=_read_guarded,
        args=(process.stdout.fileno(), process.stderr.fileno(), limits.max_output_bytes + 1, output),
        daemon=True,
    )
    try:
        reader.start()  # inside the try: a thread that can't start still ends the child
        reader.join(limits.timeout_s)
        if reader.is_alive():
            return ProbeResult(ProbeOutcome.timeout)
        if output.error is not None:
            raise output.error  # a read that failed is no output: the service reports the check unknown
        if not output.completed:
            raise RuntimeError("the probe's output reader stopped before it finished")  # SystemExit, say
        if output.total > limits.max_output_bytes or output.entries_full:
            return ProbeResult(ProbeOutcome.output)
        try:
            returncode = process.wait(max(0.0, deadline - time.monotonic()))
        except subprocess.TimeoutExpired:
            return ProbeResult(ProbeOutcome.timeout)
        return ProbeResult(ProbeOutcome.done, returncode, bytes(output.stdout))
    finally:
        _end(process, reader)


@dataclass
class _Output:
    """What the reader has read: the probe's stdout, and the bytes of both pipes together. ``entries`` counts
    the NUL bytes of stdout, and ``entries_full`` is set when they reach ``max_entries``."""

    stdout: bytearray = field(default_factory=bytearray)
    total: int = 0
    max_entries: int | None = None
    entries: int = 0
    entries_full: bool = False
    error: Exception | None = None
    """The exception that ended the reader, which ``run_probe`` raises to its caller."""
    completed: bool = False
    """Set as the reader's last statement: a reader that stopped without it didn't read to its end, so its output
    is partial, whatever stopped it, even an exception that isn't an ``Exception``."""


def _read_guarded(stdout: int, stderr: int, cap: int, into: _Output) -> None:
    """Run the reader and keep what stops it, so a failed read is never taken for the end of the output."""
    try:
        _read_capped(stdout, stderr, cap, into)
    except Exception as error:  # noqa: BLE001 - any failure of the reader, from select, read or decode.
        into.error = error
    else:
        into.completed = True


def _read_capped(stdout: int, stderr: int, cap: int, into: _Output) -> None:
    """Read both pipes as either fills, so a probe never blocks on one while the other is read, until both end or
    ``cap`` bytes between them or stdout reaches its entry limit, whichever comes first. Only stdout is kept."""
    with selectors.DefaultSelector() as selector:
        selector.register(stdout, selectors.EVENT_READ, into.stdout)
        selector.register(stderr, selectors.EVENT_READ, None)
        while selector.get_map() and into.total < cap and not into.entries_full:
            for key, _ in selector.select():
                if into.total >= cap or into.entries_full:
                    break
                chunk = os.read(key.fd, min(_READ_CHUNK, cap - into.total))
                if not chunk:
                    selector.unregister(key.fd)
                    continue
                into.total += len(chunk)
                if key.data is not None:
                    key.data.extend(chunk)
                    _count_entries(chunk, into)


def _count_entries(chunk: bytes, into: _Output) -> None:
    if into.max_entries is None:
        return
    into.entries += chunk.count(b"\0")
    into.entries_full = into.entries >= into.max_entries


def _end(process: subprocess.Popen[bytes], reader: threading.Thread) -> None:
    """Kill the probe's process group, so nothing it started outlives it, reap it, and close its pipes once the
    reader is done. POSIX keeps a group's id from reuse while any member lives, so the kill after the leader ended
    reaches only the probe's own descendants. The caller waits at most ``_REAP_S`` for the leader and the reader;
    a leader that hasn't ended by then (delayed in I/O after the kill) goes to a daemon thread that waits for it
    without a bound, so it never stays a zombie, and that thread closes the pipes. A reader still blocked (a
    process outside the group holds a pipe) keeps its pipes; it is a daemon thread."""
    try:
        os.killpg(process.pid, signal.SIGKILL)
    except (ProcessLookupError, PermissionError):
        if process.poll() is None:
            process.kill()
    try:
        process.wait(_REAP_S)
    except subprocess.TimeoutExpired:
        process.kill()
        with contextlib.suppress(
            RuntimeError
        ):  # no thread to start: the kill stands, and the call must return
            threading.Thread(target=_reap_late, args=(process, reader), daemon=True).start()
        return
    _close_when_read(process, reader)


def _reap_late(process: subprocess.Popen[bytes], reader: threading.Thread) -> None:
    """Reap a leader the caller stopped waiting for, then close the pipes as ``_end`` would have."""
    process.wait()
    _close_when_read(process, reader)


def _close_when_read(process: subprocess.Popen[bytes], reader: threading.Thread) -> None:
    if reader.ident is not None:  # a reader that never started has nothing to join
        reader.join(_REAP_S)
    if not reader.is_alive():
        for pipe in (process.stdout, process.stderr):
            if pipe is not None:
                pipe.close()
