# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""F7 git states (spec 017 FR-032, FR-034, FR-048, US6 scenario 3, research R9).

The matrix crosses every git state with every tool family that reads or writes git, with no random cell. Each
copy gets its own ``.git``, built with real ``git`` with the inherited ``GIT_*`` variables cleared and discovery
stopped at the copy's parent, and it is checked to be in its state by what git reports. Each cell runs every
runnable tool of its family with its seed arguments on the copy, and ``recheck.verify`` once more on HEAD, through
the debug entry, judged on O1 to O5 and O7 with O6 on the sample and on the literal result each state gives; a
call that changes ``.git`` fails O5. Families and skips are F6's (``test_f06_tree_damage.py``). Today the
``env`` family (``env.doctor``), the ``flow`` family (``flow.guide``), the ``project`` family (``project.open``),
the ``recheck`` family, the ``serve`` family (``serve.start``, ``serve.status`` and ``serve.stop``, bead bhn-bwoeb)
and the ``version`` family run."""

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
from release_eval.budget import CAP_SECONDS, MATRIX_BUDGET, ROUND_BUDGETS, Deadline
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
from test_f06_tree_damage import (
    ARGUMENTS,
    LIMITS,
    MATRIX_FILE,
    TreeContext,
    assert_clean,
    tree_context,
)

pytestmark = pytest.mark.fuzz

GIT_FAMILIES = ["env", "flow", "project", "recheck", "serve", "version"]
"""The families whose tools read or write git, by their specs: the descriptors carry no git flag. ``project.open``
finds the folder's repository and records its location under the repository's refs, and ``flow.guide`` reads that
record. ``serve.start``'s host reads the version tags and the build refs."""
MATRIX_CASES = [f"F7/{state}/{family}" for state in GitState for family in GIT_FAMILIES]


UNAVAILABLE = ExpectedOutcome("error", ("recheck.snapshot_unavailable",))
STAMP_MISSING = ExpectedOutcome("ok", ("recheck.stamp_missing",), verdict="fail")
NOT_STAGED = ExpectedOutcome("refused", ("recheck.decision_not_staged",))
MALFORMED_PRODUCT = ExpectedOutcome("error", ("recheck.malformed",), path="design/product.yaml")
STRAY = ExpectedOutcome("refused", ("recheck.stray_file",))
OUTCOMES: dict[GitState, tuple[ExpectedOutcome, ExpectedOutcome, ExpectedOutcome]] = {
    # verify on the index, verify on HEAD, stamp
    GitState.mid_merge: (UNAVAILABLE, STAMP_MISSING, UNAVAILABLE),
    GitState.mid_rebase: (UNAVAILABLE, STAMP_MISSING, UNAVAILABLE),
    GitState.detached_head: (STAMP_MISSING, STAMP_MISSING, NOT_STAGED),
    GitState.stale_index_lock: (UNAVAILABLE, STAMP_MISSING, UNAVAILABLE),
    GitState.shallow_clone: (STAMP_MISSING, UNAVAILABLE, NOT_STAGED),
    GitState.untracked_design: (MALFORMED_PRODUCT, MALFORMED_PRODUCT, STRAY),
    GitState.no_repository: (UNAVAILABLE, UNAVAILABLE, UNAVAILABLE),
}
"""The literal result of each call in each git state: the index and HEAD each have their own reads, and a shallow
clone's HEAD has no parent for the baseline."""
NOT_SEALED = ExpectedOutcome("error", ("version.not_sealed",))
"""``version.verify`` and ``version.parts`` in every git state: they read no git, and the seeded project has no sealed
version."""
STAGE_UNKNOWN = ExpectedOutcome("refused", ("chain.policy.stage_unknown",))
"""``version.seal`` in every git state: the chain's policy step refuses it before its body reads git (bhn-ibwg)."""
OLD_LAYOUT = ExpectedOutcome("error", ("project.old_layout",), path="design")
"""``project.open`` in every git state: the seeded project holds design/, the prototype's layout (C-33), which it
refuses before it looks for a repository, so no git state reaches it. The untracked-design copy still holds
design/ on disk, and the no-repository copy too."""
OPEN_GUIDE = ExpectedOutcome("ok", ())
"""``flow.guide`` in every git state: it reads the bound folder as ``project.open`` would open it, the same
old-layout refusal before any git read, so it gives the open-project guide with no findings."""
SERVE_START = ExpectedOutcome("error", ("project.old_layout",))
"""``serve.start`` in every git state: the inspection of the seeded project, the prototype's layout (C-33), refuses
before it binds a port or reads git, as F6 finds it whatever is damaged."""
SERVE_NONE_RUNNING = ExpectedOutcome("ok", ())
"""``serve.status`` and ``serve.stop`` in every git state: they read no file and find no serve running."""
V8_VERSION_TOOLS = frozenset(
    {"version.delete", "version.diff", "version.list", "version.restore", "version.save"}
)
V8_OLD_LAYOUT = ExpectedOutcome("error", ("project.old_layout",))
"""The v8 version tools in every git state: the inspection of the seeded project, the prototype's layout (C-33),
refuses before any git read."""
FLOW_MOVES = frozenset({"flow.advance", "flow.loop_back"})
FLOW_NO_PROJECT = ExpectedOutcome("error", ("flow.migration.no_project",))
"""The two flow moves in every git state: the seeded project, the prototype's layout (C-33), opens as no v8 project,
so each ends in the flow's no-project error before any git read."""
DOCTOR = ExpectedOutcome("ok", (), environment_prefix="doctor.")
"""``env.doctor`` in every git state: it reads only design/product.yaml (its FEA check) and no git. Its
``doctor.<check>.<status>`` findings depend on the host, so they are judged by rule (``environment_problem``): each is
a registered code, and the verdict is ``fail`` exactly when a check failed. F6's ``UNDAMAGED_OUTCOMES`` table says the same."""
COMMITTED = json.dumps({"committed": True})
VERIFY_ON_HEAD = {"recheck.verify": (COMMITTED,)}


FIXED: dict[str, ExpectedOutcome] = {
    "version.verify": NOT_SEALED,
    "version.parts": NOT_SEALED,
    "version.seal": STAGE_UNKNOWN,
    "project.open": OLD_LAYOUT,
    "flow.guide": OPEN_GUIDE,
    "env.doctor": DOCTOR,
    "serve.start": SERVE_START,
    "serve.status": SERVE_NONE_RUNNING,
    "serve.stop": SERVE_NONE_RUNNING,
    **dict.fromkeys(V8_VERSION_TOOLS, V8_OLD_LAYOUT),
    **dict.fromkeys(FLOW_MOVES, FLOW_NO_PROJECT),
}
"""The tools whose result is the same in every git state; ``recheck``'s depend on the state (:data:`OUTCOMES`)."""


def f07_expected(value: Any, tool: str, arguments: str) -> ExpectedOutcome:
    if tool in FIXED:
        return FIXED[tool]
    staged, committed, stamp = OUTCOMES[GitState(value["state"])]
    if tool == "recheck.stamp":
        return stamp
    if tool == "recheck.verify":
        return committed if json.loads(arguments).get("committed") else staged
    raise AssertionError(f"no intended result for {tool}")


def build_f07_run(
    seed_project: Path, tmp_path_factory: pytest.TempPathFactory, context: TreeContext
) -> FuzzRun:
    """Every F7 cell, each made on first use on its own project copies, under the target's one 30-minute cap."""
    deadline = Deadline.after(CAP_SECONDS["F7"])

    def make(case: str) -> FuzzCell:
        copies = ProjectCopies.plant(tmp_path_factory.mktemp("f07-cell"), seed_project)
        states = GitStates(seed_project, copies.work.parent, MATRIX_FILE)
        return context.cell(
            case, copies, states.prepare, f07_expected, MATRIX_BUDGET, deadline, VERIFY_ON_HEAD
        )

    return FuzzRun("F7", frozenset(MATRIX_CASES), make)


def matrix_input(state: str, family: str = "recheck") -> dict[str, str]:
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
    assert len(MATRIX_CASES) == 42
    assert GIT_FAMILIES == ["env", "flow", "project", "recheck", "serve", "version"]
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
    git(root, "init", "-q")
    git(root, "commit", "-q", "--allow-empty", "-m", "x")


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
        f07_expected,
        f07_context.volatile,
    )

    with pytest.raises(
        EnclosingRepositoryError, match=f"under the repository {(checkout / '.git').resolve()}"
    ):
        cell.check(matrix_input("no_repository", "recheck"), 1)

    assert not (copies.work / ".git").exists()
    assert discovers_repository(copies.work, git_environment(copies.work)) is None
    assert tool.calls == []


# Each state is the state git reports, and a state git refuses to enter stops the cell


def prepared(state: str, tmp_path: Path, seed_project: Path) -> Path:
    scratch = tmp_path / "scratch"
    scratch.mkdir()
    GitStates(seed_project, scratch, MATRIX_FILE).prepare(scratch / "work", matrix_input(state, "recheck"))
    return scratch / "work"


CONFLICT = "UU design/parts/LMP-0001/part.yaml"


def porcelain(root: Path, *paths: str) -> list[str]:
    return git(root, "status", "--porcelain", "--", *paths).splitlines()


def test_a_mid_merge_copy_has_merge_head_and_the_conflicted_file(tmp_path: Path, seed_project: Path) -> None:
    root = prepared("mid_merge", tmp_path, seed_project)

    assert (root / ".git/MERGE_HEAD").is_file()
    assert porcelain(root, "design") == [CONFLICT]


def test_a_mid_rebase_copy_has_its_rebase_folder_and_the_conflicted_file(
    tmp_path: Path, seed_project: Path
) -> None:
    root = prepared("mid_rebase", tmp_path, seed_project)

    assert (root / ".git/rebase-merge").is_dir()
    assert porcelain(root, "design") == [CONFLICT]


def test_a_detached_head_copy_has_no_branch(tmp_path: Path, seed_project: Path) -> None:
    root = prepared("detached_head", tmp_path, seed_project)

    assert git(root, "rev-parse", "--abbrev-ref", "HEAD") == "HEAD"


def test_a_stale_index_lock_copy_has_an_empty_index_lock(tmp_path: Path, seed_project: Path) -> None:
    root = prepared("stale_index_lock", tmp_path, seed_project)

    assert (root / ".git/index.lock").read_bytes() == b""


def test_a_shallow_clone_copy_has_a_shallow_file_and_one_commit(tmp_path: Path, seed_project: Path) -> None:
    root = prepared("shallow_clone", tmp_path, seed_project)

    assert (root / ".git/shallow").is_file()
    assert git(root, "rev-list", "--count", "HEAD") == "1"


def test_an_untracked_design_copy_has_design_untracked(tmp_path: Path, seed_project: Path) -> None:
    root = prepared("untracked_design", tmp_path, seed_project)

    assert git(root, "ls-files", "--", "design") == ""
    assert porcelain(root, "design") == ["?? design/"]


def test_a_merge_that_git_rejects_without_entering_mid_merge_stops_the_cell(
    tmp_path: Path, seed_project: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    home = tmp_path / "home"
    home.mkdir()
    (home / ".gitconfig").write_text("[merge]\n\tff = only\n", encoding="utf-8")
    monkeypatch.setenv("HOME", str(home))

    with pytest.raises(RuntimeError, match="isn't in the git state mid_merge"):
        prepared("mid_merge", tmp_path, seed_project)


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


# A shallow clone's HEAD has no parent, which only a verify on HEAD reaches


@dataclass
class RecordedWorker:
    """The debug-entry worker, recording each call's arguments, and answering a verify on HEAD as a whole clone
    would when ``whole``."""

    worker: DebugWorker
    whole: bool = False
    seen: list[tuple[str, str, list[str]]] = field(default_factory=list)

    def call_envelope(
        self, project: Path, tool: str, arguments: str, deadline_seconds: float
    ) -> tuple[ContainedRun, dict[str, Any] | None]:
        run, envelope = self.worker.call_envelope(project, tool, arguments, deadline_seconds)
        assert envelope is not None
        self.seen.append((tool, arguments, [item["code"] for item in envelope["findings"]]))
        if self.whole and '"committed": true' in arguments:
            finding = {"code": "recheck.stamp_missing", "severity": "error", "message": "m"}
            envelope = {**envelope, "status": "ok", "verdict": "fail", "findings": [finding]}
        return run, envelope


def shallow_cell(
    caller: RecordedWorker, tmp_path: Path, seed_project: Path, context: TreeContext
) -> TreeStateCell:
    copies = ProjectCopies.plant(tmp_path, seed_project)
    return TreeStateCell(
        "F7/shallow_clone/recheck",
        "F7",
        {"recheck": ("recheck.verify",)},
        ARGUMENTS,
        LIMITS,
        caller,
        copies,
        GitStates(seed_project, tmp_path, MATRIX_FILE).prepare,
        f07_expected,
        context.volatile,
        more_arguments=VERIFY_ON_HEAD,
    )


def test_the_shallow_cell_verifies_the_index_and_then_head_and_head_has_no_baseline(
    debug_worker: DebugWorker, tmp_path: Path, seed_project: Path, f07_context: TreeContext
) -> None:
    caller = RecordedWorker(debug_worker)

    judged = shallow_cell(caller, tmp_path, seed_project, f07_context).check(matrix_input("shallow_clone"), 1)

    assert judged.failure is None
    assert caller.seen == [
        ("recheck.verify", ARGUMENTS["recheck.verify"], ["recheck.stamp_missing"]),
        ("recheck.verify", COMMITTED, ["recheck.snapshot_unavailable"]),
    ]


def test_a_tool_that_reads_a_shallow_clone_s_head_as_a_whole_one_fails_o4(
    debug_worker: DebugWorker, tmp_path: Path, seed_project: Path, f07_context: TreeContext
) -> None:
    caller = RecordedWorker(debug_worker, whole=True)

    judged = shallow_cell(caller, tmp_path, seed_project, f07_context).check(matrix_input("shallow_clone"), 1)

    result = judged.results[OracleId.O4]
    assert result.outcome is Outcome.failed
    assert result.detail.startswith(
        "expected ExpectedOutcome(status='error', codes=('recheck.snapshot_unavailable',)"
    )
