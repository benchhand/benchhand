# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""Close, ids and completion under concurrency, with real processes: what close sends and fails, the order of the wire and the end of a connection whose frame was cut."""

from __future__ import annotations

import logging
import threading
import time
from collections.abc import Callable
from concurrent.futures import Future
from contextlib import suppress
from typing import Any

import benchhand_core.providers.connection as connection_module
import pytest
from benchhand_core.providers import (
    Connection,
    ProviderFailure,
    wire,
)
from benchhand_provider import contract, framing
from job_support import wait_until

from .support import (
    KILLED_SECONDS,
    WAIT_SECONDS,
    CloseGates,
    Release,
    Session,
    WireLog,
    assert_group_killed,
    hook_ids,
    hook_out_dirs,
    limits,
    raised_failure,
    request_in,
    short_close_timers,
    when_frame_has,
)


def test_close_kills_the_group_within_its_deadlines_while_a_hook_write_blocks_on_a_full_pipe(
    session: Callable[..., Session], monkeypatch: pytest.MonkeyPatch, wire_log: WireLog
) -> None:
    deadlines = short_close_timers(monkeypatch, 1.0, 0.5)
    each = session({"fault": "deaf", "with_child": True})  # reads nothing after initialized
    each.connection.start()
    writing = threading.Event()
    wire_log.on_frame = when_frame_has(b'"kernel/build"', writing)
    failures: list[ProviderFailure] = []

    def call() -> None:
        try:
            each.connection.call(request_in(0, pad="a" * 900_000))  # far past the 64 KiB a pipe holds
        except ProviderFailure as failure:
            failures.append(failure)

    caller = threading.Thread(target=call, daemon=True)
    caller.start()
    assert writing.wait(WAIT_SECONDS)  # the write holds the write lock and can't finish
    closing = threading.Thread(target=each.connection.close, daemon=True)
    closing.start()
    closing.join(deadlines + 5.0)
    assert not closing.is_alive(), "close() waited for a write the provider never reads"
    assert_group_killed(each)
    caller.join(WAIT_SECONDS)  # the kill broke the pipe, so the blocked write ended too
    assert [failure.code for failure in failures] == ["infra.provider.exited"]


def test_close_with_every_slot_taken_for_the_shutdown_timer_skips_shutdown_and_sends_exit(
    session: Callable[..., Session], release: Release, monkeypatch: pytest.MonkeyPatch
) -> None:
    # shutdown would be a fifth pending request on a provider with a maxInFlight of 4 (protocol section 8)
    shutdown_seconds = 1.0
    short_close_timers(monkeypatch, shutdown_seconds, 2.0)
    each = session(release.config())
    each.connection.start()
    held = [each.connection.call(request_in(n, hold=f"h{n}")) for n in range(4)]
    assert wait_until(lambda: len(hook_ids(each)) == 4)
    gates = CloseGates(each, monkeypatch)
    gates.close()
    assert gates.slot.entered.wait(WAIT_SECONDS)  # close waits for a slot, for the shutdown timer
    assert gates.slot.timeouts == [shutdown_seconds]
    assert gates.closing is not None and gates.closing.is_alive()
    assert each.methods() == [
        "initialize",
        "initialized",
        *["kernel/build"] * 4,
    ]  # nothing is sent while it waits
    gates.slot.expire()  # the timer runs out with every slot still taken
    gates.finish()
    assert each.process.wait(WAIT_SECONDS) == 0  # exit was sent, and the provider ended by itself
    assert each.methods() == ["initialize", "initialized", *["kernel/build"] * 4, "exit"]
    assert not gates.reply.entered.is_set()  # no shutdown, so no reply to wait for
    for future in held:
        assert future.exception(WAIT_SECONDS).code == "infra.provider.exited"  # type: ignore[union-attr]


def test_close_sends_shutdown_once_a_slot_frees_within_the_shutdown_timer(
    session: Callable[..., Session], release: Release, monkeypatch: pytest.MonkeyPatch
) -> None:
    # every slot is taken as close begins, and the hook finishes while close waits for a slot: shutdown still goes
    # (FR-022). The slot wait is never expired, so a shutdown that goes is the slot's doing, not the timer's.
    each = session(release.config(**limits(1)))
    each.connection.start()
    held = each.connection.call(request_in(0, hold="h0"))
    assert wait_until(lambda: len(hook_ids(each)) == 1)
    gates = CloseGates(each, monkeypatch)
    gates.close()
    assert gates.slot.entered.wait(WAIT_SECONDS)
    assert each.methods() == ["initialize", "initialized", "kernel/build"]  # the slot is taken: nothing goes
    release.release("h0")
    gates.finish()
    assert not gates.slot.expired.is_set()
    assert each.methods() == ["initialize", "initialized", "kernel/build", "shutdown", "exit"]
    assert held.result(timeout=WAIT_SECONDS)["coverage"] == {"status": "pass"}
    assert each.process.wait(WAIT_SECONDS) == 0


def test_a_callback_that_calls_close_again_doesnt_hold_close_off_its_deadlines(
    session: Callable[..., Session], release: Release, monkeypatch: pytest.MonkeyPatch
) -> None:
    # the waiter fails as close begins and the request in flight as it ends: each callback calls close() again,
    # on the thread that completes the future
    deadlines = short_close_timers(monkeypatch, 1.0, 0.5)
    # The reader join a close falls back on, made far longer than the watchdog below: a close that waits through it
    # for a reader held in a callback can't return in time, whatever the scheduler does.
    monkeypatch.setattr(connection_module, "READER_JOIN_SECONDS", 10 * WAIT_SECONDS)
    each = session(release.config(fault="ignore-shutdown", with_child=True, **limits(1)))
    each.connection.start()
    held = each.connection.call(request_in(0, hold="h0"))
    waiting = each.connection.call(request_in(1))
    called_again: list[str] = []

    def close_again(done: Future[Any]) -> None:
        called_again.append(threading.current_thread().name)
        each.connection.close()

    held.add_done_callback(close_again)
    waiting.add_done_callback(close_again)
    closing = threading.Thread(target=each.connection.close, name="first-close", daemon=True)
    closing.start()
    closing.join(deadlines + 5.0)  # the handshake's own timers, and no reader join on top
    assert not closing.is_alive(), "a callback's close() waited for the close that completed its future"
    assert wait_until(lambda: len(called_again) == 2)
    assert called_again[0] == "first-close"  # the waiter fails on the closing thread, as close begins
    assert waiting.exception(timeout=0).code == "infra.provider.exited"  # type: ignore[union-attr]
    assert held.exception(timeout=0).code == "infra.provider.exited"  # type: ignore[union-attr]
    assert_group_killed(each)


def test_exit_never_overtakes_shutdown_when_a_hook_holds_the_write_lock_past_the_reply_timer(
    session: Callable[..., Session], monkeypatch: pytest.MonkeyPatch, wire_log: WireLog
) -> None:
    shutdown_seconds = 1.0
    short_close_timers(monkeypatch, shutdown_seconds, 3.0)
    each = session()
    each.connection.start()
    hook_writing, exit_encoded, exit_written = threading.Event(), threading.Event(), threading.Event()

    def hold_the_hook(frame: bytes) -> None:
        if b'"exit"' in frame:
            exit_written.set()
        if b'"kernel/build"' in frame and not hook_writing.is_set():
            hook_writing.set()
            # The hook holds the write lock past the reply timer, until exit is on its way (or a while longer).
            exit_encoded.wait(shutdown_seconds + 0.5)
            time.sleep(0.2)  # a deliberate hold: the write lock stays taken a while longer

    wire_log.on_frame = hold_the_hook
    encode = wire.encode

    def noting_exit(message: dict[str, Any], envelope: str, payload: Any) -> bytes:
        if message.get("method") == "exit":
            exit_encoded.set()
        return encode(message, envelope, payload)

    monkeypatch.setattr(wire, "encode", noting_exit)
    transmit = connection_module.Connection._transmit

    def late_shutdown(self: Connection, make: Any, entry: Any) -> None:
        # shutdown reaches the write lock only after exit is written, or 2 s on: the lock's order can't decide
        if entry.method == "shutdown":
            exit_written.wait(shutdown_seconds + 1.0)
        transmit(self, make, entry)

    monkeypatch.setattr(connection_module.Connection, "_transmit", late_shutdown)

    def call() -> None:
        with suppress(
            ProviderFailure
        ):  # refused or failed: what is checked here is the order of the other two
            each.connection.call(request_in(0))

    caller = threading.Thread(target=call)
    caller.start()
    assert hook_writing.wait(WAIT_SECONDS)
    closing = threading.Thread(target=each.connection.close)
    closing.start()
    closing.join(WAIT_SECONDS)
    caller.join(WAIT_SECONDS)
    assert not closing.is_alive()
    assert [name for name in wire_log.methods() if name in ("shutdown", "exit")] == ["shutdown", "exit"]
    assert each.process.wait(WAIT_SECONDS) == 0  # the provider got both, in order, and ended by itself


def test_a_promoted_waiter_registered_as_close_begins_sends_nothing(
    session: Callable[..., Session], release: Release, monkeypatch: pytest.MonkeyPatch
) -> None:
    # the promoted waiter's frame is built, so it would be registered, and close begins before it is written
    short_close_timers(monkeypatch, 2.0, 0.5)
    each = session(release.config(**limits(1)))
    each.connection.start()
    framing_it, go = threading.Event(), threading.Event()
    encode_frame = framing.encode_frame

    def held_encode_frame(body: bytes) -> bytes:
        if threading.current_thread().name == "provider-send" and b'"/project/out/1"' in body:
            framing_it.set()
            go.wait(WAIT_SECONDS)
        return encode_frame(body)

    monkeypatch.setattr(framing, "encode_frame", held_encode_frame)
    first = each.connection.call(request_in(0, hold="h0"))
    promoted = each.connection.call(request_in(1))
    queued = each.connection.call(request_in(2))
    release.release("h0")
    assert framing_it.wait(WAIT_SECONDS)
    closing = threading.Thread(target=each.connection.close)
    closing.start()
    assert queued.exception(timeout=WAIT_SECONDS).code == "infra.provider.exited"  # type: ignore[union-attr]
    go.set()  # close has begun
    closing.join(WAIT_SECONDS)
    assert not closing.is_alive()
    assert hook_out_dirs(each) == ["/project/out/0"]
    assert first.result(timeout=WAIT_SECONDS)["coverage"] == {"status": "pass"}
    assert promoted.exception(timeout=WAIT_SECONDS).code == "infra.provider.exited"  # type: ignore[union-attr]
    assert each.methods()[-2:] == ["shutdown", "exit"]  # its slot came back in time for shutdown


def test_concurrent_sends_reach_the_wire_in_the_order_of_their_ids(
    session: Callable[..., Session], monkeypatch: pytest.MonkeyPatch, wire_log: WireLog
) -> None:
    each = session()
    each.connection.start()
    first_encoding, second_writing = threading.Event(), threading.Event()
    wire_log.on_frame = when_frame_has(b'"/project/out/1"', second_writing)
    encode = wire.encode

    def held_encode(message: dict[str, Any], envelope: str, payload: Any) -> bytes:
        if (message.get("params") or {}).get("outDir") == "/project/out/0":
            first_encoding.set()
            # The first request waits between its id and its write for the second to reach the wire. With ids
            # taken under the write lock the second can't, and the wait runs out.
            second_writing.wait(1.0)
        return encode(message, envelope, payload)

    monkeypatch.setattr(wire, "encode", held_encode)
    futures: dict[int, Future[Any]] = {}
    callers = [
        threading.Thread(target=lambda n=n: futures.update({n: each.connection.call(request_in(n))}))
        for n in (0, 1)
    ]
    callers[0].start()
    assert first_encoding.wait(WAIT_SECONDS)
    callers[1].start()
    for caller in callers:
        caller.join(WAIT_SECONDS)
    for future in futures.values():
        future.result(timeout=WAIT_SECONDS)
    assert hook_ids(each) == [2, 3]  # in the order the provider read them
    assert hook_out_dirs(each) == ["/project/out/0", "/project/out/1"]


def test_a_queued_write_that_fails_as_the_provider_exits_has_one_completer_and_the_end_runs_to_completion(
    session: Callable[..., Session],
    release: Release,
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    die = release.folder.parent / "die"
    each = session(release.config(die=str(die), **limits(1)))
    each.connection.start()
    attempts: list[tuple[Future[Any], str]] = []
    reader_failing = threading.Event()

    class TracedFuture(Future[Any]):
        def set_exception(self, exception: BaseException | None) -> None:
            attempts.append((self, threading.current_thread().name))
            if threading.current_thread().name == "provider-reader":
                # The connection's end has reached this future: let the promotion thread finish first, so both
                # paths reach the future before either completes it.
                reader_failing.set()
                for thread in threading.enumerate():
                    if thread.name == "provider-send":
                        thread.join(WAIT_SECONDS)
            super().set_exception(exception)

    monkeypatch.setattr(connection_module, "Future", TracedFuture)

    write_all = connection_module._write_all

    def broken_pipe_once_the_end_runs(
        stream: Any, data: bytes, start: Callable[[memoryview], memoryview] | None = None
    ) -> None:
        if start is None or b'"/project/out/1"' not in data:
            write_all(stream, data, start)
            return
        start(memoryview(data)[:1])  # one byte out, so the request is registered and the end can reach it
        die.touch()  # the provider exits, and the reader sees its output end
        assert reader_failing.wait(WAIT_SECONDS)
        raise BrokenPipeError

    monkeypatch.setattr(connection_module, "_write_all", broken_pipe_once_the_end_runs)
    first = each.connection.call(request_in(0, hold="h0"))
    queued = each.connection.call(request_in(1))  # waits for the one slot
    with caplog.at_level(logging.ERROR, logger="benchhand.providers"):
        release.release(
            "h0"
        )  # the answer frees the slot, and the queued request is written on its own thread
        assert first.result(timeout=WAIT_SECONDS)["coverage"] == {"status": "pass"}
        assert queued.exception(timeout=KILLED_SECONDS).code == "infra.provider.exited"  # type: ignore[union-attr]
        each.connection.close()
    assert [name for future, name in attempts if future is queued] == ["provider-reader"]
    assert "the host failed to read" not in caplog.text


def cut_after_a_prefix(monkeypatch: pytest.MonkeyPatch, marker: bytes) -> threading.Event:
    """Make the frame of the request whose bytes hold `marker` fail in a way the host didn't expect, once its
    first 16 bytes reached the pipe. The event is set as they go out."""
    write_all = connection_module._write_all
    cut = threading.Event()

    def cutting(stream: Any, data: bytes, start: Callable[[memoryview], memoryview] | None = None) -> None:
        if start is None or marker not in bytes(data) or cut.is_set():
            write_all(stream, data, start)
            return
        start(memoryview(data)[:16])  # a real prefix goes out, and the request is registered
        cut.set()
        raise RuntimeError("the host's own bug")

    monkeypatch.setattr(connection_module, "_write_all", cutting)
    return cut


def test_a_frame_cut_short_ends_the_connection_and_a_callback_that_waits_for_the_cut_request_holds_nothing_back(
    session: Callable[..., Session], release: Release, monkeypatch: pytest.MonkeyPatch
) -> None:
    # One slot. The queued request takes it as the first is answered, and its frame is cut short. The request
    # queued after it has a done callback that waits for it: the end must not complete them in turn on one thread.
    each = session(release.config(**limits(1), with_child=True))
    each.connection.start()
    cut = cut_after_a_prefix(monkeypatch, b'"/project/out/1"')
    first = each.connection.call(request_in(0, hold="h0"))
    cut_request = each.connection.call(request_in(1))
    queued = each.connection.call(request_in(2))
    waited: list[BaseException | None] = []
    queued.add_done_callback(lambda _: waited.append(cut_request.exception(timeout=WAIT_SECONDS)))
    release.release("h0")
    assert first.result(timeout=WAIT_SECONDS)["coverage"] == {"status": "pass"}
    assert cut.wait(WAIT_SECONDS)
    failure = cut_request.exception(timeout=3.0)
    assert isinstance(failure, ProviderFailure)
    assert failure.message == "the host failed to send a request"
    assert queued.exception(timeout=3.0) is failure
    assert wait_until(lambda: len(waited) == 1, 3.0), "the callback held back the request it waits for"
    assert waited[0] is failure
    assert_group_killed(each)
    assert hook_out_dirs(each) == ["/project/out/0"]  # the provider never read the cut frame whole


class CutWindow(logging.Handler):
    """Runs `act` once, on the thread that reports the cut frame, before the connection ends for it."""

    def __init__(self, act: Callable[[], None]) -> None:
        super().__init__()
        self.act = act

    def emit(self, record: logging.LogRecord) -> None:
        if record.getMessage() == "the host failed to send a request":
            self.act()


def test_after_a_frame_is_cut_short_no_request_or_notification_writes_a_byte(
    session: Callable[..., Session], release: Release, monkeypatch: pytest.MonkeyPatch
) -> None:
    # The frame of request 1 is cut short. As the host reports it, before the connection ends, a request is called
    # and a request in flight is cancelled: neither the request nor the `$/cancelRequest` may follow the cut bytes.
    each = session(release.config(**limits(3)))
    each.connection.start()
    in_flight = each.connection.call(request_in(0, hold="never"))
    assert wait_until(lambda: hook_out_dirs(each) == ["/project/out/0"])
    cut_after_a_prefix(monkeypatch, b'"/project/out/1"')
    tried: list[bytes] = []
    traced = connection_module._write_all

    def tracing(stream: Any, data: bytes, start: Callable[[memoryview], memoryview] | None = None) -> None:
        tried.append(bytes(data))
        traced(stream, data, start)

    monkeypatch.setattr(connection_module, "_write_all", tracing)
    refused: list[BaseException] = []

    def in_the_window() -> None:
        try:
            each.connection.call(request_in(9))
        except ProviderFailure as failure:
            refused.append(failure)
        assert each.connection.cancel(in_flight)
        wait_until(lambda: len(tried) > 1, 0.5)  # a `$/cancelRequest` would be written by now

    window = CutWindow(in_the_window)
    logging.getLogger(connection_module.log.name).addHandler(window)
    try:
        with pytest.raises(ProviderFailure, match="the host failed to send a request"):
            each.connection.call(request_in(1))
    finally:
        logging.getLogger(connection_module.log.name).removeHandler(window)
    assert len(refused) == 1
    assert len(tried) == 1, [frame[:120] for frame in tried]  # the cut frame, and nothing after it
    assert b'"/project/out/1"' in tried[0]
    raised_failure(in_flight)


def test_after_a_frame_is_cut_short_a_request_from_the_provider_gets_no_answer_and_no_second_end(
    session: Callable[..., Session], release: Release, monkeypatch: pytest.MonkeyPatch
) -> None:
    # As the host reports the cut frame, before the connection ends for it, a request of the provider is read.
    # Its answer is skipped under the write lock: the end the cut began stays the only one, with its own failure.
    each = session(release.config(**limits(2)))
    each.connection.start()
    cut_after_a_prefix(monkeypatch, b'"/project/out/1"')
    tried: list[bytes] = []
    traced = connection_module._write_all

    def tracing(stream: Any, data: bytes, start: Callable[[memoryview], memoryview] | None = None) -> None:
        tried.append(bytes(data))
        traced(stream, data, start)

    monkeypatch.setattr(connection_module, "_write_all", tracing)
    asked = {"jsonrpc": "2.0", "id": 77, "method": "tools/list"}

    def in_the_window() -> None:
        each.connection._dispatch(asked, framing.dumps(asked))

    window = CutWindow(in_the_window)
    logging.getLogger(connection_module.log.name).addHandler(window)
    try:
        with pytest.raises(ProviderFailure, match="the host failed to send a request"):
            each.connection.call(request_in(1))
    finally:
        logging.getLogger(connection_module.log.name).removeHandler(window)
    assert len(tried) == 1, [frame[:120] for frame in tried]  # the cut frame, and no answer after it


def test_a_second_close_waits_for_the_first_and_the_handshake_runs_to_exit(
    session: Callable[..., Session], monkeypatch: pytest.MonkeyPatch, wire_log: WireLog
) -> None:
    each = session({"fault": "ignore-shutdown", "with_child": True})
    each.connection.start()
    order: list[str] = []  # appended to by the test and by the second close, in the order things happen
    shutdown_written = threading.Event()

    def on_frame(frame: bytes) -> None:
        if b'"shutdown"' in frame:
            shutdown_written.set()
        if b'"exit"' in frame:
            order.append("exit written")

    wire_log.on_frame = on_frame
    gates = CloseGates(each, monkeypatch)

    def second_close() -> None:
        each.connection.close()
        order.append("second close returned")

    gates.close()
    assert gates.reply.entered.wait(WAIT_SECONDS)  # the first close waits for the reply to shutdown
    assert shutdown_written.wait(WAIT_SECONDS)
    second = threading.Thread(target=second_close)
    second.start()
    assert order == []  # the second is behind the first: no exit, and it hasn't returned
    gates.reply.expire()
    assert gates.ended.entered.wait(
        WAIT_SECONDS
    )  # exit went, and the first close waits for the provider to end
    assert wait_until(lambda: order == ["exit written"])
    order.append("group wait expired")
    gates.ended.expire()
    gates.finish()
    second.join(WAIT_SECONDS)
    assert not second.is_alive()
    # it returned only once the handshake had ended
    assert order == ["exit written", "group wait expired", "second close returned"]
    assert each.methods()[-2:] == ["shutdown", "exit"]
    assert_group_killed(each)


def test_a_waiter_promoted_as_close_begins_sends_nothing(
    session: Callable[..., Session], release: Release, monkeypatch: pytest.MonkeyPatch, wire_log: WireLog
) -> None:
    short_close_timers(monkeypatch, 2.0, 0.5)
    each = session(release.config(fault="ignore-shutdown", **limits(1)))
    each.connection.start()
    promoted, go = threading.Event(), threading.Event()
    hook_method = contract.hook_method

    def held_hook_method(kind: str, hook_id: str) -> str:
        if threading.current_thread().name == "provider-send" and not promoted.is_set():
            promoted.set()  # the waiter holds the slot and is on its way to the wire
            go.wait(WAIT_SECONDS)
        return hook_method(kind, hook_id)

    monkeypatch.setattr(contract, "hook_method", held_hook_method)
    first = each.connection.call(request_in(0, hold="h0"))
    waiting = each.connection.call(request_in(1))
    release.release("h0")
    assert promoted.wait(WAIT_SECONDS)
    closing_written = threading.Event()
    wire_log.on_frame = lambda frame: (
        closing_written.set() if b'"shutdown"' in frame or b'"exit"' in frame else None
    )
    closing = threading.Thread(target=each.connection.close)
    closing.start()
    assert closing_written.wait(WAIT_SECONDS)
    go.set()
    closing.join(WAIT_SECONDS)
    assert not closing.is_alive()
    assert first.result(timeout=WAIT_SECONDS)["coverage"] == {"status": "pass"}
    assert waiting.exception(timeout=WAIT_SECONDS).code == "infra.provider.exited"  # type: ignore[union-attr]
    methods = wire_log.methods()
    since_close = methods[next(i for i, name in enumerate(methods) if name in ("shutdown", "exit")) :]
    assert "kernel/build" not in since_close
    assert hook_out_dirs(each) == ["/project/out/0"]


def test_a_queued_request_sends_the_params_it_was_called_with(
    session: Callable[..., Session], release: Release
) -> None:
    each = session(release.config(**limits(1)))
    each.connection.start()
    first = each.connection.call(request_in(0, hold="h0"))
    request = request_in(1)
    queued = each.connection.call(request)  # waits for the one slot
    request.params["outDir"] = "/project/out/0"  # the live request's outDir
    request.params["input"]["late"] = True
    release.release("h0")
    first.result(timeout=WAIT_SECONDS)
    received = queued.result(timeout=WAIT_SECONDS)["output"]["received"]
    assert received == {"projectRoot": "/project", "outDir": "/project/out/1", "input": {}}
    assert hook_out_dirs(each) == ["/project/out/0", "/project/out/1"]
