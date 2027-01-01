# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""expect_line bounds the wait on a child's line."""

from __future__ import annotations

import subprocess
import sys

import process_support
import pytest
from process_support import expect_line

_SILENT = "import time; time.sleep(60)"


def _child(code: str) -> subprocess.Popen[str]:
    return subprocess.Popen([sys.executable, "-c", code], stdout=subprocess.PIPE, text=True)


def test_a_silent_child_fails_the_wait_at_the_bound_instead_of_hanging() -> None:
    with _child(_SILENT) as process:
        try:
            with pytest.raises(AssertionError, match=r"no line within 0\.3 seconds; expected 'stopped\\n'"):
                expect_line(process, "stopped\n", wait=0.3)
        finally:
            process.kill()


def test_the_wait_on_a_silent_child_is_the_bound_it_was_given_and_the_default_is_60_seconds(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    waited: list[float | None] = []

    def silent(
        readers: list[object], writers: list[object], errors: list[object], timeout: float | None
    ) -> tuple[list[object], list[object], list[object]]:
        waited.append(timeout)  # nothing is ready, and no real second passes
        return [], [], []

    monkeypatch.setattr(process_support.select, "select", silent)
    with _child(_SILENT) as process:
        try:
            with pytest.raises(AssertionError, match="no line within"):
                expect_line(process, "stopped\n", wait=0.3)
            with pytest.raises(AssertionError, match="no line within"):
                expect_line(process, "stopped\n")
        finally:
            process.kill()
    assert waited == [0.3, 60]


def test_a_child_that_says_something_else_fails_the_wait() -> None:
    with _child("print('other', flush=True); import time; time.sleep(60)") as process:
        try:
            with pytest.raises(AssertionError):
                expect_line(process, "stopped\n", wait=30)
        finally:
            process.kill()
