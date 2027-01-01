# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The synthetic provider session and the helpers the host's connection tests share (spec 010)."""

from __future__ import annotations

import hashlib
import json
import subprocess
import sys
import threading
from collections.abc import Callable
from concurrent.futures import Future
from concurrent.futures import TimeoutError as FutureTimeout
from pathlib import Path
from typing import Any

import benchhand_core.providers.connection as connection_module
import benchhand_core.providers.deadlines as deadlines_module
import pytest
from benchhand_contracts.provider_manifest import ProviderManifest
from benchhand_core.providers import (
    Connection,
    DeadlinePolicy,
    Deadlines,
    HookOutcome,
    HookRequest,
    ProviderFailure,
    ProviderProcess,
    call_hook,
)
from job_support import STARTUP_SECONDS, running, wait_until
from repo_support import CHECKOUT, PACKAGES

SYNTHETIC = PACKAGES / "benchhand-core" / "tests" / "fixtures" / "synthetic_provider.py"


PROTOCOL_DOC = CHECKOUT / "docs" / "contract" / "provider-protocol.md"


PROTOCOL_SCHEMA = "https://benchhand.dev/contracts/provider/protocol.schema.json"


UNSAFE = 2**53  # one past the largest integer a message may carry


BUILD = ("kernel", "build")


EXPORT = ("kernel", "export")


KILLED_SECONDS = 15.0  # for a killed group to be gone


def manifest(
    *hooks: tuple[str, str],
    needs: dict[str, bool] | None = None,
    protocol: tuple[int, int] = (1, 1),
    timeouts: dict[str, int] | None = None,
) -> ProviderManifest:
    declared = hooks or (BUILD,)
    return ProviderManifest.model_validate(
        {
            "name": "synthetic",
            "version": "1.0.0",
            "protocol": {"min": protocol[0], "max": protocol[1]},
            "kinds": sorted({kind for kind, _ in declared}),
            "hooks": [{"kind": kind, "id": hook_id} for kind, hook_id in declared],
            "command": ["python", "synthetic_provider.py"],
            "environment": {"kind": "system"},
            "needs": needs or {"freecad": False, "chromium": False, "network": False},
            **({"timeouts": timeouts} if timeouts else {}),
        }
    )


class Session:
    """A synthetic provider, its process and its connection."""

    def __init__(
        self, tmp_path: Path, config: dict[str, Any], declared: ProviderManifest, **options: Any
    ) -> None:
        stderr_sizes = options.pop("stderr_sizes", None)
        self.log = tmp_path / "received.log"
        self.child = tmp_path / "child.pid"
        config = {"log": str(self.log), **config}
        with_child = config.pop("with_child", False)
        if with_child:
            config["child"] = str(self.child)
        self.process = ProviderProcess(
            [sys.executable, str(SYNTHETIC), json.dumps(config)],
            project_root=tmp_path,
            stderr_sizes=stderr_sizes,
        )
        if (
            with_child
        ):  # before a timer of the connection runs: the child is up however slowly the provider starts
            try:
                self.child_pid()
            except BaseException:
                self.process.kill()
                raise
        timers = {name: value for name, value in CONNECTION_TIMERS.items() if value is not None}
        self.connection = Connection(self.process, declared, project_root=tmp_path, **{**timers, **options})

    def bodies(self) -> list[dict[str, Any]]:
        """The bodies the provider logged. The provider may be writing a line while this reads, so a last line
        with no newline yet isn't read."""
        if not self.log.exists():
            return []
        lines = self.log.read_bytes().split(b"\n")
        return [json.loads(line) for line in lines[:-1] if line]

    def methods(self) -> list[str]:
        return [body["method"] for body in self.bodies() if "method" in body]

    def wait_for_methods(self, count: int) -> list[str]:
        """The methods received once there are `count` of them: the provider logs a body after it is sent."""
        assert wait_until(lambda: len(self.methods()) >= count), f"the provider received {self.methods()}"
        return self.methods()

    def child_pid(self) -> int:
        assert wait_until(self.child.exists, STARTUP_SECONDS), "the provider started no child"
        return int(self.child.read_text())


def build_request(**input_fields: Any) -> HookRequest:
    return HookRequest(
        "kernel", "build", {"projectRoot": "/project", "outDir": "/project/out", "input": input_fields}
    )


def assert_group_killed(each: Session) -> None:
    """The provider and the child it started are gone: the group was killed, not asked to stop."""
    pid = each.child_pid()
    assert wait_until(lambda: not running(pid), KILLED_SECONDS), "the provider's child outlived the violation"
    assert each.process.wait(KILLED_SECONDS) != 0


def assert_ended_with(each: Session, schema_path: str | None = None) -> ProviderFailure:
    """The connection ended with a protocol violation: the group is gone and a later call gets the failure."""
    assert_group_killed(each)
    with pytest.raises(ProviderFailure) as raised:
        each.connection.call(build_request())
    assert raised.value.code == "infra.provider.protocol_violation"
    if schema_path is not None:
        assert raised.value.schema_path == f"{PROTOCOL_SCHEMA}#/$defs/{schema_path}"
    return raised.value


CI_RUNNER_FACTOR = 6


WAIT_SECONDS = 10.0


def request_in(number: int, hold: str | None = None, **input_fields: Any) -> HookRequest:
    """A kernel/build request with an outDir of its own; with `hold`, the provider answers it once the file of
    that name is in its release folder."""
    given = {**input_fields, **({"hold": hold} if hold else {})}
    return HookRequest(
        "kernel", "build", {"projectRoot": "/project", "outDir": f"/project/out/{number}", "input": given}
    )


class Release:
    """The folder a synthetic provider watches for the names of the held requests it may answer."""

    def __init__(self, folder: Path) -> None:
        self.folder = folder
        folder.mkdir()

    def config(self, **more: Any) -> dict[str, Any]:
        return {"release": str(self.folder), **more}

    def release(self, *names: str) -> None:
        for name in names:
            (self.folder / name).touch()


def hook_ids(each: Session) -> list[int]:
    """The ids of the hook requests in the order the provider read them, which is the order of the wire."""
    return [body["id"] for body in each.bodies() if body.get("method") == "kernel/build"]


def hook_out_dirs(each: Session) -> list[str]:
    return [body["params"]["outDir"] for body in each.bodies() if body.get("method") == "kernel/build"]


def limits(in_flight: int) -> dict[str, Any]:
    return {"reply": {"limits": {"maxMessageBytes": 1048576, "maxInFlight": in_flight}}}


# ---- close, ids and completion under concurrency


class WireLog:
    """Every frame whose first bytes reached the host's side of the pipe, in order. `on_frame` runs just before
    each write, on the writing thread, which holds the write lock; a request refused after it isn't logged."""

    def __init__(self, monkeypatch: pytest.MonkeyPatch) -> None:
        self.frames: list[bytes] = []
        self.on_frame: Callable[[bytes], None] = lambda frame: None
        write_all = connection_module._write_all

        def traced(stream: Any, data: bytes, start: Callable[[memoryview], memoryview] | None = None) -> None:
            frame = bytes(data)
            self.on_frame(frame)
            if start is None:  # a notification or an answer: nothing gates it
                self.frames.append(frame)
                write_all(stream, data)
                return

            def logged(view: memoryview) -> memoryview:
                rest = start(view)
                self.frames.append(frame)
                return rest

            write_all(stream, data, logged)

        monkeypatch.setattr(connection_module, "_write_all", traced)

    def methods(self) -> list[str | None]:
        return [json.loads(frame.split(b"\r\n\r\n", 1)[1]).get("method") for frame in list(self.frames)]


def when_frame_has(marker: bytes, event: threading.Event) -> Callable[[bytes], None]:
    return lambda frame: event.set() if marker in frame else None


support_module = sys.modules[__name__]

CONNECTION_TIMERS: dict[str, float | int | None] = {"shutdown_seconds": None, "queue_length": None}
"""What the next sessions give their connection in place of the deadline policy's shutdown timer and queue length,
for a test that needs a short timer or a short queue (the policy's are whole seconds and 64 requests)."""


def own_connection_timers(monkeypatch: pytest.MonkeyPatch, **given: float | int) -> None:
    """Give each connection a ``Session`` makes the ``shutdown_seconds`` or ``queue_length`` in ``given``."""
    monkeypatch.setattr(support_module, "CONNECTION_TIMERS", {**CONNECTION_TIMERS, **given})


def short_close_timers(monkeypatch: pytest.MonkeyPatch, shutdown: float, exit_wait: float) -> float:
    own_connection_timers(monkeypatch, shutdown_seconds=shutdown)
    monkeypatch.setattr(connection_module, "EXIT_SECONDS", exit_wait)
    return shutdown + exit_wait


GATE_LIVENESS_SECONDS = 20.0


class Gate:
    """One wait of the close handshake, held open by the test. The wait records the timeout it was given and sets
    `entered`; it ends when what it waits for happens, or when the test calls `expire()`, which stands for the
    wait's timer running out. No second of the timer is spent."""

    def __init__(self) -> None:
        self.timeouts: list[float | None] = []
        self.entered = threading.Event()
        self.expired = threading.Event()

    def begin(self, timeout: float | None) -> None:
        """The wait began. A test that fails while the wait is held must not leave its teardown, which closes the
        connection, hanging on it: a liveness bound expires the gate in the end."""
        self.timeouts.append(timeout)
        if not self.entered.is_set():
            watchdog = threading.Timer(GATE_LIVENESS_SECONDS, self.expire)
            watchdog.daemon = True
            watchdog.start()
        self.entered.set()

    def expire(self) -> None:
        self.expired.set()


class _GatedCondition(threading.Condition):
    """The slot condition of a connection, whose `wait_for` is held by a gate instead of a timer."""

    def __init__(self, lock: Any, gate: Gate) -> None:
        super().__init__(lock)
        self.gate = gate

    def wait_for(self, predicate: Callable[[], Any], timeout: float | None = None) -> Any:
        self.gate.begin(timeout)
        while not predicate():
            if self.gate.expired.is_set():
                return predicate()
            self.wait(0.005)
        return predicate()


class CloseGates:
    """The three timed waits of `Connection.close`, each held by a `Gate` for the closing thread, which the test
    names `CLOSER`: the wait for a free slot (`slot`), the wait for the reply to `shutdown` (`reply`) and the wait
    for the provider to end after `exit` (`ended`). Waits of other threads are untouched. The connection must be
    started before the gates are set up, and its provider must be a `Session`'s."""

    CLOSER = "closer-under-test"

    def __init__(self, each: Session, monkeypatch: pytest.MonkeyPatch) -> None:
        self.slot, self.reply, self.ended = Gate(), Gate(), Gate()
        connection: Any = each.connection
        connection._slot_freed = _GatedCondition(connection._lock, self.slot)
        reply_gate = self.reply
        future_type = connection_module.Future

        class GatedReply(future_type):  # type: ignore[valid-type, misc]
            def result(self, timeout: float | None = None) -> Any:
                if threading.current_thread().name != CloseGates.CLOSER:
                    return super().result(timeout)
                reply_gate.begin(timeout)
                while not self.done():
                    if reply_gate.expired.is_set():
                        raise FutureTimeout
                    reply_gate.expired.wait(0.005)
                return super().result(0)

        monkeypatch.setattr(connection_module, "Future", GatedReply)
        process = each.process
        process_wait = process.wait
        ended_gate = self.ended

        def wait(timeout: float) -> int:
            if threading.current_thread().name != CloseGates.CLOSER:
                return process_wait(timeout)
            ended_gate.begin(timeout)
            while True:
                try:
                    return process_wait(0.005)
                except subprocess.TimeoutExpired:
                    if ended_gate.expired.is_set():
                        raise

        monkeypatch.setattr(process, "wait", wait)
        self.each = each
        self.closing: threading.Thread | None = None

    def close(self) -> None:
        """Start the close on the named thread."""
        self.closing = threading.Thread(target=self.each.connection.close, name=self.CLOSER, daemon=True)
        self.closing.start()

    def finish(self) -> None:
        """Wait for the close to return; fails when it is held by a gate still."""
        assert self.closing is not None
        self.closing.join(WAIT_SECONDS)
        assert not self.closing.is_alive(), "close() is still held by one of its waits"


# ---- FR-019 to FR-021, FR-023, FR-064: deadlines, cancel, grace and kill (critique C2; security review S6)

TWO_HOOKS = [{"kind": "kernel", "id": "build"}, {"kind": "kernel", "id": "export"}]


GRACE = 5.0  # protocol section 8: the cancel grace


def export_in(number: int, hold: str, **input_fields: Any) -> HookRequest:
    """A kernel/export request, held like `request_in`'s."""
    return HookRequest(
        "kernel",
        "export",
        {
            "projectRoot": "/project",
            "outDir": f"/project/out/{number}",
            "input": {**input_fields, "hold": hold},
        },
    )


def cancels(each: Session) -> list[int]:
    """The ids of the `$/cancelRequest` notifications the provider received."""
    return [body["params"]["id"] for body in each.bodies() if body.get("method") == "$/cancelRequest"]


def two_hooks(release: Release, in_flight: int, **timeouts: int) -> tuple[dict[str, Any], ProviderManifest]:
    """The config and manifest of a provider with kernel/build and kernel/export, `in_flight` slots and the
    manifest's deadlines `timeouts` by method (`kernel/build` as `build`)."""
    named = {f"kernel/{name}": seconds for name, seconds in timeouts.items()}
    config = release.config(
        reply={"hooks": TWO_HOOKS, "limits": {"maxMessageBytes": 1048576, "maxInFlight": in_flight}}
    )
    return config, manifest(BUILD, EXPORT, timeouts=named)


def raised_failure(future: Future[Any], timeout: float = KILLED_SECONDS) -> ProviderFailure:
    with pytest.raises(ProviderFailure) as raised:
        future.result(timeout=timeout)
    return raised.value


class ArmedDeadlines(Deadlines):
    """`Deadlines` that record the seconds each timer was armed for, once it is armed."""

    def __init__(self, policy: DeadlinePolicy | None = None, *, clock: Callable[[], float]) -> None:
        super().__init__(policy, clock=clock)
        self.armed: list[tuple[float, deadlines_module.Timer]] = []
        self.ran: dict[
            deadlines_module.Timer, threading.Event
        ] = {}  # set once the timer's action has returned

    @property
    def armed_for(self) -> list[float]:
        return [seconds for seconds, _ in self.armed]

    def schedule(self, seconds: float, action: Callable[[], None]) -> deadlines_module.Timer:
        ran = threading.Event()

        def noting() -> None:
            try:
                action()
            finally:
                ran.set()

        timer = super().schedule(seconds, noting)
        self.ran[timer] = ran
        self.armed.append((seconds, timer))
        return timer


class Clock:
    """A monotonic clock that moves only when the test moves it, for the timers of one `Deadlines`."""

    def __init__(self, policy: DeadlinePolicy | None = None) -> None:
        self.now = 1000.0
        self.deadlines = ArmedDeadlines(policy, clock=lambda: self.now)

    def advance(self, seconds: float) -> None:
        self.now += seconds
        self.deadlines.wake()

    def armed(self, seconds: float) -> bool:
        """Whether a timer was armed for exactly `seconds` and is due that long after now, which is when the
        clock last moved: the timer runs from the moment its event began. The wait is bounded."""
        if not wait_until(lambda: seconds in self.deadlines.armed_for, KILLED_SECONDS):
            return False
        timer = [timer for armed, timer in self.deadlines.armed if armed == seconds][-1]
        return timer.due == self.now + seconds

    def acted(self, seconds: float) -> bool:
        """Whether the action of the timer last armed for `seconds` has run, waiting a bounded time for it to: the
        clock was moved past the timer, and its action runs on a thread of its own."""
        timer = [timer for armed, timer in self.deadlines.armed if armed == seconds][-1]
        return self.deadlines.ran[timer].wait(KILLED_SECONDS)


OUTPUT_INVALID = "infra.provider.output_invalid"


def digest(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def listing(path: str, data: bytes, **wrong: Any) -> dict[str, Any]:
    """An artifact entry for `data` at `path` (`@out` is the request's outDir), with the fields in `wrong` changed."""
    entry = {
        "path": path,
        "mediaType": "application/octet-stream",
        "role": "report",
        "bytes": len(data),
        "sha256": digest(data),
    }
    return entry | wrong


def out_request(out: Path) -> HookRequest:
    return HookRequest("kernel", "build", {"projectRoot": str(out.parent), "outDir": str(out), "input": {}})


def outcome_of_call(
    session: Callable[..., Session], tmp_path: Path, config: dict[str, Any], **options: Any
) -> tuple[HookOutcome, Session]:
    """One hook call through `call_hook` against a synthetic provider, with `outDir` as `tmp_path/out`."""
    out = tmp_path / "out"
    out.mkdir(exist_ok=True)
    each = session(config, **options)
    each.connection.start()
    return call_hook([each.connection], out_request(out)).result(timeout=KILLED_SECONDS), each


def assert_output_invalid(outcome: HookOutcome) -> ProviderFailure:
    assert outcome.failure is not None
    assert outcome.failure.code == OUTPUT_INVALID
    assert outcome.failure.diagnostic == "provider-output-invalid"
    assert outcome.coverage == "unknown"
    assert outcome.artifacts == ()
    assert outcome.result is None
    return outcome.failure


HANG_INITIALIZE_SECONDS = (
    2 * KILLED_SECONDS
)  # longer than any real wait for the start: only the timer ends it
