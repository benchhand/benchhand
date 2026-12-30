# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""Where each host keeps its MCP registration, the merge of ``install`` into it, and the doctor's check of what
``install`` registered (spec 009, FR-003, FR-019; bead bhn-dvcjf.9)."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest
from benchhand_contracts.models.env.doctor_schema import CheckStatus
from benchhand_contracts.models.harness.install_schema import Harness, Scope
from benchhand_core.harness import install as install_module
from benchhand_core.harness.check import HostsCheck
from benchhand_core.harness.hosts import HostPlaces, config_file, file_label
from benchhand_core.harness.install import Refused, install_entry
from benchhand_core.storage import atomic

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


def test_pi_files_are_the_users_agent_directory_and_the_projects_dot_pi() -> None:
    places = HostPlaces(HOME, {}, Path("/work/lamp"))

    assert config_file(Harness.pi, Scope.user, places) == Path("/home/u/.pi/agent/mcp.json")
    assert config_file(Harness.pi, Scope.project, places) == Path("/work/lamp/.pi/mcp.json")


@pytest.mark.parametrize(
    ("environ", "expected"),
    [
        pytest.param({"PI_CODING_AGENT_DIR": "/work/pi"}, Path("/work/pi/mcp.json"), id="moved"),
        pytest.param({"PI_CODING_AGENT_DIR": ""}, Path("/home/u/.pi/agent/mcp.json"), id="empty-is-unset"),
        pytest.param({"PI_CODING_AGENT_DIR": "pi"}, None, id="relative-names-no-file"),
    ],
)
def test_pi_coding_agent_dir_is_where_the_users_file_is(
    environ: dict[str, str], expected: Path | None
) -> None:
    assert config_file(Harness.pi, Scope.user, HostPlaces(HOME, environ, None)) == expected


def test_no_folder_gives_no_file() -> None:
    places = HostPlaces(None, {}, None, "linux")

    assert config_file(Harness.claude_desktop, Scope.user, places) is None
    assert config_file(Harness.claude_code, Scope.user, places) is None
    assert config_file(Harness.claude_code, Scope.project, places) is None
    assert config_file(Harness.pi, Scope.user, places) is None
    assert config_file(Harness.pi, Scope.project, places) is None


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
            "Run benchhand install --harness HOST, with --user or --project DIR for every host but claude-desktop.",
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


def test_doctor_cannot_check_a_host_file_it_cannot_read(tmp_path: Path) -> None:
    """A file that is there but can't be read may hold a registration, so it is ``unknown``, never none."""
    (tmp_path / ".claude.json").write_text("{broken", encoding="utf-8")

    assert run_check(tmp_path, None, Path("/venv/bin/benchhand")) == {
        "host.claude_code": (
            CheckStatus.unknown,
            "Fix ~/.claude.json so it is one JSON object or TOML table, then run benchhand doctor again.",
        )
    }


@pytest.mark.parametrize(
    "entry",
    [
        pytest.param(
            {"command": "/venv/bin/benchhand", "args": ["mcp", "--project"]}, id="project-no-folder"
        ),
        pytest.param(
            {"command": "/venv/bin/benchhand", "args": ["mcp", "--project", "/nowhere"]}, id="no-project"
        ),
        pytest.param({"command": "/venv/bin/benchhand", "args": ["mcp", "--http"]}, id="other-arg"),
        pytest.param(
            {"type": "http", "url": "https://x.invalid", "command": "/venv/bin/benchhand", "args": ["mcp"]},
            id="remote-type",
        ),
        pytest.param(
            {"url": "https://x.invalid", "command": "/venv/bin/benchhand", "args": ["mcp"]}, id="url"
        ),
        pytest.param(None, id="null"),
    ],
)
def test_doctor_fails_a_registration_the_host_cannot_start_as_benchhand_mcp(
    tmp_path: Path, entry: object
) -> None:
    (tmp_path / ".claude.json").write_text(json.dumps({"mcpServers": {"benchhand": entry}}), encoding="utf-8")

    assert run_check(tmp_path, None, Path("/venv/bin/benchhand"))["host.claude_code"][0] is CheckStatus.fail


def test_doctor_passes_a_user_registration_of_a_project(tmp_path: Path) -> None:
    project = tmp_path / "lamp"
    project.mkdir()
    (project / "benchhand.toml").write_text("", encoding="utf-8")
    registered(tmp_path, "/venv/bin/benchhand", ["mcp", "--project", str(project)])

    assert run_check(tmp_path, None, Path("/venv/bin/benchhand"))["host.claude_code"][0] is CheckStatus.pass_


def test_doctor_fails_a_project_registration_that_starts_another_project(tmp_path: Path) -> None:
    project, other = tmp_path / "lamp", tmp_path / "other"
    for folder in (project, other):
        folder.mkdir()
        (folder / "benchhand.toml").write_text("", encoding="utf-8")
    (project / ".mcp.json").write_text(
        json.dumps(
            {
                "mcpServers": {
                    "benchhand": {"command": "/venv/bin/benchhand", "args": ["mcp", "--project", str(other)]}
                }
            }
        ),
        encoding="utf-8",
    )

    assert run_check(tmp_path, project, Path("/venv/bin/benchhand"))["host.claude_code_project"][0] is (
        CheckStatus.fail
    )


@pytest.mark.parametrize(
    ("environ", "expected"),
    [
        pytest.param({"CLAUDE_CONFIG_DIR": "/work/claude"}, Path("/work/claude/.claude.json"), id="moved"),
        pytest.param({"CLAUDE_CONFIG_DIR": ""}, Path("/home/u/.claude.json"), id="empty-is-unset"),
        pytest.param({"CLAUDE_CONFIG_DIR": "claude"}, None, id="relative-names-no-file"),
    ],
)
def test_claude_config_dir_is_where_the_user_file_is(environ: dict[str, str], expected: Path | None) -> None:
    places = HostPlaces(HOME, environ, Path("/work/lamp"))

    assert config_file(Harness.claude_code, Scope.user, places) == expected
    assert config_file(Harness.claude_code, Scope.project, places) == Path("/work/lamp/.mcp.json")


def test_a_save_after_the_temporary_file_is_ready_is_not_overwritten(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The final read is the last step before the rename: an editor's rename-save that lands once the temporary
    file is written and synced survives, and the install refuses."""
    file = tmp_path / "config.json"
    file.write_text('{"a": 1}', encoding="utf-8")
    real = atomic._synced_temporary

    def then_saved(path: Path, data: bytes, **kwargs: Any) -> Path:
        temporary = real(path, data, **kwargs)
        saved = tmp_path / "editor.tmp"
        saved.write_text('{"a": 1, "editor": true}', encoding="utf-8")
        saved.replace(path)
        return temporary

    monkeypatch.setattr(atomic, "_synced_temporary", then_saved)

    with pytest.raises(Refused) as refused:
        install_entry(file, "config.json", dict(ENTRY), dry_run=False)

    assert refused.value.finding.code == "harness.config_changed"
    assert json.loads(file.read_text(encoding="utf-8")) == {"a": 1, "editor": True}
    assert sorted(path.name for path in tmp_path.iterdir()) == ["config.json"]


def test_a_result_past_the_cap_is_refused_before_anything_is_written(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A compact file just under the cap grows when it is written indented; written, the next run could not read
    it, so it is refused and stays as it was."""
    file = tmp_path / ".claude.json"
    file.write_text(json.dumps({"list": list(range(20))}, separators=(",", ":")), encoding="utf-8")
    before = file.read_bytes()
    monkeypatch.setattr(install_module, "MAX_BYTES", len(before) + 10)

    with pytest.raises(Refused) as refused:
        install_entry(file, "~/.claude.json", dict(ENTRY), dry_run=False)

    assert refused.value.finding.code == "harness.config_unwritable"
    assert file.read_bytes() == before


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


# --- OpenCode: sources the doctor can't see (bead bhn-spbi9) -------------------------------------------------

PROGRAM = Path("/venv/bin/benchhand")


def opencode_server(**extra: object) -> str:
    return json.dumps(
        {"mcp": {"servers": {"benchhand": {"type": "local", "command": [str(PROGRAM), "mcp"], **extra}}}}
    )


def opencode_user_file(home: Path) -> Path:
    file = home / ".config" / "opencode" / "opencode.json"
    file.parent.mkdir(parents=True)
    file.write_text(opencode_server(), encoding="utf-8")
    return file


def opencode_row(places: HostPlaces) -> Any:
    [row] = [check for check in HostsCheck(places, lambda: PROGRAM).run() if check.id == "host.opencode"]
    return row


def test_opencode_passes_with_no_other_source(tmp_path: Path) -> None:
    opencode_user_file(tmp_path)

    assert opencode_row(HostPlaces(tmp_path, {}, None, "linux")).status is CheckStatus.pass_


@pytest.mark.parametrize(
    "variable",
    [
        "OPENCODE_CONFIG",
        "OPENCODE_CONFIG_DIR",
        "OPENCODE_CONFIG_CONTENT",
        "OPENCODE_CONFIG_PROJECT_DISABLE",
        "OPENCODE_DISABLE_PROJECT_CONFIG",
    ],
)
def test_opencode_is_unknown_while_a_variable_that_changes_its_config_is_set(
    tmp_path: Path, variable: str
) -> None:
    """A file, folder or text the doctor can't read may replace the entry, so a registration that would pass is
    ``unknown``, and the fix names the variable."""
    opencode_user_file(tmp_path)

    row = opencode_row(HostPlaces(tmp_path, {variable: "1"}, None, "linux"))

    assert row.status is CheckStatus.unknown
    assert variable in (row.reason or "") and variable in (row.fix or "")


@pytest.mark.parametrize("variable", ["OPENCODE_CONFIG_PROJECT_DISABLE", "OPENCODE_DISABLE_PROJECT_CONFIG"])
@pytest.mark.parametrize("value", ["", "0", "false"])
def test_opencode_ignores_a_project_switch_that_is_off(tmp_path: Path, variable: str, value: str) -> None:
    opencode_user_file(tmp_path)

    assert opencode_row(HostPlaces(tmp_path, {variable: value}, None, "linux")).status is CheckStatus.pass_


def test_opencode_fails_a_user_entry_that_the_system_folder_overrides(tmp_path: Path) -> None:
    """The system folder (``%ProgramData%\\opencode`` here) is the highest file of the chain: its entry replaces the
    user's whole, so a stale command there is what OpenCode starts."""
    home, system = tmp_path / "home", tmp_path / "ProgramData" / "opencode"
    opencode_user_file(home)
    system.mkdir(parents=True)
    (system / "opencode.json").write_text(
        json.dumps(
            {"mcp": {"servers": {"benchhand": {"type": "local", "command": ["/moved/benchhand", "mcp"]}}}}
        ),
        encoding="utf-8",
    )
    places = HostPlaces(home, {"ProgramData": str(tmp_path / "ProgramData")}, None, "win32")

    row = opencode_row(places)

    assert row.status is CheckStatus.fail
    assert str(system / "opencode.json") in (row.reason or "")


def test_opencode_is_unknown_while_a_managed_preferences_plist_exists(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """macOS reads ``ai.opencode.managed.plist`` above the system folder, and the doctor doesn't parse it."""
    from benchhand_core.harness import opencode_chain  # noqa: PLC0415 (the constant is patched)

    managed = tmp_path / "Managed Preferences"
    monkeypatch.setattr(opencode_chain, "_MACOS_MANAGED", managed)
    opencode_user_file(tmp_path / "home")
    places = HostPlaces(tmp_path / "home", {"USER": "u"}, None, "darwin")
    assert opencode_row(places).status is CheckStatus.pass_
    (managed / "u").mkdir(parents=True)
    plist = managed / "u" / "ai.opencode.managed.plist"
    plist.write_bytes(b"<plist/>")

    row = opencode_row(places)

    assert row.status is CheckStatus.unknown
    assert str(plist) in (row.reason or "")


def test_opencode_is_unknown_while_the_windows_policy_value_exists(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from benchhand_core.harness import opencode_chain  # noqa: PLC0415 (the lookup is patched)

    opencode_user_file(tmp_path)
    monkeypatch.setattr(opencode_chain, "_registry_config", lambda: True)

    row = opencode_row(HostPlaces(tmp_path, {}, None, "win32"))

    assert row.status is CheckStatus.unknown
    assert "Policies" in (row.reason or "")
