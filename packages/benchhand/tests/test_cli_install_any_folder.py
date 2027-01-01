# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""``benchhand install --harness X --project DIR`` registers any existing folder (bead bhn-ueddc), through the CLI
and its ``--json`` envelope, for each host: an empty folder, and a repository root whose projects lie in subfolders,
neither holding a ``benchhand.toml``. A path that doesn't exist, or isn't a folder, is refused and nothing is written.
A folder that holds a ``benchhand.toml`` is ``test_cli_install.py``'s case."""

from __future__ import annotations

import json
import sys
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


@pytest.mark.parametrize("host", HOSTS)
def test_an_empty_folder_is_registered_and_the_host_starts_mcp_without_a_project(
    tmp_path: Path, elsewhere: Path, make_edge: MakeEdge, host: str
) -> None:
    folder = tmp_path / "empty"
    folder.mkdir()

    result, envelope = run(make_edge, "--harness", host, "--project", str(folder))

    assert (result.exit_code, envelope["status"]) == (0, "ok")
    assert envelope["payload"]["registration"] == {"command": BENCHHAND, "args": ["mcp"]}
    if host == "claude-desktop":
        assert names_below(folder) == []  # the user's file is its only one, whatever the scope
    else:
        assert registered_in(folder, host)
        assert "--project" not in (folder / PROJECT_FILES[host]).read_text(encoding="utf-8")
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
    assert {name: names_below(root / name) for name in ("lamp", "stool")} == before
    assert registered_in(root, host) == (host != "claude-desktop")


@pytest.mark.parametrize("host", [*PROJECT_FILES])
def test_the_working_directory_is_registered_whatever_it_holds(
    elsewhere: Path, make_edge: MakeEdge, host: str
) -> None:
    result, envelope = run(make_edge, "--harness", host)

    assert (result.exit_code, envelope["status"]) == (0, "ok")
    assert envelope["payload"]["registration"] == {"command": BENCHHAND, "args": ["mcp"]}
    assert registered_in(elsewhere, host)


@pytest.mark.parametrize("host", HOSTS)
@pytest.mark.parametrize("kind", ["missing", "file"])
def test_a_path_that_is_no_folder_is_refused_and_nothing_is_written(
    tmp_path: Path, elsewhere: Path, make_edge: MakeEdge, host: str, kind: str
) -> None:
    path = tmp_path / "nowhere"
    if kind == "file":
        path.write_text("not a folder", encoding="utf-8")

    result, envelope = run(make_edge, "--harness", host, "--project", str(path))

    assert (result.exit_code, envelope["status"]) == (1, "refused")
    assert [finding["code"] for finding in envelope["findings"]] == ["harness.no_project"]
    assert path.exists() == (kind == "file")
    written = [name for name in names_below(tmp_path) if not name.startswith("user-config/")]
    assert written == (["nowhere"] if kind == "file" else [])  # no host file, in the folder or the home
