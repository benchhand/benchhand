# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""F9 job kills (spec 017 FR-027, FR-033, FR-049, US7 scenario 1, research R11).

The job service runs in ``release_eval/job_host.py``, a child in a process group of its own that hosts
``JobService`` directly, so the harness can kill the service from outside at a checkpoint it observed and start it
again. These cells don't drive the ``jobs.*`` tools: ``benchhand mcp`` runs a job service of its own, in a thread of
its server process. Each cycle brings a fixture job to a checkpoint, sends
SIGKILL to the service or the job's child, checks the kept processes before cleanup, starts the service again and
checks its report, the job's state and ``PRAGMA integrity_check`` (``release_eval.job_fuzz``). Each checkpoint has
its expected state, and the two cells, service kills and child kills, draw checkpoints for their budgets. Every
host runs with ``jobs-start`` on, from a scratch copy of the shipped flags, and the round records it."""

from __future__ import annotations

import os
import signal
import subprocess
import sys
from collections.abc import Callable
from pathlib import Path
from typing import Any, cast

import pytest
from hypothesis import strategies as st
from release_eval import job_fuzz
from release_eval.boundary import ProjectCopies
from release_eval.budget import BudgetCounter, Deadline, active_profile, cap_seconds, target_budget
from release_eval.fuzz import CaseSite, FuzzCell, FuzzRun, Judged, first_failure
from release_eval.job_fuzz import (
    EXPECTED_STATE,
    FIXTURE_MODE,
    Checkpoint,
    CycleResult,
    HostPlace,
    JobHost,
    KillTarget,
    cycle_state,
    host_results,
    outside_state_unchanged,
    record_flag,
    run_cycle,
    still_running,
    wait_for,
)
from release_eval.oracles import (
    CallLimit,
    CaseKind,
    OracleId,
    OracleResult,
    Outcome,
    applicable_oracles,
    tree_snapshot,
)
from release_eval.runner import Breach

pytestmark = pytest.mark.fuzz

RERUN = {"tool": "jobs.start", "arguments": {"kind": "eval/fixture", "arguments": {}}}

CYCLES = sorted(EXPECTED_STATE)
CELL_KINDS = {KillTarget.service: "service_kill", KillTarget.child: "child_kill"}
CELL_CHECKPOINTS = {
    target: sorted(checkpoint for kill, checkpoint in EXPECTED_STATE if kill is target)
    for target in KillTarget
}
FLAGS_SEEN: dict[str, list[bool]] = {}
"""Whether ``jobs-start`` was on in each cycle of each cell, which the round records (R11)."""


def markers_in(scratch: Path) -> Path:
    markers = scratch / "markers"
    markers.mkdir(parents=True, exist_ok=True)
    return markers


def cycle(
    place: HostPlace, project: Path, target: KillTarget, checkpoint: Checkpoint, mode: str
) -> CycleResult:
    markers = markers_in(project.parent / f"markers-{len(os.listdir(project.parent))}")
    return run_cycle(place, project, markers, CycleResult(checkpoint, target, mode))


# One expected state per checkpoint (R11)


@pytest.mark.parametrize(("target", "checkpoint"), CYCLES)
def test_each_checkpoint_s_kill_gives_its_expected_state(
    target: KillTarget, checkpoint: Checkpoint, job_place: HostPlace, tmp_path: Path
) -> None:
    project = tmp_path / "project"
    project.mkdir()

    result = cycle(job_place, project, target, checkpoint, FIXTURE_MODE.get(checkpoint, "sleep"))

    assert result.problems == []
    assert result.flags == [True, True]
    assert result.reported == EXPECTED_STATE[target, checkpoint]
    assert result.rerun == (RERUN if result.reported == "interrupted" else None)
    assert result.orphans == []
    assert result.replacements == []
    assert result.integrity == "ok"
    assert cycle_state(result, EXPECTED_STATE[target, checkpoint]).outcome is Outcome.passed


def test_the_expected_states_follow_spec_004_s_edge_cases() -> None:
    assert {f"{target}/{checkpoint}": state for (target, checkpoint), state in EXPECTED_STATE.items()} == {
        "service/before_commit": "no job",
        "service/before_spawn": "interrupted",
        "service/child_running": "interrupted",
        "service/result_written": "interrupted",
        "service/terminal_row": "succeeded",
        "child/child_running": "failed",
        "child/result_written": "failed",
    }


def test_a_fixture_job_that_leaves_a_child_running_is_an_orphaned_process_before_cleanup(
    job_place: HostPlace, tmp_path: Path
) -> None:
    project = tmp_path / "project"
    project.mkdir()

    result = cycle(job_place, project, KillTarget.service, Checkpoint.child_running, "escape")
    judged = cycle_state(result, "interrupted")

    assert len(result.orphans) == 1
    assert judged.outcome is Outcome.failed
    assert judged.severity == "P1"
    assert judged.detail.startswith("orphaned process: ")
    leaked = next(process for process in result.kept if process.pid == result.orphans[0])
    assert wait_for(lambda: not still_running(leaked), 10.0)
    assert result.integrity == "ok"


def test_a_child_kill_checks_the_kept_processes_before_the_host_is_cleaned_up(
    job_place: HostPlace, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    project = tmp_path / "project"
    project.mkdir()
    result = CycleResult(Checkpoint.child_running, KillTarget.child, "escape")
    orphans_when_closed: list[list[int]] = []
    close = JobHost.close

    def closing(host: JobHost) -> None:
        orphans_when_closed.append(list(result.orphans))
        close(host)

    monkeypatch.setattr(JobHost, "close", closing)

    run_cycle(job_place, project, markers_in(tmp_path), result)

    assert len(orphans_when_closed[0]) == 1
    assert cycle_state(result, "failed").detail.startswith("orphaned process: ")


def test_a_child_kill_signals_the_fixture_command_and_nothing_else(
    job_place: HostPlace, tmp_path: Path, signals: list[tuple[str, int]]
) -> None:
    project = tmp_path / "project"
    project.mkdir()

    result = cycle(job_place, project, KillTarget.child, Checkpoint.child_running, "sleep")

    assert result.command is not None
    assert result.reported == "failed"
    assert [target for kind, target in signals if kind == "kill"] == [result.command.pid, *result.groups]
    assert [target for kind, target in signals if kind == "killpg"] == result.groups
    assert result.command.pid != result.kept[0].pid


def test_a_service_kill_never_signals_a_group_after_its_leader_was_reaped(
    job_place: HostPlace, tmp_path: Path, signals: list[tuple[str, int]]
) -> None:
    project = tmp_path / "project"
    project.mkdir()

    result = cycle(job_place, project, KillTarget.service, Checkpoint.child_running, "sleep")

    assert len(result.groups) == 2
    assert [target for kind, target in signals if kind == "killpg"] == result.groups
    assert {target for kind, target in signals if kind == "kill"} <= {
        *(process.pid for process in result.kept),
        *result.groups,
    }


def test_a_checkpoint_request_that_times_out_is_not_followed_by_a_second_group_signal(
    job_place: HostPlace, tmp_path: Path, signals: list[tuple[str, int]], monkeypatch: pytest.MonkeyPatch
) -> None:
    project = tmp_path / "project"
    project.mkdir()
    request = JobHost.request

    def checkpoint_times_out(host: JobHost, message: Any) -> Any:
        """Every request keeps its normal limit but the checkpoint's own ``start``, whose deadline is already past."""
        if message["op"] != "start":
            return request(host, message)
        with monkeypatch.context() as patch:
            patch.setattr(job_fuzz, "REQUEST_LIMIT", CallLimit("job host request", 0.0, None))
            return request(host, message)

    monkeypatch.setattr(JobHost, "request", checkpoint_times_out)

    result = cycle(job_place, project, KillTarget.service, Checkpoint.before_commit, "sleep")

    assert [target for kind, target in signals if kind == "killpg"] == result.groups[:1]
    assert result.flags == [True]
    assert [run.breach for run in result.runs] == [None, Breach.deadline]
    assert result.problems
    assert len(result.groups) == 1
    assert cycle_state(result, "no job").outcome is not Outcome.passed


def test_a_process_outside_the_cycle_is_never_signalled(
    job_place: HostPlace, tmp_path: Path, signals: list[tuple[str, int]]
) -> None:
    project = tmp_path / "project"
    project.mkdir()
    bystander = subprocess.Popen(
        [sys.executable, "-c", "import time; time.sleep(600)"], start_new_session=True
    )
    results = []
    try:
        for target, checkpoint in CYCLES:
            results.append(
                cycle(job_place, project, target, checkpoint, FIXTURE_MODE.get(checkpoint, "sleep"))
            )

        assert bystander.poll() is None
        groups = {group for result in results for group in result.groups}
        kept = {process.pid for result in results for process in result.kept}
        assert bystander.pid not in groups | kept
        assert {target for kind, target in signals if kind == "killpg"} <= groups
        assert {target for kind, target in signals if kind == "kill"} <= kept | groups
    finally:
        bystander.kill()
        bystander.wait(10)


@pytest.fixture
def signals(monkeypatch: pytest.MonkeyPatch) -> list[tuple[str, int]]:
    """Every SIGKILL that ``os.kill`` and ``os.killpg`` send during the test, as (kind, target), still sent."""
    sent: list[tuple[str, int]] = []
    kill, killpg = os.kill, os.killpg

    def recording(kind: str, send: Callable[[int, int], None]) -> Callable[[int, int], None]:
        def record(target: int, number: int) -> None:
            if number == signal.SIGKILL:
                sent.append((kind, target))
            send(target, number)

        return record

    monkeypatch.setattr(os, "kill", recording("kill", kill))
    monkeypatch.setattr(os, "killpg", recording("killpg", killpg))
    return sent


# The checkpoints are reached for real, and the cycle can fail


def test_the_before_commit_checkpoint_stops_a_real_start_before_its_row(
    job_place: HostPlace, tmp_path: Path
) -> None:
    project = tmp_path / "project"
    project.mkdir()

    result = cycle(job_place, project, KillTarget.service, Checkpoint.before_commit, "sleep")

    paused = [run.stdout for run in result.runs if b'"at": "commit"' in run.stdout]
    assert len(paused) == 1
    assert result.problems == []
    assert result.reported == "no job"
    assert job_fuzz.journal_ids(project) == []


def test_a_terminal_row_that_the_journal_never_shows_leaves_the_checkpoint_unobserved(
    job_place: HostPlace, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    project = tmp_path / "project"
    project.mkdir()
    wait = job_fuzz.wait_for
    monkeypatch.setattr(job_fuzz, "wait_for", lambda predicate, seconds=1.0: wait(predicate, 1.0))
    monkeypatch.setattr(job_fuzz, "new_row_status", lambda project, before: "running")

    result = cycle(job_place, project, KillTarget.service, Checkpoint.terminal_row, "finish")

    assert result.problems == ["the journal's row never read succeeded: running"]
    assert cycle_state(result, "succeeded").outcome is Outcome.incomplete


def test_an_error_in_a_cycle_keeps_the_integrity_check_and_the_error(
    job_place: HostPlace, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    project = tmp_path / "project"
    project.mkdir()

    def corrupts(*_arguments: Any) -> None:
        database = project / job_fuzz.STATE_DATABASE
        for leftover in (f"{database}-wal", f"{database}-shm"):
            Path(leftover).unlink(missing_ok=True)
        database.write_bytes(b"not a database" * 100)
        raise ValueError("a reply that isn't JSON")

    monkeypatch.setattr(job_fuzz, "_restart", corrupts)

    result = cycle(job_place, project, KillTarget.service, Checkpoint.child_running, "sleep")
    judged = cycle_state(result, "interrupted")

    assert result.problems == ["the cycle raised ValueError: a reply that isn't JSON"]
    assert result.integrity.startswith(f"{job_fuzz.STATE_DATABASE} doesn't open")
    assert judged.outcome is Outcome.failed
    assert judged.detail.endswith("the cycle raised ValueError: a reply that isn't JSON")


def test_an_interrupted_job_with_the_wrong_next_action_fails() -> None:
    result = CycleResult(Checkpoint.child_running, KillTarget.service, "sleep", flags=[True, True])
    result.reported, result.interrupted_listed, result.integrity = "interrupted", True, "ok"
    result.rerun = {"tool": "jobs.status", "arguments": {"job_id": "job_1"}}

    judged = cycle_state(result, "interrupted")

    assert (judged.outcome, judged.severity) == (Outcome.failed, "P1")
    assert judged.detail == "the next action is {'tool': 'jobs.status', 'arguments': {'job_id': 'job_1'}}"


def test_a_cycle_whose_restarted_host_ran_without_jobs_start_fails() -> None:
    result = CycleResult(Checkpoint.child_running, KillTarget.service, "sleep", flags=[True, False])
    result.reported, result.interrupted_listed, result.integrity = "interrupted", True, "ok"
    result.rerun = RERUN

    judged = cycle_state(result, "interrupted")

    assert (judged.outcome, judged.detail) == (Outcome.failed, "jobs-start wasn't on in both hosts")


# The fuzz cells


class KillCell:
    """One F9 cell: each example is a checkpoint of its kill target, run as one cycle on the cell's copy."""

    def __init__(self, case_id: str, target: KillTarget, copies: ProjectCopies, place: HostPlace) -> None:
        self.case_id = case_id
        self.target = target
        self.copies = copies
        self.place = place

    def check(self, value: Any, _index: int) -> Judged:
        if (self.target, value) not in EXPECTED_STATE:
            unobserved = OracleResult(
                OracleId.O4, Outcome.incomplete, f"{value!r} isn't a checkpoint of {self.target}"
            )
            return Judged({OracleId.O4: unobserved})
        checkpoint = Checkpoint(value)
        before = tree_snapshot(self.copies.work)
        result = cycle(
            self.place, self.copies.work, self.target, checkpoint, FIXTURE_MODE.get(checkpoint, "sleep")
        )
        FLAGS_SEEN.setdefault(self.case_id, []).append(result.flags == [True, True])
        results = host_results(result.runs, result.handles, self.copies.sentinel)
        results[OracleId.O4] = cycle_state(result, EXPECTED_STATE[self.target, checkpoint])
        results[OracleId.O5] = outside_state_unchanged(before, tree_snapshot(self.copies.work))
        return first_failure(results, CaseSite(self.case_id, "F9"))


def build_f09_run(
    place: HostPlace,
    seed_project: Path,
    tmp_path_factory: pytest.TempPathFactory,
    counter: BudgetCounter,
    seed: int,
) -> FuzzRun:
    """Both F9 cells, each made on first use on its own project copies, under the target's one cap."""
    deadline = Deadline.after(cap_seconds(active_profile(), "F9"))
    profile = os.environ.get("HYPOTHESIS_PROFILE", "ci")

    def make(case: str) -> FuzzCell:
        target = next(kill for kill, kind in CELL_KINDS.items() if case == f"F9/{kind}")
        copies = ProjectCopies.plant(tmp_path_factory.mktemp("f09-cell"), seed_project)
        kill = KillCell(case, target, copies, place)
        return FuzzCell(
            target="F9",
            cell=case,
            budget=counter.cell(case, target_budget(profile, "F9", CELL_KINDS[target])),
            check=kill.check,
            applicable=lambda index: applicable_oracles(CaseKind.fuzz, "F9", index),
            seed=seed,
            deadline=deadline,
        )

    return FuzzRun("F9", frozenset(f"F9/{kind}" for kind in CELL_KINDS.values()), make)


def checkpoint_strategy(target: KillTarget) -> st.SearchStrategy[str]:
    return st.sampled_from([str(checkpoint) for checkpoint in CELL_CHECKPOINTS[target]])


@pytest.fixture(scope="session")
def f09_run(
    request: pytest.FixtureRequest,
    job_place: HostPlace,
    seed_project: Path,
    tmp_path_factory: pytest.TempPathFactory,
) -> FuzzRun:
    """Both F9 cells of the session's generation. The replay ran before, in ``test_f00_replay.py``."""
    return build_f09_run(
        job_place,
        seed_project,
        tmp_path_factory,
        request.getfixturevalue("fuzz_budget"),
        request.getfixturevalue("fuzz_seed"),
    )


@pytest.mark.fuzz_generation
@pytest.mark.parametrize("target", list(KillTarget))
def test_f09_kill_cell(target: KillTarget, f09_run: FuzzRun, round_dir: Path) -> None:
    cell = f09_run.cell(f"F9/{CELL_KINDS[target]}")

    cell.generate(checkpoint_strategy(target))
    written = cell.finish(round_dir)
    record_flag(round_dir, f"F9-{CELL_KINDS[target]}", all(FLAGS_SEEN.get(cell.cell, [False])))

    assert cell.budget.incomplete == 0, f"{cell.budget.incomplete} examples left an oracle unobserved"
    assert not cell.failures, f"{len(cell.failures)} failures, written to {[str(path) for path in written]}"
    assert cell.budget.spent, cell.budget.report()


def test_the_heavy_profile_runs_each_cell_s_checkpoints_once_and_every_one(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, tmp_path_factory: pytest.TempPathFactory
) -> None:
    """The heavy count is what each cell can draw: it runs exactly that many checks, one per checkpoint, and none
    is left uncovered (bhn-caxbf). Each check here is a recording stand-in with complete oracle results."""
    seen: dict[str, list[str]] = {}

    def recording(self: KillCell, value: Any, index: int) -> Judged:
        seen.setdefault(self.case_id, []).append(value)
        passed = {
            oracle: OracleResult(oracle, Outcome.passed)
            for oracle in applicable_oracles(CaseKind.fuzz, "F9", index)
        }
        return Judged(passed)

    monkeypatch.setenv("HYPOTHESIS_PROFILE", "heavy")
    monkeypatch.setattr(KillCell, "check", recording)
    seed_project = tmp_path / "seed"
    seed_project.mkdir()
    counter = BudgetCounter(fixed=True)
    run = build_f09_run(cast(HostPlace, None), seed_project, tmp_path_factory, counter, 0)

    for target, kind in CELL_KINDS.items():
        run.cell(f"F9/{kind}").generate(checkpoint_strategy(target))

    for target, kind in CELL_KINDS.items():
        case = f"F9/{kind}"
        assert sorted(seen[case]) == [str(checkpoint) for checkpoint in CELL_CHECKPOINTS[target]], case
        assert (counter.cells[case].budget, counter.cells[case].counted) == (len(seen[case]),) * 2
    assert counter.complete()
