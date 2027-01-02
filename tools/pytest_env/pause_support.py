# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The parent's wait for a child to reach a pause point (``benchhand_core.project.pause``).

The wait ends on an event the child causes: it writes ``<point>.ready``, or it leaves. Its bound is no speed check:
it is far past the test's own timeout, so a host under load only makes the wait longer, never a failure, and a child
that hangs is caught by pytest-timeout, which fails the test with a stack of where it waits. A wait of another event a
host under load only slows, such as a job reaching its end, takes the same bound (``HANG_GUARD_SECONDS``). The tests the
root pytest config collects reach this module through its `pythonpath`, so it needs no package dependency."""

from __future__ import annotations

from collections.abc import Callable
from pathlib import Path

from wait_support import poll

POLL_SECONDS = 0.002
HANG_GUARD_SECONDS = 3600.0


def wait_until_ready(ready: Path, left: Callable[[], bool], left_message: Callable[[], str]) -> None:
    """Block until ``ready`` exists. A child that ``left`` without ever writing it fails with ``left_message()``.

    The marker wins over the exit: a child that wrote it and then left did reach the point, so it is checked again
    after ``left`` answers yes, which closes the race between the two reads."""
    poll(lambda: ready.exists() or left(), HANG_GUARD_SECONDS, interval=POLL_SECONDS)
    assert ready.exists(), left_message()
