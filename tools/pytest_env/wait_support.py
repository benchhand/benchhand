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


def poll(predicate: Callable[[], object], deadline: float = WAIT) -> bool:
    """Poll `predicate` every `POLL_INTERVAL` seconds. True once it is true; False once `deadline` seconds pass.
    An exception from `predicate` propagates."""
    end = time.monotonic() + deadline
    while not predicate():
        if time.monotonic() >= end:
            return False
        time.sleep(POLL_INTERVAL)  # the poll interval: the one fixed pause the tests share
    return True


def wait_until(predicate: Callable[[], object], deadline: float = WAIT, *, what: str) -> None:
    """Poll `predicate` until it is true. Fail naming `what` once `deadline` seconds pass."""
    if not poll(predicate, deadline):
        raise AssertionError(f"timed out after {deadline} s waiting for {what}")
