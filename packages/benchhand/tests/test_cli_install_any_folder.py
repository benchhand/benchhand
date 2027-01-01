# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""``benchhand install --harness X --project DIR`` registers any existing folder (bead bhn-ueddc), through the CLI
and its ``--json`` envelope, for each host: an empty folder, and a repository root whose projects lie in subfolders,
neither holding a ``benchhand.toml``. A path that doesn't exist, or isn't a folder, is refused and no host file is
written, also when the missing or plain-file component lies before a ``..`` that leads back to a folder that exists. An
existing ``cwd`` in the host's ``benchhand`` entry that isn't the registered folder is removed and named, so the host
can't start the server in another project. A folder that holds a ``benchhand.toml`` is ``test_cli_install.py``'s case.

What isn't run here: a real Codex launch without roots. The saved entry is read back and its launch settings checked
instead."""

from __future__ import annotations

import json
import sys
import tomllib
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest
from benchhand.cli.app import app as cli_app
from benchhand.cli.edge import Edge
from typer.testing import CliRunner, Result

MakeEdge = Callable[..., Edge]
BENCHHAND = str(Path(sys.executable).parent / "benchhand")
PROJECT_FILES = {
    "claude-code": ".mcp.json",
    "pi": ".pi/mcp.json",
    "codex": ".codex/config.toml",
    "opencode": "opencode.json",
    "kiro": ".kiro/settings/mcp.json",
}
"""The file each host reads in a project folder. Claude Desktop has none: its only file is the user's."""
HOSTS = [*PROJECT_FILES, "claude-desktop"]


@pytest.fixture
def edge_environ() -> dict[str, str]:
    return {}


@pytest.fixture
def elsewhere(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """The working directory: a folder that none of these cases registers unless it says so."""
    folder = tmp_path / "elsewhere"
    folder.mkdir()
    monkeypatch.chdir(folder)
    return folder


def run(make_edge: MakeEdge, *args: str) -> tuple[Result, dict[str, Any]]:
    argv = ["install", *args, "--json"]
    result = CliRunner().invoke(cli_app, argv, obj=make_edge(argv))
    return result, json.loads(result.stdout)


def names_below(folder: Path) -> list[str]:
    return sorted(path.relative_to(folder).as_posix() for path in folder.rglob("*") if path.is_file())


def registered_in(folder: Path, host: str) -> bool:
    return host in PROJECT_FILES and (folder / PROJECT_FILES[host]).is_file()


def read_config(path: Path) -> dict[str, Any]:
    text = path.read_text(encoding="utf-8")
    return tomllib.loads(text) if path.suffix == ".toml" else json.loads(text)


def saved_entry(home: Path, envelope: dict[str, Any], host: str) -> dict[str, Any]:
    """The ``benchhand`` entry in the file the envelope names, read back with the host's own format."""
    name = envelope["payload"]["config_file"].removeprefix("~/")
    document = read_config(home / name)
    if host == "codex":
        return document["mcp_servers"]["benchhand"]
    if host == "opencode":
        return document["mcp"]["servers"]["benchhand"]
    return document["mcpServers"]["benchhand"]


def argv_of(entry: dict[str, Any], host: str) -> list[str]:
    """The program and arguments the host starts, from an entry as the host wrote it."""
    return entry["command"] if host == "opencode" else [entry["command"], *entry["args"]]


@pytest.mark.parametrize("host", HOSTS)
def test_an_empty_folder_is_registered_and_the_host_starts_mcp_without_a_project(
    tmp_path: Path, elsewhere: Path, make_edge: MakeEdge, host: str
) -> None:
    folder = tmp_path / "empty"
    folder.mkdir()

    result, envelope = run(make_edge, "--harness", host, "--project", str(folder))

    assert (result.exit_code, envelope["status"]) == (0, "ok")
    assert envelope["payload"]["registration"] == {"command": BENCHHAND, "args": ["mcp"]}
    assert argv_of(saved_entry(tmp_path, envelope, host), host) == [BENCHHAND, "mcp"]
    if host == "claude-desktop":
        assert names_below(folder) == []  # the user's file is its only one, whatever the scope
        assert envelope["payload"]["config_file"].endswith("claude_desktop_config.json")
    else:
        assert registered_in(folder, host)
    assert names_below(elsewhere) == []


@pytest.mark.parametrize("host", HOSTS)
def test_a_repository_root_with_two_project_subfolders_is_registered_at_the_root_only(
    tmp_path: Path, elsewhere: Path, make_edge: MakeEdge, host: str
) -> None:
    root = tmp_path / "workshop"
    for name in ("lamp", "stool"):
        (root / name).mkdir(parents=True)
        (root / name / "benchhand.toml").write_text(f'[project]\ntitle = "{name}"\n', encoding="utf-8")
    before = {name: names_below(root / name) for name in ("lamp", "stool")}

    result, envelope = run(make_edge, "--harness", host, "--project", str(root))

    assert (result.exit_code, envelope["status"]) == (0, "ok")
    assert envelope["payload"]["registration"] == {"command": BENCHHAND, "args": ["mcp"]}
    assert argv_of(saved_entry(tmp_path, envelope, host), host) == [BENCHHAND, "mcp"]
    assert {name: names_below(root / name) for name in ("lamp", "stool")} == before
    assert registered_in(root, host) == (host != "claude-desktop")


@pytest.mark.parametrize("host", [*PROJECT_FILES])
def test_the_working_directory_is_registered_whatever_it_holds(
    tmp_path: Path, elsewhere: Path, make_edge: MakeEdge, host: str
) -> None:
    result, envelope = run(make_edge, "--harness", host)

    assert (result.exit_code, envelope["status"]) == (0, "ok")
    assert envelope["payload"]["registration"] == {"command": BENCHHAND, "args": ["mcp"]}
    assert argv_of(saved_entry(tmp_path, envelope, host), host) == [BENCHHAND, "mcp"]
    assert registered_in(elsewhere, host)


def no_folder_path(tmp_path: Path, kind: str) -> Path:
    """A path that names no folder. The ``through`` kinds reach ``workshop``, which exists, by way of a component
    that isn't a folder and a ``..``: the path names a folder only once it is canonicalised."""
    (tmp_path / "workshop").mkdir()
    if kind == "file":
        (tmp_path / "nowhere").write_text("not a folder", encoding="utf-8")
        return tmp_path / "nowhere"
    if kind == "through-file":
        (tmp_path / "removed").write_text("not a folder", encoding="utf-8")
        return tmp_path / "removed" / ".." / "workshop"
    if kind == "through-missing":
        return tmp_path / "removed" / ".." / "workshop"
    return tmp_path / "nowhere"


@pytest.mark.parametrize("host", HOSTS)
@pytest.mark.parametrize("kind", ["missing", "file", "through-missing", "through-file"])
def test_a_path_that_is_no_folder_is_refused_and_no_host_file_is_written(
    tmp_path: Path, elsewhere: Path, make_edge: MakeEdge, host: str, kind: str
) -> None:
    path = no_folder_path(tmp_path, kind)
    before = names_below(tmp_path)

    result, envelope = run(make_edge, "--harness", host, "--project", str(path))

    assert (result.exit_code, envelope["status"]) == (1, "refused")
    assert [finding["code"] for finding in envelope["findings"]] == ["harness.no_project"]
    # Only the user's state folder (the audit entry) may differ: no host file, in the folder or the home.
    assert [name for name in names_below(tmp_path) if not name.startswith("user-config/")] == [
        name for name in before if not name.startswith("user-config/")
    ]


RETAINED = {
    "codex": (
        ".codex/config.toml",
        '[mcp_servers.other]\ncommand = "x"\n\n[mcp_servers.benchhand]\ncommand = "/old/benchhand"\n'
        'args = ["mcp", "--project", "{lamp}"]\ncwd = "{cwd}"\nenv = {{ KEPT = "yes" }}\n',
    ),
    "claude-code": (
        ".mcp.json",
        '{{"mcpServers": {{"other": {{"command": "x"}}, "benchhand": {{"command": "/old/benchhand", '
        '"args": ["mcp", "--project", "{lamp}"], "cwd": "{cwd}", "env": {{"KEPT": "yes"}}}}}}}}',
    ),
}


@pytest.mark.parametrize(
    ("host", "marker", "cwd_of"),
    [
        ("codex", False, "lamp"),
        ("claude-code", False, "lamp"),
        ("codex", True, "lamp"),
        ("codex", False, "workshop"),
    ],
    ids=["codex-markerless", "claude-code-markerless", "codex-marker", "codex-cwd-is-the-workshop"],
)
@pytest.mark.usefixtures("elsewhere")
def test_a_retained_launch_directory_of_another_project_is_removed_and_named(
    tmp_path: Path, make_edge: MakeEdge, host: str, marker: bool, cwd_of: str
) -> None:
    cwd_stays = cwd_of == "workshop"
    workshop = tmp_path / "workshop"
    lamp = tmp_path / "lamp"
    for folder in (workshop, lamp):
        folder.mkdir()
    if marker:
        (workshop / "benchhand.toml").write_text('[project]\ntitle = "workshop"\n', encoding="utf-8")
    file, template = RETAINED[host]
    cwd = {"lamp": lamp, "workshop": workshop}[cwd_of]
    (workshop / file).parent.mkdir(parents=True, exist_ok=True)
    (workshop / file).write_text(template.format(lamp=lamp, cwd=cwd), encoding="utf-8")

    result, envelope = run(make_edge, "--harness", host, "--project", str(workshop))

    assert (result.exit_code, envelope["status"]) == (0, "ok")
    entry = saved_entry(tmp_path, envelope, host)
    expected = [BENCHHAND, "mcp", "--project", str(workshop)] if marker else [BENCHHAND, "mcp"]
    assert argv_of(entry, host) == expected
    assert entry["env"] == {"KEPT": "yes"}
    assert read_config(workshop / file)[("mcp_servers" if host == "codex" else "mcpServers")]["other"] == {
        "command": "x"
    }
    payload = envelope["payload"]
    assert payload["previous"]["args"] == ["mcp", "--project", str(lamp)]
    if cwd_stays:
        assert entry["cwd"] == str(workshop)
        assert "removed_cwd" not in payload
        assert "cwd" not in payload.get("removed_keys", [])
    else:
        assert "cwd" not in entry
        assert payload["removed_keys"] == ["cwd"]
        assert payload["removed_cwd"] == str(lamp)


def test_the_text_output_names_the_removed_launch_directory(
    tmp_path: Path, elsewhere: Path, make_edge: MakeEdge
) -> None:
    workshop = tmp_path / "workshop"
    (workshop / ".codex").mkdir(parents=True)
    file = RETAINED["codex"][0]
    (workshop / file).write_text(RETAINED["codex"][1].format(lamp="/lamp", cwd="/lamp"), encoding="utf-8")
    argv = ["install", "--harness", "codex", "--project", str(workshop)]

    result = CliRunner().invoke(cli_app, argv, obj=make_edge(argv))

    assert result.exit_code == 0
    assert "removed cwd /lamp: it isn't the registered folder" in result.stdout
