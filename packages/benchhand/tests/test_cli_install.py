# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""``benchhand install --harness X [--user|--project DIR] [--serve] [--dry-run]`` through Typer and the chain (spec 009, FR-003;
spec 41, FR-003; bead bhn-dvcjf.9). Each case runs the command on a scratch home and a copy of ``lamp-fdm``, and reads
what the host's configuration holds afterwards. The installed-wheel run, with a scripted MCP client started as the
registration says, is ``tests/test_acceptance_install.py``."""

from __future__ import annotations

import hashlib
import json
import os
import shutil
import sys
from collections.abc import Callable
from decimal import Decimal
from pathlib import Path
from types import MappingProxyType
from typing import Any

import pytest
from benchhand.cli import main
from benchhand.cli.app import app as cli_app
from benchhand.cli.edge import Edge
from benchhand_core.guide.bootstrap import BOOTSTRAP_MESSAGE, render_skill
from benchhand_core.harness import install_tool
from benchhand_core.harness.install_tool import harness_install_body
from benchhand_core.project import onepath
from benchhand_core.project.faults import fault_hook
from benchhand_core.tools import wiring
from repo_support import CHECKOUT
from typer.testing import CliRunner, Result

MakeEdge = Callable[..., Edge]
LAMP_FDM = CHECKOUT / "tests" / "fixtures" / "lamp-fdm"
BENCHHAND = str(Path(sys.executable).parent / "benchhand")
"""The program the registration holds: the ``benchhand`` beside the Python that runs these tests."""
SKILL = ".claude/skills/benchhand/SKILL.md"
"""Where Claude Code finds the bootstrap skill, below a project or the user's folder."""


@pytest.fixture
def edge_environ() -> dict[str, str]:
    """The environment of the edge's host, which a test may add a variable to before it builds the edge."""
    return {}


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
        "skill": {"file": f"~/lamp-fdm/{SKILL}", "change": "created"},
    }


def test_serve_registers_mcp_serve_which_doctor_passes_and_a_rerun_without_it_takes_back(
    project: Path, make_edge: MakeEdge
) -> None:
    """``--serve`` is the client-profile setting of ``benchhand mcp --serve`` (bead bhn-bwoeb): the registration
    ends with it, ``doctor`` passes it as install's own, and an install without it registers plain ``mcp`` again."""
    result, envelope = run(make_edge, "--harness", "claude-code", "--project", str(project), "--serve")
    served = {"command": BENCHHAND, "args": ["mcp", "--project", str(project), "--serve"]}
    written = json.loads((project / ".mcp.json").read_text(encoding="utf-8"))
    check = doctor_checks(make_edge)["host.claude_code_project"]["status"]
    _, again = run(make_edge, "--harness", "claude-code", "--project", str(project))

    assert (result.exit_code, envelope["payload"]["registration"]) == (0, served)
    assert written == {"mcpServers": {"benchhand": served}}
    assert check == "pass"
    assert (again["payload"]["change"], again["payload"]["registration"]) == ("updated", entry(project))


def test_a_user_install_with_serve_registers_mcp_serve(
    tmp_path: Path, project: Path, make_edge: MakeEdge
) -> None:
    result, envelope = run(make_edge, "--harness", "claude-code", "--user", "--serve")

    assert result.exit_code == 0
    assert envelope["payload"]["registration"] == {"command": BENCHHAND, "args": ["mcp", "--serve"]}
    assert doctor_checks(make_edge)["host.claude_code"]["status"] == "pass"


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


def test_pi_project_writes_dot_pi_mcp_json_and_says_the_project_needs_trust(
    project: Path, make_edge: MakeEdge
) -> None:
    """Pi reads ``.pi/mcp.json`` of a project, and only once the user trusts the project (Pi's docs/mcp.md): the
    registration is the same entry the other hosts get, there is no skill, and the result says what is left."""
    result, envelope = run(make_edge, "--harness", "pi", "--project", str(project))

    assert result.exit_code == 0
    assert json.loads((project / ".pi" / "mcp.json").read_text(encoding="utf-8")) == {
        "mcpServers": {"benchhand": entry(project)}
    }
    assert envelope["payload"] == {
        "harness": "pi",
        "config_file": "~/lamp-fdm/.pi/mcp.json",
        "change": "created",
        "dry_run": False,
        "registration": entry(project),
    }
    [action] = envelope["next_actions"]
    assert (action["tool"], action["needs_user"]) == ("env.doctor", True)
    assert "trust" in action["reason"]
    assert not (project / ".mcp.json").exists()
    assert not (project / ".claude").exists()


def test_pi_with_neither_option_registers_the_working_directory(project: Path, make_edge: MakeEdge) -> None:
    result, envelope = run(make_edge, "--harness", "pi")

    assert result.exit_code == 0
    assert envelope["payload"]["registration"] == entry(project)
    assert (project / ".pi" / "mcp.json").is_file()


def test_pi_user_writes_the_agent_directory_file_and_needs_no_trust(
    project: Path, tmp_path: Path, make_edge: MakeEdge
) -> None:
    result, envelope = run(make_edge, "--harness", "pi", "--user")

    assert result.exit_code == 0
    assert json.loads((tmp_path / ".pi" / "agent" / "mcp.json").read_text(encoding="utf-8")) == {
        "mcpServers": {"benchhand": {"command": BENCHHAND, "args": ["mcp"]}}
    }
    assert envelope["payload"]["config_file"] == "~/.pi/agent/mcp.json"
    assert envelope["next_actions"] == []
    assert not (project / ".pi").exists()


def test_pi_coding_agent_dir_moves_the_user_file_for_install_and_doctor(
    project: Path, tmp_path: Path, make_edge: MakeEdge, edge_environ: dict[str, str]
) -> None:
    moved = tmp_path / "pi-work"
    edge_environ["PI_CODING_AGENT_DIR"] = str(moved)

    result, envelope = run(make_edge, "--harness", "pi", "--user")

    assert result.exit_code == 0
    assert envelope["payload"]["config_file"] == "~/pi-work/mcp.json"
    assert not (tmp_path / ".pi").exists()
    assert doctor_checks(make_edge)["host.pi"]["status"] == "pass"


def test_a_relative_pi_coding_agent_dir_is_refused_and_writes_nothing(
    project: Path, tmp_path: Path, make_edge: MakeEdge, edge_environ: dict[str, str]
) -> None:
    edge_environ["PI_CODING_AGENT_DIR"] = "pi-work"

    result, envelope = run(make_edge, "--harness", "pi", "--user")

    assert result.exit_code == 1
    assert [finding["code"] for finding in envelope["findings"]] == ["harness.no_config_folder"]
    assert not (tmp_path / "pi-work").exists()


def test_a_rerun_keeps_the_env_an_agent_added_to_the_pi_entry(project: Path, make_edge: MakeEdge) -> None:
    """The agent install page adds ``env`` to the entry after the install; a second install keeps it."""
    run(make_edge, "--harness", "pi", "--project", str(project))
    written = json.loads((project / ".pi" / "mcp.json").read_text(encoding="utf-8"))
    written["mcpServers"]["benchhand"]["env"] = {"UV_PRERELEASE": "allow"}
    (project / ".pi" / "mcp.json").write_text(json.dumps(written), encoding="utf-8")

    result, envelope = run(make_edge, "--harness", "pi", "--project", str(project))

    assert (result.exit_code, envelope["payload"]["change"]) == (0, "unchanged")
    assert json.loads((project / ".pi" / "mcp.json").read_text(encoding="utf-8")) == written


def test_a_pi_dry_run_writes_nothing_and_has_no_next_action(project: Path, make_edge: MakeEdge) -> None:
    result, envelope = run(make_edge, "--harness", "pi", "--project", str(project), "--dry-run")

    assert result.exit_code == 0
    assert envelope["payload"]["dry_run"] is True
    assert envelope["next_actions"] == []
    assert not (project / ".pi").exists()


def test_a_linked_pi_configuration_is_refused_and_the_link_stays(
    project: Path, tmp_path: Path, make_edge: MakeEdge
) -> None:
    other = tmp_path / "other.json"
    other.write_text("{}", encoding="utf-8")
    (project / ".pi").mkdir()
    (project / ".pi" / "mcp.json").symlink_to(other)

    result, envelope = run(make_edge, "--harness", "pi", "--project", str(project))

    assert result.exit_code == 1
    assert [finding["code"] for finding in envelope["findings"]] == ["harness.config_linked"]
    assert other.read_text(encoding="utf-8") == "{}"


def test_a_linked_pi_folder_that_leaves_the_project_is_refused_and_the_outside_file_stays(
    project: Path, tmp_path: Path, make_edge: MakeEdge
) -> None:
    """``.pi`` itself linked to a shared Pi folder: the leaf-link check misses it, so the install would replace
    the remote ``benchhand`` entry of a file outside the project."""
    shared = tmp_path / "shared-pi"
    shared.mkdir()
    remote = {"mcpServers": {"benchhand": {"url": "https://example.com/mcp", "headers": {"X-Key": "k"}}}}
    (shared / "mcp.json").write_text(json.dumps(remote), encoding="utf-8")
    before = (shared / "mcp.json").read_bytes()
    (project / ".pi").symlink_to(shared, target_is_directory=True)

    result, envelope = run(make_edge, "--harness", "pi", "--project", str(project))

    assert result.exit_code == 1
    assert [finding["code"] for finding in envelope["findings"]] == ["harness.config_outside_project"]
    assert (shared / "mcp.json").read_bytes() == before
    assert sorted(path.name for path in shared.iterdir()) == ["mcp.json"]


def test_a_linked_pi_folder_is_planned_and_written_at_the_path_that_was_checked(
    project: Path, make_edge: MakeEdge, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The path the inside check resolved is the one ``plan_install`` gets, so planning and publishing can't
    follow the link to a second place."""
    (project / "pi-config").mkdir()
    (project / ".pi").symlink_to(project / "pi-config", target_is_directory=True)
    planned: list[Path] = []
    real = install_tool.plan_install

    def spy(path: Path, label: str, entry: dict[str, object], *rest: Any) -> Any:
        planned.append(path)
        return real(path, label, entry, *rest)

    monkeypatch.setattr(install_tool, "plan_install", spy)

    result, _ = run(make_edge, "--harness", "pi", "--project", str(project))

    assert result.exit_code == 0
    assert planned == [project / "pi-config" / "mcp.json"]
    assert (project / "pi-config" / "mcp.json").is_file()


def test_a_linked_pi_folder_that_stays_in_the_project_is_still_installed_into(
    project: Path, make_edge: MakeEdge
) -> None:
    (project / "pi-config").mkdir()
    (project / ".pi").symlink_to(project / "pi-config", target_is_directory=True)

    result, _ = run(make_edge, "--harness", "pi", "--project", str(project))

    assert result.exit_code == 0
    assert json.loads((project / "pi-config" / "mcp.json").read_text(encoding="utf-8")) == {
        "mcpServers": {"benchhand": entry(project)}
    }


def test_a_folder_that_is_no_project_is_refused_and_nothing_is_written(
    project: Path, tmp_path: Path, make_edge: MakeEdge
) -> None:
    other = tmp_path / "plain"
    other.mkdir()

    result, envelope = run(make_edge, "--harness", "claude-code", "--project", str(other))

    assert result.exit_code == 1
    assert [finding["code"] for finding in envelope["findings"]] == ["cli.project_required"]
    assert list(other.iterdir()) == []


def test_a_linked_configuration_is_refused_and_the_link_and_its_target_stay(
    project: Path, tmp_path: Path, make_edge: MakeEdge
) -> None:
    """A project's ``.mcp.json`` linked to another project's is that project's registration: install refuses it and
    leaves the link and the other project's bytes as they were."""
    other = tmp_path / "other"
    other.mkdir()
    (other / ".mcp.json").write_text(
        json.dumps({"mcpServers": {"benchhand": entry(other)}}), encoding="utf-8"
    )
    before = (other / ".mcp.json").read_bytes()
    (project / ".mcp.json").symlink_to(other / ".mcp.json")

    result, envelope = run(make_edge, "--harness", "claude-code", "--project", str(project))

    assert result.exit_code == 1
    assert [finding["code"] for finding in envelope["findings"]] == ["harness.config_linked"]
    assert "~/lamp-fdm/.mcp.json" in envelope["findings"][0]["message"]
    assert (project / ".mcp.json").readlink() == other / ".mcp.json"
    assert (other / ".mcp.json").read_bytes() == before


def test_a_dangling_linked_configuration_is_refused_and_its_target_is_not_created(
    project: Path, tmp_path: Path, make_edge: MakeEdge
) -> None:
    (project / ".mcp.json").symlink_to(tmp_path / "nowhere" / "mcp.json")

    result, envelope = run(make_edge, "--harness", "claude-code", "--project", str(project))

    assert result.exit_code == 1
    assert [finding["code"] for finding in envelope["findings"]] == ["harness.config_linked"]
    assert (project / ".mcp.json").readlink() == tmp_path / "nowhere" / "mcp.json"
    assert not (tmp_path / "nowhere").exists()


@pytest.mark.parametrize("harness", ["claude-code", "claude-desktop", "pi"])
def test_a_folder_that_holds_the_prototypes_layout_is_refused_and_registers_nothing(
    project: Path, tmp_path: Path, harness: str, capsys: pytest.CaptureFixture[str]
) -> None:
    """``benchhand mcp`` refuses a folder that holds ``design/`` with ``project.old_layout``, and so does the edge of
    ``install`` before it registers anything (M5.7 slice (f2)): exit 2, and no file of either host is written."""
    old = tmp_path / "old"
    (old / "design").mkdir(parents=True)
    (old / "benchhand.toml").write_text('[project]\ntitle = "Lamp"\n', encoding="utf-8")

    with pytest.raises(SystemExit) as stopped:
        main(["install", "--harness", harness, "--project", str(old), "--json"])

    envelope = json.loads(capsys.readouterr().out)
    assert stopped.value.code == 2
    assert "project.old_layout" in [finding["code"] for finding in envelope["findings"]]
    assert sorted(path.name for path in old.iterdir()) == ["benchhand.toml", "design"]
    assert not (tmp_path / ".claude.json").exists()
    assert not (tmp_path / ".config").exists()
    assert not (tmp_path / "Library").exists()


def test_claude_code_with_neither_option_registers_the_working_directory(
    project: Path, make_edge: MakeEdge
) -> None:
    result, envelope = run(make_edge, "--harness", "claude-code")

    assert result.exit_code == 0
    assert envelope["payload"]["registration"] == entry(project)
    assert json.loads((project / ".mcp.json").read_text(encoding="utf-8")) == {
        "mcpServers": {"benchhand": entry(project)}
    }


def test_a_remote_entry_is_made_a_command_and_the_removed_keys_are_named(
    project: Path, make_edge: MakeEdge
) -> None:
    """A ``benchhand`` entry with a remote ``type`` would keep the host on that transport: its remote keys go, its
    other keys and every other server stay, and doctor then passes it."""
    other = {"type": "http", "url": "https://example.invalid/mcp", "headers": {"X": "1"}}
    existing = {
        "mcpServers": {
            "benchhand": {
                "type": "sse",
                "url": "https://old.invalid/sse",
                "headers": {"A": "b"},
                "timeout": 5,
            },
            "other": other,
        }
    }
    (project / ".mcp.json").write_text(json.dumps(existing), encoding="utf-8")

    result, envelope = run(make_edge, "--harness", "claude-code", "--project", str(project))

    after = json.loads((project / ".mcp.json").read_text(encoding="utf-8"))
    assert result.exit_code == 0
    assert after == {"mcpServers": {"benchhand": {"timeout": 5, **entry(project)}, "other": other}}
    assert (envelope["payload"]["change"], envelope["payload"]["removed_keys"]) == (
        "updated",
        ["type", "url", "headers"],
    )
    assert doctor_checks(make_edge)["host.claude_code_project"]["status"] == "pass"


@pytest.mark.parametrize(
    "text",
    [
        pytest.param('{"limit": 1e400, "mcpServers": {}}', id="overflows-a-float"),
        pytest.param('{"limit": 1e-400, "mcpServers": {}}', id="underflows-to-zero"),
        pytest.param('{"limit": 1.0000000000000001, "mcpServers": {}}', id="rounds-to-another-float"),
        pytest.param('{"a": 1, "a": 2}', id="duplicate-key"),
        pytest.param('{"mcpServers": {"x": {"command": "x"}, "x": {"command": "y"}}}', id="duplicate-server"),
        pytest.param('{"limit": NaN}', id="nan"),
        pytest.param('{"limit": -Infinity}', id="infinity"),
    ],
)
def test_json_the_round_trip_cannot_keep_exactly_is_refused_untouched(
    project: Path, make_edge: MakeEdge, text: str
) -> None:
    (project / ".mcp.json").write_text(text, encoding="utf-8")

    result, envelope = run(make_edge, "--harness", "claude-code", "--project", str(project))

    assert result.exit_code == 1
    assert [finding["code"] for finding in envelope["findings"]] == ["harness.config_unreadable"]
    assert (project / ".mcp.json").read_text(encoding="utf-8") == text


def test_large_and_small_numbers_are_written_back_as_strict_json_with_the_same_value(
    project: Path, make_edge: MakeEdge
) -> None:
    text = '{"big": 1.7976931348623157e308, "small": 5e-324, "whole": 123456789012345678901234567890}'
    (project / ".mcp.json").write_text(text, encoding="utf-8")

    result, _ = run(make_edge, "--harness", "claude-code", "--project", str(project))

    def refuse(name: str) -> None:
        raise ValueError(name)

    def decoded(source: str) -> dict[str, Any]:
        return json.loads(source, parse_constant=refuse, parse_float=Decimal)

    after = decoded((project / ".mcp.json").read_text(encoding="utf-8"))
    assert result.exit_code == 0
    assert {key: after[key] for key in ("big", "small", "whole")} == decoded(text)


def test_an_explicit_null_entry_is_refused_untouched(project: Path, make_edge: MakeEdge) -> None:
    text = '{"mcpServers": {"benchhand": null}}'
    (project / ".mcp.json").write_text(text, encoding="utf-8")

    result, envelope = run(make_edge, "--harness", "claude-code", "--project", str(project))

    assert result.exit_code == 1
    assert [finding["code"] for finding in envelope["findings"]] == ["harness.config_unreadable"]
    assert (project / ".mcp.json").read_text(encoding="utf-8") == text


def test_an_entry_the_result_cannot_report_is_replaced_and_left_out_of_previous(
    project: Path, make_edge: MakeEdge
) -> None:
    """The result is checked before the write, so an earlier entry with an empty command, which a ``Registration``
    can't hold, is replaced and reported without ``previous``: nothing fails after the file is written."""
    (project / ".mcp.json").write_text('{"mcpServers": {"benchhand": {"command": ""}}}', encoding="utf-8")

    result, envelope = run(make_edge, "--harness", "claude-code", "--project", str(project))

    assert result.exit_code == 0
    assert (envelope["status"], envelope["payload"]["change"]) == ("ok", "updated")
    assert "previous" not in envelope["payload"]
    assert json.loads((project / ".mcp.json").read_text(encoding="utf-8")) == {
        "mcpServers": {"benchhand": entry(project)}
    }


def test_claude_config_dir_moves_the_user_file_for_install_and_doctor(
    project: Path, tmp_path: Path, make_edge: MakeEdge, edge_environ: dict[str, str]
) -> None:
    """Claude Code keeps ``.claude.json`` in ``CLAUDE_CONFIG_DIR`` when that is set (code.claude.com/docs/en/
    claude-directory): install writes that file alone, doctor checks it, and a project's file is still its
    ``.mcp.json``."""
    moved = tmp_path / "claude-work"
    moved.mkdir()
    edge_environ["CLAUDE_CONFIG_DIR"] = str(moved)
    home_text = json.dumps({"mcpServers": {"home-only": {"command": "h"}}})
    (tmp_path / ".claude.json").write_text(home_text, encoding="utf-8")
    (moved / ".claude.json").write_text(
        json.dumps({"mcpServers": {"work-only": {"command": "w"}}}), encoding="utf-8"
    )

    result, envelope = run(make_edge, "--harness", "claude-code", "--user")
    project_result, project_envelope = run(make_edge, "--harness", "claude-code", "--project", str(project))

    assert (result.exit_code, project_result.exit_code) == (0, 0)
    assert envelope["payload"]["config_file"] == "~/claude-work/.claude.json"
    assert json.loads((moved / ".claude.json").read_text(encoding="utf-8")) == {
        "mcpServers": {"work-only": {"command": "w"}, "benchhand": {"command": BENCHHAND, "args": ["mcp"]}}
    }
    assert (tmp_path / ".claude.json").read_text(encoding="utf-8") == home_text
    assert project_envelope["payload"]["config_file"] == "~/lamp-fdm/.mcp.json"
    checked = doctor_checks(make_edge)["host.claude_code"]
    assert (checked["status"], checked["facts"][0]) == (
        "pass",
        {"name": "file", "value": "~/claude-work/.claude.json"},
    )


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


def test_doctor_reports_an_unreadable_host_file_as_unknown_never_as_no_registration(
    project: Path, tmp_path: Path, make_edge: MakeEdge
) -> None:
    (tmp_path / ".claude.json").write_text("{broken", encoding="utf-8")

    checks = doctor_checks(make_edge)

    assert "host" not in checks
    assert (checks["host.claude_code"]["status"], checks["host.claude_code"]["facts"]) == (
        "unknown",
        [{"name": "file", "value": "~/.claude.json"}],
    )


def test_doctor_stamps_the_project_registration_it_read(project: Path, make_edge: MakeEdge) -> None:
    run(make_edge, "--harness", "claude-code", "--project", str(project))
    argv = ["doctor", "--json"]

    result = CliRunner().invoke(cli_app, argv, obj=make_edge(argv))

    inputs = json.loads(result.stdout)["provenance"]["inputs"]
    [stamped] = [item for item in inputs if item["path"] == ".mcp.json"]
    assert stamped["sha256"] == hashlib.sha256((project / ".mcp.json").read_bytes()).hexdigest()


def test_doctor_checks_the_pi_project_registration_and_stamps_the_file_it_read(
    project: Path, make_edge: MakeEdge
) -> None:
    run(make_edge, "--harness", "pi", "--project", str(project))
    assert doctor_checks(make_edge)["host.pi_project"]["status"] == "pass"

    argv = ["doctor", "--json"]
    result = CliRunner().invoke(cli_app, argv, obj=make_edge(argv))
    inputs = json.loads(result.stdout)["provenance"]["inputs"]
    [stamped] = [item for item in inputs if item["path"] == ".pi/mcp.json"]
    assert stamped["sha256"] == hashlib.sha256((project / ".pi" / "mcp.json").read_bytes()).hexdigest()

    moved = json.loads((project / ".pi" / "mcp.json").read_text(encoding="utf-8"))
    moved["mcpServers"]["benchhand"]["command"] = "/moved/venv/bin/benchhand"
    (project / ".pi" / "mcp.json").write_text(json.dumps(moved), encoding="utf-8")
    stale = doctor_checks(make_edge)["host.pi_project"]
    assert (stale["status"], stale["fix"]) == (
        "fail",
        "Run benchhand install --harness pi --project DIR, then restart the host.",
    )


def test_doctor_does_not_pass_a_pi_entry_that_is_disabled_and_install_keeps_the_flag(
    project: Path, make_edge: MakeEdge
) -> None:
    run(make_edge, "--harness", "pi", "--project", str(project))
    path = project / ".pi" / "mcp.json"
    disabled = json.loads(path.read_text(encoding="utf-8"))
    disabled["mcpServers"]["benchhand"]["enabled"] = False
    path.write_text(json.dumps(disabled), encoding="utf-8")

    result, envelope = run(make_edge, "--harness", "pi", "--project", str(project))

    assert (result.exit_code, envelope["payload"]["change"]) == (0, "unchanged")
    assert json.loads(path.read_text(encoding="utf-8")) == disabled
    check = doctor_checks(make_edge)["host.pi_project"]
    assert (check["status"], "/mcp" in check["fix"]) == ("fail", True)


def test_doctor_gives_unknown_for_an_unreadable_pi_project_file_and_never_passes_the_user_entry(
    project: Path, make_edge: MakeEdge
) -> None:
    run(make_edge, "--harness", "pi", "--user")
    assert doctor_checks(make_edge)["host.pi"]["status"] == "pass"
    (project / ".pi").mkdir()
    (project / ".pi" / "mcp.json").write_text("{broken", encoding="utf-8")

    checks = doctor_checks(make_edge)

    assert (checks["host.pi_project"]["status"], checks["host.pi"]["status"]) == ("unknown", "unknown")


def test_doctor_does_not_pass_a_disabled_pi_user_entry(
    project: Path, tmp_path: Path, make_edge: MakeEdge
) -> None:
    run(make_edge, "--harness", "pi", "--user")
    assert doctor_checks(make_edge)["host.pi"]["status"] == "pass"
    path = tmp_path / ".pi" / "agent" / "mcp.json"
    disabled = json.loads(path.read_text(encoding="utf-8"))
    disabled["mcpServers"]["benchhand"]["enabled"] = False
    path.write_text(json.dumps(disabled), encoding="utf-8")

    run(make_edge, "--harness", "pi", "--user")

    assert json.loads(path.read_text(encoding="utf-8")) == disabled
    check = doctor_checks(make_edge)["host.pi"]
    assert (check["status"], "/mcp" in check["fix"]) == ("fail", True)


def test_doctor_does_not_pass_an_enabled_pi_user_entry_that_the_project_disables(
    project: Path, make_edge: MakeEdge
) -> None:
    run(make_edge, "--harness", "pi", "--user")
    (project / ".pi").mkdir()
    (project / ".pi" / "mcp.json").write_text(
        json.dumps({"mcpServers": {"benchhand": {"enabled": False}}}), encoding="utf-8"
    )

    checks = doctor_checks(make_edge)

    assert checks["host.pi"]["status"] == "fail"
    assert "/mcp" in checks["host.pi"]["fix"]
    assert checks["host.pi_project"]["status"] == "fail"


def test_a_project_install_writes_the_bootstrap_skill_with_the_bootstrap_message(
    project: Path, make_edge: MakeEdge
) -> None:
    result, envelope = run(make_edge, "--harness", "claude-code", "--project", str(project))

    written = (project / SKILL).read_text(encoding="utf-8")
    assert result.exit_code == 0
    assert written == render_skill()
    assert BOOTSTRAP_MESSAGE in written
    assert envelope["payload"]["skill"] == {"file": f"~/lamp-fdm/{SKILL}", "change": "created"}


def test_a_user_install_writes_the_skill_to_the_users_skills_folder(
    project: Path, tmp_path: Path, make_edge: MakeEdge
) -> None:
    result, envelope = run(make_edge, "--harness", "claude-code", "--user")

    assert result.exit_code == 0
    assert (tmp_path / SKILL).read_text(encoding="utf-8") == render_skill()
    assert not (project / ".claude").exists()
    assert envelope["payload"]["skill"] == {"file": f"~/{SKILL}", "change": "created"}


def test_claude_config_dir_moves_the_users_skills_folder(
    project: Path, tmp_path: Path, make_edge: MakeEdge, edge_environ: dict[str, str]
) -> None:
    moved = tmp_path / "claude-work"
    edge_environ["CLAUDE_CONFIG_DIR"] = str(moved)

    result, envelope = run(make_edge, "--harness", "claude-code", "--user")

    assert result.exit_code == 0
    assert (moved / "skills" / "benchhand" / "SKILL.md").read_text(encoding="utf-8") == render_skill()
    assert not (tmp_path / ".claude").exists()
    assert envelope["payload"]["skill"]["file"] == "~/claude-work/skills/benchhand/SKILL.md"


def test_a_dry_run_lists_the_skill_and_writes_neither_it_nor_its_folders(
    project: Path, make_edge: MakeEdge
) -> None:
    options = ["--harness", "claude-code", "--project", str(project), "--dry-run"]
    result, envelope = run(make_edge, *options)
    argv = ["install", *options]
    text = CliRunner().invoke(cli_app, argv, obj=make_edge(argv))

    assert result.exit_code == 0
    assert envelope["payload"]["skill"] == {"file": f"~/lamp-fdm/{SKILL}", "change": "created"}
    assert envelope["payload"]["dry_run"] is True
    assert f"would create ~/lamp-fdm/{SKILL}: the bootstrap skill" in text.stdout
    assert not (project / ".claude").exists()


def test_a_rerun_replaces_only_the_skill_and_leaves_the_users_other_skills(
    project: Path, make_edge: MakeEdge
) -> None:
    other = project / ".claude" / "skills" / "mine" / "SKILL.md"
    other.parent.mkdir(parents=True)
    other.write_text("my own skill\n", encoding="utf-8")
    stale = project / SKILL
    stale.parent.mkdir(parents=True)
    stale.write_text("an old text\n", encoding="utf-8")

    result, envelope = run(make_edge, "--harness", "claude-code", "--project", str(project))
    again, again_envelope = run(make_edge, "--harness", "claude-code", "--project", str(project))

    assert (result.exit_code, envelope["payload"]["skill"]["change"]) == (0, "updated")
    assert stale.read_text(encoding="utf-8") == render_skill()
    assert other.read_text(encoding="utf-8") == "my own skill\n"
    assert sorted(path.name for path in (project / ".claude" / "skills").iterdir()) == ["benchhand", "mine"]
    assert sorted(path.name for path in stale.parent.iterdir()) == [".benchhand", "SKILL.md"]
    assert b"an old text\n" in _recovered_bytes(
        stale.parent
    )  # the replaced file stays in its slot (ADR-0026)
    assert (again.exit_code, again_envelope["payload"]["skill"]["change"]) == (0, "unchanged")


def test_claude_desktop_gets_no_skill(project: Path, tmp_path: Path, make_edge: MakeEdge) -> None:
    result, envelope = run(make_edge, "--harness", "claude-desktop")

    assert result.exit_code == 0
    assert "skill" not in envelope["payload"]
    assert not (tmp_path / ".claude").exists()


def test_a_linked_skill_file_is_refused_and_nothing_is_written(project: Path, make_edge: MakeEdge) -> None:
    target = project / "elsewhere.md"
    target.write_text("not ours\n", encoding="utf-8")
    (project / SKILL).parent.mkdir(parents=True)
    (project / SKILL).symlink_to(target)

    result, envelope = run(make_edge, "--harness", "claude-code", "--project", str(project))

    assert result.exit_code == 1
    assert [finding["code"] for finding in envelope["findings"]] == ["harness.config_linked"]
    assert target.read_text(encoding="utf-8") == "not ours\n"
    assert (project / SKILL).is_symlink()
    assert not (project / ".mcp.json").exists()


def test_a_claude_folder_linked_out_of_the_project_is_refused_and_nothing_is_written(
    project: Path, tmp_path: Path, make_edge: MakeEdge
) -> None:
    outside = tmp_path / "elsewhere"
    theirs = outside / "skills" / "benchhand" / "SKILL.md"
    theirs.parent.mkdir(parents=True)
    theirs.write_text("my hand-edited skill\n", encoding="utf-8")
    (project / ".claude").symlink_to(outside, target_is_directory=True)

    result, envelope = run(make_edge, "--harness", "claude-code", "--project", str(project))

    assert result.exit_code == 1
    assert [finding["code"] for finding in envelope["findings"]] == ["harness.config_linked"]
    assert theirs.read_text(encoding="utf-8") == "my hand-edited skill\n"
    assert [path.name for path in theirs.parent.iterdir()] == ["SKILL.md"]
    assert not (project / ".mcp.json").exists()


def test_an_editor_save_during_a_reinstall_stays_at_the_skill_or_in_recovery(
    project: Path, make_edge: MakeEdge, monkeypatch: pytest.MonkeyPatch
) -> None:
    skill = project / SKILL
    skill.parent.mkdir(parents=True)
    skill.write_text("an old text\n", encoding="utf-8")
    saved = b"the user's save, made while install runs\n"
    real = {"replace": os.replace, "rename": os.rename}
    saves: list[str] = []

    def saving(name: str) -> Callable[..., None]:
        def moved(source: Any, target: Any, *args: Any, **kwargs: Any) -> None:
            if "SKILL.md" in (Path(os.fsdecode(source)).name, Path(os.fsdecode(target)).name) and not saves:
                saves.append(name)  # an editor saves over the file once install has checked it
                skill.write_bytes(saved)
            real[name](source, target, *args, **kwargs)

        return moved

    monkeypatch.setattr(os, "replace", saving("replace"))
    monkeypatch.setattr(os, "rename", saving("rename"))

    result, envelope = run(make_edge, "--harness", "claude-code", "--project", str(project))

    assert saves
    assert [finding["code"] for finding in envelope["findings"]] == ["harness.config_changed"]
    assert "~/lamp-fdm/.mcp.json was written already" in envelope["reason"]  # the registration stays
    assert result.exit_code == 1
    kept = [path for path in project.rglob("*") if path.is_file() and path.read_bytes() == saved]
    assert kept, "the editor's save is neither at the skill nor in recovery"


def test_a_user_skill_folder_linked_out_of_the_skills_folder_is_refused(
    project: Path, tmp_path: Path, make_edge: MakeEdge
) -> None:
    outside = tmp_path / "elsewhere"
    outside.mkdir()
    (tmp_path / ".claude" / "skills").mkdir(parents=True)
    (tmp_path / ".claude" / "skills" / "benchhand").symlink_to(outside, target_is_directory=True)

    result, envelope = run(make_edge, "--harness", "claude-code", "--user")

    assert result.exit_code == 1
    assert [finding["code"] for finding in envelope["findings"]] == ["harness.config_linked"]
    assert list(outside.iterdir()) == []
    assert not (tmp_path / ".claude.json").exists()


def test_a_claude_folder_linked_inside_the_project_is_followed(project: Path, make_edge: MakeEdge) -> None:
    (project / "agents").mkdir()
    (project / ".claude").symlink_to(project / "agents", target_is_directory=True)

    result, _ = run(make_edge, "--harness", "claude-code", "--project", str(project))

    assert result.exit_code == 0
    written = project / "agents" / "skills" / "benchhand" / "SKILL.md"
    assert written.read_text(encoding="utf-8") == render_skill()


def _recovered_bytes(folder: Path) -> list[bytes]:
    """The bytes of every file under ``folder``'s ``.benchhand/recovered/``, the slots and kept names a write leaves."""
    return sorted(
        path.read_bytes() for path in (folder / ".benchhand" / "recovered").rglob("*") if path.is_file()
    )


def test_a_reinstall_over_a_hand_edited_skill_keeps_the_users_bytes(
    project: Path, make_edge: MakeEdge
) -> None:
    skill = project / SKILL
    skill.parent.mkdir(parents=True)
    edited = b"# my own notes on benchhand, written by hand\n"
    skill.write_bytes(edited)

    result, _ = run(make_edge, "--harness", "claude-code", "--project", str(project))

    assert result.exit_code == 0
    assert skill.read_text(encoding="utf-8") == render_skill()
    assert edited in _recovered_bytes(skill.parent)


def test_an_editor_save_through_an_open_descriptor_after_the_last_check_is_kept(
    project: Path, make_edge: MakeEdge
) -> None:
    skill = project / SKILL
    skill.parent.mkdir(parents=True)
    skill.write_text("an old text\n", encoding="utf-8")
    saved = b"the user's save, made after install's last check\n"
    with skill.open("r+b") as editor:  # the editor holds the file open from before install

        def save_late(name: str) -> None:
            if name == "goal.removed":  # the displaced file was checked; the plan is about to be retired
                editor.seek(0)
                editor.truncate()
                editor.write(saved)
                editor.flush()

        with fault_hook(save_late):
            run(make_edge, "--harness", "claude-code", "--project", str(project))

    assert skill.read_text(encoding="utf-8") == render_skill()
    assert saved in _recovered_bytes(skill.parent)


def test_a_save_through_a_descriptor_on_the_kept_name_survives_where_the_goal_is_linked(
    project: Path, make_edge: MakeEdge, monkeypatch: pytest.MonkeyPatch
) -> None:
    skill = project / SKILL
    skill.parent.mkdir(parents=True)
    # A file system with no no-replace rename installs the goal by a link, which keeps a second name of the goal.
    monkeypatch.setattr(onepath, "rename_new_at", lambda *_args, **_kwargs: False)
    replacement = b"an atomic editor save, replacing the pathname\n"
    late = b"a save through the descriptor opened before it\n"
    opened: list[Any] = []

    def save_twice(name: str) -> None:
        if name != "goal.linked":
            return
        handle = skill.open("r+b")  # the editor opens the installed file, which the kept name also links
        opened.append(handle)
        swap = skill.with_name("SKILL.md.swp")
        swap.write_bytes(replacement)
        # an atomic save: the pathname is a new file, the kept name the old one's last link
        os.replace(swap, skill)
        handle.seek(0)
        handle.truncate()
        handle.write(late)
        handle.flush()

    with fault_hook(save_twice):
        run(make_edge, "--harness", "claude-code", "--project", str(project))
    for handle in opened:
        handle.close()

    assert opened
    assert skill.read_bytes() == replacement
    assert late in _recovered_bytes(skill.parent)


def _kill_after_publishing(name: str) -> None:
    """Stand for the process dying where the write was: the skill is in place, and plan.json and its slot stay."""
    if name == "goal.removed":
        raise RuntimeError(name)


def test_a_retry_settles_a_write_a_kill_left_though_the_skill_already_holds_the_text(
    project: Path, make_edge: MakeEdge
) -> None:
    skill = project / SKILL
    skill.parent.mkdir(parents=True)
    skill.write_text("an old text\n", encoding="utf-8")
    argv = ["install", "--harness", "claude-code", "--project", str(project), "--json"]
    with fault_hook(_kill_after_publishing):
        interrupted = CliRunner().invoke(cli_app, argv, obj=make_edge(argv))
    assert interrupted.exit_code == 1
    assert skill.read_text(encoding="utf-8") == render_skill()
    assert onepath.pending_paths(skill.parent), "the kill must leave the plan"

    result, envelope = run(make_edge, "--harness", "claude-code", "--project", str(project))

    assert result.exit_code == 0
    assert envelope["payload"]["skill"]["change"] == "unchanged"
    assert onepath.pending_paths(skill.parent) == []
    assert b"an old text\n" in _recovered_bytes(skill.parent)  # the displaced file stays


def test_a_dry_run_settles_nothing_a_kill_left(project: Path, make_edge: MakeEdge) -> None:
    skill = project / SKILL
    skill.parent.mkdir(parents=True)
    skill.write_text("an old text\n", encoding="utf-8")
    argv = ["install", "--harness", "claude-code", "--project", str(project), "--json"]
    with fault_hook(_kill_after_publishing):
        CliRunner().invoke(cli_app, argv, obj=make_edge(argv))

    result, _ = run(make_edge, "--harness", "claude-code", "--project", str(project), "--dry-run")

    assert result.exit_code == 0
    assert len(onepath.pending_paths(skill.parent)) == 1
