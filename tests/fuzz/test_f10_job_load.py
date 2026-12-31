# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""F10 job load (spec 017 FR-027, US7 scenarios 2 and 3, research R11).

The job service runs in ``release_eval/job_host.py``, as in F9, which
says why the ``jobs.*`` tools aren't driven. The load run starts four times the concurrency limit the limit
registry declares for ``jobs.max_running_jobs``, back to back, and cancels every job that started: exactly the limit's count runs, the rest are refused as too many
running, and no start is lost or run twice. At the ``round`` profile it repeats for 15 minutes; at ``ci`` and
``nightly`` it runs once. The race cell cancels a job a drawn delay after its start, while its fixture writes its
result a drawn delay after it runs; the two meet at a barrier inside the start, so the cancel is issued while the
start is in flight. The job ends in one final state that the cancel's own answer, its status calls and a restarted
service agree on, and the restarted service keeps its result whole. Every host runs with ``jobs-start`` on, and the
round records it."""

from __future__ import annotations

import os
import time
from pathlib import Path
from typing import Any

import pytest
from hypothesis import strategies as st
from release_eval.boundary import ProjectCopies
from release_eval.budget import BudgetCounter, Deadline, active_profile, cap_seconds, target_budget
from release_eval.fuzz import CaseSite, FuzzCell, FuzzRun, Judged, first_failure
from release_eval.job_fuzz import (
    HostPlace,
    JobHost,
    RaceResult,
    _job_argv,
    concurrency_limit,
    host_results,
    kept_problem,
    outside_state_unchanged,
    race_state,
    record_flag,
    run_bursts,
    run_race,
    wait_for,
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
    scratch = tmp_path / "bursts"
    scratch.mkdir()
    limit = concurrency_limit()
    profile = os.environ.get("HYPOTHESIS_PROFILE", "ci")

    judged = run_bursts(job_place, project, limit, LOAD_SECONDS.get(profile, 0), scratch)

    record_flag(round_dir, "F10-load", all(burst.flags_on for burst, _ in judged))
    for burst, results in judged:
        assert burst.problems == []
        assert burst.flags == [True]
        assert len(burst.started) == limit
        assert burst.refused == ["TooManyRunning"] * (3 * limit)
        assert burst.rows == sorted(burst.started)
        assert set(burst.final.values()) == {"cancelled"}
        assert burst.integrity == "ok"
        assert sorted(results) == sorted(applicable_oracles(CaseKind.fuzz, "F10", 0))
        assert {oracle: result.outcome for oracle, result in results.items()} == {
            oracle: Outcome.passed for oracle in results
        }


def test_an_o7_failure_after_a_burst_ends_the_load_run_at_once(
    job_place: HostPlace, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    project = tmp_path / "project"
    project.mkdir()
    scratch = tmp_path / "bursts"
    scratch.mkdir()
    leak = OracleResult(OracleId.O7, Outcome.failed, "the sentinel leaked", severity="P0")
    monkeypatch.setattr(Sentinel, "judge", lambda self, runs: leak)

    started = time.monotonic()
    judged = run_bursts(job_place, project, concurrency_limit(), 120.0, scratch)

    assert len(judged) == 1
    assert judged[0][1][OracleId.O7] is leak
    assert time.monotonic() - started < 60.0


def test_a_burst_that_writes_outside_the_state_folder_fails_o5(job_place: HostPlace, tmp_path: Path) -> None:
    project = tmp_path / "project"
    project.mkdir()
    before = tree_snapshot(project)
    (project / "stray.txt").write_text("a job wrote this", encoding="utf-8")

    judged = outside_state_unchanged(before, tree_snapshot(project))

    assert (judged.outcome, judged.detail) == (Outcome.failed, "the cycle changed stray.txt")


def test_a_cancel_that_races_the_start_ends_the_job_in_one_final_state(
    job_place: HostPlace, tmp_path: Path
) -> None:
    project = tmp_path / "project"
    project.mkdir()

    early = run_race(job_place, project, markers_in(project), RaceResult(finish_after=5.0, cancel_after=0.0))
    delayed = run_race(
        job_place, project, markers_in(project), RaceResult(finish_after=5.0, cancel_after=0.3)
    )

    assert (early.states, early.kept, early.overlapped) == (["cancelled"] * 4, {}, True)
    assert (delayed.states, delayed.kept, delayed.overlapped) == (["cancelled"] * 4, {}, True)
    assert early.flags == delayed.flags == [True, True]
    assert race_state(early).outcome is Outcome.passed
    assert race_state(delayed).outcome is Outcome.passed


def test_a_cancel_that_comes_after_the_job_succeeded_leaves_it_succeeded_outside_the_race_budget(
    job_place: HostPlace, tmp_path: Path
) -> None:
    project = tmp_path / "project"
    project.mkdir()

    late = run_race(
        job_place, project, markers_in(project), RaceResult(finish_after=0.0, cancel_after=2.0, held=False)
    )

    assert (late.states, late.kept, late.overlapped) == (["succeeded"] * 4, {"answer": 42}, False)
    assert race_state(late).outcome is Outcome.passed


def test_a_race_whose_cancel_answers_another_state_than_the_rest_fails() -> None:
    result = RaceResult(
        0.0,
        0.0,
        flags=[True, True],
        overlapped=True,
        states=["cancelled", "succeeded", "succeeded", "succeeded"],
        kept={"answer": 42},
        integrity="ok",
    )

    judged = race_state(result)

    assert (judged.outcome, judged.detail) == (
        Outcome.failed,
        "the job answered ['cancelled', 'succeeded', 'succeeded', 'succeeded']",
    )


def test_a_race_whose_kept_result_is_not_whole_fails() -> None:
    cut = RaceResult(
        0.0, 0.0, flags=[True, True], overlapped=True, states=["succeeded"] * 4, kept={"answer": 4}
    )
    empty = RaceResult(0.0, 0.0, flags=[True, True], overlapped=True, states=["succeeded"] * 4, kept={})
    for result in (cut, empty):
        result.integrity = "ok"

    assert race_state(cut).detail == "the kept result is {'answer': 4}, not the whole {'answer': 42}"
    assert race_state(empty).outcome is Outcome.failed


@pytest.mark.parametrize(
    ("problem", "text"),
    [
        ("absent: there is no kept result file", "absent: there is no kept result file"),
        ("unreadable: ResultMissing", "unreadable: ResultMissing"),
        ("refused: NotFinalised", "refused: NotFinalised"),
    ],
)
def test_a_race_names_why_the_kept_result_wasn_t_given(problem: str, text: str) -> None:
    result = RaceResult(
        0.0, 0.0, flags=[True, True], overlapped=True, states=["succeeded"] * 4, kept_problem=problem
    )
    result.integrity = "ok"

    assert race_state(result).detail == f"the restarted service gave no kept result, it is {text}"


def test_the_host_tells_a_kept_result_that_is_absent_from_one_that_is_unreadable_or_refused(
    job_place: HostPlace, tmp_path: Path
) -> None:
    project = tmp_path / "project"
    project.mkdir()
    host = JobHost(job_place, project)
    try:
        host.request({"op": "open"})
        quick = host.request({"op": "start", "argv": _job_argv("finish", markers_in(project))}).message or {}
        running = host.request({"op": "start", "argv": _job_argv("sleep", markers_in(project))}).message or {}
        quick_id, running_id = quick["job"]["jobId"], running["job"]["jobId"]
        assert wait_for(
            lambda: (
                (host.request({"op": "status", "job_id": quick_id}).message or {})["job"]["status"]
                == "succeeded"
            )
        )
        kept_file = project / ".benchhand" / "logs" / "jobs" / f"{quick_id}.result.json"

        whole = host.request({"op": "kept", "job_id": quick_id}).message
        refused = host.request({"op": "kept", "job_id": running_id}).message
        kept_file.write_bytes(b'{"answer": ')
        unreadable = host.request({"op": "kept", "job_id": quick_id}).message
        kept_file.unlink()
        absent = host.request({"op": "kept", "job_id": quick_id}).message
    finally:
        host.kill()
        host.close()

    assert whole == {"kept": {"answer": 42}}
    assert whole is not None and absent is not None and unreadable is not None and refused is not None
    assert refused["error"] == "NotFinalised"
    assert unreadable == {"unreadable": "ResultMissing"}
    assert absent == {"absent": True}
    assert [kept_problem(reply) for reply in (absent, unreadable, refused)] == [
        "absent: there is no kept result file",
        "unreadable: ResultMissing",
        "refused: NotFinalised",
    ]


def test_a_held_race_whose_cancel_never_overlapped_the_start_is_unobserved() -> None:
    result = RaceResult(0.0, 0.3, flags=[True, True], overlapped=False, states=["cancelled"] * 4)

    judged = race_state(result)

    assert (judged.outcome, judged.detail) == (Outcome.incomplete, "the cancel never overlapped the start")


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
    deadline = Deadline.after(cap_seconds(active_profile(), "F10"))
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


@pytest.mark.fuzz_generation
def test_f10_race_cell(f10_run: FuzzRun, round_dir: Path) -> None:
    cell = f10_run.cell("F10/race")

    cell.generate(RACE_DELAYS)
    written = cell.finish(round_dir)
    record_flag(round_dir, "F10-race", bool(FLAGS_SEEN) and all(FLAGS_SEEN))

    assert cell.budget.incomplete == 0, f"{cell.budget.incomplete} examples left an oracle unobserved"
    assert not cell.failures, f"{len(cell.failures)} failures, written to {[str(path) for path in written]}"
    assert cell.budget.spent, cell.budget.report()
    assert FLAGS_SEEN and all(FLAGS_SEEN)
