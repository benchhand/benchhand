# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The managed-files and main-line setup steps, through spec 003's ``storage.setup`` on real files and real git
(spec 009, B5; FR-039; bead bhn-lrtf). Each test plans and applies through ``SetupPlanner`` as the tool body does."""

from __future__ import annotations

import errno
import json
import subprocess
import sys
from collections.abc import Callable
from importlib.resources import files
from pathlib import Path
from typing import Any

import pytest
import yaml
from benchhand_contracts import Finding
from benchhand_core.env import steps
from benchhand_core.env.setup import (
    MAIN_LINE_STEP,
    SetupInput,
    SetupOutcome,
    SetupPlanner,
    render_plan,
)
from benchhand_core.env.steps import MANAGED_FILES_STEP, StorageSource
from benchhand_core.storage import ProjectLayout, SetupRefused, project_setup
from benchhand_core.storage.ignores import restore_managed_files
from process_support import expect_line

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
        (
            MANAGED_FILES_STEP,
            "~/lamp/.benchhand/.gitignore, ~/lamp/.benchhand/.gitattributes",
        )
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
    monkeypatch.setattr(
        steps, "setup", lambda layout, intent: (calls.append(layout.root), real(layout, intent))[1]
    )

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
        "No main line is recorded: the project is outside git."
    )
    assert _states(applied) == {MANAGED_FILES_STEP: "done"}
    assert (root / "design/product.yaml").read_bytes() == product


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
        assert outcome.refusal == "setup.source_failed"
        assert outcome.findings[0].code == "setup.source_failed"
        assert outcome.result.steps == []
        assert "RecordMissingError" in outcome.findings[0].message
    assert _files(root) == before


# --- bhn-lrtf fix round 1 (PR #459, review r1) ------------------------------------------------------------


def _git(root: Path, *args: str) -> None:
    subprocess.run(["git", "-C", str(root), *_IDENTITY, *args], capture_output=True, check=True)


def _restore_managed(root: Path) -> None:
    """Both managed files in place, so a plan has no managed-files step."""
    assert not isinstance(restore_managed_files(ProjectLayout(root)), SetupRefused)


def _apply_after(
    root: Path, monkeypatch: pytest.MonkeyPatch, between: Callable[[], None]
) -> tuple[SetupOutcome, SetupOutcome, list[int]]:
    """Plan and apply as the tool does, with ``between`` run after the apply's final replan and before storage is
    called: a move the planner can't see. The last value counts the calls of ``storage.setup``."""
    calls: list[int] = []
    real = steps.setup

    def moved(*args: Any, **kwargs: Any) -> Any:
        calls.append(1)
        if len(calls) == 1:
            between()
        return real(*args, **kwargs)

    monkeypatch.setattr(steps, "setup", moved)
    reviewed, applied = _apply(root)
    return reviewed, applied, calls


def _skips(outcome: SetupOutcome) -> dict[str, str | None]:
    return {item.id: item.skip_reason for item in outcome.result.steps if item.state.value == "skipped"}


@pytest.mark.parametrize(
    ("move", "cause"),
    [
        (("checkout", "-q", "-b", "release"), "The branch changed after the plan was reviewed"),
        (("checkout", "-q", "--detach"), "The project is on a detached HEAD now"),
    ],
)
def test_a_checkout_after_the_final_replan_writes_nothing_and_each_step_says_why(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, move: tuple[str, ...], cause: str
) -> None:
    """P1 (r1 #1): apply writes only the reviewed branch. The branch moves after the replan, through a real
    checkout, and storage refuses before it writes either managed file or the product."""
    root = _project(tmp_path, branch="trunk")
    before = _files(root)

    reviewed, applied, calls = _apply_after(root, monkeypatch, lambda: _git(root, *move))

    assert [item.id for item in reviewed.result.steps] == [MANAGED_FILES_STEP, MAIN_LINE_STEP]
    assert calls == [1]
    assert _states(applied) == {MANAGED_FILES_STEP: "skipped", MAIN_LINE_STEP: "skipped"}
    assert all((reason or "").startswith(cause) for reason in _skips(applied).values())
    assert applied.written == ()
    changed = {name for name, data in _files(root).items() if before.get(name) != data}
    assert not (changed - {".benchhand/lock"})
    assert yaml.safe_load((root / "design/product.yaml").read_text()).get("storage") is None


def test_the_main_line_lost_to_a_detached_head_after_the_final_replan_is_skipped_and_unrecorded(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """P1 (r1 #5): through the normal planner, the one planned step is the main line; HEAD detaches after the
    final replan; the step is skipped with its cause and the product is untouched."""
    root = _project(tmp_path, branch="trunk")
    _restore_managed(root)
    product = (root / "design/product.yaml").read_bytes()

    reviewed, applied, _ = _apply_after(root, monkeypatch, lambda: _git(root, "checkout", "-q", "--detach"))

    assert [item.id for item in reviewed.result.steps] == [MAIN_LINE_STEP]
    assert _states(applied) == {MAIN_LINE_STEP: "skipped"}
    assert _skips(applied) == {
        MAIN_LINE_STEP: "The project is on a detached HEAD now, and the reviewed plan recorded a branch, "
        "so setup wrote nothing."
    }
    assert (root / "design/product.yaml").read_bytes() == product


def test_a_branch_checked_out_after_a_plan_with_no_main_line_is_not_recorded(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """P1 (r1 #1): the plan recorded no main line (detached HEAD), then a branch is attached. Apply must not
    write product.yaml, which no step names."""
    root = _project(tmp_path, branch="trunk")
    _git(root, "checkout", "-q", "--detach")
    product = (root / "design/product.yaml").read_bytes()

    reviewed, applied, _ = _apply_after(root, monkeypatch, lambda: _git(root, "checkout", "-q", "trunk"))

    assert [item.id for item in reviewed.result.steps] == [MANAGED_FILES_STEP]
    assert _states(applied) == {MANAGED_FILES_STEP: "skipped"}
    assert "The project is on a branch now" in (_skips(applied)[MANAGED_FILES_STEP] or "")
    assert (root / "design/product.yaml").read_bytes() == product
    assert not (root / ".benchhand/.gitignore").exists()


def test_the_plan_binds_the_managed_filenames_so_an_edit_of_the_other_file_is_a_changed_plan(
    tmp_path: Path,
) -> None:
    """P1 (r1 #2): a plan that names only .gitignore, then .gitattributes is edited: the digest differs and apply
    refuses, writing neither file."""
    root = _project(tmp_path, branch="trunk", main_line="trunk")
    _restore_managed(root)
    (root / ".benchhand/.gitignore").write_text("*\n")
    planner = SetupPlanner([StorageSource()], root.parent)
    reviewed = planner.plan(root)
    assert [item.destination for item in reviewed.result.steps] == ["~/lamp/.benchhand/.gitignore"]
    (root / ".benchhand/.gitattributes").write_text("edited\n")
    before = _files(root)

    arguments = SetupInput(apply=True, consent=True, plan_sha256=reviewed.result.plan_sha256)
    applied = planner.call(root, arguments)

    assert applied.refusal == "setup.plan_changed"
    assert _files(root) == before


def test_a_managed_file_edited_after_the_final_replan_refuses_the_restore_before_it_writes(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """P1 (r1 #2): the file set to restore is rechecked in storage, under the lock, against the planned set."""
    root = _project(tmp_path, branch="trunk", main_line="trunk")
    _restore_managed(root)
    (root / ".benchhand/.gitignore").write_text("*\n")

    def edit() -> None:
        (root / ".benchhand/.gitattributes").write_text("edited\n")

    _, applied, _ = _apply_after(root, monkeypatch, edit)

    assert _states(applied) == {MANAGED_FILES_STEP: "skipped"}
    assert "managed files that need restoring changed" in (_skips(applied)[MANAGED_FILES_STEP] or "")
    assert (root / ".benchhand/.gitignore").read_text() == "*\n"
    assert (root / ".benchhand/.gitattributes").read_text() == "edited\n"


def test_a_product_saved_before_the_main_line_write_still_reports_the_managed_files_restored(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """FR-039 (round fix-remerge5): the editor saves the product while git judges the tracking. The main-line step
    fails with the editor's bytes kept, and the managed-files step still reports the two files storage restored
    before that conflict."""
    root = _project(tmp_path, branch="trunk")
    product = root / "design/product.yaml"
    saved = product.read_bytes() + b"# saved by the editor\n"
    real_tracking = project_setup._tracking

    def judged_then_saved(*args: Any) -> Any:
        found = real_tracking(*args)
        product.write_bytes(saved)
        return found

    monkeypatch.setattr(project_setup, "_tracking", judged_then_saved)

    _, applied = _apply(root)

    assert _states(applied) == {MANAGED_FILES_STEP: "done", MAIN_LINE_STEP: "failed"}
    assert applied.written == tuple(f"~/lamp/.benchhand/{name}" for name in (".gitignore", ".gitattributes"))
    assert [finding.code for finding in applied.findings] == ["record.changed_on_disk"]
    assert product.read_bytes() == saved
    assert (root / ".benchhand/.gitignore").is_file()
    assert (root / ".benchhand/.gitattributes").is_file()


def _refused_once(*_: object) -> SetupRefused:
    finding = Finding.model_validate(
        {"code": "storage.path_refused", "severity": "error", "subject": "x", "message": "refused."}
    )
    return SetupRefused((finding,))


def _raise_once(*_: object) -> SetupRefused:
    raise OSError(errno.EACCES, "denied")


@pytest.mark.parametrize("first", [_refused_once, _raise_once])
def test_a_storage_failure_is_kept_for_the_apply_and_storage_is_called_once(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, first: Callable[..., SetupRefused]
) -> None:
    """P1 (r1 #3): the main-line step reports the failure of the managed-files step's call, and doesn't call
    storage again to succeed where the first call failed."""
    root = _project(tmp_path, branch="trunk")
    calls: list[int] = []
    real = steps.setup

    def counted(*args: Any, **kwargs: Any) -> Any:
        calls.append(1)
        return first(*args) if len(calls) == 1 else real(*args, **kwargs)

    monkeypatch.setattr(steps, "setup", counted)

    _, applied = _apply(root)

    assert calls == [1]
    assert _states(applied) == {MANAGED_FILES_STEP: "failed", MAIN_LINE_STEP: "failed"}
    assert applied.written == ()
    assert not (root / ".benchhand/.gitignore").exists()


def test_a_planner_reused_for_a_second_apply_keeps_nothing_of_the_first(tmp_path: Path) -> None:
    """P1 (r1 #3): a managed-files-only apply on a detached HEAD, then the branch is attached: the new
    main-line-only plan is applied by its own storage call, not skipped from the old result."""
    root = _project(tmp_path, branch="trunk")
    _git(root, "checkout", "-q", "--detach")
    planner = SetupPlanner([StorageSource()], root.parent)

    def apply() -> SetupOutcome:
        reviewed = planner.plan(root)
        return planner.call(
            root, SetupInput(apply=True, consent=True, plan_sha256=reviewed.result.plan_sha256)
        )

    assert _states(apply()) == {MANAGED_FILES_STEP: "done"}
    _git(root, "checkout", "-q", "trunk")

    second = apply()

    assert _states(second) == {MAIN_LINE_STEP: "done"}
    assert yaml.safe_load((root / "design/product.yaml").read_text())["storage"] == {"main_line": "trunk"}


_INTERRUPTED_WRITER = """
import sys
from pathlib import Path

from benchhand_core.record import store
from benchhand_core.record.store import commit

root, path, text = Path(sys.argv[1]), sys.argv[2], sys.argv[3]
real = commit._write_target

def replaced_then_wait(root, at, data):
    real(root, at, data)
    if at == path:
        print("stopped", flush=True)
        sys.stdin.read()

commit._write_target = replaced_then_wait
with store.RecordTransaction(root) as transaction:
    transaction.write(path, text)
"""


def _interrupt_a_record_writer(root: Path, path: str, text: str) -> None:
    """A record writer killed after it replaced ``path``: its journal stays, and ``path`` holds ``text``."""
    command = [sys.executable, "-c", _INTERRUPTED_WRITER, str(root), path, text]
    with subprocess.Popen(command, stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True) as process:
        try:
            expect_line(process, "stopped\n")
        finally:
            process.kill()
            process.wait(60)
    assert (root / ".benchhand/record-txn/journal").is_file()


def test_an_interrupted_record_journal_refuses_the_preview_and_the_apply_and_rolls_nothing_back(
    tmp_path: Path,
) -> None:
    """P1 (r1 #4): setup names no file of the journal, so it never restores one."""
    root = _project(tmp_path, branch="trunk")
    (root / "design/notes.md").write_text("keep me\n")
    _interrupt_a_record_writer(root, "design/notes.md", "interrupted\n")
    before = _files(root)

    reviewed, applied = _apply(root)

    for outcome in (reviewed, applied):
        assert outcome.refusal == "setup.source_failed"
        assert "RecordTransactionError" in outcome.findings[0].message
    assert _files(root) == before


def test_a_journal_left_after_the_final_replan_refuses_the_step_before_it_recovers_anything(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """P1 (r1 #4): the check runs again under the apply lock, before the transaction opens and recovers."""
    root = _project(tmp_path, branch="trunk")
    (root / "design/notes.md").write_text("keep me\n")

    def interrupted() -> None:
        _interrupt_a_record_writer(root, "design/notes.md", "interrupted\n")

    _, applied, _ = _apply_after(root, monkeypatch, interrupted)

    assert _states(applied) == {MANAGED_FILES_STEP: "failed", MAIN_LINE_STEP: "failed"}
    assert [finding.code for finding in applied.findings] == ["record.transaction_open"] * 2
    assert (root / "design/notes.md").read_text() == "interrupted\n"
    assert (root / ".benchhand/record-txn/journal").is_file()
    assert yaml.safe_load((root / "design/product.yaml").read_text()).get("storage") is None


@pytest.mark.parametrize(("detached", "cause"), [(False, "outside git"), (True, "on a detached HEAD")])
def test_a_clean_project_with_no_branch_says_why_it_records_no_main_line(
    tmp_path: Path, detached: bool, cause: str
) -> None:
    """P2 (r1 #6): with nothing to restore the plan has no step, and its one note names the actual cause."""
    root = _project(tmp_path, branch="trunk" if detached else None)
    if detached:
        _git(root, "checkout", "-q", "--detach")
    _restore_managed(root)

    reviewed, applied = _apply(root)

    for outcome in (reviewed, applied):
        assert outcome.result.steps == [] and outcome.refusal is None
        [note] = outcome.findings
        assert (note.code, note.severity.value) == ("setup.no_main_line", "info")
        assert note.message == f"No main line is recorded: the project is {cause}."
    assert render_plan(reviewed).startswith("Nothing to set up")


def test_a_clean_project_with_a_main_line_has_no_note(tmp_path: Path) -> None:
    root = _project(tmp_path, branch=None, main_line="trunk")
    _restore_managed(root)

    reviewed, applied = _apply(root)

    assert (reviewed.findings, applied.findings) == ((), ())


def test_a_detached_head_is_named_in_the_managed_files_reason(tmp_path: Path) -> None:
    root = _project(tmp_path, branch="trunk")
    _git(root, "checkout", "-q", "--detach")

    reviewed, _ = _apply(root)

    assert reviewed.result.steps[0].reason.endswith(
        "No main line is recorded: the project is on a detached HEAD."
    )
    assert reviewed.findings == ()
