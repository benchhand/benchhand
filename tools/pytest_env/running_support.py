# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""A call run on a thread of its own, for a test that must see the call while something holds it and again once what
should end it has happened. The tests the root pytest config collects reach this module through its `pythonpath`, so
it needs no package dependency."""

from __future__ import annotations

import threading
from collections.abc import Callable

JOIN_SECONDS = 10.0
"""How long a test waits for a call that must end at once, or that a moved clock or a cancel must end. What holds the
call in such a test holds it for far longer, or to a limit far later: the call ends within this only because what
should end it did."""


class Running:
    """A call that runs on a thread of its own: `alive()` while it is held, `ended_with()` once it must have ended."""

    def __init__(self, work: Callable[[], object]) -> None:
        self.raised: list[BaseException] = []

        def run() -> None:
            try:
                work()
            except BaseException as error:  # noqa: BLE001 - what the call raised is what the test reads
                self.raised.append(error)

        self.thread = threading.Thread(target=run, daemon=True)
        self.thread.start()

    def alive(self) -> bool:
        return self.thread.is_alive()

    def ended_with(self) -> BaseException:
        """What the call raised, once it has ended; fails when it is still held after `JOIN_SECONDS`."""
        self.thread.join(JOIN_SECONDS)
        assert not self.thread.is_alive(), "the call is still held: what should have ended it didn't"
        assert len(self.raised) == 1, "the call returned"
        return self.raised[0]
