# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The installed-build runner's cleanup, output bounds and scratch containment (spec 017 FR-002, FR-048 to
FR-050): every child starts with a cleared environment in scratch, every group it launched is reaped on timeout,
cap breach and interruption, a failed cleanup stops the lane, a noisy child keeps bounded output and stops its step
at the scratch total, and a path that resolves outside scratch is refused before the source changes."""

from __future__ import annotations

import itertools
import json
import os
import subprocess
import sys
import time
from pathlib import Path

import pytest
from release_eval import runner
from release_eval.oracles import (
    CaseKind,
    OracleId,
    Outcome,
    applicable_oracles,
    bounded,
    case_status,
    declared_limit,
)
from release_eval.runner import (
    Breach,
    ChildLimits,
    CleanupFailedError,
    Lane,
    LaneStoppedError,
    OutsideScratchError,
    Placement,
    process_table,
    resolve_in_scratch,
)

CAP = 1 << 30
SLEEPER_WITH_GRANDCHILD = (
    "import subprocess, sys, time\n"
    "child = subprocess.Popen([sys.executable, '-c', 'import time; time.sleep(60)'])\n"
    "print(child.pid, flush=True)\n"
    "time.sleep(60)\n"
)


@pytest.fixture
def placement(tmp_path: Path) -> Placement:
    scratch = tmp_path / "scratch"
    scratch.mkdir()
    return Placement(scratch, scratch)


def alive(pid: int) -> bool:
    return any(process.pid == pid and not process.zombie for process in process_table())


def grandchild_of(child: runner.ContainedChild) -> int:
    """The pid the child printed first, read through its session pipe."""
    return int(child.request(b"", deadline_seconds=30).stdout)


def test_a_benchhand_child_gets_a_cleared_environment_and_the_candidate_interpreter(
    placement: Placement, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    candidate = tmp_path / "candidate"
    subprocess.run(["uv", "venv", "--quiet", "--python", sys.executable, candidate], check=True)
    monkeypatch.setenv("PYTHONPATH", "/checkout/packages/benchhand-core/src")
    monkeypatch.setenv("VIRTUAL_ENV", "/checkout/.venv")
    report = "import json, os, sys; print(json.dumps([sys.prefix, os.getcwd(), os.environ.get('PYTHONPATH'), os.environ.get('VIRTUAL_ENV')]))"

    with Lane().start([candidate / "bin" / "python", "-c", report], placement, ChildLimits(CAP)) as child:
        prefix, cwd, pythonpath, virtual_env = json.loads(child.run(deadline_seconds=30).stdout)

    assert Path(prefix).resolve() == candidate.resolve()
    assert Path(cwd).resolve() == placement.scratch_root.resolve()
    assert pythonpath is None
    assert virtual_env is None


def test_a_child_must_start_in_scratch(placement: Placement, tmp_path: Path) -> None:
    outside = Placement(placement.scratch_root, tmp_path)

    with pytest.raises(OutsideScratchError):
        Lane().start([sys.executable, "-c", "pass"], outside, ChildLimits(CAP))


def test_a_timeout_reaps_every_process_the_child_launched(placement: Placement) -> None:
    with Lane().start([sys.executable, "-c", SLEEPER_WITH_GRANDCHILD], placement, ChildLimits(CAP)) as child:
        run = child.run(deadline_seconds=1)

    grandchild = int(run.stdout.split()[0])
    assert run.breach is Breach.deadline
    assert run.deadline_seconds == 1
    assert not alive(child.process.pid)
    assert not alive(grandchild)


def test_an_interruption_reaps_every_process_the_child_launched(placement: Placement) -> None:
    argv = [sys.executable, "-c", SLEEPER_WITH_GRANDCHILD]
    child = Lane().start(argv, placement, ChildLimits(CAP), session=True)
    grandchild = 0
    with pytest.raises(KeyboardInterrupt), child:
        grandchild = grandchild_of(child)
        raise KeyboardInterrupt

    assert grandchild
    assert not alive(child.process.pid)
    assert not alive(grandchild)


def test_a_failed_cleanup_stops_the_lane_and_starts_no_replacement(
    placement: Placement, monkeypatch: pytest.MonkeyPatch
) -> None:
    lane = Lane()
    child = lane.start([sys.executable, "-c", "import time; time.sleep(60)"], placement, ChildLimits(CAP))
    monkeypatch.setattr(runner, "_signal_processes", lambda group, processes: None)
    monkeypatch.setattr(runner, "REAP_SECONDS", 0.3)
    try:
        with pytest.raises(CleanupFailedError):
            child.run(deadline_seconds=0.3)
        assert lane.stopped is not None

        with pytest.raises(LaneStoppedError):
            lane.start([sys.executable, "-c", "pass"], placement, ChildLimits(CAP))
    finally:
        os.killpg(child.group, 9)
        child.process.wait(10)


SLEEPER = [sys.executable, "-c", "import time; time.sleep(60)"]


def test_a_failed_process_listing_still_kills_the_group_and_stops_the_lane(
    placement: Placement, monkeypatch: pytest.MonkeyPatch
) -> None:
    lane = Lane()
    child = lane.start(SLEEPER, placement, ChildLimits(CAP))

    def failing_ps(timeout: float = 5.0) -> list[runner.Process]:
        raise subprocess.CalledProcessError(1, ["ps"])

    monkeypatch.setattr(runner, "process_table", failing_ps)
    with pytest.raises(CleanupFailedError, match="ps failed"):
        child.reap()
    monkeypatch.undo()

    assert child.process.poll() is not None
    with pytest.raises(LaneStoppedError):
        lane.start([sys.executable, "-c", "pass"], placement, ChildLimits(CAP))


O2_LIMIT = declared_limit("selection.assess", None)


class FakeClock:
    """The runner's ``time``: monotonic time moves only when the runner sleeps or a fake ``ps`` spends it."""

    def __init__(self) -> None:
        self.now = 1000.0

    def monotonic(self) -> float:
        return self.now

    def time(self) -> float:
        return self.now

    def sleep(self, seconds: float) -> None:
        self.now += seconds


def silent_until_reaped(monkeypatch: pytest.MonkeyPatch) -> list[float]:
    """Make ``ps`` time out on every census until the runner starts a reap, then answer; gives each timeout the
    silent censuses were given."""
    real_ps, real_reap = runner.process_table, runner.ContainedChild.reap
    silent: list[float] = []
    reaping = False

    def ps(timeout: float = 5.0) -> list[runner.Process]:
        if not reaping:
            silent.append(timeout)
            raise subprocess.TimeoutExpired(["ps"], timeout)
        return real_ps(timeout)

    def reap(self: runner.ContainedChild) -> None:
        nonlocal reaping
        reaping = True
        real_reap(self)

    monkeypatch.setattr(runner, "process_table", ps)
    monkeypatch.setattr(runner.ContainedChild, "reap", reap)
    return silent


def test_each_census_waits_at_most_what_the_call_has_left(
    placement: Placement, monkeypatch: pytest.MonkeyPatch
) -> None:
    clock, real = FakeClock(), runner.process_table
    asked: list[tuple[float, float]] = []

    def slow_ps(timeout: float = 5.0) -> list[runner.Process]:
        asked.append((clock.now, timeout))
        clock.now += 0.3
        return real(timeout)

    monkeypatch.setattr(runner, "time", clock)
    monkeypatch.setattr(runner, "process_table", slow_ps)
    end = clock.now + 2.0
    with Lane().start(SLEEPER, placement, ChildLimits(CAP)) as child:
        run = child.run(deadline_seconds=2.0)

    assert run.breach is Breach.deadline
    in_call = [(at, timeout) for at, timeout in asked if at < end]
    assert len(in_call) >= 3
    assert [timeout for _, timeout in in_call] == pytest.approx([end - at for at, _ in in_call])


def test_a_census_the_deadline_cuts_short_leaves_a_watched_call_monitored(
    placement: Placement, monkeypatch: pytest.MonkeyPatch
) -> None:
    clock, real = FakeClock(), runner.process_table
    end = clock.now + 1.0

    def cut_at_the_deadline(timeout: float = 5.0) -> list[runner.Process]:
        if 0 < end - clock.now < 0.5:  # the census that the deadline arrives during
            clock.now += timeout
            raise subprocess.TimeoutExpired(["ps"], timeout)
        clock.now += 0.3
        return real(timeout)

    monkeypatch.setattr(runner, "time", clock)
    monkeypatch.setattr(runner, "process_table", cut_at_the_deadline)
    with Lane().start(SLEEPER, placement, ChildLimits(CAP)) as child:
        run = child.run(deadline_seconds=1.0)

    assert run.breach is Breach.deadline
    assert bounded(run, O2_LIMIT).outcome is Outcome.failed


def test_a_full_length_census_timeout_handled_just_after_the_deadline_is_a_miss(
    placement: Placement, monkeypatch: pytest.MonkeyPatch
) -> None:
    clock, real, calls = FakeClock(), runner.process_table, itertools.count()
    end = clock.now + 30.0
    waits: list[float] = []

    def full_wait_ends_late(timeout: float = 5.0) -> list[runner.Process]:
        if next(calls) != 1:  # the first census answers, and so does the cleanup after the second
            return real(timeout)
        waits.append(timeout)
        clock.now = end - 5.02  # starts with 5.02 s left, so gets its whole 5 s
        clock.now += 5.03  # the handler runs 30 ms after the deadline
        raise subprocess.TimeoutExpired(["ps"], timeout)

    monkeypatch.setattr(runner, "time", clock)
    monkeypatch.setattr(runner, "process_table", full_wait_ends_late)
    with Lane().start(SLEEPER, placement, ChildLimits(CAP)) as child:
        run = child.run(deadline_seconds=30.0)

    assert waits == [5.0]
    assert run.breach is Breach.deadline
    assert run.peak_rss_bytes > 0  # a census had answered
    assert bounded(run, O2_LIMIT).outcome is Outcome.incomplete


def test_one_failed_census_leaves_a_call_that_ended_by_itself_incomplete(
    placement: Placement, monkeypatch: pytest.MonkeyPatch
) -> None:
    exits = [sys.executable, "-c", "import time; time.sleep(0.5)"]
    with Lane().start(exits, placement, ChildLimits(CAP)) as child:
        watched = child.run(deadline_seconds=30)
    real, calls = runner.process_table, itertools.count()

    def slow_once(timeout: float = 5.0) -> list[runner.Process]:
        if next(calls) == 0:
            raise subprocess.TimeoutExpired(["ps"], timeout)
        return real(timeout)

    monkeypatch.setattr(runner, "process_table", slow_once)
    with Lane().start(exits, placement, ChildLimits(CAP)) as child:
        missed = child.run(deadline_seconds=30)

    assert bounded(watched, O2_LIMIT).outcome is Outcome.passed
    assert bounded(missed, O2_LIMIT).outcome is Outcome.incomplete
    assert (missed.breach, missed.returncode) == (None, 0)
    assert missed.peak_rss_bytes > 0  # the watch kept sampling after the miss


def test_a_census_that_fails_throughout_never_ends_the_call(
    placement: Placement, monkeypatch: pytest.MonkeyPatch
) -> None:
    silent = silent_until_reaped(monkeypatch)
    exits = [sys.executable, "-c", "import time; time.sleep(1)"]
    with Lane().start(exits, placement, ChildLimits(CAP)) as child:
        run = child.run(deadline_seconds=30)

    assert (run.breach, run.returncode) == (None, 0)
    assert len(silent) > 3
    assert bounded(run, O2_LIMIT).outcome is Outcome.incomplete


def test_a_census_in_the_shutdown_grace_does_not_make_a_call_monitored(
    placement: Placement, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The call ends before any census answered, and a census in the grace finds what the child launched. Each
    process waits for a file the census writes, not for a time, so a loaded host can't end one early."""
    parent_may_exit, grandchild_may_exit = (
        placement.cwd / "parent-may-exit",
        placement.cwd / "grandchild-may-exit",
    )
    lingers = (
        "import pathlib, subprocess, sys, time\n"
        "wait = 'import pathlib, sys, time\\nwhile not pathlib.Path(sys.argv[1]).exists(): time.sleep(0.01)'\n"
        "subprocess.Popen([sys.executable, '-c', wait, sys.argv[2]])\n"
        "while not pathlib.Path(sys.argv[1]).exists(): time.sleep(0.01)\n"
    )
    argv = [sys.executable, "-c", lingers, str(parent_may_exit), str(grandchild_may_exit)]
    child = Lane().start(argv, placement, ChildLimits(CAP))
    real = runner.process_table

    def silent_while_the_call_runs(timeout: float = 5.0) -> list[runner.Process]:
        if child.process.poll() is None:
            parent_may_exit.touch()
            raise subprocess.TimeoutExpired(["ps"], timeout)
        table = real(timeout)
        grandchild_may_exit.touch()
        return table

    monkeypatch.setattr(runner, "process_table", silent_while_the_call_runs)
    with child:
        run = child.run(deadline_seconds=30, settle_seconds=10)

    assert bounded(run, O2_LIMIT).outcome is Outcome.incomplete
    assert (run.breach, run.returncode) == (None, 0)
    assert run.peak_rss_bytes > 0  # a census in the grace answered


def test_a_call_that_reaches_its_deadline_before_any_census_answered_is_incomplete(
    placement: Placement, monkeypatch: pytest.MonkeyPatch
) -> None:
    silent = silent_until_reaped(monkeypatch)
    with Lane().start(SLEEPER, placement, ChildLimits(CAP)) as child:
        run = child.run(deadline_seconds=0.5)

    assert run.breach is Breach.deadline
    assert silent
    assert run.peak_rss_bytes == 0
    assert bounded(run, O2_LIMIT).outcome is Outcome.incomplete


def test_the_scratch_check_runs_while_the_census_fails(
    placement: Placement, monkeypatch: pytest.MonkeyPatch
) -> None:
    silent = silent_until_reaped(monkeypatch)
    lane = Lane()
    (placement.scratch_root / "big").write_bytes(b"x" * 4096)
    with lane.start(SLEEPER, placement, ChildLimits(CAP, scratch_total_bytes=1024)) as child:
        run = child.run(deadline_seconds=5)

    assert silent
    assert run.breach is Breach.scratch_total
    assert lane.stopped is not None


def test_a_cleanup_census_that_times_out_is_retried_with_what_the_verification_has_left(
    placement: Placement, monkeypatch: pytest.MonkeyPatch
) -> None:
    lane = Lane()
    child = lane.start(SLEEPER, placement, ChildLimits(CAP))
    clock, real = FakeClock(), runner.process_table
    waits: list[float] = []

    def first_check_times_out(timeout: float = 5.0) -> list[runner.Process]:
        waits.append(timeout)
        if len(waits) == 2:  # the first census that verifies the kill
            clock.now += 1.0
            raise subprocess.TimeoutExpired(["ps"], timeout)
        return real(timeout)

    monkeypatch.setattr(runner, "time", clock)
    monkeypatch.setattr(runner, "process_table", first_check_times_out)
    child.reap()
    monkeypatch.undo()

    assert len(waits) == 3
    assert waits[2] == pytest.approx(waits[1] - 1.0)
    assert not alive(child.process.pid)
    assert lane.stopped is None


def test_a_cleanup_verification_that_runs_out_of_time_fails_closed(
    placement: Placement, monkeypatch: pytest.MonkeyPatch
) -> None:
    lane = Lane()
    child = lane.start(SLEEPER, placement, ChildLimits(CAP))
    clock, real = FakeClock(), runner.process_table
    waits: list[float] = []

    def first_check_spends_the_budget(timeout: float = 5.0) -> list[runner.Process]:
        waits.append(timeout)
        if len(waits) == 2:  # the first census that verifies the kill
            clock.now += timeout
            raise subprocess.TimeoutExpired(["ps"], timeout)
        return real(timeout)

    monkeypatch.setattr(runner, "time", clock)
    monkeypatch.setattr(runner, "process_table", first_check_spends_the_budget)
    with pytest.raises(CleanupFailedError, match="ps failed"):
        child.reap()
    monkeypatch.undo()

    assert len(waits) == 2
    assert child.process.poll() is not None
    assert lane.stopped is not None


def test_a_cleanup_verification_that_answers_late_fails_closed_even_with_no_survivor(
    placement: Placement, monkeypatch: pytest.MonkeyPatch
) -> None:
    lane = Lane()
    child = lane.start(SLEEPER, placement, ChildLimits(CAP))
    clock, real = FakeClock(), runner.process_table
    waits: list[float] = []

    def verification_answers_late(timeout: float = 5.0) -> list[runner.Process]:
        waits.append(timeout)
        table = real(timeout)
        if len(waits) == 2:  # the first census that verifies the kill
            clock.now += timeout + 0.01  # it lists no survivor, but after the budget
        return table

    monkeypatch.setattr(runner, "time", clock)
    monkeypatch.setattr(runner, "process_table", verification_answers_late)
    with pytest.raises(CleanupFailedError, match="ps failed"):
        child.reap()
    monkeypatch.undo()

    assert len(waits) == 2
    assert child.process.poll() is not None
    assert lane.stopped is not None


def test_a_cleanup_census_that_never_answers_is_asked_twice_and_fails_closed(
    placement: Placement, monkeypatch: pytest.MonkeyPatch
) -> None:
    lane = Lane()
    child = lane.start(SLEEPER, placement, ChildLimits(CAP))
    attempts = itertools.count()

    def never_answers(timeout: float = 5.0) -> list[runner.Process]:
        next(attempts)
        raise subprocess.TimeoutExpired(["ps"], timeout)

    monkeypatch.setattr(runner, "process_table", never_answers)
    with pytest.raises(CleanupFailedError, match="ps failed"):
        child.reap()
    monkeypatch.undo()

    assert next(attempts) == 2
    assert child.process.poll() is not None
    assert lane.stopped is not None


def test_a_request_to_a_child_that_stops_reading_meets_its_deadline(placement: Placement) -> None:
    started = time.monotonic()
    with Lane().start(
        [sys.executable, "-c", "import time; time.sleep(60)"], placement, ChildLimits(CAP), session=True
    ) as child:
        run = child.request(b"x" * (4 << 20), deadline_seconds=1)

    assert run.breach is Breach.deadline
    assert time.monotonic() - started < 15
    assert not alive(child.process.pid)


ECHO = [sys.executable, "-c", "import sys\nfor line in sys.stdin:\n    print(line.strip(), flush=True)\n"]


def test_a_reply_taken_after_a_sample_that_ran_past_the_deadline_is_a_deadline_breach_with_no_reply(
    placement: Placement, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A census is checked against the deadline only before it starts: a reply that arrives while one runs past the
    deadline came too late, and no caller may take it as an answer within the deadline."""
    clock, real = FakeClock(), runner.process_table
    end = clock.now + 1.0

    def held_past_the_deadline(timeout: float = 5.0) -> list[runner.Process]:
        if clock.now < end:
            time.sleep(1.0)  # real time, in which the child replies
            clock.now = end + 0.1
        return real(timeout)

    monkeypatch.setattr(runner, "time", clock)
    monkeypatch.setattr(runner, "process_table", held_past_the_deadline)
    with Lane().start(ECHO, placement, ChildLimits(CAP), session=True) as child:
        run = child.request(b"ping", deadline_seconds=1.0)

    assert (run.breach, run.stdout) == (Breach.deadline, b"")


def test_a_session_child_s_many_short_lines_keep_bounded_output(placement: Placement) -> None:
    chatty = "import sys\nsys.stdout.write('x\\n' * 100000)\n"
    limits = ChildLimits(CAP, output_bound_bytes=1024)

    with Lane().start([sys.executable, "-c", chatty], placement, limits, session=True) as child:
        assert child.process.wait(30) == 0
        assert child._stdout.closed.wait(30)
        run = child.request(b"", deadline_seconds=30)

    assert run.stdout == b"x"
    assert run.dropped_bytes == 98976


def test_a_session_child_that_streams_skipped_lines_without_end_meets_its_deadline(
    placement: Placement,
) -> None:
    streamer = (
        "import sys\n"
        'note = \'{"jsonrpc": "2.0", "method": "notifications/progress"}\\n\' * 1000\n'
        "while True:\n    sys.stdout.write(note)\n"
    )
    limits = ChildLimits(CAP, output_bound_bytes=64 << 10)

    skipped = itertools.count()

    def slow_skip(line: bytes) -> bool:
        if next(skipped) % 64 == 0:
            time.sleep(0.01)
        return False

    started = time.monotonic()
    with Lane().start([sys.executable, "-c", streamer], placement, limits, session=True) as child:
        run = child.request(b"", deadline_seconds=2, accept=slow_skip)

    assert run.breach is Breach.deadline
    assert time.monotonic() - started < 15
    assert run.stdout == b""
    assert run.dropped_bytes > 0
    assert not alive(child.process.pid)
    assert not runner.launched_processes(process_table(), child.group)


def test_a_noisy_child_keeps_bounded_output(placement: Placement) -> None:
    noisy = "import sys\nfor _ in range(2000):\n    sys.stdout.write('x' * 4096)\n    sys.stderr.write('y' * 4096)\n"
    limits = ChildLimits(CAP, output_bound_bytes=1024)

    with Lane().start([sys.executable, "-c", noisy], placement, limits) as child:
        run = child.run(deadline_seconds=60)

    assert run.returncode == 0
    assert run.stdout == b"x" * 1024
    assert run.stderr == b"y" * 1024
    assert run.dropped_bytes == 2 * (2000 * 4096 - 1024)


def test_a_noisy_child_stops_its_step_at_the_scratch_total_and_leaves_its_case_incomplete(
    placement: Placement,
) -> None:
    writer = "import time\nwith open('noise.log', 'wb') as log:\n    while True:\n        log.write(b'z' * 65536)\n        log.flush()\n        time.sleep(0.001)\n"
    limits = ChildLimits(CAP, output_bound_bytes=1024, scratch_total_bytes=2 << 20)

    lane = Lane()
    with lane.start([sys.executable, "-c", writer], placement, limits) as child:
        run = child.run(deadline_seconds=60)

    assert run.breach is Breach.scratch_total
    assert run.stdout == b""
    with pytest.raises(LaneStoppedError, match="scratch"):
        lane.start([sys.executable, "-c", "pass"], placement, limits)
    assert (placement.scratch_root / "noise.log").is_file()
    o2 = bounded(run, declared_limit("selection.assess", None))
    assert o2.outcome is Outcome.incomplete
    applicable = applicable_oracles(CaseKind.simple)
    assert case_status(applicable, {OracleId.O2: o2}) is Outcome.incomplete


def test_a_child_that_writes_past_the_scratch_total_and_exits_at_once_stops_the_lane(
    placement: Placement, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(runner, "SCRATCH_SAMPLE_SECONDS", 3600.0)
    writer = "import time\ntime.sleep(2)\nopen('big.bin', 'wb').write(b'z' * (3 << 20))\n"
    limits = ChildLimits(CAP, scratch_total_bytes=2 << 20)

    lane = Lane()
    with lane.start([sys.executable, "-c", writer], placement, limits) as child:
        run = child.run(deadline_seconds=60)

    assert run.returncode == 0
    assert run.breach is Breach.scratch_total
    with pytest.raises(LaneStoppedError, match="scratch"):
        lane.start([sys.executable, "-c", "pass"], placement, limits)


def test_a_file_past_the_scratch_total_at_exit_that_the_shutdown_removes_still_stops_the_lane(
    placement: Placement, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(runner, "SCRATCH_SAMPLE_SECONDS", 3600.0)
    cleaner = "import os, time\ntime.sleep(0.5)\nos.remove('big.bin')\n"
    writer = (
        "import subprocess, sys, time\ntime.sleep(1)\nopen('big.bin', 'wb').write(b'z' * (3 << 20))\n"
        f"subprocess.Popen([sys.executable, '-c', {cleaner!r}])\n"
    )
    limits = ChildLimits(CAP, scratch_total_bytes=2 << 20)

    lane = Lane()
    with lane.start([sys.executable, "-c", writer], placement, limits) as child:
        run = child.run(deadline_seconds=60, settle_seconds=10)

    assert run.returncode == 0
    assert run.breach is Breach.scratch_total
    with pytest.raises(LaneStoppedError, match="scratch"):
        lane.start([sys.executable, "-c", "pass"], placement, limits)


def test_a_child_that_writes_past_the_scratch_total_and_then_hangs_fails_o2_and_stops_the_lane(
    placement: Placement, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(runner, "SCRATCH_SAMPLE_SECONDS", 3600.0)
    writer = "import time\ntime.sleep(1)\nopen('big.bin', 'wb').write(b'z' * (3 << 20))\ntime.sleep(60)\n"
    limits = ChildLimits(CAP, scratch_total_bytes=2 << 20)

    lane = Lane()
    with lane.start([sys.executable, "-c", writer], placement, limits) as child:
        run = child.run(deadline_seconds=3)

    assert run.breach is Breach.deadline
    assert bounded(run, declared_limit("selection.assess", None)).outcome is Outcome.failed
    assert not alive(child.process.pid)
    with pytest.raises(LaneStoppedError, match="scratch"):
        lane.start([sys.executable, "-c", "pass"], placement, limits)


def test_a_damage_path_through_a_link_back_to_its_source_is_refused_before_the_source_changes(
    tmp_path: Path, placement: Placement
) -> None:
    source = tmp_path / "benchhand-test-project" / "design" / "project.yaml"
    source.parent.mkdir(parents=True)
    source.write_text("name: lamp\n")
    copy = placement.scratch_root / "copy" / "design"
    copy.mkdir(parents=True)
    (copy / "project.yaml").symlink_to(source)

    with pytest.raises(OutsideScratchError):
        resolve_in_scratch(placement.scratch_root, copy / "project.yaml").write_text("")

    assert source.read_text() == "name: lamp\n"
    inside = copy / "kept.yaml"
    assert resolve_in_scratch(placement.scratch_root, inside) == inside.resolve()


def test_a_reaped_leader_s_group_number_is_never_signalled_again(
    placement: Placement, monkeypatch: pytest.MonkeyPatch
) -> None:
    child = Lane().start([sys.executable, "-c", "import time; time.sleep(60)"], placement, ChildLimits(CAP))
    group = child.group
    sent: list[tuple[str, int]] = []
    kill, killpg = os.kill, os.killpg
    monkeypatch.setattr(os, "kill", lambda pid, number: (sent.append(("kill", pid)), kill(pid, number))[1])
    monkeypatch.setattr(
        os, "killpg", lambda pid, number: (sent.append(("killpg", pid)), killpg(pid, number))[1]
    )
    killpg(group, 9)
    child.process.wait(10)

    child.reap()

    assert ("killpg", group) not in sent
