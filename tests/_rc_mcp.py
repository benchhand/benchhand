# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""What the M1 acceptance tests share (design-v8.7 §14): an installed `benchhand mcp` started in a folder outside
this checkout, a scripted stdio MCP client over it, and the `mcp` view that the installed registry gives.

The client speaks JSON-RPC lines on the server's stdin and stdout, as an agent host does. `Served.close` ends the
input and checks that the server stopped with exit status 0 and wrote nothing but replies to stdout.
"""

from __future__ import annotations

import json
import subprocess
from collections.abc import Sequence
from pathlib import Path
from typing import Any

WAIT_S = 60
INSTRUCTIONS = (
    "This project uses benchhand. Call `flow.guide` before starting and whenever unsure; follow its next action; "
    "ask the user at gates as instructed."
)
M1_TOOLS = {"project.open", "flow.guide", "record.read", "env.doctor"}
"""The read tools of design-v8.7 §14's M1.7 row, which the installed server must list."""


def installed_contracts(venv: Path) -> Path:
    """The installed contracts package's `tools/` folder: the registry and the bundled schemas."""
    return next((venv / "lib").glob("python3*/site-packages/benchhand_contracts/tools"))


def v8_view(contracts: Path) -> list[str]:
    """The `mcp` view of `benchhand mcp`, generated from the installed registry: each tool that isn't admin, sets
    `v8_layout` and has no flag, since the shipped flags are off. The server binds only a v8 project, so it lists
    nothing else (design-v8.7 §14, M1.7)."""
    registry = json.loads((contracts / "registry.json").read_text(encoding="utf-8"))
    return sorted(
        descriptor["name"]
        for entry in registry["tools"]
        if (descriptor := entry["descriptor"])["access"] != "admin"
        and descriptor.get("v8_layout") is True
        and "flag" not in descriptor
    )


class Served:
    """The installed `benchhand mcp` started in `cwd`, initialized, with its state under `home`."""

    def __init__(self, venv: Path, cwd: Path, home: Path, command: Sequence[str] | None = None) -> None:
        """``command`` is the program and arguments to start, by default the venv's ``benchhand mcp``; a registration
        of a host gives its own, started exactly as the host would."""
        environ = {"PATH": str(venv / "bin"), "HOME": str(home), "BENCHHAND_STATE_DIR": str(home / "state")}
        self._process = subprocess.Popen(  # noqa: S603 - the installed console script, with fixed arguments
            list(command) if command is not None else [str(venv / "bin" / "benchhand"), "mcp"],
            cwd=cwd,
            env=environ,
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
        )
        self._next = 0
        self.initialized = self.request(
            "initialize",
            {
                "protocolVersion": "2025-06-18",
                "capabilities": {},
                "clientInfo": {"name": "rc5", "version": "0"},
            },
        )
        self.notify("notifications/initialized")

    def request(self, method: str, params: dict[str, Any]) -> dict[str, Any]:
        assert self._process.stdin is not None and self._process.stdout is not None
        self._next += 1
        message = {"jsonrpc": "2.0", "id": self._next, "method": method, "params": params}
        self._process.stdin.write(json.dumps(message).encode() + b"\n")
        self._process.stdin.flush()
        reply = json.loads(self._process.stdout.readline())
        assert reply.get("id") == self._next, reply
        assert "error" not in reply, reply
        return reply["result"]

    def notify(self, method: str) -> None:
        assert self._process.stdin is not None
        self._process.stdin.write(json.dumps({"jsonrpc": "2.0", "method": method}).encode() + b"\n")
        self._process.stdin.flush()

    def call(self, tool: str, arguments: dict[str, Any]) -> dict[str, Any]:
        """The envelope of `tool`: its text block is the structured content, and it is a tool error exactly when
        its status is `error`."""
        result = self.request("tools/call", {"name": tool, "arguments": arguments})
        envelope = result["structuredContent"]
        assert json.loads(result["content"][0]["text"]) == envelope
        assert result.get("isError", False) == (envelope["status"] == "error"), envelope
        return envelope

    def close(self) -> None:
        """End the input, and check the server stopped with exit status 0 and wrote only replies to stdout."""
        assert self._process.stdin is not None and self._process.stdout is not None
        self._process.stdin.close()
        exit_status = self._process.wait(WAIT_S)
        assert self._process.stdout.read() == b"", "the server wrote something other than replies to stdout"
        assert exit_status == 0

    def kill(self) -> None:
        """Stop a server that is still running, as a test's cleanup."""
        if self._process.poll() is None:
            self._process.kill()
            self._process.wait(WAIT_S)
