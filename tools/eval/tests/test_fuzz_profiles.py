# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The fuzz profiles and the budget counter (spec 017 FR-028, FR-034): only generated examples checked against
every applicable oracle count, a corpus replay, a shrink step and the O6 second run count nothing, an example
with an unobserved oracle is incomplete, and each cell keeps its own count."""

from __future__ import annotations

import math

import pytest
from hypothesis import settings
from release_eval import budget
from release_eval.budget import (
    CAP_SECONDS,
    HEAVY_BUDGETS,
    ROUND_BUDGETS,
    BudgetCounter,
    ExampleSource,
    ExampleStatus,
    active_profile,
    cap_seconds,
    load_profile,
    register_profiles,
    run_seed,
    target_budget,
)
from release_eval.oracles import CaseKind, OracleId, OracleResult, Outcome, applicable_oracles

F5 = applicable_oracles(CaseKind.fuzz, "F5", example_index=1)


def every(outcome: Outcome, oracles: frozenset[OracleId] = F5) -> dict[OracleId, OracleResult]:
    return {oracle: OracleResult(oracle, outcome) for oracle in oracles}


def test_the_profiles_follow_the_ci_and_nightly_split() -> None:
    register_profiles(settings)

    ci = settings.get_profile("ci")
    assert (ci.max_examples, ci.derandomize, ci.database) == (25, True, None)
    assert settings.get_profile("nightly").max_examples == 200
    assert not settings.get_profile("nightly").derandomize
    assert target_budget("ci", "F1", "valid") == 25
    assert target_budget("nightly", "F5", "path") == 200
    assert target_budget("round", "F1", "valid") == 1000
    assert target_budget("round", "F1", "invalid") == 1000
    assert target_budget("round", "F5", "path") == 500


def test_a_round_budget_is_keyed_by_target_and_cell_kind() -> None:
    assert target_budget("round", "F4", "expression") == 2000
    assert target_budget("round", "F4", "rule_list_or_bundle") == 200
    assert target_budget("round", "F9", "service_kill") == 200
    assert target_budget("round", "F9", "child_kill") == 50
    with pytest.raises(KeyError, match="F4 has no bundle cells"):
        target_budget("ci", "F4", "bundle")


def test_hypothesis_profile_names_the_profile_and_ci_is_the_default() -> None:
    register_profiles(settings)
    try:
        assert load_profile(settings, {"HYPOTHESIS_PROFILE": "nightly"}) == "nightly"
        assert settings().max_examples == 200
    finally:
        assert load_profile(settings, {}) == "ci"
    assert settings().max_examples == 25


def test_a_corpus_replay_counts_toward_no_budget() -> None:
    cell = BudgetCounter().cell("F5/rules.compile/root", budget=3)

    assert cell.record(ExampleSource.corpus_replay, F5, every(Outcome.passed)) is ExampleStatus.not_counted
    assert cell.record(ExampleSource.shrink, F5, every(Outcome.failed)) is ExampleStatus.not_counted
    assert cell.record(ExampleSource.skipped, F5, {}) is ExampleStatus.not_counted
    assert cell.counted == 0
    assert cell.unspent == 3


def test_an_example_with_an_unobserved_oracle_is_incomplete_and_counts_nothing() -> None:
    counter = BudgetCounter()
    cell = counter.cell("F5/rules.compile/root", budget=1)
    unobserved = every(Outcome.passed) | {OracleId.O5: OracleResult(OracleId.O5, Outcome.incomplete)}
    missing = {
        oracle: result for oracle, result in every(Outcome.passed).items() if oracle is not OracleId.O7
    }

    assert cell.record(ExampleSource.generated, F5, unobserved) is ExampleStatus.incomplete
    assert cell.record(ExampleSource.generated, F5, missing) is ExampleStatus.incomplete
    assert (cell.counted, cell.incomplete) == (0, 2)
    assert cell.record(ExampleSource.generated, F5, every(Outcome.passed)) is ExampleStatus.counted
    assert cell.unspent == 0
    assert not counter.clean()


def test_the_o6_second_run_counts_toward_no_budget() -> None:
    with_o6 = applicable_oracles(CaseKind.fuzz, "F5", example_index=10)
    cell = BudgetCounter().cell("F5/rules.compile/root", budget=5)

    cell.record(ExampleSource.generated, with_o6, every(Outcome.passed, with_o6))
    cell.record(ExampleSource.o6_second_run, with_o6, every(Outcome.passed, with_o6))

    assert cell.counted == 1


def test_a_failing_cell_counts_its_failure_and_leaves_the_other_cells_alone() -> None:
    counter = BudgetCounter()
    failing = counter.cell("F1/flow.impact", budget=2)
    other = counter.cell("F1/jobs.status", budget=1)

    failing.record(
        ExampleSource.generated, F5, every(Outcome.passed) | every(Outcome.failed, frozenset({OracleId.O3}))
    )
    failing.record(ExampleSource.generated, F5, every(Outcome.passed))
    other.record(ExampleSource.generated, F5, every(Outcome.passed))

    assert (failing.counted, failing.failed) == (2, 1)
    assert (other.counted, other.failed) == (1, 0)
    assert (counter.complete(), counter.clean()) == (True, False)


def test_the_heavy_profile_runs_a_fixed_count_per_cell_whatever_the_seed() -> None:
    register_profiles(settings)
    heavy = settings.get_profile("heavy")

    assert (heavy.derandomize, heavy.database, heavy.deadline) == (False, None, None)
    assert heavy.max_examples == max(HEAVY_BUDGETS.values())
    assert set(HEAVY_BUDGETS) == set(ROUND_BUDGETS)
    assert all(count > 0 for key, count in HEAVY_BUDGETS.items() if key != ("F7", "matrix"))
    with pytest.raises(KeyError, match="F4 has no bundle cells"):
        target_budget("heavy", "F4", "bundle")


def test_the_ci_tier_has_no_wall_clock_cap_and_the_nightly_and_the_round_keep_theirs() -> None:
    assert cap_seconds("heavy", "F2") == math.inf
    assert cap_seconds("ci", "F1") == math.inf
    assert cap_seconds("nightly", "F2") == CAP_SECONDS["F2"]
    assert cap_seconds("round", "F9") == CAP_SECONDS["F9"]
    assert active_profile({}) == "ci"
    assert active_profile({"HYPOTHESIS_PROFILE": "heavy"}) == "heavy"


def test_the_seed_is_fixed_under_ci_named_by_the_variable_and_random_otherwise(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    assert run_seed("ci", {"BENCHHAND_FUZZ_SEED": "7"}) == 0
    assert run_seed("heavy", {"BENCHHAND_FUZZ_SEED": "7"}) == 7
    monkeypatch.setattr(budget.secrets, "randbits", lambda bits: 1234)
    assert (run_seed("heavy", {}), run_seed("nightly", {})) == (1234, 1234)
