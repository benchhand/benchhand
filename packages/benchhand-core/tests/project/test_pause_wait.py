# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""A kill test's wait for its child's pause point ends on the child's signal, never on how long the host took.

Under load a forked child can take longer than any fixed bound to get to a point; a wait that gave up then failed
the test with "the child never reached ..." though nothing was wrong (bhn-yekbg)."""

from __future__ import annotations

import itertools
import threading
import time
from pathlib import Path

import pytest
from git_support import plain_git

from .plan_support import Child, begin, two_paths

pytestmark = pytest.mark.usefixtures(plain_git.__name__)

FIRST = "plan.begin"
SECOND = "intent.created"


def test_a_child_that_reaches_its_point_after_the_host_clock_ran_on_is_waited_for(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The child stands at its first point, so it cannot reach the second until released. The clock the wait could
    read jumps an hour per reading, and the release comes from the wait's own pause between two looks at the signal,
    so the child reaches the second point only after the whole of any bound had passed."""
    fixture = two_paths(tmp_path)
    child = Child(fixture.folder, begin(fixture), [FIRST, SECOND])
    child.wait_for(FIRST)
    looked_again = threading.Event()
    releasing = threading.Thread(
        target=lambda: (looked_again.wait(), child.release(FIRST), child.release(SECOND)), daemon=True
    )
    releasing.start()
    hours = itertools.count(1)
    real_sleep = time.sleep

    def sleep_then_release(seconds: float) -> None:
        looked_again.set()
        real_sleep(seconds)

    try:
        with monkeypatch.context() as patched:
            patched.setattr(time, "monotonic", lambda: next(hours) * 3600.0)
            patched.setattr(time, "sleep", sleep_then_release)
            child.wait_for(SECOND)
    finally:
        looked_again.set()  # a wait that gave up leaves nothing blocked
    releasing.join()
    assert child.finish()["finished"] is True
