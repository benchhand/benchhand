# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The requests of a ready connection, with real processes: slots, the queue and its order, ids, notifications, shutdown and exit (FR-010 to FR-013, FR-022, FR-023, FR-075)."""

from __future__ import annotations

import logging
import threading
import time
from collections.abc import Callable
from concurrent.futures import Future
from pathlib import Path
from typing import Any

import benchhand_core.providers.connection as connection_module
import pytest
from benchhand_core.providers import (
    DeadlinePolicy,
    HookRequest,
    ProviderFailure,
)
from job_support import running, wait_until

from .support import (
    KILLED_SECONDS,
    PROTOCOL_SCHEMA,
    WAIT_SECONDS,
    Clock,
    CloseGates,
    Release,
    Session,
    WireLog,
    assert_group_killed,
    cancels,
    export_in,
    hook_ids,
    hook_out_dirs,
    limits,
    own_connection_timers,
    raised_failure,
    request_in,
    short_close_timers,
    two_hooks,
)

# ---- FR-010 to FR-013, FR-022, FR-023, FR-075: the requests of a ready connection

MAX_IN_FLIGHT = 16  # protocol section 8


def test_requests_a_declared_max_in_flight_of_20_breaks_the_schema_and_stops_the_load(
    session: Callable[..., Session],
) -> None:
    # The protocol schema bounds maxInFlight at 16 (`Limits`), and every message is validated against it (FR-009,
    # ADR-0017): a reply above the cap is a protocol violation, not a value to cap. A provider that declares 16
    # gets 16 slots: the next test.
    each = session({**limits(20), "with_child": True})
    with pytest.raises(ProviderFailure) as raised:
        each.connection.start()
    assert raised.value.code == "infra.provider.protocol_violation"
    assert raised.value.pointer == "/limits/maxInFlight"
    assert raised.value.schema_path == f"{PROTOCOL_SCHEMA}#/$defs/Limits/properties/maxInFlight/maximum"
    assert_group_killed(each)


def test_requests_a_17th_concurrent_request_waits_for_a_slot(
    session: Callable[..., Session], release: Release
) -> None:
    each = session(release.config(**limits(16)))
    assert each.connection.start().max_in_flight == MAX_IN_FLIGHT
    futures = [each.connection.call(request_in(n, hold=f"h{n}")) for n in range(17)]
    assert wait_until(lambda: len(hook_ids(each)) == MAX_IN_FLIGHT)
    # a quiet period: no event marks a 17th request wrongly sent, so the absence is watched for
    time.sleep(0.3)
    assert len(hook_ids(each)) == MAX_IN_FLIGHT
    assert not futures[16].done()
    release.release("h0")
    assert wait_until(lambda: len(hook_ids(each)) == MAX_IN_FLIGHT + 1)
    assert hook_out_dirs(each)[-1] == "/project/out/16"
    release.release(*(f"h{n}" for n in range(17)))
    for future in futures:
        assert future.result(timeout=WAIT_SECONDS)["coverage"] == {"status": "pass"}


def test_requests_with_every_slot_taken_and_the_queue_full_the_next_fails_at_once_with_provider_busy_and_nothing_is_sent(
    session: Callable[..., Session], release: Release, monkeypatch: pytest.MonkeyPatch
) -> None:
    own_connection_timers(monkeypatch, queue_length=4)
    each = session(release.config())  # the synthetic provider's maxInFlight is 4
    each.connection.start()
    futures = [each.connection.call(request_in(n, hold=f"h{n}")) for n in range(8)]
    assert wait_until(lambda: len(hook_ids(each)) == 4)
    with pytest.raises(ProviderFailure) as raised:  # returns while every holder is still held
        each.connection.call(request_in(8, hold="h8"))
    assert raised.value.code == "infra.provider.busy"
    assert raised.value.diagnostic == "provider-busy"
    release.release(*(f"h{n}" for n in range(9)))
    for future in futures:
        future.result(timeout=WAIT_SECONDS)
    assert hook_out_dirs(each) == [f"/project/out/{n}" for n in range(8)]  # nothing was sent for the ninth


def test_requests_queued_requests_reach_the_wire_in_the_order_they_queued_though_the_sender_starts_late(
    session: Callable[..., Session], release: Release, monkeypatch: pytest.MonkeyPatch
) -> None:
    # Two slots free at once, so two queued requests hold one each. Every send thread is held at its start until
    # both handoffs are staged, so no timing decides the result: exactly one sender must have been scheduled for
    # the two, and once it runs, it writes the first before the second.
    each = session(release.config(**limits(2)))
    each.connection.start()
    senders: list[threading.Thread] = []
    go = threading.Event()
    thread_start = threading.Thread.start

    def gated_start(self: threading.Thread) -> None:
        if self.name == "provider-send":
            senders.append(self)
            run = self.run
            self.run = lambda: (go.wait(WAIT_SECONDS), run())[1]  # type: ignore[method-assign]
        thread_start(self)

    monkeypatch.setattr(threading.Thread, "start", gated_start)
    try:
        futures = [each.connection.call(request_in(n, hold=f"h{n}")) for n in range(2)]
        futures += [each.connection.call(request_in(n)) for n in (2, 3)]
        assert not senders  # both waited for a slot: nothing was handed off yet
        release.release("h0", "h1")
        for future in futures[:2]:
            future.result(timeout=WAIT_SECONDS)
        admission = each.connection._admission
        assert admission is not None
        assert wait_until(lambda: admission.waiting == 0)  # both waiters hold a slot, so both are handed off
        assert wait_until(lambda: len(senders) >= 1)
        assert not wait_until(lambda: len(senders) > 1, timeout=0.3), "more than one sender was scheduled"
        assert hook_ids(each) == [2, 3]  # nothing of the two queued was sent while the sender waits
    finally:
        go.set()
    for future in futures:
        future.result(timeout=WAIT_SECONDS)
    assert hook_out_dirs(each) == [f"/project/out/{n}" for n in range(4)]
    assert hook_ids(each) == [2, 3, 4, 5]


class BlockedWriter:
    """A hook request whose frame holds the write lock, on a thread of its own, until `unblock()`."""

    def __init__(self, each: Session, wire_log: WireLog, number: int) -> None:
        self.writing, self.go = threading.Event(), threading.Event()
        marker = f'"/project/out/{number}"'.encode()

        def hold(frame: bytes) -> None:
            if marker in frame and not self.writing.is_set():
                self.writing.set()
                self.go.wait(WAIT_SECONDS)

        wire_log.on_frame = hold
        self.futures: list[Future[Any]] = []
        self.failures: list[ProviderFailure] = []

        def call() -> None:
            try:
                self.futures.append(each.connection.call(request_in(number)))
            except ProviderFailure as failure:
                self.failures.append(failure)

        self.thread = threading.Thread(target=call, daemon=True)
        self.thread.start()
        assert self.writing.wait(WAIT_SECONDS)

    def unblock(self) -> None:
        self.go.set()
        self.thread.join(WAIT_SECONDS)
        assert not self.thread.is_alive()


def test_requests_the_callback_of_a_queued_request_that_fails_unsent_can_wait_for_the_request_queued_after_it(
    session: Callable[..., Session], release: Release, wire_log: WireLog, clock: Clock
) -> None:
    # The first queued request takes a slot and times out waiting for the write lock; its callback waits for the
    # second, which takes the slot it freed. The second is sent while the callback still waits. On a clock that
    # moves only when told, the first holds its slot before its deadline: it is there before the clock moves.
    config, declared = two_hooks(release, 2, build=60, export=2)
    each = session(config, declared, deadlines=clock.deadlines)
    each.connection.start()
    held = each.connection.call(request_in(0, hold="h0"))
    writer = BlockedWriter(each, wire_log, 1)
    expiring = each.connection.call(export_in(2, "never"))
    later = each.connection.call(request_in(3))
    waited: list[Any] = []
    expiring.add_done_callback(lambda _: waited.append(later.result(timeout=WAIT_SECONDS)))
    admission = each.connection._admission
    assert admission is not None
    assert admission.waiting == 2  # both queued: the two slots are the held request's and the blocked write's
    release.release("h0")
    assert held.result(timeout=WAIT_SECONDS)["coverage"] == {"status": "pass"}
    assert wait_until(lambda: admission.waiting == 1)  # the expiring request took the freed slot
    assert not expiring.done()  # its deadline is still in the future
    assert clock.armed(2.0)
    clock.advance(2.0)
    failure = raised_failure(expiring, 5.0)
    assert (failure.diagnostic, failure.code) == ("provider-timeout", "infra.provider.timeout")
    writer.unblock()
    assert wait_until(lambda: len(waited) == 1, 5.0), "the callback held back the request it waits for"
    assert waited[0]["coverage"] == {"status": "pass"}
    assert writer.futures[0].result(timeout=WAIT_SECONDS)["coverage"] == {"status": "pass"}
    assert hook_out_dirs(each) == ["/project/out/0", "/project/out/1", "/project/out/3"]


def test_requests_a_queued_request_with_a_slot_whose_deadline_passes_behind_a_blocked_write_fails_at_once(
    session: Callable[..., Session], release: Release, wire_log: WireLog, clock: Clock
) -> None:
    # Two queued requests take a slot each. The first waits for the write lock, which a frame holds; the
    # second's deadline passes behind it. It fails then, and its slot goes to the next waiter. On a clock that
    # moves only when told, both queued requests hold a slot before the deadline, and the second fails when the
    # clock reaches it.
    config, declared = two_hooks(release, 3, build=60, export=2)
    each = session(config, declared, deadlines=clock.deadlines)
    each.connection.start()
    held = [each.connection.call(request_in(n, hold=f"h{n}")) for n in range(2)]
    writer = BlockedWriter(each, wire_log, 2)
    head = each.connection.call(request_in(3))
    expiring = each.connection.call(export_in(4, "never"))
    after = each.connection.call(request_in(5))
    admission = each.connection._admission
    assert admission is not None
    assert (
        admission.waiting == 3
    )  # all three queued: the three slots are the two held and the blocked write's
    release.release("h0", "h1")
    for future in held:
        future.result(timeout=WAIT_SECONDS)
    assert wait_until(
        lambda: admission.waiting == 1
    )  # the head and the expiring request took the freed slots
    assert not head.done()
    assert not expiring.done()  # its deadline is still in the future
    assert clock.armed(2.0)
    clock.advance(2.0)
    failure = raised_failure(expiring, 5.0)
    assert (failure.diagnostic, failure.code) == ("provider-timeout", "infra.provider.timeout")
    assert not head.done()  # it still waits for the write lock, and the expiring request didn't wait for it
    writer.unblock()
    assert head.result(timeout=WAIT_SECONDS)["coverage"] == {"status": "pass"}
    assert after.result(timeout=WAIT_SECONDS)["coverage"] == {"status": "pass"}  # it took the freed slot
    assert hook_out_dirs(each) == [f"/project/out/{n}" for n in (0, 1, 2, 3, 5)]
    assert cancels(each) == []


def test_requests_close_fails_every_queued_request_that_holds_a_slot_and_wasnt_sent_before_it_returns(
    session: Callable[..., Session], release: Release, monkeypatch: pytest.MonkeyPatch, wire_log: WireLog
) -> None:
    short_close_timers(monkeypatch, 0.5, 0.5)
    each = session(release.config(**limits(3)))
    each.connection.start()
    held = [each.connection.call(request_in(n, hold=f"h{n}")) for n in range(2)]
    writer = BlockedWriter(each, wire_log, 2)
    unsent = [each.connection.call(request_in(n)) for n in (3, 4, 5)]  # two take a slot, the third waits
    release.release("h0", "h1")
    for future in held:
        future.result(timeout=WAIT_SECONDS)
    closing = threading.Thread(target=each.connection.close, daemon=True)
    closing.start()
    closing.join(WAIT_SECONDS)
    assert not closing.is_alive()
    for future in unsent:
        assert future.exception(timeout=0).code == "infra.provider.exited"  # type: ignore[union-attr]
    writer.unblock()
    assert [failure.code for failure in writer.failures] == ["infra.provider.exited"]
    assert hook_out_dirs(each) == ["/project/out/0", "/project/out/1"]


def test_requests_a_queued_request_whose_send_thread_cant_start_fails_and_the_next_one_is_sent(
    session: Callable[..., Session], release: Release, monkeypatch: pytest.MonkeyPatch
) -> None:
    each = session(release.config(**limits(1)))
    each.connection.start()
    refusing = [True]

    class RefusingThread(threading.Thread):
        def start(self) -> None:
            if refusing[0] and self.name == "provider-send":
                raise RuntimeError("can't start new thread")
            super().start()

    monkeypatch.setattr(threading, "Thread", RefusingThread)
    first = each.connection.call(request_in(0, hold="h0"))
    stranded = [each.connection.call(request_in(n)) for n in (1, 2)]
    release.release("h0")
    assert first.result(timeout=WAIT_SECONDS)["coverage"] == {"status": "pass"}
    for future in stranded:
        assert raised_failure(future, WAIT_SECONDS).diagnostic == "internal-error"
    refusing[0] = False
    again = each.connection.call(request_in(3, hold="h3"))
    queued = each.connection.call(request_in(4))  # waits for the one slot, which nothing holds back
    release.release("h3")
    assert again.result(timeout=WAIT_SECONDS)["coverage"] == {"status": "pass"}
    assert queued.result(timeout=WAIT_SECONDS)["coverage"] == {"status": "pass"}
    assert hook_out_dirs(each) == ["/project/out/0", "/project/out/3", "/project/out/4"]


def test_requests_a_waiting_request_whose_caller_cancels_leaves_the_queue_and_the_next_waiter_takes_the_free_slot(
    session: Callable[..., Session], release: Release, monkeypatch: pytest.MonkeyPatch
) -> None:
    own_connection_timers(monkeypatch, queue_length=2)
    each = session(release.config())
    each.connection.start()
    held = [each.connection.call(request_in(n, hold=f"h{n}")) for n in range(4)]
    first, second = (each.connection.call(request_in(n, hold=f"h{n}")) for n in (4, 5))
    with pytest.raises(ProviderFailure):  # the queue of 2 is full
        each.connection.call(request_in(6, hold="h6"))
    assert first.cancel()
    third = each.connection.call(request_in(7, hold="h7"))  # the cancelled waiter's place is free at once
    release.release("h0")
    assert wait_until(lambda: "/project/out/5" in hook_out_dirs(each))
    release.release("h1", "h2", "h3", "h4", "h5", "h7")
    for future in (*held, second, third):
        future.result(timeout=WAIT_SECONDS)
    assert first.cancelled()
    assert "/project/out/4" not in hook_out_dirs(each)  # nothing was sent for the cancelled waiter
    assert hook_ids(each) == list(range(2, 8))  # in wire order, and the cancelled waiter used no id
    assert hook_out_dirs(each)[:4] == [f"/project/out/{n}" for n in range(4)]
    assert sorted(hook_out_dirs(each)[4:]) == ["/project/out/5", "/project/out/7"]


def test_requests_close_fails_the_waiting_requests_at_once_and_sends_nothing_for_them(
    session: Callable[..., Session], release: Release, monkeypatch: pytest.MonkeyPatch
) -> None:
    short_close_timers(monkeypatch, 2.0, 0.5)
    each = session(release.config())
    each.connection.start()
    held = [each.connection.call(request_in(n, hold=f"h{n}")) for n in range(4)]
    waiting = each.connection.call(request_in(4, hold="h4"))
    assert wait_until(lambda: len(hook_ids(each)) == 4)
    closing = threading.Thread(target=each.connection.close)
    closing.start()
    with pytest.raises(ProviderFailure) as raised:
        waiting.result(timeout=1.0)  # while close still waits 2 s for a slot for shutdown
    assert raised.value.code == "infra.provider.exited"
    closing.join(WAIT_SECONDS)
    assert not closing.is_alive()
    for future in held:
        with pytest.raises(ProviderFailure):
            future.result(timeout=WAIT_SECONDS)
    assert "/project/out/4" not in hook_out_dirs(each)


def test_requests_ids_count_up_from_1_and_never_repeat_across_50_requests(
    session: Callable[..., Session],
) -> None:
    each = session()
    each.connection.start()
    futures = [each.connection.call(request_in(n)) for n in range(50)]
    for number, future in enumerate(futures):
        assert future.result(timeout=WAIT_SECONDS)["output"]["received"]["outDir"] == f"/project/out/{number}"
    ids = [body["id"] for body in each.bodies() if "id" in body and "method" in body]
    assert ids == list(
        range(1, 52)
    )  # in the order the provider read them: initialize is 1, then the 50 hooks


def test_requests_a_response_to_an_unknown_id_is_logged_and_ignored(
    session: Callable[..., Session], caplog: pytest.LogCaptureFixture
) -> None:
    each = session({"fault": "stray-response"})
    with caplog.at_level(logging.WARNING, logger="benchhand.providers"):
        each.connection.start()
        assert wait_until(
            lambda: "the provider answered request 99, which isn't pending: ignored" in caplog.text
        )
        assert each.connection.call(request_in(0)).result(timeout=WAIT_SECONDS)["coverage"] == {
            "status": "pass"
        }


def test_requests_progress_for_an_unknown_id_and_a_decreasing_fraction_are_dropped_and_the_request_completes(
    session: Callable[..., Session], caplog: pytest.LogCaptureFixture
) -> None:
    def progress(request_id: Any, **fields: Any) -> dict[str, Any]:
        return {"jsonrpc": "2.0", "method": "$/progress", "params": {"id": request_id, **fields}}

    before = [
        progress("@id", fraction=0.5, message="half"),
        progress(4242, fraction=0.6),
        progress("@id", fraction=0.3),
        progress("@id", fraction=0.5),
        progress("@id", stage="packing"),
        progress("@id", fraction=0.9),
    ]
    each = session()
    each.connection.start()
    seen: list[dict[str, Any]] = []
    with caplog.at_level(logging.WARNING, logger="benchhand.providers"):
        future = each.connection.call(request_in(0, before_result=before), progress=seen.append)
        assert future.result(timeout=WAIT_SECONDS)["coverage"] == {"status": "pass"}
        assert wait_until(
            lambda: len(seen) == 4
        )  # progress is delivered off the reader, maybe after the result
    assert [(item.get("fraction"), item.get("stage")) for item in seen] == [
        (0.5, None),
        (0.5, None),
        (None, "packing"),
        (0.9, None),
    ]
    assert seen[0]["id"] == 2
    assert "progress for request 4242, which isn't in flight, is dropped" in caplog.text
    assert "progress of request 2 fell from 0.5 to 0.3: dropped" in caplog.text


def test_requests_log_notifications_reach_the_mcp_sink_only_with_a_client_logging_level(
    session: Callable[..., Session], caplog: pytest.LogCaptureFixture
) -> None:
    def note(level: str, text: str) -> dict[str, Any]:
        return {"jsonrpc": "2.0", "method": "$/log", "params": {"level": level, "message": text}}

    before = [note("debug", "low"), note("error", "h\u00e9llo")]
    sink: list[tuple[str, str]] = []
    each = session(mcp_log=lambda level, text: sink.append((level, text)))
    each.connection.start()
    with caplog.at_level(logging.DEBUG, logger="benchhand.providers"):
        each.connection.call(request_in(0, before_result=before)).result(timeout=WAIT_SECONDS)
    assert sink == []  # no logging level set by the client
    records = [record for record in caplog.records if record.getMessage().startswith("provider synthetic: ")]
    assert [(record.provider_log_level, record.provider_log_bytes) for record in records] == [  # type: ignore[attr-defined]
        ("debug", 3),
        ("error", 6),
    ]
    assert [record.getMessage() for record in records][1] == "provider synthetic: h\u00e9llo"
    each.connection.set_client_log_level("warning")
    each.connection.call(request_in(1, before_result=before)).result(timeout=WAIT_SECONDS)
    assert sink == [("error", "h\u00e9llo")]  # from the level up
    with pytest.raises(ValueError, match="unknown logging level"):
        each.connection.set_client_log_level("loud")


def test_requests_an_unknown_notification_method_is_logged_once_over_three_sends(
    session: Callable[..., Session], caplog: pytest.LogCaptureFixture
) -> None:
    note = {"jsonrpc": "2.0", "method": "x-vendor/note", "params": {}}
    cancel = {"jsonrpc": "2.0", "method": "$/cancelRequest", "params": {"id": 1}}
    each = session({"after_initialized": [note, note, note, cancel, cancel, cancel]})
    with caplog.at_level(logging.WARNING, logger="benchhand.providers"):
        each.connection.start()
        each.connection.call(request_in(0)).result(timeout=WAIT_SECONDS)
    assert caplog.text.count("'x-vendor/note'") == 1
    assert caplog.text.count("'$/cancelRequest'") == 1


def test_requests_a_request_from_the_provider_gets_invalid_request(session: Callable[..., Session]) -> None:
    each = session({"fault": "ask"})
    each.connection.start()
    each.connection.call(request_in(0)).result(timeout=WAIT_SECONDS)
    assert wait_until(lambda: any("error" in body for body in each.bodies()))
    answer = next(body for body in each.bodies() if "error" in body)
    assert answer["id"] == 7
    assert answer["error"]["code"] == -32600
    assert answer["error"]["data"] == {"code": "invalid-request"}


def test_requests_a_request_with_a_relative_path_is_refused_before_it_is_sent(
    session: Callable[..., Session],
) -> None:
    each = session()
    each.connection.start()
    for name in ("projectRoot", "outDir"):
        params = {"projectRoot": "/project", "outDir": "/project/out", "input": {}, name: "relative/dir"}
        with pytest.raises(ProviderFailure) as raised:
            each.connection.call(HookRequest("kernel", "build", params))
        assert raised.value.code == "provider.invalid_params"
        assert raised.value.pointer == f"/{name}"
    assert each.wait_for_methods(2) == ["initialize", "initialized"]
    assert each.connection.call(request_in(0)).result(timeout=WAIT_SECONDS)  # the slots were given back
    assert len(hook_ids(each)) == 1


def test_requests_two_concurrent_requests_cannot_share_an_out_dir(
    session: Callable[..., Session], release: Release
) -> None:
    each = session(release.config())
    each.connection.start()
    first = each.connection.call(request_in(0, hold="a"))
    with pytest.raises(ProviderFailure) as raised:
        each.connection.call(request_in(0, hold="b"))
    assert raised.value.code == "provider.invalid_params"
    assert "/project/out/0" in raised.value.message
    second = each.connection.call(request_in(1, hold="b"))
    release.release("a", "b")
    first.result(timeout=WAIT_SECONDS)
    second.result(timeout=WAIT_SECONDS)
    assert each.connection.call(request_in(0)).result(timeout=WAIT_SECONDS)  # free again once it is answered
    assert hook_out_dirs(each) == ["/project/out/0", "/project/out/1", "/project/out/0"]


def test_requests_a_clean_shutdown_sends_shutdown_then_exit(
    session: Callable[..., Session], monkeypatch: pytest.MonkeyPatch
) -> None:
    own_connection_timers(monkeypatch, shutdown_seconds=60.0)
    each = session()
    each.connection.start()
    each.connection.call(request_in(0)).result(timeout=WAIT_SECONDS)
    ended, raised = threading.Event(), []

    def close() -> None:
        try:
            each.connection.close()
        except BaseException as error:  # handed to the test thread below
            raised.append(error)
        finally:
            ended.set()

    threading.Thread(target=close, daemon=True).start()
    assert ended.wait(WAIT_SECONDS), "close waited for its timer, not for the reply to shutdown"
    assert raised == [], "close raised"
    assert each.wait_for_methods(5) == ["initialize", "initialized", "kernel/build", "shutdown", "exit"]
    assert each.process.wait(WAIT_SECONDS) == 0


def test_requests_the_shutdown_and_exit_timers_default_to_5_s_and_2_s() -> None:
    assert DeadlinePolicy().shutdown_s == 5
    assert connection_module.EXIT_SECONDS == 2.0


def test_requests_a_provider_that_ignores_shutdown_gets_exit_when_the_shutdown_timer_ends_and_its_group_is_killed_when_the_exit_timer_does(
    session: Callable[..., Session], monkeypatch: pytest.MonkeyPatch
) -> None:
    shutdown_seconds, exit_seconds = 0.5, 1.0
    short_close_timers(monkeypatch, shutdown_seconds, exit_seconds)
    each = session({"fault": "ignore-shutdown", "with_child": True})
    each.connection.start()
    child = each.child_pid()
    gates = CloseGates(each, monkeypatch)
    gates.close()
    assert gates.reply.entered.wait(WAIT_SECONDS)  # shutdown is out, and close waits for its reply
    (waited,) = gates.reply.timeouts
    assert waited is not None and 0.0 < waited <= shutdown_seconds  # what is left of the shutdown timer
    assert wait_until(lambda: "shutdown" in each.methods())
    time.sleep(0.1)  # a quiet period: no event marks an exit sent too soon
    assert "exit" not in each.methods()  # the shutdown timer has not run out
    gates.reply.expire()
    assert gates.ended.entered.wait(
        WAIT_SECONDS
    )  # the shutdown timer ran out: exit goes, and close waits for the end
    assert gates.ended.timeouts == [exit_seconds]
    assert wait_until(lambda: "exit" in each.methods())
    assert running(child)  # exit is out and the exit timer has not run out: nothing is killed yet
    assert not each.process.command_exited()
    gates.ended.expire()
    gates.finish()
    assert wait_until(
        lambda: not running(child), KILLED_SECONDS
    )  # the exit timer ran out: the group is killed
    assert each.methods()[-2:] == ["shutdown", "exit"]


def test_requests_an_exit_nobody_asked_for_fails_every_pending_request_with_provider_exited_and_a_tail_of_4_kib(
    session: Callable[..., Session], release: Release, tmp_path: Path
) -> None:
    die = tmp_path / "die"
    each = session(release.config(die=str(die), stderr_bytes=10000))
    each.connection.start()
    futures = [each.connection.call(request_in(n, hold=f"h{n}")) for n in range(6)]  # 4 in flight, 2 waiting
    assert wait_until(lambda: len(hook_ids(each)) == 4)
    die.touch()
    for future in futures:
        with pytest.raises(ProviderFailure) as raised:
            future.result(timeout=KILLED_SECONDS)
        assert raised.value.code == "infra.provider.exited"
        assert raised.value.diagnostic == "provider-exited"
        assert raised.value.stderr_tail == b"x" * 4096
