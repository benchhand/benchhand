# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""One bounded run of gmsh or ccx (design-v8.7 §6 Static analysis: every run is bounded in time and output and
runs single-threaded, so that two runs give the same numbers).

``run_tool`` starts the program in its own session, with an exact environment, no standard input and its output in
an unnamed file in the working folder. It stops the program, and every process it started, when:

- the run passes ``bounds.timeout_s``: ``ToolTimeout``, finding code ``fea.timeout``;
- the output passes ``bounds.max_output_bytes``: ``ToolOutputOverflow``, ``fea.solver_failed``;
- the caller's ``check`` raises, as a cancelled request does.

A program that can't be started is ``ToolNotStarted``, ``fea.solver_failed``. The caller reads the exit code: a
non-zero one is the caller's to judge. Whatever the program started is ended before ``run_tool`` returns.
"""

from __future__ import annotations

import contextlib
import os
import signal
import subprocess
import tempfile
import time
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import IO

TIMEOUT_CODE = "fea.timeout"
FAILED_CODE = "fea.solver_failed"

POLL_S = 0.02
"""How often a run is checked against its bounds, in seconds."""
REAP_S = 5.0
"""How long to wait for a killed program to be reaped, in seconds."""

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
    with tempfile.TemporaryFile(dir=cwd) as sink:
        process = _start(argv, cwd, environ, sink)
        try:
            code = _wait(process, sink, name, bounds, check)
            return Finished(code, _read(sink, name, bounds.max_output_bytes))
        finally:
            _end_group(process)


def _start(
    argv: Sequence[str], cwd: Path, environ: Mapping[str, str], sink: IO[bytes]
) -> subprocess.Popen[bytes]:
    try:
        return subprocess.Popen(  # noqa: S603 - the provider's own argv, never a shell line
            list(argv),
            cwd=cwd,
            env=dict(environ),
            stdin=subprocess.DEVNULL,
            stdout=sink,
            stderr=subprocess.STDOUT,
            start_new_session=True,
        )
    except OSError as error:
        raise ToolNotStarted(f"{Path(argv[0]).name} couldn't be started: {error.strerror}") from None


def _wait(
    process: subprocess.Popen[bytes], sink: IO[bytes], name: str, bounds: RunBounds, check: Callable[[], None]
) -> int:
    due = time.monotonic() + bounds.timeout_s
    while True:
        try:
            return process.wait(timeout=POLL_S)
        except subprocess.TimeoutExpired:
            pass
        check()
        if os.fstat(sink.fileno()).st_size > bounds.max_output_bytes:
            raise ToolOutputOverflow(f"{name} wrote more than {bounds.max_output_bytes} bytes of output")
        if time.monotonic() >= due:
            raise ToolTimeout(f"{name} ran longer than {bounds.timeout_s:g} s")


def _read(sink: IO[bytes], name: str, limit: int) -> bytes:
    """The output, which a run that ended by itself may have grown past ``limit`` in its last interval."""
    sink.seek(0)
    body = sink.read(limit + 1)
    if len(body) > limit:
        raise ToolOutputOverflow(f"{name} wrote more than {limit} bytes of output")
    return body


def _end_group(process: subprocess.Popen[bytes]) -> None:
    """End everything the program started, and the program, if it is still there, and reap it."""
    with contextlib.suppress(ProcessLookupError, PermissionError):
        os.killpg(process.pid, signal.SIGKILL)
    with contextlib.suppress(subprocess.TimeoutExpired):
        process.wait(timeout=REAP_S)
