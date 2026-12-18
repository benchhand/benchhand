# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""F4 CEL (spec 017 FR-027 to FR-030, US5 scenario 3, research R1).

Each scope the host packages is its own expression cell, and the mutated rule lists and bundles are one more. The
scopes, their variables and their output types come from the packaged scope declarations, and the bases of the
rule-list cell are benchhand's own shipped lists with their bundles, so no shape is written here (FR-029). The
debug-entry worker checks each expression through ``CelHost.check`` and judges each project rule list through
``cel.bundle.load_bundle``, outside this process (``release_eval.cel_fuzz``)."""

from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path

import pytest
from release_eval.boundary import ProjectCopies
from release_eval.budget import CAP_SECONDS, BudgetCounter, Deadline, target_budget
from release_eval.cel_fuzz import (
    ExpressionCell,
    RuleListCell,
    Scope,
    expressions,
    rule_lists,
    scopes,
    shipped_rule_lists,
)
from release_eval.fuzz import DebugWorker, FuzzCell, FuzzRun
from release_eval.oracles import CaseKind, applicable_oracles, declared_limit

pytestmark = pytest.mark.fuzz

SCOPES = {scope.name: scope for scope in scopes()}
BASES = {base.kind: base for base in shipped_rule_lists()}
RULE_LISTS_CELL = "F4/rule_list_or_bundle"
EXPRESSION_CELLS = [scope.cell for scope in SCOPES.values()]
CELCHECK_ISSUE = "cel.check.failed"
LIMIT = declared_limit("cel.check", None)


@pytest.fixture
def copies(tmp_path: Path, seed_project: Path) -> ProjectCopies:
    return ProjectCopies.plant(tmp_path, seed_project)


def test_every_packaged_scope_is_a_cell_of_its_own() -> None:
    assert sorted(SCOPES) == [
        "flow.edge",
        "flow.gate",
        "flow.reapproval_scope",
        "flow.stage_check",
        "flow.void_scope",
        "rule_list.checks_by_iteration",
        "rule_list.dispatch",
        "rule_list.fidelity",
        "rule_list.rigor",
    ]
    assert len(set(EXPRESSION_CELLS)) == 9


# Seeds: each scope's valid seed and invalid variant, and the rule lists' (FR-029)


@pytest.mark.parametrize("scope", SCOPES.values(), ids=list(SCOPES))
def test_each_scope_s_valid_seed_expression_is_accepted_with_the_slot_s_output_type(
    scope: Scope, debug_worker: DebugWorker
) -> None:
    seeds = {"bool": "true", "string": '"a"', "list(string)": '["a"]'}

    _, reply = debug_worker.cel_check(scope.name, seeds[scope.output_type], 60.0)

    assert reply == {"accepted": True, "output_type": scope.output_type, "issues": []}


@pytest.mark.parametrize("scope", SCOPES.values(), ids=list(SCOPES))
def test_each_scope_s_invalid_variant_expression_is_refused_with_a_named_issue(
    scope: Scope, debug_worker: DebugWorker
) -> None:
    undeclared = {
        "bool": "zz_undeclared == 1",
        "string": "string(zz_undeclared)",
        "list(string)": "[zz_undeclared]",
    }

    _, reply = debug_worker.cel_check(scope.name, undeclared[scope.output_type], 60.0)

    assert reply is not None
    assert (reply["accepted"], [issue["code"] for issue in reply["issues"]]) == (False, [CELCHECK_ISSUE])


@pytest.mark.parametrize("kind", sorted(BASES))
def test_each_shipped_rule_list_with_its_bundle_is_accepted_as_a_project_s_own(
    kind: str, debug_worker: DebugWorker, copies: ProjectCopies
) -> None:
    base = BASES[kind]
    cell = RuleListCell(RULE_LISTS_CELL, debug_worker, BASES, copies, LIMIT)
    cell._place({"list": base.text, "bundle": __import__("json").dumps(base.bundle)}, base)  # noqa: SLF001

    _, reply = debug_worker.rule_list(copies.work, kind, base.file, 60.0)

    assert reply == {"accepted": True, "findings": []}


@pytest.mark.parametrize("kind", sorted(BASES))
def test_a_rule_list_whose_text_changed_is_refused_as_not_the_one_its_bundle_names(
    kind: str, debug_worker: DebugWorker, copies: ProjectCopies
) -> None:
    base = BASES[kind]
    cell = RuleListCell(RULE_LISTS_CELL, debug_worker, BASES, copies, LIMIT)
    cell._place({"list": base.text + "\n# edited\n", "bundle": __import__("json").dumps(base.bundle)}, base)  # noqa: SLF001

    _, reply = debug_worker.rule_list(copies.work, kind, base.file, 60.0)

    assert reply is not None
    assert (reply["accepted"], [finding["code"] for finding in reply["findings"]]) == (
        False,
        ["cel.bundle.stale"],
    )


# The fuzz cells


@dataclass(frozen=True)
class CelContext:
    """What every F4 cell of a run shares: the budget counter and the run's seed."""

    counter: BudgetCounter
    seed: int


def build_f04_run(
    debug_worker: DebugWorker,
    seed_project: Path,
    tmp_path_factory: pytest.TempPathFactory,
    context: CelContext,
) -> FuzzRun:
    """Every F4 cell, each made on first use on its own project copies, under the target's one 60-minute cap."""
    deadline = Deadline.after(CAP_SECONDS["F4"])
    profile = os.environ.get("HYPOTHESIS_PROFILE", "ci")

    def make(case: str) -> FuzzCell:
        project = ProjectCopies.plant(tmp_path_factory.mktemp("f04-cell"), seed_project)
        if case == RULE_LISTS_CELL:
            kind = "rule_list_or_bundle"
            check = RuleListCell(case, debug_worker, BASES, project, LIMIT, deadline).check
        else:
            kind = "expression"
            check = ExpressionCell(
                case, SCOPES[case.removeprefix("F4/expression/")], debug_worker, project, LIMIT, deadline
            ).check
        return FuzzCell(
            target="F4",
            cell=case,
            budget=context.counter.cell(case, target_budget(profile, "F4", kind)),
            check=check,
            applicable=lambda index: applicable_oracles(CaseKind.fuzz, "F4", index),
            seed=context.seed,
            deadline=deadline,
        )

    return FuzzRun("F4", frozenset([*EXPRESSION_CELLS, RULE_LISTS_CELL]), make)


@pytest.fixture(scope="session")
def f04_run(
    request: pytest.FixtureRequest,
    debug_worker: DebugWorker,
    seed_project: Path,
    tmp_path_factory: pytest.TempPathFactory,
) -> FuzzRun:
    """Every F4 cell of the session's generation. The replay ran before, in ``test_f00_replay.py``."""
    return build_f04_run(
        debug_worker,
        seed_project,
        tmp_path_factory,
        CelContext(request.getfixturevalue("fuzz_budget"), request.getfixturevalue("fuzz_seed")),
    )


def assert_clean(cell: FuzzCell, round_dir: Path) -> None:
    written = cell.finish(round_dir)
    assert cell.budget.incomplete == 0, f"{cell.budget.incomplete} examples left an oracle unobserved"
    assert not cell.failures, f"{len(cell.failures)} failures, written to {[str(path) for path in written]}"
    assert cell.budget.spent, cell.budget.report()


@pytest.mark.parametrize("scope", SCOPES.values(), ids=list(SCOPES))
def test_f04_expression_cell(scope: Scope, f04_run: FuzzRun, round_dir: Path) -> None:
    cell = f04_run.cell(scope.cell)

    cell.generate(expressions(scope))

    assert_clean(cell, round_dir)


def test_f04_rule_list_and_bundle_cell(f04_run: FuzzRun, round_dir: Path) -> None:
    cell = f04_run.cell(RULE_LISTS_CELL)

    cell.generate(rule_lists(list(BASES.values())))

    assert_clean(cell, round_dir)
