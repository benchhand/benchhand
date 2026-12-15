# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""Running one build tool, bounded and cancellable (spec 010, FR-035, FR-073, FR-075; security review S6).

A tool runs as an argument list under spec 004's supervisor, in its own group, with the server's environment as it
stands (FR-076; ADR-0026). Its output is read on threads of their own and kept as the last bytes only. A time limit
or a cancel kills the group: the kill waits on no output reader and on no progress callback, so a tool that floods
its output or a callback that blocks can't hold the end of a build.
"""

from __future__ import annotations

import os
import subprocess
import threading
import time
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import IO

from benchhand_core.jobs.process import SupervisedProcess

POLL_SECONDS = 0.05
READ_BYTES = 65536
READER_JOIN_SECONDS = 5.0
"""How long a kill waits for an output reader: the group is gone, so the pipes end at once."""

ProgressCallback = Callable[[str], None]


class ToolStopped(Exception):
    """The tool's group was killed because the build's time limit passed or its caller cancelled it."""

    def __init__(self, reason: str, output: bytes) -> None:
        super().__init__(reason)
        self.reason = reason
        self.output = output


@dataclass(frozen=True)
class Bounds:
    """When a tool must be over, on the monotonic clock, and the flag that cancels it."""

    due: float
    cancel: threading.Event

    def stop_reason(self) -> str | None:
        if self.cancel.is_set():
            return "the build was cancelled"
        if time.monotonic() >= self.due:
            return "the build passed its time limit"
        return None


class _Tail:
    """The last ``limit`` bytes a tool wrote, whichever of its streams wrote them."""

    def __init__(self, limit: int) -> None:
        self._limit = limit
        self._data = b""
        self._lock = threading.Lock()

    def add(self, chunk: bytes) -> None:
        with self._lock:
            self._data = (self._data + chunk)[-self._limit :]

    def value(self) -> bytes:
        with self._lock:
            return self._data


def _read(stream: IO[bytes], tail: _Tail, progress: ProgressCallback | None) -> None:
    """Drain ``stream`` until it ends: each chunk goes to the tail, and each whole line to ``progress``."""
    pending = b""
    try:
        while chunk := stream.read(READ_BYTES):
            tail.add(chunk)
            lines = (pending + chunk).split(b"\n")
            pending = lines[-1][-READ_BYTES:]
            if progress is not None:
                for line in lines[:-1]:
                    if line.strip():
                        progress(line.decode("utf-8", "replace").strip())
    except (OSError, ValueError):
        return  # the pipe was closed under the reader, as a kill does


def _start_readers(
    process: SupervisedProcess, tail: _Tail, progress: ProgressCallback | None
) -> list[threading.Thread]:
    streams = [stream for stream in (process.stdout, process.stderr) if stream is not None]
    threads = [
        threading.Thread(target=_read, args=(stream, tail, progress), daemon=True, name="build-output")
        for stream in streams
    ]
    for thread in threads:
        thread.start()
    return threads


def _await(process: SupervisedProcess, bounds: Bounds, tail: _Tail) -> int:
    """The tool's exit status, or ``ToolStopped`` once the group is killed because a bound passed."""
    while True:
        try:
            return process.wait(POLL_SECONDS)
        except subprocess.TimeoutExpired:
            reason = bounds.stop_reason()
            if reason is None:
                continue
        process.kill()
        raise ToolStopped(reason, tail.value())


def run_tool(  # noqa: PLR0913 - one tool's inputs, each keyword-only
    command: Sequence[str],
    *,
    cwd: Path,
    bounds: Bounds,
    tail_bytes: int,
    progress: ProgressCallback | None = None,
) -> tuple[int, bytes]:
    """Run ``command``, an argument list, to its end: its exit status and the last ``tail_bytes`` bytes of its
    output. Raises ``ToolStopped`` after killing its group when ``bounds`` pass first, and ``OSError`` when it can't
    be started."""
    if (reason := bounds.stop_reason()) is not None:
        raise ToolStopped(reason, b"")
    process = SupervisedProcess(command, cwd=cwd, env=dict(os.environ), output=None)
    tail = _Tail(tail_bytes)
    readers = _start_readers(process, tail, progress)
    try:
        code = _await(process, bounds, tail)
    finally:
        process.kill()  # a no-op once the tool has ended; ends the group on any other way out
        for reader in readers:
            reader.join(READER_JOIN_SECONDS)
    return code, tail.value()
