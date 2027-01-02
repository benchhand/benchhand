# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""Every one-shot command refuses a folder that holds the prototype's layout (design-v8.7 §1; M5.7 slice (f2); D15).

The edge refuses ``design/`` or ``.benchhand/sealed/`` in the folder a command runs on, the working directory or
``--project DIR``, before it binds, reads a setting of the project or writes anything, with the opener's own
``project.old_layout`` finding and its fix, as ``benchhand mcp``'s ``project.open`` refuses it. The command exits 2,
an edge failure (FR-064), and the folder is left as it was."""

from __future__ import annotations

import json
from pathlib import Path

import pytest
from benchhand.cli import main
from benchhand.cli.app import app as cli_app
from benchhand.server import serve as serve_module

FIX = "there is no importer, so start a new project in another folder"
"""The opener's fix, which the finding's message carries."""
COMMANDS: tuple[tuple[str, ...], ...] = (
    ("setup", "--json"),
    ("doctor", "--json"),
    ("gc", "--json"),
    ("providers", "--json"),
    ("completion", "bash"),
    ("init", "--json"),
    ("version",),
    ("prime", "--json"),
    ("jobs", "watch", "01KDG0A1B2C3D4E5F6G7H8J9K0"),
    ("serve",),
    ("install", "--harness", "claude-code", "--json"),
    ("replay", "--resume", "--json"),
    ("config", "list", "--json"),
    ("config", "get", "audit.retention_days", "--json"),
    ("config", "set", "audit.retention_days", "7", "--json"),
    ("rules", "compile", "--json"),
    ("debug", "call", "env.doctor", "--json"),
    ("recovered", "list", "--json"),
    ("recovered", "clear", "--all", "--json"),
    ("versions", "--json"),
    ("verify", "--json"),
    ("machine", "list", "--json"),
    ("freecad", "probe", "--json"),
    ("jobs", "timing", "01JAAAAAAAAAAAAAAAAAAAAAAA", "--json"),
)
"""One invocation of each command group of the app, the read-only commands and a provider's subcommand among them.
``mcp`` is the server, whose ``project.open`` refuses the folder itself (``api/test_project_session.py``)."""


def _tree(folder: Path) -> dict[str, bytes]:
    return {
        path.relative_to(folder).as_posix(): path.read_bytes()
        for path in sorted(folder.rglob("*"))
        if path.is_file()
    }


def _prototype(folder: Path, marker: str) -> Path:
    """A folder with the prototype's ``marker`` and a v8 ``benchhand.toml`` beside it, which doesn't make it a
    project the edge binds."""
    (folder / marker).mkdir(parents=True)
    (folder / marker / "kept.txt").write_text("the prototype's file\n", encoding="utf-8")
    (folder / "benchhand.toml").write_text('[project]\ntitle = "Lamp"\n', encoding="utf-8")
    return folder


def _run(argv: list[str], capsys: pytest.CaptureFixture[str]) -> tuple[int, str, str]:
    code = 0
    try:
        main(argv)
    except SystemExit as leave:
        code = leave.code if isinstance(leave.code, int) else 1
    captured = capsys.readouterr()
    return code, captured.out, captured.err


def test_the_cases_cover_every_command_group_of_the_app_but_the_server() -> None:
    named = {
        command.name or (command.callback.__name__ if command.callback else None)
        for command in cli_app.registered_commands
    } | {group.name for group in cli_app.registered_groups}
    assert None not in named
    assert named - {"mcp"} <= {words[0] for words in COMMANDS}


PLACES = [
    (marker, where)
    for marker in ("design", ".benchhand/sealed")
    for where in ("working directory", "--project")
]
"""Each marker of the prototype's layout, in the folder the command runs in or the one ``--project`` names."""


CASES = [
    pytest.param(words, place, id=f"{' '.join(words)} ({' in '.join(place)})")
    for words in COMMANDS
    for place in PLACES
    # version and completion take no --project, and init takes its folder as FOLDER
    if not (words[0] in {"version", "init", "completion"} and place[1] == "--project")
]


@pytest.mark.parametrize(("words", "place"), CASES)
def test_a_one_shot_command_on_the_prototypes_layout_exits_2_with_project_old_layout_and_writes_nothing(
    words: tuple[str, ...],
    place: tuple[str, str],
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    marker, where = place
    prototype = _prototype(tmp_path / "prototype", marker)
    elsewhere = tmp_path / "elsewhere"
    elsewhere.mkdir()
    monkeypatch.chdir(prototype if where == "working directory" else elsewhere)
    before = _tree(prototype), _tree(elsewhere)
    argv = [*words, "--project", str(prototype)] if where == "--project" else list(words)

    code, out, err = _run(argv, capsys)

    assert code == 2, (out, err)
    assert "project.old_layout" in err
    assert FIX in err
    assert "Traceback" not in out + err
    if "--json" in words:
        findings = json.loads(out)["findings"]
        (old,) = [finding for finding in findings if finding["code"] == "project.old_layout"]
        assert old["path"] == marker
        assert FIX in old["message"]
    assert (_tree(prototype), _tree(elsewhere)) == before


@pytest.mark.parametrize("kind", ["dangling link", "file"])
def test_a_marker_that_is_no_folder_still_refuses_the_folder(
    kind: str, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """The opener judges the marker by its name alone, as ``os.path.lexists`` sees it: a ``design`` that is a file
    or a link to nothing is the prototype's layout too, never a folder the edge binds."""
    project = tmp_path / "project"
    project.mkdir()
    (project / "benchhand.toml").write_text('[project]\ntitle = "Lamp"\n', encoding="utf-8")
    if kind == "file":
        (project / "design").write_text("not a folder\n", encoding="utf-8")
    else:
        (project / "design").symlink_to(tmp_path / "gone")
    monkeypatch.chdir(project)
    before = sorted(path.name for path in project.iterdir())

    code, out, err = _run(["config", "list", "--json"], capsys)

    assert code == 2, (out, err)
    assert "project.old_layout" in [finding["code"] for finding in json.loads(out)["findings"]]
    assert sorted(path.name for path in project.iterdir()) == before


def _never_served(*_args: object, **_kwargs: object) -> int:
    """Stands in for the server, which ends the process with ``os._exit``: a start that wasn't refused fails here."""
    raise AssertionError("benchhand mcp started serving a folder that holds the prototype's layout")


@pytest.mark.parametrize("marker", ["design", ".benchhand/sealed"])
@pytest.mark.parametrize("beside", ["benchhand.toml", "nothing"], ids=["mixed layout", "old layout only"])
def test_benchhand_mcp_with_project_on_the_prototypes_layout_exits_2_with_project_old_layout_before_it_serves(
    marker: str,
    beside: str,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """``benchhand mcp --project DIR`` refuses a folder that holds the prototype's layout before it binds or serves:
    with a v8 ``benchhand.toml`` beside the marker, where it had bound the folder, and without one, where it had said
    ``cli.project_required`` with no word of the layout or its fix."""
    prototype = _prototype(tmp_path / "prototype", marker)
    if beside == "nothing":
        (prototype / "benchhand.toml").unlink()
    monkeypatch.setenv("BENCHHAND_STATE_DIR", str(tmp_path / "state"))
    monkeypatch.setattr(serve_module, "serve", _never_served)
    before = _tree(prototype)

    code, out, err = _run(["mcp", "--project", str(prototype)], capsys)

    assert (code, out) == (2, ""), err
    assert "project.old_layout" in err
    assert FIX in err
    assert "cli.project_required" not in err
    assert _tree(prototype) == before
