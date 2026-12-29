# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The scripted stdio client of the wheel tests, tests/_rc_mcp.py (bead bhn-bn3w.9.4): a server that never answers
fails the test within the reply wait instead of holding its worker, since the wheel tier runs with no per-test
timeout, and leaves no process running."""

from __future__ import annotations

import os
import sys
from pathlib import Path

import _rc_mcp
import pytest
from _rc_mcp import Served


@pytest.mark.timeout(30)
def test_a_server_that_never_answers_fails_within_the_reply_wait_and_is_killed(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(_rc_mcp, "REPLY_S", 3.0)
    pid_file = tmp_path / "pid"
    # A server that records its pid, then reads its input until it ends and never writes a line.
    silent = f"import os, sys; open({str(pid_file)!r}, 'w').write(str(os.getpid())); sys.stdin.read()"

    with pytest.raises(TimeoutError, match=r"no line to stdout in 3\.0 s"):
        Served(tmp_path, tmp_path, tmp_path, command=[sys.executable, "-c", silent])

    with pytest.raises(ProcessLookupError):
        os.kill(int(pid_file.read_text()), 0)
