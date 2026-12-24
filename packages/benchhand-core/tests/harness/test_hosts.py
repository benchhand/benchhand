# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""Where each host keeps its MCP registration, the merge of ``install`` into it, and the doctor's check of what
``install`` registered (spec 009, FR-003, FR-019; bead bhn-dvcjf.9)."""

from __future__ import annotations

import json
from pathlib import Path

import pytest
from benchhand_contracts.models.env.doctor_schema import CheckStatus
from benchhand_contracts.models.harness.install_schema import Harness, Scope
from benchhand_core.harness import install as install_module
from benchhand_core.harness.check import HostsCheck
from benchhand_core.harness.hosts import HostPlaces, config_file, file_label
from benchhand_core.harness.install import Refused, install_entry

ENTRY = {"command": "/venv/bin/benchhand", "args": ["mcp"]}
HOME = Path("/home/u")


@pytest.mark.parametrize(
    ("platform", "environ", "expected"),
    [
        ("linux", {}, "/home/u/.config/Claude/claude_desktop_config.json"),
        ("darwin", {}, "/home/u/Library/Application Support/Claude/claude_desktop_config.json"),
        (
            "win32",
            {"APPDATA": "C:/Users/u/AppData/Roaming"},
            "C:/Users/u/AppData/Roaming/Claude/claude_desktop_config.json",
        ),
    ],
)
def test_claude_desktop_file_by_platform(platform: str, environ: dict[str, str], expected: str) -> None:
    places = HostPlaces(HOME, environ, None, platform)

    assert config_file(Harness.claude_desktop, Scope.user, places) == Path(expected)


def test_claude_code_files_are_the_users_and_the_projects() -> None:
    places = HostPlaces(HOME, {}, Path("/work/lamp"))

    assert config_file(Harness.claude_code, Scope.user, places) == Path("/home/u/.claude.json")
    assert config_file(Harness.claude_code, Scope.project, places) == Path("/work/lamp/.mcp.json")


def test_no_folder_gives_no_file() -> None:
    places = HostPlaces(None, {}, None, "linux")

    assert config_file(Harness.claude_desktop, Scope.user, places) is None
    assert config_file(Harness.claude_code, Scope.user, places) is None
    assert config_file(Harness.claude_code, Scope.project, places) is None


def test_a_file_that_changed_during_the_edit_is_not_overwritten(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """An ordinary concurrent save, such as Claude Code rewriting ``~/.claude.json``, survives: the install sees the
    file changed after its temporary file was ready, refuses and publishes nothing."""
    file = tmp_path / "config.json"
    file.write_text('{"a": 1}', encoding="utf-8")
    real = install_module.write_atomic

    def save_first(path: Path, data: bytes, **kwargs: object) -> None:
        path.write_text('{"a": 2}', encoding="utf-8")  # the host's own save, after the install read the file
        real(path, data, **kwargs)  # type: ignore[arg-type]

    monkeypatch.setattr(install_module, "write_atomic", save_first)

    with pytest.raises(Refused) as refused:
        install_entry(file, "config.json", dict(ENTRY), dry_run=False)

    assert refused.value.finding.code == "harness.config_changed"
    assert json.loads(file.read_text(encoding="utf-8")) == {"a": 2}
    assert sorted(path.name for path in tmp_path.iterdir()) == ["config.json"]


def test_a_missing_folder_is_made_for_a_new_file(tmp_path: Path) -> None:
    file = tmp_path / "Claude" / "claude_desktop_config.json"

    install_entry(file, "claude_desktop_config.json", dict(ENTRY), dry_run=False)

    assert json.loads(file.read_text(encoding="utf-8")) == {"mcpServers": {"benchhand": ENTRY}}


def registered(home: Path, command: str, args: list[str]) -> None:
    (home / ".claude.json").write_text(
        json.dumps({"mcpServers": {"benchhand": {"command": command, "args": args}}}), encoding="utf-8"
    )


def run_check(
    home: Path, project: Path | None, program: Path | None
) -> dict[str, tuple[CheckStatus, str | None]]:
    checks = HostsCheck(HostPlaces(home, {}, project, "linux"), lambda: program).run()
    return {check.id: (check.status, check.fix) for check in checks}


def test_doctor_has_one_skip_when_no_host_is_registered(tmp_path: Path) -> None:
    (tmp_path / ".claude.json").write_text('{"mcpServers": {"other": {"command": "x"}}}', encoding="utf-8")

    assert run_check(tmp_path, None, Path("/venv/bin/benchhand")) == {
        "host": (
            CheckStatus.skip,
            "Run benchhand install --harness HOST, with --user or --project DIR for claude-code.",
        )
    }


def test_doctor_passes_a_registration_that_starts_this_benchhand(tmp_path: Path) -> None:
    registered(tmp_path, "/venv/bin/benchhand", ["mcp"])

    assert run_check(tmp_path, None, Path("/venv/bin/benchhand")) == {
        "host.claude_code": (CheckStatus.pass_, None)
    }


@pytest.mark.parametrize(
    ("command", "args"),
    [("/old/venv/bin/benchhand", ["mcp"]), ("/venv/bin/benchhand", ["serve"]), ("/venv/bin/benchhand", [])],
)
def test_doctor_fails_a_registration_that_starts_something_else(
    tmp_path: Path, command: str, args: list[str]
) -> None:
    registered(tmp_path, command, args)

    assert run_check(tmp_path, None, Path("/venv/bin/benchhand")) == {
        "host.claude_code": (
            CheckStatus.fail,
            "Run benchhand install --harness claude-code --user, then restart the host.",
        )
    }


def test_doctor_checks_the_project_registration_of_the_project_it_runs_in(tmp_path: Path) -> None:
    project = tmp_path / "lamp"
    project.mkdir()
    (project / ".mcp.json").write_text(
        json.dumps({"mcpServers": {"benchhand": {"command": "/gone/benchhand", "args": ["mcp"]}}}),
        encoding="utf-8",
    )

    assert run_check(tmp_path, project, Path("/venv/bin/benchhand")) == {
        "host.claude_code_project": (
            CheckStatus.fail,
            "Run benchhand install --harness claude-code --project DIR, then restart the host.",
        )
    }


def test_doctor_cannot_compare_when_this_benchhand_has_no_program(tmp_path: Path) -> None:
    registered(tmp_path, "/venv/bin/benchhand", ["mcp"])

    assert run_check(tmp_path, None, None)["host.claude_code"][0] is CheckStatus.unknown


def test_doctor_skips_a_host_file_it_cannot_read(tmp_path: Path) -> None:
    (tmp_path / ".claude.json").write_text("{broken", encoding="utf-8")

    assert list(run_check(tmp_path, None, Path("/venv/bin/benchhand"))) == ["host"]


def test_a_file_over_the_size_cap_is_refused_untouched(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    file = tmp_path / ".claude.json"
    file.write_text('{"history": "' + "x" * 100 + '"}', encoding="utf-8")
    before = file.read_bytes()
    monkeypatch.setattr(install_module, "MAX_BYTES", 50)

    with pytest.raises(Refused) as refused:
        install_entry(file, "~/.claude.json", dict(ENTRY), dry_run=False)

    assert refused.value.finding.code == "harness.config_unreadable"
    assert file.read_bytes() == before


def test_a_file_is_named_below_the_home_and_whole_elsewhere() -> None:
    assert file_label(Path("/home/u/.claude.json"), HOME) == "~/.claude.json"
    assert file_label(Path("/work/lamp/.mcp.json"), HOME) == "/work/lamp/.mcp.json"
    assert file_label(Path("/work/lamp/.mcp.json"), None) == "/work/lamp/.mcp.json"
