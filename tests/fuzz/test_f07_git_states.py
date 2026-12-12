# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""F7 git states (spec 017 FR-032, FR-034, FR-048, US6 scenario 3, research R9).

The matrix crosses every git state with every tool family that reads or writes git, with no random cell. Each
copy gets its own ``.git``, built with real ``git`` with the inherited ``GIT_*`` variables cleared and discovery
stopped at the copy's parent. Each cell runs every runnable tool of its family with its seed arguments on the
copy, through the debug entry, judged on O1 to O5 and O7 with O6 on the sample; a call that changes ``.git`` fails
O5. Families and skips are F6's (``test_f06_tree_damage.py``). Today only the ``recheck`` family runs."""

from __future__ import annotations

import subprocess
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import pytest
from release_eval.boundary import ProjectCopies
from release_eval.budget import CAP_SECONDS, MATRIX_BUDGET, ROUND_BUDGETS, Deadline
from release_eval.fuzz import DebugWorker, FuzzCell, FuzzRun
from release_eval.oracles import tree_snapshot
from release_eval.runner import ContainedRun
from release_eval.tree_states import (
    EnclosingRepositoryError,
    GitState,
    GitStates,
    TreeStateCell,
    cleared_environment,
    discovers_repository,
    git_environment,
)
from test_f06_tree_damage import (
    ARGUMENTS,
    LIMITS,
    MATRIX_FILE,
    TreeContext,
    assert_clean,
    tree_context,
)

pytestmark = pytest.mark.fuzz

GIT_FAMILIES = ["env", "recheck", "version"]
"""The families whose tools read or write git, by their specs: the descriptors carry no git flag."""
MATRIX_CASES = [f"F7/{state}/{family}" for state in GitState for family in GIT_FAMILIES]


def build_f07_run(
    seed_project: Path, tmp_path_factory: pytest.TempPathFactory, context: TreeContext
) -> FuzzRun:
    """Every F7 cell, each made on first use on its own project copies, under the target's one 30-minute cap."""
    deadline = Deadline.after(CAP_SECONDS["F7"])

    def make(case: str) -> FuzzCell:
        copies = ProjectCopies.plant(tmp_path_factory.mktemp("f07-cell"), seed_project)
        states = GitStates(seed_project, copies.work.parent, MATRIX_FILE)
        return context.cell(case, copies, states.prepare, MATRIX_BUDGET, deadline)

    return FuzzRun("F7", frozenset(MATRIX_CASES), make)


def matrix_input(state: str, family: str) -> dict[str, str]:
    return {"family": family, "state": state}


@pytest.fixture(scope="session")
def f07_context(
    request: pytest.FixtureRequest, debug_view: list[str], debug_worker: DebugWorker
) -> TreeContext:
    return tree_context(request, debug_view, GIT_FAMILIES, debug_worker)


@pytest.fixture(scope="session")
def f07_run(
    seed_project: Path, tmp_path_factory: pytest.TempPathFactory, f07_context: TreeContext
) -> FuzzRun:
    """Every F7 cell of the session's generation. The replay ran before, in ``test_f00_replay.py``."""
    return build_f07_run(seed_project, tmp_path_factory, f07_context)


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
    assert len(MATRIX_CASES) == 21
    assert all(case.split("/")[1] in set(GitState) for case in MATRIX_CASES)
    assert ROUND_BUDGETS["F7", "matrix"] == 0


@pytest.mark.parametrize("case", MATRIX_CASES)
def test_f07_matrix_cell(case: str, f07_run: FuzzRun, f07_context: TreeContext, round_dir: Path) -> None:
    state, family = case.split("/")[1:]
    f07_context.families.require(family)
    cell = f07_run.cell(case)

    cell.run_matrix(matrix_input(state, family))

    assert_clean(cell, round_dir)


# Each copy's own .git, and discovery that stays in the copy (FR-048, R9)


def make_repository(root: Path) -> None:
    root.mkdir(parents=True)
    environment = cleared_environment()
    for argv in (
        ["init", "-q"],
        ["-c", "user.name=e", "-c", "user.email=e@x.invalid", "commit", "-q", "--allow-empty", "-m", "x"],
    ):
        subprocess.run(["git", "-C", str(root), *argv], env=environment, check=True, capture_output=True)


def test_each_f7_copy_gets_its_own_git_whatever_git_dir_and_git_work_tree_say(
    tmp_path: Path, seed_project: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    decoy = tmp_path / "decoy"
    make_repository(decoy)
    before = tree_snapshot(decoy)
    monkeypatch.setenv("GIT_DIR", str(decoy / ".git"))
    monkeypatch.setenv("GIT_WORK_TREE", str(decoy))
    scratch = tmp_path / "scratch"
    scratch.mkdir()
    root = scratch / "work"

    GitStates(seed_project, scratch, MATRIX_FILE).prepare(root, matrix_input("mid_merge", "recheck"))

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
    tmp_path: Path, seed_project: Path, f07_context: TreeContext
) -> None:
    checkout = tmp_path / "checkout"
    make_repository(checkout)
    scratch = checkout / "scratch"
    scratch.mkdir()
    copies = ProjectCopies.plant(scratch, seed_project)
    tool = RecordingTool()
    cell = TreeStateCell(
        "F7/no_repository/recheck",
        "F7",
        {"recheck": ("recheck.verify",)},
        ARGUMENTS,
        LIMITS,
        tool,
        copies,
        GitStates(seed_project, scratch, MATRIX_FILE).prepare,
        f07_context.volatile,
    )

    with pytest.raises(
        EnclosingRepositoryError, match=f"under the repository {(checkout / '.git').resolve()}"
    ):
        cell.check(matrix_input("no_repository", "recheck"), 1)

    assert not (copies.work / ".git").exists()
    assert discovers_repository(copies.work, git_environment(copies.work)) is None
    assert tool.calls == []
