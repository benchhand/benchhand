# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""``benchhand install --harness codex|opencode|kiro`` through Typer and the chain (bead bhn-spbi9), beside
``test_cli_install.py``'s Claude Code, Claude Desktop and Pi cases, which this file follows. Each case runs the
command on a scratch home and a copy of ``lamp-fdm``, and reads what the host's files hold afterwards."""

from __future__ import annotations

import json
import shutil
import sys
import tomllib
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest
from benchhand.cli.app import app as cli_app
from benchhand.cli.edge import Edge
from benchhand_core.guide.bootstrap import render_skill
from benchhand_core.project.faults import fault_hook
from repo_support import CHECKOUT
from typer.testing import CliRunner, Result

MakeEdge = Callable[..., Edge]
LAMP_FDM = CHECKOUT / "tests" / "fixtures" / "lamp-fdm"
BENCHHAND = str(Path(sys.executable).parent / "benchhand")
ROLES = [
    "cad-analyst",
    "cad-clerk",
    "cad-concept-designer",
    "cad-dfm-reviewer",
    "cad-mech-reviewer",
    "cad-part-designer",
    "cad-sourcing-researcher",
]
"""The roles the shipped flow names (``flow.toml``'s ``guides``), which ``test_agents`` checks against the flow."""


@pytest.fixture
def edge_environ() -> dict[str, str]:
    return {}


@pytest.fixture
def project(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """A copy of ``lamp-fdm``, a v8 project, which is the working directory."""
    root = tmp_path / "lamp-fdm"
    shutil.copytree(LAMP_FDM, root)
    monkeypatch.chdir(root)
    return root.resolve()


def run(make_edge: MakeEdge, *args: str) -> tuple[Result, dict[str, Any]]:
    argv = ["install", *args, "--json"]
    result = CliRunner().invoke(cli_app, argv, obj=make_edge(argv))
    return result, json.loads(result.stdout)


def doctor_checks(make_edge: MakeEdge) -> dict[str, dict[str, Any]]:
    argv = ["doctor", "--json"]
    result = CliRunner().invoke(cli_app, argv, obj=make_edge(argv))
    return {check["id"]: check for check in json.loads(result.stdout)["payload"]["checks"]}


def trust_project(home: Path, project: Path) -> None:
    """Mark ``project`` trusted in the user's Codex configuration, the record Codex needs to read its ``.codex``."""
    user = home / ".codex" / "config.toml"
    user.parent.mkdir(exist_ok=True)
    user.write_text(f'[projects."{project}"]\ntrust_level = "trusted"\n', encoding="utf-8")


def project_entry(project: Path) -> dict[str, Any]:
    return {"command": BENCHHAND, "args": ["mcp", "--project", str(project)]}


def read_json(path: Path) -> Any:
    return json.loads(path.read_text(encoding="utf-8"))


def files_below(folder: Path) -> list[str]:
    return sorted(path.name for path in folder.iterdir() if path.name != ".benchhand")


# --- Codex ---------------------------------------------------------------------------------------------------


def test_codex_project_writes_the_toml_table_with_the_120_second_timeouts(
    project: Path, make_edge: MakeEdge
) -> None:
    result, envelope = run(make_edge, "--harness", "codex", "--project", str(project))

    assert result.exit_code == 0
    assert tomllib.loads((project / ".codex" / "config.toml").read_text(encoding="utf-8")) == {
        "mcp_servers": {
            "benchhand": {
                "command": BENCHHAND,
                "args": ["mcp", "--project", str(project)],
                "startup_timeout_sec": 120,
                "tool_timeout_sec": 120,
            }
        }
    }
    payload = envelope["payload"]
    assert (payload["harness"], payload["config_file"], payload["change"]) == (
        "codex",
        "~/lamp-fdm/.codex/config.toml",
        "created",
    )
    assert payload["registration"] == project_entry(project)
    [action] = envelope["next_actions"]
    assert (action["tool"], action["needs_user"], "trusted" in action["reason"]) == ("env.doctor", True, True)


def test_codex_writes_the_skill_and_one_agent_file_for_each_role(project: Path, make_edge: MakeEdge) -> None:
    _, envelope = run(make_edge, "--harness", "codex", "--project", str(project))

    assert (project / ".agents" / "skills" / "benchhand" / "SKILL.md").read_text(encoding="utf-8") == (
        render_skill()
    )
    assert files_below(project / ".codex" / "agents") == [f"{role}.toml" for role in ROLES]
    designer = tomllib.loads((project / ".codex" / "agents" / "cad-part-designer.toml").read_text("utf-8"))
    assert sorted(designer) == ["description", "developer_instructions", "name"]
    assert designer["name"] == "cad-part-designer"
    assert 'Call `flow.guide` with `role` set to "cad-part-designer"' in designer["developer_instructions"]
    payload = envelope["payload"]
    assert payload["skill"] == {"file": "~/lamp-fdm/.agents/skills/benchhand/SKILL.md", "change": "created"}
    assert [agent["file"] for agent in payload["agents"]] == [
        f"~/lamp-fdm/.codex/agents/{role}.toml" for role in ROLES
    ]
    assert {agent["change"] for agent in payload["agents"]} == {"created"}


def test_codex_merge_keeps_comments_other_servers_and_larger_timeouts_and_folds_the_ms_alias(
    project: Path, make_edge: MakeEdge
) -> None:
    (project / ".codex").mkdir()
    existing = (
        '# my codex\nmodel = "x"\n\n[mcp_servers.other]\ncommand = "npx"  # keep\n\n'
        "[mcp_servers.benchhand]\n"
        'command = "/old/benchhand"\nargs = ["mcp"]\nurl = "https://old.invalid/mcp"\n'
        'bearer_token_env_var = "TOKEN"\nstartup_timeout_ms = 300000\ntool_timeout_sec = 30\nenv = { A = "1" }\n'
    )
    (project / ".codex" / "config.toml").write_text(existing, encoding="utf-8")

    result, envelope = run(make_edge, "--harness", "codex", "--project", str(project))

    text = (project / ".codex" / "config.toml").read_text(encoding="utf-8")
    after = tomllib.loads(text)
    assert result.exit_code == 0
    assert text.startswith('# my codex\nmodel = "x"\n\n[mcp_servers.other]\ncommand = "npx"  # keep\n')
    assert after["mcp_servers"]["other"] == {"command": "npx"}
    assert after["mcp_servers"]["benchhand"] == {
        "command": BENCHHAND,
        "args": ["mcp", "--project", str(project)],
        "startup_timeout_sec": 300,
        "tool_timeout_sec": 120,
        "env": {"A": "1"},
    }
    assert envelope["payload"]["change"] == "updated"
    assert envelope["payload"]["removed_keys"] == ["url", "bearer_token_env_var", "startup_timeout_ms"]
    assert envelope["payload"]["previous"] == {"command": "/old/benchhand", "args": ["mcp"]}


def test_codex_second_run_changes_nothing_in_any_file(project: Path, make_edge: MakeEdge) -> None:
    run(make_edge, "--harness", "codex", "--project", str(project))
    before = {
        path: path.read_bytes() for path in project.rglob("*") if path.is_file() and ".codex" in path.parts
    }

    result, envelope = run(make_edge, "--harness", "codex", "--project", str(project))

    assert result.exit_code == 0
    payload = envelope["payload"]
    assert payload["change"] == "unchanged"
    assert payload["skill"]["change"] == "unchanged"
    assert {agent["change"] for agent in payload["agents"]} == {"unchanged"}
    assert before == {
        path: path.read_bytes() for path in project.rglob("*") if path.is_file() and ".codex" in path.parts
    }


@pytest.mark.parametrize(
    "text",
    [
        pytest.param("[mcp_servers\ncommand =", id="not-toml"),
        pytest.param('mcp_servers = "x"\n', id="servers-not-a-table"),
        pytest.param("[mcp_servers]\nbenchhand = 3\n", id="entry-not-a-table"),
        pytest.param("[a]\nx = 1\n[a]\nx = 2\n", id="a-table-twice"),
    ],
)
def test_codex_configuration_that_cannot_be_used_is_refused_untouched(
    project: Path, make_edge: MakeEdge, text: str
) -> None:
    (project / ".codex").mkdir()
    (project / ".codex" / "config.toml").write_text(text, encoding="utf-8")

    result, envelope = run(make_edge, "--harness", "codex", "--project", str(project))

    assert result.exit_code == 1
    assert [finding["code"] for finding in envelope["findings"]] == ["harness.config_unreadable"]
    assert (project / ".codex" / "config.toml").read_text(encoding="utf-8") == text
    assert files_below(project / ".codex") == ["config.toml"]
    assert not (project / ".agents").exists()


def test_codex_home_moves_the_users_file_and_agents_and_a_relative_one_is_refused(
    project: Path, tmp_path: Path, make_edge: MakeEdge, edge_environ: dict[str, str]
) -> None:
    edge_environ["CODEX_HOME"] = str(tmp_path / "codex-work")

    result, envelope = run(make_edge, "--harness", "codex", "--user")

    assert result.exit_code == 0
    assert envelope["payload"]["config_file"] == "~/codex-work/config.toml"
    assert tomllib.loads((tmp_path / "codex-work" / "config.toml").read_text("utf-8"))["mcp_servers"] == {
        "benchhand": {
            "command": BENCHHAND,
            "args": ["mcp"],
            "startup_timeout_sec": 120,
            "tool_timeout_sec": 120,
        }
    }
    assert files_below(tmp_path / "codex-work" / "agents") == [f"{role}.toml" for role in ROLES]
    assert (tmp_path / ".agents" / "skills" / "benchhand" / "SKILL.md").is_file()
    assert envelope["next_actions"] == []
    assert not (tmp_path / ".codex").exists()

    edge_environ["CODEX_HOME"] = "relative"
    refused, refusal = run(make_edge, "--harness", "codex", "--user")
    assert refused.exit_code == 1
    assert [finding["code"] for finding in refusal["findings"]] == ["harness.no_config_folder"]


def test_codex_doctor_passes_the_install_and_fails_a_timeout_below_120_seconds(
    project: Path, tmp_path: Path, make_edge: MakeEdge
) -> None:
    trust_project(tmp_path, project)
    run(make_edge, "--harness", "codex", "--project", str(project))
    passed = doctor_checks(make_edge)["host.codex_project"]
    path = project / ".codex" / "config.toml"
    path.write_text(
        path.read_text("utf-8").replace("tool_timeout_sec = 120", "tool_timeout_sec = 60"), "utf-8"
    )
    short = doctor_checks(make_edge)["host.codex_project"]
    path.write_text(path.read_text("utf-8").replace("tool_timeout_sec = 60\n", ""), "utf-8")
    missing = doctor_checks(make_edge)["host.codex_project"]

    assert (passed["status"], passed["facts"][2:]) == (
        "pass",
        [
            {"name": "startup_timeout_sec", "value": "120.0"},
            {"name": "tool_timeout_sec", "value": "120.0"},
        ],
    )
    assert (short["status"], short["facts"][3]) == ("fail", {"name": "tool_timeout_sec", "value": "60.0"})
    assert "120 s" in short["reason"]
    assert (missing["status"], missing["facts"][3]) == ("fail", {"name": "tool_timeout_sec", "value": "60.0"})


def test_codex_doctor_takes_the_shorter_of_the_startup_alias_and_the_seconds(
    project: Path, make_edge: MakeEdge
) -> None:
    run(make_edge, "--harness", "codex", "--project", str(project))
    path = project / ".codex" / "config.toml"
    path.write_text(path.read_text("utf-8") + "startup_timeout_ms = 5000\n", "utf-8")

    check = doctor_checks(make_edge)["host.codex_project"]

    assert (check["status"], check["facts"][2]) == ("fail", {"name": "startup_timeout_sec", "value": "5.0"})


def test_codex_doctor_fails_a_disabled_entry_and_an_unreadable_file_is_unknown(
    project: Path, make_edge: MakeEdge
) -> None:
    run(make_edge, "--harness", "codex", "--project", str(project))
    path = project / ".codex" / "config.toml"
    path.write_text(path.read_text("utf-8") + "enabled = false\n", "utf-8")
    result, envelope = run(make_edge, "--harness", "codex", "--project", str(project))
    disabled = doctor_checks(make_edge)["host.codex_project"]
    path.write_text("[broken", "utf-8")
    unreadable = doctor_checks(make_edge)["host.codex_project"]

    assert (result.exit_code, envelope["payload"]["change"]) == (0, "unchanged")
    assert (disabled["status"], "enabled: false" in disabled["reason"]) == ("fail", True)
    assert (unreadable["status"], unreadable["facts"]) == (
        "unknown",
        [{"name": "file", "value": "~/lamp-fdm/.codex/config.toml"}],
    )


@pytest.mark.parametrize("command", [BENCHHAND, "/old/benchhand"])
def test_codex_merge_keeps_every_comment_of_a_key_it_does_not_change_and_the_folded_alias_comment(
    project: Path, make_edge: MakeEdge, command: str
) -> None:
    """Only the values that differ are set: an array that is already right keeps the comments inside it."""
    existing = (
        "# mine\n[mcp_servers.benchhand]\n"
        f'command = "{command}"  # the program\n'
        f'args = [\n  "mcp", # the verb\n  "--project", # the flag\n  "{project}", # the folder\n]\n'
        "startup_timeout_ms = 300000 # cold start budget\n"
        "tool_timeout_sec = 120 # tools may take long\n"
    )
    (project / ".codex").mkdir(exist_ok=True)
    (project / ".codex" / "config.toml").write_text(existing, encoding="utf-8")

    result, envelope = run(make_edge, "--harness", "codex", "--project", str(project))

    text = (project / ".codex" / "config.toml").read_text(encoding="utf-8")
    assert result.exit_code == 0
    assert envelope["payload"]["change"] == "updated"
    for comment in (
        "# mine",
        "# the program",
        "# the verb",
        "# the flag",
        "# the folder",
        "# tools may take long",
    ):
        assert comment in text
    assert "startup_timeout_sec = 300 # cold start budget" in text
    assert "startup_timeout_ms" not in text
    assert text.count("tool_timeout_sec") == 1
    assert tomllib.loads(text)["mcp_servers"]["benchhand"] == {
        "command": BENCHHAND,
        "args": ["mcp", "--project", str(project)],
        "startup_timeout_sec": 300,
        "tool_timeout_sec": 120,
    }


def test_codex_merge_keeps_the_comment_of_the_ms_alias_when_the_seconds_key_is_there_too(
    project: Path, make_edge: MakeEdge
) -> None:
    """Folding the alias into one key deletes ``startup_timeout_ms``; its comment stays, apart from the seconds
    key's inline one, and in the table, above a sub-table that follows."""
    (project / ".codex").mkdir(exist_ok=True)
    (project / ".codex" / "config.toml").write_text(
        "[mcp_servers.benchhand]\n"
        'command = "/old/benchhand"\n'
        "startup_timeout_sec = 300 # seconds\n"
        "startup_timeout_ms = 300000 # cold start budget\n"
        "tool_timeout_sec = 120\n\n"
        '[mcp_servers.benchhand.env]\nA = "1"\n',
        encoding="utf-8",
    )

    result, _ = run(make_edge, "--harness", "codex", "--project", str(project))

    text = (project / ".codex" / "config.toml").read_text(encoding="utf-8")
    entry = tomllib.loads(text)["mcp_servers"]["benchhand"]
    assert result.exit_code == 0
    assert text.count("startup_timeout_sec") == 1 and "startup_timeout_ms =" not in text
    assert "startup_timeout_sec = 300 # seconds\n" in text
    assert "cold start budget" in text
    assert text.index("cold start budget") < text.index("[mcp_servers.benchhand.env]")
    assert (entry["startup_timeout_sec"], entry["env"]) == (300, {"A": "1"})


def test_codex_merge_of_a_registration_that_is_right_changes_not_one_byte(
    project: Path, make_edge: MakeEdge
) -> None:
    (project / ".codex").mkdir()
    existing = (
        "[mcp_servers.benchhand]\n"
        f'command = "{BENCHHAND}" # a\n'
        f'args = [\n  "mcp", # b\n  "--project", "{project}", # c\n]\n'
        "startup_timeout_sec = 200.0 # d\ntool_timeout_sec = 120 # e\n"
    )
    (project / ".codex" / "config.toml").write_text(existing, encoding="utf-8")

    result, envelope = run(make_edge, "--harness", "codex", "--project", str(project))

    assert result.exit_code == 0
    assert envelope["payload"]["change"] == "unchanged"
    assert (project / ".codex" / "config.toml").read_text(encoding="utf-8") == existing


@pytest.mark.parametrize("value", ["nan", "inf", "-inf"])
@pytest.mark.parametrize("key", ["startup_timeout_sec", "tool_timeout_sec", "startup_timeout_ms"])
def test_codex_doctor_fails_a_timeout_that_is_not_a_finite_number(
    project: Path, make_edge: MakeEdge, key: str, value: str
) -> None:
    run(make_edge, "--harness", "codex", "--project", str(project))
    path = project / ".codex" / "config.toml"
    kept = [line for line in path.read_text("utf-8").splitlines() if not line.startswith(f"{key} =")]
    path.write_text("\n".join([*kept, f"{key} = {value}", ""]), "utf-8")
    check = doctor_checks(make_edge)["host.codex_project"]

    assert check["status"] == "fail"
    assert "invalid" in check["reason"]


def test_codex_install_replaces_a_timeout_that_is_not_a_finite_number(
    project: Path, tmp_path: Path, make_edge: MakeEdge
) -> None:
    trust_project(tmp_path, project)
    (project / ".codex").mkdir()
    (project / ".codex" / "config.toml").write_text(
        "[mcp_servers.benchhand]\nstartup_timeout_sec = nan\ntool_timeout_sec = inf\n", encoding="utf-8"
    )

    result, _ = run(make_edge, "--harness", "codex", "--project", str(project))

    entry = tomllib.loads((project / ".codex" / "config.toml").read_text("utf-8"))["mcp_servers"]["benchhand"]
    assert result.exit_code == 0
    assert (entry["startup_timeout_sec"], entry["tool_timeout_sec"]) == (120, 120)
    assert doctor_checks(make_edge)["host.codex_project"]["status"] == "pass"


def test_codex_doctor_passes_a_startup_alias_in_milliseconds_alone(
    project: Path, tmp_path: Path, make_edge: MakeEdge
) -> None:
    """``startup_timeout_ms`` is the alias of the seconds key, so with no seconds key the alias is the timeout."""
    trust_project(tmp_path, project)
    run(make_edge, "--harness", "codex", "--project", str(project))
    path = project / ".codex" / "config.toml"
    path.write_text(
        path.read_text("utf-8").replace("startup_timeout_sec = 120\n", "") + "startup_timeout_ms = 120000\n",
        "utf-8",
    )

    check = doctor_checks(make_edge)["host.codex_project"]

    assert (check["status"], check["facts"][2]) == ("pass", {"name": "startup_timeout_sec", "value": "120.0"})


def test_codex_doctor_does_not_pass_a_project_the_user_marked_untrusted(
    project: Path, tmp_path: Path, make_edge: MakeEdge
) -> None:
    """Codex reads ``.codex/config.toml`` of a trusted project only."""
    run(make_edge, "--harness", "codex", "--project", str(project))
    user = tmp_path / ".codex" / "config.toml"
    user.parent.mkdir()
    user.write_text(f'[projects."{project}"]\ntrust_level = "untrusted"\n', encoding="utf-8")
    untrusted = doctor_checks(make_edge)["host.codex_project"]
    user.write_text(f'[projects."{project}"]\ntrust_level = "trusted"\n', encoding="utf-8")
    trusted = doctor_checks(make_edge)["host.codex_project"]
    user.write_text(f'[projects."{project.parent}"]\ntrust_level = "untrusted"\n', encoding="utf-8")
    other = doctor_checks(make_edge)["host.codex_project"]
    user.write_text("[projects", encoding="utf-8")
    unreadable = doctor_checks(make_edge)["host.codex_project"]

    assert untrusted["status"] == "fail"
    assert "untrusted" in untrusted["reason"] and "trust" in untrusted["fix"]
    assert trusted["status"] == "pass"
    assert other["status"] == "unknown"  # another folder's trust level is not this project's
    assert unreadable["status"] == "unknown"


@pytest.mark.parametrize("record", [None, "[projects", '[projects."/elsewhere"]\ntrust_level = "trusted"\n'])
def test_codex_doctor_gives_unknown_for_a_project_with_no_trust_record(
    project: Path, tmp_path: Path, make_edge: MakeEdge, record: str | None
) -> None:
    """A valid registration under a fresh ``CODEX_HOME``, or one whose record names no trust for this project, isn't
    credited: Codex reads the project's ``.codex/config.toml`` only when it is trusted."""
    run(make_edge, "--harness", "codex", "--project", str(project))
    if record is not None:
        user = tmp_path / ".codex" / "config.toml"
        user.parent.mkdir(exist_ok=True)
        user.write_text(record, encoding="utf-8")

    check = doctor_checks(make_edge)["host.codex_project"]

    assert check["status"] == "unknown"
    assert "trust" in check["reason"]


# --- OpenCode ------------------------------------------------------------------------------------------------


def test_opencode_project_writes_mcp_servers_with_one_command_array_and_no_timeout(
    project: Path, make_edge: MakeEdge
) -> None:
    result, envelope = run(make_edge, "--harness", "opencode", "--project", str(project))

    assert result.exit_code == 0
    assert read_json(project / "opencode.json") == {
        "mcp": {
            "servers": {
                "benchhand": {"type": "local", "command": [BENCHHAND, "mcp", "--project", str(project)]}
            }
        }
    }
    payload = envelope["payload"]
    assert (payload["config_file"], payload["change"]) == ("~/lamp-fdm/opencode.json", "created")
    assert payload["registration"] == project_entry(project)
    assert envelope["next_actions"] == []


def test_opencode_writes_the_skill_and_a_markdown_agent_for_each_role(
    project: Path, make_edge: MakeEdge
) -> None:
    _, envelope = run(make_edge, "--harness", "opencode", "--project", str(project))

    assert (project / ".opencode" / "skills" / "benchhand" / "SKILL.md").read_text("utf-8") == render_skill()
    assert files_below(project / ".opencode" / "agents") == [f"{role}.md" for role in ROLES]
    reviewer = (project / ".opencode" / "agents" / "cad-dfm-reviewer.md").read_text("utf-8")
    assert reviewer.startswith(
        '---\ndescription: "Challenges declared manufacturing routes with scoped capability and evidence. '
        'Read-only."\nmode: subagent\npermissions:\n  - action: edit\n    resource: "*"\n    effect: deny\n'
        '  - action: shell\n    resource: "*"\n    effect: deny\n---\n\nYou are the cad-dfm-reviewer role'
    )
    designer = (project / ".opencode" / "agents" / "cad-part-designer.md").read_text("utf-8")
    assert "permissions:" not in designer
    assert envelope["payload"]["skill"]["file"] == "~/lamp-fdm/.opencode/skills/benchhand/SKILL.md"
    assert len(envelope["payload"]["agents"]) == 7


def test_opencode_user_writes_below_the_config_folder(
    project: Path, tmp_path: Path, make_edge: MakeEdge
) -> None:
    result, envelope = run(make_edge, "--harness", "opencode", "--user")

    base = tmp_path / ".config" / "opencode"
    assert result.exit_code == 0
    assert read_json(base / "opencode.json") == {
        "mcp": {"servers": {"benchhand": {"type": "local", "command": [BENCHHAND, "mcp"]}}}
    }
    assert (base / "skills" / "benchhand" / "SKILL.md").is_file()
    assert files_below(base / "agents") == [f"{role}.md" for role in ROLES]
    assert envelope["payload"]["config_file"] == "~/.config/opencode/opencode.json"
    assert not (project / ".opencode").exists()


def test_opencode_merge_keeps_other_keys_and_servers_and_turns_a_remote_entry_into_a_command(
    project: Path, make_edge: MakeEdge
) -> None:
    existing = {
        "$schema": "https://opencode.ai/config.json",
        "model": "x/y",
        "mcp": {
            "timeout": {"startup": 45000},
            "servers": {
                "other": {"type": "remote", "url": "https://example.invalid/mcp"},
                "benchhand": {
                    "type": "remote",
                    "url": "https://old.invalid/mcp",
                    "headers": {"A": "b"},
                    "environment": {"K": "v"},
                },
            },
        },
    }
    (project / "opencode.json").write_text(json.dumps(existing), encoding="utf-8")

    result, envelope = run(make_edge, "--harness", "opencode", "--project", str(project))

    assert result.exit_code == 0
    assert read_json(project / "opencode.json") == {
        "$schema": "https://opencode.ai/config.json",
        "model": "x/y",
        "mcp": {
            "timeout": {"startup": 45000},
            "servers": {
                "other": {"type": "remote", "url": "https://example.invalid/mcp"},
                "benchhand": {
                    "type": "local",
                    "environment": {"K": "v"},
                    "command": [BENCHHAND, "mcp", "--project", str(project)],
                },
            },
        },
    }
    assert envelope["payload"]["removed_keys"] == ["url", "headers"]
    assert "previous" not in envelope["payload"]


def test_opencode_refuses_a_folder_that_has_an_opencode_jsonc_and_writes_nothing(
    project: Path, make_edge: MakeEdge
) -> None:
    (project / "opencode.jsonc").write_text('{\n  // mine\n  "model": "x/y",\n}\n', encoding="utf-8")

    result, envelope = run(make_edge, "--harness", "opencode", "--project", str(project))

    assert result.exit_code == 1
    assert [finding["code"] for finding in envelope["findings"]] == ["harness.config_unreadable"]
    assert "opencode.jsonc" in envelope["findings"][0]["message"]
    assert not (project / "opencode.json").exists()
    assert not (project / ".opencode").exists()


def test_opencode_doctor_checks_the_startup_timeout_of_the_entry_then_the_files_then_the_default(
    project: Path, make_edge: MakeEdge
) -> None:
    run(make_edge, "--harness", "opencode", "--project", str(project))
    path = project / "opencode.json"
    base = read_json(path)

    def set_both_timeouts(document: dict[str, Any]) -> None:
        document["mcp"]["timeout"] = {"startup": 10000}
        document["mcp"]["servers"]["benchhand"]["timeout"] = {"startup": 60000}

    def checked(change: Callable[[dict[str, Any]], None]) -> dict[str, Any]:
        document = json.loads(json.dumps(base))
        change(document)
        path.write_text(json.dumps(document), encoding="utf-8")
        return doctor_checks(make_edge)["host.opencode_project"]

    default = checked(lambda d: None)
    shared_short = checked(lambda d: d["mcp"].update(timeout={"startup": 10000}))
    own_overrides_short = checked(set_both_timeouts)
    own_short = checked(lambda d: d["mcp"]["servers"]["benchhand"].update(timeout={"startup": 1000}))
    not_a_number = checked(lambda d: d["mcp"]["servers"]["benchhand"].update(timeout={"startup": "45s"}))

    assert (default["status"], default["facts"][2]) == (
        "pass",
        {"name": "startup_timeout_ms", "value": "30000"},
    )
    assert (shared_short["status"], shared_short["facts"][2]["value"]) == ("fail", "10000")
    assert (own_overrides_short["status"], own_overrides_short["facts"][2]["value"]) == ("pass", "60000")
    assert (own_short["status"], own_short["facts"][2]["value"]) == ("fail", "1000")
    assert (not_a_number["status"], not_a_number["facts"][2]["value"]) == ("fail", "invalid")
    assert "30 s" in own_short["reason"]


def test_opencode_doctor_fails_a_disabled_entry_and_a_command_that_is_not_an_array(
    project: Path, make_edge: MakeEdge
) -> None:
    run(make_edge, "--harness", "opencode", "--project", str(project))
    path = project / "opencode.json"
    document = read_json(path)
    document["mcp"]["servers"]["benchhand"]["disabled"] = True
    path.write_text(json.dumps(document), encoding="utf-8")
    result, envelope = run(make_edge, "--harness", "opencode", "--project", str(project))
    disabled = doctor_checks(make_edge)["host.opencode_project"]
    document["mcp"]["servers"]["benchhand"] = {"type": "local", "command": BENCHHAND}
    path.write_text(json.dumps(document), encoding="utf-8")
    string = doctor_checks(make_edge)["host.opencode_project"]

    assert (result.exit_code, envelope["payload"]["change"]) == (0, "unchanged")
    assert (disabled["status"], "disabled: true" in disabled["reason"]) == ("fail", True)
    assert string["status"] == "fail"


def opencode_override(project: Path, name: str, text: str) -> None:
    (project / name).parent.mkdir(parents=True, exist_ok=True)
    (project / name).write_text(text, encoding="utf-8")


def test_opencode_doctor_fails_a_user_entry_that_a_projects_opencode_jsonc_disables(
    project: Path, make_edge: MakeEdge
) -> None:
    """OpenCode reads ``opencode.jsonc`` as it reads ``opencode.json``; the project's file wins over the user's."""
    run(make_edge, "--harness", "opencode", "--user")
    assert doctor_checks(make_edge)["host.opencode"]["status"] == "pass"
    off = {
        "mcp": {"servers": {"benchhand": {"type": "local", "command": [BENCHHAND, "mcp"], "disabled": True}}}
    }
    opencode_override(project, "opencode.jsonc", json.dumps(off))

    checks = doctor_checks(make_edge)

    assert checks["host.opencode"]["status"] == "fail"
    assert "disabled: true" in checks["host.opencode"]["reason"]
    assert "opencode.jsonc" in checks["host.opencode"]["reason"]
    assert checks["host.opencode_project"]["status"] == "fail"


@pytest.mark.parametrize(
    "text",
    [
        pytest.param('{\n  // keep it off here\n"mcp": {}\n}\n', id="line-comment"),
        pytest.param('{"mcp": {},}', id="trailing-comma"),
        pytest.param("{,}", id="lone-comma"),
        pytest.param(
            '{\n"mcp": { // comment\r"servers": {"benchhand": {"type": "local", "command": ["x"], '
            '"disabled": true}}\n}\n}',
            id="comment-ended-by-a-bare-cr",
        ),
    ],
)
def test_opencode_doctor_cannot_verify_a_jsonc_file_that_is_not_strict_json_and_is_never_credited(
    project: Path, make_edge: MakeEdge, text: str
) -> None:
    """Doctor reads OpenCode's files with the standard JSON parser only: a file with comments or trailing commas, or
    that a hand-made reader could mistake for another object, is ``unknown`` and never a pass, for the user's row
    and the project's."""
    run(make_edge, "--harness", "opencode", "--user")
    run(make_edge, "--harness", "opencode", "--project", str(project))
    opencode_override(project, "opencode.jsonc", text)

    checks = doctor_checks(make_edge)

    for row in ("host.opencode", "host.opencode_project"):
        assert checks[row]["status"] == "unknown"
        assert "JSONC" in checks[row]["reason"]
        assert "opencode.jsonc" in checks[row]["reason"]


def test_opencode_doctor_fails_a_user_entry_that_a_project_entry_replaces_with_another_command(
    project: Path, make_edge: MakeEdge
) -> None:
    """The project's server object replaces the user's whole, so a stale command there is what OpenCode starts."""
    run(make_edge, "--harness", "opencode", "--user")
    opencode_override(
        project,
        "opencode.json",
        json.dumps(
            {"mcp": {"servers": {"benchhand": {"type": "local", "command": ["/moved/benchhand", "mcp"]}}}}
        ),
    )

    checks = doctor_checks(make_edge)

    assert checks["host.opencode"]["status"] == "fail"
    assert "opencode.json" in checks["host.opencode"]["reason"]
    assert {"name": "effective_file", "value": "~/lamp-fdm/opencode.json"} in checks["host.opencode"]["facts"]
    assert checks["host.opencode_project"]["status"] == "fail"


def test_opencode_doctor_passes_a_user_entry_that_a_projects_own_valid_entry_replaces(
    project: Path, make_edge: MakeEdge
) -> None:
    run(make_edge, "--harness", "opencode", "--user")
    run(make_edge, "--harness", "opencode", "--project", str(project))

    checks = doctor_checks(make_edge)

    assert (checks["host.opencode"]["status"], checks["host.opencode_project"]["status"]) == ("pass", "pass")


def test_opencode_doctor_fails_a_project_entry_that_the_dot_opencode_folder_or_the_system_file_disables(
    project: Path, make_edge: MakeEdge
) -> None:
    """A file in a ``.opencode`` folder overrides every direct file."""
    run(make_edge, "--harness", "opencode", "--project", str(project))
    opencode_override(
        project,
        ".opencode/opencode.jsonc",
        json.dumps(
            {
                "mcp": {
                    "servers": {
                        "benchhand": {"type": "local", "command": [BENCHHAND, "mcp"], "disabled": True}
                    }
                }
            }
        ),
    )

    check = doctor_checks(make_edge)["host.opencode_project"]

    assert check["status"] == "fail"
    assert ".opencode/opencode.jsonc" in check["reason"]


def test_opencode_doctor_is_unknown_when_a_file_that_can_override_cannot_be_read(
    project: Path, make_edge: MakeEdge
) -> None:
    run(make_edge, "--harness", "opencode", "--user")
    opencode_override(project, "opencode.jsonc", '{"mcp": ')

    checks = doctor_checks(make_edge)

    assert checks["host.opencode"]["status"] == "unknown"
    assert "opencode.jsonc" in checks["host.opencode"]["reason"]


def test_opencode_doctor_is_unknown_when_json_and_jsonc_of_one_folder_disagree_on_the_entry(
    project: Path, make_edge: MakeEdge
) -> None:
    """The docs name no order between the two files of one folder, so which entry wins can't be told."""
    run(make_edge, "--harness", "opencode", "--project", str(project))
    opencode_override(
        project,
        "opencode.jsonc",
        json.dumps(
            {"mcp": {"servers": {"benchhand": {"type": "local", "command": ["/moved/benchhand", "mcp"]}}}}
        ),
    )

    check = doctor_checks(make_edge)["host.opencode_project"]

    assert check["status"] == "unknown"


def test_opencode_follows_xdg_config_home_for_install_and_doctor_and_not_the_inactive_home_file(
    project: Path, tmp_path: Path, make_edge: MakeEdge, edge_environ: dict[str, str]
) -> None:
    run(make_edge, "--harness", "opencode", "--user")  # the good file of the home folder
    assert doctor_checks(make_edge)["host.opencode"]["status"] == "pass"
    edge_environ["XDG_CONFIG_HOME"] = str(tmp_path / "xdg")

    inactive = doctor_checks(make_edge)
    result, envelope = run(make_edge, "--harness", "opencode", "--user")

    base = tmp_path / "xdg" / "opencode"
    assert "host.opencode" not in inactive  # OpenCode no longer reads ~/.config/opencode
    assert result.exit_code == 0
    assert envelope["payload"]["config_file"] == "~/xdg/opencode/opencode.json"
    assert read_json(base / "opencode.json")["mcp"]["servers"]["benchhand"]["command"] == [BENCHHAND, "mcp"]
    assert (base / "skills" / "benchhand" / "SKILL.md").is_file()
    assert files_below(base / "agents") == [f"{role}.md" for role in ROLES]
    assert doctor_checks(make_edge)["host.opencode"]["status"] == "pass"
    edge_environ["XDG_CONFIG_HOME"] = "relative"
    refused, refusal = run(make_edge, "--harness", "opencode", "--user")
    assert (refused.exit_code, [each["code"] for each in refusal["findings"]]) == (
        1,
        ["harness.no_config_folder"],
    )


@pytest.mark.parametrize("own", [None, True, 45000.5, 0, -1, "45s", [], {"startup": None}, {"startup": True}])
def test_opencode_doctor_fails_a_server_timeout_that_is_not_a_positive_whole_number_of_milliseconds(
    project: Path, make_edge: MakeEdge, own: object
) -> None:
    run(make_edge, "--harness", "opencode", "--project", str(project))
    path = project / "opencode.json"
    document = read_json(path)
    document["mcp"]["servers"]["benchhand"]["timeout"] = own
    path.write_text(json.dumps(document), encoding="utf-8")

    check = doctor_checks(make_edge)["host.opencode_project"]

    assert check["status"] == "fail"
    assert {"name": "startup_timeout_ms", "value": "invalid"} in check["facts"]


@pytest.mark.parametrize("shared", [None, True, "45s", [], {"startup": None}, {"startup": 0}])
def test_opencode_doctor_fails_a_shared_timeout_that_is_not_a_positive_whole_number_of_milliseconds(
    project: Path, make_edge: MakeEdge, shared: object
) -> None:
    run(make_edge, "--harness", "opencode", "--project", str(project))
    path = project / "opencode.json"
    document = read_json(path)
    document["mcp"]["timeout"] = shared
    path.write_text(json.dumps(document), encoding="utf-8")

    assert doctor_checks(make_edge)["host.opencode_project"]["status"] == "fail"


def test_opencode_doctor_takes_the_startup_timeout_from_the_highest_file_that_sets_it(
    project: Path, make_edge: MakeEdge
) -> None:
    run(make_edge, "--harness", "opencode", "--user")
    run(make_edge, "--harness", "opencode", "--project", str(project))
    user = Path(project.parent / ".config" / "opencode" / "opencode.json")
    document = read_json(user)
    document["mcp"]["timeout"] = {"startup": 5000}
    user.write_text(json.dumps(document), encoding="utf-8")
    short = doctor_checks(make_edge)["host.opencode_project"]
    opencode_override(project, "opencode.jsonc", '{"mcp": {"timeout": {"startup": 60000}}}')
    longer = doctor_checks(make_edge)["host.opencode_project"]

    assert (short["status"], short["facts"][2]["value"]) == ("fail", "5000")
    assert (longer["status"], longer["facts"][2]["value"]) == ("pass", "60000")


def test_opencode_doctor_gives_unknown_when_one_folders_json_and_jsonc_set_different_shared_timeouts(
    project: Path, make_edge: MakeEdge
) -> None:
    """A registration with no timeout of its own takes ``mcp.timeout.startup``; two files of one folder that set it
    differently have no documented order, so neither value can be credited."""
    run(make_edge, "--harness", "opencode", "--project", str(project))
    document = read_json(project / "opencode.json")
    document["mcp"]["timeout"] = {"startup": 5000}
    (project / "opencode.json").write_text(json.dumps(document), encoding="utf-8")
    opencode_override(project, "opencode.jsonc", '{"mcp": {"timeout": {"startup": 60000}}}')

    check = doctor_checks(make_edge)["host.opencode_project"]

    assert check["status"] == "unknown"
    assert "opencode.jsonc" in check["reason"]
    assert {"name": "startup_timeout_ms", "value": "unknown"} in check["facts"]


def test_opencode_doctor_still_fails_a_short_timeout_both_files_of_a_folder_agree_on_or_that_a_later_folder_settles(
    project: Path, make_edge: MakeEdge
) -> None:
    run(make_edge, "--harness", "opencode", "--project", str(project))
    document = read_json(project / "opencode.json")
    document["mcp"]["timeout"] = {"startup": 5000}
    (project / "opencode.json").write_text(json.dumps(document), encoding="utf-8")
    opencode_override(project, "opencode.jsonc", json.dumps({"mcp": {"timeout": {"startup": 5000}}}))
    same = doctor_checks(make_edge)["host.opencode_project"]
    (project / "opencode.jsonc").write_text('{"mcp": {"timeout": {"startup": 60000}}}', encoding="utf-8")
    dot = project / ".opencode"
    dot.mkdir(exist_ok=True)
    (dot / "opencode.json").write_text('{"mcp": {"timeout": {"startup": 40000}}}', encoding="utf-8")
    settled = doctor_checks(make_edge)["host.opencode_project"]

    assert (same["status"], same["facts"][2]["value"]) == ("fail", "5000")
    assert (settled["status"], settled["facts"][2]["value"]) == ("pass", "40000")


# --- Kiro ----------------------------------------------------------------------------------------------------


def test_kiro_project_writes_mcp_json_skill_and_a_json_agent_for_each_role(
    project: Path, make_edge: MakeEdge
) -> None:
    result, envelope = run(make_edge, "--harness", "kiro", "--project", str(project))

    assert result.exit_code == 0
    assert read_json(project / ".kiro" / "settings" / "mcp.json") == {
        "mcpServers": {"benchhand": project_entry(project)}
    }
    assert (project / ".kiro" / "skills" / "benchhand" / "SKILL.md").read_text("utf-8") == render_skill()
    assert files_below(project / ".kiro" / "agents") == [f"{role}.json" for role in ROLES]
    reviewer = read_json(project / ".kiro" / "agents" / "cad-sourcing-researcher.json")
    assert reviewer["name"] == "cad-sourcing-researcher"
    assert reviewer["mcpServers"] == {"benchhand": project_entry(project)}
    assert reviewer["tools"] == ["read", "web", "@benchhand"]
    assert read_json(project / ".kiro" / "agents" / "cad-part-designer.json")["tools"] == [
        "read",
        "write",
        "shell",
        "@benchhand",
    ]
    assert read_json(project / ".kiro" / "agents" / "cad-mech-reviewer.json")["tools"] == [
        "read",
        "@benchhand",
    ]
    payload = envelope["payload"]
    assert payload["config_file"] == "~/lamp-fdm/.kiro/settings/mcp.json"
    assert payload["agents"][0] == {"file": "~/lamp-fdm/.kiro/agents/cad-analyst.json", "change": "created"}
    assert envelope["next_actions"] == []


def test_kiro_user_writes_below_the_users_kiro_folder(
    project: Path, tmp_path: Path, make_edge: MakeEdge
) -> None:
    result, envelope = run(make_edge, "--harness", "kiro", "--user")

    assert result.exit_code == 0
    assert read_json(tmp_path / ".kiro" / "settings" / "mcp.json") == {
        "mcpServers": {"benchhand": {"command": BENCHHAND, "args": ["mcp"]}}
    }
    assert (tmp_path / ".kiro" / "skills" / "benchhand" / "SKILL.md").is_file()
    assert files_below(tmp_path / ".kiro" / "agents") == [f"{role}.json" for role in ROLES]
    assert envelope["payload"]["skill"]["file"] == "~/.kiro/skills/benchhand/SKILL.md"
    assert not (project / ".kiro").exists()


def test_kiro_merge_keeps_other_servers_and_removes_remote_keys(project: Path, make_edge: MakeEdge) -> None:
    (project / ".kiro" / "settings").mkdir(parents=True)
    existing = {
        "mcpServers": {
            "fetch": {"command": "uvx", "args": ["mcp-server-fetch"], "autoApprove": ["*"]},
            "benchhand": {
                "url": "https://old.invalid/mcp",
                "headers": {"A": "b"},
                "oauth": {"mode": "browser"},
                "oauthScopes": ["x"],
                "disabledTools": ["t"],
            },
        }
    }
    (project / ".kiro" / "settings" / "mcp.json").write_text(json.dumps(existing), encoding="utf-8")

    result, envelope = run(make_edge, "--harness", "kiro", "--project", str(project))

    assert result.exit_code == 0
    assert read_json(project / ".kiro" / "settings" / "mcp.json") == {
        "mcpServers": {
            "fetch": existing["mcpServers"]["fetch"],
            "benchhand": {"disabledTools": ["t"], **project_entry(project)},
        }
    }
    assert envelope["payload"]["removed_keys"] == ["url", "headers", "oauth", "oauthScopes"]
    assert doctor_checks(make_edge)["host.kiro_project"]["status"] == "pass"


def test_kiro_doctor_passes_fails_a_stale_command_and_a_disabled_entry(
    project: Path, make_edge: MakeEdge
) -> None:
    run(make_edge, "--harness", "kiro", "--project", str(project))
    path = project / ".kiro" / "settings" / "mcp.json"
    passed = doctor_checks(make_edge)["host.kiro_project"]
    document = read_json(path)
    document["mcpServers"]["benchhand"]["disabled"] = True
    path.write_text(json.dumps(document), encoding="utf-8")
    disabled = doctor_checks(make_edge)["host.kiro_project"]
    document["mcpServers"]["benchhand"] = {"command": "/moved/benchhand", "args": ["mcp"]}
    path.write_text(json.dumps(document), encoding="utf-8")
    stale = doctor_checks(make_edge)["host.kiro_project"]

    assert passed["status"] == "pass"
    assert (disabled["status"], "disabled: true" in disabled["reason"]) == ("fail", True)
    assert (stale["status"], stale["fix"]) == (
        "fail",
        "Run benchhand install --harness kiro --project DIR, then restart the host.",
    )


def test_a_user_entry_that_the_projects_file_disables_does_not_pass_for_kiro_codex_and_opencode(
    project: Path, make_edge: MakeEdge
) -> None:
    for host in ("kiro", "codex", "opencode"):
        run(make_edge, "--harness", host, "--user")
    (project / ".kiro" / "settings").mkdir(parents=True)
    (project / ".kiro" / "settings" / "mcp.json").write_text(
        json.dumps({"mcpServers": {"benchhand": {"disabled": True}}}), encoding="utf-8"
    )
    (project / ".codex").mkdir()
    (project / ".codex" / "config.toml").write_text(
        "[mcp_servers.benchhand]\nenabled = false\n", encoding="utf-8"
    )
    (project / "opencode.json").write_text(
        json.dumps({"mcp": {"servers": {"benchhand": {"disabled": True}}}}), encoding="utf-8"
    )

    checks = doctor_checks(make_edge)

    assert {name: checks[name]["status"] for name in ("host.kiro", "host.codex", "host.opencode")} == {
        "host.kiro": "fail",
        "host.codex": "fail",
        "host.opencode": "fail",
    }


def test_an_unreadable_project_file_leaves_the_user_entry_unknown_not_passed(
    project: Path, make_edge: MakeEdge
) -> None:
    run(make_edge, "--harness", "kiro", "--user")
    assert doctor_checks(make_edge)["host.kiro"]["status"] == "pass"
    (project / ".kiro" / "settings").mkdir(parents=True)
    (project / ".kiro" / "settings" / "mcp.json").write_text("{broken", encoding="utf-8")

    checks = doctor_checks(make_edge)

    assert (checks["host.kiro_project"]["status"], checks["host.kiro"]["status"]) == ("unknown", "unknown")


# --- every new host ------------------------------------------------------------------------------------------


@pytest.mark.parametrize("host", ["codex", "opencode", "kiro"])
def test_neither_option_registers_the_working_directory_and_a_dry_run_reports_without_next_action(
    project: Path, make_edge: MakeEdge, host: str
) -> None:
    dry, dry_envelope = run(make_edge, "--harness", host, "--dry-run")
    result, envelope = run(make_edge, "--harness", host)

    assert dry.exit_code == 0
    assert (dry_envelope["payload"]["dry_run"], dry_envelope["payload"]["change"]) == (True, "created")
    assert len(dry_envelope["payload"]["agents"]) == 7
    assert dry_envelope["next_actions"] == []
    assert result.exit_code == 0
    assert envelope["payload"]["registration"] == project_entry(project)


@pytest.mark.parametrize("host", ["codex", "opencode", "kiro"])
def test_a_dry_run_leaves_the_project_as_it_was(project: Path, make_edge: MakeEdge, host: str) -> None:
    """The call's own audit line goes under ``.benchhand``; nothing else changes."""

    def listing() -> list[Path]:
        return sorted(path for path in project.rglob("*") if ".benchhand" not in path.parts)

    before = listing()

    result, _ = run(make_edge, "--harness", host, "--project", str(project), "--dry-run")

    assert result.exit_code == 0
    assert listing() == before


@pytest.mark.parametrize(
    ("host", "folder"),
    [pytest.param("codex", ".codex", id="codex"), pytest.param("kiro", ".kiro", id="kiro")],
)
def test_a_host_folder_that_is_a_link_out_of_the_project_is_refused_and_nothing_outside_is_written(
    project: Path, tmp_path: Path, make_edge: MakeEdge, host: str, folder: str
) -> None:
    shared = tmp_path / "shared"
    (shared / "settings").mkdir(parents=True)
    (project / folder).symlink_to(shared, target_is_directory=True)

    result, envelope = run(make_edge, "--harness", host, "--project", str(project))

    assert result.exit_code == 1
    assert [finding["code"] for finding in envelope["findings"]] == ["harness.config_outside_project"]
    assert [path for path in shared.rglob("*") if path.is_file()] == []


def test_an_agents_folder_that_is_a_link_out_of_the_project_is_refused_before_anything_is_written(
    project: Path, tmp_path: Path, make_edge: MakeEdge
) -> None:
    """The registration's folder is inside; the agents folder, planned with it, is not: nothing is written, the
    registration file included."""
    shared = tmp_path / "shared-agents"
    shared.mkdir()
    (project / ".kiro").mkdir()
    (project / ".kiro" / "agents").symlink_to(shared, target_is_directory=True)

    result, envelope = run(make_edge, "--harness", "kiro", "--project", str(project))

    assert result.exit_code == 1
    assert [finding["code"] for finding in envelope["findings"]] == ["harness.config_linked"]
    assert list(shared.iterdir()) == []
    assert not (project / ".kiro" / "settings").exists()


def test_a_linked_agent_file_is_refused_and_its_target_stays(
    project: Path, tmp_path: Path, make_edge: MakeEdge
) -> None:
    other = tmp_path / "mine.md"
    other.write_text("mine", encoding="utf-8")
    (project / ".opencode" / "agents").mkdir(parents=True)
    (project / ".opencode" / "agents" / "cad-clerk.md").symlink_to(other)

    result, envelope = run(make_edge, "--harness", "opencode", "--project", str(project))

    assert result.exit_code == 1
    assert [finding["code"] for finding in envelope["findings"]] == ["harness.config_linked"]
    assert other.read_text(encoding="utf-8") == "mine"
    assert not (project / "opencode.json").exists()


AGENT_FILES = {
    "codex": (".codex/agents", "cad-clerk.toml"),
    "opencode": (".opencode/agents", "cad-clerk.md"),
    "kiro": (".kiro/agents", "cad-clerk.json"),
}
"""One agent profile of each host, and the folder it lies in below the project."""


def recovered_bytes(folder: Path) -> list[bytes]:
    """The bytes of every file under ``folder``'s ``.benchhand/recovered/``, the slots a write keeps."""
    return [path.read_bytes() for path in (folder / ".benchhand" / "recovered").rglob("*") if path.is_file()]


def project_files(project: Path) -> dict[Path, bytes]:
    """Every file below the project but the call's own ``.benchhand`` at its root, with its bytes."""
    return {
        path: path.read_bytes()
        for path in project.rglob("*")
        if path.is_file() and ".benchhand" not in path.relative_to(project).parts[:1]
    }


@pytest.mark.parametrize("host", ["codex", "opencode", "kiro"])
def test_a_profile_that_differs_from_what_install_wrote_is_refused_until_force_and_then_kept_in_recovery(
    project: Path, make_edge: MakeEdge, host: str
) -> None:
    folder, name = AGENT_FILES[host]
    run(make_edge, "--harness", host, "--project", str(project))
    profile = project / folder / name
    edited = profile.read_bytes() + b"\nmy own rule\n"
    profile.write_bytes(edited)
    before = project_files(project)

    refused, refusal = run(make_edge, "--harness", host, "--project", str(project), "--serve")
    dry, dry_refusal = run(make_edge, "--harness", host, "--project", str(project), "--serve", "--dry-run")

    assert refused.exit_code == 1
    [finding] = refusal["findings"]
    assert finding["code"] == "harness.profile_edited"
    assert f"{folder}/{name}" in finding["message"]
    assert "--force" in finding["action"]
    assert (dry.exit_code, [each["code"] for each in dry_refusal["findings"]]) == (
        1,
        ["harness.profile_edited"],
    )
    assert project_files(project) == before  # the registration, with --serve, was not written either

    forced, envelope = run(make_edge, "--harness", host, "--project", str(project), "--serve", "--force")

    assert forced.exit_code == 0
    assert profile.read_bytes() != edited
    assert edited in recovered_bytes(profile.parent)
    [replaced] = [each for each in envelope["findings"] if each["code"] == "harness.profile_replaced"]
    assert f"{folder}/{name}" in replaced["message"]
    assert ".benchhand/recovered" in replaced["message"]
    again, second = run(make_edge, "--harness", host, "--project", str(project), "--serve")
    assert again.exit_code == 0
    assert {agent["change"] for agent in second["payload"]["agents"]} == {"unchanged"}


class Killed(Exception):  # noqa: N818 (a stand-in for a kill, not an error)
    """Stops the install where a kill would."""


@pytest.mark.parametrize(
    ("point", "nth", "later"),
    [("profiles.written", 1, []), ("plan.synced", 4, []), ("plan.synced", 4, ["--serve"])],
)
def test_a_kill_after_the_profiles_and_before_their_record_leaves_unedited_profiles_to_replace_and_edited_ones_refused(
    project: Path, make_edge: MakeEdge, point: str, nth: int, later: list[str]
) -> None:
    """Kiro's profile carries the registration, so ``--serve`` rewrites every profile. The kill comes after they are
    written and before ``profiles.json`` is, or, for the second case, after three of the seven (the skill is
    unchanged, so the first four ``plan.synced`` are profile writes): the record then names the text of the install
    before it as well, and no profile of the user's is refused as edited, whether the next install asks for the
    plain registration again or for ``--serve`` once more."""
    folder, name = AGENT_FILES["kiro"]
    run(make_edge, "--harness", "kiro", "--project", str(project))
    profile = project / folder / name
    plain = profile.read_bytes()

    seen: list[str] = []

    def kill(reached: str) -> None:
        seen.append(reached)
        if reached == point and seen.count(point) == nth:
            raise Killed

    argv = ["install", "--harness", "kiro", "--project", str(project), "--serve", "--json"]
    with fault_hook(kill):
        killed = CliRunner().invoke(cli_app, argv, obj=make_edge(argv))
    assert killed.exit_code == 1
    assert seen.count(point) == nth  # the kill came at the point asked for
    served = profile.read_bytes()
    assert served != plain  # cad-clerk, the first profile, was written already

    again, envelope = run(make_edge, "--harness", "kiro", "--project", str(project), *later)  # unedited files

    assert again.exit_code == 0
    assert [each["code"] for each in envelope.get("findings", [])] == []
    assert profile.read_bytes() == (served if later else plain)
    assert (served in recovered_bytes(profile.parent)) is not bool(later)

    edited = profile.read_bytes() + b"\nmy own rule\n"
    profile.write_bytes(edited)
    before = project_files(project)
    refused, refusal = run(make_edge, "--harness", "kiro", "--project", str(project), "--serve")

    assert [each["code"] for each in refusal["findings"]] == ["harness.profile_edited"]
    assert refused.exit_code == 1
    assert project_files(project) == before


@pytest.mark.parametrize("host", ["codex", "opencode", "kiro"])
def test_force_claims_no_replacement_when_an_editor_restores_the_generated_bytes_before_the_write(
    project: Path, make_edge: MakeEdge, host: str
) -> None:
    folder, name = AGENT_FILES[host]
    run(make_edge, "--harness", host, "--project", str(project))
    profile = project / folder / name
    generated = profile.read_bytes()
    profile.write_bytes(generated + b"\nmy own rule\n")

    def restore(point: str) -> None:
        if point == "plan.synced" and profile.read_bytes() != generated:
            profile.write_bytes(generated)

    with fault_hook(restore):
        forced, envelope = run(make_edge, "--harness", host, "--project", str(project), "--force")

    assert forced.exit_code == 0
    assert profile.read_bytes() == generated
    assert [each for each in envelope["findings"] if each["code"] == "harness.profile_replaced"] == []
    assert recovered_bytes(profile.parent) == []


@pytest.mark.parametrize("host", ["codex", "opencode", "kiro"])
def test_an_agent_file_that_install_did_not_write_is_refused_and_force_replaces_it(
    project: Path, make_edge: MakeEdge, host: str
) -> None:
    folder, name = AGENT_FILES[host]
    (project / folder).mkdir(parents=True)
    (project / folder / name).write_text("mine", encoding="utf-8")

    refused, refusal = run(make_edge, "--harness", host, "--project", str(project))

    assert refused.exit_code == 1
    assert [finding["code"] for finding in refusal["findings"]] == ["harness.profile_edited"]
    assert (project / folder / name).read_text(encoding="utf-8") == "mine"
    assert not list(project.glob(".kiro/settings")) and not (project / "opencode.json").exists()

    forced, envelope = run(make_edge, "--harness", host, "--project", str(project), "--force")

    changes = {agent["file"].rsplit("/", 1)[1]: agent["change"] for agent in envelope["payload"]["agents"]}
    assert forced.exit_code == 0
    assert changes[name] == "updated"
    assert {change for each, change in changes.items() if each != name} == {"created"}
    assert b"mine" in recovered_bytes(project / folder)
    assert (project / folder / name).read_bytes() != b"mine"


def test_a_profile_install_wrote_and_nobody_edited_is_replaced_when_it_changes_and_its_old_bytes_are_kept(
    project: Path, make_edge: MakeEdge
) -> None:
    """Kiro's profile carries the registration, so ``--serve`` changes it; no edit, so no ``--force``."""
    run(make_edge, "--harness", "kiro", "--project", str(project))
    profile = project / ".kiro" / "agents" / "cad-clerk.json"
    old = profile.read_bytes()

    result, envelope = run(make_edge, "--harness", "kiro", "--project", str(project), "--serve")

    assert result.exit_code == 0
    assert profile.read_bytes() != old
    assert old in recovered_bytes(profile.parent)
    assert envelope["payload"]["agents"][0]["change"] == "updated"
    assert [each["code"] for each in envelope.get("findings", [])] == []


def test_a_folder_that_is_no_project_is_refused_for_each_new_host(
    project: Path, tmp_path: Path, make_edge: MakeEdge
) -> None:
    other = tmp_path / "plain"
    other.mkdir()

    for host in ("codex", "opencode", "kiro"):
        result, envelope = run(make_edge, "--harness", host, "--project", str(other))
        assert result.exit_code == 1
        assert [finding["code"] for finding in envelope["findings"]] == ["cli.project_required"]
    assert list(other.iterdir()) == []


def test_the_text_output_lists_the_skill_and_each_agent_profile(project: Path, make_edge: MakeEdge) -> None:
    argv = ["install", "--harness", "kiro", "--project", str(project), "--dry-run"]

    result = CliRunner().invoke(cli_app, argv, obj=make_edge(argv))

    assert result.exit_code == 0
    lines = result.stdout.splitlines()
    assert lines[0].startswith("would create ~/lamp-fdm/.kiro/settings/mcp.json: benchhand starts `")
    assert "would create ~/lamp-fdm/.kiro/skills/benchhand/SKILL.md: the bootstrap skill" in lines
    assert "would create ~/lamp-fdm/.kiro/agents/cad-analyst.json: an agent profile" in lines
