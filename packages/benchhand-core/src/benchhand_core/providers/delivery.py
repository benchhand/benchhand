# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""Callbacks of the caller's, run off the reader's thread (spec 010 FR-011, FR-075; security review S6).

A connection reads every reply on one thread. A callback of the caller's that runs there, a progress callback
that is slow or blocks, would hold off the reading of the replies behind it: a provider that answers a cancel
within the grace would be killed all the same, because the host never read the answer. ``Delivery`` takes the
callbacks off that thread: the reader queues one without waiting, and one thread of the delivery's own runs them
in the order they came. The queue is bounded; a callback that finds it full is dropped and logged. The thread
ends once the queue is empty and starts again with the next callback, so an idle connection holds none.
"""

from __future__ import annotations

import logging
import threading
from collections import deque
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from typing import Any

log = logging.getLogger("benchhand.providers")

DELIVERY_QUEUE_LENGTH = 256  # the callbacks that may wait for a slow one; past it they are dropped

_CALLBACK = threading.local()  # `depth`: how many callbacks of the caller's the current thread is inside


@contextmanager
def callbacks_run() -> Iterator[None]:
    """Mark what runs inside as callbacks of the caller's: a close one calls hands off to a thread of its own."""
    _CALLBACK.depth = getattr(_CALLBACK, "depth", 0) + 1
    try:
        yield
    finally:
        _CALLBACK.depth -= 1


def run_callback(callback: Callable[..., None], *args: Any) -> None:
    """Run a callback of the caller's, marked as one (`callbacks_run`)."""
    with callbacks_run():
        callback(*args)


def inside_callback() -> bool:
    """Whether the current thread runs a callback of the caller's: a call's done callback, or a delivered one."""
    return getattr(_CALLBACK, "depth", 0) > 0


class Delivery:
    """Run callbacks in order on a thread of their own. ``put()`` never waits."""

    def __init__(self, what: str, length: int = DELIVERY_QUEUE_LENGTH) -> None:
        self._what = what
        self._length = length
        self._lock = threading.Lock()
        self._queue: deque[tuple[Callable[..., None], tuple[Any, ...]]] = deque()
        self._running = False

    def put(self, callback: Callable[..., None], *args: Any) -> bool:
        """Queue `callback(*args)`. False, with nothing queued, when the queue is full."""
        with self._lock:
            if len(self._queue) >= self._length:
                return False
            self._queue.append((callback, args))
            if self._running:
                return True
            self._running = True
        try:
            threading.Thread(target=self._run, name="provider-delivery", daemon=True).start()
        except RuntimeError:
            log.exception("no thread for the %s: it runs with the next one", self._what)
            with self._lock:
                self._running = False
        return True

    def _run(self) -> None:
        while True:
            with self._lock:
                if not self._queue:
                    self._running = False
                    return
                callback, args = self._queue.popleft()
            try:
                run_callback(callback, *args)
            except Exception:
                log.exception("the %s raised", self._what)
