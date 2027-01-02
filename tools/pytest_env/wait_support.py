# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The one readiness wait the tests share. A test that needs another thread, process or file to reach a state
polls for it here; it never sleeps a fixed time and hopes. The tests the root pytest config collects reach this
module through its `pythonpath`, so it needs no package dependency."""

from __future__ import annotations

import time
from collections.abc import Callable

WAIT = 10.0
POLL_INTERVAL = 0.01


def poll(predicate: Callable[[], object], deadline: float = WAIT, *, interval: float = POLL_INTERVAL) -> bool:
    """Poll `predicate` every `interval` seconds. True once it is true; False once `deadline` seconds pass.
    An exception from `predicate` propagates. A predicate that costs a request to a server, or a build's status,
    passes a longer `interval` so the poll doesn't hammer it."""
    end = time.monotonic() + deadline
    while not predicate():
        if time.monotonic() >= end:
            return False
        time.sleep(interval)  # the poll interval: the one fixed pause the tests share
    return True


def until(predicate: Callable[[], object], *, interval: float = POLL_INTERVAL) -> None:
    """Poll `predicate` every `interval` seconds until it is true, with no deadline: the wait is for an event a host
    under load only slows, and the runner's watchdog (pytest-timeout) ends a hang, with the stack of where it waits."""
    while not predicate():
        time.sleep(interval)


def wait_until(
    predicate: Callable[[], object], deadline: float = WAIT, *, what: str, interval: float = POLL_INTERVAL
) -> None:
    """Poll `predicate` until it is true. Fail naming `what` once `deadline` seconds pass."""
    if not poll(predicate, deadline, interval=interval):
        raise AssertionError(f"timed out after {deadline} s waiting for {what}")
