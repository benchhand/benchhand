# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""One bounded run of gmsh or ccx (design-v8.7 §6 Static analysis: every run is bounded in time and output and
runs single-threaded, so that two runs give the same numbers).

``run_tool`` starts the program in its own session, under ``watchdog``, with an exact environment, no standard input
and its output in a pipe that it reads in chunks as it goes: a program that writes faster than that blocks on the
pipe, so nothing it writes reaches the disk and nothing past the bound is kept. It stops the program, and every
process it started, when:

- the run passes ``bounds.timeout_s``: ``ToolTimeout``, finding code ``fea.timeout``;
- the output passes ``bounds.max_output_bytes``: ``ToolOutputOverflow``, ``fea.solver_failed``;
- the caller's ``check`` raises, as a cancelled request does;
- the provider itself is gone: the watchdog, which is the session's leader and is given the provider's process id
  when it starts, kills the session, whether or not the program has ended by then.

A program that can't be started is ``ToolNotStarted``, ``fea.solver_failed``. The caller reads the exit code: a
non-zero one is the caller's to judge. Whatever the program started is ended before ``run_tool`` returns, and the
program is waited for no longer than ``REAP_S``.
"""

from __future__ import annotations

import contextlib
import os
import select
import signal
import subprocess
import sys
import time
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path

WATCHDOG = Path(__file__).with_name("watchdog.py")
TIMEOUT_CODE = "fea.timeout"
FAILED_CODE = "fea.solver_failed"

POLL_S = 0.02
"""How often a run is checked against its bounds, in seconds."""
REAP_S = 5.0
"""How long to wait for a killed program to be reaped, in seconds."""

PASSED_VARIABLES = ("PATH", "HOME", "LANG", "LC_ALL", "LC_CTYPE", "TMPDIR", "LD_LIBRARY_PATH")
"""The only variables of the provider's own environment that a tool gets: where programs and libraries are, where
home is and the locale. Nothing else is forwarded, so a credential that the host passes to the provider never
reaches a program found on ``PATH``."""
SINGLE_THREAD = {
    "OMP_NUM_THREADS": "1",
    "OMP_DYNAMIC": "FALSE",
    "OPENBLAS_NUM_THREADS": "1",
    "MKL_NUM_THREADS": "1",
    "NUMBER_OF_CPUS": "1",
    "CCX_NPROC_EQUATION_SOLVER": "1",
    "CCX_NPROC_RESULTS": "1",
}
"""What CalculiX and the math libraries under it read to decide how many threads to start."""


@dataclass(frozen=True)
class RunBounds:
    """What one run may use."""

    timeout_s: float
    max_output_bytes: int


VERSION_BOUNDS = RunBounds(timeout_s=10.0, max_output_bytes=64 * 1024)
"""A tool asked for its version: it prints a line."""


class ToolRunFailed(Exception):
    """A run that didn't finish. ``code`` is the finding code of the analysis it belongs to."""

    code = FAILED_CODE


class ToolTimeout(ToolRunFailed):
    """The run passed its time bound and was ended."""

    code = TIMEOUT_CODE


class ToolOutputOverflow(ToolRunFailed):
    """The run wrote more than its output bound and was ended."""


class ToolNotStarted(ToolRunFailed):
    """The program couldn't be started, such as a file that isn't executable."""


@dataclass(frozen=True)
class Finished:
    returncode: int
    output: bytes
    """What the program wrote to standard output and standard error, interleaved."""


def single_thread_environment(environ: Mapping[str, str]) -> dict[str, str]:
    """``environ`` with the thread counts fixed to one."""
    return {**environ, **SINGLE_THREAD}


def tool_environment(environ: Mapping[str, str]) -> dict[str, str]:
    """What a tool gets of ``environ``: ``PASSED_VARIABLES`` and nothing else, with the thread counts fixed to one.
    Nothing is added to the library path, for a tool of a FreeCAD install either: FreeCAD's bundled ``gmsh`` and
    ``ccx`` carry an RPATH of ``$ORIGIN/../lib`` (``@loader_path/../lib`` on macOS), so they load the libraries that
    ship beside them with no ``LD_LIBRARY_PATH`` or ``DYLD_*`` set, as measured on FreeCAD 1.1.4's Linux aarch64
    bundle. A library path given here would reach the Python watchdog too, which runs before the tool does."""
    passed = {name: environ[name] for name in PASSED_VARIABLES if name in environ}
    return single_thread_environment(passed)


def run_tool(
    argv: Sequence[str],
    *,
    cwd: Path,
    environ: Mapping[str, str],
    bounds: RunBounds,
    check: Callable[[], None] = lambda: None,
) -> Finished:
    """Run ``argv`` in ``cwd`` under ``bounds`` and give its exit code and output.

    ``check`` is called about every ``POLL_S`` seconds while the program runs; what it raises ends the run, after
    the program and everything it started are ended."""
    name = Path(argv[0]).name
    process = _start(argv, cwd, environ)
    try:
        output = _collect(process, name, bounds, check)
        return Finished(process.returncode, output)
    finally:
        _end_group(process)


def _start(argv: Sequence[str], cwd: Path, environ: Mapping[str, str]) -> subprocess.Popen[bytes]:
    program = argv[0]
    if not (os.path.isfile(program) and os.access(program, os.X_OK)):
        raise ToolNotStarted(f"{Path(program).name} couldn't be started: it isn't an executable file")
    try:
        return subprocess.Popen(  # noqa: S603 - the provider's own argv, never a shell line
            [sys.executable, "-I", "-S", str(WATCHDOG), str(os.getpid()), *argv],
            cwd=cwd,
            env=dict(environ),
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            start_new_session=True,
        )
    except OSError as error:
        raise ToolNotStarted(f"{Path(program).name} couldn't be started: {error.strerror}") from None


def _collect(
    process: subprocess.Popen[bytes], name: str, bounds: RunBounds, check: Callable[[], None]
) -> bytes:
    """The output of ``process`` until it ends, read as it comes. Raises when a bound is passed or ``check`` does."""
    assert process.stdout is not None
    descriptor = process.stdout.fileno()
    due = time.monotonic() + bounds.timeout_s
    body = bytearray()
    while True:
        check()
        if time.monotonic() >= due:
            raise ToolTimeout(f"{name} ran longer than {bounds.timeout_s:g} s")
        ended = process.poll() is not None
        at_end = _take(descriptor, body, POLL_S, bounds.max_output_bytes + 1)
        if len(body) > bounds.max_output_bytes:
            raise ToolOutputOverflow(f"{name} wrote more than {bounds.max_output_bytes} bytes of output")
        if at_end or ended:
            break
    try:
        process.wait(timeout=max(due - time.monotonic(), 0.0))
    except subprocess.TimeoutExpired:
        raise ToolTimeout(f"{name} ran longer than {bounds.timeout_s:g} s") from None
    return bytes(body)


def _take(descriptor: int, body: bytearray, wait: float, cap: int) -> bool:
    """Read into ``body`` what is there within ``wait`` seconds, up to ``cap`` bytes in all; True at the end of the
    stream."""
    while len(body) < cap:
        ready, _, _ = select.select([descriptor], [], [], wait)
        if not ready:
            return False
        chunk = os.read(descriptor, min(1 << 16, cap - len(body)))
        if not chunk:
            return True
        body += chunk
        wait = 0.0
    return False


def _end_group(process: subprocess.Popen[bytes]) -> None:
    """End everything the program started, and the program, if it is still there, and reap it."""
    with contextlib.suppress(ProcessLookupError, PermissionError):
        os.killpg(process.pid, signal.SIGKILL)
    with contextlib.suppress(subprocess.TimeoutExpired):
        process.wait(timeout=REAP_S)
    if process.stdout is not None:
        process.stdout.close()
