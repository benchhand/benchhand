# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""Release candidate 5 acceptance (docs/release/candidates.md): the M1 gate of design-v8.7 §14, "open one project",
run from installed wheels outside this checkout. The release gate runs it as `pytest -m rc5`.

The wheels are installed into a fresh venv, and a scripted stdio MCP client starts that venv's `benchhand mcp` in a
copy of `tests/fixtures/lamp-fdm` placed outside the checkout. It speaks JSON-RPC lines on the server's stdin and
stdout, as an agent host does:

- `initialize` gives the bootstrap instructions, and `tools/list` lists exactly the M1 `mcp` view, each tool with
  the bundled schemas of the installed contracts;
- `project.open` on the copy is refused with `project.not_found` and the `init` call as its next action, then
  `project.open` with `init` binds the session and writes the project id to `benchhand.toml`;
- `flow.guide` gives the first stage, `ground`, with `env.doctor` as the next action; `record.read` returns a part's
  `part.toml` as written, and `env.doctor` reports;
- end of input ends the server with exit status 0, and nothing but protocol lines reached stdout.

The wheels come from tests/_rc_wheels.py: with BENCHHAND_RC_DIST set, the release's own.
"""

from __future__ import annotations

import json
import shutil
import subprocess
from pathlib import Path
from typing import Any

import pytest
from _rc_wheels import ROOT, UV, install_wheels

LAMP_FDM = ROOT / "tests" / "fixtures" / "lamp-fdm"
PART = "parts/LMP-0001/part.toml"
WAIT_S = 60
INSTRUCTIONS = (
    "This project uses benchhand. Call `flow.guide` before starting and whenever unsure; follow its next action; "
    "ask the user at gates as instructed."
)
M1_TOOLS = [
    "env.doctor",
    "evidence.assess",
    "evidence.digest",
    "flow.guide",
    "flow.impact",
    "jobs.cancel",
    "jobs.result",
    "jobs.status",
    "project.check_profile",
    "project.open",
    "project.questions",
    "project.record_profile",
    "recheck.stamp",
    "recheck.verify",
    "record.read",
    "record.validate",
    "record.write_decision",
    "result.retrieve",
    "sdk.describe",
    "selection.assess",
    "version.parts",
    "version.seal",
    "version.verify",
]
"""The `mcp` view the installed server lists: the flag-on registry's tools that aren't admin, with no provider tool,
because the start folder holds no provider host until a project binds at start."""

pytestmark = [pytest.mark.wheel, pytest.mark.rc5, pytest.mark.skipif(UV is None, reason="needs uv")]


class Wire:
    """A scripted stdio MCP client over a started `benchhand mcp`: one JSON-RPC line per message."""

    def __init__(self, process: subprocess.Popen[bytes]) -> None:
        self._process = process
        self._next = 0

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
        result = self.request("tools/call", {"name": tool, "arguments": arguments})
        envelope = result["structuredContent"]
        assert json.loads(result["content"][0]["text"]) == envelope
        assert result.get("isError", False) == (envelope["status"] == "error"), envelope
        return envelope


def test_the_installed_server_lists_the_tools_and_opens_a_copy_of_lamp_fdm(tmp_path: Path) -> None:
    """PR-justified: none; it builds and installs every wheel, so it runs with the `wheel` tests, outside PRs."""
    venv = install_wheels(tmp_path)
    contracts = next((venv / "lib").glob("python3*/site-packages/benchhand_contracts/tools"))
    project = tmp_path / "lamp-fdm"
    shutil.copytree(LAMP_FDM, project)
    project = project.resolve()
    environ = {
        "PATH": str(venv / "bin"),
        "HOME": str(tmp_path),
        "BENCHHAND_STATE_DIR": str(tmp_path / "state"),
    }
    process = subprocess.Popen(  # noqa: S603 - the installed console script, with fixed arguments
        [str(venv / "bin" / "benchhand"), "mcp"],
        cwd=tmp_path,
        env=environ,
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
    )
    try:
        wire = Wire(process)
        initialized = wire.request(
            "initialize",
            {
                "protocolVersion": "2025-06-18",
                "capabilities": {},
                "clientInfo": {"name": "rc5", "version": "0"},
            },
        )
        wire.notify("notifications/initialized")
        tools = wire.request("tools/list", {})["tools"]
        refused = wire.call("project.open", {"folder": str(project)})
        opened = wire.call("project.open", {"folder": str(project), "init": True})
        guide = wire.call("flow.guide", {})
        part = wire.call("record.read", {"path": PART})
        doctor = wire.call("env.doctor", {})
        assert process.stdin is not None
        process.stdin.close()
        exit_status = process.wait(WAIT_S)
    finally:
        if process.poll() is None:
            process.kill()
            process.wait(WAIT_S)
    assert process.stdout is not None
    assert process.stdout.read() == b"", "the server wrote something other than replies to stdout"
    assert exit_status == 0

    assert initialized["instructions"] == INSTRUCTIONS
    assert [tool["name"] for tool in tools] == M1_TOOLS
    by_name = {tool["name"]: tool for tool in tools}
    for name in ("project.open", "flow.guide", "record.read", "env.doctor"):
        bundled = json.loads((contracts / f"{name}.input.schema.json").read_text(encoding="utf-8"))
        assert by_name[name]["inputSchema"] == bundled, name
    assert by_name["record.read"]["annotations"]["readOnlyHint"] is True

    assert (refused["status"], [finding["code"] for finding in refused["findings"]]) == (
        "refused",
        ["project.not_found"],
    )
    assert [(action["tool"], action["arguments"]) for action in refused["next_actions"]] == [
        ("project.open", {"folder": str(project), "init": True})
    ]
    assert opened["status"] == "ok"
    assert (opened["payload"]["root"], opened["payload"]["source"]) == (str(project), "project_open")
    assert f'id = "{opened["payload"]["project_id"]}"' in (project / "benchhand.toml").read_text(
        encoding="utf-8"
    )
    assert (project / ".git").is_dir()
    assert guide["payload"]["stage"] == "ground"
    assert [action["tool"] for action in guide["next_actions"]] == ["env.doctor"]
    assert part["payload"] == {"path": PART, "text": (project / PART).read_text(encoding="utf-8")}
    assert doctor["status"] == "ok"
    assert doctor["payload"]["benchhand_version"] != ""
