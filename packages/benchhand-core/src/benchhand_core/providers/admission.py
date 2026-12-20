# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""Which hook requests a connection sends now and which wait: `maxInFlight`, the bounded queue and the `outDir`
of a request (FR-010, FR-013, FR-075).

`Admission` holds no lock and does no I/O. The connection guards it with its own lock, so a request that finds a
free slot, one that is queued and one whose caller cancels never race on the counts. A request past the queue's
bound fails at once with `provider-busy`, and the host sends it nothing.
"""

from __future__ import annotations

import os
from collections import deque
from typing import Any

from benchhand_core.providers.diagnostics import (
    PROVIDER_BUSY,
    ProviderFailure,
    host_failure,
    provider_failure,
)


class Admission[T]:
    """The slots of one provider and the requests that wait for one, in the order they came."""

    def __init__(self, max_in_flight: int, queue_length: int) -> None:
        self._max_in_flight = max_in_flight
        self._queue_length = queue_length
        self._in_flight = 0
        self._waiting: deque[T] = deque()

    @property
    def in_flight(self) -> int:
        return self._in_flight

    @property
    def waiting(self) -> int:
        return len(self._waiting)

    @property
    def free(self) -> bool:
        """Whether a slot is free: `shutdown` takes one on close, and isn't sent without one (protocol section 8)."""
        return self._in_flight < self._max_in_flight

    def arrive(self, item: T) -> bool:
        """A request arrives. True when it took a slot and is to be sent now, False when it waits for one.
        Raises `provider-busy` when it would wait past the queue's bound (FR-075)."""
        if self._in_flight < self._max_in_flight:
            self._in_flight += 1
            return True
        if len(self._waiting) >= self._queue_length:
            raise host_failure(
                PROVIDER_BUSY,
                f"the provider has {self._in_flight} requests in flight and {len(self._waiting)} waiting, "
                "its queue is full",
            )
        self._waiting.append(item)
        return False

    def leave(self) -> T | None:
        """A request that held a slot is over. The waiter that now holds the slot, to be sent, or None."""
        self._in_flight -= 1
        if not self._waiting:
            return None
        self._in_flight += 1
        return self._waiting.popleft()

    def withdraw(self, item: T) -> bool:
        """A waiter leaves the queue, for example because its caller cancelled. False when it wasn't there."""
        try:
            self._waiting.remove(item)
        except ValueError:
            return False
        return True

    def drain(self) -> list[T]:
        """Every waiter, removed from the queue, for a connection that ends."""
        waiting = list(self._waiting)
        self._waiting.clear()
        return waiting


def out_dir_key(params: Any) -> str | None:
    """The `outDir` of a hook request, normalised, to tell two live requests apart (FR-013). None when the params
    name none as a string: the schema refuses that request, with its path, before anything is sent, and so it
    does a relative `projectRoot` or `outDir` (protocol section 4, `AbsPath`)."""
    value = params.get("outDir") if isinstance(params, dict) else None
    return os.path.normpath(value) if isinstance(value, str) else None


def busy_out_dir(out_dir: str) -> ProviderFailure:
    """The refusal of a request whose `outDir` another live request already names (FR-013)."""
    return provider_failure("invalid-params", f"another request in flight already uses the outDir {out_dir}")
