# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""``doctor --json`` and ``env.doctor`` over MCP give one report (spec 009, FR-026, SC-002; bead bhn-95yf).

The MCP server is spec 24's: this test calls the tool through ``Chain.call`` on surface ``mcp``, which is the call the
server makes, and compares its checks, statuses and fixes with what ``benchhand doctor --json`` prints on the
same machine.

``test_env_doctor_registered_with_generated_annotations`` is the registration half (bead bhn-ne1a): the server of
spec 014 lists ``env.doctor`` with the annotations its descriptor generates."""

from __future__ import annotations

import json
from collections.abc import Mapping
from dataclasses import replace
from pathlib import Path
from typing import Any

import pytest
from benchhand.cli import main
from benchhand.cli.edge import Edge, build_edge
from benchhand_core.middleware import Surface
from test_server_stdio import BUNDLED, Client, host

MakeEdge = Any


@pytest.fixture
def edge_environ(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Mapping[str, str]:
    """One machine for both surfaces: a PATH with a ``uv`` of the test's own, which ``main()`` reads from the process
    and the edge of ``make_edge`` from this mapping."""
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    uv = bin_dir / "uv"
    uv.write_text('#!/bin/sh\necho "uv 0.9.7"\n', encoding="utf-8")
    uv.chmod(0o755)
    monkeypatch.setenv("PATH", str(bin_dir))
    return {"PATH": str(bin_dir), "HOME": str(tmp_path)}


def _view(report: dict[str, Any]) -> dict[str, Any]:
    """What the two surfaces must agree on: each check whole, and the status; not the run's own time."""
    return {key: value for key, value in report.items() if key != "elapsed_ms"}


def test_doctor_json_and_the_mcp_tool_give_equal_checks_statuses_and_fixes(
    make_edge: MakeEdge, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    work = tmp_path / "work"
    work.mkdir(parents=True, exist_ok=True)
    (work / "benchhand.toml").write_text('[project]\ntitle = "Lamp"\n', encoding="utf-8")
    monkeypatch.chdir(work)
    with pytest.raises(SystemExit) as left:
        main(["doctor", "--json"])
    assert left.value.code == 1
    cli = json.loads(capsys.readouterr().out)

    edge: Edge = make_edge(["doctor"], uv=str(tmp_path / "bin" / "uv"))  # the uv main() finds on PATH
    mcp = edge.chain.call("env.doctor", b"{}", replace(edge.context(), surface=Surface.mcp))
    over_mcp = json.loads(mcp.model_dump_json(by_alias=True, exclude_none=True))

    assert _view(over_mcp["payload"]) == _view(cli["payload"])
    assert [(check["id"], check["status"], check.get("fix")) for check in over_mcp["payload"]["checks"]] == [
        (check["id"], check["status"], check.get("fix")) for check in cli["payload"]["checks"]
    ]
    assert (over_mcp["verdict"], over_mcp["findings"]) == (cli["verdict"], cli["findings"])


def test_env_doctor_registered_with_generated_annotations(tmp_path: Path) -> None:
    """``benchhand mcp`` lists ``env.doctor`` with the title, description and annotations of its descriptor in the
    bundled registry, which ``task contracts`` generates from ``contracts/env/doctor.tsp``: a read tool, idempotent,
    touching nothing outside the machine's own state."""
    work = tmp_path / "work"
    work.mkdir()
    client = Client(build_edge(None, host(work, tmp_path), server=True))
    tools = {tool["name"]: tool for tool in client.request("tools/list", {})["result"]["tools"]}
    assert client.end_input() == 0

    registry = json.loads((BUNDLED / "registry.json").read_text(encoding="utf-8"))
    descriptor = next(
        entry["descriptor"] for entry in registry["tools"] if entry["descriptor"]["name"] == "env.doctor"
    )
    listed = tools["env.doctor"]
    assert listed["annotations"] == {
        "readOnlyHint": True,
        "destructiveHint": False,
        "idempotentHint": True,
        "openWorldHint": False,
    }
    assert listed["annotations"] == {
        "readOnlyHint": descriptor["annotations"]["read_only"],
        "destructiveHint": descriptor["annotations"]["destructive"],
        "idempotentHint": descriptor["annotations"]["idempotent"],
        "openWorldHint": descriptor["annotations"]["open_world"],
    }
    assert (listed["title"], listed["description"]) == (descriptor["title"], descriptor["description"])
