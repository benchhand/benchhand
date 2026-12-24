# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""``benchhand mcp``'s shutdown in process (spec 014, FR-006; research R11; bead bhn-q4i2r; PR #1203 review r1, P2):
the exit deadline's arithmetic on a clock the test controls, and the job port's part in the shutdown, over a real
``SessionJobs`` and ``JobThread`` whose job service is a stand-in that records its close. A ``jobs.status`` queued on
the job thread goes through the shipped chain, and a reply still being written goes through ``serve()`` itself (PR
#1227 review r1, P1; bead bhn-3ca0.speckit.implement.8).

The shutdown thread reads its clock each time it looks at the in-flight count and at cleanup, so
:meth:`Clock.looked` is the barrier that it has seen the clock's current instant. No assertion rests on how long
anything takes; each wait is a watchdog, ``WAIT_S``, that only fails a test that hangs. ``test_server_lifecycle.py``
runs the same shutdown with real processes."""

from __future__ import annotations

import contextlib
import json
import os
import queue
import signal
import threading
from collections.abc import Callable, Iterator, Mapping
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, BinaryIO

import anyio
import anyio.to_thread
import benchhand
import benchhand.server.serve as serve_module
import benchhand_core
import pytest
from benchhand.cli.edge import Edge, Host, build_edge
from benchhand.flags import file_provider
from benchhand.server.jobs_port import SessionJobs
from benchhand.server.lifecycle import END_SIGNALS, STOP_ALLOWANCE_S, Lifecycle
from benchhand.server.serve import SHUTDOWN_GRACE, serve
from benchhand_contracts import Finding
from benchhand_contracts.models.config.benchhand_schema import BenchhandConfig
from benchhand_core.config.limits import ResolvedLimits, resolve_limits
from benchhand_core.config.load import ConfigRead
from benchhand_core.middleware import (
    CallContext,
    CallState,
    JobServicePort,
    JobServiceShuttingDown,
    ProjectBinding,
    ProjectSession,
    ServerSession,
    Surface,
    build_chain,
)
from benchhand_core.middleware.descriptors import defined_flags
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
    """The process exit a ``Lifecycle`` calls, recorded, and ``exit`` in ``events``."""

    def __init__(self, events: list[str] | None = None) -> None:
        self.statuses: list[int] = []
        self.events = events if events is not None else []
        self.called = threading.Event()

    def __call__(self, status: int) -> None:
        self.statuses.append(status)
        self.events.append("exit")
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
    """The job service's stand-in: it records its close, and each status it is asked for, in ``events``."""

    def __init__(self, events: list[str]) -> None:
        self._events = events

    def close(self) -> None:
        self._events.append("service closed")

    def status_answer(self, job_id: str) -> object:
        self._events.append(f"status of {job_id}")
        raise AssertionError("the test's job service answers no status")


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


@dataclass(frozen=True)
class Inputs:
    """A run's inputs as the wiring's body factories see them: a bound session, its job port and no configuration."""

    session: ProjectSession
    jobs: JobServicePort
    project_root: Path | None = None
    config_files: tuple[ConfigRead, ...] = ()
    yaml_max_bytes: int | None = None
    home: Path | None = None
    config_findings: tuple[Finding, ...] = ()
    environ: Mapping[str, str] = field(default_factory=dict)

    @property
    def limits(self) -> ResolvedLimits:
        return resolve_limits(())

    def config(self) -> BenchhandConfig:
        return BenchhandConfig()

    def report_config(self, call: CallState) -> None:
        return None


SHIPPED_FLAGS = defined_flags(Path(benchhand.__file__).parent / "flags.yaml")
JOB_ID = "job-0123456789abcdef"


def _status_through_the_chain(root: Path, session: ServerSession, jobs: SessionJobs) -> Callable[[], object]:
    """A ``jobs.status`` call of ``JOB_ID`` through the shipped registry, wiring and chain on ``mcp``, over ``jobs``:
    its envelope as wire JSON."""
    _registry, chain = build_chain(Inputs(session, jobs, root), defined_flags=SHIPPED_FLAGS, enabled_flags=())
    context = CallContext(
        project_root=root, session_id="s", call_id="c-1", benchhand_version="0.0.0", surface=Surface.mcp
    )
    arguments = json.dumps({"job_id": JOB_ID}).encode()
    return lambda: chain.call("jobs.status", arguments, context).model_dump(mode="json", exclude_none=True)


def test_at_the_first_signal_a_jobs_status_queued_on_the_job_thread_is_refused_and_never_runs(
    tmp_path: Path,
) -> None:
    """PR #1203 review r1 (P2), PR #1227 review r1 (P1): a job operation runs on the job thread, and a ``jobs.status``
    call, sent through the shipped chain to the real port, waits in the job thread's queue behind it; a call is in
    flight. At the first signal the status is ``refused`` with ``jobs.shutting_down`` and the same call as its next
    action, and the stand-in service never answers a status, while the running operation still holds the thread.
    That one then finishes, and the service stays open through the grace until the call drains, when cleanup closes
    it. The exit deadline is ``T`` plus the grace plus the stop allowance, on the test's clock."""
    events: list[str] = []
    session = _session(tmp_path)
    jobs = SessionJobs(session, lambda _root: Service(events))  # type: ignore[arg-type,return-value]
    assert jobs.run(lambda _service: "opened") == "opened"
    active, release = threading.Event(), threading.Event()

    def running(_service: object) -> str:
        active.set()
        assert release.wait(WAIT_S), "the test never released the running operation"
        return "finished"

    first = _started(lambda: jobs.run(running))
    assert active.wait(WAIT_S)
    queued = _started(_status_through_the_chain(tmp_path, session, jobs))
    thread = jobs._thread  # noqa: SLF001 - the job thread, whose queue the test reads
    assert thread is not None
    wait_until(lambda: thread.waiting == 1, WAIT_S, what="the status to queue behind the running operation")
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
    answer: Any = queued.answer
    refused = (
        answer["status"],
        [finding["code"] for finding in answer["findings"]],
        [(each["tool"], each["arguments"], each["needs_user"]) for each in answer["next_actions"]],
    )
    still_running = first.is_alive()
    release.set()
    first.join(WAIT_S)
    clock.looked()
    deadline, before_the_drain = lifecycle.exit_deadline, list(events)
    events.append("call drained")
    lifecycle.done(number)
    assert exit_.called.wait(WAIT_S)

    assert refused == ("refused", ["jobs.shutting_down"], [("jobs.status", {"job_id": JOB_ID}, True)])
    assert still_running
    assert first.answer == "finished"
    assert deadline == T + 10 + STOP_ALLOWANCE_S
    assert before_the_drain == []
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


# ---- a reply still being written at the first signal (PR #1227 review r1, P1) --------------------------------------


class HeldStdout:
    """The server's stdout, an ``anyio.AsyncFile`` as ``serve()`` takes it: each line it writes goes to ``lines``, and
    ``written`` in ``events``. Once ``hold`` is set, the next write holds until ``release``, with ``holding`` set."""

    def __init__(self, events: list[str]) -> None:
        self.lines: queue.Queue[dict[str, Any]] = queue.Queue()
        self.hold, self.holding, self.release = threading.Event(), threading.Event(), threading.Event()
        self._events = events

    async def write(self, text: str) -> None:
        if self.hold.is_set():
            self.hold.clear()
            self.holding.set()
            await anyio.to_thread.run_sync(self.release.wait, GATE_S)
            self._events.append("written")
        self.lines.put(json.loads(text))

    async def flush(self) -> None:
        return None


@dataclass
class Served:
    """``serve()`` of an unbound edge on a thread of its own, with the test's clock, exit and stdout, and the client's
    end of its input."""

    edge: Edge
    stdout: HeldStdout
    exit: Exit
    clock: Clock
    lifecycle: Lifecycle
    stdin: BinaryIO
    thread: Outcome

    def send(self, message: dict[str, Any]) -> None:
        self.stdin.write(json.dumps(message).encode() + b"\n")
        self.stdin.flush()

    def reply(self) -> dict[str, Any]:
        return self.stdout.lines.get(timeout=WAIT_S)


def _clocked(monkeypatch: pytest.MonkeyPatch, clock: Clock) -> list[Lifecycle]:
    """Each ``Lifecycle`` ``serve()`` makes, on ``clock``."""
    made: list[Lifecycle] = []

    class Clocked(Lifecycle):
        def __init__(self, *arguments: Any, **keywords: Any) -> None:
            super().__init__(*arguments, **keywords, clock=clock)
            made.append(self)

    monkeypatch.setattr(serve_module, "Lifecycle", Clocked)
    return made


@pytest.fixture
def served(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[Served]:
    """An initialized server in a folder that holds no project, whose stdout holds on demand."""
    work, user = tmp_path / "work", tmp_path / "user-config"
    work.mkdir()
    user.mkdir()
    host = Host(
        cwd=work,
        user_config_dir=user,
        home=tmp_path,
        package_dir=Path(benchhand_core.__file__).parent,
        flag_provider=file_provider,
        environ={"BENCHHAND_STATE_DIR": str(tmp_path / "state"), "PATH": os.environ.get("PATH", "")},
    )
    edge = build_edge(None, host, server=True)
    events: list[str] = []
    clock, exit_, stdout = Clock(), Exit(events), HeldStdout(events)
    made = _clocked(monkeypatch, clock)
    in_read, in_write = os.pipe()
    stdin = os.fdopen(in_write, "wb")
    thread = _started(lambda: serve(edge, stdin=os.fdopen(in_read, "rb"), stdout=stdout, exit=exit_))  # type: ignore[arg-type]
    try:
        wait_until(lambda: bool(made), WAIT_S, what="the server to make its lifecycle")
        server = Served(edge, stdout, exit_, clock, made[0], stdin, thread)
        server.send(
            {
                "jsonrpc": "2.0",
                "id": 0,
                "method": "initialize",
                "params": {
                    "protocolVersion": "2025-06-18",
                    "capabilities": {},
                    "clientInfo": {"name": "test", "version": "0"},
                },
            }
        )
        assert server.reply()["id"] == 0
        server.send({"jsonrpc": "2.0", "method": "notifications/initialized"})
        yield server
    finally:
        stdout.release.set()
        with contextlib.suppress(OSError):
            stdin.close()
        thread.join(WAIT_S)
        edge.close()


def _held_reply(server: Served) -> None:
    """Call ``flow.guide``, whose body answers at once, and wait until its reply's write holds."""
    server.stdout.hold.set()
    server.send(
        {"jsonrpc": "2.0", "id": 1, "method": "tools/call", "params": {"name": "flow.guide", "arguments": {}}}
    )
    assert server.stdout.holding.wait(WAIT_S), "the reply was never written"


def test_a_call_whose_reply_is_still_being_written_holds_the_shutdown_and_the_exit_follows_the_reply(
    served: Served,
) -> None:
    """The body answered, and its reply's write holds: the call still counts in flight. The client's input ends,
    and the shutdown waits on that call through its grace, with no cleanup and no exit; once the write ends the
    reply is on the wire, and the exit comes after it."""
    _held_reply(served)
    in_flight = served.lifecycle.in_flight

    served.stdin.close()
    served.clock.looked()
    exited_early = served.exit.called.is_set()
    served.stdout.release.set()
    reply = served.reply()
    assert served.exit.called.wait(WAIT_S)

    assert in_flight == ("flow.guide",)
    assert not exited_early
    assert (reply["id"], reply["result"]["structuredContent"]["status"]) == (1, "ok")
    assert served.exit.events == ["written", "exit"]
    assert served.exit.statuses == [0]


def test_a_reply_still_being_written_at_the_exit_deadline_doesnt_hold_the_exit(served: Served) -> None:
    """The reply's write holds past the grace: cleanup starts at ``T`` plus the grace, and the exit comes while the
    write still holds, by the exit deadline."""
    grace = served.edge.limits.values[SHUTDOWN_GRACE].value
    _held_reply(served)

    served.stdin.close()
    served.clock.looked()
    served.clock.advance(grace)
    assert served.exit.called.wait(WAIT_S)

    assert served.lifecycle.exit_deadline == T + grace + STOP_ALLOWANCE_S
    assert not served.stdout.release.is_set()
    assert served.exit.events == ["exit"]
    assert served.exit.statuses == [0]
