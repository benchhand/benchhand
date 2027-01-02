# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""`benchhand install` from installed wheels (spec 009, FR-003; bead bhn-dvcjf.9): the registration it writes starts a
working server. The release gate runs it as `pytest -m wheel`, on Linux and macOS.

The wheels are installed into a fresh venv, and `install --harness claude-code --project <copy of lamp-fdm>` runs from
that venv with a home of its own. A scripted stdio MCP client then starts the program and arguments of the written
`.mcp.json` exactly as they are written, in a folder that isn't the project and with no `PATH` of the host's, and
speaks JSON-RPC lines as a host does: `tools/list` lists exactly the v8 `mcp` view of the installed registry, and
`project.open` opens the copy, which `--project` named. A second install changes nothing. A `.mcp.json` that isn't
JSON is refused untouched: the `--json` envelope on stdout holds the finding, whose subject names the file.

The wheels come from tests/_rc_wheels.py, the client is tests/_rc_mcp.py's.
"""

from __future__ import annotations

import json
import shutil
import subprocess
from pathlib import Path

import pytest
from _rc_mcp import Served, init_open, installed_contracts, v8_view
from _rc_wheels import ROOT, UV, install_wheels

LAMP_FDM = ROOT / "tests" / "fixtures" / "lamp-fdm"

pytestmark = [pytest.mark.wheel, pytest.mark.skipif(UV is None, reason="needs uv")]


def install(venv: Path, home: Path, *args: str) -> subprocess.CompletedProcess[str]:
    """The installed ``benchhand install``, run from outside the checkout with a home of its own."""
    environ = {"PATH": str(venv / "bin"), "HOME": str(home), "BENCHHAND_STATE_DIR": str(home / "state")}
    return subprocess.run(  # noqa: S603 - the installed console script, with fixed arguments
        [str(venv / "bin" / "benchhand"), "install", *args],
        cwd=home,
        env=environ,
        capture_output=True,
        text=True,
        check=False,
    )


def test_the_written_registration_starts_a_server_that_lists_the_tools_and_opens_the_project(
    tmp_path: Path,
) -> None:
    """PR-justified: none; it builds and installs every wheel, so it runs with the `wheel` tests, outside PRs."""
    venv = install_wheels(tmp_path)
    home = tmp_path / "home"
    home.mkdir()
    project = tmp_path / "lamp-fdm"
    shutil.copytree(LAMP_FDM, project)
    project = project.resolve()
    broken = tmp_path / "broken"
    broken.mkdir()
    (broken / "benchhand.toml").write_text("", encoding="utf-8")
    (broken / ".mcp.json").write_text("{not json", encoding="utf-8")

    first = install(venv, home, "--harness", "claude-code", "--project", str(project))
    written = (project / ".mcp.json").read_bytes()
    second = install(venv, home, "--harness", "claude-code", "--project", str(project))
    refused = install(venv, home, "--harness", "claude-code", "--project", str(broken.resolve()), "--json")

    assert (first.returncode, second.returncode) == (0, 0), first.stderr + second.stderr
    assert (project / ".mcp.json").read_bytes() == written
    registration = json.loads(written)["mcpServers"]["benchhand"]
    assert registration == {
        "command": str(venv / "bin" / "benchhand"),
        "args": ["mcp", "--project", str(project)],
    }
    envelope = json.loads(refused.stdout)
    assert refused.returncode == 1, refused.stderr
    assert (envelope["status"], [finding["code"] for finding in envelope["findings"]]) == (
        "refused",
        ["harness.config_unreadable"],
    )
    assert envelope["findings"][0]["subject"] == str(broken.resolve() / ".mcp.json")
    assert (broken / ".mcp.json").read_text(encoding="utf-8") == "{not json"

    served = Served(venv, tmp_path, home, command=[registration["command"], *registration["args"]])
    try:
        tools = served.request("tools/list", {})["tools"]
        opened = init_open(served.call, {"folder": str(project), "init": True})
        served.close()
    finally:
        served.kill()

    assert [tool["name"] for tool in tools] == v8_view(installed_contracts(venv))
    assert opened["status"] == "ok"
    assert (opened["payload"]["root"], opened["payload"]["source"]) == (str(project), "option")
