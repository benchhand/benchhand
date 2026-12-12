# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The stdio MCP session under the runner's bounds (spec 017 R2, R15). The session talks one JSON-RPC line per
request; a scripted line server stands in for the transport. The run against ``benchhand mcp`` waits for spec
014's server (epic bhn-3ca0), which isn't on main."""

from __future__ import annotations

import importlib.util
import shutil
import sys
from pathlib import Path

import pytest
from release_eval.oracles import Outcome, contract, no_crash
from release_eval.runner import ChildLimits, Lane, Placement
from release_eval.sessions import McpStdioSession, stdio_server_argv

CAP = 1 << 30
SCRIPTED_SERVER = """import json, sys
for line in sys.stdin:
    message = json.loads(line)
    if "id" not in message:
        continue
    if message["method"] == "initialize":
        result = {"protocolVersion": message["params"]["protocolVersion"], "capabilities": {}}
    else:
        result = {"structuredContent": {"status": "ok", "tool": message["params"]["name"]}}
    print(json.dumps({"jsonrpc": "2.0", "id": message["id"], "result": result}), flush=True)
"""
SPEC_014 = importlib.util.find_spec("benchhand_core.middleware.bound") is not None


def test_a_session_initializes_and_reads_each_call_s_envelope(tmp_path: Path) -> None:
    placement = Placement(tmp_path, tmp_path)
    with McpStdioSession(
        Lane(), [sys.executable, "-c", SCRIPTED_SERVER], placement, ChildLimits(CAP)
    ) as session:
        assert session.initialize().message is not None
        reply = session.call_tool("version.parts", {}, deadline_seconds=30)

    assert reply.run.breach is None
    assert reply.envelope == {"status": "ok", "tool": "version.parts"}


NOTIFYING_SERVER = """import json, sys
for line in sys.stdin:
    message = json.loads(line)
    if "id" not in message:
        continue
    progress = {"jsonrpc": "2.0", "method": "notifications/progress", "params": {"progress": 1}}
    print(json.dumps(progress), flush=True)
    result = {"structuredContent": {"status": "ok", "id": message["id"]}}
    print(json.dumps({"jsonrpc": "2.0", "id": message["id"], "result": result}), flush=True)
"""


def test_a_notification_before_the_reply_is_skipped(tmp_path: Path) -> None:
    placement = Placement(tmp_path, tmp_path)
    with McpStdioSession(
        Lane(), [sys.executable, "-c", NOTIFYING_SERVER], placement, ChildLimits(CAP)
    ) as session:
        first = session.call_tool("version.parts", {}, deadline_seconds=30)
        second = session.call_tool("version.parts", {}, deadline_seconds=30)

    assert first.envelope == {"status": "ok", "id": 1}
    assert second.envelope == {"status": "ok", "id": 2}


ACCENTED_REPLY = (
    '{"jsonrpc": "2.0", "id": 1, "result": {"structuredContent": {"status": "ok", "name": "café"}}}'
)
ACCENTED_SERVER = f"""import sys
sys.stdin.readline()
sys.stdout.buffer.write({ACCENTED_REPLY.encode()!r} + b"\\n")
sys.stdout.flush()
sys.stdin.readline()
"""


def test_a_reply_cut_inside_a_utf_8_character_is_incomplete(tmp_path: Path) -> None:
    cut_inside_e_acute = ACCENTED_REPLY.encode().index("é".encode()) + 1
    limits = ChildLimits(CAP, output_bound_bytes=cut_inside_e_acute)
    with McpStdioSession(
        Lane(), [sys.executable, "-c", ACCENTED_SERVER], Placement(tmp_path, tmp_path), limits
    ) as session:
        reply = session.call_tool("version.parts", {}, deadline_seconds=30)

    assert reply.message is None
    assert no_crash(reply.run, (0,)).outcome is Outcome.incomplete
    assert contract(reply.envelope, "version.parts").outcome is Outcome.incomplete


@pytest.mark.skipif(
    not SPEC_014, reason="skip until spec 014 lands: no MCP server over stdio on main (bhn-3ca0)"
)
def test_the_candidate_s_stdio_server_answers_a_tool_call(tmp_path: Path) -> None:
    benchhand = shutil.which("benchhand")
    assert benchhand is not None
    project = tmp_path / "project"
    project.mkdir()
    argv = stdio_server_argv(Path(benchhand), project)

    with McpStdioSession(Lane(), argv, Placement(tmp_path, tmp_path), ChildLimits(CAP)) as session:
        assert session.initialize().message is not None
        reply = session.call_tool("config.list", {}, deadline_seconds=60)

    assert reply.envelope is not None
    assert reply.envelope["status"] in ("ok", "refused", "error")
