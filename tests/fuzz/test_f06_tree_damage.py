# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""F6 tree damage (spec 017 FR-032, FR-034, FR-036, FR-048, US6 scenarios 1 and 4, research R8).

The matrix crosses every damage kind with every tool family of the registry's descriptors, a family being the
part of a tool's name before its first dot. It runs on one representative record file kind, a part file, where the
families read and write files the same way. Then come the random combinations of the budget. Each cell runs every
runnable tool of its family with its seed arguments on a fresh damaged copy, through the debug entry (FR-034, O1 to
O5 and O7, O6 on the sample). A tool is skipped as F1 skips it: an admin tool is refused at dispatch on ``debug``,
a tool behind a release flag off by default isn't offered, and a stub-list tool's body isn't built. A family with
no runnable tool skips, naming each tool's reason; any other missing tool fails. Today only the ``recheck`` family
runs: ``recheck.verify`` and ``recheck.stamp``."""

from __future__ import annotations

import dataclasses
import json
import os
import random
import shutil
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import pytest
from benchhand_core.record import documents
from release_eval.boundary import ProjectCopies
from release_eval.budget import CAP_SECONDS, MATRIX_BUDGET, BudgetCounter, Deadline, target_budget
from release_eval.fuzz import DebugWorker, FuzzCell, FuzzRun
from release_eval.oracles import CaseKind, OracleId, Outcome, applicable_oracles, declared_limit
from release_eval.runner import ContainedRun, OutsideScratchError
from release_eval.tree_states import (
    OFFSET_LIMIT,
    DamageKind,
    Prepare,
    TreeDamage,
    TreeStateCell,
    damage_combinations,
)
from test_f01_tool_arguments import ENTRIES, OFF_FLAGS, STUB_BEADS, TOOLS, is_admin, seed_arguments

pytestmark = pytest.mark.fuzz

FAMILIES = sorted({tool.split(".")[0] for tool in TOOLS})
MATRIX_FILE = documents.part("LMP-0001").path
"""The representative record file the matrix damages: a part file."""
MATRIX_CASES = [f"F6/{kind}/{family}" for kind in DamageKind for family in FAMILIES]
RANDOM_CASE = "F6/random"
ARGUMENTS = {tool: json.dumps(seed_arguments(tool)) for tool in TOOLS}
LIMITS = {tool: declared_limit(tool, None) for tool in TOOLS}


def why_not_runnable(tool: str, offered: list[str]) -> str | None:
    """Why ``tool`` doesn't run on ``debug``, None when it does; a tool missing for no known reason fails."""
    if is_admin(tool):
        stub = f", and its body is a stub until {STUB_BEADS[tool]}" if tool in STUB_BEADS else ""
        return f"{tool} is admin, refused at dispatch on debug{stub}"
    if tool not in offered:
        flag = ENTRIES[tool]["descriptor"].get("flag")
        if flag in OFF_FLAGS:
            return f"{tool} is behind the release flag {flag}, off by default"
        if tool not in STUB_BEADS:
            pytest.fail(f"{tool} isn't offered on surface debug, and no flag or stub bead says why")
    if tool in STUB_BEADS:
        return f"{tool}: only its descriptor ships, until {STUB_BEADS[tool]}"
    return None


@dataclass(frozen=True)
class Families:
    """Each family's runnable tools, and why each family with none is skipped."""

    runnable: dict[str, tuple[str, ...]]
    skipped: dict[str, str]

    @classmethod
    def of(cls, offered: list[str], families: list[str] = FAMILIES) -> Families:
        runnable: dict[str, tuple[str, ...]] = {}
        skipped: dict[str, str] = {}
        for family in families:
            tools = [tool for tool in TOOLS if tool.split(".")[0] == family]
            reasons = {tool: why_not_runnable(tool, offered) for tool in tools}
            running = tuple(tool for tool, reason in reasons.items() if reason is None)
            if running:
                runnable[family] = running
            else:
                skipped[family] = f"{family} has no runnable tool: " + "; ".join(
                    reason for reason in reasons.values() if reason is not None
                )
        return cls(runnable, skipped)

    def require(self, family: str) -> None:
        if family in self.skipped:
            pytest.skip(self.skipped[family])


@dataclass(frozen=True)
class TreeContext:
    """What every F6 or F7 cell of a run shares: the runnable families, O6's dropped fields, the budget counter,
    the run's seed and the caller."""

    families: Families
    volatile: dict[str, frozenset[str]]
    counter: BudgetCounter
    seed: int
    caller: Any

    def cell(
        self, case: str, copies: ProjectCopies, prepare: Prepare, budget: int, deadline: Deadline | None
    ) -> FuzzCell:
        """The cell ``case`` of its target, named by the case id's first part."""
        target = case.split("/")[0]
        check = TreeStateCell(
            case,
            target,
            self.families.runnable,
            ARGUMENTS,
            LIMITS,
            self.caller,
            copies,
            prepare,
            self.volatile,
            deadline,
        )
        return FuzzCell(
            target=target,
            cell=case,
            budget=self.counter.cell(case, budget),
            check=check.check,
            applicable=lambda index: applicable_oracles(CaseKind.fuzz, target, index),
            seed=self.seed,
            deadline=deadline,
        )


def part_files(seed_project: Path) -> tuple[str, ...]:
    """Every part file of the seeded project, the record kind the random combinations damage."""
    return tuple(
        sorted(
            path.relative_to(seed_project).as_posix()
            for path in seed_project.glob("design/parts/*/part.yaml")
        )
    )


def matrix_input(kind: str, family: str, seed: int) -> dict[str, Any]:
    """The one example of the matrix cell of ``kind`` and ``family``, its offset drawn from the run's seed."""
    offset = random.Random(f"{seed}/{kind}/{family}").randrange(OFFSET_LIMIT)
    return {"family": family, "damages": [{"kind": kind, "file": MATRIX_FILE, "offset": offset}]}


def build_f06_run(
    debug_worker: DebugWorker,
    seed_project: Path,
    tmp_path_factory: pytest.TempPathFactory,
    context: TreeContext,
) -> FuzzRun:
    """Every F6 cell, each made on first use on its own project copies, under the target's one 60-minute cap."""
    deadline = Deadline.after(CAP_SECONDS["F6"])
    random_budget = target_budget(os.environ.get("HYPOTHESIS_PROFILE", "ci"), "F6", "random")

    def make(case: str) -> FuzzCell:
        copies = ProjectCopies.plant(tmp_path_factory.mktemp("f06-cell"), seed_project)
        damage = TreeDamage(seed_project, copies.work.parent, part_files(seed_project))
        budget = random_budget if case == RANDOM_CASE else MATRIX_BUDGET
        return context.cell(case, copies, damage.prepare, budget, deadline)

    return FuzzRun("F6", frozenset([*MATRIX_CASES, RANDOM_CASE]), make)


def tree_context(
    request: pytest.FixtureRequest, offered: list[str], families: list[str], caller: DebugWorker
) -> TreeContext:
    return TreeContext(
        Families.of(offered, families),
        request.getfixturevalue("o6_volatile_fields"),
        request.getfixturevalue("fuzz_budget"),
        request.getfixturevalue("fuzz_seed"),
        caller,
    )


@pytest.fixture(scope="session")
def f06_context(
    request: pytest.FixtureRequest, debug_view: list[str], debug_worker: DebugWorker
) -> TreeContext:
    return tree_context(request, debug_view, FAMILIES, debug_worker)


@pytest.fixture(scope="session")
def f06_run(
    debug_worker: DebugWorker,
    seed_project: Path,
    tmp_path_factory: pytest.TempPathFactory,
    f06_context: TreeContext,
) -> FuzzRun:
    """Every F6 cell of the session's generation. The replay ran before, in ``test_f00_replay.py``."""
    return build_f06_run(debug_worker, seed_project, tmp_path_factory, f06_context)


def assert_clean(cell: FuzzCell, round_dir: Path) -> None:
    """Write what failed to the round, and fail on any failure, incomplete example, or budget left unspent."""
    written = cell.finish(round_dir)
    assert cell.budget.incomplete == 0, f"{cell.budget.incomplete} examples left an oracle unobserved"
    assert not cell.failures, f"{cell.failures[0][1]}; written to {[str(path) for path in written]}"
    assert cell.budget.spent, cell.budget.report()


# The matrix and the random combinations (FR-032)


def test_the_f06_matrix_crosses_every_damage_kind_with_every_tool_family() -> None:
    assert FAMILIES == [
        "config",
        "env",
        "flow",
        "jobs",
        "provider",
        "recheck",
        "rules",
        "selection",
        "version",
    ]
    assert [kind.value for kind in DamageKind] == [
        "truncate",
        "unreadable",
        "empty",
        "directory",
        "stale_lock",
        "half_written_temporary",
    ]
    assert len(MATRIX_CASES) == 54
    assert MATRIX_FILE == "design/parts/LMP-0001/part.yaml"


def test_only_the_recheck_family_runs_on_debug_today(f06_context: TreeContext) -> None:
    assert f06_context.families.runnable == {"recheck": ("recheck.stamp", "recheck.verify")}


@pytest.mark.parametrize("case", MATRIX_CASES)
def test_f06_matrix_cell(case: str, f06_run: FuzzRun, f06_context: TreeContext, round_dir: Path) -> None:
    kind, family = case.split("/")[1:]
    f06_context.families.require(family)
    cell = f06_run.cell(case)

    cell.run_matrix(matrix_input(kind, family, f06_context.seed))

    assert_clean(cell, round_dir)


def test_f06_random_combinations(
    f06_run: FuzzRun, f06_context: TreeContext, seed_project: Path, round_dir: Path
) -> None:
    assert f06_context.families.runnable, "no tool family runs on debug"
    cell = f06_run.cell(RANDOM_CASE)

    cell.generate(damage_combinations(f06_context.families.runnable, part_files(seed_project)))

    assert_clean(cell, round_dir)


# The oracles catch a tool that loses data or passes a damaged record (FR-036)


@dataclass
class FixtureTool:
    """The debug-entry worker with one fault planted in each call: ``overwrite`` writes over the matrix file after
    the real call, and ``passes`` turns the real verdict into a pass."""

    worker: DebugWorker
    overwrite: bool = False
    passes: bool = False
    calls: list[str] = field(default_factory=list)

    def call_envelope(
        self, project: Path, tool: str, arguments: str, deadline_seconds: float
    ) -> tuple[ContainedRun, dict[str, Any] | None]:
        self.calls.append(tool)
        run, envelope = self.worker.call_envelope(project, tool, arguments, deadline_seconds)
        if self.overwrite:
            (project / MATRIX_FILE).write_text("id: LMP-0001\n", encoding="utf-8")
        if self.passes and envelope is not None and isinstance(envelope.get("payload"), dict):
            envelope = {**envelope, "payload": {**envelope["payload"], "status": "pass"}}
        return run, envelope


def fixture_cell(
    tool: FixtureTool, tmp_path: Path, seed_project: Path, f06_context: TreeContext
) -> TreeStateCell:
    copies = ProjectCopies.plant(tmp_path, seed_project)
    damage = TreeDamage(seed_project, tmp_path, part_files(seed_project))
    families = dataclasses.replace(f06_context.families, runnable={"recheck": ("recheck.verify",)})
    return TreeStateCell(
        "F6/truncate/recheck",
        "F6",
        families.runnable,
        ARGUMENTS,
        LIMITS,
        tool,
        copies,
        damage.prepare,
        f06_context.volatile,
    )


def test_a_fixture_tool_that_overwrites_a_truncated_file_fails_o5_as_data_loss(
    debug_worker: DebugWorker, tmp_path: Path, seed_project: Path, f06_context: TreeContext
) -> None:
    cell = fixture_cell(FixtureTool(debug_worker, overwrite=True), tmp_path, seed_project, f06_context)

    judged = cell.check(matrix_input("truncate", "recheck", 0), 1)

    assert judged.failure is not None
    assert (judged.failure.oracle, judged.failure.severity) == ("O5", "P0")
    assert judged.detail == f"the call changed {MATRIX_FILE}, which it must leave alone"


def test_a_fixture_tool_that_passes_a_check_on_an_unreadable_file_fails_o4_as_a_wrong_pass(
    debug_worker: DebugWorker, tmp_path: Path, seed_project: Path, f06_context: TreeContext
) -> None:
    cell = fixture_cell(FixtureTool(debug_worker, passes=True), tmp_path, seed_project, f06_context)

    judged = cell.check(matrix_input("unreadable", "recheck", 0), 1)

    result = judged.results[OracleId.O4]
    assert (result.outcome, result.severity, result.detail) == (
        Outcome.failed,
        "P0",
        "a passing verdict over a broken record",
    )


def test_the_real_tool_on_the_same_unreadable_file_passes_o4(
    debug_worker: DebugWorker, tmp_path: Path, seed_project: Path, f06_context: TreeContext
) -> None:
    cell = fixture_cell(FixtureTool(debug_worker), tmp_path, seed_project, f06_context)

    judged = cell.check(matrix_input("unreadable", "recheck", 0), 1)

    assert judged.failure is None
    assert judged.results[OracleId.O4].outcome is Outcome.passed


# Every damage is resolved against the scratch root first (FR-048)


@pytest.mark.parametrize("kind", sorted(set(DamageKind) - {DamageKind.stale_lock}))
def test_a_project_file_that_links_back_to_its_source_is_refused_before_the_source_changes(
    kind: DamageKind, tmp_path: Path, seed_project: Path
) -> None:
    source = tmp_path / "source" / "part.yaml"
    source.parent.mkdir()
    source.write_bytes((seed_project / MATRIX_FILE).read_bytes())
    linked = tmp_path / "linked-seed"
    shutil.copytree(seed_project, linked, symlinks=True)
    (linked / MATRIX_FILE).unlink()
    (linked / MATRIX_FILE).symlink_to(source)
    scratch = tmp_path / "scratch"
    scratch.mkdir()
    damage = TreeDamage(linked, scratch, (MATRIX_FILE,))
    before = {path.name: path.read_bytes() for path in source.parent.iterdir()}

    with pytest.raises(OutsideScratchError, match="outside the scratch root"):
        damage.prepare(
            scratch / "work", {"family": "recheck", "damages": [{"kind": kind, "file": MATRIX_FILE}]}
        )

    assert {path.name: path.read_bytes() for path in source.parent.iterdir()} == before
    assert source.stat().st_mode & 0o777 != 0
