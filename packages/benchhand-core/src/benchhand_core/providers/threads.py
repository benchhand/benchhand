# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The threads one owner starts, a provider or its connection or its deadline scheduler, and whether the current
thread is one of them (FR-024).

A close that runs on one of these threads, in a callback of a call or a stop, must not wait for the shutdown it is
part of: the thread it would wait for may be itself. Each thread is listed from its first instruction until it
ends, so a callback it runs always finds it listed.
"""

from __future__ import annotations

import threading
from collections.abc import Callable


class OwnedThreads:
    """The idents of the threads that one owner started and that still run."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._idents: set[int] = set()

    def thread(self, target: Callable[[], object], name: str) -> threading.Thread:
        """A daemon thread that runs ``target`` as one of these threads; the caller starts it."""

        def run() -> None:
            ident = threading.get_ident()
            with self._lock:
                self._idents.add(ident)
            try:
                target()
            finally:
                with self._lock:
                    self._idents.discard(ident)

        return threading.Thread(target=run, name=name, daemon=True)

    def start(self, target: Callable[[], object], name: str) -> None:
        """Start ``target`` on a daemon thread of these."""
        self.thread(target, name).start()

    def running_here(self) -> bool:
        """Whether the current thread is one of these."""
        with self._lock:
            return threading.get_ident() in self._idents
