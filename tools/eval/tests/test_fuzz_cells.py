# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The fuzz cell runner (spec 017 FR-028, FR-030, SEC-008): a recorded failure doesn't end its cell's budget, a
failing cell leaves the others running, a cell that exhausts its input space is complete while one that stops
short is unspent, and the replay runs the committed corpus, then the open findings' reproducers, before
generating. The check here stands in for a tool call so the runner itself is what runs."""

from __future__ import annotations

import json
import time
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest
from hypothesis import strategies as st
from release_eval.budget import BudgetCounter, Deadline, ExampleSource
from release_eval.crash_class import CrashClasses, Failure
from release_eval.fuzz import (
    CORPUS,
    OPEN_REPRODUCERS_VARIABLE,
    ROUND_DIR_VARIABLE,
    CaseSite,
    FuzzCell,
    FuzzRun,
    Judged,
    counted_budget,
    first_failure,
    named_round_dir,
    not_dispatched,
    replay_roots,
    replay_targets,
)
from release_eval.oracles import CaseKind, OracleId, OracleResult, Outcome, applicable_oracles
from release_eval.report import Evidence

CELL = "F1/fake.tool/valid"


def applicable(index: int) -> frozenset:
    return applicable_oracles(CaseKind.fuzz, "F1", index)


def judged(index: int, failed: bool = False, incomplete: bool = False) -> Judged:
    outcomes = {oracle: Outcome.passed for oracle in applicable(index)}
    if failed:
        outcomes[min(outcomes)] = Outcome.failed
    if incomplete:
        outcomes[max(outcomes)] = Outcome.incomplete
    results = {oracle: OracleResult(oracle, outcome) for oracle, outcome in outcomes.items()}
    return first_failure(results, CaseSite(CELL, "F1", "fake.tool"))


def cell_of(counter: BudgetCounter, name: str, budget: int, check: Callable[[Any, int], Judged]) -> FuzzCell:
    return FuzzCell("F1", name, counter.cell(name, budget), check, applicable, seed=0)


def test_a_cell_with_a_recorded_failure_spends_the_rest_of_its_budget(tmp_path: Path) -> None:
    cell = cell_of(BudgetCounter(), CELL, 25, lambda _value, index: judged(index, failed=index == 0))

    cell.generate(st.integers())
    written = cell.finish(tmp_path)

    assert (cell.generated, cell.budget.counted, cell.budget.failed, len(cell.failures)) == (25, 25, 1, 1)
    assert cell.budget.spent
    assert [path.parent.name for path in written] == ["F1", "findings"]


@pytest.mark.parametrize("round_dir", [CORPUS.parent, CORPUS, CORPUS / "F1", CORPUS.parent / "x" / ".."])
def test_a_round_folder_that_overlaps_the_committed_corpus_is_refused_before_anything_is_written(
    round_dir: Path,
) -> None:
    before = sorted(p.relative_to(CORPUS) for p in CORPUS.rglob("*"))
    cell = cell_of(BudgetCounter(), CELL, 25, lambda _value, index: judged(index, failed=True))
    cell.generate(st.integers())

    with pytest.raises(ValueError, match="committed corpus"):
        cell.finish(round_dir)

    assert sorted(p.relative_to(CORPUS) for p in CORPUS.rglob("*")) == before


@pytest.mark.parametrize("inside", ["F1/round", "F1", ".", "x/../F1/new"])
def test_a_named_round_folder_inside_the_committed_corpus_is_refused_before_it_is_made(
    tmp_path: Path, inside: str
) -> None:
    committed = tmp_path / "tests" / "fuzz" / "corpus"
    committed.mkdir(parents=True)
    named = committed / inside

    with pytest.raises(ValueError, match="committed corpus"):
        named_round_dir({ROUND_DIR_VARIABLE: str(named)}, committed)

    assert list(committed.rglob("*")) == []


def test_a_named_round_folder_outside_the_committed_corpus_is_made(tmp_path: Path) -> None:
    committed = tmp_path / "tests" / "fuzz" / "corpus"
    committed.mkdir(parents=True)

    made = named_round_dir({ROUND_DIR_VARIABLE: str(tmp_path / "round" / "rc10")}, committed)

    assert made == (tmp_path / "round" / "rc10").resolve()
    assert (tmp_path / "round" / "rc10").is_dir()
    assert named_round_dir({}, committed) is None


def test_a_round_folder_named_through_the_corpus_is_made_at_its_resolved_path_only(tmp_path: Path) -> None:
    committed = tmp_path / "tests" / "fuzz" / "corpus"
    committed.mkdir(parents=True)

    made = named_round_dir({ROUND_DIR_VARIABLE: str(committed / "new" / ".." / ".." / "round")}, committed)

    assert list(committed.rglob("*")) == []
    assert made == (tmp_path / "tests" / "fuzz" / "round").resolve()
    assert made is not None and made.is_dir()


def test_a_failing_cell_leaves_the_other_cells_running(tmp_path: Path) -> None:
    counter = BudgetCounter()
    failing = cell_of(counter, "F1/a.tool/valid", 25, lambda _value, index: judged(index, failed=True))
    passing = cell_of(counter, "F1/b.tool/valid", 25, lambda _value, index: judged(index))

    for cell in (failing, passing):
        cell.generate(st.integers())
        cell.finish(tmp_path)

    report = counter.report()
    assert {name: (line["counted"], line["failed"]) for name, line in report.items()} == {
        "F1/a.tool/valid": (25, 25),
        "F1/b.tool/valid": (25, 0),
    }
    assert (counter.complete(), counter.clean()) == (True, False)


def test_a_run_with_no_cells_is_not_clean() -> None:
    counter = BudgetCounter()

    assert (counter.complete(), counter.clean()) == (True, False)


def test_a_cell_that_exhausts_its_input_space_is_complete_with_its_distinct_inputs() -> None:
    counter = BudgetCounter()
    cell = cell_of(counter, CELL, 25, lambda _value, index: judged(index))

    cell.generate(st.sampled_from(["a", "b", "c"]))

    assert counter.report() == {
        CELL: {
            "budget": 25,
            "counted": 3,
            "incomplete": 0,
            "failed": 0,
            "unspent": 0,
            "exhausted": {"distinct_inputs": 3},
            "capped": False,
            "replayed": 0,
            "replay_incomplete": 0,
            "replay_failed": 0,
        }
    }
    assert counter.clean()


def test_a_heavy_cell_whose_input_space_runs_out_before_its_count_is_unspent_with_what_it_owes() -> None:
    counter = BudgetCounter(fixed=True)
    cell = cell_of(counter, CELL, 10, lambda _value, index: judged(index))

    cell.generate(st.sampled_from(["a", "b"]))

    assert (cell.budget.counted, cell.budget.spent, cell.budget.finished) == (2, False, False)
    assert (counter.report()[CELL]["unspent"], counter.report()[CELL]["exhausted"]) == (8, None)
    assert (counter.complete(), counter.clean()) == (False, False)


def test_a_heavy_cell_s_budget_is_what_its_strategy_supplies_up_to_its_share() -> None:
    counter = BudgetCounter(fixed=True)
    three = counted_budget(counter, "F1/a/valid/in_process", 10, st.sampled_from(["a", "b", "c"]))
    two = counted_budget(counter, "F1/b/valid/in_process", 10, st.sampled_from(["a", "b"]))
    wide = counted_budget(counter, "F1/c/valid/in_process", 10, st.integers())

    assert (three.budget, three.supplied, two.budget, two.supplied, wide.budget) == (3, 3, 2, 2, 10)
    assert counter.report()["F1/b/valid/in_process"]["supplied"] == 2


def test_a_heavy_cell_whose_strategy_supplies_nothing_fails() -> None:
    with pytest.raises(AssertionError, match="supplies no input"):
        counted_budget(BudgetCounter(fixed=True), CELL, 10, st.nothing())


def test_a_heavy_cell_that_draws_fewer_than_its_strategy_supplied_is_unspent() -> None:
    counter = BudgetCounter(fixed=True)
    budget = counted_budget(counter, CELL, 10, st.sampled_from(["a", "b", "c"]))
    cell = FuzzCell("F1", CELL, budget, lambda _value, index: judged(index), applicable, seed=0)

    cell.generate(st.sampled_from(["a", "b"]))

    assert (budget.budget, cell.budget.spent, counter.report()[CELL]["unspent"]) == (3, False, 1)


def test_a_cell_that_runs_out_of_room_before_its_count_is_unspent() -> None:
    counter = BudgetCounter()
    cell = cell_of(counter, CELL, 25, lambda _value, index: judged(index, incomplete=index >= 10))

    cell.generate(st.integers())

    assert counter.report()[CELL] == {
        "budget": 25,
        "counted": 10,
        "incomplete": 15,
        "failed": 0,
        "unspent": 15,
        "exhausted": None,
        "capped": False,
        "replayed": 0,
        "replay_incomplete": 0,
        "replay_failed": 0,
    }
    assert not cell.budget.spent
    assert not counter.clean()


def test_a_short_count_without_an_exhausted_space_is_unspent() -> None:
    counter = BudgetCounter()
    budget = counter.cell(CELL, 25)

    budget.counted = 12

    assert (budget.spent, budget.report()["unspent"], budget.report()["exhausted"]) == (False, 13, None)
    assert not counter.clean()


def _classes_of(value: Any, cell: str = CELL) -> CrashClasses:
    classes = CrashClasses()
    classes.add(Failure("O1", cell, "F1", "P1", value, seed=7, exception_type=f"Error{value}"))
    return classes


def corpus_bytes(root: Path) -> dict[str, bytes]:
    return {
        path.relative_to(root).as_posix(): path.read_bytes() for path in root.rglob("*") if path.is_file()
    }


A_CELL, B_CELL = "F1/a.tool/valid", "F1/b.tool/valid"


def two_cell_run(counter: BudgetCounter, seen: list[Any]) -> FuzzRun:
    """Cells A and B: an input ``unobserved`` leaves an oracle unobserved, and every other input passes."""

    def check(value: Any, index: int) -> Judged:
        seen.append(value)
        return judged(index, incomplete=value == "unobserved")

    return FuzzRun("F1", frozenset({A_CELL, B_CELL}), lambda case: cell_of(counter, case, 25, check))


def test_the_replay_runs_the_committed_corpus_for_every_cell_then_the_open_reproducers_before_generating(
    tmp_path: Path,
) -> None:
    committed, open_findings = tmp_path / "corpus", tmp_path / "open"
    _classes_of("a-committed", A_CELL).write(committed)
    _classes_of("unobserved", B_CELL).write(committed)
    _classes_of("a-open", A_CELL).write(open_findings)
    before = corpus_bytes(committed), corpus_bytes(open_findings)
    counter, seen = BudgetCounter(), []
    run = two_cell_run(counter, seen)

    replayed = run.replay(replay_roots({OPEN_REPRODUCERS_VARIABLE: str(open_findings)}, corpus=committed))
    for case in (A_CELL, B_CELL):
        run.cell(case).generate(st.integers())

    assert sorted(seen[:2]) == ["a-committed", "unobserved"]
    assert seen[2] == "a-open"
    assert [item.input for item in replayed][2:] == ["a-open"]
    assert run.cell(A_CELL).sources[:3] == [
        ExampleSource.corpus_replay,
        ExampleSource.corpus_replay,
        ExampleSource.generated,
    ]
    report = counter.report()
    assert {
        case: (report[case]["counted"], report[case]["replayed"], report[case]["replay_incomplete"])
        for case in report
    } == {
        A_CELL: (25, 2, 0),
        B_CELL: (25, 1, 1),
    }
    assert (counter.complete(), counter.clean()) == (True, False)
    assert (corpus_bytes(committed), corpus_bytes(open_findings)) == before


def test_a_reproducer_no_cell_runs_fails_the_replay_before_any_runs(tmp_path: Path) -> None:
    committed = tmp_path / "corpus"
    _classes_of("a-committed", A_CELL).write(committed)
    _classes_of("gone", "F1/gone.tool/valid").write(committed)
    seen: list[Any] = []
    run = two_cell_run(BudgetCounter(), seen)

    with pytest.raises(LookupError, match=r"F1/gone.tool/valid"):
        run.replay([committed])
    assert seen == []


def test_an_open_reproducer_folder_that_isn_t_there_fails_the_replay(tmp_path: Path) -> None:
    with pytest.raises(FileNotFoundError, match="isn't a folder"):
        replay_roots({OPEN_REPRODUCERS_VARIABLE: str(tmp_path / "missing")}, corpus=tmp_path)


def test_a_cell_past_its_cap_reports_its_budget_unspent() -> None:
    counter = BudgetCounter()
    seen: list[Any] = []
    cell = FuzzCell(
        "F1",
        CELL,
        counter.cell(CELL, 25),
        lambda value, index: seen.append(value) or judged(index),
        applicable,
        0,
    )
    cell.deadline = Deadline(time.monotonic() - 1.0)

    cell.generate(st.sampled_from(["a", "b", "c"]))

    assert seen == []
    report = counter.report()[CELL]
    assert (report["counted"], report["unspent"], report["capped"], report["exhausted"]) == (
        0,
        25,
        True,
        None,
    )
    assert not cell.budget.spent
    assert not counter.complete()


def test_a_call_is_bounded_by_what_is_left_of_its_cap() -> None:
    deadline = Deadline.after(5.0)

    assert 4.0 < deadline.bound(60.0) <= 5.0
    assert deadline.bound(1.0) == 1.0
    assert Deadline(time.monotonic() - 1.0).bound(60.0) == 0.0


def test_the_cap_ends_the_drawing_and_keeps_a_failing_input_as_found(tmp_path: Path) -> None:
    drawn: list[int] = []
    checked: list[int] = []

    def check(value: Any, index: int) -> Judged:
        checked.append(value)
        if len(checked) == 3:
            cell.deadline = Deadline(time.monotonic() - 1.0)
        return judged(index, failed=index == 0)

    cell = cell_of(BudgetCounter(), CELL, 25, check)
    cell.generate(st.integers().map(lambda value: drawn.append(value) or value))
    written = cell.finish(tmp_path)

    # Three judged, the fourth draw meets the cap, and hypothesis draws that one again to report it: then it stops.
    assert (len(checked), len(drawn)) == (3, 5)
    assert cell.budget.report()["capped"] is True
    reproducer = json.loads(written[0].read_text())["reproducers"][0]
    assert (reproducer["input"], reproducer["reruns"]) == (checked[0], None)
    assert len(checked) == 3, "no shrink step or rerun ran after the cap"


def test_every_target_replays_its_committed_corpus_before_any_target_replays_its_open_findings(
    tmp_path: Path,
) -> None:
    committed, open_findings = tmp_path / "corpus", tmp_path / "open"
    _classes_of("f1-committed", A_CELL).write(committed)
    f5_cell = "F5/fake-kind"
    f5 = CrashClasses()
    f5.add(Failure("O1", f5_cell, "F5", "P1", "unobserved", seed=7, exception_type="E"))
    f5.write(committed)
    _classes_of("f1-open", A_CELL).write(open_findings)
    seen: list[Any] = []

    def check(value: Any, index: int) -> Judged:
        seen.append(value)
        return judged(index, failed=value == "f1-open", incomplete=value == "unobserved")

    counter = BudgetCounter()
    runs = [
        FuzzRun("F1", frozenset({A_CELL}), lambda case: cell_of(counter, case, 25, check)),
        FuzzRun("F5", frozenset({f5_cell}), lambda case: cell_of(counter, case, 25, check)),
    ]

    problems = replay_targets(runs, [committed, open_findings])

    assert seen == ["f1-committed", "unobserved", "f1-open"]
    assert {case: (line["replay_failed"], line["replay_incomplete"]) for case, line in problems.items()} == {
        A_CELL: (1, 0),
        f5_cell: (0, 1),
    }


@pytest.mark.parametrize(("target", "case"), [("F11", "F11/old"), ("F12", "F12/older")])
def test_a_saved_reproducer_of_a_retired_target_is_named_unreplayed_with_its_reason_never_passed(
    tmp_path: Path, target: str, case: str
) -> None:
    """FR-030: a retired target has no run, so an open finding's reproducer of its own would go unassessed while the
    live targets' replay passes. It is named unreplayed, with the retirement's reason, so the replay isn't credited."""
    committed, open_findings = tmp_path / "corpus", tmp_path / "open"
    committed.mkdir()
    _classes_of("f1-open", A_CELL).write(open_findings)
    retired = CrashClasses()
    retired.add(Failure("O1", case, target, "P1", {"text": "saved input"}, seed=7, exception_type="E"))
    retired.write(open_findings)
    seen: list[Any] = []

    def check(value: Any, index: int) -> Judged:
        seen.append(value)
        return judged(index)

    counter = BudgetCounter()
    runs = [FuzzRun("F1", frozenset({A_CELL}), lambda name: cell_of(counter, name, 25, check))]

    problems = replay_targets(runs, [committed, open_findings], {target: "its cells went with a tool"})

    assert seen == ["f1-open"]
    assert problems == {target: {"unreplayed": [case], "retired": "its cells went with a tool"}}


def test_the_cap_passing_during_triage_keeps_the_input_as_found_with_no_rerun(tmp_path: Path) -> None:
    probes: list[Any] = []

    def check(value: Any, index: int) -> Judged:
        if cell.generated:
            probes.append(value)
            if len(probes) == 2:
                cell.deadline = Deadline(time.monotonic() - 1.0)
        return judged(index, failed=True)

    cell = cell_of(BudgetCounter(), CELL, 1, check)
    cell.generate(st.just([1, 2, 3, 4]))

    written = cell.finish(tmp_path)

    assert len(probes) == 2
    reproducer = json.loads(written[0].read_text())["reproducers"][0]
    assert (reproducer["input"], reproducer["reruns"]) == ([1, 2, 3, 4], None)


def test_a_shrink_step_the_cell_can_t_read_leaves_the_original_failure_reported(tmp_path: Path) -> None:
    """F8's check reads ``value["ordering"]``; the shrinker drops it, and halves ``"random"`` into no ordering."""
    found = {"ordering": "random", "delay": 0.5}

    def check(value: Any, index: int) -> Judged:
        ordering = value["ordering"]
        if ordering not in ("before", "during", "after", "random"):
            raise ValueError(ordering)
        return judged(index, failed=True)

    cell = cell_of(BudgetCounter(), CELL, 1, check)
    cell.generate(st.just(found))

    written = cell.finish(tmp_path)

    reproducer = json.loads(written[0].read_text())["reproducers"][0]
    assert reproducer["input"] == {"ordering": "random"}


# A cell that skips unobserved examples


def skipping_cell(
    unobserved: Callable[[int], bool], budget: int, deadline: Deadline | None = None
) -> FuzzCell:
    calls = [0]

    def check(value: Any, index: int) -> Judged:
        calls[0] += 1
        outcome = Outcome.incomplete if unobserved(calls[0]) else Outcome.passed
        return Judged({OracleId.O4: OracleResult(OracleId.O4, outcome, "")})

    return FuzzCell(
        "F8",
        "F8/fake.tool/interleaving",
        BudgetCounter().cell("F8/fake.tool/interleaving", budget),
        check,
        lambda index: frozenset({OracleId.O4}),
        seed=0,
        deadline=deadline,
        skip_unobserved=True,
    )


def test_a_cell_that_skips_unobserved_examples_generates_on_until_its_count_reaches_its_budget() -> None:
    cell = skipping_cell(lambda call: call % 5 == 0, budget=10)

    cell.generate(st.integers())

    assert (cell.budget.counted, cell.budget.incomplete) == (10, 0)
    assert cell.budget.skipped == 2
    assert cell.budget.spent
    assert cell.sources.count(ExampleSource.skipped) == 2


def test_a_cell_whose_every_example_is_unobserved_counts_none_and_is_unspent() -> None:
    cell = skipping_cell(lambda call: True, budget=10)

    cell.generate(st.integers())

    assert (cell.budget.counted, cell.budget.incomplete, cell.budget.skipped) == (0, 0, 20)
    assert not cell.budget.spent
    assert cell.budget.unspent == 10


def test_a_cap_that_stops_a_skipping_cell_leaves_what_it_couldn_t_count_unspent() -> None:
    cell = skipping_cell(lambda call: call % 2 == 0, budget=10, deadline=Deadline.after(0.0))

    cell.generate(st.integers())

    assert (cell.budget.counted, cell.budget.capped) == (0, True)
    assert not cell.budget.spent


def test_a_cell_its_cap_stopped_is_finished_so_no_test_fails_on_the_cap() -> None:
    counter = BudgetCounter()
    cell = cell_of(counter, CELL, 25, lambda _value, index: judged(index))
    cell.deadline = Deadline.after(0.0)

    cell.generate(st.integers())

    assert (cell.budget.counted, cell.budget.capped, cell.budget.finished) == (0, True, True)


def test_a_cell_that_stops_short_with_no_cap_is_not_finished() -> None:
    cell = skipping_cell(lambda call: True, budget=10)

    cell.generate(st.integers())

    assert (cell.budget.capped, cell.budget.spent, cell.budget.finished) == (False, False, False)


def test_a_cell_its_cap_stopped_before_its_budget_still_fails_the_round_s_budget_check() -> None:
    counter = BudgetCounter()
    cell = cell_of(counter, CELL, 25, lambda _value, index: judged(index))
    cell.deadline = Deadline.after(0.0)

    cell.generate(st.integers())

    line = counter.report()[CELL]
    assert (line["counted"], line["budget"], line["unspent"], line["capped"]) == (0, 25, 25, True)
    assert f"{CELL}: not spent" in Evidence(budgets=counter.report(), planned={CELL: 25}).budget_problems()


def test_a_skipping_cell_s_example_index_counts_counted_examples_so_a_skipped_draw_takes_no_o6_slot() -> None:
    indices: list[int] = []
    draws = [0]

    def check(value: Any, index: int) -> Judged:
        draws[0] += 1
        indices.append(index)
        outcome = Outcome.incomplete if draws[0] in (1, 11, 21) else Outcome.passed
        return Judged({oracle: OracleResult(oracle, outcome, "") for oracle in OracleId})

    cell = FuzzCell(
        "F2",
        "F2/part",
        BudgetCounter().cell("F2/part", 25),
        check,
        lambda index: applicable_oracles(CaseKind.fuzz, "F2", index),
        seed=0,
        skip_unobserved=True,
    )

    cell.generate(st.integers())

    assert (cell.budget.counted, cell.budget.skipped) == (25, 3)
    counted = [index for draw, index in enumerate(indices, 1) if draw not in (1, 11, 21)]
    assert counted == list(range(25))


def test_a_cell_that_skips_undispatched_draws_counts_a_sent_call_with_missing_evidence_incomplete() -> None:
    """Only a draw the harness never sent may be left out: a sent call whose evidence is missing, such as one whose
    process census failed, is incomplete, and the cell stops once its kept examples reach the budget, unspent."""
    draws = [0]

    def check(value: Any, index: int) -> Judged:
        draws[0] += 1
        if draws[0] == 2:
            return not_dispatched("TOML can't hold the document")
        outcome = Outcome.incomplete if draws[0] == 1 else Outcome.passed
        return Judged({oracle: OracleResult(oracle, outcome, "") for oracle in OracleId})

    cell = FuzzCell(
        "F2",
        "F2/part",
        BudgetCounter().cell("F2/part", 4),
        check,
        lambda index: applicable_oracles(CaseKind.fuzz, "F2", index),
        seed=0,
        skip_undispatched=True,
    )

    cell.generate(st.integers())

    assert (cell.budget.counted, cell.budget.incomplete, cell.budget.skipped) == (3, 1, 1)
    assert not cell.budget.spent
