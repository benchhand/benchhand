# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""Residency, leases, the restart rule and the report of the providers a call used, with real processes (spec 010
FR-026 to FR-028, FR-064, FR-066, SC-007).

The oracle cases are ported from the prototype: a process that a finished command leaves behind is killed
(`test_process_lifecycle.py:201`), and a runner's workers share its process group, so the group kill reaches them
(`test_runner_parallel.py:357`). Every provider is synthetic (`fixtures/synthetic_provider.py`); each process the
host starts has its own log, child file and `die` file, so a test crashes one process and not the next.
"""

from __future__ import annotations

import hashlib
import json
import os
import signal
import subprocess
import sys
import threading
import time
from collections.abc import Callable, Iterator
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import benchhand_core.jobs.process as process_module
import benchhand_core.providers.deadlines as deadlines_module
import benchhand_core.providers.residency as residency_module
import pytest
from benchhand_contracts.models.common.runtime_schema import RuntimeReport
from benchhand_contracts.models.envelope.envelope_schema import EnvelopeStatus
from benchhand_contracts.provider_manifest import ProviderManifest
from benchhand_core.envelope import ResultParts
from benchhand_core.envelope import build as build_envelope
from benchhand_core.middleware import RegisteredProvider
from benchhand_core.providers import (
    Connection,
    Deadlines,
    ManagedProvider,
    ProviderFailure,
    ProviderLease,
    ProviderProcess,
)
from benchhand_core.providers.connection import HookRequest
from benchhand_core.providers.diagnostics import PROVIDER_SPAWN_FAILED, host_failure
from benchhand_core.providers.hook_warm import NO_WARM_REPORT
from benchhand_core.providers.process import Cancellation
from job_support import Pids, running, wait_until
from middleware.conftest import encoded
from middleware.test_provenance_step import TOOL, Host, Project, chain, context, ok, stamp_of

SYNTHETIC = Path(__file__).resolve().parent.parent / "fixtures" / "synthetic_provider.py"
WAIT_SECONDS = 15.0
CLOSE_BOUND_SECONDS = 5.0  # for a close that cancels a stuck start: far below the initialize timer
CODE_DIGEST = "ab" * 32
FREECAD_RUNTIME = {
    "name": "freecad",
    "version": "1.0.2",
    "addons": [
        {
            "url": "https://github.com/shaise/FreeCAD_FastenersWB",
            "commit": "e1f0d9c8b7a6958473625140f9e8d7c6b5a49382",
        },
        {
            "url": "https://github.com/shaise/FreeCAD_SheetMetal",
            "commit": "5c2a6d3e9f0b1a4c7d8e2f3a6b9c0d1e4f5a7b8c",
        },
    ],
}


def manifest(
    *,
    resident: bool,
    timeouts: dict[str, int] | None = None,
    hook: tuple[str, str] = ("kernel", "build"),
    idempotent: bool | None = None,
) -> ProviderManifest:
    declared: dict[str, Any] = {"kind": hook[0], "id": hook[1]}
    if idempotent is not None:
        declared["idempotent"] = idempotent
    return ProviderManifest.model_validate(
        {
            "name": "synthetic",
            "version": "1.0.0",
            "protocol": {"min": 1, "max": 1},
            "kinds": [hook[0]],
            "hooks": [declared],
            "resident": resident,
            "command": ["python", "synthetic_provider.py"],
            "environment": {"kind": "system"},
            "needs": {"freecad": False, "chromium": False, "network": False},
            **({"timeouts": timeouts} if timeouts else {}),
        }
    )


def build(number: int, **input_fields: Any) -> tuple[str, dict[str, Any]]:
    """The method and params of a kernel/build call with an outDir of its own."""
    params = {"projectRoot": "/project", "outDir": f"/project/out/{number}", "input": input_fields}
    return "kernel/build", params


class Starter:
    """What a `ManagedProvider` starts its process with: it counts the starts and keeps each process's files."""

    def __init__(self, tmp_path: Path, declared: ProviderManifest, pids: Pids, **config: Any) -> None:
        self.tmp_path = tmp_path
        self.declared = declared
        self.pids = pids
        self.config = config
        self.processes: list[ProviderProcess] = []
        self.connections: list[Connection] = []  # each start's, once it negotiated
        self.release_dir = tmp_path / "release"
        self.release_dir.mkdir()
        self.gate: threading.Event | None = None  # when set, a start waits for it once its process is ready
        self.at_gate = threading.Event()
        self.overlaps: list[int] = []  # for each start, how many earlier processes were still running

    @property
    def starts(self) -> int:
        return len(self.processes)

    def __call__(
        self, deadlines: Deadlines, on_spawn: Callable[[Cancellation], None] | None = None
    ) -> Connection | ProviderFailure:
        self.overlaps.append(sum(alive(process) for process in self.processes))
        number = self.starts + 1
        config = {
            "log": str(self.log(number)),
            "child": str(self.child_file(number)),
            "helper": str(self.tmp_path / f"helper-{number}.pid"),
            "die": str(self.die_file(number)),
            "release": str(self.release_dir),
            **self.config,
        }
        process = ProviderProcess(
            [sys.executable, str(SYNTHETIC), json.dumps(config)],
            project_root=self.tmp_path,
            on_spawn=on_spawn,
        )
        self.processes.append(process)
        connection = Connection(process, self.declared, project_root=self.tmp_path, deadlines=deadlines)
        try:
            connection.start()
        except ProviderFailure as failure:
            connection.close()
            return failure
        self.connections.append(connection)
        if self.gate is not None:
            self.at_gate.set()
            assert self.gate.wait(WAIT_SECONDS), "the test never opened the gate"
        return connection

    def log(self, number: int) -> Path:
        return self.tmp_path / f"received-{number}.log"

    def child_file(self, number: int) -> Path:
        return self.tmp_path / f"child-{number}.pid"

    def die_file(self, number: int) -> Path:
        return self.tmp_path / f"die-{number}"

    def methods(self, number: int) -> list[str]:
        """The methods process `number` received, in order."""
        if not self.log(number).exists():
            return []
        bodies = [json.loads(line) for line in self.log(number).read_bytes().splitlines()]
        return [body["method"] for body in bodies if "method" in body]

    def child(self, number: int) -> int:
        assert wait_until(lambda: self._child_text(number).isdigit()), "the provider started no child"
        pid = int(self._child_text(number))
        self.pids.known.append(pid)
        return pid

    def _child_text(self, number: int) -> str:
        path = self.child_file(number)
        return path.read_text() if path.exists() else ""

    def crash(self, number: int) -> None:
        """Process `number` exits by itself, with status 5, and is gone."""
        self.die_file(number).touch()
        assert self.processes[number - 1].wait(WAIT_SECONDS) == 5

    def release(self, *names: str) -> None:
        for name in names:
            (self.release_dir / name).touch()


@pytest.fixture
def starter_for(tmp_path: Path, pids: Pids) -> Iterator[Callable[..., Starter]]:
    made: list[tuple[Starter, ManagedProvider]] = []

    def make(
        *,
        resident: bool,
        timeouts: dict[str, int] | None = None,
        hook: tuple[str, str] = ("kernel", "build"),
        idempotent: bool | None = None,
        **config: Any,
    ) -> tuple[Starter, ManagedProvider]:
        declared = manifest(resident=resident, timeouts=timeouts, hook=hook, idempotent=idempotent)
        folder = tmp_path / f"provider-{len(made)}"
        folder.mkdir()
        starter = Starter(folder, declared, pids, **config)
        managed = ManagedProvider(declared, starter)
        made.append((starter, managed))
        return starter, managed

    yield make  # type: ignore[misc]
    for _, managed in made:
        managed.close()
    for starter, _ in made:
        for process in starter.processes:
            process.close()


def serve(lease: ProviderLease, number: int) -> Any:
    """One call, finished: its outcome."""
    method, params = build(number)
    return lease.call(method, params).result(WAIT_SECONDS)


def in_flight(lease: ProviderLease, number: int) -> Any:
    """A call the provider holds until `starter.release("held")`."""
    method, params = build(number, hold="held")
    return lease.call(method, params)


def group_of_parent(pid: int) -> tuple[int, int]:
    """The pid of `pid`'s parent and its process group, from ps."""
    out = subprocess.run(
        ["ps", "-o", "ppid=,pgid=", "-p", str(pid)], capture_output=True, text=True, check=True, timeout=10
    ).stdout.split()
    return int(out[0]), int(out[1])


def group_of(pid: int) -> int:
    return os.getpgid(pid)


def alive(process: ProviderProcess) -> bool:
    try:
        process.wait(0)
    except subprocess.TimeoutExpired:
        return True
    return False


def in_thread(work: Callable[[], Any]) -> threading.Thread:
    thread = threading.Thread(target=work, daemon=True)
    thread.start()
    return thread


# ---- FR-026, SC-007: a resident provider starts once and serves the session


def test_residency_a_resident_provider_serves_five_requests_from_one_process_start(
    starter_for: Callable[..., tuple[Starter, ManagedProvider]],
) -> None:
    starter, managed = starter_for(resident=True)
    first = managed.lease()
    assert [serve(first, number).coverage for number in range(1, 4)] == ["pass"] * 3
    first.release()  # a resident provider isn't shut down by its last lease
    second = managed.lease()
    assert [serve(second, number).coverage for number in range(4, 7)] == ["pass"] * 3
    second.release()
    assert starter.starts == 1
    assert starter.methods(1).count("initialize") == 1
    assert starter.methods(1).count("kernel/build") == 6
    assert "shutdown" not in starter.methods(1)


def test_residency_a_lease_its_caller_sends_nothing_on_gives_the_use_of_the_process_it_started(
    starter_for: Callable[..., tuple[Starter, ManagedProvider]],
) -> None:
    """PR #1805 review r1 (P1): ``held_uses`` of a lease whose request wasn't sent, as a build stage whose parts the
    provider's features all filter out or a hook it doesn't declare, says the provider's process started for it
    once; a released lease gives none. The unsent call itself still reports no use: the provider served nothing."""
    _starter, managed = starter_for(resident=True)
    lease = managed.lease()
    unsent = lease.call("kernel/inspect", {})
    uses = [(use.name, use.started) for use in (*lease.held_uses(), *lease.held_uses())]
    lease.release()

    assert unsent.uses == ()
    assert uses == [("synthetic", True), ("synthetic", False)]
    assert lease.held_uses() == ()


def test_residency_a_resident_provider_stays_up_after_its_last_lease_until_the_host_closes(
    starter_for: Callable[..., tuple[Starter, ManagedProvider]],
) -> None:
    starter, managed = starter_for(resident=True)
    lease = managed.lease()
    assert serve(lease, 1).coverage == "pass"
    lease.release()
    time.sleep(0.5)  # a quiet period: a wrong shutdown has no event to wait for
    assert starter.methods(1) == ["initialize", "initialized", "kernel/build"]
    managed.close()
    assert starter.processes[0].wait(WAIT_SECONDS) == 0
    assert starter.methods(1)[-2:] == ["shutdown", "exit"]


# ---- FR-026, A-6: a non-resident provider goes when its work ends (oracle test_process_lifecycle.py:201)


def test_residency_a_non_resident_provider_is_shut_down_after_its_last_lease_and_its_leftover_child_is_killed(
    starter_for: Callable[..., tuple[Starter, ManagedProvider]],
) -> None:
    starter, managed = starter_for(resident=False)
    lease = managed.lease()
    assert serve(lease, 1).coverage == "pass"
    child = starter.child(1)
    assert running(child)
    lease.release()
    assert starter.processes[0].wait(WAIT_SECONDS) == 0
    assert starter.methods(1)[-2:] == ["shutdown", "exit"]
    assert wait_until(lambda: not running(child), WAIT_SECONDS), (
        "the child that the provider left behind lived"
    )


def test_residency_a_non_resident_provider_stays_up_while_another_lease_is_held(
    starter_for: Callable[..., tuple[Starter, ManagedProvider]],
) -> None:
    starter, managed = starter_for(resident=False)
    first, second = managed.lease(), managed.lease()
    assert starter.starts == 1
    first.release()
    assert serve(second, 1).coverage == "pass"
    assert "shutdown" not in starter.methods(1)
    second.release()
    assert starter.processes[0].wait(WAIT_SECONDS) == 0


def test_residency_a_non_resident_provider_waits_for_the_request_in_flight_after_its_last_lease(
    starter_for: Callable[..., tuple[Starter, ManagedProvider]],
) -> None:
    starter, managed = starter_for(resident=False)
    lease = managed.lease()
    call = in_flight(lease, 1)
    assert wait_until(lambda: "kernel/build" in starter.methods(1))
    lease.release()
    time.sleep(0.5)  # a quiet period, as above
    assert "shutdown" not in starter.methods(1)
    starter.release("held")
    assert call.result(WAIT_SECONDS).coverage == "pass"
    assert starter.processes[0].wait(WAIT_SECONDS) == 0
    assert starter.methods(1)[-2:] == ["shutdown", "exit"]


def test_residency_a_non_resident_provider_starts_again_with_the_next_lease(
    starter_for: Callable[..., tuple[Starter, ManagedProvider]],
) -> None:
    starter, managed = starter_for(resident=False)
    first = managed.lease()
    assert serve(first, 1).coverage == "pass"
    first.release()
    assert starter.processes[0].wait(WAIT_SECONDS) == 0
    second = managed.lease()
    assert serve(second, 2).coverage == "pass"
    assert starter.starts == 2
    assert not managed.unavailable


def test_residency_a_non_resident_provider_that_crashes_twice_is_never_unavailable(
    starter_for: Callable[..., tuple[Starter, ManagedProvider]],
) -> None:
    starter, managed = starter_for(resident=False)
    for number in (1, 2, 3):
        lease = managed.lease()
        assert serve(lease, number).coverage == "pass"
        if number < 3:
            starter.crash(number)
    assert starter.starts == 3
    assert not managed.unavailable


# ---- FR-028: the group kill reaches the children (oracle test_runner_parallel.py:357)


def test_residency_a_resident_providers_children_share_its_group_and_die_with_it(
    starter_for: Callable[..., tuple[Starter, ManagedProvider]],
) -> None:
    starter, managed = starter_for(resident=True)
    lease = managed.lease()
    assert serve(lease, 1).coverage == "pass"
    child = starter.child(1)
    provider, group = group_of_parent(child)
    assert group == group_of(provider)  # the child shares the provider's group
    assert group != os.getpgrp()  # and that group isn't the host's own
    managed.close()
    assert wait_until(lambda: not running(child), WAIT_SECONDS), "the child outlived the provider's group"


# ---- FR-027: the restart rule


def test_residency_a_first_crash_fails_the_pending_request_and_the_next_lease_restarts_the_provider(
    starter_for: Callable[..., tuple[Starter, ManagedProvider]],
) -> None:
    starter, managed = starter_for(resident=True)
    lease = managed.lease()
    pending = in_flight(lease, 1)
    assert wait_until(lambda: "kernel/build" in starter.methods(1))
    starter.crash(1)
    failed = pending.result(WAIT_SECONDS)
    assert (failed.coverage, failed.failure.code if failed.failure else None) == (
        "unknown",
        "infra.provider.exited",
    )
    lease.release()
    again = managed.lease()
    assert serve(again, 2).coverage == "pass"
    assert starter.starts == 2
    assert not managed.unavailable


def test_residency_a_second_crash_makes_the_provider_unavailable_and_its_hooks_unknown(
    starter_for: Callable[..., tuple[Starter, ManagedProvider]],
) -> None:
    starter, managed = starter_for(resident=True)
    assert serve(managed.lease(), 1).coverage == "pass"
    starter.crash(1)
    assert serve(managed.lease(), 2).coverage == "pass"
    starter.crash(2)
    third = managed.lease()
    call = third.call(*build(3))
    outcome = call.result(WAIT_SECONDS)
    assert outcome.coverage == "unknown"
    assert outcome.failure is not None
    assert (outcome.failure.diagnostic, outcome.failure.code) == ("unavailable", "provider.unavailable")
    assert call.uses == ()
    assert starter.starts == 2  # nothing started for it
    assert managed.unavailable
    assert serve(managed.lease(), 4).failure.code == "provider.unavailable"  # for the rest of the session


def test_residency_a_child_that_crashes_doesnt_count_as_a_crash_of_the_provider(
    starter_for: Callable[..., tuple[Starter, ManagedProvider]],
) -> None:
    starter, managed = starter_for(resident=True)
    assert serve(managed.lease(), 1).coverage == "pass"
    child = starter.child(1)
    os.kill(child, signal.SIGKILL)
    assert wait_until(lambda: not running(child), WAIT_SECONDS)
    assert serve(managed.lease(), 2).coverage == "pass"
    assert starter.starts == 1  # the provider is the same process
    starter.crash(1)  # its first crash: had the child's counted, this would be the second
    assert serve(managed.lease(), 3).coverage == "pass"
    assert starter.starts == 2
    assert not managed.unavailable


def test_residency_a_start_that_fails_isnt_a_crash_and_the_next_lease_tries_again(
    starter_for: Callable[..., tuple[Starter, ManagedProvider]],
) -> None:
    starter, managed = starter_for(resident=True, fault="exit")
    for number in (1, 2, 3):
        outcome = serve(managed.lease(), number)
        assert outcome.failure is not None
        assert outcome.failure.code == "infra.provider.exited"
    assert starter.starts == 3
    assert not managed.unavailable


def test_residency_a_deadline_kill_isnt_a_crash_and_the_next_lease_restarts_the_provider_each_time(
    starter_for: Callable[..., tuple[Starter, ManagedProvider]], monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(deadlines_module, "CANCEL_GRACE_SECONDS", 0.5)
    starter, managed = starter_for(resident=True, timeouts={"kernel/build": 1})
    for number in (1, 2, 3):
        lease = managed.lease()
        held = in_flight(lease, number)
        child = starter.child(number)
        timed_out = held.result(WAIT_SECONDS)
        assert timed_out.failure is not None
        assert timed_out.failure.code == "infra.provider.timeout"
        assert wait_until(lambda child=child: not running(child), WAIT_SECONDS), "the group lived"
        assert starter.processes[number - 1].wait(WAIT_SECONDS) != 0  # killed
        assert not managed.unavailable
        lease.release()
    assert serve(managed.lease(), 4).coverage == "pass"
    assert starter.starts == 4
    assert not managed.unavailable


def test_residency_a_cancel_kill_isnt_a_crash_and_the_next_lease_restarts_the_provider_each_time(
    starter_for: Callable[..., tuple[Starter, ManagedProvider]], monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(deadlines_module, "CANCEL_GRACE_SECONDS", 0.5)
    starter, managed = starter_for(resident=True)
    for number in (1, 2, 3):
        lease = managed.lease()
        held = in_flight(lease, number)  # the provider ignores the cancel, as one that can't stop
        assert wait_until(lambda number=number: "kernel/build" in starter.methods(number))
        assert held.cancel()
        cancelled = held.result(WAIT_SECONDS)
        assert cancelled.failure is not None
        assert cancelled.failure.code == "provider.request_cancelled"
        assert starter.processes[number - 1].wait(WAIT_SECONDS) != 0  # killed
        assert not managed.unavailable
        lease.release()
    assert serve(managed.lease(), 4).coverage == "pass"
    assert starter.starts == 4
    assert not managed.unavailable


def test_residency_kills_the_host_started_dont_count_towards_the_crash_that_makes_it_unavailable(
    starter_for: Callable[..., tuple[Starter, ManagedProvider]], monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(deadlines_module, "CANCEL_GRACE_SECONDS", 0.5)
    starter, managed = starter_for(resident=True)
    lease = managed.lease()
    held = in_flight(lease, 1)
    assert wait_until(lambda: "kernel/build" in starter.methods(1))
    assert held.cancel()
    assert held.result(WAIT_SECONDS).failure.code == "provider.request_cancelled"  # type: ignore[union-attr]
    assert serve(managed.lease(), 2).coverage == "pass"
    starter.crash(2)  # the first crash: the cancel kill before it isn't one
    assert serve(managed.lease(), 3).coverage == "pass"
    assert starter.starts == 3
    assert not managed.unavailable


def test_residency_unavailable_reads_true_as_soon_as_the_second_crash_happened(
    starter_for: Callable[..., tuple[Starter, ManagedProvider]],
) -> None:
    starter, managed = starter_for(resident=True)
    assert serve(managed.lease(), 1).coverage == "pass"
    starter.crash(1)
    assert serve(managed.lease(), 2).coverage == "pass"
    starter.crash(2)
    assert managed.unavailable  # with no lease taken since the crash
    assert starter.starts == 2


def test_residency_a_resident_provider_that_exits_inside_a_frame_twice_is_unavailable(
    starter_for: Callable[..., tuple[Starter, ManagedProvider]],
) -> None:
    starter, managed = starter_for(resident=True)
    for number in (1, 2):
        lease = managed.lease()
        outcome = lease.call(*build(number, truncate=True)).result(WAIT_SECONDS)
        assert outcome.failure is not None
        assert outcome.failure.code == "infra.provider.protocol_violation"
        assert starter.processes[number - 1].wait(WAIT_SECONDS) == 6  # its own exit, not the host's kill
        lease.release()
    assert managed.unavailable  # two exits of its own: the kill that cleaned up after each isn't the host's
    assert serve(managed.lease(), 3).failure.code == "provider.unavailable"  # type: ignore[union-attr]
    assert starter.starts == 2


def test_residency_a_provider_that_exits_inside_a_frame_is_a_crash_though_a_helper_is_slow_to_clean_up(
    starter_for: Callable[..., tuple[Starter, ManagedProvider]],
) -> None:
    """The helper's output isn't the provider's pipe, so the frame ends at once, and the group's cleanup takes 2 s on
    TERM: longer than the 1 s the host gives the provider's exit to show. The provider's exit is its own all the same."""
    starter, managed = starter_for(resident=True, slow_helper=2.0)
    for number in (1, 2):
        lease = managed.lease()
        outcome = lease.call(*build(number, truncate=True)).result(WAIT_SECONDS)
        assert outcome.failure is not None
        assert outcome.failure.code == "infra.provider.protocol_violation"
        assert starter.processes[number - 1].wait(WAIT_SECONDS) == 6
        lease.release()
    assert managed.unavailable  # two exits of its own: the host's kill of the slow group isn't one
    assert serve(managed.lease(), 3).failure.code == "provider.unavailable"  # type: ignore[union-attr]
    assert starter.starts == 2


def test_residency_a_provider_that_writes_an_invalid_frame_and_exits_before_the_supervisor_reports_it_is_a_crash(
    starter_for: Callable[..., tuple[Starter, ManagedProvider]],
) -> None:
    """The provider is gone when the host reads its frame, but the supervisor, which looks every 50 ms at most,
    hasn't told. The supervisor saw the exit before it acted on the host's kill, and says so."""
    starter, managed = starter_for(resident=True)
    for number in (1, 2):
        lease = managed.lease()
        outcome = lease.call(*build(number, invalid_then_exit=True)).result(WAIT_SECONDS)
        assert outcome.failure is not None
        assert outcome.failure.code == "infra.provider.protocol_violation"
        assert starter.processes[number - 1].wait(WAIT_SECONDS) == 6  # its own exit, not the host's kill
        lease.release()
    assert managed.unavailable  # two exits of its own
    assert serve(managed.lease(), 3).failure.code == "provider.unavailable"  # type: ignore[union-attr]
    assert starter.starts == 2


# ---- the lease races


def test_residency_a_release_that_races_a_call_waits_for_its_request_and_the_provider_serves_it(
    starter_for: Callable[..., tuple[Starter, ManagedProvider]], monkeypatch: pytest.MonkeyPatch
) -> None:
    starter, managed = starter_for(resident=False)
    lease = managed.lease()
    reached, go = threading.Event(), threading.Event()
    reserve = managed.request_begins

    def held_reserve(process: Any) -> None:  # the call stops just before it reserves its request
        reached.set()
        assert go.wait(WAIT_SECONDS)
        reserve(process)

    monkeypatch.setattr(managed, "request_begins", held_reserve)
    calls: list[Any] = []
    caller = in_thread(lambda: calls.append(lease.call(*build(1))))
    assert reached.wait(WAIT_SECONDS)
    releaser = in_thread(lease.release)
    releaser.join(0.5)  # a release that doesn't wait for the call shuts the provider down here
    go.set()
    caller.join(WAIT_SECONDS)
    releaser.join(WAIT_SECONDS)
    assert calls[0].result(WAIT_SECONDS).coverage == "pass"
    assert starter.processes[0].wait(WAIT_SECONDS) == 0  # and it goes once the request is over
    assert starter.methods(1)[-3:] == ["kernel/build", "shutdown", "exit"]


def test_residency_a_call_on_a_released_lease_is_unknown_and_sends_nothing(
    starter_for: Callable[..., tuple[Starter, ManagedProvider]],
) -> None:
    starter, managed = starter_for(resident=True)
    lease = managed.lease()
    assert serve(lease, 1).coverage == "pass"
    lease.release()
    call = lease.call(*build(2))
    outcome = call.result(WAIT_SECONDS)
    assert outcome.coverage == "unknown"
    assert outcome.failure is not None
    assert outcome.failure.code == "infra.provider.exited"
    assert "released" in outcome.failure.message
    assert call.uses == ()
    assert starter.methods(1).count("kernel/build") == 1


def test_residency_the_next_lease_starts_no_replacement_until_the_stopping_process_is_reaped(
    starter_for: Callable[..., tuple[Starter, ManagedProvider]],
) -> None:
    starter, managed = starter_for(resident=False, hold_shutdown="shutdown")
    first = managed.lease()
    assert serve(first, 1).coverage == "pass"
    first.release()
    assert wait_until(
        lambda: "shutdown" in starter.methods(1)
    )  # the provider holds the reply: it is still up
    leases: list[ProviderLease] = []
    taker = in_thread(lambda: leases.append(managed.lease()))
    taker.join(0.5)
    assert starter.starts == 1  # no second process while the first one is stopping
    starter.release("shutdown")
    taker.join(WAIT_SECONDS)
    assert serve(leases[0], 2).coverage == "pass"
    assert starter.overlaps == [0, 0]  # the first was reaped before the second was spawned
    assert starter.processes[0].wait(0) == 0


def test_residency_close_waits_for_a_start_under_way_and_leaves_no_provider_running(
    starter_for: Callable[..., tuple[Starter, ManagedProvider]],
) -> None:
    starter, managed = starter_for(resident=True)
    starter.gate = threading.Event()
    leases: list[ProviderLease] = []
    taker = in_thread(lambda: leases.append(managed.lease()))
    assert starter.at_gate.wait(WAIT_SECONDS)  # the process is up, and the lease hasn't adopted it yet
    running_at_close: list[bool] = []
    closer = in_thread(lambda: (managed.close(), running_at_close.append(alive(starter.processes[0]))))
    closer.join(0.5)
    starter.gate.set()
    taker.join(WAIT_SECONDS)
    closer.join(WAIT_SECONDS)
    assert running_at_close == [False]
    outcome = serve(leases[0], 1)
    assert outcome.failure is not None
    assert outcome.failure.code == "infra.provider.exited"


def test_residency_close_waits_for_an_idle_shutdown_under_way_and_leaves_no_provider_running(
    starter_for: Callable[..., tuple[Starter, ManagedProvider]], monkeypatch: pytest.MonkeyPatch
) -> None:
    starter, managed = starter_for(resident=False)
    lease = managed.lease()
    assert serve(lease, 1).coverage == "pass"
    reached, go = threading.Event(), threading.Event()
    real_thread = threading.Thread

    class HeldThread(real_thread):  # type: ignore[misc,valid-type]
        """The thread residency closes a provider on waits at its creation: the shutdown is under way, the
        provider detached and its closer not yet started."""

        def __init__(self, *args: Any, **kwargs: Any) -> None:
            if kwargs.get("name") == "provider-stop" and not reached.is_set():
                reached.set()
                assert go.wait(WAIT_SECONDS)
            super().__init__(*args, **kwargs)

    monkeypatch.setattr(threading, "Thread", HeldThread)
    releaser = in_thread(lease.release)
    assert reached.wait(WAIT_SECONDS)
    running_at_close: list[bool] = []
    closer = real_thread(
        target=lambda: (managed.close(), running_at_close.append(alive(starter.processes[0]))), daemon=True
    )
    closer.start()
    closer.join(0.5)
    go.set()
    releaser.join(WAIT_SECONDS)
    closer.join(WAIT_SECONDS)
    assert running_at_close == [False]
    assert starter.methods(1)[-2:] == ["shutdown", "exit"]


@pytest.mark.skipif(
    not sys.platform.startswith("linux"),
    reason="the fill-input fault fills its own stdin through /proc/self/fd/0",
)
def test_residency_close_kills_a_start_stuck_in_its_handshake_and_returns_within_its_bound(
    starter_for: Callable[..., tuple[Starter, ManagedProvider]], tmp_path: Path
) -> None:
    stuck = tmp_path / "stuck"
    starter, managed = starter_for(resident=True, fault="fill-input", stuck=str(stuck))
    taker = in_thread(managed.lease)
    assert wait_until(stuck.exists, WAIT_SECONDS)  # the provider stopped reading: `initialized` can't go out
    child = starter.child(1)
    closer = in_thread(managed.close)
    closer.join(CLOSE_BOUND_SECONDS)
    if closer.is_alive():
        starter.processes[0].kill()  # free the start, which a close that waits for it would wait on for ever
        closer.join(WAIT_SECONDS)
        pytest.fail(f"close() didn't return within {CLOSE_BOUND_SECONDS} s of a start stuck in its handshake")
    assert not alive(starter.processes[0])
    assert wait_until(lambda: not running(child), CLOSE_BOUND_SECONDS), "the stuck start's group lived"
    taker.join(WAIT_SECONDS)
    assert not taker.is_alive()


def test_residency_close_kills_the_group_of_a_supervisor_that_stalls_before_it_reports_started(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A wrapper stands in for the supervisor's script: it stalls until released, then is the supervisor."""
    wrapper, pid_file, go = tmp_path / "wrapper.py", tmp_path / "wrapper.pid", tmp_path / "go"
    real = process_module.SUPERVISOR_SCRIPT
    wrapper.write_text(
        "import os, runpy, sys, time\n"
        f"open({str(pid_file)!r}, 'w').write(str(os.getpid()))\n"
        f"while not os.path.exists({str(go)!r}):\n    time.sleep(0.05)\n"
        f"runpy.run_path({str(real)!r}, run_name='__main__')\n"
    )
    monkeypatch.setattr(process_module, "SUPERVISOR_SCRIPT", wrapper)
    declared = manifest(resident=True)

    def start(
        *, deadlines: Deadlines, on_spawn: Callable[[Cancellation], None]
    ) -> Connection | ProviderFailure:
        try:
            ProviderProcess(
                [sys.executable, str(SYNTHETIC), json.dumps({"log": str(tmp_path / "log")})],
                project_root=tmp_path,
                on_spawn=on_spawn,
            )
        except (OSError, TimeoutError) as failure:
            return host_failure(PROVIDER_SPAWN_FAILED, f"can't start the provider: {failure}")
        raise AssertionError("the stalled supervisor started the provider")

    managed = ManagedProvider(declared, start)
    leases: list[ProviderLease] = []
    taker = in_thread(lambda: leases.append(managed.lease()))
    # The wrapper creates the file before it writes the pid, so an existing file may still be empty.
    assert wait_until(lambda: pid_file.exists() and pid_file.read_text() != "", WAIT_SECONDS)
    supervisor = int(pid_file.read_text())
    closer = in_thread(managed.close)
    closer.join(CLOSE_BOUND_SECONDS)
    stalled = closer.is_alive()
    go.touch()  # free a start that the close didn't end
    closer.join(WAIT_SECONDS)
    taker.join(WAIT_SECONDS)
    assert not stalled, (
        f"close() didn't return within {CLOSE_BOUND_SECONDS} s of a supervisor that hadn't started"
    )
    assert wait_until(lambda: not running(supervisor), CLOSE_BOUND_SECONDS), "the supervisor lived"
    assert leases[0].call(*build(1)).result(WAIT_SECONDS).failure is not None


def test_residency_one_deadline_bounds_the_whole_close_the_kill_of_a_start_included(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The close's one deadline is read off a clock the test holds: the kill of the start takes all of it, so the
    wait for the start that never ends is given what is left, which is nothing. The test asserts the time each
    step is given, not how long the close took."""
    monkeypatch.setattr(residency_module, "CLOSE_JOIN_SECONDS", 1.5)
    now = [100.0]
    monkeypatch.setattr(residency_module, "time", SimpleNamespace(monotonic=lambda: now[0]))
    stuck = threading.Event()
    kill_given: list[float | None] = []

    class SlowKill:
        def signal_kill(self) -> None:
            pass

        def kill(self, timeout: float | None = None) -> int:
            kill_given.append(timeout)
            now[0] += 1.5  # a supervisor slow to die: the kill uses up the deadline
            return -9

    def start(
        *, deadlines: Deadlines, on_spawn: Callable[[Cancellation], None]
    ) -> Connection | ProviderFailure:
        on_spawn(SlowKill())
        stuck.wait(WAIT_SECONDS)  # a start that never ends by itself
        return host_failure(PROVIDER_SPAWN_FAILED, "the start was ended by the test")

    managed = ManagedProvider(manifest(resident=True), start)
    wait_given: list[float | None] = []
    waited_for = managed._changed.wait_for  # noqa: SLF001
    monkeypatch.setattr(
        managed._changed,  # noqa: SLF001
        "wait_for",
        lambda predicate, timeout=None: (wait_given.append(timeout), waited_for(predicate, timeout))[1],
    )
    taker = in_thread(managed.lease)
    assert wait_until(lambda: managed._spawned is not None, WAIT_SECONDS)  # noqa: SLF001 - the start is under way
    managed.close()
    stuck.set()
    taker.join(WAIT_SECONDS)
    assert kill_given == [1.5]  # the kill is given the whole deadline
    assert wait_given == [0.0, 0.0]  # the waits for the start and for the stops are given none of it
    assert managed._closed is True  # noqa: SLF001


def test_residency_a_close_that_a_queued_calls_callback_runs_doesnt_hold_off_the_stop_it_is_part_of(
    starter_for: Callable[..., tuple[Starter, ManagedProvider]], monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(residency_module, "CLOSE_JOIN_SECONDS", 3.0)
    one_slot = {"limits": {"maxMessageBytes": 1048576, "maxInFlight": 1}}
    starter, managed = starter_for(resident=True, reply=one_slot)
    lease = managed.lease()
    held = in_flight(lease, 1)
    assert wait_until(lambda: "kernel/build" in starter.methods(1))
    queued = lease.call(*build(2))  # waits for the one slot

    def close_from_the_callback() -> None:  # on the thread that closes the provider's connection
        starter.release("held")
        managed.close()

    queued.add_done_callback(close_from_the_callback)
    running_at_close: list[bool] = []
    closer = in_thread(lambda: (managed.close(), running_at_close.append(alive(starter.processes[0]))))
    closer.join(WAIT_SECONDS)
    assert running_at_close == [False]  # the close a callback ran didn't stall the shutdown until the limit
    assert queued.result(WAIT_SECONDS).failure.code == "infra.provider.exited"  # type: ignore[union-attr]
    assert held.result(WAIT_SECONDS).coverage == "pass"
    assert starter.methods(1)[-2:] == ["shutdown", "exit"]


def test_residency_a_callback_that_closes_the_host_and_then_waits_on_its_held_call_doesnt_strand_the_call(
    starter_for: Callable[..., tuple[Starter, ManagedProvider]], monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(deadlines_module, "CANCEL_GRACE_SECONDS", 0.5)
    one_slot = {"limits": {"maxMessageBytes": 1048576, "maxInFlight": 1}}
    starter, managed = starter_for(resident=True, timeouts={"kernel/build": 1}, reply=one_slot)
    lease = managed.lease()
    held = in_flight(lease, 1)  # the provider holds it: only its 1 s deadline, and the kill after it, end it
    assert wait_until(lambda: "kernel/build" in starter.methods(1))
    queued = lease.call(*build(2))  # waits for the one slot
    waited: list[Any] = []

    def close_then_wait() -> None:  # on the thread that closes the provider's connection, which it holds up
        managed.close()
        try:
            waited.append(held.result(6.0).failure.code)  # type: ignore[union-attr]
        except TimeoutError:
            waited.append("stranded")

    queued.add_done_callback(close_then_wait)
    closer = in_thread(managed.close)
    closer.join(WAIT_SECONDS)
    assert not closer.is_alive()
    assert waited == ["infra.provider.timeout"]
    assert queued.result(WAIT_SECONDS).failure.code == "infra.provider.exited"  # type: ignore[union-attr]
    assert not alive(starter.processes[0])


def test_residency_a_close_that_times_out_while_a_stop_is_held_by_a_callback_leaves_the_scheduler_to_that_stop(
    starter_for: Callable[..., tuple[Starter, ManagedProvider]], monkeypatch: pytest.MonkeyPatch
) -> None:
    """The callback waits on a held call for longer than the close waits: the close gives up on the stop, and the
    held call still needs its 1 s deadline, and the kill after it, to end."""
    monkeypatch.setattr(residency_module, "CLOSE_JOIN_SECONDS", 0.3)
    monkeypatch.setattr(deadlines_module, "CANCEL_GRACE_SECONDS", 0.5)
    one_slot = {"limits": {"maxMessageBytes": 1048576, "maxInFlight": 1}}
    starter, managed = starter_for(resident=True, timeouts={"kernel/build": 1}, reply=one_slot)
    lease = managed.lease()
    held = in_flight(lease, 1)
    assert wait_until(lambda: "kernel/build" in starter.methods(1))
    queued = lease.call(*build(2))  # waits for the one slot
    waited: list[str] = []

    def wait_on_the_held_call() -> None:  # on the thread that closes the provider's connection
        managed.close()
        try:
            waited.append(held.result(6.0).failure.code)  # type: ignore[union-attr]
        except TimeoutError:
            waited.append("stranded")

    queued.add_done_callback(wait_on_the_held_call)
    closer = in_thread(managed.close)
    closer.join(WAIT_SECONDS)
    assert not closer.is_alive()
    assert wait_until(lambda: waited != [], 8.0)
    assert waited == ["infra.provider.timeout"]
    assert queued.result(WAIT_SECONDS).failure.code == "infra.provider.exited"  # type: ignore[union-attr]
    assert wait_until(lambda: not managed._deadlines._thread.is_alive(), WAIT_SECONDS)  # noqa: SLF001 - the last stop closed it


def test_residency_the_kill_and_the_scheduler_close_get_what_is_left_of_the_one_deadline(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(residency_module, "CLOSE_JOIN_SECONDS", 1.5)
    given: dict[str, float | None] = {}
    real_close = Deadlines.close

    def recording_close(self: Deadlines, timeout: float = 2.0) -> None:
        given["scheduler"] = timeout
        real_close(self, timeout)

    monkeypatch.setattr(Deadlines, "close", recording_close)
    stuck = threading.Event()

    class SlowKill:
        def signal_kill(self) -> None:
            pass

        def kill(self, timeout: float | None = None) -> int:
            given["kill"] = timeout
            time.sleep(1.0)  # a deliberately slow kill
            stuck.set()  # the kill ends the start
            return -9

    def start(
        *, deadlines: Deadlines, on_spawn: Callable[[Cancellation], None]
    ) -> Connection | ProviderFailure:
        on_spawn(SlowKill())
        stuck.wait(WAIT_SECONDS)
        return host_failure(PROVIDER_SPAWN_FAILED, "the start was ended by the kill")

    managed = ManagedProvider(manifest(resident=True), start)
    taker = in_thread(managed.lease)
    assert wait_until(lambda: managed._spawned is not None, WAIT_SECONDS)  # noqa: SLF001 - the start is under way
    managed.close()
    taker.join(WAIT_SECONDS)
    assert given["kill"] is not None
    assert 0 < given["kill"] <= 1.5  # the deadline that is left when the kill begins
    assert given["scheduler"] is not None
    assert given["scheduler"] <= 0.5  # 1.5 s, less at least the 1 s the kill took


# ---- the host's deadline scheduler


def test_residency_close_stops_the_deadline_thread_the_host_started_for_its_provider(
    starter_for: Callable[..., tuple[Starter, ManagedProvider]],
) -> None:
    # The residency's own scheduler is the signal: sampling threading.enumerate() raced with thread start and
    # with a finished thread's reused ident (bhn-llas1).
    _, managed = starter_for(resident=True)
    _, other = starter_for(resident=True)
    scheduler = managed._deadlines  # noqa: SLF001 - the host's scheduler for this provider
    assert scheduler is not other._deadlines  # noqa: SLF001 - the host has one of its own, not one the process shares
    lease = managed.lease()
    assert serve(lease, 1).coverage == "pass"
    lease.release()
    thread = scheduler._thread  # noqa: SLF001 - the thread the host started
    assert thread.name == "provider-deadlines"
    assert thread.is_alive()
    assert scheduler.running
    managed.close()
    assert not thread.is_alive()
    assert not scheduler.running
    assert other._deadlines.running  # noqa: SLF001 - closing one provider leaves the other's scheduler up


# ---- FR-066: the report of the providers a call used


def test_residency_each_call_reports_one_provider_use_with_started_true_only_on_the_call_that_started_it(
    starter_for: Callable[..., tuple[Starter, ManagedProvider]],
) -> None:
    starter, managed = starter_for(resident=True)
    lease = managed.lease()
    calls = [lease.call(*build(number)) for number in (1, 2)]
    for call in calls:
        call.result(WAIT_SECONDS)
    lease.release()
    later = managed.lease().call(*build(3))
    later.result(WAIT_SECONDS)
    assert [[(use.name, use.version, use.started) for use in call.uses] for call in [*calls, later]] == [
        [("synthetic", "1.0.0", True)],
        [("synthetic", "1.0.0", False)],
        [("synthetic", "1.0.0", False)],
    ]
    managed.lease().release()
    assert starter.starts == 1


def test_residency_a_restart_reports_started_true_on_the_first_call_after_it(
    starter_for: Callable[..., tuple[Starter, ManagedProvider]],
) -> None:
    starter, managed = starter_for(resident=True)
    assert managed.lease().call(*build(1)).result(WAIT_SECONDS).coverage == "pass"
    starter.crash(1)
    call = managed.lease().call(*build(2))
    assert call.result(WAIT_SECONDS).coverage == "pass"
    assert [use.started for use in call.uses] == [True]


def test_residency_the_report_has_the_code_digest_when_the_provider_reports_one_and_none_otherwise(
    starter_for: Callable[..., tuple[Starter, ManagedProvider]],
) -> None:
    _, with_digest = starter_for(
        resident=True,
        reply={"provider": {"name": "synthetic", "version": "1.0.0", "codeDigest": CODE_DIGEST}},
    )
    _, without = starter_for(resident=True)
    reported = with_digest.lease().call(*build(1))
    unreported = without.lease().call(*build(1))
    reported.result(WAIT_SECONDS)
    unreported.result(WAIT_SECONDS)
    assert [use.code_digest for use in reported.uses] == [CODE_DIGEST]
    assert [use.code_digest for use in unreported.uses] == [None]


def test_residency_the_report_takes_name_and_version_from_the_registered_manifest_not_the_initialize_reply(
    starter_for: Callable[..., tuple[Starter, ManagedProvider]],
) -> None:
    _, managed = starter_for(
        resident=True, reply={"provider": {"name": "impostor", "version": "9.9.9", "codeDigest": CODE_DIGEST}}
    )
    call = managed.lease().call(*build(1))
    assert call.result(WAIT_SECONDS).coverage == "pass"
    assert [(use.name, use.version) for use in call.uses] == [("synthetic", "1.0.0")]


def test_residency_a_hook_no_provider_declares_reports_no_provider_use(
    starter_for: Callable[..., tuple[Starter, ManagedProvider]],
) -> None:
    _, managed = starter_for(resident=True)
    call = managed.lease().call("kernel/export", {"projectRoot": "/project", "outDir": "/project/out/1"})
    outcome = call.result(WAIT_SECONDS)
    assert outcome.failure is not None
    assert outcome.failure.code == "provider.hook_missing"
    assert call.uses == ()


# ---- spec 010 FR-029, spec 015 FR-033: the runtime report of the provider's process, kept per process


def reported_by(starter_for: Callable[..., tuple[Starter, ManagedProvider]], **reply: Any) -> Any:
    """The `ProviderUse` of the one call a resident synthetic provider serves, with `reply` over its initialize."""
    _, managed = starter_for(resident=True, reply=reply)
    call = managed.lease().call(*build(1))
    call.result(WAIT_SECONDS)
    assert len(call.uses) == 1
    return call.uses[0]


def test_residency_the_use_has_the_runtime_report_a_freecad_provider_sent_in_initialize(
    starter_for: Callable[..., tuple[Starter, ManagedProvider]],
) -> None:
    use = reported_by(starter_for, runtime=FREECAD_RUNTIME)
    assert use.runtime == RuntimeReport.model_validate(FREECAD_RUNTIME)
    assert use.runtime.model_dump(mode="json") == FREECAD_RUNTIME


def test_residency_the_use_has_no_runtime_report_when_the_provider_sent_none(
    starter_for: Callable[..., tuple[Starter, ManagedProvider]],
) -> None:
    assert reported_by(starter_for).runtime is None


def test_residency_a_runtime_report_that_breaks_its_contract_stops_the_load(
    starter_for: Callable[..., tuple[Starter, ManagedProvider]],
) -> None:
    broken = {
        "name": "freecad",
        "version": "1.0.2",
        "addons": [{"url": "https://x.example/a", "commit": "e1f0d9c"}],
    }
    _, managed = starter_for(resident=True, reply={"runtime": broken})
    call = managed.lease().call(*build(1))
    outcome = call.result(WAIT_SECONDS)
    assert outcome.failure is not None
    assert outcome.failure.code == "infra.provider.protocol_violation"
    assert "/runtime/addons/0/commit" in outcome.failure.message
    assert call.uses == ()


class UsedHost(Host):
    """The chain's provider port over the `ProviderUse` the real host reported for the call, as the provenance
    step reads it (spec 011 FR-066)."""

    uses: tuple[Any, ...] = ()

    def provider_use(self, call_id: str, name: str) -> RegisteredProvider | None:
        use = next((each for each in self.uses if each.name == name), None)
        if use is None:
            return None
        return RegisteredProvider(use.name, use.version, use.code_digest, use.runtime)


def stamped_providers(
    starter_for: Callable[..., tuple[Starter, ManagedProvider]], tmp_path: Path, **reply: Any
) -> Any:
    """The `providers` of the stamp that the real chain gives a call whose body calls the real host's provider."""
    _, managed = starter_for(resident=True, reply=reply)
    host = UsedHost()

    def body(call: Any) -> Any:
        lease = managed.lease()
        pending = lease.call(*build(1))
        assert pending.result(WAIT_SECONDS).coverage == "pass"
        host.uses = pending.uses
        call.report.provider("synthetic")
        lease.release()
        return ok()

    root, config = tmp_path / "project", tmp_path / "config"
    root.mkdir()
    config.mkdir()
    tool = chain(body, providers=host)
    return stamp_of(tool.call(TOOL, encoded({}), context(Project(root, config))))["providers"]


def test_residency_the_stamp_carries_the_runtime_report_of_a_freecad_provider(
    starter_for: Callable[..., tuple[Starter, ManagedProvider]], tmp_path: Path
) -> None:
    providers = stamped_providers(
        starter_for,
        tmp_path,
        provider={"name": "synthetic", "version": "1.0.0", "codeDigest": CODE_DIGEST},
        runtime=FREECAD_RUNTIME,
    )
    assert providers == [
        {"name": "synthetic", "version": "1.0.0", "code_sha256": CODE_DIGEST, "runtime": FREECAD_RUNTIME}
    ]


def test_residency_the_stamp_of_a_provider_that_sent_no_runtime_report_is_unchanged(
    starter_for: Callable[..., tuple[Starter, ManagedProvider]], tmp_path: Path
) -> None:
    providers = stamped_providers(
        starter_for, tmp_path, provider={"name": "synthetic", "version": "1.0.0", "codeDigest": CODE_DIGEST}
    )
    assert providers == [{"name": "synthetic", "version": "1.0.0", "code_sha256": CODE_DIGEST}]


# ---- spec 008 FR-002, FR-003: the envelope's warm report is driven by the host's report


def test_residency_a_call_that_started_the_provider_gives_warm_false_naming_it(
    starter_for: Callable[..., tuple[Starter, ManagedProvider]],
) -> None:
    _, managed = starter_for(resident=True)
    call = managed.lease().call(*build(1))
    call.result(WAIT_SECONDS)
    envelope = build_envelope(ResultParts(status=EnvelopeStatus.ok, provider_uses=call.uses))
    assert envelope.warm is False
    assert envelope.warm_reason == "the synthetic provider started cold"


def second_call_envelope(starter_for: Callable[..., tuple[Starter, ManagedProvider]], **config: Any) -> Any:
    """The envelope of the second call on a resident synthetic provider with ``config``, whose process was up."""
    _, managed = starter_for(resident=True, **config)
    lease = managed.lease()
    lease.call(*build(1)).result(WAIT_SECONDS)
    call = lease.call(*build(2))
    call.result(WAIT_SECONDS)
    return build_envelope(ResultParts(status=EnvelopeStatus.ok, provider_uses=call.uses))


def test_residency_a_call_on_a_running_provider_that_says_warm_gives_warm_true_with_no_reason(
    starter_for: Callable[..., tuple[Starter, ManagedProvider]],
) -> None:
    envelope = second_call_envelope(starter_for, result={"warm": {"warm": True}})
    assert envelope.warm is True
    assert envelope.warm_reason is None


def test_residency_a_running_provider_whose_hook_ran_cold_gives_warm_false_with_its_reason(
    starter_for: Callable[..., tuple[Starter, ManagedProvider]],
) -> None:
    """ADR-0036: the process was up, but the hook's job ran cold; the envelope says so and why, through the host."""
    envelope = second_call_envelope(
        starter_for, result={"warm": {"warm": False, "reason": "forced cold run"}}
    )
    assert envelope.warm is False
    assert envelope.warm_reason == "the synthetic provider ran cold: forced cold run"


def test_residency_a_running_provider_that_sends_no_warm_reads_as_cold(
    starter_for: Callable[..., tuple[Starter, ManagedProvider]],
) -> None:
    """Fail closed: a provider that predates `HookResultBase.warm` takes no warm credit."""
    envelope = second_call_envelope(starter_for)
    assert envelope.warm is False
    assert envelope.warm_reason == f"the synthetic provider ran cold: {NO_WARM_REPORT}"


# ---- ADR-0028 decision 5, ADR-0036: the deadline goes to the provider, and a hook declares idempotent


def received(outcome: Any) -> dict[str, Any]:
    """The params the synthetic provider received, as it echoes them in its output."""
    assert outcome.coverage == "pass", outcome
    return dict(outcome.result["output"]["received"])


def test_residency_a_provider_that_lists_deadline_gets_the_seconds_left_on_its_deadline(
    starter_for: Callable[..., tuple[Starter, ManagedProvider]],
) -> None:
    _, managed = starter_for(
        resident=True,
        timeouts={"kernel/build": 90},
        reply={"features": {"required": [], "optional": ["deadline"]}},
    )
    params = received(serve(managed.lease(), 1))
    assert 0 < params["deadlineSeconds"] <= 90  # noqa: PLR2004 - the manifest's timeout


def test_residency_a_provider_that_doesnt_list_deadline_gets_none(
    starter_for: Callable[..., tuple[Starter, ManagedProvider]],
) -> None:
    _, managed = starter_for(resident=True)
    assert "deadlineSeconds" not in received(serve(managed.lease(), 1))


@pytest.mark.parametrize(
    ("in_manifest", "in_reply", "idempotent"),
    [(True, True, True), (True, None, False), (None, True, False), (True, False, False), (None, None, False)],
    ids=["both", "manifest-only", "reply-only", "reply-false", "neither"],
)
def test_residency_a_hook_is_idempotent_only_when_the_manifest_and_the_reply_both_declare_it(
    starter_for: Callable[..., tuple[Starter, ManagedProvider]],
    in_manifest: bool | None,
    in_reply: bool | None,
    idempotent: bool,
) -> None:
    """Fail closed: a hook that either side leaves out, or declares false, isn't idempotent, so nothing replays it."""
    hook: dict[str, Any] = {"kind": "kernel", "id": "build"}
    if in_reply is not None:
        hook["idempotent"] = in_reply
    starter, managed = starter_for(resident=True, idempotent=in_manifest, reply={"hooks": [hook]})
    with managed.lease() as lease:
        assert serve(lease, 1).coverage == "pass"
    [connection] = starter.connections
    assert (("kernel", "build") in connection.negotiated.idempotent) is idempotent


# ---- CAD-libraries D-44 as amended 2026-12-16: a leased cad-app/unfold call gets the host's unfold checks

UNFOLD = ("cad-app", "unfold")
DXF_DATA = b"0\nEOF\n"
UNFOLD_OUTPUT = {
    "thickness": 2.0,
    "flatSize": {"x": 66.523893, "y": 20.0},
    "flatArea": 1302.203535,
    "bends": [],
    "warnings": [],
    "readback": {"agrees": True, "problems": []},
}


def dxf_listing(role: str) -> dict[str, Any]:
    return {
        "path": "@out/LMP-0007.dxf",
        "mediaType": "image/vnd.dxf",
        "role": role,
        "bytes": len(DXF_DATA),
        "sha256": hashlib.sha256(DXF_DATA).hexdigest(),
    }


def unfold_on_lease(
    starter_for: Callable[..., tuple[Starter, ManagedProvider]], out: Path, dxf: Path, artifacts: list[Any]
) -> Any:
    """One cad-app/unfold call through a lease, whose provider writes the DXF and lists `artifacts`."""
    out.mkdir()
    _, managed = starter_for(
        resident=True,
        hook=UNFOLD,
        reply={"hooks": [{"kind": "cad-app", "id": "unfold"}]},
        setup=[{"op": "write", "path": "@out/LMP-0007.dxf", "text": DXF_DATA.decode()}],
        result={"output": UNFOLD_OUTPUT, "artifacts": artifacts},
    )
    lease = managed.lease()
    given = {"step": "/project/LMP-0007.step", "kFactor": 0.44, "dxf": str(dxf)}
    params = {"projectRoot": str(out.parent), "outDir": str(out), "input": given}
    try:
        return lease.call("cad-app/unfold", params).result(WAIT_SECONDS)
    finally:
        lease.release()


def test_residency_a_leased_unfold_pass_with_its_dxf_is_handed_over(
    starter_for: Callable[..., tuple[Starter, ManagedProvider]], tmp_path: Path
) -> None:
    out = tmp_path / "out"
    outcome = unfold_on_lease(starter_for, out, out / "LMP-0007.dxf", [dxf_listing("dxf")])
    assert outcome.failure is None
    assert outcome.coverage == "pass"
    assert [(each.name, each.role, each.data) for each in outcome.artifacts] == [
        ("LMP-0007.dxf", "dxf", DXF_DATA)
    ]


def test_residency_a_leased_unfold_pass_without_its_dxf_role_is_refused_with_output_invalid(
    starter_for: Callable[..., tuple[Starter, ManagedProvider]], tmp_path: Path
) -> None:
    out = tmp_path / "out"
    outcome = unfold_on_lease(starter_for, out, out / "LMP-0007.dxf", [dxf_listing("report")])
    assert outcome.failure is not None
    assert outcome.failure.code == "infra.provider.output_invalid"
    assert (
        outcome.failure.message
        == "a cad-app/unfold pass lacks the artifacts its input names: dxf LMP-0007.dxf"
    )
    assert outcome.coverage == "unknown"
    assert outcome.artifacts == ()


def test_residency_a_leased_unfold_dxf_outside_its_out_dir_is_refused_before_it_is_sent(
    starter_for: Callable[..., tuple[Starter, ManagedProvider]], tmp_path: Path
) -> None:
    outcome = unfold_on_lease(starter_for, tmp_path / "out", tmp_path / "LMP-0007.dxf", [dxf_listing("dxf")])
    assert outcome.failure is not None
    assert outcome.failure.code == "provider.invalid_params"
    assert outcome.failure.pointer == "/input/dxf"
    assert outcome.coverage == "unknown"


def test_residency_a_start_that_raises_after_its_spawn_is_a_named_failure_and_its_group_is_gone(
    tmp_path: Path, pids: Pids
) -> None:
    spawned: list[ProviderProcess] = []

    def start(
        *, deadlines: Deadlines, on_spawn: Callable[[Cancellation], None]
    ) -> Connection | ProviderFailure:
        sleeper = [sys.executable, "-c", "import time; time.sleep(60)"]
        spawned.append(ProviderProcess(sleeper, project_root=tmp_path, on_spawn=on_spawn))
        pids.known.append(spawned[0].pid)
        raise RuntimeError("the handshake thread can't start")

    managed = ManagedProvider(manifest(resident=True), start)
    lease = managed.lease()
    managed.close()
    assert lease.failure is not None
    assert (lease.failure.code, lease.failure.message) == (
        "infra.provider.spawn_failed",
        "the provider synthetic failed to start: the handshake thread can't start",
    )
    pids.assert_gone(spawned[0].pid)
    with pytest.raises(ProcessLookupError):
        os.killpg(spawned[0].pid, 0)


def test_residency_close_from_a_raw_futures_done_callback_hands_off_and_returns_before_the_close_works(
    starter_for: Callable[..., tuple[Starter, ManagedProvider]], monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(residency_module, "CLOSE_JOIN_SECONDS", 4.0)
    starter, managed = starter_for(resident=True, hold_shutdown="shutdown")
    lease = managed.lease()
    assert serve(lease, 1).coverage == "pass"
    lease.release()
    connection = managed._process.connection  # type: ignore[union-attr]  # noqa: SLF001 - the raw connection
    _, params = build(2, hold="held")
    future = connection.call(HookRequest("kernel", "build", params))
    seen: dict[str, Any] = {}
    returned = threading.Event()
    close_started = threading.Event()
    finish_close = managed._finish_close  # noqa: SLF001 - the close this provider's hand-off runs
    joins: list[tuple[threading.Thread, threading.Thread]] = []
    join = threading.Thread.join

    def record_finish_close() -> None:
        seen["close_thread"] = threading.current_thread()
        close_started.set()
        finish_close()

    def spy_join(self: threading.Thread, timeout: float | None = None) -> None:
        joins.append((threading.current_thread(), self))
        join(self, timeout)

    def close_from_the_future(_: Any) -> None:
        seen["callback_thread"] = threading.current_thread()
        managed.close()
        # the provider holds its shutdown until the test releases it, after this callback has returned
        seen["running"] = alive(starter.processes[0])
        returned.set()

    monkeypatch.setattr(managed, "_finish_close", record_finish_close)
    monkeypatch.setattr(threading.Thread, "join", spy_join)
    future.add_done_callback(close_from_the_future)
    starter.release("held")
    assert returned.wait(WAIT_SECONDS), "raw Future callback did not return before shutdown was released"
    monkeypatch.setattr(threading.Thread, "join", join)
    starter.release("shutdown")
    assert seen["running"], "the provider was gone before the callback returned"
    assert close_started.wait(WAIT_SECONDS)
    worker = seen["close_thread"]
    assert worker is not seen["callback_thread"], "the callback ran the close itself"
    assert worker.name == "provider-host-close"
    assert (seen["callback_thread"], worker) not in joins, "the callback joined the close's worker"
    assert wait_until(lambda: not alive(starter.processes[0]), WAIT_SECONDS)
    assert starter.processes[0].wait(0) == 0
