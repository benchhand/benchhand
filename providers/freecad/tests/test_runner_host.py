# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The job runner through spec 010's host (spec 015, FR-027 to FR-031, FR-043, FR-056, FR-062, FR-067, FR-068; SC-003).

Each test starts the test-only ``cad-app`` provider from the test manifest under ``cad_app/`` the way the server
does: the real ``ProviderHost`` reads a ``benchhand.toml`` that lists a copy of it, starts it under a stand-in
``freecadcmd`` found as a supported FreeCAD, and checks each answer as it would any provider's. The jobs are the
stand-in's ``cad_app_job.py``, run by the production runner, watchdog and ``job_main``. ``input.mode`` says what a
job does (``cad_app_job.MODES``).
"""

from __future__ import annotations

import time
from collections.abc import Callable, Iterator
from pathlib import Path
from typing import Any

import pytest
from benchhand_core.providers import residency
from benchhand_core.providers.connection import Connection
from benchhand_core.providers.deadlines import DeadlinePolicy, Deadlines
from freecad_stand_in import (
    NAME,
    WAIT,
    World,
    assert_gone,
    default_environment,
    host_over,
    is_alive,
    make_stand_in,
    private_state,  # noqa: F401 - an autouse fixture
    reason_of,
    wait_until,
)

INVALID = "freecad.job_result_invalid"
DEADLINE = 5
"""The deadline, in seconds, these tests give ``cad-app/assembly`` through ``providers.timeouts``."""


@pytest.fixture
def make_world(tmp_path: Path) -> Iterator[Callable[..., World]]:
    made: list[World] = []

    def make(**options: Any) -> World:
        folder = tmp_path / f"world-{len(made)}"
        world = host_over(folder, make_stand_in(folder / "freecad"), **options)
        made.append(world)
        return world

    yield make
    for world in made:
        world.host.close()


@pytest.fixture
def world(make_world: Callable[..., World]) -> World:
    return make_world(timeouts={"cad-app/assembly": DEADLINE})


def call(world: World, lease: Any, mode: str, hook: str = "cad-app/drawing", **given: Any) -> Any:
    """Send one call with a fresh ``outDir``; the pending call and its ``outDir``."""
    out_dir = world.out_dir()
    return lease.call(hook, world.params(out_dir, mode=mode, **given)), out_dir


def outcome_of(world: World, lease: Any, mode: str, hook: str = "cad-app/drawing", **given: Any) -> Any:
    pending, _ = call(world, lease, mode, hook, **given)
    return pending.result(WAIT)


def assert_refused(outcome: Any) -> None:
    """The hook failed with ``freecad.job_result_invalid``: UNKNOWN, with the finding in its output."""
    assert outcome.coverage == "unknown"
    assert reason_of(outcome).startswith(f"{INVALID}: ")
    assert outcome.result is not None
    assert outcome.result["output"]["finding"]["code"] == INVALID
    assert outcome.result["output"]["finding"]["subject"] == "cad-app/drawing"


def job_pid(out_dir: Path) -> int:
    """The pid a ``slow`` job noted in its ``outDir``, once it has."""
    note = out_dir / "pid.txt"
    wait_until(note.exists, f"the job of {out_dir} to start")
    return int(note.read_text())


# ---- the ported cases (research R11) and FR-030 ---------------------------------------------------------------------


def test_valid_result_returns_and_reaps_the_group(world: World) -> None:
    """The job writes its result, then lingers with a helper: the call returns, and neither process is left."""
    lease = world.lease()
    outcome = outcome_of(world, lease, "linger")

    assert outcome.coverage == "pass", reason_of(outcome)
    assert outcome.result is not None
    pids = outcome.result["output"]["pids"]
    assert len(pids) == 2
    assert_gone(pids)


def test_provider_answers_after_a_lingering_job_is_reaped(world: World) -> None:
    lease = world.lease()
    lingering = outcome_of(world, lease, "linger")
    assert lingering.coverage == "pass", reason_of(lingering)
    first = lease.identity

    after = outcome_of(world, lease, "ok")

    assert after.coverage == "pass", reason_of(after)
    assert after.result is not None
    assert after.result["output"] == {"mode": "ok"}
    assert lease.identity == first


@pytest.mark.parametrize(
    ("mode", "problem"),
    [
        ("stale", "the result is another run's (an-earlier-run), not this run's"),
        ("invalid", "the result breaks provider/freecad-job"),
        ("partial", "the result isn't complete JSON"),
    ],
)
def test_stale_or_invalid_result_is_refused(world: World, mode: str, problem: str) -> None:
    outcome = outcome_of(world, world.lease(), mode)

    assert_refused(outcome)
    assert problem in reason_of(outcome)


def test_fifo_result_refused(world: World) -> None:
    began = time.monotonic()
    outcome = outcome_of(world, world.lease(), "fifo")

    assert_refused(outcome)
    assert "the result isn't a regular file" in reason_of(outcome)
    assert time.monotonic() - began < 15


def test_oversized_result_refused(world: World) -> None:
    began = time.monotonic()
    outcome = outcome_of(world, world.lease(), "oversized")

    assert_refused(outcome)
    assert "the result is over 16777216 bytes" in reason_of(outcome)
    assert time.monotonic() - began < 15


# ---- siblings, deadlines and cancel (FR-030, FR-031, FR-062) ------------------------------------------------------


def test_reaping_one_job_leaves_a_sibling_running(world: World) -> None:
    """``cad-app/assembly`` passes its 5 s deadline and its job is reaped; the sibling's job, which waits for that,
    still returns its result."""
    lease = world.lease()
    timed_out, timed_out_dir = call(world, lease, "slow", "cad-app/assembly")
    sibling, _ = call(world, lease, "await-gone", pid_file=str(timed_out_dir / "pid.txt"))

    reaped = timed_out.result(WAIT)
    survived = sibling.result(WAIT)

    assert reaped.failure is not None
    assert reaped.failure.diagnostic == "request-cancelled"  # the runner's answer to the host's cancel
    assert survived.coverage == "pass", reason_of(survived)
    assert survived.result is not None
    assert survived.result["output"]["sibling"] == job_pid(timed_out_dir)


def test_cancel_leaves_sibling_running(world: World) -> None:
    lease = world.lease()
    cancelled, cancelled_dir = call(world, lease, "slow")
    sibling, _ = call(world, lease, "await-gone", pid_file=str(cancelled_dir / "pid.txt"))
    pid = job_pid(cancelled_dir)

    cancelled.cancel()
    gone = cancelled.result(WAIT)
    survived = sibling.result(WAIT)

    assert gone.failure is not None
    assert gone.failure.diagnostic == "request-cancelled"
    assert not is_alive(pid)
    assert survived.coverage == "pass", reason_of(survived)
    assert survived.result is not None
    assert survived.result["output"]["sibling"] == pid


class ManualClock:
    """A monotonic clock that moves only when the test moves it, for the host's deadline timers."""

    def __init__(self) -> None:
        self.now = 1000.0
        self.deadlines: Deadlines | None = None

    def __call__(self) -> float:
        return self.now

    def advance(self, seconds: float) -> None:
        assert self.deadlines is not None
        self.now += seconds
        self.deadlines.wake()


def test_cancel_after_admission_wait(
    make_world: Callable[..., World], monkeypatch: pytest.MonkeyPatch
) -> None:
    """Two calls hold both slots; a third waits for admission, then runs a job that never ends. The host cancels
    it at its own 6 s deadline, counted from the call, not from its admission, and the runner answers
    ``request-cancelled`` only once the job's group is gone.

    The host's deadline timers run on a clock the test moves: the third job's start, however slow the machine,
    happens at the admission time the test chose, so the 3 s before the deadline can't run out before the job runs."""
    clock = ManualClock()

    def timers(policy: DeadlinePolicy) -> Deadlines:
        clock.deadlines = Deadlines(policy, clock=clock)
        return clock.deadlines

    monkeypatch.setattr(residency, "Deadlines", timers)
    sent: list[str | None] = []  # the outDir of each hook request the host sends, as it sends it
    send_request = Connection._send_request  # noqa: SLF001 - the host's send path, observed

    def record(connection: Connection, waiter: Any, *rest: Any) -> None:
        sent.append(waiter.out_dir)
        send_request(connection, waiter, *rest)

    monkeypatch.setattr(Connection, "_send_request", record)
    world = make_world(timeouts={"cad-app/assembly": 6})
    lease = world.lease()
    release = world.project / "release"
    started = [world.project / f"held-{number}" for number in range(2)]
    holders = [call(world, lease, "hold", release=str(release), started=str(each))[0] for each in started]
    for each in started:
        wait_until(
            each.exists, f"the job that holds {each.name} to start"
        )  # both slots are taken by running jobs
    waiting, waiting_dir = call(world, lease, "slow", "cad-app/assembly")  # called at 0 s, due at 6 s

    # The call has returned, so a host that sent at once would have sent by now: the third waits, unsent.
    assert str(waiting_dir) not in sent
    clock.advance(3)
    assert str(waiting_dir) not in sent  # still queued at 3 s
    assert not (waiting_dir / "pid.txt").exists()  # it waits for a slot: nothing of it has started
    release.touch()
    pid = job_pid(waiting_dir)  # admitted at 3 s
    assert str(waiting_dir) in sent  # the host sent it once a slot freed (the observation sees the real send)
    assert [holder.result(WAIT).coverage for holder in holders] == ["pass", "pass"]
    clock.advance(2.9)
    with pytest.raises(TimeoutError):  # at 5.9 s the deadline from the call hasn't passed
        waiting.result(0.5)
    clock.advance(0.2)  # 6.1 s: past the deadline from the call; one counted from the admission is due at 9 s
    outcome = waiting.result(WAIT)

    assert outcome.failure is not None
    assert outcome.failure.diagnostic == "request-cancelled"
    assert not is_alive(pid)


# ---- the job's environment and output (FR-067) ------------------------------------------------------------------


def test_job_environment(
    make_world: Callable[..., World], monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """A ``PYTHONPATH``, a ``PYTHONSTARTUP`` or a ``FREECAD_USER_HOME`` of the server's doesn't reach the job, and
    ``PYTHONPATH`` is the selected environment's ``site/``, whatever the server's ``PYTHONDONTWRITEBYTECODE`` is."""
    monkeypatch.setenv("PYTHONPATH", "/fixture/server-pythonpath")
    monkeypatch.setenv("PYTHONSTARTUP", "/fixture/server-startup.py")
    monkeypatch.setenv("FREECAD_USER_HOME", "/fixture/server-freecad-home")
    monkeypatch.setenv("PYTHONDONTWRITEBYTECODE", "")
    world = make_world()

    outcome = outcome_of(world, world.lease(), "environment")

    assert outcome.coverage == "pass", reason_of(outcome)
    assert outcome.result is not None
    output = outcome.result["output"]
    scratch = output["scratch"]
    assert output["env"] == {
        "PYTHONPATH": f"{default_environment(tmp_path)}/site",
        "PYTHONSTARTUP": None,
        "PYTHONDONTWRITEBYTECODE": "1",
        "FREECADCMD": None,
        "FREECAD_USER_HOME": f"{scratch}/user",
        "FREECAD_USER_DATA": f"{scratch}/data",
        "FREECAD_USER_TEMP": f"{scratch}/temp",
        "TMPDIR": f"{scratch}/temp",
        "QT_QPA_PLATFORM": "offscreen",
        "BENCHHAND_FREECAD_JOB_SPEC": f"{scratch}/spec.json",
    }
    assert output["cwd"] == scratch
    assert output["stdin_is_null"] is True


@pytest.mark.parametrize("ending", ["success", "timeout", "cancel"])
def test_noisy_job_stdout_keeps_protocol_valid(world: World, ending: str) -> None:
    """A job that writes about 1 MiB to stdout and to stderr leaves the protocol stream valid: the call ends as it
    should, and the same provider process answers the next request."""
    lease = world.lease()
    if ending == "success":
        outcome = outcome_of(world, lease, "noisy")
        assert outcome.coverage == "pass", reason_of(outcome)
    else:
        hook = "cad-app/assembly" if ending == "timeout" else "cad-app/drawing"
        pending, out_dir = call(world, lease, "noisy", hook, then="slow")
        if ending == "cancel":
            job_pid(out_dir)
            pending.cancel()
        outcome = pending.result(WAIT)
        assert outcome.failure is not None
        assert outcome.failure.diagnostic == "request-cancelled"
    first = lease.identity

    after = outcome_of(world, lease, "ok")

    assert after.coverage == "pass", reason_of(after)
    assert lease.identity == first


# ---- a crashed job (FR-043) and SC-003 ----------------------------------------------------------------------------


def test_a_segfaulting_job_fails_its_hook_and_the_provider_answers_the_next(world: World) -> None:
    lease = world.lease()
    managed = world.host._managed[NAME]  # noqa: SLF001 - the restart rule's count, which no public view reports

    crashed = outcome_of(world, lease, "segfault")
    first = lease.identity
    after = outcome_of(world, lease, "ok")

    assert_refused(crashed)
    assert "the job wrote no result" in reason_of(crashed)
    assert after.coverage == "pass", reason_of(after)
    assert lease.identity == first
    assert managed._crashes == 0  # noqa: SLF001
    assert not managed.unavailable


def test_no_process_of_a_jobs_group_remains_after_three_jobs_in_a_row(world: World) -> None:
    """SC-003: three lingering jobs in a row on one provider process; 5 s after each hook returns, none of its
    group's processes is left, and after the third cleanup the provider answers a further request on the same
    lease. The ported fault cases stay apart."""
    lease = world.lease()
    first = lease.identity
    for _ in range(3):
        outcome = outcome_of(world, lease, "linger")
        assert outcome.coverage == "pass", reason_of(outcome)
        assert outcome.result is not None
        assert_gone(outcome.result["output"]["pids"])

    after = outcome_of(world, lease, "ok")  # the provider answers once the third job is cleaned up

    assert after.coverage == "pass", reason_of(after)
    assert after.result is not None
    assert after.result["output"] == {"mode": "ok"}
    assert lease.identity == first
