# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""``benchhand install --harness X [--user|--project DIR] [--dry-run]`` through Typer and the chain (spec 009, FR-003;
spec 41, FR-003; bead bhn-dvcjf.9). Each case runs the command on a scratch home and a copy of ``lamp-fdm``, and reads
what the host's configuration holds afterwards. The installed-wheel run, with a scripted MCP client started as the
registration says, is ``tests/test_acceptance_install.py``."""

from __future__ import annotations

import json
import shutil
import sys
from collections.abc import Callable
from pathlib import Path
from types import MappingProxyType
from typing import Any

import pytest
from benchhand.cli.app import app as cli_app
from benchhand.cli.edge import Edge
from benchhand_core.harness.install_tool import harness_install_body
from benchhand_core.tools import wiring
from typer.testing import CliRunner, Result

MakeEdge = Callable[..., Edge]
LAMP_FDM = Path(__file__).resolve().parents[3] / "tests" / "fixtures" / "lamp-fdm"
BENCHHAND = str(Path(sys.executable).parent / "benchhand")
"""The program the registration holds: the ``benchhand`` beside the Python that runs these tests."""


@pytest.fixture
def project(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """A copy of ``lamp-fdm``, a v8 project, which is the working directory."""
    root = tmp_path / "lamp-fdm"
    shutil.copytree(LAMP_FDM, root)
    monkeypatch.chdir(root)
    return root.resolve()


def run(make_edge: MakeEdge, *args: str) -> tuple[Result, dict[str, Any]]:
    """The command with ``--json``, and its envelope."""
    argv = ["install", *args, "--json"]
    result = CliRunner().invoke(cli_app, argv, obj=make_edge(argv))
    return result, json.loads(result.stdout)


def entry(project: Path) -> dict[str, Any]:
    return {"command": BENCHHAND, "args": ["mcp", "--project", str(project)]}


def test_claude_code_project_writes_the_registration_that_starts_mcp_on_the_project(
    project: Path, make_edge: MakeEdge
) -> None:
    result, envelope = run(make_edge, "--harness", "claude-code", "--project", str(project))

    assert result.exit_code == 0
    assert json.loads((project / ".mcp.json").read_text(encoding="utf-8")) == {
        "mcpServers": {"benchhand": entry(project)}
    }
    assert envelope["payload"] == {
        "harness": "claude-code",
        "config_file": f"~/{project.relative_to(project.parent.resolve())}/.mcp.json",
        "change": "created",
        "dry_run": False,
        "registration": entry(project),
    }


def test_a_second_run_changes_nothing(project: Path, make_edge: MakeEdge) -> None:
    run(make_edge, "--harness", "claude-code", "--project", str(project))
    written = (project / ".mcp.json").read_bytes()

    result, envelope = run(make_edge, "--harness", "claude-code", "--project", str(project))

    assert (result.exit_code, envelope["payload"]["change"]) == (0, "unchanged")
    assert (project / ".mcp.json").read_bytes() == written
    assert [path.name for path in project.glob(".*.tmp")] == []


def test_the_merge_keeps_every_other_server_and_key_and_replaces_a_stale_entry(
    project: Path, make_edge: MakeEdge
) -> None:
    stale = {"command": "/old/venv/bin/benchhand", "args": ["mcp"], "env": {"A": "1"}, "timeout": 120000}
    existing = {
        "theme": "dark",
        "mcpServers": {
            "first": {"command": "npx", "args": ["-y", "first"]},
            "benchhand": stale,
            "last": {"type": "http", "url": "https://example.invalid/mcp"},
        },
    }
    (project / ".mcp.json").write_text(json.dumps(existing), encoding="utf-8")

    result, envelope = run(make_edge, "--harness", "claude-code", "--project", str(project))

    after = json.loads((project / ".mcp.json").read_text(encoding="utf-8"))
    assert result.exit_code == 0
    assert after == {
        "theme": "dark",
        "mcpServers": {
            "first": {"command": "npx", "args": ["-y", "first"]},
            "benchhand": {**entry(project), "env": {"A": "1"}, "timeout": 120000},
            "last": {"type": "http", "url": "https://example.invalid/mcp"},
        },
    }
    assert list(after["mcpServers"]) == ["first", "benchhand", "last"]
    assert envelope["payload"]["change"] == "updated"
    assert envelope["payload"]["previous"] == {"command": "/old/venv/bin/benchhand", "args": ["mcp"]}


@pytest.mark.parametrize(
    "text",
    [
        pytest.param("{not json", id="not-json"),
        pytest.param("", id="empty"),
        pytest.param("[1, 2]", id="not-an-object"),
        pytest.param('{"mcpServers": []}', id="servers-not-an-object"),
        pytest.param('{"mcpServers": {"benchhand": "x"}}', id="entry-not-an-object"),
    ],
)
def test_a_configuration_that_cannot_be_used_is_refused_untouched(
    project: Path, make_edge: MakeEdge, text: str
) -> None:
    (project / ".mcp.json").write_text(text, encoding="utf-8")

    result, envelope = run(make_edge, "--harness", "claude-code", "--project", str(project))

    assert result.exit_code == 1
    assert (envelope["status"], [finding["code"] for finding in envelope["findings"]]) == (
        "refused",
        ["harness.config_unreadable"],
    )
    assert ".mcp.json" in envelope["findings"][0]["message"]
    assert (project / ".mcp.json").read_text(encoding="utf-8") == text


def test_a_dry_run_reports_the_change_and_writes_nothing(project: Path, make_edge: MakeEdge) -> None:
    result, envelope = run(make_edge, "--harness", "claude-code", "--project", str(project), "--dry-run")

    assert result.exit_code == 0
    assert (envelope["payload"]["change"], envelope["payload"]["dry_run"]) == ("created", True)
    assert envelope["payload"]["registration"] == entry(project)
    assert not (project / ".mcp.json").exists()


def test_the_text_of_a_dry_run_says_what_would_change(project: Path, make_edge: MakeEdge) -> None:
    argv = ["install", "--harness", "claude-code", "--project", str(project), "--dry-run"]

    result = CliRunner().invoke(cli_app, argv, obj=make_edge(argv))

    assert result.exit_code == 0
    assert f"would create ~/lamp-fdm/.mcp.json: benchhand starts `{BENCHHAND} mcp --project ~/lamp-fdm`" in (
        result.stdout
    )


def test_claude_code_user_adds_the_entry_to_the_user_file_and_keeps_its_other_keys(
    project: Path, tmp_path: Path, make_edge: MakeEdge
) -> None:
    (tmp_path / ".claude.json").write_text(
        json.dumps({"numStartups": 7, "projects": {"/x": {"mcpServers": {}}}}), encoding="utf-8"
    )

    result, envelope = run(make_edge, "--harness", "claude-code", "--user")

    assert result.exit_code == 0
    assert json.loads((tmp_path / ".claude.json").read_text(encoding="utf-8")) == {
        "numStartups": 7,
        "projects": {"/x": {"mcpServers": {}}},
        "mcpServers": {"benchhand": {"command": BENCHHAND, "args": ["mcp"]}},
    }
    assert (envelope["payload"]["config_file"], envelope["payload"]["change"]) == (
        "~/.claude.json",
        "created",
    )


@pytest.mark.skipif(sys.platform == "win32", reason="the Linux and macOS paths of Claude Desktop")
def test_claude_desktop_writes_its_own_file_for_the_platform(
    project: Path, tmp_path: Path, make_edge: MakeEdge
) -> None:
    folder = "Library/Application Support/Claude" if sys.platform == "darwin" else ".config/Claude"

    result, envelope = run(make_edge, "--harness", "claude-desktop")

    assert result.exit_code == 0
    assert json.loads((tmp_path / folder / "claude_desktop_config.json").read_text(encoding="utf-8")) == {
        "mcpServers": {"benchhand": {"command": BENCHHAND, "args": ["mcp"]}}
    }
    assert envelope["payload"]["config_file"] == f"~/{folder}/claude_desktop_config.json"


def test_a_project_registration_of_claude_desktop_starts_the_server_on_the_project(
    project: Path, tmp_path: Path, make_edge: MakeEdge
) -> None:
    result, envelope = run(make_edge, "--harness", "claude-desktop", "--project", str(project))

    assert result.exit_code == 0
    assert envelope["payload"]["registration"] == entry(project)


def test_a_folder_that_is_no_project_is_refused_and_nothing_is_written(
    project: Path, tmp_path: Path, make_edge: MakeEdge
) -> None:
    other = tmp_path / "plain"
    other.mkdir()

    result, envelope = run(make_edge, "--harness", "claude-code", "--project", str(other))

    assert result.exit_code == 1
    assert [finding["code"] for finding in envelope["findings"]] == ["cli.project_required"]
    assert list(other.iterdir()) == []


def test_a_linked_configuration_is_written_where_the_link_points(
    project: Path, tmp_path: Path, make_edge: MakeEdge
) -> None:
    dotfiles = tmp_path / "dotfiles"
    dotfiles.mkdir()
    (dotfiles / "mcp.json").write_text('{"mcpServers": {}}', encoding="utf-8")
    (project / ".mcp.json").symlink_to(dotfiles / "mcp.json")

    result, _ = run(make_edge, "--harness", "claude-code", "--project", str(project))

    assert result.exit_code == 0
    assert (project / ".mcp.json").is_symlink()
    assert json.loads((dotfiles / "mcp.json").read_text(encoding="utf-8")) == {
        "mcpServers": {"benchhand": entry(project)}
    }


def test_no_installed_program_is_a_refusal_that_writes_nothing(project: Path, make_edge: MakeEdge) -> None:
    bodies = {**wiring.BODIES, "harness.install": lambda inputs: harness_install_body(inputs, lambda: None)}
    argv = ["install", "--harness", "claude-code", "--project", str(project), "--json"]

    result = CliRunner().invoke(cli_app, argv, obj=make_edge(argv, bodies=MappingProxyType(bodies)))

    envelope = json.loads(result.stdout)
    assert result.exit_code == 1
    assert [finding["code"] for finding in envelope["findings"]] == ["harness.executable_missing"]
    assert not (project / ".mcp.json").exists()


def doctor_checks(make_edge: MakeEdge) -> dict[str, dict[str, Any]]:
    argv = ["doctor", "--json"]
    result = CliRunner().invoke(cli_app, argv, obj=make_edge(argv))
    return {check["id"]: check for check in json.loads(result.stdout)["payload"]["checks"]}


def test_doctor_reports_a_registration_install_wrote_and_that_it_went_stale(
    project: Path, make_edge: MakeEdge
) -> None:
    assert doctor_checks(make_edge)["host"]["status"] == "skip"

    run(make_edge, "--harness", "claude-code", "--project", str(project))
    assert doctor_checks(make_edge)["host.claude_code_project"]["status"] == "pass"

    moved = json.loads((project / ".mcp.json").read_text(encoding="utf-8"))
    moved["mcpServers"]["benchhand"]["command"] = "/moved/venv/bin/benchhand"
    (project / ".mcp.json").write_text(json.dumps(moved), encoding="utf-8")
    stale = doctor_checks(make_edge)["host.claude_code_project"]
    assert (stale["status"], stale["required"], stale["fix"]) == (
        "fail",
        False,
        "Run benchhand install --harness claude-code --project DIR, then restart the host.",
    )
