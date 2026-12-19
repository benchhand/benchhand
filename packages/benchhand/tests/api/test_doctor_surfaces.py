# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""``doctor --json`` and ``env.doctor`` over MCP give one report (spec 009, FR-026, SC-002; bead bhn-95yf).

The MCP server is spec 24's: this test calls the tool through ``Chain.call`` on surface ``mcp``, which is the call the
server makes, and compares its checks, statuses and fixes with what ``benchhand doctor --json`` prints on the
same machine."""

from __future__ import annotations

import json
from collections.abc import Mapping
from dataclasses import replace
from pathlib import Path
from typing import Any

import pytest
from benchhand.cli import main
from benchhand.cli.edge import Edge
from benchhand_core.middleware import Surface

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
    (work / "design").mkdir(parents=True)
    monkeypatch.chdir(work)
    with pytest.raises(SystemExit) as left:
        main(["doctor", "--json"])
    assert left.value.code == 1
    cli = json.loads(capsys.readouterr().out)

    edge: Edge = make_edge(["doctor"])
    mcp = edge.chain.call("env.doctor", b"{}", replace(edge.context(), surface=Surface.mcp))
    over_mcp = json.loads(mcp.model_dump_json(by_alias=True, exclude_none=True))

    assert _view(over_mcp["payload"]) == _view(cli["payload"])
    assert [(check["id"], check["status"], check.get("fix")) for check in over_mcp["payload"]["checks"]] == [
        (check["id"], check["status"], check.get("fix")) for check in cli["payload"]["checks"]
    ]
    assert (over_mcp["verdict"], over_mcp["findings"]) == (cli["verdict"], cli["findings"])
    assert cli["payload"]["status"] == "fail"  # the project has no product.yaml, so the FEA gate fails
