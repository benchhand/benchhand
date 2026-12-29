# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The parent's wait for a child to reach a pause point (``benchhand_core.project.pause``).

The wait ends on an event the child causes: it writes ``<point>.ready``, or it leaves. It reads no clock, so a host
under load only makes it longer, never a failure. A child that hangs is caught by pytest-timeout, which fails the
test with a stack of where it waits."""

from __future__ import annotations

import time
from collections.abc import Callable
from pathlib import Path

POLL_SECONDS = 0.002


def wait_until_ready(ready: Path, left: Callable[[], bool], left_message: Callable[[], str]) -> None:
    """Block until ``ready`` exists. A child that ``left`` without ever writing it fails with ``left_message()``.

    The marker wins over the exit: a child that wrote it and then left did reach the point, so it is checked again
    after ``left`` answers yes, which closes the race between the two reads."""
    while not ready.exists():
        if left():
            assert ready.exists(), left_message()
            return
        time.sleep(POLL_SECONDS)
