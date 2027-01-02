# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""``benchhand mcp``'s shutdown in process (spec 014, FR-006; research R11; bead bhn-q4i2r; PR #1203 review r1, P2):
the exit deadline's arithmetic on a clock the test controls, and the job port's part in the shutdown, over a real
``SessionJobs`` and ``JobThread`` whose job service is a stand-in that records its close. A ``jobs.status`` queued on
the job thread goes through the shipped chain, and a reply still being flushed, and a protocol-error reply still being
written at the end of input, go through ``serve()`` itself (PR #1227 review r1, P1, and its delta review; bead
bhn-3ca0.speckit.implement.8), as do an initialize reply behind a backlog of refusals and a drop whose stderr line
holds (bead bhn-7uz9n; PR #1254 review r1). ``SdkRead`` is the barrier that the SDK's read loop is past a request.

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
from collections.abc import AsyncIterator, Callable, Iterator, Mapping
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
from mcp.shared.message import SessionMessage
from mcp_types import PARSE_ERROR, JSONRPCRequest, RequestId
from wait_support import wait_until

WAIT_S = 30.0
T = 1000.0
"""The instant of the first end signal on the test's clock."""
LONG_GRACE_S = 600.0
"""A grace no test waits out."""
GATE_S = 4 * WAIT_S
"""How long a gated open holds at most: past every other wait of its test, so only the test's release ends it."""
PENDING = 16
"""How many protocol-error refusals wait at most to be written, pinned here rather than read from the transport."""


class Clock:
    """A monotonic clock that moves only when the test moves it, and counts how often it was read."""

    def __init__(self) -> None:
        self.now = T
        self._reads = 0
        self._changed = threading.Condition()
        self.idle: list[bool] = []
        """What the shutdown of ``_clocked`` found each time it looked whether nothing it waits for is left, in order."""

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

    def watch_exits(self, _on_exit: object) -> None:
        """The session's port asks every service it opens to watch its jobs' exits; this one runs none."""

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


def _session(tmp_path: Path) -> ServerSession:
    return ServerSession(ProjectBinding(tmp_path.resolve(), "option"))


def _signal(lifecycle: Lifecycle, exit_: Exit) -> bool:
    """A SIGTERM to this process, which ``lifecycle``'s handler takes: whether the process exit came, which is
    waited for while the handler is still installed."""
    with lifecycle.signal_handlers():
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


def test_leaving_the_signal_handlers_gives_back_the_process_own_handlers_and_wakeup_descriptor() -> None:
    """The handlers last for the block: after it, each end signal's handler and the wakeup descriptor that was set
    before are back, and the thread that reads the descriptor has ended."""
    kept, held = os.pipe()
    os.set_blocking(held, False)
    before = {each: signal.getsignal(each) for each in END_SIGNALS}
    signal.set_wakeup_fd(held)
    try:
        with Lifecycle(LONG_GRACE_S, []).signal_handlers():
            assert {each: signal.getsignal(each) for each in END_SIGNALS} != before
        assert {each: signal.getsignal(each) for each in END_SIGNALS} == before
        assert signal.set_wakeup_fd(-1) == held
        assert not [each for each in threading.enumerate() if each.name.endswith("-signals")]
    finally:
        signal.set_wakeup_fd(-1)
        os.close(kept)
        os.close(held)


def test_a_signal_that_is_no_end_signal_is_no_second_signal() -> None:
    """The wakeup descriptor reports every signal Python handles: a SIGUSR1 in the block changes nothing of a
    shutdown that a call holds. Leaving the block joins the thread that reads the descriptor, so the event a byte
    would have made is queued by then, and the shutdown thread has read the clock again after taking it."""
    clock, exit_ = Clock(), Exit()
    lifecycle = Lifecycle(LONG_GRACE_S, [], exit=exit_, clock=clock)
    lifecycle.start()
    assert lifecycle.admit("flow.guide") is not None
    lifecycle.end_of_input()
    wait_until(lambda: lifecycle.admit("probe") is None, WAIT_S, what="intake to stop at the first signal")
    earlier = signal.signal(signal.SIGUSR1, lambda _signum, _frame: None)
    try:
        with lifecycle.signal_handlers():
            signal.raise_signal(signal.SIGUSR1)
    finally:
        signal.signal(signal.SIGUSR1, earlier)
    clock.looked(4)

    assert not exit_.called.is_set()
    assert lifecycle.exit_deadline == T + LONG_GRACE_S + STOP_ALLOWANCE_S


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


SHIPPED_FLAGS = defined_flags(Path(benchhand.__file__).parent / "flags.json")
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
    """The server's stdout, an ``anyio.AsyncFile`` as ``serve()`` takes it: each line it writes reaches ``lines`` only
    once it is flushed. Once ``hold`` is set, the next line written is ``written`` in ``events``, and its flush holds
    until ``release``, with ``holding`` set, then is ``flushed`` in ``events``."""

    def __init__(self, events: list[str]) -> None:
        self.lines: queue.Queue[dict[str, Any]] = queue.Queue()
        self.hold, self.holding, self.release = threading.Event(), threading.Event(), threading.Event()
        self._events = events
        self._unflushed: list[dict[str, Any]] = []

    async def write(self, text: str) -> None:
        self._unflushed.append(json.loads(text))
        if self.hold.is_set():
            self._events.append("written")

    async def flush(self) -> None:
        if self.hold.is_set():
            self.hold.clear()
            self.holding.set()
            await anyio.to_thread.run_sync(self.release.wait)  # the test or its teardown releases it
            self._events.append("flushed")
        lines, self._unflushed = self._unflushed, []
        for line in lines:
            self.lines.put(line)


class HeldDiagnostics:
    """The server's stderr, the ``diagnostics`` of its transport: once ``hold`` is set, each write holds, with
    ``holding`` set, until ``release``. What reached it is in ``text``."""

    def __init__(self) -> None:
        self.hold, self.holding, self.release = threading.Event(), threading.Event(), threading.Event()
        self.text: list[str] = []

    def write(self, text: str) -> int:
        if self.hold.is_set():
            self.holding.set()
            self.release.wait()  # the test's fixture releases it at teardown
        self.text.append(text)
        return len(text)

    def flush(self) -> None:
        pass


class SdkRead:
    """The read stream ``serve()`` hands the SDK, which records the id of each request the SDK takes from it. The SDK
    relays each message through a hop of its own that holds one, so once it took a request, its read loop is past
    the request before the one ahead of it."""

    def __init__(self, stream: Any) -> None:
        self._stream = stream
        self._took: list[RequestId] = []
        self._changed = threading.Condition()

    @property
    def last_context(self) -> object:
        return getattr(self._stream, "last_context", None)

    async def receive(self) -> object:
        item = await self._stream.receive()
        if isinstance(item, SessionMessage) and isinstance(item.message, JSONRPCRequest):
            with self._changed:
                self._took.append(item.message.id)
                self._changed.notify_all()
        return item

    def __aiter__(self) -> SdkRead:
        return self

    async def __anext__(self) -> object:
        try:
            return await self.receive()
        except anyio.EndOfStream:
            raise StopAsyncIteration from None

    async def aclose(self) -> None:
        await self._stream.aclose()

    async def __aenter__(self) -> SdkRead:
        return self

    async def __aexit__(self, *_exception: object) -> None:
        await self.aclose()

    def took(self, request_id: RequestId) -> None:
        """Wait until the SDK took request ``request_id``."""
        with self._changed:
            assert self._changed.wait_for(lambda: request_id in self._took, WAIT_S), (
                f"the SDK never took request {request_id}"
            )


def _watched(monkeypatch: pytest.MonkeyPatch, diagnostics: HeldDiagnostics) -> list[SdkRead]:
    """Each ``SdkRead`` ``serve()``'s transport hands the SDK, the transport writing its diagnostics to
    ``diagnostics``."""
    made: list[SdkRead] = []
    transport = serve_module.bounded_stdio_server

    @contextlib.asynccontextmanager
    async def watched(bound: int, **keywords: Any) -> AsyncIterator[tuple[SdkRead, Any]]:
        async with transport(bound, **keywords, diagnostics=diagnostics) as (read, write):  # type: ignore[arg-type]
            made.append(SdkRead(read))
            yield made[-1], write

    monkeypatch.setattr(serve_module, "bounded_stdio_server", watched)
    return made


@dataclass
class Served:
    """``serve()`` of an unbound edge on a thread of its own, with the test's clock, exit, stdout and stderr, the
    SDK's read stream, and the client's end of its input."""

    edge: Edge
    stdout: HeldStdout
    exit: Exit
    clock: Clock
    lifecycle: Lifecycle
    stdin: BinaryIO
    thread: Outcome
    cleanup: Cleanup
    diagnostics: HeldDiagnostics
    sdk: SdkRead

    def send(self, message: dict[str, Any]) -> None:
        self.send_line(json.dumps(message).encode())

    def send_line(self, line: bytes) -> None:
        self.stdin.write(line + b"\n")
        self.stdin.flush()

    def reply(self) -> dict[str, Any]:
        return self.stdout.lines.get(timeout=WAIT_S)


class Cleanup:
    """Holds each of ``serve()``'s cleanup steps before it runs, once ``hold`` is set, until ``release``; each step
    that started is named in ``entered``."""

    def __init__(self) -> None:
        self.hold, self.release = threading.Event(), threading.Event()
        self.entered: queue.Queue[str] = queue.Queue()

    def gated(self, name: str, step: Callable[[], None]) -> tuple[str, Callable[[], None]]:
        def held() -> None:
            self.entered.put(name)
            if self.hold.is_set():
                assert self.release.wait(GATE_S), "the test never released the cleanup"
            step()

        return name, held


def _clocked(monkeypatch: pytest.MonkeyPatch, clock: Clock, cleanup: Cleanup) -> list[Lifecycle]:
    """Each ``Lifecycle`` ``serve()`` makes, on ``clock``, with its cleanup steps gated by ``cleanup``."""
    made: list[Lifecycle] = []

    class Clocked(Lifecycle):
        def __init__(
            self, grace_s: float, steps: list[tuple[str, Callable[[], None]]], **keywords: Any
        ) -> None:
            super().__init__(grace_s, [cleanup.gated(*step) for step in steps], **keywords, clock=clock)
            made.append(self)

        def _idle(self) -> bool:
            idle = super()._idle()
            clock.idle.append(idle)
            return idle

    monkeypatch.setattr(serve_module, "Lifecycle", Clocked)
    return made


@contextlib.contextmanager
def _serving(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[Served]:
    """A server in a folder that holds no project, not yet initialized, whose stdout holds on demand."""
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
    clock, exit_, stdout, cleanup = Clock(), Exit(events), HeldStdout(events), Cleanup()
    diagnostics = HeldDiagnostics()
    made = _clocked(monkeypatch, clock, cleanup)
    reads = _watched(monkeypatch, diagnostics)
    in_read, in_write = os.pipe()
    stdin = os.fdopen(in_write, "wb")
    thread = _started(lambda: serve(edge, stdin=os.fdopen(in_read, "rb"), stdout=stdout, exit=exit_))  # type: ignore[arg-type]
    try:
        wait_until(
            lambda: bool(made) and bool(reads), WAIT_S, what="the server to make its lifecycle and transport"
        )
        yield Served(edge, stdout, exit_, clock, made[0], stdin, thread, cleanup, diagnostics, reads[0])
    finally:
        stdout.release.set()
        cleanup.release.set()
        diagnostics.release.set()
        with contextlib.suppress(OSError):
            stdin.close()
        thread.join(WAIT_S)
        edge.close()


def _initialize(request_id: int) -> dict[str, Any]:
    return {
        "jsonrpc": "2.0",
        "id": request_id,
        "method": "initialize",
        "params": {
            "protocolVersion": "2025-06-18",
            "capabilities": {},
            "clientInfo": {"name": "test", "version": "0"},
        },
    }


@pytest.fixture
def fresh(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[Served]:
    """A server no client initialized yet, whose stdout holds on demand."""
    with _serving(tmp_path, monkeypatch) as server:
        yield server


@pytest.fixture
def served(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[Served]:
    """An initialized server in a folder that holds no project, whose stdout holds on demand."""
    with _serving(tmp_path, monkeypatch) as server:
        server.send(_initialize(0))
        assert server.reply()["id"] == 0
        server.send({"jsonrpc": "2.0", "method": "notifications/initialized"})
        yield server


def _held_reply(server: Served) -> None:
    """Call ``flow.guide``, whose body answers at once, and wait until its reply is written and its flush holds."""
    server.stdout.hold.set()
    server.send(
        {"jsonrpc": "2.0", "id": 1, "method": "tools/call", "params": {"name": "flow.guide", "arguments": {}}}
    )
    assert server.stdout.holding.wait(WAIT_S), "the reply was never written"


def test_a_call_whose_reply_is_still_being_flushed_holds_the_shutdown_and_the_exit_follows_the_flush(
    served: Served,
) -> None:
    """PR #1227 review r1 (P1), delta review (P0): the body answered, and its reply was written but its flush
    holds: the call still counts in flight. The client's input ends, and the shutdown waits on that call through
    its grace, with no cleanup and no exit; once the flush ends the reply is on the wire, and the exit comes after
    it."""
    _held_reply(served)
    assert served.lifecycle.in_flight == ("flow.guide",)

    served.stdin.close()
    served.clock.looked()
    early = (served.exit.called.is_set(), served.cleanup.entered.qsize())
    served.stdout.release.set()
    reply = served.reply()
    assert served.exit.called.wait(WAIT_S)

    assert early == (False, 0)
    assert (reply["id"], reply["result"]["structuredContent"]["status"]) == (1, "ok")
    assert served.exit.events == ["written", "flushed", "exit"]
    assert served.exit.statuses == [0]


def test_a_lone_tools_list_whose_reply_is_still_being_flushed_holds_the_shutdown_and_the_exit_follows_the_flush(
    served: Served,
) -> None:
    """Bead bhn-zajv8, PR review r1 (P0): the shutdown waits for every request read, not only for calls. A
    ``tools/list`` is answered and its flush holds; the client's input ends. The first look of the shutdown finds
    that reply still due, and it neither cleans up nor exits until the flush ends; then the exit follows the reply."""
    served.stdout.hold.set()
    served.send({"jsonrpc": "2.0", "id": 1, "method": "tools/list", "params": {}})
    assert served.stdout.holding.wait(WAIT_S), "the reply was never written"

    served.stdin.close()
    served.clock.looked()  # the second read comes from inside the grace's wait, after its first look
    early = (served.exit.called.is_set(), served.cleanup.entered.qsize(), served.clock.idle[0])
    served.stdout.release.set()
    reply = served.reply()
    assert served.exit.called.wait(WAIT_S)

    assert early == (False, 0, False)
    assert reply["id"] == 1
    assert [tool["name"] for tool in reply["result"]["tools"]] == [
        tool.name for tool in serve_module.listed_tools(served.edge)
    ]
    assert served.stdout.lines.empty()  # one reply, the one the flush held
    assert served.exit.events == ["written", "flushed", "exit"]
    assert served.exit.statuses == [0]


def test_at_the_exit_deadline_a_held_flush_and_a_held_cleanup_dont_hold_the_exit(served: Served) -> None:
    """Delta review (P0): the reply's flush holds past the grace, and so does cleanup, which starts at ``T`` plus
    the grace. Just before the exit deadline, ``T`` plus the grace plus the stop allowance, there is no exit; at
    the deadline the exit comes with the flush and cleanup both still held."""
    grace = served.edge.limits.values[SHUTDOWN_GRACE].value
    served.cleanup.hold.set()
    _held_reply(served)

    served.stdin.close()
    served.clock.looked()
    served.clock.advance(grace)
    first_step = served.cleanup.entered.get(timeout=WAIT_S)
    served.clock.advance(STOP_ALLOWANCE_S - 0.5)
    served.clock.looked()
    exited_early = served.exit.called.is_set()
    served.clock.advance(0.5)
    assert served.exit.called.wait(WAIT_S)

    assert first_step in ("job service", "provider")
    assert not exited_early
    assert served.lifecycle.exit_deadline == T + grace + STOP_ALLOWANCE_S
    assert not served.stdout.release.is_set()
    assert not served.cleanup.release.is_set()
    assert served.exit.events == ["written", "exit"]
    assert served.exit.statuses == [0]


def test_a_protocol_error_whose_write_holds_doesnt_keep_the_end_of_input_from_starting_shutdown(
    served: Served,
) -> None:
    """Delta review (P0): a line that isn't JSON gets ``-32700``, and that reply's write holds; the client then
    closes its input. The reader handed the refusal off and read on, so it reads the end of input and shutdown
    starts, its exit deadline fixed, while the refusal still holds; once released, the refusal reaches the client."""
    served.stdout.hold.set()
    served.send_line(b"not json")
    assert served.stdout.holding.wait(WAIT_S), "the refusal was never written"

    served.stdin.close()
    wait_until(
        lambda: served.lifecycle.exit_deadline is not None, WAIT_S, what="the end of input to start shutdown"
    )
    unanswered_at_the_start = served.stdout.lines.empty()
    served.stdout.release.set()
    refusal = served.reply()

    assert unanswered_at_the_start
    assert (
        served.lifecycle.exit_deadline
        == T + served.edge.limits.values[SHUTDOWN_GRACE].value + STOP_ALLOWANCE_S
    )
    assert (refusal.get("id"), refusal["error"]["code"]) == (None, PARSE_ERROR)


def test_refusals_past_the_pending_bound_are_dropped_and_the_end_of_input_still_starts_shutdown(
    served: Served,
) -> None:
    """Delta review (P0): the first refusal's write holds, and the client sends ``PENDING`` plus one more lines that
    aren't JSON, then closes its input. The reader keeps ``PENDING`` of them waiting, drops the last, and reads on to
    the end of input, so shutdown starts while the first still holds. Once released, the client gets the first
    refusal and the ones kept, and no other."""
    served.stdout.hold.set()
    served.send_line(b"not json")
    assert served.stdout.holding.wait(WAIT_S), "the refusal was never written"
    for _ in range(PENDING + 1):
        served.send_line(b"not json")

    served.stdin.close()
    wait_until(
        lambda: served.lifecycle.exit_deadline is not None, WAIT_S, what="the end of input to start shutdown"
    )
    served.stdout.release.set()
    served.thread.join(WAIT_S)

    assert not served.thread.is_alive()
    assert [(each.get("id"), each["error"]["code"]) for each in _written(served)] == [(None, PARSE_ERROR)] * (
        PENDING + 1
    )


# ---- an initialize whose reply can't be written (bead bhn-7uz9n) ----------------------------------------------------


def _written(server: Served) -> list[dict[str, Any]]:
    """Every line on the server's stdout so far."""
    lines: list[dict[str, Any]] = []
    while not server.stdout.lines.empty():
        lines.append(server.stdout.lines.get_nowait())
    return lines


def _pings(server: Served, *request_ids: int) -> None:
    """Ping once with each id, and wait until the SDK took the last: its read loop is past every request ahead of
    the last ping, the SDK's relay hop holding that one."""
    for request_id in request_ids:
        server.send({"jsonrpc": "2.0", "id": request_id, "method": "ping"})
    server.sdk.took(request_ids[-1])


def _backlog(server: Served, refusals: int) -> None:
    """The first refusal's write holds, as when nobody reads stdout, and ``refusals`` more lines that aren't JSON
    follow it."""
    server.stdout.hold.set()
    server.send_line(b"not json")
    assert server.stdout.holding.wait(WAIT_S), "the refusal was never written"
    for _ in range(refusals):
        server.send_line(b"not json")


def test_an_initialize_whose_reply_waits_behind_a_held_write_doesnt_keep_the_end_of_input_from_starting_shutdown(
    fresh: Served,
) -> None:
    """Bead bhn-7uz9n: a fresh client pings, and the ping's reply holds, as when nobody reads stdout. It then sends
    ``initialize``, which the SDK answers in its read loop, ``notifications/initialized`` and a cancel of no request,
    and closes its input. The initialize reply is handed off, never waited for in the read loop, so the reader reads
    the end of input and shutdown starts while the ping's reply still holds; once released, both replies reach the
    client."""
    fresh.stdout.hold.set()
    fresh.send({"jsonrpc": "2.0", "id": 1, "method": "ping"})
    assert fresh.stdout.holding.wait(WAIT_S), "the ping's reply was never written"
    fresh.send(_initialize(2))
    fresh.send({"jsonrpc": "2.0", "method": "notifications/initialized"})
    fresh.send({"jsonrpc": "2.0", "method": "notifications/cancelled", "params": {"requestId": 99}})

    fresh.stdin.close()
    wait_until(
        lambda: fresh.lifecycle.exit_deadline is not None, WAIT_S, what="the end of input to start shutdown"
    )
    unanswered_at_the_start = fresh.stdout.lines.empty()
    fresh.stdout.release.set()
    replies = sorted((fresh.reply() for _ in range(2)), key=lambda reply: reply["id"])
    assert fresh.exit.called.wait(WAIT_S)
    fresh.thread.join(WAIT_S)

    assert unanswered_at_the_start
    assert [(reply["id"], "error" in reply) for reply in replies] == [(1, False), (2, False)]
    assert replies[1]["result"]["protocolVersion"] == "2025-06-18"
    assert not fresh.thread.is_alive()
    assert fresh.exit.statuses == [0]


def test_the_first_initialize_reply_waits_in_a_slot_no_refusal_takes(fresh: Served) -> None:
    """PR #1254 review r1 (P1): on a fresh connection the first refusal's write holds and ``PENDING`` more wait, a
    full backlog. The client's first ``initialize`` follows, and two pings, which the SDK takes only once its read
    loop is past ``initialize``. With its input still open, as a client waiting for its handshake keeps it, the
    write is released: the client gets its ``InitializeResult``, never dropped behind the refusals."""
    _backlog(fresh, PENDING)
    fresh.send(_initialize(1))
    _pings(fresh, 2, 3)

    fresh.stdout.release.set()
    reply = fresh.reply()
    while reply.get("id") != 1:
        reply = fresh.reply()

    assert ("error" in reply, reply["result"]["protocolVersion"]) == (False, "2025-06-18")


def test_an_initialize_reply_past_its_own_bound_is_dropped_and_the_end_of_input_still_starts_shutdown(
    served: Served,
) -> None:
    """Bead bhn-7uz9n, PR #1254 review r1 (P2): the first refusal's write holds and ``PENDING`` more wait; the client
    sends ``initialize`` twice and two pings, which the SDK takes once its read loop is past both. The first reply
    waits in the slot of its own; the second, past that bound, is dropped rather than waited for. The client closes
    its input and shutdown starts; once released, the client gets the refusals kept and the first initialize reply,
    and not the second. The pings are only the barrier: the end of input cancels what the SDK still runs."""
    _backlog(served, PENDING)
    served.send(_initialize(5))
    served.send(_initialize(6))
    _pings(served, 7, 8)

    served.stdin.close()
    wait_until(
        lambda: served.lifecycle.exit_deadline is not None, WAIT_S, what="the end of input to start shutdown"
    )
    served.stdout.release.set()
    assert served.exit.called.wait(WAIT_S)
    served.thread.join(WAIT_S)
    written = _written(served)

    assert not served.thread.is_alive()
    assert [each["id"] for each in written if each.get("id") in (5, 6)] == [5]
    assert [each["error"]["code"] for each in written if each.get("id") is None] == [PARSE_ERROR] * (
        PENDING + 1
    )
    assert served.exit.statuses == [0]


def test_a_drop_whose_stderr_line_holds_doesnt_keep_the_end_of_input_from_starting_shutdown(
    fresh: Served,
) -> None:
    """PR #1254 review r1 (P1): on a fresh connection the first refusal's write holds and ``PENDING`` more wait, and
    stderr holds too, as when nobody reads it. One more refusal is dropped, whose stderr line holds; the client's
    ``initialize`` and two pings follow, and it closes its input. The SDK reads past ``initialize`` and the reader
    reads the end of input, so shutdown starts with both writes still held."""
    fresh.diagnostics.hold.set()
    _backlog(fresh, PENDING + 1)
    assert fresh.diagnostics.holding.wait(WAIT_S), "the drop was never said on stderr"
    fresh.send(_initialize(1))
    _pings(fresh, 2, 3)

    fresh.stdin.close()
    wait_until(
        lambda: fresh.lifecycle.exit_deadline is not None, WAIT_S, what="the end of input to start shutdown"
    )

    assert (fresh.stdout.lines.empty(), fresh.diagnostics.text) == (True, [])


def test_an_over_bound_line_whose_stderr_line_holds_doesnt_keep_the_end_of_input_from_starting_shutdown(
    served: Served,
) -> None:
    """Bead bhn-4yq0z: stderr holds, as when nobody reads it, and the client sends a line over
    ``server.max_request_bytes`` whose id the reader can't see, then closes its input. The stderr line that says so
    holds, never on the reader's way, so the reader reads the end of input and shutdown starts while it holds; once
    released, it reaches stderr."""
    bound = served.edge.limits.values["server.max_request_bytes"].value
    served.diagnostics.hold.set()
    served.send_line(b'{"jsonrpc":"2.0","method":"x","params":"' + b"x" * bound + b'"}')
    assert served.diagnostics.holding.wait(WAIT_S), "the refusal was never said on stderr"

    served.stdin.close()
    wait_until(
        lambda: served.lifecycle.exit_deadline is not None, WAIT_S, what="the end of input to start shutdown"
    )
    held_at_the_start = served.diagnostics.text == []
    served.diagnostics.release.set()
    assert served.exit.called.wait(WAIT_S)
    served.thread.join(WAIT_S)
    wait_until(
        lambda: "".join(served.diagnostics.text).endswith("\n"), WAIT_S, what="the stderr line once released"
    )

    assert held_at_the_start
    assert "".join(served.diagnostics.text) == (
        f"benchhand: refused a request over server.max_request_bytes ({bound} bytes)\n"
    )
    assert (served.thread.is_alive(), served.exit.statuses) == (False, [0])
