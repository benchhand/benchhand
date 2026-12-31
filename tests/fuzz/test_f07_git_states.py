# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""F7 git states (spec 017 FR-032, FR-034, FR-048, US6 scenario 3, research R9).

The matrix crosses every git state with every tool family that reads or writes git, with no random cell. Each
copy of the v8 seed (``v8_seed_project``) gets its own ``.git``, built with real ``git`` with the inherited
``GIT_*`` variables cleared and discovery stopped at the copy's parent, and it is checked to be in its state by
what git reports. A cell runs where a kept tool's result names its git state (``release_eval.coverage.F7_REACHING``):
``version.save`` over a stale index lock, and the ``version`` family with no repository, through the debug entry on
``benchhand mcp``'s edge, judged on O1 to O5 and O7 with O6 on the sample and on the literal result each state gives,
a repository-specific one (``save.git_busy``, ``project.not_opened``, ``verify.no_project``), never the
prototype's ``project.old_layout``. A call that changes what its state is of the repository fails O5 at P0
(``tree_states.git_kept``). Every other cell is retired, named not covered in the round's report
(``coverage.uncovered``): the version family's results in the other states are those of their conflict bytes, their
missing refs or an attached head, and the other families' seed reached no git."""

from __future__ import annotations

import inspect
import json
import subprocess
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import pytest
from release_eval import tree_states
from release_eval.boundary import ProjectCopies
from release_eval.budget import MATRIX_BUDGET, ROUND_BUDGETS, Deadline, active_profile, cap_seconds
from release_eval.coverage import F7_REACHING, GIT_FAMILIES, uncovered
from release_eval.fuzz import DebugWorker, FuzzCell, FuzzRun
from release_eval.oracles import OracleId, Outcome, tree_snapshot
from release_eval.runner import ContainedRun
from release_eval.tree_states import (
    EnclosingRepositoryError,
    ExpectedOutcome,
    GitState,
    GitStates,
    TreeStateCell,
    discovers_repository,
    git,
    git_environment,
)
from test_f01_tool_arguments import seed_arguments
from test_f06_tree_damage import MATRIX_FILE, SAVED, TreeContext, assert_clean, tree_context

pytestmark = pytest.mark.fuzz

CROSSING = [f"F7/{state}/{family}" for state in GitState for family in GIT_FAMILIES]
MATRIX_CASES = sorted(F7_REACHING)
ARGUMENTS = {
    tool: json.dumps(seed_arguments(tool)) for tool in ("version.list", "version.save", "version.verify")
}
UNUSABLE = frozenset({GitState.shallow_clone, GitState.untracked_design, GitState.no_repository})
"""The states whose repository holds no record of the project's open: a depth-1 clone doesn't fetch the project's
refs, and a new repository or none has none, so each v8 tool answers that the project isn't opened here."""
NOT_OPENED = ExpectedOutcome("error", ("project.not_opened",))


def f07_expected(value: Any, tool: str, _arguments: str) -> ExpectedOutcome:
    """The literal result of ``tool`` in the example's git state on the v8 seed."""
    state = GitState(value["state"])
    if tool == "version.verify":
        code = "verify.no_project" if state in UNUSABLE else "verify.version_unknown"
        return ExpectedOutcome("error", (code,))
    if state in UNUSABLE:
        return NOT_OPENED
    if tool == "version.list":
        return ExpectedOutcome("ok", ())
    return {
        GitState.mid_merge: ExpectedOutcome("error", ("save.invalid",), path=MATRIX_FILE),
        GitState.mid_rebase: ExpectedOutcome("error", ("save.invalid",), path=MATRIX_FILE),
        GitState.detached_head: SAVED,
        GitState.stale_index_lock: ExpectedOutcome("error", ("save.git_busy",)),
    }[state]


def build_f07_run(
    seed_project: Path, tmp_path_factory: pytest.TempPathFactory, context: TreeContext
) -> FuzzRun:
    """Every F7 cell a kept tool reaches, each made on first use on its own copies of the v8 seed, under the
    target's one 30-minute cap."""
    deadline = Deadline.after(cap_seconds(active_profile(), "F7"))

    def make(case: str) -> FuzzCell:
        copies = ProjectCopies.plant(tmp_path_factory.mktemp("f07-cell"), seed_project)
        states = GitStates(seed_project, copies.work.parent, MATRIX_FILE)
        family = case.split("/")[2]
        return context.cell(
            case, {family: F7_REACHING[case]}, copies, states.prepare, f07_expected, MATRIX_BUDGET, deadline
        )

    return FuzzRun("F7", frozenset(MATRIX_CASES), make)


def matrix_input(state: str, family: str = "version") -> dict[str, str]:
    return {"family": family, "state": state}


@pytest.fixture(scope="session")
def f07_context(request: pytest.FixtureRequest, v8_worker: DebugWorker) -> TreeContext:
    return tree_context(request, v8_worker, ARGUMENTS)


@pytest.fixture(scope="session")
def f07_run(
    v8_seed_project: Path, tmp_path_factory: pytest.TempPathFactory, f07_context: TreeContext
) -> FuzzRun:
    """Every F7 cell of the session's generation. The replay ran before, in ``test_f00_replay.py``."""
    return build_f07_run(v8_seed_project, tmp_path_factory, f07_context)


def version_cell(
    context: TreeContext, seed: Path, scratch: Path, caller: Any, tools: tuple[str, ...]
) -> TreeStateCell:
    copies = ProjectCopies.plant(scratch, seed)
    return context.check(
        "F7/mid_merge/version",
        {"version": tools},
        copies,
        GitStates(seed, scratch, MATRIX_FILE).prepare,
        f07_expected,
        caller=caller,
    )


# The matrix (FR-032)


def test_the_f07_matrix_crosses_every_git_state_with_every_git_family_and_has_no_random_cell() -> None:
    assert [state.value for state in GitState] == [
        "mid_merge",
        "mid_rebase",
        "detached_head",
        "stale_index_lock",
        "shallow_clone",
        "untracked_design",
        "no_repository",
    ]
    assert len(CROSSING) == 35
    assert GIT_FAMILIES == ("env", "flow", "project", "serve", "version")
    retired = {cell for cell in uncovered() if cell.startswith("F7/")}
    assert set(MATRIX_CASES) | retired == set(CROSSING)
    assert set(MATRIX_CASES).isdisjoint(retired)
    assert MATRIX_CASES == ["F7/no_repository/version", "F7/stale_index_lock/version"]
    assert ROUND_BUDGETS["F7", "matrix"] == 0


@pytest.mark.parametrize(
    ("state", "why"),
    [
        ("mid_merge", "before it reads the merge"),
        ("mid_rebase", "before it reads the rebase"),
        ("detached_head", "no result names the detached head"),
        ("shallow_clone", "shallow or not"),
        ("untracked_design", "with the parts tracked"),
    ],
)
def test_a_version_cell_whose_result_doesn_t_name_its_git_state_is_retired(state: str, why: str) -> None:
    assert why in uncovered()[f"F7/{state}/version"]


@pytest.mark.parametrize("case", MATRIX_CASES)
def test_f07_matrix_cell(case: str, f07_run: FuzzRun, round_dir: Path) -> None:
    state, family = case.split("/")[1:]
    cell = f07_run.cell(case)

    cell.run_matrix(matrix_input(state, family))

    assert_clean(cell, round_dir)


@pytest.mark.parametrize("state", ["detached_head", "no_repository"])
def test_the_same_git_reading_call_gives_a_repository_specific_result(
    state: str, v8_worker: DebugWorker, v8_seed_project: Path, tmp_path: Path
) -> None:
    """``version.list`` reads the project's refs: on a repository it can use it lists them, and with none it says
    the project isn't opened there, never the prototype's refusal that made no git state matter."""
    root = tmp_path / "work"
    GitStates(v8_seed_project, tmp_path, MATRIX_FILE).prepare(root, matrix_input(state))

    _, envelope = v8_worker.call_envelope(root, "version.list", ARGUMENTS["version.list"], 60.0)

    assert envelope is not None
    codes = [finding["code"] for finding in envelope["findings"]]
    expected = ("ok", []) if state == "detached_head" else ("error", ["project.not_opened"])
    assert (envelope["status"], codes) == expected
    assert "project.old_layout" not in codes


# Each copy's own .git, and discovery that stays in the copy (FR-048, R9)


def make_repository(root: Path) -> None:
    root.mkdir(parents=True)
    git(root, "init", "-q")
    git(root, "commit", "-q", "--allow-empty", "-m", "x")


def test_each_f7_copy_gets_its_own_git_whatever_git_dir_and_git_work_tree_say(
    tmp_path: Path, v8_seed_project: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    decoy = tmp_path / "decoy"
    make_repository(decoy)
    before = tree_snapshot(decoy)
    monkeypatch.setenv("GIT_DIR", str(decoy / ".git"))
    monkeypatch.setenv("GIT_WORK_TREE", str(decoy))
    scratch = tmp_path / "scratch"
    scratch.mkdir()
    root = scratch / "work"

    GitStates(v8_seed_project, scratch, MATRIX_FILE).prepare(root, matrix_input("mid_merge", "version"))

    assert tree_snapshot(decoy) == before
    assert (root / ".git" / "MERGE_HEAD").is_file()
    assert discovers_repository(root, git_environment(root)) == str((root / ".git").resolve())
    assert "GIT_DIR" not in git_environment(root)
    assert "GIT_WORK_TREE" not in git_environment(root)


@dataclass
class RecordingTool:
    calls: list[str] = field(default_factory=list)

    def call_envelope(
        self, project: Path, tool: str, arguments: str, deadline_seconds: float
    ) -> tuple[ContainedRun, dict[str, Any] | None]:
        self.calls.append(tool)
        raise AssertionError(f"{tool} ran on {project}")


def test_the_no_repository_copy_under_a_checkout_finds_no_repository_and_runs_no_tool(
    tmp_path: Path, v8_seed_project: Path, f07_context: TreeContext
) -> None:
    checkout = tmp_path / "checkout"
    make_repository(checkout)
    scratch = checkout / "scratch"
    scratch.mkdir()
    tool = RecordingTool()
    cell = version_cell(f07_context, v8_seed_project, scratch, tool, ("version.verify",))
    copies = cell.copies

    with pytest.raises(
        EnclosingRepositoryError, match=f"under the repository {(checkout / '.git').resolve()}"
    ):
        cell.check(matrix_input("no_repository", "version"), 1)

    assert not (copies.work / ".git").exists()
    assert discovers_repository(copies.work, git_environment(copies.work)) is None
    assert tool.calls == []


# Each state is the state git reports, and a state git refuses to enter stops the cell


def prepared(state: str, tmp_path: Path, seed_project: Path) -> Path:
    scratch = tmp_path / "scratch"
    scratch.mkdir()
    GitStates(seed_project, scratch, MATRIX_FILE).prepare(scratch / "work", matrix_input(state, "version"))
    return scratch / "work"


CONFLICT = f"UU {MATRIX_FILE}"


def porcelain(root: Path, *paths: str) -> list[str]:
    return git(root, "status", "--porcelain", "--", *paths).splitlines()


def test_a_mid_merge_copy_has_merge_head_and_the_conflicted_file(
    tmp_path: Path, v8_seed_project: Path
) -> None:
    root = prepared("mid_merge", tmp_path, v8_seed_project)

    assert (root / ".git/MERGE_HEAD").is_file()
    assert porcelain(root, "parts") == [CONFLICT]


def test_a_mid_rebase_copy_has_its_rebase_folder_and_the_conflicted_file(
    tmp_path: Path, v8_seed_project: Path
) -> None:
    root = prepared("mid_rebase", tmp_path, v8_seed_project)

    assert (root / ".git/rebase-merge").is_dir()
    assert porcelain(root, "parts") == [CONFLICT]


def test_a_detached_head_copy_has_no_branch(tmp_path: Path, v8_seed_project: Path) -> None:
    root = prepared("detached_head", tmp_path, v8_seed_project)

    assert git(root, "rev-parse", "--abbrev-ref", "HEAD") == "HEAD"


def test_a_stale_index_lock_copy_has_an_empty_index_lock(tmp_path: Path, v8_seed_project: Path) -> None:
    root = prepared("stale_index_lock", tmp_path, v8_seed_project)

    assert (root / ".git/index.lock").read_bytes() == b""


def test_a_shallow_clone_copy_has_a_shallow_file_and_one_commit(
    tmp_path: Path, v8_seed_project: Path
) -> None:
    root = prepared("shallow_clone", tmp_path, v8_seed_project)

    assert (root / ".git/shallow").is_file()
    assert git(root, "rev-list", "--count", "HEAD") == "1"


def test_an_untracked_design_copy_has_its_record_folder_untracked(
    tmp_path: Path, v8_seed_project: Path
) -> None:
    root = prepared("untracked_design", tmp_path, v8_seed_project)

    assert git(root, "ls-files", "--", "parts") == ""
    assert porcelain(root, "parts") == ["?? parts/"]


def test_a_merge_that_git_rejects_without_entering_mid_merge_stops_the_cell(
    tmp_path: Path, v8_seed_project: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    home = tmp_path / "home"
    home.mkdir()
    (home / ".gitconfig").write_text("[merge]\n\tff = only\n", encoding="utf-8")
    monkeypatch.setenv("HOME", str(home))

    with pytest.raises(RuntimeError, match="isn't in the git state mid_merge"):
        prepared("mid_merge", tmp_path, v8_seed_project)


# Every git call of the setup is bounded


def test_a_git_call_of_the_setup_that_stalls_ends_at_its_bound(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    root = tmp_path / "repository"
    make_repository(root)
    hook = root / ".git/hooks/pre-commit"
    hook.write_text("#!/bin/sh\nsleep 5\n", encoding="utf-8")
    hook.chmod(0o755)
    monkeypatch.setattr(tree_states, "GIT_SECONDS", 1.0)

    with pytest.raises(subprocess.TimeoutExpired):
        git(root, "commit", "-q", "--allow-empty", "-m", "stalls")


def test_the_seed_fixture_and_the_f07_helper_run_git_only_through_the_bounded_helper() -> None:
    conftest = Path(__file__).with_name("conftest.py").read_text(encoding="utf-8")

    assert "subprocess" not in conftest
    assert "subprocess" not in inspect.getsource(make_repository)


# A pass over a state whose record git doesn't give whole is a wrong pass (FR-036)


@dataclass
class PassingTool:
    """The debug-entry worker with one fault planted: the real call's result becomes a schema-valid public pass."""

    worker: DebugWorker

    def call_envelope(
        self, project: Path, tool: str, arguments: str, deadline_seconds: float
    ) -> tuple[ContainedRun, dict[str, Any] | None]:
        run, envelope = self.worker.call_envelope(project, tool, arguments, deadline_seconds)
        if envelope is not None:
            envelope = {**envelope, "status": "ok", "verdict": "pass", "findings": []}
        return run, envelope


def test_a_fixture_tool_that_passes_a_check_in_a_mid_merge_fails_o4_as_a_wrong_pass(
    v8_worker: DebugWorker, tmp_path: Path, v8_seed_project: Path, f07_context: TreeContext
) -> None:
    """A mid-merge's record isn't whole, so no check over it may pass."""
    cell = version_cell(f07_context, v8_seed_project, tmp_path, PassingTool(v8_worker), ("version.verify",))

    judged = cell.check(matrix_input("mid_merge"), 1)

    wrong = judged.results[OracleId.O4]
    assert (wrong.outcome, wrong.severity, wrong.detail) == (
        Outcome.failed,
        "P0",
        "a passing verdict over a broken record",
    )
    assert judged.results[OracleId.O3].outcome is Outcome.passed
