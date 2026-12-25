# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""Running one build tool, bounded and cancellable (spec 010, FR-035, FR-073, FR-075; security review S6).

A tool runs as an argument list under spec 004's supervisor, in its own group, with the server's environment as it
stands (FR-076; ADR-0026), or with a whole environment its caller gives. Its output is read on threads of their own and kept as the last bytes only. A time limit
or a cancel kills the group first, and only then waits, for a bounded time, for the output readers to drain what the
tool wrote: a tool that floods its output or a callback that blocks can't hold the end of a build for long.
"""

from __future__ import annotations

import os
import re
import selectors
import subprocess
import threading
import time
from collections.abc import Callable, Mapping, Sequence
from contextlib import suppress
from dataclasses import dataclass
from pathlib import Path
from typing import IO

from benchhand_core.jobs.process import SupervisedProcess

POLL_SECONDS = 0.05
READ_BYTES = 65536
READER_JOIN_SECONDS = 5.0
"""How long a kill waits for the end of each output stream: the group is gone, so the pipes end at once."""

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
        self._limit = max(0, limit)
        self._data = b""
        self._lock = threading.Lock()

    def add(self, chunk: bytes) -> None:
        with self._lock:
            data = self._data + chunk
            self._data = data[max(0, len(data) - self._limit) :]

    def value(self) -> bytes:
        with self._lock:
            return self._data


_LINE_END = re.compile(rb"[\r\n]")


class _Lines:
    """The lines of one stream as written, split on ``\\n`` and on ``\\r``, so a tool's CRLF line ends and its carriage-
    return redraws never leave a CR in a line: whitespace kept, the last one without its newline too. A CRLF gives an
    empty line between, which a caller skips. A line longer than ``READ_BYTES`` keeps its start."""

    def __init__(self) -> None:
        self._pending = b""

    def feed(self, chunk: bytes) -> list[bytes]:
        """The lines that ``chunk`` ends."""
        *whole, last = _LINE_END.split(chunk)
        done = []
        for part in whole:
            done.append((self._pending + part)[:READ_BYTES])
            self._pending = b""
        self._pending = (self._pending + last)[:READ_BYTES]
        return done

    def rest(self) -> list[bytes]:
        """The line the stream ended in the middle of, if any."""
        return [self._pending] if self._pending else []


def _report(lines: list[bytes], progress: ProgressCallback | None) -> None:
    if progress is not None:
        for line in lines:
            if line:
                progress(line.decode("utf-8", "replace"))


def _read(stream: IO[bytes], tail: _Tail, progress: ProgressCallback | None) -> None:
    """Drain ``stream`` until it ends: each chunk goes to the tail, and each line, the last one too, to
    ``progress``."""
    lines = _Lines()
    try:
        while chunk := stream.read(READ_BYTES):
            tail.add(chunk)
            _report(lines.feed(chunk), progress)
    except (OSError, ValueError):
        return  # the pipe was closed under the reader, as a kill does
    _report(lines.rest(), progress)


def _streams(process: SupervisedProcess) -> list[IO[bytes]]:
    return [stream for stream in (process.stdout, process.stderr) if stream is not None]


def _start_readers(
    process: SupervisedProcess,
    tail: _Tail,
    progress: ProgressCallback | None,
    readers: dict[int, threading.Thread],
) -> None:
    """Start a reader for each of the tool's streams, adding each to ``readers`` by its stream's ``id`` as it starts,
    so a start that fails leaves the ones already running for the caller to join."""
    for stream in _streams(process):
        reader = threading.Thread(
            target=_read, args=(stream, tail, progress), daemon=True, name="build-output"
        )
        try:
            reader.start()
        except RuntimeError as error:  # "can't start new thread"
            raise OSError(f"can't start a reader of the tool's output: {error}") from None
        readers[id(stream)] = reader


def _await(process: SupervisedProcess, bounds: Bounds) -> int:
    """The tool's exit status, or ``ToolStopped`` once the group is killed because a bound passed. The output it
    carries is empty: the caller reads it once the readers are done."""
    while True:
        try:
            return process.wait(POLL_SECONDS)
        except subprocess.TimeoutExpired:
            reason = bounds.stop_reason()
            if reason is None:
                continue
        process.kill()
        raise ToolStopped(reason, b"")


def _drain_to_end(stream: IO[bytes], tail: _Tail) -> None:
    """Read ``stream`` into ``tail`` on this thread until it ends, for at most ``READER_JOIN_SECONDS``: for a stream
    whose reader never started."""
    due = time.monotonic() + READER_JOIN_SECONDS
    # Unlike select.select, a selector has no limit on the descriptor's number.
    with suppress(OSError, ValueError), selectors.DefaultSelector() as selector:  # closed already
        descriptor = stream.fileno()
        selector.register(descriptor, selectors.EVENT_READ)
        while (left := due - time.monotonic()) > 0 and selector.select(left):
            if not (chunk := os.read(descriptor, READ_BYTES)):
                return
            tail.add(chunk)


def _end(process: SupervisedProcess, readers: dict[int, threading.Thread], tail: _Tail) -> None:
    """End the tool's group, which is a no-op once it has ended, and wait a bounded time for the end of its output.
    The end of a stream is the end of every process of the group that holds it: until then a killed process may still
    finish a write to the build's folder. So a stream with no reader, whose start failed, is read to its end here."""
    process.kill()
    for stream in _streams(process):
        reader = readers.get(id(stream))
        if reader is None:
            _drain_to_end(stream, tail)
        else:
            reader.join(READER_JOIN_SECONDS)


def run_tool(  # noqa: PLR0913 - one tool's inputs, each keyword-only
    command: Sequence[str],
    *,
    cwd: Path,
    bounds: Bounds,
    tail_bytes: int,
    progress: ProgressCallback | None = None,
    held_fds: Sequence[int] = (),
    env: Mapping[str, str] | None = None,
    inherit: bool = True,
) -> tuple[int, bytes]:
    """Run ``command``, an argument list, to its end: its exit status and the last ``tail_bytes`` bytes of its
    output. ``env`` sets variables over the inherited environment, or with ``inherit=False`` is the tool's whole
    environment, so nothing of the server's reaches it unless ``env`` names it. ``held_fds`` stay open in the
    supervisor until the tool's group is gone (``SupervisedProcess``).
    Raises ``ToolStopped`` after killing its group when ``bounds`` pass first, with the output the readers drained
    after the kill, and ``OSError`` when it can't be started."""
    if (reason := bounds.stop_reason()) is not None:
        raise ToolStopped(reason, b"")
    process = SupervisedProcess(
        command,
        cwd=cwd,
        env={**(os.environ if inherit else {}), **(env or {})},
        output=None,
        held_fds=held_fds,
    )
    tail = _Tail(tail_bytes)
    readers: dict[int, threading.Thread] = {}
    try:
        _start_readers(process, tail, progress, readers)
        code = _await(process, bounds)
    except ToolStopped as stopped:
        _end(process, readers, tail)
        raise ToolStopped(stopped.reason, tail.value()) from None
    finally:
        _end(process, readers, tail)  # the group of any other way out
    return code, tail.value()
