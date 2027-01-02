# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""``benchhand mcp``'s shutdown (spec 014, FR-002, FR-006, SC-005; research R11; bead bhn-q4i2r).

Shutdown starts at instant ``T``, the first end signal: end of input, SIGTERM, SIGINT or SIGHUP. It is separate from
a client's cancel, which only drops one call's response (FR-020). At ``T`` the server fixes one exit deadline,
``T`` plus ``server.shutdown_grace_s`` plus the stop allowance (spec 004's TERM-to-KILL grace and the longer of its
stop margin and a build job's stop allowance, ``STOP_ALLOWANCE_S``), derived, not a setting. Then:

1. **At ``T``** intake stops: no call is admitted, and the job thread's queue closes, so a queued job operation never
   starts (its call gets the ``shutting-down`` refusal). Neither waits: not on a job service still opening, which
   may wait on the project lock, nor on a running operation. The job service stays open until cleanup.
2. **Until ``T`` plus the grace** the shutdown waits on the in-flight counter, which counts a call until its answer is
   written, and on each request the server read and hasn't answered, ``initialize`` and ``tools/list`` too, until its
   reply is written and flushed. So the exit never comes ahead of a reply the grace waits for (bead bhn-zajv8). It
   never joins a call's worker thread.
3. **At ``T`` plus the grace** one stderr line goes out per call still running, naming only its tool, and one per
   other request still unanswered, naming only its method, and cleanup
   starts: the job service's close (spec 004) and the provider hosts' close (spec 010), each on a thread of its own.
4. **When cleanup ends or the exit deadline passes**, whichever is first, the process exits 0 with ``os._exit``: the
   interpreter's join of its threads would otherwise wait on a blocked worker or the job thread.

A second signal moves the exit deadline to now. No stderr write, the lines above included, holds the exit: they are
written on a thread the exit doesn't wait for. A call still running at the exit has no audit entry (FR-006's named
gap). A job or provider that cleanup didn't reach is ended by its own supervisor once its owner is gone
(``benchhand_core.jobs.supervisor``; spec 010, FR-024); this module adds no supervisor.

An end signal is taken on the thread that reads the signal wakeup descriptor, not on the main thread: the kernel may
give a signal sent to the process to any thread, and Python runs its handler only on the main thread, which may sit
idle in its event loop with nothing to wake it. The C-level handler writes to the descriptor on whichever thread
took the signal, so a second signal counts however it was delivered. The handlers and the descriptor last for a
block (:meth:`Lifecycle.signal_handlers`), after which the process's own are back. The shutdown itself runs on its
own daemon thread."""

from __future__ import annotations

import contextlib
import queue
import signal
import socket
import sys
import threading
import time
from collections.abc import Callable, Iterator, Sequence
from enum import Enum
from itertools import count
from typing import Any, TextIO

from benchhand_core.jobs.process import DEFAULT_GRACE_SECONDS, STOP_MARGIN_SECONDS
from benchhand_core.kernel.build_stage import STOP_ALLOWANCE_S as BUILD_STOP_ALLOWANCE_S

__all__ = ["END_SIGNALS", "STOP_ALLOWANCE_S", "Lifecycle"]

STOP_ALLOWANCE_S = DEFAULT_GRACE_SECONDS + max(STOP_MARGIN_SECONDS, BUILD_STOP_ALLOWANCE_S)
"""The stop allowance: the longest one job's stop takes, spec 004's TERM-to-KILL grace plus the longer of its stop
margin, for a command, and a build's stop allowance, for a build job whose provider request ends only after the
provider's cancel grace and its group's kill (``benchhand_core.kernel.build_stage``)."""
END_SIGNALS = (signal.SIGTERM, signal.SIGINT, signal.SIGHUP)
SIGNAL_READ = 1
"""Bytes read from the wakeup descriptor at a time: one signal's, whose byte is its number."""
POLL_S = 0.05
"""How often the shutdown thread looks again at the in-flight count and at cleanup while it waits."""
THREAD_NAME = "benchhand-shutdown"
CALL_METHOD = "tools/call"
"""The method of a call, which the in-flight counter names by its tool instead."""


class _End(Enum):
    input = "end of input"
    signal = "signal"


class Lifecycle:
    """The server's shutdown state (data-model.md, ``shutting_down``, ``exit_deadline``, ``in_flight``) and the
    thread that runs it. ``cleanup`` are the named steps of step 3, each run on a thread of its own; ``exit`` ends the
    process, ``os._exit`` for ``benchhand mcp``. With no ``exit``, shutdown ends once cleanup did and the server
    returns, as an in-process server does. ``clock`` gives the monotonic instants the deadlines are counted in."""

    def __init__(
        self,
        grace_s: float | Callable[[], float],
        cleanup: Sequence[tuple[str, Callable[[], None]]],
        *,
        stop_intake: Callable[[], None] | None = None,
        exit: Callable[[int], None] | None = None,  # noqa: A002 - the name the process exit goes by
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self._grace_s = grace_s if callable(grace_s) else lambda: grace_s
        """The grace, read at the first end signal: a server's is its bound project's, once one bound."""
        self._clock = clock
        self._cleanup = tuple(cleanup)
        self._stop_intake = stop_intake
        self._exit = exit
        self._events: queue.SimpleQueue[_End] = queue.SimpleQueue()
        self._lock = threading.Lock()
        self._numbers = count()
        self._in_flight: dict[int, str] = {}
        self._unanswered: dict[int, str] = {}
        """The method of each request read and not yet answered on the wire, by its number."""
        self._stopped = False
        self.exit_deadline: float | None = None
        """The monotonic instant by which the process exits, fixed at the first end signal."""
        self._finished = threading.Event()
        self._thread = threading.Thread(target=self._run, name=THREAD_NAME, daemon=True)

    def start(self) -> None:
        """Start the shutdown thread, which waits for the first end signal."""
        self._thread.start()

    @contextlib.contextmanager
    def signal_handlers(self) -> Iterator[None]:
        """Make SIGTERM, SIGINT and SIGHUP end signals for the block. Only the main thread may enter it.

        Each signal writes its number to a socket, whichever thread the kernel gave it to, and a daemon thread turns
        each end signal's byte into an event. The Python handlers do nothing: they only replace the default
        disposition. On leaving, the process's own handlers and wakeup descriptor come back, and the thread, which
        ends at the socket's close, is joined."""
        reader, writer = socket.socketpair()
        relay = threading.Thread(
            target=self._relay, args=(reader,), name=f"{THREAD_NAME}-signals", daemon=True
        )
        previous: dict[signal.Signals, Any] = {}
        earlier_fd: int | None = None
        try:
            writer.setblocking(False)
            relay.start()
            earlier_fd = signal.set_wakeup_fd(writer.fileno(), warn_on_full_buffer=False)
            for each in END_SIGNALS:
                previous[each] = signal.signal(each, _taken)
            yield
        finally:
            for each, handler in previous.items():
                signal.signal(each, signal.SIG_DFL if handler is None else handler)
            if earlier_fd is not None:
                signal.set_wakeup_fd(earlier_fd)
            writer.close()
            if relay.is_alive():
                relay.join()
            reader.close()

    def _relay(self, reader: socket.socket) -> None:
        """Put an event for each end signal the wakeup descriptor reports, until the writing end closes. The
        descriptor reports every signal Python handles, so a byte that names another is dropped."""
        while data := reader.recv(SIGNAL_READ):
            if data[0] in END_SIGNALS:
                self._events.put(_End.signal)

    def end_of_input(self) -> None:
        """The client's input ended: an end signal, unless shutdown has started already."""
        self._events.put(_End.input)

    def admit(self, tool: str) -> int | None:
        """Count a call of ``tool`` in flight and give its number, or None once intake stopped."""
        with self._lock:
            if self._stopped:
                return None
            number = next(self._numbers)
            self._in_flight[number] = tool
            return number

    def stopping(self) -> bool:
        """Whether intake stopped: shutdown began, so a call that waits, as a ``jobs.status`` with ``wait_s``
        does, answers now rather than hold the exit back (``job_wait``)."""
        with self._lock:
            return self._stopped

    def done(self, number: int) -> None:
        """Call ``number`` is over: its answer was written, or it ended with none."""
        with self._lock:
            self._in_flight.pop(number, None)

    def answering(self, method: str) -> Callable[[], None]:
        """Count a request of ``method`` the server read as unanswered until the hook this gives runs: once its reply
        is written and flushed, or it ended with none. It counts whether or not intake stopped, so the shutdown waits
        for its reply through the grace as for a call's."""
        with self._lock:
            number = next(self._numbers)
            self._unanswered[number] = method

        def answered() -> None:
            with self._lock:
                self._unanswered.pop(number, None)

        return answered

    @property
    def in_flight(self) -> tuple[str, ...]:
        """The tool of each call admitted and not yet over, in the order they were admitted."""
        with self._lock:
            return tuple(self._in_flight.values())

    def wait(self) -> None:
        """Wait until shutdown ends: with ``exit``, the process ends first, so this never returns."""
        while not self._finished.wait(POLL_S):
            pass

    def seconds_left(self) -> float | None:
        """The seconds until the exit deadline, at least 0; None before the first end signal fixed it."""
        deadline = self.exit_deadline
        return None if deadline is None else max(deadline - self._clock(), 0.0)

    def _run(self) -> None:
        self._events.get()  # the first end signal, of either kind, is T
        began = self._clock()
        grace_s = self._grace_s()
        self.exit_deadline = began + grace_s + STOP_ALLOWANCE_S
        with self._lock:
            self._stopped = True
        if self._stop_intake is not None:
            self._guarded("intake", self._stop_intake)
        self._until(began + grace_s, self._idle)
        self._report_abandoned()
        steps = [
            threading.Thread(target=self._guarded, args=step, name=f"{THREAD_NAME}-{step[0]}", daemon=True)
            for step in self._cleanup
        ]
        for step in steps:
            step.start()
        self._until(self.exit_deadline, lambda: not any(step.is_alive() for step in steps))
        self._finished.set()
        if self._exit is not None:
            self._exit(0)

    def _idle(self) -> bool:
        with self._lock:
            return not self._in_flight and not self._unanswered

    def _until(self, instant: float, done: Callable[[], bool]) -> None:
        """Wait until ``done`` holds or ``instant`` passes; a second signal moves the exit deadline, and ``instant``,
        to now."""
        while not done():
            left = instant - self._clock()
            if left <= 0:
                return
            try:
                event = self._events.get(timeout=min(POLL_S, left))
            except queue.Empty:
                continue
            if event is _End.signal:
                self.exit_deadline = self._clock()
                return

    def _guarded(self, name: str, step: Callable[[], None]) -> None:
        """Run the cleanup step ``name``; a failure is one stderr line naming the step and the error's type, never
        its text, which may hold a path (FR-005)."""
        try:
            step()
        except Exception as failure:  # noqa: BLE001 - a cleanup that fails still lets the exit come
            self._say(f"benchhand: the {name} cleanup at shutdown failed: {type(failure).__name__}\n")

    def _say(self, text: str) -> None:
        """Write ``text`` to stderr on a thread the exit doesn't wait for, so a stderr nobody reads can't hold it."""
        stream = sys.stderr
        threading.Thread(
            target=_write, args=(stream, text), name=f"{THREAD_NAME}-stderr", daemon=True
        ).start()

    def _report_abandoned(self) -> None:
        """One stderr line per call still running, naming only its tool, and one per other request still unanswered,
        naming only its method. A ``tools/call`` is named by its tool, once."""
        with self._lock:
            tools = list(self._in_flight.values())
            methods = [method for method in self._unanswered.values() if method != CALL_METHOD]
        lines = [f"benchhand: abandoned a running {tool} call at shutdown\n" for tool in tools]
        lines += [f"benchhand: abandoned the reply to a {method} request at shutdown\n" for method in methods]
        if lines:
            self._say("".join(lines))


def _taken(_signum: int, _frame: object) -> None:
    """The Python handler of an end signal, which needs none: the wakeup descriptor reports it."""


def _write(stream: TextIO, text: str) -> None:
    try:
        stream.write(text)
        stream.flush()
    except (OSError, ValueError):
        return
