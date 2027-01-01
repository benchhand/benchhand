# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""Release candidate 5 acceptance (docs/release/candidates.md): the M1 gate of design-v8.7 §14, "open one project",
run from installed wheels outside this checkout. The release gate runs it as `pytest -m rc5`.

The wheels are installed into a fresh venv, and a scripted stdio MCP client starts that venv's `benchhand mcp` in a
copy of `tests/fixtures/lamp-fdm` placed outside the checkout. It speaks JSON-RPC lines on the server's stdin and
stdout, as an agent host does:

- `initialize` gives the bootstrap instructions, and `tools/list` lists exactly the v8 `mcp` view, generated from
  the installed registry, each tool with the bundled schemas of the installed contracts;
- `project.open` on the copy is refused with `project.not_found` and the `init` call as its next action, then
  `project.open` with `init` binds the session and writes the project id to `benchhand.toml`;
- `flow.guide` gives the first stage, `ground`, with `env.doctor` as the next action; `record.read` returns a part's
  `part.toml` as written, with its sha256, and `env.doctor` reports; `record.write_decision` with `accepted` is
  refused with `decision.approval_missing` and writes no `design/` or `decisions/`;
- end of input ends the server with exit status 0, and nothing but protocol lines reached stdout.

The wheels come from tests/_rc_wheels.py: with BENCHHAND_RC_DIST set, the release's own. The client is
tests/_rc_mcp.py's. This is M1.7's smoke test: the M1 gate itself runs on the owner's gate-test record, in
tests/test_gate_m1.py.
"""

from __future__ import annotations

import hashlib
import json
import shutil
from pathlib import Path

import pytest
from _rc_mcp import INSTRUCTIONS, M1_TOOLS, Served, installed_contracts, v8_view
from _rc_wheels import ROOT, UV, install_wheels

LAMP_FDM = ROOT / "tests" / "fixtures" / "lamp-fdm"
PART = "parts/LMP-0001/part.toml"

pytestmark = [pytest.mark.wheel, pytest.mark.rc5, pytest.mark.skipif(UV is None, reason="needs uv")]


def test_the_installed_server_lists_the_tools_and_opens_a_copy_of_lamp_fdm(tmp_path: Path) -> None:
    """PR-justified: none; it builds and installs every wheel, so it runs with the `wheel` tests, outside PRs."""
    venv = install_wheels(tmp_path)
    contracts = installed_contracts(venv)
    project = tmp_path / "lamp-fdm"
    shutil.copytree(LAMP_FDM, project)
    project = project.resolve()
    served = Served(venv, tmp_path, tmp_path)
    try:
        tools = served.request("tools/list", {})["tools"]
        refused = served.call("project.open", {"folder": str(project)})
        opened = served.call("project.open", {"folder": str(project), "init": True})
        guide = served.call("flow.guide", {})
        part = served.call("record.read", {"path": PART})
        doctor = served.call("env.doctor", {})
        unapproved = served.call(
            "record.write_decision",
            {
                "op_id": "01JFZ8Q4K2M7N3P5R6S8T9V0WX",
                "title": "Use press-fit pivot pins",
                "status": "accepted",
            },
        )
        served.close()
    finally:
        served.kill()

    assert served.initialized["instructions"].startswith(INSTRUCTIONS)
    assert [tool["name"] for tool in tools] == v8_view(contracts)
    assert M1_TOOLS <= set(v8_view(contracts))
    by_name = {tool["name"]: tool for tool in tools}
    for name in ("project.open", "flow.guide", "record.read", "env.doctor"):
        bundled = json.loads((contracts / f"{name}.input.schema.json").read_text(encoding="utf-8"))
        assert by_name[name]["inputSchema"] == bundled, name
    assert by_name["record.read"]["annotations"]["readOnlyHint"] is True

    assert (refused["status"], [finding["code"] for finding in refused["findings"]]) == (
        "refused",
        ["project.not_found"],
    )
    assert (
        refused["findings"][0]["message"]
        == "benchhand.toml has no [project] id, so this folder isn't a project yet"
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
    data = (project / PART).read_bytes()
    assert part["payload"] == {
        "path": PART,
        "text": data.decode("utf-8"),
        "sha256": hashlib.sha256(data).hexdigest(),
        "total_size": len(data),
        "offset": 0,
        "length": len(data),
    }
    assert doctor["status"] == "ok"
    assert doctor["payload"]["benchhand_version"] != ""
    assert (unapproved["status"], [finding["code"] for finding in unapproved["findings"]]) == (
        "refused",
        ["decision.approval_missing"],
    )
    assert not (project / "design").exists() and not (project / "decisions").exists()
