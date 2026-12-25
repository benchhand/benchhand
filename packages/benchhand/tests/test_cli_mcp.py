# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""``benchhand mcp`` starts spec 014's server (spec 009, FR-003; spec 014, FR-001; bead bhn-ne1a).

The command runs as a process, as an agent host starts it: ``benchhand.cli.main`` is its entry, a lamp-fdm copy its
``--project``, and a scripted client writes JSON-RPC lines on its standard input and reads its replies. A stand-in that
only accepted the command, or served no tool, would fail the tool list below."""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import threading
from pathlib import Path
from typing import Any

from test_server_stdio import INITIALIZE, INSTRUCTIONS, LAMP_FDM, WAIT_S, v8_view

ENTRY = "import sys; from benchhand.cli import main; main(['mcp', *sys.argv[1:]])"
"""``benchhand mcp``'s production entry, ``main``, as the console script of the wheel calls it."""


def _lines(*messages: dict[str, Any]) -> bytes:
    return b"".join(json.dumps(message).encode() + b"\n" for message in messages)


def test_mcp_launcher_real_entry(tmp_path: Path) -> None:
    lamp = tmp_path / "lamp-fdm"
    shutil.copytree(LAMP_FDM, lamp)
    environ = {
        "BENCHHAND_STATE_DIR": str(tmp_path / "state"),
        "PATH": os.environ.get("PATH", ""),
        "HOME": str(tmp_path),
        "XDG_CONFIG_HOME": str(tmp_path / "xdg"),
    }
    if "PYTHONPATH" in os.environ:  # the process runs the code this test imports
        environ["PYTHONPATH"] = os.environ["PYTHONPATH"]
    requests = _lines(
        INITIALIZE,
        {"jsonrpc": "2.0", "method": "notifications/initialized"},
        {"jsonrpc": "2.0", "id": 1, "method": "tools/list", "params": {}},
    )

    server = subprocess.Popen(  # noqa: S603
        [sys.executable, "-c", ENTRY, "--project", str(lamp.resolve())],
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        env=environ,
    )
    watchdog = threading.Timer(WAIT_S, server.kill)  # a server that never answers fails the read below
    watchdog.start()
    try:
        assert server.stdin is not None
        assert server.stdout is not None
        server.stdin.write(requests)
        server.stdin.flush()
        replies = {reply["id"]: reply for reply in (json.loads(server.stdout.readline()) for _ in range(2))}
        server.stdin.close()  # end of input ends the server
        status = server.wait(WAIT_S)
    finally:
        watchdog.cancel()
        server.kill()
        server.wait()
        for pipe in (server.stdin, server.stdout):
            if pipe is not None:
                pipe.close()

    assert status == 0
    assert replies[0]["result"]["instructions"] == INSTRUCTIONS
    assert [tool["name"] for tool in replies[1]["result"]["tools"]] == v8_view()
