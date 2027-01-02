# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""A run whose deadline a test moves by hand. The code under test reads a clock the test holds still at the request's
start; the test waits until the work it cares about stands where it must (a fast part done, a slow part begun), then
moves the clock just past the budget, so the deadline passes when the test says and no real time, worker start-up or
machine load decides it. The tests the root pytest config collects reach this module through its `pythonpath`, so it
needs no package dependency."""

from __future__ import annotations

import threading
from collections.abc import Callable
from pathlib import Path
from typing import NamedTuple

from wait_support import poll

READY_WITHIN = 30.0
"""How long the work gets to stand where the test needs it: a hang guard, not a measure of speed."""
KILLED_WITHIN = 5.0
"""How long the killed work gets to be gone once the clock stands past its deadline."""
FAR_AHEAD = 1.0e6


class HeldClock:
    """A monotonic clock that stays where it is until the test moves it."""

    START = 1000.0

    def __init__(self) -> None:
        self._now = self.START
        self._lock = threading.Lock()

    def monotonic(self) -> float:
        with self._lock:
            return self._now

    def set(self, now: float) -> None:
        with self._lock:
            self._now = now


class Watch(NamedTuple):
    """What a test watches for around the deadline: ``running`` once all the work it expects is under way, ``killed``
    once that work is gone."""

    running: Callable[[], bool]
    killed: Callable[[], bool]


def run_to_deadline[Result](
    serve: Callable[[float], Result],
    budget_s: float,
    watch: Watch,
    use_clock: Callable[[HeldClock], None],
    ready_within: float = READY_WITHIN,
) -> tuple[Result, bool]:
    """``serve(started)``'s answer on a held clock, and whether ``watch.killed()`` came true once the clock stood just
    past the requested deadline and no further.

    ``use_clock`` hands the clock to the code under test. It stands at ``HeldClock.START``, the ``started`` that
    ``serve`` gets, until ``watch.running()``; then it moves to ``budget_s`` and half a second past it: past what was
    asked, short of any longer budget. ``watch.killed()`` is then given real time to come true, so code that stopped at
    a later deadline answers False here instead of hanging. Last the clock jumps far ahead, so the run ends whichever
    it was."""
    clock = HeldClock()
    use_clock(clock)
    outcome: dict[str, bool] = {}

    def move_clock() -> None:
        try:
            running = poll(watch.running, ready_within)
            clock.set(HeldClock.START + budget_s + 0.5)
            outcome["killed"] = poll(watch.killed, KILLED_WITHIN) and running
        finally:
            clock.set(HeldClock.START + FAR_AHEAD)

    mover = threading.Thread(target=move_clock, daemon=True)
    mover.start()
    result = serve(HeldClock.START)
    mover.join()
    return result, outcome.get("killed", False)


def gone(pid: int, within_s: float = KILLED_WITHIN) -> bool:
    """Whether the process ``pid`` is gone, or a zombie no one has reaped yet, within ``within_s``."""

    def check() -> bool:
        try:
            state = Path(f"/proc/{pid}/stat").read_text().rsplit(")", 1)[1].split()[0]
        except (FileNotFoundError, ProcessLookupError):
            # ENOENT: already gone. ESRCH: it exited between the open and the read.
            return True
        return state == "Z"

    return poll(check, within_s)
