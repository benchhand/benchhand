# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""F10 job load (spec 017 FR-027, US7 scenarios 2 and 3, research R11).

The job service runs in ``release_eval/job_host.py``, as in F9; the ``jobs.*`` tool path waits for bhn-3ca0.1. The
load run starts four times the concurrency limit the limit registry declares for ``jobs.max_running_jobs``, back
to back, and cancels every job that started: exactly the limit's count runs, the rest are refused as too many
running, and no start is lost or run twice. At the ``round`` profile it repeats for 15 minutes; at ``ci`` and
``nightly`` it runs once. The race cell cancels a job a drawn delay after its start, while its fixture writes its
result a drawn delay after it runs: the job ends in one final state, its kept result whole or absent. Every host
runs with ``jobs-start`` on, and the round records it."""

from __future__ import annotations

import os
import time
from pathlib import Path
from typing import Any

import pytest
from hypothesis import strategies as st
from release_eval.boundary import ProjectCopies
from release_eval.budget import CAP_SECONDS, BudgetCounter, Deadline, target_budget
from release_eval.fuzz import CaseSite, FuzzCell, FuzzRun, Judged, first_failure
from release_eval.job_fuzz import (
    HostPlace,
    LoadResult,
    RaceResult,
    concurrency_limit,
    host_results,
    load_state,
    outside_state_unchanged,
    race_state,
    record_flag,
    run_load,
    run_race,
)
from release_eval.oracles import (
    CaseKind,
    OracleId,
    OracleResult,
    Outcome,
    Sentinel,
    applicable_oracles,
    tree_snapshot,
)

pytestmark = pytest.mark.fuzz

LOAD_SECONDS = {"round": 15 * 60}
"""How long the load run repeats its bursts at each profile; once where none is named (spec, Fuzz budgets)."""
RACE_DELAYS = st.fixed_dictionaries(
    {
        "finish_after": st.floats(min_value=0.0, max_value=0.5, allow_nan=False),
        "cancel_after": st.floats(min_value=0.0, max_value=0.5, allow_nan=False),
    }
)
FLAGS_SEEN: list[bool] = []
"""Whether ``jobs-start`` was on in each race, which the round records (R11)."""


def markers_in(project: Path) -> Path:
    markers = project.parent / f"markers-{len(os.listdir(project.parent))}"
    markers.mkdir()
    return markers


def test_the_concurrency_limit_comes_from_the_limit_registry() -> None:
    class Entry:
        def __init__(self, name: str, default: int) -> None:
            self.name = name
            self.default = default

    assert concurrency_limit(lambda: [Entry("jobs.log_max_bytes", 1), Entry("jobs.max_running_jobs", 3)]) == 3
    assert concurrency_limit() == 8


def test_a_burst_past_the_limit_runs_the_limit_and_refuses_the_rest(
    job_place: HostPlace, tmp_path: Path, round_dir: Path
) -> None:
    project = tmp_path / "project"
    project.mkdir()
    limit = concurrency_limit()
    profile = os.environ.get("HYPOTHESIS_PROFILE", "ci")
    end = time.monotonic() + LOAD_SECONDS.get(profile, 0)
    bursts = []
    while not bursts or time.monotonic() < end:
        bursts.append(run_load(job_place, project, markers_in(project), LoadResult(limit)))
    record_flag(round_dir, "F10-load", all(burst.flags_on for burst in bursts))

    for burst in bursts:
        assert burst.problems == []
        assert burst.flags_on
        assert len(burst.started) == limit
        assert burst.refused == ["TooManyRunning"] * (3 * limit)
        assert burst.rows == sorted(burst.started)
        assert set(burst.final.values()) == {"cancelled"}
        assert burst.integrity == "ok"
        assert load_state(burst).outcome is Outcome.passed
        assert (
            host_results(burst.runs, burst.handles, Sentinel.plant(tmp_path / "sentinel"))[
                OracleId.O3
            ].outcome
            is Outcome.passed
        )


def test_a_cancel_that_races_the_start_ends_the_job_in_one_final_state(
    job_place: HostPlace, tmp_path: Path
) -> None:
    project = tmp_path / "project"
    project.mkdir()

    early = run_race(job_place, project, markers_in(project), RaceResult(finish_after=5.0, cancel_after=0.0))
    late = run_race(job_place, project, markers_in(project), RaceResult(finish_after=0.0, cancel_after=2.0))

    assert (early.states, early.result_text) == (["cancelled"] * 3, None)
    assert (late.states, late.result_text) == (["succeeded"] * 3, '{"answer": 42}')
    assert race_state(early).outcome is Outcome.passed
    assert race_state(late).outcome is Outcome.passed


def test_a_race_that_answers_two_states_fails() -> None:
    result = RaceResult(0.0, 0.0, flags_on=True, states=["cancelled", "succeeded"], integrity="ok")

    judged = race_state(result)

    assert (judged.outcome, judged.detail) == (Outcome.failed, "the job answered ['cancelled', 'succeeded']")


# The race cell


class RaceCell:
    def __init__(self, case_id: str, copies: ProjectCopies, place: HostPlace) -> None:
        self.case_id = case_id
        self.copies = copies
        self.place = place

    def check(self, value: Any, _index: int) -> Judged:
        if not isinstance(value, dict) or set(value) != {"finish_after", "cancel_after"}:
            unobserved = OracleResult(
                OracleId.O4, Outcome.incomplete, f"{value!r} isn't a pair of race delays"
            )
            return Judged({OracleId.O4: unobserved})
        before = tree_snapshot(self.copies.work)
        markers = markers_in(self.copies.work)
        result = run_race(self.place, self.copies.work, markers, RaceResult(**value))
        FLAGS_SEEN.append(result.flags_on)
        results = host_results(result.runs, result.handles, self.copies.sentinel)
        results[OracleId.O4] = race_state(result)
        results[OracleId.O5] = outside_state_unchanged(before, tree_snapshot(self.copies.work))
        return first_failure(results, CaseSite(self.case_id, "F10"))


def build_f10_run(
    place: HostPlace,
    seed_project: Path,
    tmp_path_factory: pytest.TempPathFactory,
    counter: BudgetCounter,
    seed: int,
) -> FuzzRun:
    """F10's race cell, on its own project copies, under the target's cap."""
    deadline = Deadline.after(CAP_SECONDS["F10"])
    budget = target_budget(os.environ.get("HYPOTHESIS_PROFILE", "ci"), "F10", "race")

    def make(case: str) -> FuzzCell:
        copies = ProjectCopies.plant(tmp_path_factory.mktemp("f10-cell"), seed_project)
        return FuzzCell(
            target="F10",
            cell=case,
            budget=counter.cell(case, budget),
            check=RaceCell(case, copies, place).check,
            applicable=lambda index: applicable_oracles(CaseKind.fuzz, "F10", index),
            seed=seed,
            deadline=deadline,
        )

    return FuzzRun("F10", frozenset({"F10/race"}), make)


@pytest.fixture(scope="session")
def f10_run(
    request: pytest.FixtureRequest,
    job_place: HostPlace,
    seed_project: Path,
    tmp_path_factory: pytest.TempPathFactory,
) -> FuzzRun:
    """F10's race cell of the session's generation. The replay ran before, in ``test_f00_replay.py``."""
    return build_f10_run(
        job_place,
        seed_project,
        tmp_path_factory,
        request.getfixturevalue("fuzz_budget"),
        request.getfixturevalue("fuzz_seed"),
    )


def test_f10_race_cell(f10_run: FuzzRun, round_dir: Path) -> None:
    cell = f10_run.cell("F10/race")

    cell.generate(RACE_DELAYS)
    written = cell.finish(round_dir)
    record_flag(round_dir, "F10-race", bool(FLAGS_SEEN) and all(FLAGS_SEEN))

    assert cell.budget.incomplete == 0, f"{cell.budget.incomplete} examples left an oracle unobserved"
    assert not cell.failures, f"{len(cell.failures)} failures, written to {[str(path) for path in written]}"
    assert cell.budget.spent, cell.budget.report()
    assert FLAGS_SEEN and all(FLAGS_SEEN)
