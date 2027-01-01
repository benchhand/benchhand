# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""A clock a test drives by hand, for code that waits on `time.monotonic` and `time.sleep`. Code that waits for a
grace, a deadline or a poll is run in the test's own thread against this clock: every wait moves the clock by the
time it asked for, at once, so a test reads the order of the signals and the time each one went at, with no real
second spent. The tests the root pytest config collects reach this module through its
`pythonpath`, so it needs no package dependency."""

from __future__ import annotations

from collections.abc import Callable


class SteppedClock:
    """A clock that moves only when the code under test waits."""

    def __init__(self, start: float = 1000.0) -> None:
        self.now = start
        self.on_wait: Callable[[float], None] | None = None

    def monotonic(self) -> float:
        return self.now

    def sleep(self, seconds: float) -> None:
        """Wait `seconds`: the clock moves, and `on_wait` sees the time first, so a test can read the state of the
        world at each step of a wait."""
        if self.on_wait is not None:
            self.on_wait(seconds)
        self.now += seconds
