# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The storage setup entry point against real git and real files: it records the current branch as
`storage.main_line` once, restores the managed files, and refuses a project whose `design/` leads out (spec 003,
FR-063, FR-066; plan-review C5; analyze check S1)."""

from __future__ import annotations

import json
import os
import subprocess
from importlib.resources import files
from pathlib import Path
from typing import Any

import pytest
import yaml
from benchhand_contracts import validate
from benchhand_core import storage
from benchhand_core.storage import ProjectLayout, SetupRefused, SetupResult, project_setup
from benchhand_core.storage.project_setup import SetupIntent

_MANAGED = (".gitignore", ".gitattributes")

_PRODUCT_SCHEMA = "https://benchhand.dev/contracts/record/product.schema.json"
_IDENTITY = ("-c", "user.name=Test", "-c", "user.email=test@example.invalid", "-c", "commit.gpgsign=false")


_HEADER = "# Managed by benchhand: edits are overwritten on the next setup or seal (spec 003, FR-026).\n"
_IGNORE_HEAD = "/*\n!/.gitignore\n!/.gitattributes\n!/sealed/\n/sealed/**\n!/sealed/**/\n"
_IGNORE_TEXT = "!/sealed/**/*.json\n!/sealed/**/*.yaml\n!/sealed/**/*.csv\n!/sealed/**/*.md\n"
_IGNORE_RECORD = "!/sealed/versions/*/record/**\n"
_BINARIES = ("step", "stl", "3mf", "glb", "png", "pdf", "svg", "FCStd")
_NO_CONVERSION = "sealed/** linguist-generated -diff -text -eol -working-tree-encoding -ident -filter\n"
# The managed files for no recorded choice, which means `ignored`, and for `lfs`, as literal text.
GITIGNORE_IGNORED = (_HEADER + _IGNORE_HEAD + _IGNORE_TEXT + _IGNORE_RECORD).encode()
GITATTRIBUTES_IGNORED = (_HEADER + _NO_CONVERSION).encode()
GITIGNORE_LFS = (
    _HEADER
    + _IGNORE_HEAD
    + _IGNORE_TEXT
    + "".join(f"!/sealed/**/*.{ext}\n" for ext in _BINARIES)
    + _IGNORE_RECORD
).encode()
GITATTRIBUTES_LFS = (
    _HEADER
    + _NO_CONVERSION
    + "".join(f"sealed/**/*.{ext} filter=lfs merge=lfs -text\n" for ext in _BINARIES)
    + "sealed/versions/*/record/** -filter !merge -diff -text\n"
).encode()


@pytest.fixture(autouse=True)
def _plain_git_environment(monkeypatch: pytest.MonkeyPatch) -> None:
    """Git reads its repository from the environment first; a developer's own settings must not leak in."""
    for name in ("GIT_DIR", "GIT_WORK_TREE", "GIT_COMMON_DIR", "GIT_INDEX_FILE"):
        monkeypatch.delenv(name, raising=False)


def _git(folder: Path, *args: str) -> None:
    subprocess.run(["git", "-C", str(folder), *_IDENTITY, *args], capture_output=True, check=True)


def _example_product(storage: dict[str, Any] | None) -> dict[str, Any]:
    """The contract's first valid product example, with `storage` as given (none when `storage` is None)."""
    text = (files("benchhand_contracts") / "examples/record/product.examples.json").read_text()
    product: dict[str, Any] = json.loads(text)["cases"][0]["valid"][0]
    product.pop("storage", None)
    if storage is not None:
        product["storage"] = storage
    return product


def _project(folder: Path, *, storage: dict[str, Any] | None = None, branch: str | None = None) -> Path:
    """A project at `folder` with a valid `design/product.yaml`, in a new repository on `branch` when given."""
    (folder / "design").mkdir(parents=True)
    (folder / "design/product.yaml").write_text(yaml.safe_dump(_example_product(storage), sort_keys=False))
    if branch is not None:
        _git(folder, "init", "-q", "-b", branch)
        _git(folder, "commit", "-q", "--allow-empty", "-m", "first")
    return folder


def _stored(folder: Path) -> dict[str, Any]:
    stored: dict[str, Any] = yaml.safe_load((folder / "design/product.yaml").read_text())
    return stored


def _bytes_of(folder: Path) -> dict[str, bytes]:
    """Every file of the project outside `.git`, by relative path."""
    return {
        str(path.relative_to(folder)): path.read_bytes()
        for path in sorted(folder.rglob("*"))
        if path.is_file() and ".git" not in path.relative_to(folder).parts
    }


def _result(outcome: SetupResult | SetupRefused) -> SetupResult:
    assert isinstance(outcome, SetupResult), outcome
    return outcome


def _refusal(outcome: SetupResult | SetupRefused) -> SetupRefused:
    assert isinstance(outcome, SetupRefused), outcome
    return outcome


def test_a_fresh_git_project_gets_its_branch_recorded_and_both_managed_files(tmp_path: Path) -> None:
    project = _project(tmp_path / "project", branch="trunk")

    result = _result(storage.setup(ProjectLayout(project)))

    assert result.main_line == "trunk"
    assert result.restored == (".gitignore", ".gitattributes")
    assert [(finding.code, finding.path) for finding in result.findings] == [
        ("ignores.restored", ".benchhand/.gitignore"),
        ("ignores.restored", ".benchhand/.gitattributes"),
    ]
    assert (project / ".benchhand/.gitignore").read_bytes() == GITIGNORE_IGNORED
    assert (project / ".benchhand/.gitattributes").read_bytes() == GITATTRIBUTES_IGNORED
    assert _stored(project)["storage"] == {"main_line": "trunk"}


def test_the_edited_product_record_validates_against_the_product_contract(tmp_path: Path) -> None:
    project = _project(tmp_path / "project", storage={"sealed_binaries": "git"}, branch="trunk")

    storage.setup(ProjectLayout(project))

    stored = _stored(project)
    validate(_PRODUCT_SCHEMA, stored)
    assert stored == _example_product({"sealed_binaries": "git", "main_line": "trunk"})


def test_a_second_call_changes_no_byte(tmp_path: Path) -> None:
    project = _project(tmp_path / "project", branch="trunk")
    storage.setup(ProjectLayout(project))
    first = _bytes_of(project)

    second = _result(storage.setup(ProjectLayout(project)))

    assert _bytes_of(project) == first
    assert second.main_line is None
    assert second.restored == ()
    assert second.findings == ()


def test_a_project_outside_git_records_no_branch_and_still_gets_the_managed_files(tmp_path: Path) -> None:
    project = _project(tmp_path / "project")

    result = _result(storage.setup(ProjectLayout(project)))

    assert result.main_line is None
    assert result.restored == (".gitignore", ".gitattributes")
    assert "storage" not in _stored(project)


def test_a_recorded_main_line_is_never_overwritten(tmp_path: Path) -> None:
    project = _project(tmp_path / "project", storage={"main_line": "release"}, branch="trunk")
    before = (project / "design/product.yaml").read_bytes()

    result = _result(storage.setup(ProjectLayout(project)))

    assert result.main_line is None
    assert (project / "design/product.yaml").read_bytes() == before


def test_a_detached_head_records_no_branch(tmp_path: Path) -> None:
    project = _project(tmp_path / "project", branch="trunk")
    _git(project, "checkout", "-q", "--detach")

    result = _result(storage.setup(ProjectLayout(project)))

    assert result.main_line is None
    assert "storage" not in _stored(project)


def test_the_managed_files_follow_the_recorded_storage_choice(tmp_path: Path) -> None:
    project = _project(tmp_path / "project", storage={"sealed_binaries": "lfs"})

    storage.setup(ProjectLayout(project))

    assert (project / ".benchhand/.gitignore").read_bytes() == GITIGNORE_LFS
    assert (project / ".benchhand/.gitattributes").read_bytes() == GITATTRIBUTES_LFS


def test_an_edited_managed_file_is_restored_and_reported(tmp_path: Path) -> None:
    project = _project(tmp_path / "project", storage={"main_line": "trunk"})
    storage.setup(ProjectLayout(project))
    (project / ".benchhand/.gitignore").write_text("# edited\n")

    result = _result(storage.setup(ProjectLayout(project)))

    assert result.restored == (".gitignore",)
    assert (project / ".benchhand/.gitignore").read_bytes() == GITIGNORE_IGNORED


def test_with_design_replaced_by_a_link_setup_refuses_and_writes_no_product_outside_the_project(
    tmp_path: Path,
) -> None:
    elsewhere = _project(tmp_path / "elsewhere", branch="trunk")
    outside_before = _bytes_of(elsewhere)
    project = tmp_path / "project"
    project.mkdir()
    _git(project, "init", "-q", "-b", "trunk")
    os.symlink(elsewhere / "design", project / "design")

    refusal = _refusal(storage.setup(ProjectLayout(project)))

    assert [(finding.code, finding.path) for finding in refusal.findings] == [
        ("storage.path_refused", "design/product.yaml")
    ]
    assert _bytes_of(elsewhere) == outside_before
    assert not (project / ".benchhand").exists()


def test_with_the_machine_folder_replaced_by_a_link_setup_refuses_and_writes_nothing_outside(
    tmp_path: Path,
) -> None:
    project = _project(tmp_path / "project", branch="trunk")
    outside = tmp_path / "outside"
    outside.mkdir()
    os.symlink(outside, project / ".benchhand")
    product_before = (project / "design/product.yaml").read_bytes()

    refusal = _refusal(storage.setup(ProjectLayout(project)))

    assert [finding.code for finding in refusal.findings] == ["storage.path_refused"]
    assert list(outside.iterdir()) == []
    assert (project / "design/product.yaml").read_bytes() == product_before


def test_a_project_with_no_product_record_is_refused_and_writes_nothing(tmp_path: Path) -> None:
    project = tmp_path / "project"
    project.mkdir()

    refusal = _refusal(storage.setup(ProjectLayout(project)))

    assert [(finding.code, finding.path) for finding in refusal.findings] == [
        ("record.missing", "design/product.yaml")
    ]
    assert not (project / ".benchhand/.gitignore").exists()
    assert not (project / ".benchhand/.gitattributes").exists()


def test_a_branch_the_product_contract_refuses_is_refused_before_any_managed_file_is_written(
    tmp_path: Path,
) -> None:
    project = _project(tmp_path / "project", branch="trunk")
    _git(project, "symbolic-ref", "HEAD", "refs/heads/-odd")
    product_before = (project / "design/product.yaml").read_bytes()

    refusal = _refusal(storage.setup(ProjectLayout(project)))

    assert [finding.code for finding in refusal.findings] == ["record.schema"]
    assert (project / "design/product.yaml").read_bytes() == product_before
    assert not (project / ".benchhand/.gitignore").exists()


def test_a_git_that_cannot_run_refuses_setup_and_is_not_taken_for_no_repository(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    project = _project(tmp_path / "project", branch="trunk")
    product_before = (project / "design/product.yaml").read_bytes()
    monkeypatch.setenv("PATH", str(tmp_path / "no-bin"))

    refusal = _refusal(storage.setup(ProjectLayout(project)))

    assert [finding.code for finding in refusal.findings] == ["version.git_unavailable"]
    assert (project / "design/product.yaml").read_bytes() == product_before
    assert not (project / ".benchhand/.gitignore").exists()


def test_a_malformed_product_record_is_refused_with_the_reader_s_finding_and_nothing_is_written(
    tmp_path: Path,
) -> None:
    project = _project(tmp_path / "project", storage={"sealed_binaries": "somewhere"}, branch="trunk")
    product_before = (project / "design/product.yaml").read_bytes()

    refusal = _refusal(storage.setup(ProjectLayout(project)))

    assert [(finding.code, finding.path) for finding in refusal.findings] == [
        ("record.schema", "design/product.yaml")
    ]
    assert (project / "design/product.yaml").read_bytes() == product_before
    assert not (project / ".benchhand/.gitignore").exists()
    assert not (project / ".benchhand/.gitattributes").exists()


# --- bhn-lrtf fix round 1: a setup held to what a reviewed plan consented to ---------------------------------


def test_setup_with_an_intent_for_another_branch_refuses_before_it_writes(tmp_path: Path) -> None:
    project = _project(tmp_path / "project", branch="trunk")
    refusal = _refusal(storage.setup(ProjectLayout(project), SetupIntent("release", _MANAGED)))

    assert [finding.code for finding in refusal.findings] == ["storage.setup_changed"]
    assert _stored(project).get("storage") is None
    assert not (project / ".benchhand/.gitignore").exists()


def test_setup_with_an_intent_for_no_main_line_never_records_one(tmp_path: Path) -> None:
    project = _project(tmp_path / "project", branch="trunk")

    refusal = _refusal(storage.setup(ProjectLayout(project), SetupIntent(None, _MANAGED)))

    assert [finding.code for finding in refusal.findings] == ["storage.setup_changed"]
    assert _stored(project).get("storage") is None


def test_setup_with_the_intent_it_was_planned_with_does_what_it_names(tmp_path: Path) -> None:
    project = _project(tmp_path / "project", branch="trunk")

    result = _result(storage.setup(ProjectLayout(project), SetupIntent("trunk", _MANAGED)))

    assert (result.main_line, result.restored) == ("trunk", _MANAGED)


def test_a_managed_file_edited_after_the_intent_check_is_not_restored(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The restore writes the files checked against the reviewed intent, not a fresh scan: a managed file edited
    after that check, here while git judges the tracking, isn't in the plan and keeps its edit."""
    project = _project(tmp_path / "project", storage={"main_line": "trunk"})
    storage.setup(ProjectLayout(project))
    (project / ".benchhand/.gitignore").write_text("# edited before the plan\n")
    real_tracking = project_setup._tracking

    def judged_then_edited(*args: Any) -> Any:
        found = real_tracking(*args)
        (project / ".benchhand/.gitattributes").write_text("# edited after the check\n")
        return found

    monkeypatch.setattr(project_setup, "_tracking", judged_then_edited)

    result = _result(storage.setup(ProjectLayout(project), SetupIntent(None, (".gitignore",))))

    assert result.restored == (".gitignore",)
    assert (project / ".benchhand/.gitignore").read_bytes() == GITIGNORE_IGNORED
    assert (project / ".benchhand/.gitattributes").read_text() == "# edited after the check\n"


def test_a_product_saved_during_the_tracking_check_keeps_the_editors_bytes(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The main-line update is built from the product's bytes as setup read them: an editor's save while git judges
    the tracking, here one that changes nothing about the plan, refuses the write, and the saved bytes stay."""
    project = _project(tmp_path / "project", branch="trunk")
    product = project / "design/product.yaml"
    saved = product.read_bytes() + b"# saved by the editor\n"
    real_tracking = project_setup._tracking

    def judged_then_saved(*args: Any) -> Any:
        found = real_tracking(*args)
        product.write_bytes(saved)
        return found

    monkeypatch.setattr(project_setup, "_tracking", judged_then_saved)

    refusal = _refusal(storage.setup(ProjectLayout(project), SetupIntent("trunk", _MANAGED)))

    assert [finding.code for finding in refusal.findings] == ["record.changed_on_disk"]
    assert product.read_bytes() == saved
    # the managed files were restored before the conflict, atomically, and the refusal names them (FR-039)
    assert refusal.restored == _MANAGED
    assert (project / ".benchhand/.gitignore").read_bytes() == GITIGNORE_IGNORED
    assert (project / ".benchhand/.gitattributes").is_file()


def test_setup_refuses_a_record_with_a_journal_before_it_restores_anything(tmp_path: Path) -> None:
    project = _project(tmp_path / "project", branch="trunk")
    journal = project / ".benchhand/record-txn/journal"
    journal.parent.mkdir(parents=True)
    journal.write_bytes(b"{}")

    refusal = _refusal(storage.setup(ProjectLayout(project)))

    assert [finding.code for finding in refusal.findings] == ["record.transaction_open"]
    assert journal.read_bytes() == b"{}"
    assert _stored(project).get("storage") is None


def test_a_record_gitignore_that_ignores_a_record_file_lets_setup_run_leaving_the_file_out(
    tmp_path: Path,
) -> None:
    """FR-071 and option A (bhn-nsrm): a file that the record's own `.gitignore`, deep in `design/`, excludes isn't
    part of the record, so setup's tracking check doesn't plan it and setup runs."""
    project = _project(tmp_path / "project", branch="trunk")
    (project / "design/sources/cad").mkdir(parents=True)
    (project / "design/sources/.gitignore").write_text("*.step\n")
    (project / "design/sources/cad/bracket.step").write_text("ISO-10303-21;\n")

    outcome = _result(storage.setup(ProjectLayout(project)))

    assert outcome.main_line == "trunk"
    assert (project / ".benchhand/.gitignore").is_file()


def test_a_record_gitignore_that_ignores_no_record_file_lets_setup_run(tmp_path: Path) -> None:
    project = _project(tmp_path / "project", branch="trunk")
    (project / "design/sources").mkdir()
    (project / "design/sources/.gitignore").write_text("*.FCBak\n")

    outcome = _result(storage.setup(ProjectLayout(project)))

    assert outcome.main_line == "trunk"


def test_a_record_gitignore_that_excludes_a_record_document_refuses_setup(tmp_path: Path) -> None:
    """P1 (delta3): the next seal would refuse a snapshot without `requirements.yaml`, so setup refuses it too, before
    it writes."""
    project = _project(tmp_path / "project", branch="trunk")
    (project / "design/requirements.yaml").write_text("requirements: []\n")
    (project / "design/.gitignore").write_text("requirements.yaml\n")
    product_before = (project / "design/product.yaml").read_bytes()

    refused = _refusal(storage.setup(ProjectLayout(project)))

    assert [(f.code, f.message) for f in refused.findings] == [
        (
            "ignores.record_document_ignored",
            "The record's own ignore rules exclude record documents that the record reader opens: "
            "design/requirements.yaml. Nothing was written.",
        )
    ]
    assert (project / "design/product.yaml").read_bytes() == product_before
    assert not (project / ".benchhand/.gitignore").exists()


def test_two_record_paths_that_differ_only_in_case_refuse_setup_before_it_writes(tmp_path: Path) -> None:
    """FR-019 (delta4): two rule folders `Fixtures/` and `fixtures/` are two folders here but one on a case-insensitive
    volume, so setup refuses both as `ignores.case_collision`, whatever the file system, before it writes."""
    project = _project(tmp_path / "project", branch="trunk")
    for folder, rule in (("Fixtures", "*.log\n"), ("fixtures", "*.step\n")):
        (project / "design" / folder).mkdir(parents=True)
        (project / "design" / folder / ".gitignore").write_text(rule)

    refused = _refusal(storage.setup(ProjectLayout(project)))

    assert [f.code for f in refused.findings] == ["ignores.case_collision"]
    assert not (project / ".benchhand/.gitignore").exists()


def test_a_rule_that_ignores_the_next_version_s_manifest_refuses_setup(tmp_path: Path) -> None:
    """P2 (hbkqab r1): setup plans the next version's `manifest.json` and `build.json` as the seal does, so a rule
    in `sealed/versions/` that hides every version's manifest refuses it before it writes."""
    project = _project(tmp_path / "project", branch="trunk")
    (project / ".benchhand/sealed/versions").mkdir(parents=True)
    (project / ".benchhand/sealed/versions/.gitignore").write_text("*/manifest.json\n")
    product_before = (project / "design/product.yaml").read_bytes()

    refused = _refusal(storage.setup(ProjectLayout(project)))

    assert [(f.code, f.message) for f in refused.findings] == [
        (
            "ignores.shadowed",
            "Git ignores files the version would track, despite the managed exceptions: "
            ".benchhand/sealed/versions/v1/manifest.json. Nothing was written.",
        )
    ]
    assert (project / "design/product.yaml").read_bytes() == product_before
    assert not (project / ".benchhand/.gitignore").exists()
