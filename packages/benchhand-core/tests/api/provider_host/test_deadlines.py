# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""Deadlines, cancel, grace and kill, with real processes (FR-019 to FR-021, FR-023, FR-064)."""

from __future__ import annotations

import subprocess
import threading
import time
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any

import benchhand_core.providers.connection as connection_module
import benchhand_core.providers.deadlines as deadlines_module
import pytest
from benchhand_core.providers import (
    Connection,
    DeadlinePolicy,
    Deadlines,
    HookRequest,
    ProviderFailure,
    SettingsRefused,
)
from benchhand_core.providers.diagnostics import DISPLACED_BY
from deadline_support import load_policy
from job_support import running, wait_until

from .support import (
    GRACE,
    HANG_INITIALIZE_SECONDS,
    KILLED_SECONDS,
    WAIT_SECONDS,
    Clock,
    Release,
    Session,
    WireLog,
    assert_group_killed,
    cancels,
    export_in,
    manifest,
    raised_failure,
    request_in,
    short_close_timers,
    two_hooks,
    when_frame_has,
)


def test_timeout_a_hung_hook_gets_a_cancel_at_its_deadline_and_provider_timeout_after_the_grace_with_the_whole_group_gone(
    session: Callable[..., Session], release: Release, clock: Clock
) -> None:
    """The oracle `test_process_lifecycle.py:174`: a timeout ends the whole family before it reports."""
    each = session(
        release.config(with_child=True), manifest(timeouts={"kernel/build": 1}), deadlines=clock.deadlines
    )
    each.connection.start()
    future = each.connection.call(request_in(1, hold="never"))
    assert wait_until(lambda: "kernel/build" in each.methods())
    assert clock.armed(1.0)  # the hook's deadline
    clock.advance(1.0)
    assert wait_until(lambda: cancels(each) == [2], KILLED_SECONDS), (
        each.methods()
    )  # initialize is 1, the hook 2
    assert clock.armed(GRACE)
    clock.advance(GRACE)
    failure = raised_failure(future)
    assert (failure.diagnostic, failure.code) == ("provider-timeout", "infra.provider.timeout")
    assert each.process.wait(0) != 0  # the group was gone before the failure was reported
    assert wait_until(lambda: not running(each.child_pid()), KILLED_SECONDS), "the provider's child lived"


def test_cancel_a_provider_that_honours_the_cancel_ends_the_request_cancelled_and_stays_up(
    session: Callable[..., Session], release: Release, clock: Clock
) -> None:
    each = session(release.config(), deadlines=clock.deadlines)
    each.connection.start()
    future = each.connection.call(request_in(1, hold="never", on_cancel="cancelled"))
    assert wait_until(lambda: "kernel/build" in each.methods())
    assert each.connection.cancel(future)
    failure = raised_failure(
        future
    )  # on a clock that never moves: the provider's answer, not the grace's end
    assert (failure.diagnostic, failure.code) == ("request-cancelled", "provider.request_cancelled")
    assert cancels(each) == [2]
    with pytest.raises(subprocess.TimeoutExpired):
        each.process.wait(0.3)  # the provider was not killed
    release.release("again")
    assert each.connection.call(request_in(2, hold="again")).result(timeout=WAIT_SECONDS)["coverage"] == {
        "status": "pass"
    }


def test_cancel_a_provider_that_cannot_stop_is_killed_when_the_grace_ends_and_the_request_ends_cancelled(
    session: Callable[..., Session], release: Release, clock: Clock
) -> None:
    each = session(release.config(with_child=True), deadlines=clock.deadlines)
    each.connection.start()
    future = each.connection.call(request_in(1, hold="never"))
    assert wait_until(lambda: "kernel/build" in each.methods())
    assert each.connection.cancel(future)
    assert wait_until(lambda: cancels(each) == [2], KILLED_SECONDS), each.methods()
    assert clock.armed(GRACE)
    clock.advance(GRACE)
    failure = raised_failure(future)
    assert (failure.diagnostic, failure.code) == ("request-cancelled", "provider.request_cancelled")
    assert each.process.wait(0) != 0
    assert wait_until(lambda: not running(each.child_pid()), KILLED_SECONDS)


def test_cancel_a_request_that_waits_for_a_slot_leaves_the_queue_and_nothing_is_sent_for_it(
    session: Callable[..., Session], release: Release
) -> None:
    config, declared = two_hooks(release, 1)
    each = session(config, declared)
    each.connection.start()
    holder = each.connection.call(request_in(1, hold="h1"))
    waiting = each.connection.call(export_in(2, "h2"))
    assert each.connection.cancel(waiting)
    assert waiting.cancelled()
    release.release("h1", "h2")
    holder.result(timeout=WAIT_SECONDS)
    # a quiet period: no event marks a request that was wrongly sent, so the absence is watched for
    time.sleep(0.3)
    assert "kernel/export" not in each.methods()
    assert cancels(each) == []


def test_timeout_a_request_queued_behind_a_full_max_in_flight_whose_deadline_passes_is_failed_unsent(
    session: Callable[..., Session], release: Release, clock: Clock
) -> None:
    config, declared = two_hooks(release, 1, build=60, export=1)
    each = session(config, declared, deadlines=clock.deadlines)
    each.connection.start()
    holder = each.connection.call(request_in(1, hold="h1"))
    waiting = each.connection.call(export_in(2, "h2"))
    clock.advance(0.9)
    settle()
    assert not waiting.done()
    clock.advance(0.2)
    failure = raised_failure(waiting, 5.0)
    assert (failure.diagnostic, failure.code) == ("provider-timeout", "infra.provider.timeout")
    release.release("h1", "h2")
    assert holder.result(timeout=WAIT_SECONDS)["coverage"] == {"status": "pass"}  # the holder is untouched
    time.sleep(0.3)  # a quiet period, as above
    assert each.methods() == ["initialize", "initialized", "kernel/build"]  # no export, no cancel
    assert cancels(each) == []


def test_timeout_a_deadline_that_passes_before_the_request_is_written_fails_it_unsent(
    session: Callable[..., Session], monkeypatch: pytest.MonkeyPatch
) -> None:
    each = session({}, manifest(timeouts={"kernel/build": 1}))
    each.connection.start()
    transmit = connection_module.Connection._transmit

    def late(self: Connection, make: Callable[[int], dict[str, Any]], entry: Any) -> None:
        if entry.hook:
            # the host is slow to write: the deadline passes with a slot held, before any byte
            time.sleep(1.5)  # a deliberate stall past the 1 s deadline of the real timers
        transmit(self, make, entry)

    monkeypatch.setattr(connection_module.Connection, "_transmit", late)
    with pytest.raises(ProviderFailure) as raised:  # a request that couldn't be sent is raised by the call
        each.connection.call(request_in(1))
    assert (raised.value.diagnostic, raised.value.code) == ("provider-timeout", "infra.provider.timeout")
    time.sleep(0.3)  # a quiet period, as above
    assert each.methods() == ["initialize", "initialized"]  # nothing was sent, not even a cancel


def settle() -> None:
    """Give the scheduler's thread time to run a timer that was wrongly due, before a test asserts that it did not."""
    time.sleep(0.1)  # a quiet period, as above


def test_timeout_the_slot_wait_counts_against_the_deadline_from_the_call(
    session: Callable[..., Session], release: Release
) -> None:
    # On a clock that moves only when told: the export is called at 0 with a deadline of 1 s and gets its slot
    # at 0.6. At 1.1 the deadline from the call has passed; one restarted at the send would be due at 1.6.
    clock = Clock()
    config, declared = two_hooks(release, 1, build=60, export=1)
    each = session(config, declared, deadlines=clock.deadlines)
    each.connection.start()
    holder = each.connection.call(request_in(1, hold="h1"))
    waiting = each.connection.call(export_in(2, "never"))
    clock.advance(0.6)
    release.release("h1")
    holder.result(timeout=WAIT_SECONDS)
    assert wait_until(lambda: "kernel/export" in each.methods()), each.methods()  # sent at 0.6
    time.sleep(0.3)  # a quiet period, as above
    assert cancels(each) == []  # its deadline isn't due yet
    clock.advance(0.5)
    assert wait_until(lambda: cancels(each) == [3], 4.0), each.methods()  # at 1.1, the deadline from the call
    clock.advance(GRACE)
    failure = raised_failure(waiting)
    assert (failure.diagnostic, failure.code) == ("provider-timeout", "infra.provider.timeout")


def test_timeout_a_request_whose_frame_still_blocks_when_the_grace_kill_comes_ends_with_provider_timeout(
    session: Callable[..., Session], wire_log: WireLog, clock: Clock
) -> None:
    # The request's first bytes went out, and the rest of its frame holds the write lock on a provider that
    # reads nothing: its cancel waits behind it, the grace runs out and the kill breaks the pipe under the write.
    # On a clock that moves only when told: nothing is failed or killed before the deadline, and the kill waits for
    # the grace that follows it.
    each = session(
        {"fault": "deaf", "with_child": True},
        manifest(timeouts={"kernel/build": 1}),
        deadlines=clock.deadlines,
    )
    each.connection.start()
    writing = threading.Event()
    wire_log.on_frame = when_frame_has(b'"kernel/build"', writing)
    raised: list[ProviderFailure] = []

    def call() -> None:
        try:
            each.connection.call(request_in(0, pad="a" * 900_000))  # far past the 64 KiB a pipe holds
        except ProviderFailure as failure:
            raised.append(failure)

    caller = threading.Thread(target=call, daemon=True)
    caller.start()
    assert writing.wait(WAIT_SECONDS)
    assert clock.armed(1.0)  # the request's deadline
    assert (
        raised == [] and not each.process.command_exited()
    )  # the deadline is in the future: no failure, no kill
    clock.advance(1.0)
    assert clock.armed(GRACE)  # the deadline passed, and the cancel waits behind the blocked frame
    assert (
        raised == [] and not each.process.command_exited()
    )  # the grace has not run out: no failure, no kill
    assert caller.is_alive()
    clock.advance(GRACE)
    caller.join(KILLED_SECONDS)
    assert not caller.is_alive(), "the blocked write outlived the kill"
    assert [(failure.diagnostic, failure.code) for failure in raised] == [
        ("provider-timeout", "infra.provider.timeout")
    ]  # its own outcome, not the provider-exited of the broken pipe
    assert_group_killed(each)


def test_timeout_a_request_that_waits_for_the_write_lock_behind_a_blocked_frame_fails_unsent_at_its_deadline(
    session: Callable[..., Session],
    release: Release,
    monkeypatch: pytest.MonkeyPatch,
    wire_log: WireLog,
    clock: Clock,
) -> None:
    short_close_timers(monkeypatch, 0.5, 0.5)
    config, declared = two_hooks(release, 4, build=60, export=1)
    each = session({**config, "fault": "deaf", "with_child": True}, declared, deadlines=clock.deadlines)
    each.connection.start()
    writing = threading.Event()
    wire_log.on_frame = when_frame_has(b'"kernel/build"', writing)
    raised: dict[str, ProviderFailure] = {}

    def call(name: str, request: HookRequest) -> None:
        try:
            each.connection.call(request)
        except ProviderFailure as failure:
            raised[name] = failure

    blocking = threading.Thread(target=call, args=("build", request_in(0, pad="a" * 900_000)), daemon=True)
    blocking.start()
    assert writing.wait(
        WAIT_SECONDS
    )  # the build's partial frame holds the write lock, its deadline 60 s away
    waiting = threading.Thread(target=call, args=("export", export_in(1, "never")), daemon=True)
    waiting.start()
    assert clock.armed(1.0)  # the export's deadline, which it waits behind the frame for
    assert (
        waiting.is_alive() and "export" not in raised
    )  # the deadline is in the future: it is refused by no one
    clock.advance(1.0)
    waiting.join(WAIT_SECONDS)
    assert not waiting.is_alive(), "the export waited for the write lock past its deadline"
    assert (raised["export"].diagnostic, raised["export"].code) == (
        "provider-timeout",
        "infra.provider.timeout",
    )
    assert wire_log.methods() == ["initialize", "initialized", "kernel/build"]  # no export, no cancel
    assert blocking.is_alive()  # the build is untouched: the provider wasn't killed for the export
    assert not each.process.command_exited()
    each.connection.close()
    blocking.join(WAIT_SECONDS)
    assert raised["build"].diagnostic == "provider-exited"


def test_cancel_a_slow_progress_callback_doesnt_hold_off_the_reply_to_the_cancel_and_nothing_is_killed(
    session: Callable[..., Session], release: Release, monkeypatch: pytest.MonkeyPatch
) -> None:
    grace = 0.5
    monkeypatch.setattr(deadlines_module, "CANCEL_GRACE_SECONDS", grace)
    each = session(release.config())
    each.connection.start()
    entered = threading.Event()

    def slow(_: dict[str, Any]) -> None:
        entered.set()
        time.sleep(grace + 1.0)  # a deliberate stall past the grace: the callback outlasts the cancel's timer

    progress = {"jsonrpc": "2.0", "method": "$/progress", "params": {"id": "@id", "fraction": 0.1}}
    request = request_in(1, hold="never", on_cancel="cancelled", before_result=[progress])
    future = each.connection.call(request, progress=slow)
    assert entered.wait(WAIT_SECONDS)
    assert each.connection.cancel(future)
    failure = raised_failure(future, grace + 0.5)  # before the callback returns
    assert (failure.diagnostic, failure.message) == ("request-cancelled", "stopped")  # the provider's answer
    assert cancels(each) == [2]
    with pytest.raises(subprocess.TimeoutExpired):
        each.process.wait(grace + 1.5)  # past the grace and the callback: the provider was not killed
    release.release("again")
    assert each.connection.call(request_in(2, hold="again")).result(timeout=WAIT_SECONDS)["coverage"] == {
        "status": "pass"
    }


def test_timeout_callbacks_of_the_timed_out_and_the_displaced_request_that_wait_for_each_other_hold_off_neither(
    session: Callable[..., Session], release: Release, clock: Clock
) -> None:
    config, declared = two_hooks(release, 4, build=60, export=1)
    each = session(config, declared, deadlines=clock.deadlines)
    each.connection.start()
    other = each.connection.call(request_in(1, hold="never"))
    hung = each.connection.call(export_in(2, "never"))
    waited: list[BaseException | None] = []
    other.add_done_callback(lambda _: waited.append(hung.exception(timeout=WAIT_SECONDS)))
    hung.add_done_callback(lambda _: waited.append(other.exception(timeout=WAIT_SECONDS)))
    assert wait_until(lambda: "kernel/export" in each.methods()), each.methods()
    assert clock.armed(1.0)  # the export's deadline
    clock.advance(1.0)
    assert wait_until(lambda: cancels(each) == [3], KILLED_SECONDS), each.methods()
    assert clock.armed(GRACE)
    assert not hung.done() and not other.done()  # the grace has not run out: nothing is failed
    clock.advance(GRACE)
    own = raised_failure(hung)
    assert (own.diagnostic, own.code) == ("provider-timeout", "infra.provider.timeout")
    displaced = raised_failure(other, 1.0)
    assert (displaced.diagnostic, displaced.code) == ("provider-exited", "infra.provider.exited")
    assert wait_until(
        lambda: len(waited) == 2, KILLED_SECONDS
    )  # each callback got the other's failure, and none held
    assert sorted(type(failure).__name__ for failure in waited) == ["ProviderFailure", "ProviderFailure"]


def test_timeout_a_reply_that_arrives_during_the_grace_is_kept(
    session: Callable[..., Session], release: Release, clock: Clock
) -> None:
    each = session(release.config(), manifest(timeouts={"kernel/build": 1}), deadlines=clock.deadlines)
    each.connection.start()
    future = each.connection.call(request_in(1, hold="never", on_cancel="result", cancel_delay=0.2))
    assert wait_until(lambda: "kernel/build" in each.methods())
    clock.advance(1.1)  # the deadline: the cancel goes out, and the reply comes during the grace
    result = future.result(timeout=WAIT_SECONDS)
    assert result["coverage"] == {"status": "pass"}
    assert cancels(each) == [2]
    clock.advance(GRACE)  # past the end of the grace
    settle()
    with pytest.raises(subprocess.TimeoutExpired):
        each.process.wait(0.1)  # the provider was not killed after its reply


def test_timeout_a_second_in_flight_request_on_the_killed_provider_fails_provider_exited(
    session: Callable[..., Session], release: Release, clock: Clock
) -> None:
    config, declared = two_hooks(release, 4, build=60, export=1)
    each = session(config, declared, deadlines=clock.deadlines)
    each.connection.start()
    other = each.connection.call(request_in(1, hold="never"))
    hung = each.connection.call(export_in(2, "never"))
    assert wait_until(lambda: "kernel/export" in each.methods()), each.methods()
    assert clock.armed(1.0)  # the export's deadline
    clock.advance(1.0)
    assert wait_until(lambda: cancels(each) == [3], KILLED_SECONDS), each.methods()
    assert clock.armed(GRACE)
    clock.advance(GRACE)
    own = raised_failure(hung)
    assert (own.diagnostic, own.code) == ("provider-timeout", "infra.provider.timeout")
    displaced = raised_failure(other, 1.0)
    assert (displaced.diagnostic, displaced.code) == ("provider-exited", "infra.provider.exited")
    # bead bhn-y8hlu: the displaced request says it was displaced, and by which request, so its caller sends it
    # again; the timed-out one doesn't
    assert (displaced.detail, DISPLACED_BY in (own.detail or {})) == ({DISPLACED_BY: 3}, False)


def test_timeout_a_provider_seen_exiting_by_itself_before_the_grace_kill_displaces_no_request(
    session: Callable[..., Session], release: Release, clock: Clock, monkeypatch: pytest.MonkeyPatch
) -> None:
    """PR #1805 review r1 (P2): when the supervisor already saw the provider exit by itself as a request's cancel
    grace runs out, the other request fails ``provider-exited`` as on a crash, with no displacement mark, so its
    caller doesn't send it again (at ed83b73ee it kept ``displaced_by``)."""
    config, declared = two_hooks(release, 4, build=60, export=1)
    each = session(config, declared, deadlines=clock.deadlines)
    each.connection.start()
    other = each.connection.call(request_in(1, hold="never"))
    hung = each.connection.call(export_in(2, "never"))
    assert wait_until(lambda: "kernel/export" in each.methods()), each.methods()
    assert clock.armed(1.0)
    clock.advance(1.0)
    assert wait_until(lambda: cancels(each) == [3], KILLED_SECONDS), each.methods()
    assert clock.armed(GRACE)
    monkeypatch.setattr(each.connection, "_exited", lambda: True)  # the supervisor saw it exit first
    clock.advance(GRACE)
    raised_failure(hung)
    crashed = raised_failure(other, 1.0)

    assert (crashed.diagnostic, DISPLACED_BY in (crashed.detail or {})) == ("provider-exited", False), (
        crashed.detail
    )


def test_timeout_a_provider_whose_progress_callback_blocks_is_still_killed_on_time(
    session: Callable[..., Session], release: Release, clock: Clock
) -> None:
    each = session(release.config(), manifest(timeouts={"kernel/build": 1}), deadlines=clock.deadlines)
    each.connection.start()
    entered, unblock = threading.Event(), threading.Event()

    def blocked(_: dict[str, Any]) -> None:
        entered.set()
        unblock.wait(60.0)

    progress = {"jsonrpc": "2.0", "method": "$/progress", "params": {"id": "@id", "fraction": 0.1}}
    future = each.connection.call(request_in(1, hold="never", before_result=[progress]), progress=blocked)
    try:
        assert entered.wait(WAIT_SECONDS)  # the callback is stuck
        assert clock.armed(1.0)
        clock.advance(1.0)
        assert wait_until(lambda: cancels(each) == [2], KILLED_SECONDS)  # out though the reader was stuck
        assert clock.armed(GRACE)
        clock.advance(GRACE)
        failure = raised_failure(future)
        assert failure.diagnostic == "provider-timeout"
        assert each.process.wait(0) != 0
    finally:
        unblock.set()


def test_timeout_progress_does_not_extend_a_deadline(
    session: Callable[..., Session], release: Release, clock: Clock
) -> None:
    each = session(release.config(), manifest(timeouts={"kernel/build": 1}), deadlines=clock.deadlines)
    each.connection.start()
    seen: list[float] = []
    future = each.connection.call(
        request_in(1, hold="never", ticks=True), progress=lambda params: seen.append(params["fraction"])
    )
    assert wait_until(lambda: len(seen) >= 1)
    clock.advance(0.5)
    before = len(seen)
    assert wait_until(lambda: len(seen) >= before + 2)  # progress kept coming after the clock moved
    assert cancels(each) == []
    clock.advance(0.6)  # the original deadline, not one restarted by a progress message
    assert wait_until(lambda: cancels(each) == [2], KILLED_SECONDS)
    clock.advance(GRACE)
    assert raised_failure(future).diagnostic == "provider-timeout"


def test_timeout_an_answered_request_is_never_cancelled_after_its_deadline(
    session: Callable[..., Session], clock: Clock
) -> None:
    each = session({}, manifest(timeouts={"kernel/build": 1}), deadlines=clock.deadlines)
    each.connection.start()
    each.connection.call(request_in(1)).result(timeout=WAIT_SECONDS)
    clock.advance(1.6)  # past the deadline
    settle()
    assert cancels(each) == []
    with pytest.raises(subprocess.TimeoutExpired):
        each.process.wait(0.1)


def test_timeout_a_malformed_providers_timeouts_override_refuses_the_call_and_sends_nothing(
    session: Callable[..., Session], tmp_path: Path
) -> None:
    policy = load_policy(tmp_path, user='[providers.timeouts]\n"kernel/build" = "soon"\n')
    each = session({}, deadlines=Deadlines(policy), initialize_seconds=30.0)
    each.connection.start()
    with pytest.raises(SettingsRefused) as raised:
        each.connection.call(request_in(1))  # not the class default of 300 s
    assert raised.value.code == "settings.invalid_value"
    assert "soon" not in raised.value.message
    time.sleep(0.2)  # a quiet period, as above
    assert each.methods() == ["initialize", "initialized"]


def test_timeout_an_override_over_its_class_ceiling_refuses_the_call_and_sends_nothing(
    session: Callable[..., Session], tmp_path: Path
) -> None:
    policy = load_policy(tmp_path, project='[providers.timeouts]\n"synthetic:kernel/build" = 4801\n')
    each = session({}, deadlines=Deadlines(policy), initialize_seconds=30.0)
    each.connection.start()
    with pytest.raises(SettingsRefused) as raised:
        each.connection.call(request_in(1))
    assert raised.value.code == "settings.limit_out_of_range"
    time.sleep(0.2)  # a quiet period, as above
    assert each.methods() == ["initialize", "initialized"]


def test_timeout_the_deadline_of_an_override_applies_over_the_manifests(
    session: Callable[..., Session], release: Release, tmp_path: Path
) -> None:
    policy = load_policy(tmp_path, user='[providers.timeouts]\n"synthetic:kernel/build" = 1\n')
    controlled = Clock(policy)
    each = session(
        release.config(), manifest(timeouts={"kernel/build": 3000}), deadlines=controlled.deadlines
    )
    try:
        each.connection.start()
        future = each.connection.call(request_in(1, hold="never"))
        assert wait_until(lambda: "kernel/build" in each.methods())
        controlled.advance(0.9)
        settle()
        assert cancels(each) == []
        controlled.advance(0.2)  # the override's 1 s, long before the manifest's 3000 s
        assert wait_until(lambda: cancels(each) == [2], KILLED_SECONDS)
        controlled.advance(GRACE)
        assert raised_failure(future).diagnostic == "provider-timeout"
    finally:
        controlled.deadlines.close()


def test_timeout_initialize_gets_the_timer_of_its_policy_and_a_provider_that_never_answers_is_killed(
    session: Callable[..., Session],
) -> None:
    controlled = Clock(DeadlinePolicy(initialize_s=int(HANG_INITIALIZE_SECONDS)))
    each = session({"fault": "hang", "with_child": True}, deadlines=controlled.deadlines)
    try:
        with ThreadPoolExecutor(max_workers=1) as starting:
            future = starting.submit(each.connection.start)
            assert controlled.armed(HANG_INITIALIZE_SECONDS), (
                "the initialize timer of the policy was never armed"
            )
            assert controlled.deadlines.armed_for == [HANG_INITIALIZE_SECONDS]  # not a hook's timer
            controlled.advance(
                HANG_INITIALIZE_SECONDS
            )  # the timer's action ends the start, not the wait for the reply
            assert raised_failure(future).diagnostic == "provider-timeout"
    finally:
        controlled.deadlines.close()
    assert_group_killed(each)
