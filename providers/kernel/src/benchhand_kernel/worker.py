# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""One kernel worker (spec 016, FR-011, FR-018, FR-066, FR-068; research R8).

``python -I -m benchhand_kernel.worker REQUESTS REPLIES`` runs in the group the guard leads, and takes parts from the
pool one frame at a time. It imports no kernel itself: the pool names the work function, ``module:function``, and
the worker imports it once at ``init``, after it puts the pool's ``sys_path`` entries first.

For each part the worker:

1. makes the part's scratch folder its working directory, so a relative path a model writes lands there;
2. points descriptors 1 and 2 at a pipe of its own and drains it, flushing Python's streams and C stdio before it
   gives them back, so a part's buffered output stays the part's; it keeps at most ``KEEP_BYTES`` per part with each
   line cut at ``LINE_BYTES``, both counted in the UTF-8 of the text returned and cut on a character boundary, so a
   model's output never reaches the pool's pipes and never grows without bound. The drain thread owns the pipe's
   read end; when it hasn't finished by ``DRAIN_JOIN_S``, because a helper still holds the pipe, the worker is
   discarded rather than reusing a descriptor the thread may still read;
3. calls ``work(request)``, which returns a JSON value or raises. The error it reports is the exception's type, its
   message and the innermost frame, ``file:line in function``, the same whichever worker ran the part;
4. resets itself before it takes another part: its working directory, the SDK's report state
   (``benchhand_sdk.report.reset()``, when a model loaded that module), descriptors 1 and 2 and ``sys.stdout`` and
   ``sys.stderr``, which get back the streams the worker started with. A stream a part closed, or a
   ``sys.__stdout__`` or ``sys.__stderr__`` it replaced, fails the reset. A reset that fails is reported, and the
   pool discards the worker.

This contains ordinary mistakes and is not a sandbox (ADR-0026)."""

from __future__ import annotations

import ctypes
import importlib
import json
import os
import sys
import threading
import time
import traceback
from collections.abc import Callable
from pathlib import Path
from typing import Any, TextIO

from benchhand_kernel.frames import FrameError, read_frame, write_frame

KEEP_BYTES = 64 * 1024
"""The most output kept for one part: 64 KiB."""
LINE_BYTES = 4096
"""The longest line kept: 4 KiB; the rest of a longer line is dropped."""
DRAIN_JOIN_S = 1.0
"""How long a part's end waits for its output to drain: a helper that still holds the pipe can't hold the worker."""
REPORT_MODULE = "benchhand_sdk.report"
MAX_VALUE_BYTES = 1 << 19
"""The most one part's returned value may serialise to: half a frame, so the reply always fits."""
MAX_MESSAGE_CHARS = 4000


Streams = tuple[TextIO | None, TextIO | None]
"""``sys.stdout`` and ``sys.stderr`` as the worker started."""
DRAIN_STUCK = "output drain: a helper still holds the part's output pipe"


def fit(text: str, limit: int) -> tuple[str, int]:
    """``text`` cut to at most ``limit`` bytes of UTF-8 on a character boundary, and its size in those bytes."""
    data = text.encode("utf-8")
    if len(data) <= limit:
        return text, len(data)
    cut = data[:limit].decode("utf-8", "ignore")
    return cut, len(cut.encode("utf-8"))


class Lines:
    """The bounded text of one part's output: whole lines, each cut at ``LINE_BYTES``, up to ``KEEP_BYTES``. Both
    count the UTF-8 of the decoded text, so an invalid byte, which decodes to a three-byte replacement character,
    counts as three."""

    def __init__(self) -> None:
        self._kept: list[str] = []
        self._size = 0
        self._pending = b""
        self._dropping = False

    def feed(self, chunk: bytes) -> None:
        *lines, self._pending = (self._pending + chunk).split(b"\n")
        for line in lines:
            self._keep(line)
        if len(self._pending) > LINE_BYTES:
            self._keep(self._pending)
            self._pending, self._dropping = b"", True

    def _keep(self, line: bytes) -> None:
        if self._dropping:
            self._dropping = False
            return
        text, size = fit(line.decode("utf-8", "replace"), LINE_BYTES)
        if self._size + size + 1 <= KEEP_BYTES:
            self._kept.append(text)
            self._size += size + 1

    def text(self) -> str:
        if self._pending and not self._dropping:
            self._keep(self._pending)
        self._pending = b""
        return "".join(each + "\n" for each in self._kept)


class Capture:
    """Descriptors 1 and 2 of this process, pointed at one pipe a thread drains, for the length of one part. The
    thread owns the pipe's read end and closes it when the pipe ends."""

    def __init__(self, saved: tuple[int, int]) -> None:
        self._saved = saved
        self._lines = Lines()
        self._lock = threading.Lock()
        self._stopped = False
        self._read, write = os.pipe()
        os.dup2(write, 1)
        os.dup2(write, 2)
        os.close(write)
        self._thread = threading.Thread(target=self._drain, daemon=True)
        self._thread.start()

    def _drain(self) -> None:
        try:
            while chunk := os.read(self._read, 65536):
                with self._lock:
                    if not self._stopped:
                        self._lines.feed(chunk)
        except OSError:
            pass
        finally:
            os.close(self._read)

    def stop(self) -> tuple[str, bool]:
        """Flush, give descriptors 1 and 2 back, and return what the part wrote and whether the drain finished. A
        helper that still holds the pipe keeps the drain open: its later output is dropped, and the worker that
        started it is not reused."""
        for stream in (sys.stdout, sys.stderr):
            try:
                stream.flush()
            except (OSError, ValueError, AttributeError):
                pass
        restore_descriptors(self._saved)
        self._thread.join(DRAIN_JOIN_S)
        with self._lock:
            self._stopped = True
            return self._lines.text(), not self._thread.is_alive()


def _libc() -> Any:
    """The C library this process runs on, or None when ctypes can't load it."""
    try:
        return ctypes.CDLL(None)
    except (OSError, TypeError):  # TypeError: a platform where no handle names the process itself
        return None


_LIBC = _libc()


def flush_native() -> None:
    """Flush every C stdio stream of the process, ``fflush(NULL)``. A kernel or an extension that prints through C
    stdio buffers it when descriptor 1 is a pipe, and the buffer would reach whatever descriptor 1 is when it next
    flushes: the next part's capture, or the worker's own stream."""
    flush = getattr(_LIBC, "fflush", None)
    if flush is not None:
        flush(None)


def restore_descriptors(saved: tuple[int, int]) -> None:
    """Give descriptors 1 and 2 back to ``saved``, after flushing C stdio, so what a part wrote through it stays
    with the part."""
    flush_native()
    os.dup2(saved[0], 1)
    os.dup2(saved[1], 2)


def describe(error: BaseException) -> dict[str, str]:
    """The error as the pool reports it: its type, its message and its innermost frame as ``file:line in function``
    with the file's name alone, so no home path is in it."""
    frames = traceback.extract_tb(error.__traceback__)
    where = f"{Path(frames[-1].filename).name}:{frames[-1].lineno} in {frames[-1].name}" if frames else ""
    return {"type": type(error).__name__, "message": str(error)[:MAX_MESSAGE_CHARS], "where": where}


def _reset_report() -> None:
    module = sys.modules.get(REPORT_MODULE)
    if module is None:
        return
    reset = getattr(module, "reset", None)
    if not callable(reset):
        raise TypeError(f"{REPORT_MODULE} has no reset()")
    reset()


def _reset_streams(saved: tuple[int, int], streams: Streams) -> None:
    restore_descriptors(saved)
    stdout, stderr = streams
    if stdout is None or stderr is None:
        raise RuntimeError("the standard streams are gone")
    if sys.__stdout__ is not stdout or sys.__stderr__ is not stderr:
        raise RuntimeError("sys.__stdout__ or sys.__stderr__ isn't the stream the worker started with")
    if stdout.closed or stderr.closed:
        raise RuntimeError("a part closed sys.stdout or sys.stderr")
    sys.stdout, sys.stderr = stdout, stderr
    if (os.fstat(1).st_ino, os.fstat(2).st_ino) != (os.fstat(saved[0]).st_ino, os.fstat(saved[1]).st_ino):
        raise RuntimeError("descriptors 1 and 2 are not the worker's own")


def _reset_directory(baseline: str) -> None:
    os.chdir(baseline)
    if os.getcwd() != baseline:
        raise RuntimeError(f"the working directory is {os.getcwd()}, not {baseline}")


def reset(baseline: str, saved: tuple[int, int], streams: Streams) -> str | None:
    """Restore what a part may have changed, or say which step failed. The worker takes no further part after a
    failure."""
    steps: tuple[tuple[str, Callable[[], None]], ...] = (
        ("working directory", lambda: _reset_directory(baseline)),
        ("report state", _reset_report),
        ("standard streams", lambda: _reset_streams(saved, streams)),
    )
    for name, step in steps:
        try:
            step()
        except Exception as error:  # noqa: BLE001 - any failed step discards the worker
            return f"{name}: {type(error).__name__}: {error}"
    return None


def _serialisable(value: Any) -> None:
    size = len(json.dumps(value, separators=(",", ":")).encode("utf-8"))
    if size > MAX_VALUE_BYTES:
        raise ValueError(f"the part's result is {size:,} bytes, over the {MAX_VALUE_BYTES:,}-byte bound")


def run_part(
    work: Callable[[dict[str, Any]], Any], request: dict[str, Any], scratch: str, saved: tuple[int, int]
) -> tuple[dict[str, Any], bool]:
    """The reply fields of one part, ``ok``, its JSON ``value`` or its ``error``, and the part's ``output``, and
    whether its output drain finished."""
    capture = Capture(saved)
    value: Any = None
    error: dict[str, str] | None = None
    try:
        os.chdir(scratch)
        value = work(request)
        _serialisable(value)
    except Exception as raised:  # noqa: BLE001 - a failing part fails alone, whatever it raised
        value, error = None, describe(raised)
    output, drained = capture.stop()
    return {"ok": error is None, "value": value, "error": error, "output": output}, drained


def _work_function(name: str) -> Callable[[dict[str, Any]], Any]:
    module, _, function = name.partition(":")
    found = getattr(importlib.import_module(module), function)
    if not callable(found):
        raise TypeError(f"{name} isn't callable")
    return found


def serve(requests: int, replies: int) -> int:
    """Take frames from ``requests`` until the pool says ``quit`` or closes the pipe."""
    init = read_frame(requests)
    if init is None or init.get("op") != "init":
        return 1
    sys.path[:0] = [str(each) for each in init["sys_path"]]
    baseline = os.getcwd()
    saved = (os.dup(1), os.dup(2))
    streams: Streams = (sys.stdout, sys.stderr)
    try:
        work = _work_function(init["work"])
    except Exception as raised:  # noqa: BLE001 - the pool reports why no part can run here
        write_frame(replies, {"op": "failed", "error": describe(raised)})
        return 1
    write_frame(replies, {"op": "ready", "pid": os.getpid()})
    while (message := read_frame(requests)) is not None and message.get("op") == "part":
        started = time.monotonic()
        done, drained = run_part(work, message["request"], message["scratch"], saved)
        failed = reset(baseline, saved, streams) if drained else DRAIN_STUCK
        reply = {"op": "done", "pn": message["pn"], "seconds": time.monotonic() - started, "reset": failed}
        write_frame(replies, reply | done)
    return 0


def main(argv: list[str]) -> int:
    try:
        return serve(int(argv[0]), int(argv[1]))
    except (FrameError, ValueError, BrokenPipeError):
        return 1


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
