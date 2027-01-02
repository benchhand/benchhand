# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The dispatch seam (spec 016): the budget a request carries when it is sent, and the headroom cutoff that keeps a held request unsent."""

from __future__ import annotations

import dataclasses
import json
import sys
import threading
import time
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any

import benchhand_core.kernel.build_stage as build_stage_module
import benchhand_core.providers.connection as connection_module
import benchhand_core.providers.residency as residency_module
import pytest
from benchhand_core.kernel.build_stage import HostPartsKernel
from benchhand_core.kernel.overlap import halt_flag, together
from benchhand_core.kernel.stage_times import StageClock
from benchhand_core.providers import DeadlinePolicy, Deadlines, ProviderFailure, ProviderHost
from job_support import wait_until

from api.host_support import call_lease, call_report
from api.provider_host.support import Clock

from .support import SYNTHETIC, WAIT_SECONDS, host_of, listed, write_manifest


def seam_host(
    tmp_path: Path, site: Path, *, project: str | None = None, manifest_timeout: int = 600, slots: int = 1
) -> ProviderHost:
    """A host of the synthetic ``synth`` provider, which declares ``kernel/build`` and has ``slots`` slots. A request
    whose ``input.hold`` names a file is answered once that file is in the ``release`` folder."""
    limits = {"limits": {"maxMessageBytes": 1048576, "maxInFlight": slots}}
    (tmp_path / "release").mkdir()
    config = {"log": str(tmp_path / "received.log"), "release": str(tmp_path / "release"), "reply": limits}
    command = (sys.executable, str(SYNTHETIC), json.dumps(config))
    path = write_manifest(tmp_path / "user" / "synth", "synth", hooks=(("kernel", "build"),), command=command)
    path.write_text(path.read_text() + f'\n[timeouts]\n"kernel/build" = {manifest_timeout}\n')
    return host_of(tmp_path, site, listed("synth/benchhand-provider.toml"), project)


def received_builds(tmp_path: Path) -> list[dict[str, Any]]:
    """The params of each ``kernel/build`` request the provider read, in order."""
    log = tmp_path / "received.log"
    lines = log.read_text().splitlines() if log.exists() else []
    messages = [json.loads(line) for line in lines]
    return [message["params"] for message in messages if message.get("method") == "kernel/build"]


LOWERED = '[providers.timeouts]\n"kernel/build" = 8\n'


HELD_SECONDS = 2.0


SHORT = '[providers.timeouts]\n"kernel/build" = 6\n'


HEADROOM = 4.5  # under the 6 s deadline, the cutoff comes 1.5 s after the call


FAR_SECONDS = 600.0


FAR = f'[providers.timeouts]\n"kernel/build" = {int(FAR_SECONDS)}\n'  # a cutoff so far that no wait of a test reaches it


def params_of(name: str, **given: str) -> dict[str, Any]:
    return {"projectRoot": "/project", "outDir": f"/project/out/{name}", "input": dict(given)}


def sent_out_dirs(tmp_path: Path) -> list[str]:
    return [params["outDir"] for params in received_builds(tmp_path)]


def queue_behind_a_held_request(tmp_path: Path, lease: Any, **budget: float) -> Any:
    """Take the one slot with a held request, queue a second one with ``budget``, hold the slot ``HELD_SECONDS``
    and free it. The queued call."""
    held = lease.call("kernel/build", params_of("held", hold="held"))
    assert wait_until(lambda: len(received_builds(tmp_path)) == 1, WAIT_SECONDS)
    queued = lease.call("kernel/build", params_of("queued", part="p1"), **budget)
    assert not queued.done()  # it waits for the one slot
    # a deliberate hold: the queued call's budget is what the slot wait leaves of its deadline
    time.sleep(HELD_SECONDS)
    (tmp_path / "release" / "held").touch()
    assert held.result(WAIT_SECONDS).coverage == "pass"
    return queued


def test_the_send_budget_is_the_time_left_on_a_lowered_deadline_after_the_slot_wait_less_the_headroom(
    tmp_path: Path, site: Path
) -> None:
    host = seam_host(tmp_path, site, project=LOWERED)
    try:
        with call_lease(host, "synth") as lease:
            queued = queue_behind_a_held_request(tmp_path, lease, reply_headroom=1.0, budget_cap=30.0)
            outcome = queued.result(WAIT_SECONDS)
    finally:
        host.close()
    assert outcome.coverage == "pass", outcome.failure
    held, sent = received_builds(tmp_path)
    assert held["input"] == {"hold": "held"}  # a request with no headroom carries no budget
    assert sent["outDir"] == "/project/out/queued"
    assert sent["input"]["part"] == "p1"
    # The project's 8 s, not the manifest's 600 s or the 30 s cap, less the slot wait and the headroom.
    assert 0 < sent["input"]["budget_s"] <= 8.0 - HELD_SECONDS - 1.0


def test_the_send_budget_is_at_most_its_cap(tmp_path: Path, site: Path) -> None:
    host = seam_host(tmp_path, site, manifest_timeout=600)
    try:
        with call_lease(host, "synth") as lease:
            call = lease.call("kernel/build", params_of("one"), reply_headroom=5.0, budget_cap=30.0)
            outcome = call.result(WAIT_SECONDS)
    finally:
        host.close()
    assert outcome.coverage == "pass", outcome.failure
    assert received_builds(tmp_path)[0]["input"] == {"budget_s": 30.0}


def controlled_clock(monkeypatch: pytest.MonkeyPatch) -> Clock:
    """The clock of the host's timers: the host makes its one scheduler over the clock this returns, which moves only
    when the test moves it."""
    clock = Clock()

    def controlled(policy: DeadlinePolicy | None = None) -> Deadlines:
        clock.deadlines.policy = policy or clock.deadlines.policy
        return clock.deadlines

    monkeypatch.setattr(residency_module, "Deadlines", controlled)
    return clock


class HeldWrite:
    """The frame of the first request whose params hold ``marker`` keeps the write lock, just before its first
    byte, until ``go`` or for ``hold`` seconds."""

    def __init__(self, monkeypatch: pytest.MonkeyPatch, marker: bytes, hold: float = WAIT_SECONDS) -> None:
        self.writing, self.go = threading.Event(), threading.Event()
        write_all = connection_module._write_all

        def held(stream: Any, data: bytes, start: Any = None) -> None:
            if marker in bytes(data) and not self.writing.is_set():
                self.writing.set()
                self.go.wait(hold)
            write_all(stream, data, start)

        monkeypatch.setattr(connection_module, "_write_all", held)


def test_a_request_held_at_the_write_lock_past_its_headroom_cutoff_is_not_sent_and_the_next_one_advances(
    tmp_path: Path, site: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # Two slots. The blocker's frame holds the write lock; its reply waits for its release file. The budgeted
    # request takes the second slot and waits for the write lock past its cutoff. It fails unsent, before its
    # deadline and while the lock is still held, and the request queued behind it takes its slot. On a clock that
    # moves only when told, the cutoff is 1.5 s on and the deadline 6 s: the request is refused at the first, with
    # the clock nowhere near the second.
    clock = controlled_clock(monkeypatch)
    held = HeldWrite(monkeypatch, b'"/project/out/blocker"')
    at_lock = threading.Event()
    take = connection_module.Connection._take_write_lock

    def taking(self: Any, waiter: Any) -> None:
        if waiter is not None and "budgeted" in str(waiter.out_dir):
            at_lock.set()
        take(self, waiter)

    monkeypatch.setattr(connection_module.Connection, "_take_write_lock", taking)
    host = seam_host(tmp_path, site, project=SHORT, slots=2)
    calls = ThreadPoolExecutor(2)
    try:
        with call_lease(host, "synth") as lease:
            blocker = calls.submit(lease.call, "kernel/build", params_of("blocker", hold="blocker"))
            assert held.writing.wait(WAIT_SECONDS)
            budgeted = calls.submit(
                lease.call, "kernel/build", params_of("budgeted"), reply_headroom=HEADROOM
            )
            assert at_lock.wait(WAIT_SECONDS)  # it holds the second slot
            after = lease.call("kernel/build", params_of("after"))  # it waits for a slot
            assert clock.armed(6.0)  # the deadline of the request queued behind it
            assert clock.armed(6.0 - HEADROOM)  # the cutoff of the budgeted request
            assert not budgeted.done()  # its send waits for the write lock: the cutoff is in the future
            assert not after.done()
            clock.advance(6.0 - HEADROOM)  # the cutoff passes, 4.5 s before the deadline
            assert clock.acted(6.0 - HEADROOM)
            outcome = budgeted.result(WAIT_SECONDS).result(
                WAIT_SECONDS
            )  # refused at the cutoff, not the deadline
            assert not blocker.done()  # the write lock is still held
            assert not held.go.is_set()
            held.go.set()
            assert after.result(WAIT_SECONDS).coverage == "pass"  # in the slot the budgeted request gave on
            (tmp_path / "release" / "blocker").touch()
            assert blocker.result(WAIT_SECONDS).result(WAIT_SECONDS).coverage == "pass"
    finally:
        held.go.set()
        calls.shutdown()
        host.close()
    assert outcome.coverage == "unknown"
    assert outcome.failure is not None and outcome.failure.diagnostic == "provider-timeout"
    assert "reply headroom of 4.5 s: nothing was sent" in outcome.failure.message
    assert sent_out_dirs(tmp_path) == ["/project/out/blocker", "/project/out/after"]


def test_a_request_whose_first_byte_would_go_out_after_its_headroom_cutoff_is_not_sent(
    tmp_path: Path, site: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # The budgeted request's own frame, its budget written under the write lock, is held before its first byte
    # while the clock passes its 1.5 s cutoff, well before its 6 s deadline. Nothing of it is sent.
    clock = controlled_clock(monkeypatch)
    held = HeldWrite(monkeypatch, b'"/project/out/budgeted"')
    host = seam_host(tmp_path, site, project=SHORT)
    calls = ThreadPoolExecutor(1)
    try:
        with call_lease(host, "synth") as lease:
            call = calls.submit(lease.call, "kernel/build", params_of("budgeted"), reply_headroom=HEADROOM)
            assert held.writing.wait(WAIT_SECONDS)  # the frame is held before its first byte
            assert clock.armed(6.0 - HEADROOM)  # its cutoff
            assert not call.done()
            clock.advance(6.0 - HEADROOM)  # the cutoff passes; the deadline is 4.5 s on
            assert clock.acted(6.0 - HEADROOM)  # the cutoff has stopped the request, which is still unsent
            held.go.set()
            outcome = call.result(WAIT_SECONDS).result(WAIT_SECONDS)
            after = lease.call("kernel/build", params_of("after")).result(WAIT_SECONDS)
    finally:
        held.go.set()
        calls.shutdown()
        host.close()
    assert outcome.coverage == "unknown"
    assert outcome.failure is not None and outcome.failure.diagnostic == "provider-timeout"
    assert "reply headroom of 4.5 s: nothing was sent" in outcome.failure.message
    assert after.coverage == "pass", after.failure  # the slot went on
    assert sent_out_dirs(tmp_path) == ["/project/out/after"]


class Seconds(float):
    """A number of seconds that isn't the built-in float, as a caller's own number type can be."""


def test_the_budget_arguments_are_plain_floats_before_admission_and_a_number_too_big_for_one_is_refused(
    tmp_path: Path, site: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    seen: list[tuple[type, type]] = []
    budgeted = connection_module._budgeted

    def spying(waiter: Any, left: float) -> dict[str, Any]:
        seen.append((type(waiter.headroom), type(waiter.cap)))
        return budgeted(waiter, left)

    monkeypatch.setattr(connection_module, "_budgeted", spying)
    host = seam_host(tmp_path, site)
    try:
        with call_lease(host, "synth") as lease:
            sent = lease.call(
                "kernel/build", params_of("one"), reply_headroom=Seconds(5.0), budget_cap=Seconds(30.0)
            ).result(WAIT_SECONDS)
            refused = lease.call("kernel/build", params_of("two"), reply_headroom=10**400).result(
                WAIT_SECONDS
            )
    finally:
        host.close()
    assert sent.coverage == "pass", sent.failure
    assert seen
    assert set(seen) == {(float, float)}
    assert refused.failure is not None
    assert "reply_headroom must be a finite number of seconds above 0" in refused.failure.message
    assert sent_out_dirs(tmp_path) == ["/project/out/one"]


def test_an_unexpected_failure_in_the_send_gives_the_slot_and_the_out_dir_back(
    tmp_path: Path, site: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # One slot. The first frame fails in a way the host didn't expect, before any byte. The next request, for the
    # same `outDir`, takes the slot at once instead of waiting for it until its deadline.
    write_all = connection_module._write_all
    failed = threading.Event()

    def failing_once(stream: Any, data: bytes, start: Any = None) -> None:
        if b'"/project/out/one"' in bytes(data) and not failed.is_set():
            failed.set()
            raise RuntimeError("the host's own bug")
        write_all(stream, data, start)

    monkeypatch.setattr(connection_module, "_write_all", failing_once)
    host = seam_host(tmp_path, site, project=SHORT)
    try:
        with call_lease(host, "synth") as lease:
            first = lease.call("kernel/build", params_of("one")).result(WAIT_SECONDS)
            second = lease.call("kernel/build", params_of("one")).result(WAIT_SECONDS)
    finally:
        host.close()
    assert first.coverage == "unknown"
    assert first.failure is not None and "the host failed to send a request" in first.failure.message
    assert second.coverage == "pass", second.failure
    assert sent_out_dirs(tmp_path) == ["/project/out/one"]


def test_a_first_byte_delayed_before_the_write_carries_a_budget_made_at_the_write(
    tmp_path: Path, site: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # The frame waits 0.8 s for its first byte. The deadline is far, so a slow runner can't bring the cutoff
    # before the release. Made at the call it would carry about FAR_SECONDS less the headroom; made at the write
    # it carries no more than 0.8 s less than that. The bound sits halfway, so a slow runner's extra few
    # milliseconds can't fail it.
    held = HeldWrite(monkeypatch, b'"/project/out/budgeted"', hold=0.8)
    host = seam_host(tmp_path, site, project=FAR)
    try:
        with call_lease(host, "synth") as lease:
            outcome = lease.call("kernel/build", params_of("budgeted"), reply_headroom=HEADROOM).result(
                WAIT_SECONDS
            )
    finally:
        host.close()
    assert held.writing.is_set()
    assert outcome.coverage == "pass", outcome.failure
    budget = received_builds(tmp_path)[0]["input"]["budget_s"]
    assert 0 < budget < FAR_SECONDS - HEADROOM - 0.4


def test_a_first_byte_that_waits_for_room_in_the_pipe_carries_a_budget_made_at_the_retry(
    tmp_path: Path, site: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # The pipe takes nothing of the frame for 0.8 s, then room comes. The deadline is far, so a slow runner can't
    # bring the cutoff before the room does. The frame is made again before each try, so its budget is no more than
    # what the call had left at its first try, less the time up to the last try that found the pipe full. Made at
    # the first try, it would be about 0.8 s over that. The bound is read off the same clock, so a slow runner
    # moves it with the budget.
    take = connection_module._write_nonblocking
    began: list[float] = []
    last_full: list[float] = []

    def full_for_a_while(stream: Any, view: memoryview) -> int:
        if b'"/project/out/budgeted"' in bytes(view):
            began.append(began[0] if began else time.monotonic())
            if time.monotonic() - began[0] < 0.8:
                last_full.append(time.monotonic())
                return 0
        return take(stream, view)

    monkeypatch.setattr(connection_module, "_write_nonblocking", full_for_a_while)
    host = seam_host(tmp_path, site, project=FAR)
    try:
        with call_lease(host, "synth") as lease:
            outcome = lease.call("kernel/build", params_of("budgeted"), reply_headroom=HEADROOM).result(
                WAIT_SECONDS
            )
    finally:
        host.close()
    assert outcome.coverage == "pass", outcome.failure
    assert len(began) > 1  # it tried again
    budget = received_builds(tmp_path)[0]["input"]["budget_s"]
    assert last_full
    assert 0 < budget < began[0] + (FAR_SECONDS - HEADROOM) - last_full[-1]


def test_a_queued_request_whose_deadline_passes_after_its_slot_and_before_its_first_byte_has_no_run_stage(
    tmp_path: Path, site: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """PR #1888 review r1 (P1): the build's request queues behind another request of the provider's one slot. That
    request answers, the slot goes to the queued one, and its frame is held before its first byte while the clock
    reaches its deadline. It ends ``provider-timeout`` with nothing sent, and its build reports the wait alone, as a
    ``request_wait`` of the whole 6 s from the call to the deadline: it has no ``request`` stage, as it never ran."""
    clock = controlled_clock(monkeypatch)
    out_dir = tmp_path / "project" / "out" / "queued"
    held = HeldWrite(monkeypatch, json.dumps(str(out_dir)).encode())
    host = seam_host(tmp_path, site, project=SHORT)
    report = call_report(host)
    kernel = HostPartsKernel(host, report, lambda: False)
    calls = ThreadPoolExecutor(1)
    try:
        with call_lease(host, "synth") as lease:
            first = lease.call("kernel/build", params_of("first", hold="first"))
            assert wait_until(lambda: len(received_builds(tmp_path)) == 1, WAIT_SECONDS)
            clock.advance(1.0)  # the queued request's deadline is due a second after the first's
            kernel.stages = stages = StageClock(clock=lambda: clock.now)
            queued = calls.submit(kernel.request, "synth", out_dir, {"part": "p1"})
            # the queued request's deadline, armed as it waits for the slot, a second after the first's
            assert wait_until(lambda: clock.deadlines.armed_for.count(6.0) == 2, WAIT_SECONDS)
            assert clock.armed(6.0)
            (tmp_path / "release" / "first").touch()
            assert first.result(WAIT_SECONDS).coverage == "pass"
            assert held.writing.wait(WAIT_SECONDS)  # it took the slot; its frame waits before its first byte
            clock.advance(6.0)
            assert clock.acted(6.0)  # its deadline stopped it, still unsent
            held.go.set()
            outcome = queued.result(WAIT_SECONDS)
    finally:
        held.go.set()
        calls.shutdown()
        kernel.release_kept()
        host.close()
    failure = outcome if isinstance(outcome, ProviderFailure) else outcome.failure
    assert failure is not None and failure.code == "infra.provider.timeout", outcome
    assert sent_out_dirs(tmp_path) == ["/project/out/first"]  # the provider never heard of it
    assert [(each.stage, each.detail, each.offset_s, each.seconds) for each in stages.times()] == [
        ("request_wait", "synth kernel/build", 0.0, 6.0)
    ]


def test_a_request_that_found_its_slot_free_and_whose_deadline_passes_before_its_first_byte_has_no_run_stage(
    tmp_path: Path, site: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Bead bhn-uoykc: the build's request finds the provider's one slot free, and its frame is held before its first
    byte while the clock reaches its deadline. It ends ``provider-timeout`` with nothing sent, and its build reports
    no stage for it: it waited for no slot, and it never ran."""
    clock = controlled_clock(monkeypatch)
    out_dir = tmp_path / "project" / "out" / "free"
    held = HeldWrite(monkeypatch, json.dumps(str(out_dir)).encode())
    host = seam_host(tmp_path, site, project=SHORT)
    report = call_report(host)
    kernel = HostPartsKernel(host, report, lambda: False)
    calls = ThreadPoolExecutor(1)
    try:
        with call_lease(host, "synth") as lease:
            assert lease.call("kernel/build", params_of("first")).result(WAIT_SECONDS).coverage == "pass"
            # the provider is up, so the request has no provider_start
            kernel.stages = stages = StageClock(clock=lambda: clock.now)
            free = calls.submit(kernel.request, "synth", out_dir, {"part": "p1"})
            # it took the free slot, and its frame waits before its first byte
            assert held.writing.wait(WAIT_SECONDS)
            assert clock.armed(6.0)
            clock.advance(6.0)
            assert clock.acted(6.0)  # its deadline stopped it, still unsent
            held.go.set()
            outcome = free.result(WAIT_SECONDS)
    finally:
        held.go.set()
        calls.shutdown()
        kernel.release_kept()
        host.close()
    failure = outcome if isinstance(outcome, ProviderFailure) else outcome.failure
    assert failure is not None and failure.code == "infra.provider.timeout", outcome
    assert sent_out_dirs(tmp_path) == ["/project/out/first"]  # the provider never heard of it
    assert stages.times() == ()


def test_a_build_s_request_queued_behind_its_own_other_request_times_out_from_its_call_and_is_never_sent(
    tmp_path: Path, site: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """PR #1922 review r1 (P1): two requests of one build go to a provider of one slot, as the drawings beside the
    checks send them. The first holds the slot; the second's deadline runs from its call, not from a slot the build
    frees for it (FR-019). Its deadline passes while the first is still held: it ends ``provider-timeout`` before
    the first is released, the provider never hears of it, and its build times the wait as ``request_wait`` with no
    ``request``, as it never ran. The first is then answered."""
    clock = controlled_clock(monkeypatch)
    host = seam_host(tmp_path, site, project=FAR)
    kernel = HostPartsKernel(host, call_report(host), lambda: False)
    project = tmp_path / "project" / "out"
    calls = ThreadPoolExecutor(2)
    try:
        first = calls.submit(kernel.request, "synth", project / "first", {"hold": "first"})
        assert wait_until(lambda: len(received_builds(tmp_path)) == 1, WAIT_SECONDS)
        # the second request's deadline is 6 s; the first's, taken at its call, stays far off
        clock.deadlines.policy = dataclasses.replace(clock.deadlines.policy, overrides={"kernel/build": 6})
        kernel.stages = stages = StageClock(clock=lambda: clock.now)
        second = calls.submit(kernel.request, "synth", project / "second", {"part": "p2"})
        assert clock.armed(6.0)  # it waits for the slot, its deadline armed at its call
        clock.advance(6.0)
        assert clock.acted(6.0)
        outcome = second.result(
            WAIT_SECONDS
        )  # before the first is released: it waited for nothing the build holds
        assert not first.done()
        (tmp_path / "release" / "first").touch()
        answered = first.result(WAIT_SECONDS)
    finally:
        (tmp_path / "release" / "first").touch()
        calls.shutdown()
        kernel.release_kept()
        host.close()
    failure = outcome if isinstance(outcome, ProviderFailure) else outcome.failure
    assert failure is not None and failure.code == "infra.provider.timeout", outcome
    assert not isinstance(answered, ProviderFailure) and answered.coverage == "pass", answered
    assert sent_out_dirs(tmp_path) == [str(project / "first")]  # the provider never heard of the second
    assert [(each.stage, each.detail, each.offset_s, each.seconds) for each in stages.times()] == [
        ("request_wait", "synth kernel/build", 0.0, 6.0)
    ]


def test_a_build_s_request_queued_behind_its_own_other_request_is_not_sent_once_the_job_is_cancelled(
    tmp_path: Path, site: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """PR #1922 review r1 (P2): two requests of one build go to a provider of one slot. The job is cancelled while
    the second waits for the slot, and the first is then answered, so its slot frees before the second's caller
    polls the cancel: the poll is put out of reach here. The second is not sent as the slot frees: the host reads
    the build's stop flag before its first byte, and it ends ``request-cancelled``."""
    clock = controlled_clock(monkeypatch)
    monkeypatch.setattr(
        build_stage_module, "_POLL_S", FAR_SECONDS
    )  # no poll of the cancel: the gate alone acts
    host = seam_host(tmp_path, site, project=FAR)
    cancel = threading.Event()
    kernel = HostPartsKernel(host, call_report(host), cancel.is_set)
    project = tmp_path / "project" / "out"
    calls = ThreadPoolExecutor(2)
    try:
        first = calls.submit(kernel.request, "synth", project / "first", {"hold": "first"})
        assert wait_until(lambda: len(received_builds(tmp_path)) == 1, WAIT_SECONDS)
        second = calls.submit(kernel.request, "synth", project / "second", {"part": "p2"})
        # the second's deadline, armed as it waits for the slot
        assert wait_until(lambda: clock.deadlines.armed_for.count(FAR_SECONDS) == 2, WAIT_SECONDS)
        cancel.set()
        (tmp_path / "release" / "first").touch()
        answered = first.result(WAIT_SECONDS)
        outcome = second.result(WAIT_SECONDS)
    finally:
        (tmp_path / "release" / "first").touch()
        cancel.set()
        calls.shutdown()
        kernel.release_kept()
        host.close()
    assert not isinstance(answered, ProviderFailure) and answered.coverage == "pass", answered
    failure = outcome if isinstance(outcome, ProviderFailure) else outcome.failure
    assert failure is not None and failure.code == "provider.request_cancelled", outcome
    assert sent_out_dirs(tmp_path) == [str(project / "first")]  # the provider never heard of the second


def test_a_build_s_request_queued_behind_its_own_other_request_is_not_sent_once_work_beside_it_failed(
    tmp_path: Path, site: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """PR #1922 review r1 (P2): as the cancel case, with a failure of work beside the two requests instead, as the
    drawings' beside the checks (``kernel/overlap.py``). The halt it sets lives in the build's context, and the
    connection's sender hands the freed slot on in a context of its own: the host still reads the halt before the
    second request's first byte, so it isn't sent and ends ``request-cancelled``."""
    clock = controlled_clock(monkeypatch)
    monkeypatch.setattr(
        build_stage_module, "_POLL_S", FAR_SECONDS
    )  # no poll of the halt: the gate alone acts
    host = seam_host(tmp_path, site, project=FAR)
    kernel = HostPartsKernel(host, call_report(host), lambda: False)
    project = tmp_path / "project" / "out"
    outcomes: dict[str, Any] = {}
    releases: list[threading.Thread] = []

    def send(name: str, stage: dict[str, str], after: int = 0) -> Callable[[], None]:
        def sent() -> (
            None
        ):  # once the provider read ``after`` requests, so the second queues behind the first
            assert wait_until(lambda: len(received_builds(tmp_path)) == after, WAIT_SECONDS)
            outcomes[name] = kernel.request("synth", project / name, stage)

        return sent

    def broken() -> None:
        # once both requests are in: the first on the provider, the second waiting for the slot
        assert wait_until(lambda: clock.deadlines.armed_for.count(FAR_SECONDS) == 2, WAIT_SECONDS)
        release = threading.Thread(target=answer_once, args=(halt_flag(),))
        release.start()
        releases.append(release)
        raise RuntimeError("the work beside them broke")

    def answer_once(halts: Callable[[], bool]) -> None:  # the first is answered only once the halt is set
        assert wait_until(halts, WAIT_SECONDS)
        (tmp_path / "release" / "first").touch()

    try:
        with pytest.raises(RuntimeError, match="beside them broke"):
            together([send("first", {"hold": "first"}), send("second", {"part": "p2"}, after=1), broken], 3)
    finally:
        for each in releases:
            each.join(WAIT_SECONDS)
        (tmp_path / "release" / "first").touch()
        kernel.release_kept()
        host.close()
    failure = (
        outcomes["second"] if isinstance(outcomes["second"], ProviderFailure) else outcomes["second"].failure
    )
    assert failure is not None and failure.code == "provider.request_cancelled", outcomes["second"]
    assert sent_out_dirs(tmp_path) == [str(project / "first")]  # the provider never heard of the second
