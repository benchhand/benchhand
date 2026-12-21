# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""expect_line bounds the wait on a child's line."""

from __future__ import annotations

import subprocess
import sys
import time

import pytest
from process_support import expect_line

_SILENT = "import time; time.sleep(60)"


def _child(code: str) -> subprocess.Popen[str]:
    return subprocess.Popen([sys.executable, "-c", code], stdout=subprocess.PIPE, text=True)


def test_a_silent_child_fails_the_wait_at_the_bound_instead_of_hanging() -> None:
    with _child(_SILENT) as process:
        try:
            started = time.monotonic()
            with pytest.raises(AssertionError, match=r"no line within 0\.3 seconds; expected 'stopped\\n'"):
                expect_line(process, "stopped\n", wait=0.3)
            assert time.monotonic() - started < 10
        finally:
            process.kill()
