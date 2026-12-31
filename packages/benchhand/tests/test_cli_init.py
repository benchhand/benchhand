# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""``benchhand init [FOLDER]`` creates a project through the real CLI, as ``project.open`` with ``init`` does
(bead bhn-hiwen): each case runs ``main`` and judges the ``--json`` envelope, its exit code and the folder it left.
Before this command a run of one command bound no folder that held no project, so ``project.open`` was
``project.session_bound`` and ``setup --project`` on that folder ``cli.project_required``."""

from __future__ import annotations

import json
import subprocess
from collections.abc import Sequence
from pathlib import Path
from typing import Any

import pytest
from benchhand.cli import main


def _run(args: Sequence[str], capsys: pytest.CaptureFixture[str]) -> tuple[int, dict[str, Any], str]:
    """``main(args)`` as the console script runs it: the exit code, the one ``--json`` envelope and stderr."""
    code = 0
    try:
        main(list(args))
    except SystemExit as leave:
        code = leave.code if isinstance(leave.code, int) else 1
    captured = capsys.readouterr()
    envelope: dict[str, Any] = json.loads(captured.out)
    return code, envelope, captured.err


def _codes(envelope: dict[str, Any]) -> list[str]:
    return [finding["code"] for finding in envelope["findings"]]


def _files(folder: Path) -> dict[str, bytes]:
    """Every file under ``folder`` by its relative path, with its bytes."""
    return {str(path.relative_to(folder)): path.read_bytes() for path in folder.rglob("*") if path.is_file()}


def _git_repo(folder: Path) -> None:
    subprocess.run(["git", "init", "-q", str(folder)], check=True)


def test_init_creates_the_project_in_a_fresh_folder(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    folder = tmp_path / "lamp"
    folder.mkdir()

    code, envelope, _ = _run(["init", str(folder), "--json"], capsys)

    assert (code, envelope["status"], envelope["provenance"]["tool"]) == (0, "ok", "project.open")
    payload = envelope["payload"]
    assert (payload["root"], payload["source"]) == (str(folder.resolve()), "option")
    assert f'id = "{payload["project_id"]}"' in (folder / "benchhand.toml").read_text(encoding="utf-8")
    assert (folder / "flow.toml").is_file()
    assert (folder / ".git").is_dir()


def test_init_without_a_folder_creates_the_project_in_the_working_directory(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.chdir(tmp_path)

    code, envelope, _ = _run(["init", "--json"], capsys)

    assert (code, envelope["status"]) == (0, "ok")
    assert (envelope["payload"]["root"], envelope["payload"]["source"]) == (
        str(tmp_path.resolve()),
        "working_directory",
    )
    assert (tmp_path / "benchhand.toml").is_file()


def test_init_below_a_repository_root_is_refused_and_writes_nothing(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    _git_repo(tmp_path)
    folder = tmp_path / "parts" / "lamp"
    folder.mkdir(parents=True)

    code, envelope, err = _run(["init", str(folder), "--json"], capsys)

    assert (code, envelope["status"], _codes(envelope)) == (1, "refused", ["git.enclosing_repo"])
    assert envelope["findings"][0]["host_path"] == str(tmp_path.resolve())
    (action,) = envelope["next_actions"]
    assert (action["tool"], action["needs_user"]) == ("project.open", True)
    assert action["arguments"] == {"folder": str(folder.resolve()), "adopt_repository": True, "init": True}
    assert f"benchhand init --allow-enclosing-repo {folder.resolve()}" in err
    assert _files(folder) == {}


def test_init_with_allow_enclosing_repo_uses_the_repository_above(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    _git_repo(tmp_path)
    folder = tmp_path / "parts" / "lamp"
    folder.mkdir(parents=True)

    code, envelope, _ = _run(["init", "--allow-enclosing-repo", str(folder), "--json"], capsys)

    assert (code, envelope["status"]) == (0, "ok")
    assert (folder / "benchhand.toml").is_file()
    assert not (folder / ".git").exists()  # the history goes to the repository above, not a new one


def test_init_of_an_existing_project_opens_it_and_keeps_its_id(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    _, first, _ = _run(["init", str(tmp_path), "--json"], capsys)
    settings = (tmp_path / "benchhand.toml").read_bytes()

    code, again, _ = _run(["init", str(tmp_path), "--json"], capsys)

    assert (code, again["status"]) == (0, "ok")
    assert again["payload"]["project_id"] == first["payload"]["project_id"]
    assert (tmp_path / "benchhand.toml").read_bytes() == settings


def test_init_in_a_folder_with_files_adds_the_project_and_keeps_them(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    (tmp_path / "notes.md").write_text("a lamp\n", encoding="utf-8")
    (tmp_path / "sketches").mkdir()
    (tmp_path / "sketches" / "base.svg").write_text("<svg/>\n", encoding="utf-8")

    code, envelope, _ = _run(["init", str(tmp_path), "--json"], capsys)

    assert (code, envelope["status"]) == (0, "ok")
    assert (tmp_path / "benchhand.toml").is_file()
    assert (tmp_path / "notes.md").read_text(encoding="utf-8") == "a lamp\n"
    assert (tmp_path / "sketches" / "base.svg").read_text(encoding="utf-8") == "<svg/>\n"


def test_init_in_a_folder_of_the_prototypes_layout_is_refused_before_any_call(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """Every one-shot command refuses the prototype's layout at the edge with the opener's finding, exit 2."""
    (tmp_path / "design").mkdir()

    code, envelope, _ = _run(["init", str(tmp_path), "--json"], capsys)

    assert (code, envelope["status"]) == (2, "error")
    assert "project.old_layout" in _codes(envelope)
    assert not (tmp_path / "benchhand.toml").exists()


def test_init_then_setup_and_doctor_run_on_the_new_project(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """The smoke run's problem 8: ``setup --project`` refused ``cli.project_required`` with no way to make one."""
    _run(["init", str(tmp_path), "--json"], capsys)

    setup_code, setup, _ = _run(["setup", "--project", str(tmp_path), "--json"], capsys)
    doctor_code, doctor, _ = _run(["doctor", "--project", str(tmp_path), "--json"], capsys)

    # No terminal and no --yes: setup shows its plan and is refused for consent, so its tool ran on the project.
    assert (setup_code, setup["status"], _codes(setup)) == (1, "refused", ["setup.consent_missing"])
    assert setup["provenance"]["tool"] == "env.setup"
    assert (doctor["status"], doctor["provenance"]["tool"]) == ("ok", "env.doctor")
    assert "cli.project_required" not in _codes(doctor)
    assert doctor_code in {0, 1}  # the verdict depends on the host's tools
