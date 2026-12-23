# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The provider runtime's side of the protocol (spec 010 FR-009, FR-022, FR-055, FR-056, FR-069).

Rules about the process run a real provider process (``fixtures/runtime_provider.py``). The ordering rules
drive a provider over pipes in this process, synchronised with events, not sleeps.
"""

from __future__ import annotations

import hashlib
import io
import json
import logging
import os
import queue
import subprocess
import sys
import threading
import time
import tomllib
from collections.abc import Callable, Iterator
from pathlib import Path
from types import SimpleNamespace
from typing import IO, Any, ClassVar, cast

import pytest
from benchhand_contracts.models.common.runtime_schema import RuntimeReport
from benchhand_contracts.models.provider.protocol_schema import Notification, SuccessResponse
from benchhand_provider import (
    AT_EXIT_SECONDS,
    Artifact,
    Context,
    Coverage,
    HookParamsBase,
    HookResultBase,
    InputUnsupported,
    Provider,
    ProviderOptions,
    RequestCancelled,
    RuleViolation,
    contract,
    framing,
)
from benchhand_provider.context import Request

WAIT = 10.0
EXIT_MARGIN_SECONDS = 1.0
"""How long past ``AT_EXIT_SECONDS`` a provider may take to exit: it still ends within the host's 2 s exit timer."""
PACKAGE = Path(__file__).resolve().parents[1]
FIXTURE = Path(__file__).parent / "fixtures" / "runtime_provider.py"


@pytest.fixture(autouse=True)
def _umask_022() -> Iterator[None]:
    """The folders a test makes aren't writable by their group or others, as the root rule asks of outDir."""
    previous = os.umask(0o022)
    yield
    os.umask(previous)


@pytest.fixture(autouse=True)
def _small_default_code_roots(monkeypatch: pytest.MonkeyPatch) -> None:
    """Under pytest the entry module is the runner's, whose folder can be large and isn't a provider's. Tests
    that don't name ``code_roots`` digest the fixtures folder; the process test uses the real default."""
    import benchhand_provider.provider as runtime

    monkeypatch.setattr(runtime, "default_code_roots", lambda: [FIXTURE.parent])


@pytest.fixture(autouse=True)
def _close_wires() -> Iterator[None]:
    """Closes every :class:`Wire` the test opened, its pipes and its threads, when the test ends. One wire
    that fails to close doesn't stop the others: each failure is reported once all were attempted."""
    yield
    failures = _close_each(Wire.opened)
    if failures:
        pytest.fail("; ".join(failures))


def _close_each(wires: list[Any]) -> list[str]:
    """Close and drop every wire in ``wires``, whatever one of them raises; what each close raised."""
    failures = []
    while wires:
        try:
            wires.pop().close()
        except (Exception, pytest.fail.Exception) as exc:
            failures.append(str(exc))
    return failures


def _initialize(request_id: int = 1, **extra: Any) -> dict[str, Any]:
    params = {
        "protocolVersion": 1,
        "host": {"name": "benchhand", "version": "0"},
        "capabilities": {"hooks": ["cli", "store"], "features": ["progress", "cancel", "artifacts"]},
        "limits": {},
        **extra,
    }
    return {"jsonrpc": "2.0", "id": request_id, "method": "initialize", "params": params}


def _call(request_id: int, out_dir: Path, method: str = "store/put") -> dict[str, Any]:
    params = {"projectRoot": str(out_dir.parent), "outDir": str(out_dir), "input": {}}
    return {"jsonrpc": "2.0", "id": request_id, "method": method, "params": params}


def _cli(request_id: int, out_dir: Path, command: str, args: list[str]) -> dict[str, Any]:
    params = {
        "projectRoot": str(out_dir.parent),
        "outDir": str(out_dir),
        "input": {"command": command, "args": args},
    }
    return {"jsonrpc": "2.0", "id": request_id, "method": "cli/run", "params": params}


INITIALIZED = {"jsonrpc": "2.0", "method": "initialized"}


def _frame(message: dict[str, Any]) -> bytes:
    return framing.encode_frame(framing.dumps(message))


def _code(frame: dict[str, Any]) -> str | None:
    return frame.get("error", {}).get("data", {}).get("code")


def _pass() -> HookResultBase:
    return HookResultBase(coverage=Coverage.model_validate({"status": "pass"}), artifacts=[])


class _Pipe:
    """The provider's standard output in a test. A write and the teardown's close hold one lock, so a write
    never reaches a descriptor number the close freed for reuse."""

    def __init__(self, fd: int) -> None:
        self._fd, self._lock = fd, threading.Lock()

    def write(self, data: bytes | memoryview) -> int:
        with self._lock:
            if self._fd < 0:
                raise ValueError("the test closed the provider's standard output")
            return os.write(self._fd, data)

    def flush(self) -> None:
        pass

    def close(self) -> None:
        with self._lock:
            if self._fd >= 0:
                os.close(self._fd)
                self._fd = -1


def _left(deadline: float) -> float:
    return max(0.0, deadline - time.monotonic())


def _join(thread: threading.Thread, deadline: float, failure: str) -> None:
    thread.join(_left(deadline))
    if thread.is_alive():
        raise RuntimeError(failure)


class Wire:
    """A provider served on pipes in this process, with every frame it writes collected in order.

    Each wait has one absolute deadline that a new frame doesn't move. The ``_close_wires`` fixture closes
    every wire a test opened: end of input stops the provider's loop, the provider's writer is stopped and
    joined, then end of output stops the reader. All of it runs by one deadline, and every step is tried
    even when one before it failed."""

    opened: ClassVar[list[Wire]] = []

    def __init__(self, provider: Provider) -> None:
        in_read, in_write = os.pipe()
        out_read, out_write = os.pipe()
        self._provider = provider
        self._to = os.fdopen(in_write, "wb", buffering=0)
        self._stdin, self._stdout = os.fdopen(in_read, "rb"), _Pipe(out_write)
        self._from = os.fdopen(out_read, "rb")
        self.frames: queue.Queue[dict[str, Any]] = queue.Queue()
        stdout = cast(IO[bytes], self._stdout)
        self._serving = threading.Thread(target=provider._serve, args=(self._stdin, stdout), daemon=True)
        self._reading = threading.Thread(target=self._read, args=(self._from,), daemon=True)
        Wire.opened.append(self)
        self._serving.start()
        self._reading.start()

    def _read(self, stream: IO[bytes]) -> None:
        while (body := framing.read_frame(stream, lambda: framing.DEFAULT_MAX_MESSAGE_BYTES)) is not None:
            self.frames.put(framing.loads_strict(body))

    def send(self, message: dict[str, Any]) -> None:
        self._to.write(_frame(message))

    def until_reply(self, request_id: int | None) -> list[dict[str, Any]]:
        """Every frame up to and including the first response with ``request_id``, within one deadline. The
        clock is read before each dequeue: ``get(timeout=0)`` still hands back a queued frame, so without it
        a provider that keeps writing could hold the wait past its deadline."""
        seen, deadline = [], time.monotonic() + WAIT
        while True:
            left = _left(deadline)
            if left <= 0:
                pytest.fail(f"no reply with id {request_id} within {WAIT} s")
            try:
                frame = self.frames.get(timeout=left)
            except queue.Empty:
                pytest.fail(f"no reply with id {request_id} within {WAIT} s")
            seen.append(frame)
            if "method" not in frame and frame.get("id") == request_id:
                return seen

    def close(self) -> None:
        """Every teardown step in order, each tried even when one before it failed; then one failure naming
        each step that failed."""
        deadline = time.monotonic() + WAIT
        steps: list[Callable[[], None]] = [
            self._to.close,  # end of input: the provider's loop returns, pending hooks or not (FR-022)
            lambda: _join(self._serving, deadline, "the provider didn't stop after the end of its input"),
            lambda: self._stop_writer(deadline),
            self._stdin.close,
            self._stdout.close,  # end of output: the reader returns
            lambda: _join(self._reading, deadline, "the frame reader didn't stop after the end of output"),
            self._from.close,
        ]
        failures = []
        for step in steps:
            try:
                step()
            except Exception as exc:
                failures.append(str(exc))
        if failures:
            pytest.fail(f"the wire didn't close within {WAIT} s: {'; '.join(failures)}")

    def _stop_writer(self, deadline: float) -> None:
        writer = self._provider._writer
        if writer is not None and not writer.stop(_left(deadline)):
            raise RuntimeError("the provider's writer didn't stop")

    def barrier(self, request_id: int) -> list[dict[str, Any]]:
        """Every frame the provider queued before it read this point: an unknown method's reply comes after."""
        self.send({"jsonrpc": "2.0", "id": request_id, "method": "x-test/unknown"})
        return self.until_reply(request_id)

    def ready(self, *, initialized: bool = True) -> None:
        self.send(_initialize())
        self.until_reply(1)
        if initialized:
            self.send(INITIALIZED)


def _methods(frames: list[dict[str, Any]], method: str) -> list[dict[str, Any]]:
    return [f for f in frames if f.get("method") == method]


class Recorder:
    """Runs one step inside a hook and keeps what it raised."""

    def __init__(self) -> None:
        self.raised: list[BaseException] = []

    def attempt(self, step: Any) -> None:
        try:
            step()
        except RuleViolation as exc:
            self.raised.append(exc)


# The harness itself: one deadline per wait ------------------------------------------------------------------


def test_a_reply_wait_stops_at_its_deadline_even_with_frames_still_queued(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    wire = cast(Wire, object.__new__(Wire))
    wire.frames = queue.Queue()
    for _ in range(3):
        wire.frames.put({"jsonrpc": "2.0", "method": "x-test/noise"})
    ticks = iter([0.0, WAIT, WAIT, WAIT, WAIT, WAIT])  # the wait starts, then the clock is past its deadline
    monkeypatch.setattr(time, "monotonic", lambda: next(ticks))
    with pytest.raises(pytest.fail.Exception, match="no reply with id 7"):
        wire.until_reply(7)
    monkeypatch.undo()
    assert wire.frames.qsize() == 3  # nothing was taken after the deadline


def _served() -> tuple[Provider, Wire]:
    provider = Provider("teardown", "0")

    @provider.hook("store", "put")
    def put(params: HookParamsBase, ctx: Context) -> HookResultBase:
        return _pass()

    wire = Wire(provider)
    wire.ready()
    return provider, wire


def _started_since(before: set[threading.Thread]) -> list[threading.Thread]:
    """The threads started since ``before`` that are still alive."""
    return [thread for thread in threading.enumerate() if thread not in before]


def test_closing_a_wire_leaves_none_of_its_threads_running_the_providers_writer_included() -> None:
    before = set(threading.enumerate())
    _, wire = _served()
    assert {thread.name for thread in _started_since(before)} >= {"writer"}
    wire.close()
    assert _started_since(before) == []


class _Stuck:
    """A serving thread that never stops, as after a serve timeout."""

    def join(self, timeout: float | None = None) -> None:
        pass

    def is_alive(self) -> bool:
        return True


def test_a_wire_whose_provider_doesnt_stop_still_closes_its_pipes_and_threads() -> None:
    before = set(threading.enumerate())
    _, wire = _served()
    serving, wire._serving = wire._serving, cast(threading.Thread, _Stuck())
    with pytest.raises(pytest.fail.Exception, match="the provider didn't stop"):
        wire.close()
    wire._serving = serving  # the real loop did stop: the fixture's second close finds nothing left
    serving.join(5)  # close() waited on the stand-in, so the real loop may still be finishing
    assert not serving.is_alive()
    assert wire._from.closed and wire._stdin.closed and wire._to.closed
    assert _started_since(before) == []  # the reader and the writer stopped too


class _Closing:
    def __init__(self, fails: bool) -> None:
        self.fails, self.closed = fails, False

    def close(self) -> None:
        self.closed = True
        if self.fails:
            pytest.fail("this wire didn't close")


def test_one_wire_that_fails_to_close_doesnt_stop_the_others_closing() -> None:
    wires = [_Closing(fails=False), _Closing(fails=True), _Closing(fails=False)]
    opened = list(wires)
    assert _close_each(opened) == ["this wire didn't close"]
    assert opened == [] and all(wire.closed for wire in wires)


# FR-056: the provider's side of the protocol, each rule refused by the runtime ----------------------------


def test_a_notification_before_initialized_is_refused(tmp_path: Path) -> None:
    provider, seen = Provider("early", "0"), Recorder()

    @provider.hook("store", "put")
    def put(params: HookParamsBase, ctx: Context) -> HookResultBase:
        seen.attempt(lambda: ctx.log("info", "too early"))
        seen.attempt(lambda: ctx.progress(0.1))
        return _pass()

    wire = Wire(provider)
    wire.ready(initialized=False)
    wire.send(_call(2, tmp_path))
    frames = wire.until_reply(2)
    assert len(seen.raised) == 2
    assert _methods(frames, "$/log") == [] and _methods(frames, "$/progress") == []


def test_progress_about_a_request_that_is_no_longer_in_flight_is_refused(tmp_path: Path) -> None:
    provider, kept = Provider("stale", "0"), []

    @provider.hook("store", "put")
    def put(params: HookParamsBase, ctx: Context) -> HookResultBase:
        kept.append(ctx)
        return _pass()

    wire = Wire(provider)
    wire.ready()
    wire.send(_call(2, tmp_path))
    wire.until_reply(2)
    with pytest.raises(RuleViolation, match="isn't in flight"):
        kept[0].progress(0.5, message="after the reply")
    with pytest.raises(RuleViolation, match="isn't in flight"):
        kept[0].log("info", "after the reply")
    frames = wire.barrier(3)
    assert _methods(frames, "$/progress") == [] and _methods(frames, "$/log") == []


def test_no_progress_follows_the_reply_it_is_about(tmp_path: Path) -> None:
    provider = Provider("race", "0")
    reply_read, after_reply = threading.Event(), threading.Event()
    refused: list[RuleViolation] = []

    @provider.hook("store", "put")
    def put(params: HookParamsBase, ctx: Context) -> HookResultBase:
        def keep_reporting() -> None:
            try:
                while not reply_read.is_set():
                    ctx.progress(message="working")
            except RuleViolation as exc:  # the reply was queued while this thread reported
                refused.append(exc)
            after_reply.set()

        threading.Thread(target=keep_reporting, daemon=True).start()
        return _pass()

    wire = Wire(provider)
    wire.ready()
    wire.send(_call(2, tmp_path))
    wire.until_reply(2)
    reply_read.set()
    assert after_reply.wait(WAIT)
    assert _methods(wire.barrier(3), "$/progress") == []


def test_a_decreasing_progress_fraction_is_refused(tmp_path: Path) -> None:
    provider, seen = Provider("backwards", "0"), Recorder()

    @provider.hook("store", "put")
    def put(params: HookParamsBase, ctx: Context) -> HookResultBase:
        ctx.progress(0.5)
        seen.attempt(lambda: ctx.progress(0.25))
        ctx.progress(0.5)  # equal is not a decrease
        return _pass()

    wire = Wire(provider)
    wire.ready()
    wire.send(_call(2, tmp_path))
    fractions = [f["params"]["fraction"] for f in _methods(wire.until_reply(2), "$/progress")]
    assert fractions == [0.5, 0.5]
    assert [type(exc) for exc in seen.raised] == [RuleViolation]


def test_a_request_gets_exactly_one_answer_when_its_id_arrives_twice(tmp_path: Path) -> None:
    provider, started, release = Provider("once", "0"), threading.Event(), threading.Event()

    @provider.hook("store", "put")
    def put(params: HookParamsBase, ctx: Context) -> HookResultBase:
        started.set()
        release.wait(WAIT)
        return _pass()

    wire = Wire(provider)
    wire.ready()
    wire.send(_call(2, tmp_path))
    assert started.wait(WAIT)
    wire.send(_call(2, tmp_path))
    wire.send({"jsonrpc": "2.0", "id": 2, "method": "shutdown"})
    refusals = wire.until_reply(None) + wire.until_reply(None)
    assert [_code(f) for f in refusals] == ["invalid-request", "invalid-request"]
    release.set()
    frames = wire.until_reply(2) + wire.barrier(3)
    answers = [f for f in refusals + frames if f.get("id") == 2]
    assert len(answers) == 1 and "result" in answers[0]


def test_a_replayed_id_of_a_settled_request_is_refused_and_its_hook_runs_once(tmp_path: Path) -> None:
    provider, runs = Provider("replay", "0"), []

    @provider.hook("store", "put")
    def put(params: HookParamsBase, ctx: Context) -> HookResultBase:
        runs.append(ctx.request_id)
        return _pass()

    wire = Wire(provider)
    wire.ready()
    wire.send(_call(3, tmp_path))
    assert "result" in wire.until_reply(3)[-1]
    wire.send(_call(3, tmp_path))  # the same id, settled
    wire.send(_call(2, tmp_path))  # an id below the highest, never used
    refusals = wire.until_reply(None) + wire.until_reply(None)
    assert [_code(f) for f in refusals] == ["invalid-request", "invalid-request"]
    frames = wire.barrier(4)
    assert [f.get("id") for f in frames] == [4]  # neither was dispatched, so neither has a reply of its own
    assert runs == [3]


@pytest.mark.parametrize("envelope", [{"jsonrpc": "2.0", "id": 2}, {"jsonrpc": "2.0", "id": 2, "error": "x"}])
def test_an_envelope_with_no_method_never_answers_a_settled_request_again(
    envelope: dict[str, Any], tmp_path: Path
) -> None:
    provider = Provider("settled", "0")
    provider.hook("store", "put")(lambda params, ctx: _pass())
    wire = Wire(provider)
    wire.ready()
    wire.send(_call(2, tmp_path))
    assert "result" in wire.until_reply(2)[-1]
    wire.send(envelope)  # it claims no request, so its refusal names none
    frames = wire.barrier(3)
    assert [(f.get("id"), _code(f)) for f in frames] == [(None, "invalid-request"), (3, "method-not-found")]


def test_an_envelope_with_no_method_never_settles_a_pending_shutdown(tmp_path: Path) -> None:
    provider, started, release = Provider("pending", "0"), threading.Event(), threading.Event()

    @provider.hook("store", "put")
    def put(params: HookParamsBase, ctx: Context) -> HookResultBase:
        started.set()
        release.wait(WAIT)  # ignores the cancel, so shutdown stays pending
        return _pass()

    wire = Wire(provider)
    wire.ready()
    wire.send(_call(2, tmp_path))
    assert started.wait(WAIT)
    wire.send({"jsonrpc": "2.0", "id": 3, "method": "shutdown"})
    wire.send({"jsonrpc": "2.0", "id": 3})
    frames = wire.barrier(4)
    assert [(f.get("id"), _code(f)) for f in frames] == [(None, "invalid-request"), (4, "invalid-request")]
    release.set()
    rest = wire.until_reply(3)
    assert [f.get("id") for f in rest] == [2, 3] and rest[-1]["result"] is None


def test_a_hook_error_whose_detail_wont_serialise_still_answers_and_shutdown_still_answers(
    tmp_path: Path,
) -> None:
    provider = Provider("unserialisable", "0")

    @provider.hook("store", "put")
    def put(params: HookParamsBase, ctx: Context) -> HookResultBase:
        raise InputUnsupported("cannot read this", detail=object())

    wire = Wire(provider)
    wire.ready()
    wire.send(_call(2, tmp_path))
    reply = wire.until_reply(2)[-1]
    assert _code(reply) == "internal-error"
    wire.send({"jsonrpc": "2.0", "id": 3, "method": "shutdown"})
    shutdown = wire.until_reply(3)[-1]
    assert shutdown["result"] is None


def test_a_known_hook_the_provider_didnt_register_is_method_not_found(tmp_path: Path) -> None:
    provider = Provider("partial", "0")
    provider.hook("store", "put")(lambda params, ctx: _pass())
    wire = Wire(provider)
    wire.ready()
    wire.send(_call(2, tmp_path, "store/get"))
    reply = wire.until_reply(2)[-1]
    assert (reply["error"]["code"], _code(reply)) == (-32601, "method-not-found")
    wire.send({"jsonrpc": "2.0", "id": 3, "method": "initialized"})  # known, and no request
    assert _code(wire.until_reply(3)[-1]) == "invalid-request"


def test_every_outgoing_message_validates_whole_and_keeps_its_explicit_nulls(tmp_path: Path) -> None:
    provider = Provider("envelopes", "0")

    @provider.hook("store", "put")
    def put(params: HookParamsBase, ctx: Context) -> HookResultBase:
        ctx.progress(0.5)
        ctx.log("info", "working")
        return _pass()

    wire = Wire(provider)
    wire.ready()
    wire.send(_call(2, tmp_path))
    wire.send({"jsonrpc": "2.0"})  # an error that answers no request
    wire.send({"jsonrpc": "2.0", "id": 3, "method": "shutdown"})
    frames = wire.until_reply(2) + wire.until_reply(3)
    assert len(frames) == 5
    assert [contract.check("", frame) for frame in frames] == [[]] * 5
    uncorrelated = [f for f in frames if "error" in f]
    assert len(uncorrelated) == 1 and "id" in uncorrelated[0] and uncorrelated[0]["id"] is None
    assert "result" in frames[-1] and frames[-1]["result"] is None


def test_an_envelope_keeps_a_field_set_to_none_and_leaves_an_unset_one_out() -> None:
    success = contract.envelope(SuccessResponse, {"jsonrpc": "2.0", "id": 4, "result": None})
    assert success == {"jsonrpc": "2.0", "id": 4, "result": None}
    notification = contract.envelope(Notification, {"jsonrpc": "2.0", "method": "initialized"})
    assert notification == {"jsonrpc": "2.0", "method": "initialized"}
    with pytest.raises(ValueError, match="id"):
        contract.envelope(SuccessResponse, {"jsonrpc": "2.0", "id": 0, "result": None})


def _context(out_dir: Path) -> Context:
    return Context(
        Request(2, out_dir, frozenset({"artifacts"}), threading.Event()), lambda method, params: None
    )


def _refusal(call: Any) -> BaseException | None:
    """What ``call`` raised, or None when it returned."""
    try:
        call()
    except Exception as exc:
        return exc
    return None


def _write_by_open_out(ctx: Context, name: str, data: bytes = b"x") -> None:
    with ctx.open_out(name) as handle:
        handle.write(data)


def _tree(folder: Path) -> list[str]:
    return sorted(str(path.relative_to(folder)) for path in folder.rglob("*"))


def test_a_name_that_resolves_outside_out_dir_through_a_link_is_refused(tmp_path: Path) -> None:
    out_dir, outside = tmp_path / "out", tmp_path / "outside.txt"
    out_dir.mkdir()
    (out_dir / "inside.txt").write_bytes(b"kept")
    (out_dir / "escapes").symlink_to(outside)
    (out_dir / "folder").symlink_to(tmp_path)
    ctx = _context(out_dir)
    writes = (
        lambda name: ctx.write_artifact(name, b"x", "text/plain", "report"),
        lambda name: _write_by_open_out(ctx, name),
    )
    for write in writes:
        for name in ("escapes", "folder/outside.txt"):
            refused = _refusal(lambda write=write, name=name: write(name))
            assert not outside.exists() and (out_dir / "inside.txt").read_bytes() == b"kept"
            assert isinstance(refused, RuleViolation), name
            assert str(tmp_path) not in str(refused)  # the message names the relative name only
    assert _tree(out_dir) == ["escapes", "folder", "inside.txt"]  # no temporary file is left
    _write_by_open_out(ctx, "inside.txt", b"new")  # a plain file under outDir is still writable
    _write_by_open_out(ctx, "made/fresh.txt", b"new")  # and a missing folder is made
    assert (out_dir / "made" / "fresh.txt").read_bytes() == b"new" == (out_dir / "inside.txt").read_bytes()


def test_a_folder_on_the_way_that_is_a_link_is_refused_by_every_route(tmp_path: Path) -> None:
    out_dir, outside = tmp_path / "out", tmp_path / "outside"
    out_dir.mkdir()
    outside.mkdir()
    (outside / "read.txt").write_bytes(b"secret")
    (out_dir / "sub").symlink_to(outside, target_is_directory=True)
    ctx = _context(out_dir)
    routes = (
        lambda: ctx.write_artifact("sub/file.txt", b"x", "text/plain", "report"),
        lambda: ctx.artifact("sub/read.txt", "text/plain", "report"),
        lambda: _write_by_open_out(ctx, "sub/file.txt"),
    )
    for route in routes:
        refused = _refusal(route)
        assert _tree(outside) == ["read.txt"]
        assert isinstance(refused, RuleViolation)
        assert str(tmp_path) not in str(refused)


def test_write_artifact_renames_in_its_folder_and_a_failed_write_leaves_no_temporary_file(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import resource
    import signal

    out_dir, elsewhere = tmp_path / "out", tmp_path / "cwd"
    (out_dir / "sub").mkdir(parents=True)
    elsewhere.mkdir()
    monkeypatch.chdir(elsewhere)
    ctx = _context(out_dir)
    artifact = ctx.write_artifact("sub/a.txt", b"first", "text/plain", "report")
    assert (artifact.path, artifact.bytes) == (str(out_dir / "sub" / "a.txt"), 5)
    assert _tree(out_dir) == ["sub", "sub/a.txt"] and _tree(elsewhere) == []
    soft, hard = resource.getrlimit(resource.RLIMIT_FSIZE)
    previous = signal.signal(signal.SIGXFSZ, signal.SIG_IGN)
    resource.setrlimit(resource.RLIMIT_FSIZE, (1024, hard))  # the write past it fails with EFBIG
    try:
        failed = _refusal(lambda: ctx.write_artifact("sub/a.txt", b"y" * 4096, "text/plain", "report"))
    finally:
        resource.setrlimit(resource.RLIMIT_FSIZE, (soft, hard))
        signal.signal(signal.SIGXFSZ, previous)
    assert isinstance(failed, OSError)
    assert _tree(out_dir) == ["sub", "sub/a.txt"]  # no temporary file is left
    assert (out_dir / "sub" / "a.txt").read_bytes() == b"first"


@pytest.mark.parametrize("name", ["../escape.txt", "a//b.txt", "a/", "", "./a.txt", "/abs.txt"])
def test_a_name_that_isnt_plain_is_refused_before_any_open(
    name: str, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    out_dir = tmp_path / "out"
    out_dir.mkdir()
    ctx, opened = _context(out_dir), []
    real_open = os.open
    monkeypatch.setattr(os, "open", lambda *args, **kwargs: opened.append(args) or real_open(*args, **kwargs))
    absolute = name.replace("/abs.txt", str(tmp_path / "abs.txt"))
    refusals = [
        _refusal(lambda: ctx.out_path(absolute)),
        _refusal(lambda: _write_by_open_out(ctx, absolute)),
        _refusal(lambda: ctx.write_artifact(absolute, b"x", "text/plain", "report")),
    ]
    monkeypatch.undo()
    assert opened == [] and _tree(tmp_path) == ["out"]
    assert not any(str(tmp_path) in str(refused) for refused in refusals)  # the relative name only
    assert all(isinstance(refused, RuleViolation) for refused in refusals)


def test_a_write_outside_out_dir_is_refused(tmp_path: Path) -> None:
    provider, seen = Provider("escape", "0"), Recorder()
    out_dir = tmp_path / "out"
    out_dir.mkdir()

    @provider.hook("store", "put")
    def put(params: HookParamsBase, ctx: Context) -> HookResultBase:
        seen.attempt(lambda: ctx.write_artifact("../escape.txt", b"x", "text/plain", "report"))
        seen.attempt(lambda: ctx.artifact(tmp_path / "elsewhere.txt", "text/plain", "report"))
        return _pass()

    @provider.hook("store", "get")
    def get(params: HookParamsBase, ctx: Context) -> HookResultBase:
        outside = tmp_path / "outside.txt"
        outside.write_bytes(b"x")
        artifact = Artifact.model_validate(
            {
                "path": str(outside),
                "mediaType": "text/plain",
                "role": "report",
                "bytes": 1,
                "sha256": "0" * 64,
            }
        )
        return HookResultBase(coverage=Coverage.model_validate({"status": "pass"}), artifacts=[artifact])

    wire = Wire(provider)
    wire.ready()
    wire.send(_call(2, out_dir))
    assert "result" in wire.until_reply(2)[-1]
    assert [type(exc) for exc in seen.raised] == [RuleViolation, RuleViolation]
    assert not (tmp_path / "escape.txt").exists()
    wire.send(_call(3, out_dir, "store/get"))
    assert _code(wire.until_reply(3)[-1]) == "internal-error"


def test_an_artifact_is_hashed_in_chunks_and_a_file_over_the_byte_cap_is_refused(tmp_path: Path) -> None:
    out_dir = tmp_path / "out"
    out_dir.mkdir()
    data = bytes(range(256)) * 10240  # 2.5 MiB: more than one read chunk
    (out_dir / "a.bin").write_bytes(data)
    described = _context(out_dir).artifact("a.bin", "application/octet-stream", "report")
    assert (described.bytes, described.sha256) == (2621440, hashlib.sha256(data).hexdigest())
    with (out_dir / "big.bin").open("wb") as big:
        big.truncate((1 << 30) + 1)  # one byte over the 1 GiB cap, as a sparse file
    refused = _refusal(lambda: _context(out_dir).artifact("big.bin", "application/octet-stream", "report"))
    assert isinstance(refused, ValueError) and "larger than 1073741824 bytes" in str(refused)


def test_request_cancelled_follows_the_hooks_that_stopped_and_shutdown_waits_for_them(tmp_path: Path) -> None:
    started = threading.Barrier(3)
    provider = Provider("shutdown", "0", ProviderOptions(max_in_flight=2))

    @provider.hook("store", "put")
    def put(params: HookParamsBase, ctx: Context) -> HookResultBase:
        started.wait(WAIT)
        ctx.wait_cancelled(WAIT)
        ctx.raise_if_cancelled()
        return _pass()

    wire = Wire(provider)
    wire.ready()
    wire.send(_call(2, tmp_path / "a"))
    wire.send(_call(3, tmp_path / "b"))
    started.wait(WAIT)
    wire.send({"jsonrpc": "2.0", "id": 4, "method": "shutdown"})
    replies = [(f["id"], _code(f)) for f in wire.until_reply(4)]
    assert sorted(replies[:2]) == [(2, "request-cancelled"), (3, "request-cancelled")]
    assert replies[2:] == [(4, None)]


def test_a_hook_that_ignores_a_cancel_stays_pending_until_it_stops(tmp_path: Path) -> None:
    provider, started, release = Provider("stubborn", "0"), threading.Event(), threading.Event()

    @provider.hook("store", "put")
    def put(params: HookParamsBase, ctx: Context) -> HookResultBase:
        started.set()
        release.wait(WAIT)
        if ctx.cancelled:
            raise RequestCancelled()
        return _pass()

    wire = Wire(provider)
    wire.ready()
    wire.send(_call(2, tmp_path))
    assert started.wait(WAIT)
    wire.send({"jsonrpc": "2.0", "method": "$/cancelRequest", "params": {"id": 2}})
    assert [f.get("id") for f in wire.barrier(3)] == [3]  # no answer yet: the hook hasn't stopped
    release.set()
    assert _code(wire.until_reply(2)[-1]) == "request-cancelled"


# FR-009: what the runtime receives ---------------------------------------------------------------------


def test_a_receiver_drops_undefined_properties_and_never_coerces_the_rest() -> None:
    message = _initialize(**{"x-unknown": True})["params"]
    value, found = contract.receive("InitializeParams", message)
    assert found == [] and "x-unknown" not in value
    assert "x-unknown" in message  # the caller's value is left as it was

    wrong = _initialize()["params"]
    wrong["protocolVersion"] = "1"
    value, found = contract.receive("InitializeParams", wrong)
    assert value["protocolVersion"] == "1"
    assert found and found[0].schema_path.startswith(contract.PROTOCOL_SCHEMA_ID)


def test_invalid_params_are_answered_with_their_schema_path(tmp_path: Path) -> None:
    provider = Provider("strict", "0")
    provider.hook("store", "put")(lambda params, ctx: _pass())
    wire = Wire(provider)
    wire.ready()
    bad = _call(2, tmp_path)
    bad["params"]["outDir"] = "relative"
    wire.send(bad)
    reply = wire.until_reply(2)[-1]
    assert _code(reply) == "invalid-params"
    assert reply["error"]["data"]["detail"]["schemaPath"].startswith(contract.PROTOCOL_SCHEMA_ID)


class _Trickle:
    """A binary stream whose read gives at most three bytes, as a raw pipe may."""

    def __init__(self, data: bytes) -> None:
        self._data = io.BytesIO(data)

    def read(self, size: int) -> bytes:
        return self._data.read(min(size, 3))

    def readline(self, size: int = -1) -> bytes:
        return self._data.readline(size)


def test_a_frame_body_split_across_reads_is_read_whole() -> None:
    body = b'{"jsonrpc":"2.0","method":"initialized"}'
    stream = cast(IO[bytes], _Trickle(framing.encode_frame(body) + framing.encode_frame(body)))
    assert framing.read_frame(stream, lambda: 1024) == body
    assert framing.read_frame(stream, lambda: 1024) == body
    assert framing.read_frame(stream, lambda: 1024) is None


def test_a_stream_that_ends_inside_a_split_body_is_a_framing_error() -> None:
    stream = cast(IO[bytes], _Trickle(framing.encode_frame(b'{"jsonrpc":"2.0"}')[:-4]))
    with pytest.raises(framing.FramingError, match="inside a body"):
        framing.read_frame(stream, lambda: 1024)


@pytest.mark.parametrize(
    "second", [b"nope", b"02", b"1" * 21], ids=["not a number", "leading zero", "too long"]
)
def test_a_second_content_length_is_a_duplicate_whatever_its_value(second: bytes) -> None:
    raw = b"Content-Length: 2\r\nContent-Length: " + second + b"\r\n\r\n{}"
    with pytest.raises(framing.FramingError, match="^duplicate Content-Length$"):
        framing.read_frame(io.BytesIO(raw), lambda: 1024)


def test_a_stream_that_ends_after_a_header_line_before_the_blank_line_ends_inside_the_header_block() -> None:
    with pytest.raises(framing.StreamEnded, match="^stream ended inside a header block$"):
        framing.read_frame(io.BytesIO(b"Content-Length: 2\r\n"), lambda: 1024)


def test_one_invalid_header_byte_is_a_framing_error_before_any_newline_arrives() -> None:
    # The write end stays open and nothing follows the byte: a reader that waited for a newline would block,
    # so the read runs in a thread and the test waits for it with a deadline.
    read_end, write_end = os.pipe()
    outcome: list[BaseException] = []

    def read() -> None:
        with os.fdopen(read_end, "rb", buffering=0) as stream:
            try:
                framing.read_frame(cast(IO[bytes], stream), lambda: 1024)
            except framing.FramingError as exc:
                outcome.append(exc)

    os.write(write_end, b"{")
    reader = threading.Thread(target=read, daemon=True)
    reader.start()
    reader.join(5)
    os.close(write_end)  # on the old code this unblocks the reader, which then fails on the missing newline
    reader.join(5)
    assert [str(exc) for exc in outcome] == ["byte 0x7b can't begin a header line"]


# Process rules ------------------------------------------------------------------------------------------


class Process:
    """The fixture provider as a real process. Every read has a deadline: a reader thread collects frames,
    and a read waits on that queue with a timeout, so a provider that stops answering fails the test."""

    def __init__(self, mode: str, *, reading: bool = True, env: dict[str, str] | None = None) -> None:
        self.popen = subprocess.Popen(
            [sys.executable, str(FIXTURE), mode],
            env=env,
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
        )
        assert self.popen.stdin is not None and self.popen.stdout is not None
        self.stdin = self.popen.stdin
        self._frames: queue.Queue[dict[str, Any] | BaseException | None] = queue.Queue()
        self._reader = threading.Thread(target=self._read, args=(self.popen.stdout,), daemon=True)
        if reading:  # a host that never reads standard output starts none
            self._reader.start()
        else:
            self._frames.put(None)

    def _read(self, stream: IO[bytes]) -> None:
        try:
            while (body := framing.read_frame(stream, lambda: framing.DEFAULT_MAX_MESSAGE_BYTES)) is not None:
                self._frames.put(framing.loads_strict(body))
        except Exception as exc:  # bytes that are no frame: kept for the test to see
            self._frames.put(exc)
        self._frames.put(None)

    def send(self, *messages: dict[str, Any]) -> None:
        self.stdin.write(b"".join(_frame(m) for m in messages))
        self.stdin.flush()

    def reply(self) -> dict[str, Any]:
        try:
            item = self._frames.get(timeout=WAIT)
        except queue.Empty:
            pytest.fail(f"no frame from the provider within {WAIT} s")
        assert isinstance(item, dict), f"expected a frame, got {item!r}"
        return item

    def finish(self) -> tuple[list[Any], bytes]:
        """Close standard input, wait for the exit, and return what followed the frames read so far on
        standard output (frames, or what wasn't one), and standard error."""
        if not self.stdin.closed:
            self.stdin.close()
        self.popen.wait(timeout=WAIT)
        if self._reader.is_alive():
            self._reader.join(timeout=WAIT)
        rest = []
        while (item := self._frames.get(timeout=WAIT)) is not None:
            rest.append(item)
        assert self.popen.stderr is not None
        return rest, self.popen.stderr.read()


def _stderr_lines(process: Process) -> queue.Queue[bytes]:
    """The provider's standard error, line by line; ``b""`` once it closes."""
    stderr = process.popen.stderr
    assert stderr is not None
    lines: queue.Queue[bytes] = queue.Queue()

    def drain() -> None:
        for line in iter(stderr.readline, b""):
            lines.put(line)
        lines.put(b"")

    threading.Thread(target=drain, daemon=True).start()
    return lines


def _wait_for_line(lines: queue.Queue[bytes], marker: bytes) -> None:
    while True:
        line = lines.get(timeout=WAIT)
        assert line, f"the provider exited before it wrote {marker!r}"
        if marker in line:
            return


def test_a_provider_exits_within_a_second_once_its_standard_input_closes() -> None:
    process = Process("probe")
    try:
        process.send(_initialize())
        assert process.reply()["id"] == 1  # the provider is serving
        process.stdin.close()
        assert process.popen.wait(timeout=1.0) == 1  # behaves as if it got exit without shutdown
    finally:
        process.popen.kill()
        process.finish()


def test_end_of_input_exits_within_a_second_while_a_hook_is_blocked(tmp_path: Path) -> None:
    process = Process("blocks")
    lines = _stderr_lines(process)
    try:
        process.send(_initialize(), INITIALIZED, _cli(2, tmp_path, "probe", []))
        assert process.reply()["id"] == 1
        _wait_for_line(lines, b"entered")  # the hook is pending and will never return
        process.stdin.close()
        assert process.popen.wait(timeout=1.0) == 1  # FR-022
    finally:
        process.popen.kill()


def _hook_thread(request_id: int) -> threading.Thread:
    (thread,) = [each for each in threading.enumerate() if each.name == f"hook-{request_id}"]
    return thread


def test_a_hook_that_answers_once_a_bare_exit_has_begun_sends_no_reply(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """``exit`` without ``shutdown`` while two hooks are in flight. The reply queued before ``exit`` is still written,
    though the writer was blocked when ``exit`` came. The hook that answers PASS after ``exit``, as one does while the
    at-exit functions run, sends nothing, so the host fails its request with ``provider-exited`` (spec 010 FR-023)."""
    import benchhand_provider.provider as runtime

    provider, entered, release = Provider("exiting", "0"), threading.Event(), threading.Event()

    @provider.hook("store", "put")
    def put(params: HookParamsBase, ctx: Context) -> HookResultBase:
        return _pass()

    @provider.cli("waits")
    def waits(params: Any, ctx: Context) -> HookResultBase:
        entered.set()
        release.wait(WAIT)
        return _pass()

    write, armed, held, flowing = (
        runtime._Writer._write,
        threading.Event(),
        threading.Event(),
        threading.Event(),
    )

    def holds(writer: Any, data: bytes) -> None:
        if armed.is_set():
            held.set()
            flowing.wait(WAIT)
        write(writer, data)

    monkeypatch.setattr(runtime._Writer, "_write", holds)
    wire = Wire(provider)
    wire.ready()
    armed.set()
    wire.send(_call(2, tmp_path))
    assert held.wait(WAIT)  # the reply to 2 is queued, not yet written
    wire.send(_cli(3, tmp_path, "waits", []))
    assert entered.wait(WAIT)
    wire.send({"jsonrpc": "2.0", "method": "exit"})
    _join(wire._serving, time.monotonic() + WAIT, "the provider didn't stop at exit")
    hook = _hook_thread(3)
    release.set()
    _join(hook, time.monotonic() + WAIT, "the hook didn't return")
    flowing.set()
    wire._stop_writer(time.monotonic() + WAIT)
    wire._stdout.close()
    _join(wire._reading, time.monotonic() + WAIT, "the frame reader didn't stop")

    frames = [wire.frames.get_nowait() for _ in range(wire.frames.qsize())]
    assert [(frame.get("id"), "result" in frame) for frame in frames if "method" not in frame] == [(2, True)]
    assert provider._calls == {}


@pytest.mark.parametrize("raises", ["RuntimeError", "SystemExit", "KeyboardInterrupt"])
@pytest.mark.parametrize("ending", ["end of input", "exit", "framing error"])
def test_the_at_exit_functions_run_before_the_exit_even_after_one_fails(
    tmp_path: Path, ending: str, raises: str
) -> None:
    """Whatever an at-exit function raises, ``SystemExit`` included, the next one runs and the exit status is the
    protocol's."""
    mark = tmp_path / "at-exit"
    process = Process("at-exit", env={**os.environ, "AT_EXIT_FILE": str(mark), "AT_EXIT_RAISES": raises})
    try:
        process.send(_initialize())
        assert process.reply()["id"] == 1
        if ending == "exit":
            process.send({"jsonrpc": "2.0", "method": "exit"})
        elif ending == "framing error":
            process.stdin.write(b"Content-Length: nope\r\n\r\n")
            process.stdin.flush()
        else:
            process.stdin.close()
        assert process.popen.wait(timeout=1.0) == 1
    finally:
        process.popen.kill()
        _, stderr = process.finish()
    assert mark.read_text() == "exited"
    assert b"an at-exit function failed" in stderr


@pytest.mark.parametrize("ending", ["end of input", "exit"])
def test_an_at_exit_function_that_blocks_holds_up_the_exit_only_until_the_deadline(
    tmp_path: Path, ending: str
) -> None:
    """The at-exit functions together have ``AT_EXIT_SECONDS``: one that sleeps far past it doesn't hold up the exit,
    whose status stays the protocol's, and the functions after it don't run. The line that says so is proved with a
    controlled clock below: under load its thread may not get its turn before the exit."""
    mark = tmp_path / "at-exit"
    process = Process("at-exit-late", env={**os.environ, "AT_EXIT_FILE": str(mark)})
    try:
        process.send(_initialize())
        assert process.reply()["id"] == 1
        if ending == "exit":
            process.send({"jsonrpc": "2.0", "method": "exit"})
        else:
            process.stdin.close()
        assert process.popen.wait(timeout=AT_EXIT_SECONDS + EXIT_MARGIN_SECONDS) == 1
    finally:
        process.popen.kill()
        process.finish()
    assert not mark.exists()


def _at_exit_clock(monkeypatch: pytest.MonkeyPatch, caller_after: float) -> list[float]:
    """Give the provider runtime a clock of its own. The calling thread reads 0.0 once, when the at-exit deadline
    is set, then ``caller_after``; every other thread reads the returned list's one value, which the test moves."""
    import benchhand_provider.provider as runtime

    caller, unread, others = threading.current_thread(), [0.0], [0.0]

    def monotonic() -> float:
        if threading.current_thread() is not caller:
            return others[0]
        return unread.pop() if unread else caller_after

    monkeypatch.setattr(runtime, "time", SimpleNamespace(monotonic=monotonic))
    return others


def _join_at_exit_threads() -> None:
    deadline = time.monotonic() + WAIT
    for thread in threading.enumerate():
        if thread.name == "at-exit":
            _join(thread, deadline, "an at-exit thread didn't end")


def test_no_at_exit_function_starts_once_the_cutoff_has_passed(monkeypatch: pytest.MonkeyPatch) -> None:
    """A function that returns just after the at-exit functions' cutoff, ``AT_EXIT_SECONDS`` less the time kept
    for the overdue line, is the last to run: the next would run while the provider no longer waits for it."""
    provider, ran = Provider("at-exit", "0"), list[str]()
    others = _at_exit_clock(monkeypatch, caller_after=0.0)

    @provider.at_exit
    def first() -> None:
        ran.append("first")
        others[0] = AT_EXIT_SECONDS - 0.05  # it returns past the cutoff

    @provider.at_exit
    def second() -> None:
        ran.append("second")

    provider._run_at_exit()
    _join_at_exit_threads()
    assert ran == ["first"]


def test_at_exit_functions_that_run_out_of_time_get_one_line_on_stderr(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    """Once the cutoff passes with a function still running, the provider says so, and runs no further function."""
    provider, ran, release = Provider("at-exit", "0"), list[str](), threading.Event()
    others = _at_exit_clock(monkeypatch, caller_after=AT_EXIT_SECONDS - 0.05)

    @provider.at_exit
    def blocks() -> None:
        release.wait(WAIT)
        others[0] = AT_EXIT_SECONDS - 0.05

    @provider.at_exit
    def after() -> None:
        ran.append("after")

    with caplog.at_level(logging.ERROR, logger="benchhand_provider"):
        provider._run_at_exit()
        release.set()
        _join_at_exit_threads()
    assert [r.getMessage() for r in caplog.records] == [
        f"the at-exit functions ran out of time after {AT_EXIT_SECONDS} s; the provider exits without the rest"
    ]
    assert ran == []


def test_end_of_input_exits_although_the_writer_is_blocked_on_a_host_that_stopped_reading(
    tmp_path: Path,
) -> None:
    process = Process("floods", reading=False)
    lines = _stderr_lines(process)
    try:
        process.send(_initialize(), INITIALIZED, _cli(2, tmp_path, "probe", []))
        # The host reads nothing, so the writer blocks long before the hook is done queuing.
        _wait_for_line(lines, b"flooding")
        process.stdin.close()
        assert process.popen.wait(timeout=1.0) == 1
    finally:
        process.popen.kill()


@pytest.mark.parametrize(
    ("raw", "ends_input"),
    [
        (b"Content-Length: nope\r\n\r\n", False),
        (b"Content-Length: 5\n\n", False),
        (b"X-Other: 1\r\n\r\n", False),
        (b"Content-Length: 50\r\n\r\n{}", True),
    ],
    ids=["length not a number", "header without CRLF", "no Content-Length", "input ends inside a body"],
)
def test_a_malformed_frame_ends_the_provider_within_its_deadline(raw: bytes, ends_input: bool) -> None:
    process = Process("probe")
    try:
        process.send(_initialize())
        assert process.reply()["id"] == 1
        process.stdin.write(raw)
        process.stdin.flush()
        if ends_input:
            process.stdin.close()
        assert process.popen.wait(timeout=WAIT) == 1
    finally:
        process.popen.kill()
        process.finish()


def test_a_failed_initialize_never_lets_a_hook_run(tmp_path: Path) -> None:
    process = Process("huge-init")
    try:
        process.send(_initialize(), INITIALIZED, _cli(2, tmp_path, "probe", []))
        assert _code(process.reply()) == "message-too-large"
        reply = process.reply()
        assert reply["id"] == 2 and _code(reply) == "not-initialized"
    finally:
        process.finish()


def test_a_cli_run_handler_receives_the_command_and_its_args(tmp_path: Path) -> None:
    process = Process("probe")
    try:
        process.send(_initialize(), INITIALIZED, _cli(2, tmp_path, "probe", ["--verbose", "two words"]))
        assert process.reply()["id"] == 1
        reply = process.reply()
        said = json.loads(reply["result"]["coverage"]["reason"])
        assert reply["id"] == 2
        assert said["command"] == "probe"
        assert said["args"] == ["--verbose", "two words"]
        process.send(_cli(3, tmp_path, "missing", []))
        assert _code(process.reply()) == "invalid-params"
    finally:
        process.finish()


def test_stray_output_after_the_guard_never_reaches_the_frame_stream(tmp_path: Path) -> None:
    process = Process("stray")
    process.send(
        _initialize(),
        INITIALIZED,
        _cli(2, tmp_path, "probe", []),
        {"jsonrpc": "2.0", "id": 3, "method": "shutdown"},
    )
    replies = [process.reply() for _ in range(3)]
    process.send({"jsonrpc": "2.0", "method": "exit"})
    out, err = process.finish()
    assert [r["id"] for r in replies] == [1, 2, 3]
    assert out == []  # nothing after the frames: every byte on stdout was a frame
    assert b"stray output at import time" in err and b"stray output from a hook" in err
    assert process.popen.returncode == 0


def test_the_runtime_refuses_to_start_on_native_windows() -> None:
    process = Process("windows")
    out, err = process.finish()
    assert process.popen.returncode != 0
    assert b"benchhand mcp --container" in err
    assert out == []


# The code digest ----------------------------------------------------------------------------------------


def test_the_code_digest_is_computed_once_over_many_requests(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    import benchhand_provider.provider as runtime

    calls: list[tuple[list[Path], str]] = []
    real = runtime.code_digest

    def counting(roots: Any, env_key: str) -> str:
        calls.append((list(roots), env_key))
        return real(roots, env_key)

    monkeypatch.setattr(runtime, "code_digest", counting)
    monkeypatch.setenv("BENCHHAND_ENV_KEY", "key-9")
    code = tmp_path / "code"
    code.mkdir()
    (code / "a.py").write_bytes(b"x")
    provider = Provider("counted", "0", code_roots=[code])

    @provider.hook("store", "put")
    def put(params: HookParamsBase, ctx: Context) -> HookResultBase:
        return _pass()

    wire = Wire(provider)
    wire.ready()
    for request_id in range(2, 8):
        wire.send(_call(request_id, tmp_path))
        assert "result" in wire.until_reply(request_id)[-1]
    assert calls == [([code], "key-9")]


def test_the_initialize_reply_carries_the_code_digest_and_validates(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    monkeypatch.setenv("BENCHHAND_ENV_KEY", "env-1")
    code = tmp_path / "code"
    (code / "a").mkdir(parents=True)
    (code / "b.txt").write_bytes(b"beta")
    (code / "a" / "x.txt").write_bytes(b"alpha")
    provider = Provider("digested", "0", code_roots=[code])

    @provider.hook("store", "put")
    def put(params: HookParamsBase, ctx: Context) -> HookResultBase:
        return _pass()

    wire = Wire(provider)
    wire.send(_initialize())
    reply = wire.until_reply(1)[-1]
    expected = "faa47758763b7bedf9920d53c01d65a10eee821fec2e10777afbf4b6f94fdce0"
    assert reply["result"]["provider"] == {"name": "digested", "version": "0", "codeDigest": expected}
    assert contract.check("InitializeResult", reply["result"]) == []


def test_the_initialize_reply_omits_the_code_digest_when_the_code_cannot_be_covered(tmp_path: Path) -> None:
    code = tmp_path / "code"
    code.mkdir()
    (code / "a.py").write_bytes(b"x")
    (code / "link.py").symlink_to(tmp_path / "gone.py")
    provider = Provider("undigested", "0", code_roots=[code])

    @provider.hook("store", "put")
    def put(params: HookParamsBase, ctx: Context) -> HookResultBase:
        return _pass()

    wire = Wire(provider)
    wire.send(_initialize())
    reply = wire.until_reply(1)[-1]
    assert reply["result"]["provider"] == {"name": "undigested", "version": "0"}
    assert contract.check("InitializeResult", reply["result"]) == []


def _freecad_report() -> RuntimeReport:
    return RuntimeReport.model_validate(
        {
            "name": "freecad",
            "version": "1.0.2",
            "addons": [
                {
                    "url": "https://github.com/shaise/FreeCAD_SheetMetal",
                    "commit": "5c2a6d3e9f0b1a4c7d8e2f3a6b9c0d1e4f5a7b8c",
                }
            ],
        }
    )


def test_the_initialize_reply_carries_the_runtime_report_and_validates(tmp_path: Path) -> None:
    provider = Provider("freecad-like", "0", code_roots=[tmp_path], runtime=_freecad_report())

    @provider.hook("store", "put")
    def put(params: HookParamsBase, ctx: Context) -> HookResultBase:
        return _pass()

    wire = Wire(provider)
    wire.send(_initialize())
    reply = wire.until_reply(1)[-1]
    assert reply["result"]["runtime"] == {
        "name": "freecad",
        "version": "1.0.2",
        "addons": [
            {
                "url": "https://github.com/shaise/FreeCAD_SheetMetal",
                "commit": "5c2a6d3e9f0b1a4c7d8e2f3a6b9c0d1e4f5a7b8c",
            }
        ],
    }
    assert contract.check("InitializeResult", reply["result"]) == []


def test_the_initialize_reply_has_no_runtime_report_when_the_provider_has_none(tmp_path: Path) -> None:
    provider = Provider("plain", "0", code_roots=[tmp_path])

    @provider.hook("store", "put")
    def put(params: HookParamsBase, ctx: Context) -> HookResultBase:
        return _pass()

    wire = Wire(provider)
    wire.send(_initialize())
    reply = wire.until_reply(1)[-1]
    assert "runtime" not in reply["result"]


def test_a_provider_process_digests_the_folder_of_its_script_and_the_host_env_key() -> None:
    from benchhand_provider.digest import code_digest

    env = {**os.environ, "BENCHHAND_ENV_KEY": "from-host"}
    process = Process("probe", env=env)
    process.send(_initialize())
    reply = process.reply()
    process.finish()
    assert reply["result"]["provider"]["codeDigest"] == code_digest([FIXTURE.parent], "from-host")
    assert contract.check("InitializeResult", reply["result"]) == []


# The package ---------------------------------------------------------------------------------------------


def test_the_framing_and_the_validator_load_without_the_rest_of_the_runtime() -> None:
    loaded = "import sys, benchhand_provider.framing, benchhand_provider.contract; print(*sys.modules, sep=chr(10))"
    result = subprocess.run(
        [sys.executable, "-c", loaded], capture_output=True, text=True, check=True, timeout=WAIT
    )
    modules = set(result.stdout.splitlines())
    assert {"benchhand_provider.framing", "benchhand_provider.contract"} <= modules
    rest = {f"benchhand_provider.{name}" for name in ("provider", "context", "errors", "cli")}
    assert modules.isdisjoint(rest)


def test_the_only_runtime_dependencies_are_benchhand_contracts_and_the_json_codec() -> None:
    project = tomllib.loads((PACKAGE / "pyproject.toml").read_text(encoding="utf-8"))["project"]
    assert project["dependencies"] == ["benchhand-contracts", "msgspec>=0.23"]
    assert project["requires-python"] == ">=3.11"
