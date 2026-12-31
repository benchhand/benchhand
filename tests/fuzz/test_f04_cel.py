# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""F4 CEL (spec 017 FR-027 to FR-030, US5 scenario 3, research R1).

Each scope the host packages is its own expression cell, and the mutated rule lists and bundles are one more. The
scopes, their variables and their output types come from the packaged scope declarations, and the bases of the
rule-list cell are benchhand's own shipped lists with their bundles, so no shape is written here (FR-029). The
debug-entry worker checks each expression through ``CelHost.check`` and judges each project rule list through
``cel.bundle.load_bundle``, outside this process (``release_eval.cel_fuzz``). It is ``v8_worker``, and each rule list
lies in a copy of the session's v8 seed (``v8_seed_project``), so F4 runs on the layout the server serves.

Where the published contract gives a scope example activations (``rule_list.dispatch`` and
``rule_list.fidelity``), expressions that read its variables there are evaluated by ``CelHost.eval`` and must give
the result the harness knows, and an accepted shipped list of that kind is evaluated on each and must give the
result the list states (US5 scenario 3). The other scopes' contracts give no example activation yet."""

from __future__ import annotations

import base64
import copy
import json
import os
import time
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from release_eval import budget
from release_eval.boundary import ProjectCopies
from release_eval.budget import PROFILE_EXAMPLES, BudgetCounter, target_budget
from release_eval.cel_fuzz import (
    ExpressionCell,
    KnownResult,
    RuleListBase,
    RuleListCell,
    Scope,
    expectation,
    expressions,
    known_reads,
    rule_lists,
    scopes,
    shipped_rule_lists,
)
from release_eval.fuzz import DebugWorker, FuzzCell, FuzzRun, Halt
from release_eval.oracles import CaseKind, applicable_oracles, declared_limit

pytestmark = pytest.mark.fuzz

SCOPES = {scope.name: scope for scope in scopes()}
BASES = {base.kind: base for base in shipped_rule_lists()}
RULE_LISTS_CELL = "F4/rule_list_or_bundle"
EXPRESSION_CELLS = [scope.cell for scope in SCOPES.values()]
CELCHECK_ISSUE = "cel.check.failed"
LIMIT = declared_limit("cel.check", None)
EVALUATED = {name: scope for name, scope in SCOPES.items() if scope.activations}
"""The scopes whose published contract gives example activations, which F4 evaluates expressions on."""
SHIPPED_RESULTS = {
    "dispatch": ("process.fdm.orientation", "purchase.identity"),
    "fidelity": ("F2",),
}
"""What each shipped list gives on its scope's contract examples, in order: the fdm orientation obligation of an
fdm operation is handled by its own family, as is a bought part's identity; a part at stage parts is at F2."""
KNOWN = {
    kind: [
        KnownResult(activation, result)
        for activation, result in zip(SCOPES[f"rule_list.{kind}"].activations, results, strict=True)
    ]
    for kind, results in SHIPPED_RESULTS.items()
}


@pytest.fixture
def copies(tmp_path: Path, v8_seed_project: Path) -> ProjectCopies:
    return ProjectCopies.plant(tmp_path, v8_seed_project)


def test_every_packaged_scope_is_a_cell_of_its_own() -> None:
    assert sorted(SCOPES) == [
        "flow.condition",
        "flow.edge",
        "flow.gate",
        "flow.reapproval_scope",
        "flow.stage_check",
        "flow.void_scope",
        "part.design_parameters",
        "rule_list.checks_by_iteration",
        "rule_list.dispatch",
        "rule_list.fidelity",
        "rule_list.rigor",
    ]
    assert len(set(EXPRESSION_CELLS)) == 11


# Seeds: each scope's valid seed and invalid variant, and the rule lists' (FR-029)


@pytest.mark.parametrize("scope", SCOPES.values(), ids=list(SCOPES))
def test_each_scope_s_valid_seed_expression_is_accepted_with_the_slot_s_output_type(
    scope: Scope, v8_worker: DebugWorker
) -> None:
    seeds = {"bool": "true", "string": '"a"', "list(string)": '["a"]'}

    _, reply = v8_worker.cel_check(scope.name, seeds[scope.output_type], 60.0)

    assert reply == {"accepted": True, "output_type": scope.output_type, "issues": []}


@pytest.mark.parametrize("scope", SCOPES.values(), ids=list(SCOPES))
def test_each_scope_s_invalid_variant_expression_is_refused_with_a_named_issue(
    scope: Scope, v8_worker: DebugWorker
) -> None:
    undeclared = {
        "bool": "zz_undeclared == 1",
        "string": "string(zz_undeclared)",
        "list(string)": "[zz_undeclared]",
    }

    _, reply = v8_worker.cel_check(scope.name, undeclared[scope.output_type], 60.0)

    assert reply is not None
    assert (reply["accepted"], [issue["code"] for issue in reply["issues"]]) == (False, [CELCHECK_ISSUE])


def seed_evaluation(scope: Scope, path: str, value: str) -> tuple[str, Any]:
    """The plainest expression of the scope's output type over the read ``path``, and the result it gives."""
    if scope.output_type == "bool":
        return f"{path} == {json.dumps(value)}", True
    if scope.output_type == "string":
        return path, value
    return f"[{path}]", [value]


def test_the_scopes_f4_evaluates_are_those_whose_contract_gives_example_activations() -> None:
    assert sorted(EVALUATED) == [
        "flow.condition",
        "part.design_parameters",
        "rule_list.dispatch",
        "rule_list.fidelity",
    ]


@pytest.mark.parametrize("scope", EVALUATED.values(), ids=list(EVALUATED))
def test_each_expression_that_reads_a_contract_example_activation_gives_its_known_result(
    scope: Scope, v8_worker: DebugWorker
) -> None:
    reads = [
        (activation, read) for activation in scope.activations for read in known_reads(scope, activation)
    ]
    assert reads, f"{scope.name}'s contract examples give no field an expression reads"

    for activation, (path, value) in reads:
        expression, result = seed_evaluation(scope, path, value)
        _, reply = v8_worker.cel_check(scope.name, expression, 60.0, activation)

        assert reply is not None
        assert (reply["accepted"], reply.get("evaluation")) == (
            True,
            {"value": result, "unknown": None, "refused": []},
        ), expression


def place(copies: ProjectCopies, base: RuleListBase, text: str, bundle: Any) -> None:
    cell = RuleListCell(RULE_LISTS_CELL, None, BASES, copies, LIMIT)  # type: ignore[arg-type]
    cell._place({"list": text, "bundle": json.dumps(bundle)}, base)  # noqa: SLF001


@pytest.mark.parametrize("kind", sorted(BASES))
def test_each_shipped_rule_list_with_its_bundle_is_accepted_and_gives_its_known_results(
    kind: str, v8_worker: DebugWorker, copies: ProjectCopies
) -> None:
    base = BASES[kind]
    place(copies, base, base.text, base.bundle)
    known = KNOWN.get(kind, [])

    _, reply = v8_worker.rule_list(copies.work, kind, base.file, 60.0, [item.activation for item in known])

    evaluations = [{"value": item.result, "unknown": None, "refused": []} for item in known]
    assert reply == {"accepted": True, "findings": [], "evaluations": evaluations}


def _bundle_edits() -> dict[str, Callable[[dict[str, Any]], None]]:
    def set_at(*path: str, value: Any) -> Callable[[dict[str, Any]], None]:
        def edit(bundle: dict[str, Any]) -> None:
            node = bundle
            for key in path[:-1]:
                node = node[key]
            node[path[-1]] = value

        return edit

    other_hash = "0" * 64
    return {
        "source_sha256": set_at("rule_list", "source_sha256", value=other_hash),
        "output_sha256": set_at("output", "sha256", value=other_hash),
        "output_payload": set_at("output", "payload", value=base64.b64encode(b"not a checked expr").decode()),
        "profile_sha256": set_at("profile_sha256", value=other_hash),
        "checker_version": set_at("checker", "version", value="9.9.9"),
        "rule_list_file": set_at("rule_list", "file", value="other.cel.toml"),
    }


BUNDLE_EDITS = _bundle_edits()


@pytest.mark.parametrize("edit", sorted(BUNDLE_EDITS))
@pytest.mark.parametrize("kind", sorted(BASES))
def test_a_bundle_its_contract_takes_but_whose_hashes_or_identity_differ_is_refused(
    kind: str, edit: str, v8_worker: DebugWorker, copies: ProjectCopies
) -> None:
    base = BASES[kind]
    bundle = copy.deepcopy(base.bundle)
    BUNDLE_EDITS[edit](bundle)
    place(copies, base, base.text, bundle)

    _, reply = v8_worker.rule_list(copies.work, kind, base.file, 60.0)

    assert expectation({"kind": kind, "list": base.text, "bundle": json.dumps(bundle)}, base) == "refuse"
    assert reply is not None
    assert reply["accepted"] is False
    assert [finding["code"] for finding in reply["findings"]][0].startswith("cel.bundle.")


@pytest.mark.parametrize("kind", sorted(BASES))
def test_a_rule_list_whose_text_changed_is_refused_as_not_the_one_its_bundle_names(
    kind: str, v8_worker: DebugWorker, copies: ProjectCopies
) -> None:
    base = BASES[kind]
    place(copies, base, base.text + "\n# edited\n", base.bundle)

    _, reply = v8_worker.rule_list(copies.work, kind, base.file, 60.0)

    assert reply is not None
    assert (reply["accepted"], [finding["code"] for finding in reply["findings"]]) == (
        False,
        ["cel.bundle.stale"],
    )


# The fuzz cells


@dataclass(frozen=True)
class CelContext:
    """What every F4 cell of a run shares: the budget counter, the run's seed and the target's stop switch."""

    counter: BudgetCounter
    seed: int
    halt: Halt


def build_f04_run(
    v8_worker: DebugWorker,
    v8_seed_project: Path,
    tmp_path_factory: pytest.TempPathFactory,
    context: CelContext,
) -> FuzzRun:
    """Every F4 cell, each made on first use on its own project copies. Each cell runs its own example budget with
    no wall-clock cap, so one cell's time never takes examples from another's. The cells share the target's stop
    switch: a sentinel change stops the target."""
    profile = os.environ.get("HYPOTHESIS_PROFILE", "ci")

    def make(case: str) -> FuzzCell:
        project = ProjectCopies.plant(tmp_path_factory.mktemp("f04-cell"), v8_seed_project)
        if case == RULE_LISTS_CELL:
            kind = "rule_list_or_bundle"
            check = RuleListCell(case, v8_worker, BASES, project, LIMIT, known=KNOWN).check
        else:
            kind = "expression"
            check = ExpressionCell(
                case, SCOPES[case.removeprefix("F4/expression/")], v8_worker, project, LIMIT
            ).check
        return FuzzCell(
            target="F4",
            cell=case,
            budget=context.counter.cell(case, target_budget(profile, "F4", kind)),
            check=check,
            applicable=lambda index: applicable_oracles(CaseKind.fuzz, "F4", index),
            seed=context.seed,
            halt=context.halt,
        )

    return FuzzRun("F4", frozenset([*EXPRESSION_CELLS, RULE_LISTS_CELL]), make, halt=context.halt)


@pytest.fixture(scope="session")
def f04_run(
    request: pytest.FixtureRequest,
    v8_worker: DebugWorker,
    v8_seed_project: Path,
    tmp_path_factory: pytest.TempPathFactory,
) -> FuzzRun:
    """Every F4 cell of the session's generation. The replay ran before, in ``test_f00_replay.py``."""
    return build_f04_run(
        v8_worker,
        v8_seed_project,
        tmp_path_factory,
        CelContext(
            request.getfixturevalue("fuzz_budget"),
            request.getfixturevalue("fuzz_seed"),
            request.getfixturevalue("target_halts")["F4"],
        ),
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


@pytest.mark.parametrize(
    "cell_id", [SCOPES["flow.condition"].cell, RULE_LISTS_CELL], ids=["flow.condition", "rules"]
)
def test_a_cell_spends_its_whole_budget_however_long_the_run_has_taken(
    cell_id: str,
    monkeypatch: pytest.MonkeyPatch,
    v8_worker: DebugWorker,
    v8_seed_project: Path,
    tmp_path_factory: pytest.TempPathFactory,
) -> None:
    """Guards the budget of a cell that runs late in a long target: no shared wall-clock cap may cut it short."""
    monkeypatch.setitem(PROFILE_EXAMPLES, "ci", 3)
    monkeypatch.setenv("HYPOTHESIS_PROFILE", "ci")
    context = CelContext(BudgetCounter(), 0, Halt())
    run = build_f04_run(v8_worker, v8_seed_project, tmp_path_factory, context)
    start = time.monotonic()
    monkeypatch.setattr(budget, "time", SimpleNamespace(monotonic=lambda: start + 2 * 60 * 60))
    cell = run.cell(cell_id)
    strategy = (
        rule_lists(list(BASES.values()))
        if cell_id == RULE_LISTS_CELL
        else expressions(SCOPES["flow.condition"])
    )

    cell.generate(strategy)

    assert (cell.budget.counted, cell.budget.incomplete, cell.budget.capped, cell.budget.spent) == (
        3,
        0,
        False,
        True,
    )
