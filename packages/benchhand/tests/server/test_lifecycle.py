# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""``benchhand mcp``'s shutdown in process (spec 014, FR-006; research R11; bead bhn-q4i2r; PR #1203 review r1, P2):
the exit deadline's arithmetic on a clock the test controls, and the job port's part in the shutdown, over a real
``SessionJobs`` and ``JobThread`` whose job service is a stand-in that records its close.

The shutdown thread reads its clock each time it looks at the in-flight count and at cleanup, so
:meth:`Clock.looked` is the barrier that it has seen the clock's current instant. No assertion rests on how long
anything takes; each wait is a watchdog, ``WAIT_S``, that only fails a test that hangs. ``test_server_lifecycle.py``
runs the same shutdown with real processes."""

from __future__ import annotations

import contextlib
import os
import signal
import threading
from collections.abc import Callable, Iterator
from pathlib import Path

from benchhand.server.jobs_port import SessionJobs
from benchhand.server.lifecycle import END_SIGNALS, STOP_ALLOWANCE_S, Lifecycle
from benchhand_core.middleware import JobServiceShuttingDown, ProjectBinding, ServerSession
from wait_support import wait_until

WAIT_S = 30.0
T = 1000.0
"""The instant of the first end signal on the test's clock."""
LONG_GRACE_S = 600.0
"""A grace no test waits out."""
GATE_S = 4 * WAIT_S
"""How long a gated open holds at most: past every other wait of its test, so only the test's release ends it."""


class Clock:
    """A monotonic clock that moves only when the test moves it, and counts how often it was read."""

    def __init__(self) -> None:
        self.now = T
        self._reads = 0
        self._changed = threading.Condition()

    def __call__(self) -> float:
        with self._changed:
            self._reads += 1
            self._changed.notify_all()
            return self.now

    def advance(self, seconds: float) -> None:
        with self._changed:
            self.now += seconds

    def looked(self, times: int = 2) -> None:
        """Wait until the clock was read ``times`` more times: the reader has seen the current instant."""
        with self._changed:
            target = self._reads + times
            assert self._changed.wait_for(lambda: self._reads >= target, WAIT_S), "the clock was never read"


class Exit:
    """The process exit a ``Lifecycle`` calls, recorded."""

    def __init__(self) -> None:
        self.statuses: list[int] = []
        self.called = threading.Event()

    def __call__(self, status: int) -> None:
        self.statuses.append(status)
        self.called.set()


class Step:
    """A cleanup step that records the instant it started and holds until released."""

    def __init__(self, clock: Callable[[], float], events: list[str] | None = None) -> None:
        self._clock = clock
        self._events = events if events is not None else []
        self.started_at: float | None = None
        self.started = threading.Event()
        self.release = threading.Event()

    def __call__(self) -> None:
        self._events.append("cleanup")
        self.started_at = self._clock()
        self.started.set()
        assert self.release.wait(WAIT_S), "the test never released the cleanup step"


class Service:
    """The job service's stand-in: it records its close in ``events``."""

    def __init__(self, events: list[str]) -> None:
        self._events = events

    def close(self) -> None:
        self._events.append("service closed")


class Outcome(threading.Thread):
    """``work`` on a thread of its own, with what it answered or raised."""

    def __init__(self, work: Callable[[], object]) -> None:
        super().__init__(daemon=True)
        self._work = work
        self.answer: object = None

    def run(self) -> None:
        try:
            self.answer = self._work()
        except BaseException as error:  # noqa: BLE001 - the test reads it
            self.answer = error


def _started(work: Callable[[], object]) -> Outcome:
    outcome = Outcome(work)
    outcome.start()
    return outcome


@contextlib.contextmanager
def _handlers(lifecycle: Lifecycle) -> Iterator[None]:
    """``lifecycle``'s handlers of the end signals for the block, and the test process's own again after it."""
    previous = {each: signal.getsignal(each) for each in END_SIGNALS}
    lifecycle.install_signal_handlers()
    try:
        yield
    finally:
        for each, handler in previous.items():
            signal.signal(each, handler)


def _session(tmp_path: Path) -> ServerSession:
    return ServerSession(ProjectBinding(tmp_path.resolve(), "option"))


def _signal(lifecycle: Lifecycle, exit_: Exit) -> bool:
    """A SIGTERM to this process, which ``lifecycle``'s handler takes: whether the process exit came, which is
    waited for while the handler is still installed."""
    with _handlers(lifecycle):
        os.kill(os.getpid(), signal.SIGTERM)
        return exit_.called.wait(WAIT_S)


def test_cleanup_starts_at_the_end_of_the_grace_and_a_held_cleanup_keeps_the_exit_until_the_deadline() -> (
    None
):
    """Cleanup starts at ``T`` plus the grace, not before, though a call still runs; the exit deadline is ``T`` plus
    the grace plus spec 004's stop allowance, and a cleanup that holds keeps the exit until then, not after."""
    clock, exit_ = Clock(), Exit()
    step = Step(clock)
    lifecycle = Lifecycle(10, [("job service", step)], exit=exit_, clock=clock)
    lifecycle.start()
    assert lifecycle.admit("flow.guide") is not None

    lifecycle.end_of_input()
    clock.looked()
    assert lifecycle.exit_deadline == T + 10 + STOP_ALLOWANCE_S
    clock.advance(9.5)
    clock.looked()
    assert not step.started.is_set()
    clock.advance(0.5)
    assert step.started.wait(WAIT_S)
    assert step.started_at == T + 10
    clock.advance(STOP_ALLOWANCE_S - 0.5)
    clock.looked()
    assert not exit_.called.is_set()
    clock.advance(1)
    assert exit_.called.wait(WAIT_S)
    step.release.set()

    assert exit_.statuses == [0]
    assert lifecycle.admit("flow.guide") is None


def test_a_call_that_drains_within_the_grace_starts_cleanup_then_and_the_exit_follows_it() -> None:
    clock, exit_ = Clock(), Exit()
    step = Step(clock)
    lifecycle = Lifecycle(10, [("job service", step)], exit=exit_, clock=clock)
    lifecycle.start()
    number = lifecycle.admit("flow.guide")
    assert number is not None

    lifecycle.end_of_input()
    clock.looked()
    assert not step.started.is_set()
    lifecycle.done(number)
    assert step.started.wait(WAIT_S)
    clock.looked()
    assert not exit_.called.is_set()  # cleanup still runs, and the deadline is far off
    step.release.set()
    assert exit_.called.wait(WAIT_S)

    assert (step.started_at, exit_.statuses) == (T, [0])


def test_a_second_signal_moves_the_exit_deadline_to_now() -> None:
    """A call holds the grace and cleanup holds after it; the second signal, a real SIGTERM, exits at its instant."""
    clock, exit_ = Clock(), Exit()
    step = Step(clock)
    lifecycle = Lifecycle(10, [("job service", step)], exit=exit_, clock=clock)
    lifecycle.start()
    assert lifecycle.admit("flow.guide") is not None

    lifecycle.end_of_input()
    clock.looked()
    clock.advance(3)
    assert _signal(lifecycle, exit_)
    assert step.started.wait(WAIT_S)  # the exit may come before cleanup's first step records its start
    step.release.set()

    assert (lifecycle.exit_deadline, step.started_at, exit_.statuses) == (T + 3, T + 3, [0])


def test_a_second_signal_exits_while_the_first_job_operation_still_opens_the_service(tmp_path: Path) -> None:
    """PR #1203 review r1 (P2): the first job operation opens the service, which may wait on the project lock past
    the exit deadline. Stopping intake doesn't wait for it, so the second signal exits with the open still held;
    the operation is then refused as ``shutting-down``, and cleanup closes the service it opened."""
    events: list[str] = []
    opening, gate = threading.Event(), threading.Event()

    def open_service(_root: Path) -> Service:
        opening.set()
        assert gate.wait(GATE_S), "the test never let the service open"
        return Service(events)

    jobs = SessionJobs(_session(tmp_path), open_service)  # type: ignore[arg-type]
    operation = _started(lambda: jobs.run(lambda _service: "ran"))
    assert opening.wait(WAIT_S)
    exit_ = Exit()
    lifecycle = Lifecycle(
        LONG_GRACE_S, [("job service", jobs.close)], stop_intake=jobs.stop_intake, exit=exit_
    )
    lifecycle.start()

    try:
        lifecycle.end_of_input()
        wait_until(
            lambda: lifecycle.admit("probe") is None, WAIT_S, what="intake to stop at the first signal"
        )
        assert _signal(lifecycle, exit_), "the second signal didn't exit while the service still opened"
    finally:
        gate.set()
    operation.join(WAIT_S)

    assert exit_.statuses == [0]
    assert isinstance(operation.answer, JobServiceShuttingDown)
    wait_until(lambda: events == ["service closed"], WAIT_S, what="cleanup to close the service opened late")


def test_at_the_first_signal_a_queued_job_operation_is_refused_and_the_service_stays_open_until_the_call_drains(
    tmp_path: Path,
) -> None:
    """PR #1203 review r1 (P2): a job operation runs, another waits behind it, and a call is in flight. At the first
    signal the waiting one is refused as ``shutting-down``; the running one finishes, and the service stays open
    through the grace until the call drains, when cleanup closes it."""
    events: list[str] = []
    jobs = SessionJobs(_session(tmp_path), lambda _root: Service(events))  # type: ignore[arg-type,return-value]
    assert jobs.run(lambda _service: "opened") == "opened"
    active, release = threading.Event(), threading.Event()

    def running(_service: object) -> str:
        active.set()
        assert release.wait(WAIT_S), "the test never released the running operation"
        return "finished"

    first = _started(lambda: jobs.run(running))
    assert active.wait(WAIT_S)
    queued = _started(lambda: jobs.run(lambda _service: "ran"))
    thread = jobs._thread  # noqa: SLF001 - the job thread, whose queue the test reads
    assert thread is not None
    wait_until(lambda: thread.waiting == 1, WAIT_S, what="the second operation to queue behind the first")
    clock, exit_ = Clock(), Exit()

    def cleanup() -> None:
        events.append("cleanup")
        jobs.close()

    lifecycle = Lifecycle(
        10, [("job service", cleanup)], stop_intake=jobs.stop_intake, exit=exit_, clock=clock
    )
    lifecycle.start()
    number = lifecycle.admit("flow.guide")
    assert number is not None

    lifecycle.end_of_input()
    queued.join(WAIT_S)
    assert isinstance(queued.answer, JobServiceShuttingDown)
    release.set()
    first.join(WAIT_S)
    assert first.answer == "finished"
    clock.looked()
    assert events == []
    events.append("call drained")
    lifecycle.done(number)
    assert exit_.called.wait(WAIT_S)

    assert events == ["call drained", "cleanup", "service closed"]
    assert exit_.statuses == [0]


def test_a_service_whose_open_ends_after_intake_stopped_runs_no_operation_and_close_closes_it(
    tmp_path: Path,
) -> None:
    """The operation that opened the service is refused once intake stopped meanwhile, and ``close`` closes the
    service it opened."""
    events: list[str] = []
    opening, gate = threading.Event(), threading.Event()

    def open_service(_root: Path) -> Service:
        opening.set()
        assert gate.wait(WAIT_S), "the test never let the service open"
        return Service(events)

    jobs = SessionJobs(_session(tmp_path), open_service)  # type: ignore[arg-type]
    ran: list[str] = []
    operation = _started(lambda: jobs.run(lambda _service: ran.append("ran")))
    assert opening.wait(WAIT_S)
    jobs.stop_intake()
    gate.set()
    operation.join(WAIT_S)
    jobs.close()

    assert isinstance(operation.answer, JobServiceShuttingDown)
    assert (ran, events) == ([], ["service closed"])
