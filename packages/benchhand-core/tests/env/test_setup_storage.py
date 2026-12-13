# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The managed-files and main-line setup steps, through spec 003's ``storage.setup`` on real files and real git
(spec 009, B5; FR-039; bead bhn-lrtf). Each test plans and applies through ``SetupPlanner`` as the tool body does."""

from __future__ import annotations

import json
import subprocess
from importlib.resources import files
from pathlib import Path
from typing import Any

import pytest
import yaml
from benchhand_core.env import steps
from benchhand_core.env.setup import (
    MAIN_LINE_STEP,
    SOURCE_FAILED,
    SetupContext,
    SetupInput,
    SetupOutcome,
    SetupPlanner,
    StepSkipped,
    render_plan,
)
from benchhand_core.env.steps import MANAGED_FILES_STEP, StorageSource

_IDENTITY = ("-c", "user.name=Test", "-c", "user.email=test@example.invalid", "-c", "commit.gpgsign=false")
_GITIGNORE = (
    "# Managed by benchhand: edits are overwritten on the next setup or seal (spec 003, FR-026).\n"
    "/*\n!/.gitignore\n!/.gitattributes\n!/sealed/\n/sealed/**\n!/sealed/**/\n"
    "!/sealed/**/*.json\n!/sealed/**/*.yaml\n!/sealed/**/*.csv\n!/sealed/**/*.md\n"
    "!/sealed/versions/*/record/**\n"
)
_GITATTRIBUTES = (
    "# Managed by benchhand: edits are overwritten on the next setup or seal (spec 003, FR-026).\n"
    "sealed/** linguist-generated -diff -text -eol -working-tree-encoding -ident -filter\n"
)


@pytest.fixture(autouse=True)
def _plain_git_environment(monkeypatch: pytest.MonkeyPatch) -> None:
    for name in ("GIT_DIR", "GIT_WORK_TREE", "GIT_COMMON_DIR", "GIT_INDEX_FILE"):
        monkeypatch.delenv(name, raising=False)


def _project(tmp_path: Path, *, branch: str | None, main_line: str | None = None) -> Path:
    """A project with a valid product record (with ``storage.main_line`` when given), in a new repository on
    ``branch`` when given."""
    root = tmp_path / "home" / "lamp"
    (root / "design").mkdir(parents=True)
    text = (files("benchhand_contracts") / "examples/record/product.examples.json").read_text()
    product: dict[str, Any] = json.loads(text)["cases"][0]["valid"][0]
    product.pop("storage", None)
    if main_line is not None:
        product["storage"] = {"main_line": main_line}
    (root / "design/product.yaml").write_text(yaml.safe_dump(product, sort_keys=False))
    if branch is not None:
        for args in (("init", "-q", "-b", branch), ("commit", "-q", "--allow-empty", "-m", "first")):
            subprocess.run(["git", "-C", str(root), *_IDENTITY, *args], capture_output=True, check=True)
    return root.resolve()


def _files(root: Path) -> dict[str, bytes]:
    """Every file of the project outside ``.git``, by relative path."""
    return {
        path.relative_to(root).as_posix(): path.read_bytes()
        for path in sorted(root.rglob("*"))
        if path.is_file() and ".git" not in path.relative_to(root).parts
    }


def _apply(root: Path) -> tuple[SetupOutcome, SetupOutcome]:
    planner = SetupPlanner([StorageSource()], root.parent)
    reviewed = planner.plan(root)
    arguments = SetupInput(apply=True, consent=True, plan_sha256=reviewed.result.plan_sha256)
    return reviewed, planner.call(root, arguments)


def _states(outcome: SetupOutcome) -> dict[str, str]:
    return {item.id: item.state.value for item in outcome.result.steps}


def test_setup_managed_files_restored(tmp_path: Path) -> None:
    """A project with a recorded main line and no managed files gets exactly the managed-files step, which writes
    both files through spec 003's entry point and reports each."""
    root = _project(tmp_path, branch="trunk", main_line="trunk")

    reviewed, applied = _apply(root)

    assert [(item.id, item.destination) for item in reviewed.result.steps] == [
        (MANAGED_FILES_STEP, "~/lamp/.benchhand")
    ]
    assert _states(applied) == {MANAGED_FILES_STEP: "done"}
    assert applied.written == ("~/lamp/.benchhand/.gitignore", "~/lamp/.benchhand/.gitattributes")
    assert (root / ".benchhand/.gitignore").read_text() == _GITIGNORE
    assert (root / ".benchhand/.gitattributes").read_text() == _GITATTRIBUTES


def test_an_edited_managed_file_is_planned_and_restored(tmp_path: Path) -> None:
    root = _project(tmp_path, branch="trunk", main_line="trunk")
    _apply(root)
    (root / ".benchhand/.gitignore").write_text("*\n")

    reviewed, applied = _apply(root)

    assert "The managed file .gitignore is missing or differs" in reviewed.result.steps[0].reason
    assert applied.written == ("~/lamp/.benchhand/.gitignore",)
    assert (root / ".benchhand/.gitignore").read_text() == _GITIGNORE


def test_the_main_line_step_runs_once_and_a_second_run_leaves_it(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """One call of ``storage.setup`` serves both steps, and the branch is recorded once."""
    root = _project(tmp_path, branch="trunk")
    calls: list[Path] = []
    real = steps.setup
    monkeypatch.setattr(steps, "setup", lambda layout: (calls.append(layout.root), real(layout))[1])

    reviewed, applied = _apply(root)

    assert [(item.id, item.branch) for item in reviewed.result.steps] == [
        (MANAGED_FILES_STEP, None),
        (MAIN_LINE_STEP, "trunk"),
    ]
    assert _states(applied) == {MANAGED_FILES_STEP: "done", MAIN_LINE_STEP: "done"}
    assert applied.written == (
        "~/lamp/.benchhand/.gitignore",
        "~/lamp/.benchhand/.gitattributes",
        "~/lamp/design/product.yaml",
    )
    assert calls == [root]
    assert yaml.safe_load((root / "design/product.yaml").read_text())["storage"] == {"main_line": "trunk"}

    again, second = _apply(root)
    assert (again.result.steps, second.result.steps) == ([], [])
    assert render_plan(again) == "Nothing to set up for ~/lamp.\n"
    assert calls == [root]


def test_a_recorded_main_line_is_not_planned_again(tmp_path: Path) -> None:
    root = _project(tmp_path, branch="trunk", main_line="release")

    reviewed, applied = _apply(root)

    assert [item.id for item in reviewed.result.steps] == [MANAGED_FILES_STEP]
    assert yaml.safe_load((root / "design/product.yaml").read_text())["storage"] == {"main_line": "release"}
    assert applied.refusal is None


def test_outside_git_no_main_line_step_is_planned_and_the_reason_is_in_the_plan(tmp_path: Path) -> None:
    root = _project(tmp_path, branch=None)
    product = (root / "design/product.yaml").read_bytes()

    reviewed, applied = _apply(root)

    assert [item.id for item in reviewed.result.steps] == [MANAGED_FILES_STEP]
    assert reviewed.result.steps[0].reason == (
        "The managed file .gitignore, .gitattributes is missing or differs from its managed content. "
        "No main line is recorded: the project is outside git or on a detached HEAD."
    )
    assert _states(applied) == {MANAGED_FILES_STEP: "done"}
    assert (root / "design/product.yaml").read_bytes() == product


def test_a_main_line_step_that_finds_no_branch_when_it_runs_is_skipped_with_its_reason(
    tmp_path: Path,
) -> None:
    """The project left git between the plan and the run: the step is skipped, never reported done."""
    root = _project(tmp_path, branch=None)
    planned = StorageSource().plan(SetupContext(root, root.parent))
    assert [item.id for item in planned] == [MANAGED_FILES_STEP]
    main_line = steps._main_line(SetupContext(root, root.parent), steps.ProjectLayout(root), "trunk")  # noqa: SLF001

    outcome = StorageSource().run(main_line, SetupContext(root, root.parent))

    assert outcome == StepSkipped(
        "No main line was recorded: the project is outside git, on a detached HEAD, or has one already."
    )


def test_setup_writes_only_the_main_line_and_the_managed_files(tmp_path: Path) -> None:
    """File snapshot: the record folder changes in one field, and the two managed files appear."""
    root = _project(tmp_path, branch="trunk")
    (root / "design/notes.md").write_text("keep me\n")
    before = _files(root)

    _apply(root)

    after = _files(root)
    changed = {name for name in after.keys() | before.keys() if before.get(name) != after.get(name)}
    # The record transaction's own bookkeeping (the lock and the generation counter) is machine data under `.benchhand/`.
    assert changed == {
        ".benchhand/.gitignore",
        ".benchhand/.gitattributes",
        ".benchhand/lock",
        ".benchhand/record-txn/generation",
        "design/product.yaml",
    }
    expected = yaml.safe_load(before["design/product.yaml"]) | {"storage": {"main_line": "trunk"}}
    assert yaml.safe_load(after["design/product.yaml"]) == expected
    assert after["design/notes.md"] == b"keep me\n"


def test_a_project_without_a_product_record_fails_the_plan_and_writes_nothing(tmp_path: Path) -> None:
    root = _project(tmp_path, branch="trunk")
    (root / "design/product.yaml").unlink()
    before = _files(root)

    reviewed, applied = _apply(root)

    for outcome in (reviewed, applied):
        assert outcome.refusal == SOURCE_FAILED
        assert outcome.result.steps == []
        assert "RecordMissingError" in outcome.findings[0].message
    assert _files(root) == before
