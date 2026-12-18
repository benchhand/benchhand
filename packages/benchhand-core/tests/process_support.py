# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""Waiting on a child process's output without hanging the test run."""

from __future__ import annotations

import select
import subprocess

WAIT = 60  # seconds: the most a test waits for a line from its child


def expect_line(process: subprocess.Popen[str], expected: str, wait: float = WAIT) -> None:
    """Assert that the child's next output line is `expected` and arrives within `wait` seconds.

    A child that stays silent fails the test at the bound instead of holding it until the CI timeout. The caller
    kills and reaps the child in a `finally`."""
    assert process.stdout is not None
    ready, _, _ = select.select([process.stdout], [], [], wait)
    assert ready, f"the child sent no line within {wait} seconds; expected {expected!r}"
    assert process.stdout.readline() == expected
