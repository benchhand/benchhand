# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The job thread (spec 014, research R4 and R11; data-model.md, ``JobThread``): the one thread that owns the
process's job service and its journal connection, and the edge's ``JobServicePort`` over it.

The thread opens the service, so the journal's SQLite connection is opened there, then takes operations first in,
first out. ``run`` hands an operation to the thread and returns its answer to the calling worker, so a connection
is never used outside the thread that opened it, whichever worker thread a call runs on.

At the first end signal, ``stop_intake`` closes the queue. An operation not yet started is never taken: its ``run``
raises ``JobServiceShuttingDown``, the ``shutting-down`` outcome. The operation running, if any, finishes; an active
``jobs.cancel`` can take spec 004's whole stop allowance. The service stays open until ``close``, at the shutdown's
cleanup, after the grace: the service's close is the last item the thread takes.

The thread holds no tool body: it runs whatever operation it is given, and the ``jobs.*`` bodies are bound in
``benchhand_core.tools.wiring``. ``post`` queues an operation nobody waits for, such as the reap a job's exit watcher
asks for, so the job ends on this thread as its work does (bead bhn-0tql2); what one raises is logged, by its type.
``post_after`` queues one after a delay, as a catch-up of a final row a busy journal deferred."""

from __future__ import annotations

import logging
import threading
from collections import deque
from collections.abc import Callable
from concurrent.futures import Future
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any

from benchhand_core.middleware import JobServiceShuttingDown

if TYPE_CHECKING:
    from benchhand_core.jobs.service import JobService

THREAD_NAME = "benchhand-jobs"

log = logging.getLogger("benchhand.server")


@dataclass(frozen=True)
class _Operation:
    run: Callable[[JobService], Any]
    answer: Future[Any] = field(default_factory=Future)
    posted: bool = False
    """Whether nobody waits for the answer (``post``): what it raises is logged instead."""


class JobThread:
    """The job service on a thread of its own, reached as a ``JobServicePort``. Make one with ``JobThread.start``."""

    def __init__(self, open_service: Callable[[], JobService]) -> None:
        self._open_service = open_service
        self._changed = threading.Condition()
        self._queue: deque[_Operation] = deque()
        self._intake_closed = False
        """Whether the queue takes no more operations, from the first end signal on."""
        self._closed = False
        """Whether the thread closes the service once the operation running, if any, is done."""
        self._opened: Future[None] = Future()
        self._service_closed: Future[None] = Future()
        self._thread = threading.Thread(target=self._serve, name=THREAD_NAME, daemon=True)

    @classmethod
    def start(cls, open_service: Callable[[], JobService]) -> JobThread:
        """Start the thread, which calls ``open_service`` to open the service and its journal. Waits for the open,
        and raises what it raised; the thread has then ended."""
        jobs = cls(open_service)
        jobs._thread.start()
        jobs._opened.result()
        return jobs

    @property
    def ident(self) -> int | None:
        """The job thread's identifier."""
        return self._thread.ident

    @property
    def waiting(self) -> int:
        """How many operations wait in the queue, the running one not counted."""
        with self._changed:
            return len(self._queue)

    def run[T](self, operation: Callable[[JobService], T], /) -> T:
        """Run ``operation`` on the job thread, wait for it and return its answer, or raise what it raised. Raises
        ``JobServiceShuttingDown`` when the queue closed before it started; it never runs then."""
        if threading.current_thread() is self._thread:
            raise RuntimeError("a job operation can't wait on the job thread")
        queued = _Operation(operation)
        with self._changed:
            if self._intake_closed:
                raise JobServiceShuttingDown("the job service is shutting down")
            self._queue.append(queued)
            self._changed.notify()
        return queued.answer.result()

    def post(self, operation: Callable[[JobService], object], /) -> None:
        """Queue ``operation`` without waiting for it, from any thread, the job thread's own included: what it
        answers or raises is dropped. Once the queue closed nothing is queued. A job's exit watcher posts the reap of
        that job (bead bhn-0tql2). What it raises is logged, by its type, never its message."""
        queued = _Operation(operation, posted=True)
        with self._changed:
            if self._intake_closed:
                return
            self._queue.append(queued)
            self._changed.notify()

    def post_after(self, delay_s: float, operation: Callable[[JobService], object], /) -> None:
        """``post`` ``operation`` once ``delay_s`` seconds have passed, on a timer thread that holds nothing; nothing is
        queued once the queue closed by then."""
        timer = threading.Timer(delay_s, self.post, (operation,))
        timer.daemon = True
        try:
            timer.start()
        except RuntimeError:  # no thread to be had, as the interpreter shuts down: the next call catches up
            log.warning("a job operation wasn't queued for later: no thread could wait for it")

    def stop_intake(self) -> None:
        """Close the queue, at the first end signal, without waiting; a later call changes nothing. Each operation
        not yet started is refused with ``JobServiceShuttingDown``, and so is every later one. The service stays
        open: the operation running, if any, goes on, and ``close`` closes the service."""
        with self._changed:
            refused = list(self._queue)
            self._queue.clear()
            self._intake_closed = True
        for operation in refused:
            operation.answer.set_exception(JobServiceShuttingDown("the job service is shutting down"))

    def close(self) -> Future[None]:
        """Stop intake, then have the thread close the service once the operation running, if any, is done; a later
        call changes nothing. Returns the service's close, done once the thread has closed the service, with what
        that close raised."""
        self.stop_intake()
        with self._changed:
            self._closed = True
            self._changed.notify()
        return self._service_closed

    def _next(self) -> _Operation | None:
        with self._changed:
            while not self._queue and not self._closed:
                self._changed.wait()
            return self._queue.popleft() if self._queue else None

    def _serve(self) -> None:
        try:
            service = self._open_service()
        except BaseException as error:
            with self._changed:
                self._intake_closed = self._closed = True
            self._service_closed.set_result(None)
            self._opened.set_exception(error)
            return
        self._opened.set_result(None)
        while (operation := self._next()) is not None:
            try:
                answer = operation.run(service)
            except BaseException as error:
                if operation.posted:
                    log.warning("a job operation nobody waits for failed: %s", type(error).__name__)
                operation.answer.set_exception(error)
            else:
                operation.answer.set_result(answer)
        try:
            service.close()
        except BaseException as error:
            self._service_closed.set_exception(error)
        else:
            self._service_closed.set_result(None)
