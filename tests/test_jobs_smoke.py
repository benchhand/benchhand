# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The jobs smoke (tools/jobs_smoke, spec 004 Phase 2 review gate, bead bhn-f2xh) on a small synthetic project: a real
job service process killed outright, a new service on the same copy, and the checks the review gate relies on."""

from __future__ import annotations

from pathlib import Path

import jobs_smoke.run as run_module
import pytest
from benchhand_contracts.models.jobs.job_schema import JobStatus
from jobs_smoke.cli import main
from jobs_smoke.run import run, tree_digest

PARTIAL_REPORT = "import sys, time\nsys.stdout.write('{\"short\": ')\nsys.stdout.flush()\ntime.sleep(600)\n"
NOTES = "the lamp sweep notes, a line the output must never repeat\n"


def make_project(tmp_path: Path) -> Path:
    project = tmp_path / "project"
    (project / "hw" / "parts").mkdir(parents=True)
    (project / "hw" / "product.yaml").write_text(NOTES, encoding="utf-8")
    (project / "hw" / "parts" / "bracket.yaml").write_text("id: bracket\n", encoding="utf-8")
    return project


def test_the_killed_service_leaves_the_short_job_final_and_the_long_one_interrupted(tmp_path: Path) -> None:
    project = make_project(tmp_path)

    report = run(project)

    assert report.problems == []
    assert report.owner_returncode == -9
    assert report.digest_before == report.digest_after
    assert report.files == 2
    assert report.start_report.journal_available
    assert len(report.start_report.interrupted) == 1
    assert [line.split(":")[0].split()[0] for line in report.answers] == ["short", "long", "long"]
    assert JobStatus.succeeded.value in report.answers[0]
    assert JobStatus.interrupted.value in report.answers[1]
    assert "re-run call synthetic.jobs_start" in report.answers[1]
    assert report.answers[2] == "long job's result: jobs.not_finalised"
    assert (project / ".benchhand" / "state.sqlite").is_file()


def test_a_second_run_on_the_same_copy_is_refused_before_it_starts_anything(tmp_path: Path) -> None:
    project = make_project(tmp_path)
    run(project)
    before = tree_digest(project)

    with pytest.raises(SystemExit, match="already holds a state database"):
        run(project)

    assert tree_digest(project) == before


def test_a_project_that_changes_during_the_run_is_reported(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    project = make_project(tmp_path)
    digests = iter([("a" * 64, 2), ("b" * 64, 2)])
    monkeypatch.setattr(run_module, "tree_digest", lambda _root: next(digests))

    report = run(project)

    assert report.problems == ["the project copy changed outside .benchhand/"]


def test_the_tree_digest_leaves_out_the_state_folder_and_changes_with_a_record_file(tmp_path: Path) -> None:
    project = make_project(tmp_path)
    before = tree_digest(project)

    (project / ".benchhand").mkdir()
    (project / ".benchhand" / "state.sqlite").write_bytes(b"state")
    assert tree_digest(project) == before

    (project / "hw" / "parts" / "bracket.yaml").write_text("id: other\n", encoding="utf-8")
    assert tree_digest(project) != before


def test_main_exits_zero_on_a_clean_run_and_prints_no_record_file_name_or_line(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    project = make_project(tmp_path)

    assert main([str(project)]) == 0

    printed = capsys.readouterr().out
    assert "return code -9" in printed
    assert "product.yaml" not in printed
    assert "bracket" not in printed
    assert NOTES.strip() not in printed


def test_main_exits_one_and_names_the_problem_when_the_project_changed(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    project = make_project(tmp_path)
    digests = iter([("a" * 64, 2), ("b" * 64, 2)])
    monkeypatch.setattr(run_module, "tree_digest", lambda _root: next(digests))

    assert main([str(project)]) == 1

    assert "PROBLEM: the project copy changed outside .benchhand/" in capsys.readouterr().out


@pytest.mark.parametrize("change", ["edit", "remove", "link", "shift"])
def test_the_tree_digest_tells_apart_every_kind_of_change(tmp_path: Path, change: str) -> None:
    """#310 r1: the digest is a manifest of path, type and per-file digest, so a file swapped for a link to the same
    text, a removed file, or bytes moved from one file into the next each change it."""
    project = make_project(tmp_path)
    (project / "hw" / "a").write_text("ab", encoding="utf-8")
    (project / "hw" / "b").write_text("c", encoding="utf-8")
    before = tree_digest(project)
    if change == "edit":
        (project / "hw" / "a").write_text("ax", encoding="utf-8")
    elif change == "remove":
        (project / "hw" / "b").unlink()
    elif change == "link":
        (project / "hw" / "b").unlink()
        (project / "hw" / "b").symlink_to("c")
    else:
        (project / "hw" / "a").write_text("a", encoding="utf-8")
        (project / "hw" / "b").write_text("bc", encoding="utf-8")
    assert tree_digest(project) != before


def test_main_exits_one_when_a_record_file_changes_during_the_run(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """A real change to a real file, made while the new service answers, fails the run."""
    project = make_project(tmp_path)
    answers = run_module._answers

    def answers_then_edit(*args: object) -> list[str]:
        (project / "hw" / "parts" / "bracket.yaml").write_text("id: other\n", encoding="utf-8")
        return answers(*args)  # type: ignore[arg-type]

    monkeypatch.setattr(run_module, "_answers", answers_then_edit)

    assert main([str(project)]) == 1
    assert "PROBLEM: the project copy changed outside .benchhand/" in capsys.readouterr().out


@pytest.mark.parametrize("owner_code", ["import time\ntime.sleep(600)\n", PARTIAL_REPORT])
def test_an_owner_that_never_reports_is_killed_within_the_bound(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, owner_code: str
) -> None:
    """#310 r1 and its delta: the wait for the owner's whole report line is bounded, a silent owner and one that
    stalls in the middle of its line alike, and the owner is killed and reaped when it runs out."""
    silent = tmp_path / "silent_owner.py"
    silent.write_text(owner_code, encoding="utf-8")
    monkeypatch.setattr(run_module, "OWNER", silent)
    monkeypatch.setattr(run_module, "REPORT_SECONDS", 1.0)

    with pytest.raises(SystemExit, match="reported no jobs within"):
        run_module._kill_owner(make_project(tmp_path))
