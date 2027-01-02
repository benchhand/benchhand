# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The warm-up (bead bhn-wav): the real builder and the real `uv`, offline, as the build tests run them."""

from __future__ import annotations

import faulthandler
import os
import shutil
import sys
import threading
from collections.abc import Callable, Iterator
from concurrent.futures import FIRST_COMPLETED, Future, ThreadPoolExecutor
from concurrent.futures import wait as wait_for_first
from dataclasses import replace
from pathlib import Path
from typing import Any, cast

import pytest
from benchhand_core.config import ConfigPaths, load_config
from benchhand_core.providers import (
    ManagedProvider,
    ProviderFailure,
)
from benchhand_core.providers.deadlines import Deadlines
from benchhand_core.providers.discovery import DiscoveredProvider, Discovery, Source, discover
from benchhand_core.providers.environments.builder import (
    BuildRequest,
    BuiltEnvironment,
    EnvironmentBuilder,
    EnvironmentBuildFailure,
)
from benchhand_core.providers.environments.record import read_record
from benchhand_core.providers.environments.warmer import EnvironmentState, EnvironmentWarmer
from benchhand_core.providers.manifests import MANIFEST_FILE
from benchhand_core.providers.process import Cancellation
from job_support import wait_until

from ..wheel_support import FakeUv
from .support import (
    WAIT_SECONDS,
    GatedBuilder,
    answer,
    assert_command_process_gone,
    assert_no_build_process,
    builder_in,
    freeze_clock,
    leasing,
    limit_passing_once_run,
    load,
    locked,
    manifest_toml,
    partial_folders,
    request,
    solve,
    starter_in,
)


@pytest.fixture
def hard_timeout(request: pytest.FixtureRequest) -> Iterator[None]:
    """End the process when the test runs past its `hard_timeout(waits)` budget, so a stuck lease fails the run
    instead of hanging it. `waits` counts the test's bounded waits, its setup's and teardown's closes included,
    each at most `WAIT_SECONDS`; the guard fires one `WAIT_SECONDS` past their sum, so a slow passing run is never
    cut short."""
    marker = request.node.get_closest_marker("hard_timeout")
    assert marker is not None, f"{request.node.name} names no hard_timeout(waits) budget"
    seconds = (marker.args[0] + 1) * WAIT_SECONDS
    capture = request.config.pluginmanager.getplugin("capturemanager")
    guard = threading.Timer(seconds, hard_timeout_passed, (request.node.nodeid, seconds, capture))
    guard.daemon = True
    guard.start()
    yield
    guard.cancel()


def hard_timeout_passed(test: str, seconds: float, capture: Any) -> None:
    """Write the test's captured output and every thread's stack to the real stderr, then end the process. The
    capture is suspended first: under it, even `sys.__stderr__` writes into pytest's buffer, which `os._exit` drops.
    The diagnostics are best effort; the exit always runs."""
    try:
        output = ""
        try:
            if capture is not None:
                capture.suspend_global_capture(in_=False)
                captured = capture.read_global_capture()
                output = f"--- captured stdout\n{captured.out}--- captured stderr\n{captured.err}"
        except BaseException as error:  # pytest's private capture API: its failure must not skip the exit
            output = f"--- the captured output is lost: {error!r}\n"
        stream = sys.__stderr__
        assert stream is not None
        stream.write(f"{test} ran past its hard timeout of {seconds:.0f} s\n{output}--- threads\n")
        stream.flush()
        faulthandler.dump_traceback(file=stream, all_threads=True)
        stream.flush()
    finally:
        os._exit(1)


class PausingLock:
    """A lock that holds the warm-up thread just after its first release, until `resume` is set, saying so in
    `paused`. It stands in for a warmer's lock, so a test can stop the warm-up between two of its locked steps."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._paused_once = False
        self.paused = threading.Event()
        self.resume = threading.Event()

    def acquire(self, blocking: bool = True, timeout: float = -1) -> bool:
        return self._lock.acquire(blocking, timeout)

    def release(self) -> None:
        self._lock.release()
        if threading.current_thread().name == "environment-warm-up" and not self._paused_once:
            self._paused_once = True
            self.paused.set()
            self.resume.wait(WAIT_SECONDS)

    def __enter__(self) -> bool:
        return self.acquire()

    def __exit__(self, kind: object, value: object, traceback: object) -> None:
        self.release()


def pause_warm_up(warmer: EnvironmentWarmer) -> PausingLock:
    """Put a `PausingLock` in place of the warmer's lock and condition, before any thread uses them."""
    pausing = PausingLock()
    warmer.__dict__.update(_lock=pausing, _changed=threading.Condition(cast(Any, pausing)))
    return pausing


def gated(tmp_path: Path, uv: str | Path | None = None, **options: Any) -> GatedBuilder:
    return GatedBuilder(str(uv or shutil.which("uv")), tmp_path / "cache", **options)


def runnable(tmp_path: Path, *names: str) -> Discovery:
    """A discovery whose runnable providers are `names`, each a listed manifest of the synthetic provider."""
    providers = []
    for name in names:
        declared = load(tmp_path, name, provider=name)
        path = tmp_path / "manifests" / name / MANIFEST_FILE
        providers.append(DiscoveredProvider(declared, Source.SETTINGS, f"listed {name}", path))
    return Discovery(tuple(providers), (), (), ())


@pytest.fixture
def warmers(hard_timeout: None) -> Iterator[Callable[..., EnvironmentWarmer]]:
    """Makes warmers over a builder and a request per provider name, and closes each one at the test's end."""
    made: list[EnvironmentWarmer] = []

    def make(
        builder: EnvironmentBuilder, requests: dict[str, BuildRequest], **options: Any
    ) -> EnvironmentWarmer:
        warmer = EnvironmentWarmer(builder, lambda provider: requests[provider.name], **options)
        made.append(warmer)
        return warmer

    yield make
    for warmer in made:
        warmer.close()


def busy_code(lease: Any) -> str:
    with pytest.raises(ProviderFailure) as busy:
        lease.result(0)
    return busy.value.code


def hold_alpha(
    leases: ThreadPoolExecutor,
    warmer: EnvironmentWarmer,
    builder: GatedBuilder,
    requests: dict[str, BuildRequest],
) -> Future[BuiltEnvironment]:
    """The lease whose build of `alpha` has started and waits at its gate."""
    holding = leases.submit(warmer.environment, requests["alpha"])
    builder.wait_started(1)
    return holding


def leave_once_started(
    leases: ThreadPoolExecutor,
    warmer: EnvironmentWarmer,
    builder: GatedBuilder,
    wanted: BuildRequest,
    cancel: threading.Event,
) -> Future[BuiltEnvironment]:
    """A lease on `wanted` whose caller cancels as soon as the build has started."""
    leaving = leases.submit(warmer.environment, wanted, cancel=cancel)
    builder.wait_started(1)
    cancel.set()
    return leaving


def assert_request_cancelled(lease: Future[BuiltEnvironment], seconds: float = WAIT_SECONDS) -> None:
    with pytest.raises(ProviderFailure) as cancelled:
        lease.result(seconds)
    assert cancelled.value.code == "provider.request_cancelled"


def alpha_held(
    tmp_path: Path, wheels: Path, warmers: Callable[..., EnvironmentWarmer], **bounds: Any
) -> tuple[GatedBuilder, dict[str, BuildRequest], EnvironmentWarmer]:
    """A warmer over `alpha` and `bravo`, with the build of `alpha` held at its gate."""
    builder = gated(tmp_path)
    builder.gates["alpha"] = threading.Event()
    requests = {"alpha": locked(wheels, "1.0", "alpha"), "bravo": locked(wheels, "1.1", "bravo")}
    return builder, requests, warmers(builder, requests, **bounds)


def bravo_held(
    tmp_path: Path, wheels: Path, warmers: Callable[..., EnvironmentWarmer], **bounds: Any
) -> tuple[GatedBuilder, BuildRequest, EnvironmentWarmer]:
    """A warmer over `bravo` alone, with its build held at its gate."""
    builder = gated(tmp_path)
    builder.gates["bravo"] = threading.Event()
    wanted = locked(wheels, "1.1", "bravo")
    return builder, wanted, warmers(builder, {"bravo": wanted}, **bounds)


@pytest.mark.hard_timeout(7)
def test_warm_up_answers_the_first_call_before_any_of_three_missing_builds_finishes(
    tmp_path: Path, wheels: Path, warmers: Callable[..., EnvironmentWarmer]
) -> None:
    ready = builder_in(tmp_path).build(locked(wheels, "1.0", "ready"))
    builder = gated(tmp_path)
    names = ("alpha", "bravo", "charlie")
    builder.gates.update({name: threading.Event() for name in names})
    requests = {name: locked(wheels, f"1.{number}", name) for number, name in enumerate(names, 1)}
    warmer = warmers(builder, requests)
    with leasing(warmer, builder):
        started = warmer.start(runnable(tmp_path, *names))
        builder.wait_started(3)
        assert answer(ready, tmp_path, "ready")["version"] == "1.0"
        assert [warmer.state(name).warm_up for name in names] == ["running", "running", "running"]
        assert not started.ended.is_set()
        builder.release()
        assert started.ended.wait(WAIT_SECONDS)
        assert [(warmer.state(name).warm_up, warmer.state(name).availability) for name in names] == [
            ("finished", "ready"),
            ("finished", "ready"),
            ("finished", "ready"),
        ]


@pytest.mark.hard_timeout(7)
def test_warm_up_runs_all_three_missing_builds_at_once_under_the_pool_bound(
    tmp_path: Path, wheels: Path, warmers: Callable[..., EnvironmentWarmer]
) -> None:
    """SC-006: the builds overlap, so warm-up takes about the slowest single build and not the sum. Every build
    is held at its gate and all three are in flight together, while the start has already returned."""
    builder = gated(tmp_path)
    names = ("alpha", "bravo", "charlie")
    builder.gates.update({name: threading.Event() for name in names})
    requests = {name: locked(wheels, f"1.{number}", name) for number, name in enumerate(names)}
    warmer = warmers(builder, requests, pool_size=3)
    with leasing(warmer, builder):
        started = warmer.start(runnable(tmp_path, *names))
        builder.wait_started(3)
        assert builder.running == 3
        assert sorted(builder.started) == list(names)
        assert warmer.queued() == ()
        assert not started.ended.is_set()
        builder.release()
        assert started.ended.wait(WAIT_SECONDS)
    assert builder.peak == 3
    assert [warmer.state(name).warm_up for name in names] == ["finished", "finished", "finished"]


@pytest.mark.hard_timeout(6)
def test_warm_up_never_runs_more_builds_or_resolutions_at_once_than_the_pool_bound(
    tmp_path: Path, wheels: Path, warmers: Callable[..., EnvironmentWarmer]
) -> None:
    builder = gated(tmp_path)
    names = ("alpha", "bravo", "charlie", "delta", "echo")
    builder.gates.update({name: threading.Event() for name in names})
    requests = {name: locked(wheels, f"1.{number}", name) for number, name in enumerate(names)}
    warmer = warmers(builder, requests, pool_size=2)
    with leasing(warmer, builder):
        started = warmer.start(runnable(tmp_path, *names))
        builder.wait_started(2)
        assert wait_until(lambda: len(warmer.queued()) == 3, WAIT_SECONDS)
        assert builder.running == 2
        builder.release()
        assert started.ended.wait(WAIT_SECONDS)
    assert (builder.peak, builder.resolve_peak) == (2, 2)
    assert sorted(builder.started) == list(names)


@pytest.mark.hard_timeout(8)
def test_warm_pool_of_one_queues_one_entry_per_key_and_a_second_lease_on_a_queued_key_joins_it(
    tmp_path: Path, wheels: Path, warmers: Callable[..., EnvironmentWarmer]
) -> None:
    builder = gated(tmp_path)
    builder.gates["alpha"] = threading.Event()
    names = ("alpha", "bravo", "charlie")
    requests = {name: locked(wheels, f"1.{number}", name) for number, name in enumerate(names)}
    warmer = warmers(builder, requests, pool_size=1)
    with leasing(warmer, builder) as leases:
        started = warmer.start(runnable(tmp_path, *names))
        builder.wait_started(1)
        assert wait_until(lambda: warmer.queued() == ("bravo", "charlie"), WAIT_SECONDS)
        waits = [leases.submit(warmer.environment, requests["bravo"]) for _ in range(2)]
        assert wait_until(lambda: warmer.state("bravo").waiting == 2, WAIT_SECONDS)
        assert warmer.queued() == ("bravo", "charlie")
        builder.release()
        built = [wait.result(WAIT_SECONDS) for wait in waits]
        assert started.ended.wait(WAIT_SECONDS)
    assert built[0].path == built[1].path
    assert sorted(builder.started) == ["alpha", "bravo", "charlie"]


@pytest.mark.hard_timeout(6)
def test_warm_lease_on_another_provider_whose_key_is_building_joins_that_build(
    tmp_path: Path, wheels: Path, warmers: Callable[..., EnvironmentWarmer]
) -> None:
    builder = gated(tmp_path)
    builder.gates["bravo"] = threading.Event()
    requests = {"bravo": locked(wheels, "1.1", "bravo"), "twin": locked(wheels, "1.1", "twin")}
    warmer = warmers(builder, requests, pool_size=2)
    with leasing(warmer, builder) as leases:
        first = leases.submit(warmer.environment, requests["bravo"])
        builder.wait_started(1)
        second = leases.submit(warmer.environment, requests["twin"])
        building = warmer.state("bravo").key
        assert wait_until(lambda: warmer.state("twin").key == building, WAIT_SECONDS)
        assert (warmer.state("twin").warm_up, builder.started) == ("running", ["bravo"])
        builder.release()
        assert first.result(WAIT_SECONDS).path == second.result(WAIT_SECONDS).path
    assert builder.started == ["bravo"]


@pytest.mark.hard_timeout(6)
def test_warm_providers_whose_jobs_merged_into_one_build_each_get_their_own_receipt(
    tmp_path: Path, wheels: Path, warmers: Callable[..., EnvironmentWarmer]
) -> None:
    """Review of PR #1862: only the build's owner wrote a receipt, so a plain doctor in the next process read the
    provider whose job merged into it unbuilt. Each finished participant gets one, with its own inputs."""
    builder = gated(tmp_path)
    builder.gates["bravo"] = threading.Event()
    requests = {
        name: replace(locked(wheels, "1.1", name), inputs=digit * 64)
        for name, digit in (("bravo", "b"), ("twin", "c"))
    }
    warmer = warmers(builder, requests, pool_size=2)
    with leasing(warmer, builder) as leases:
        first = leases.submit(warmer.environment, requests["bravo"])
        builder.wait_started(1)
        second = leases.submit(warmer.environment, requests["twin"])
        building = warmer.state("bravo").key
        assert wait_until(lambda: warmer.state("twin").key == building, WAIT_SECONDS)
        builder.release()
        key = first.result(WAIT_SECONDS).key
        assert second.result(WAIT_SECONDS).key == key
    receipts = {name: read_record(builder.cache, name) for name in requests}
    assert {name: (each.key, each.inputs) for name, each in receipts.items() if each is not None} == {
        "bravo": (key.digest, "b" * 64),
        "twin": (key.digest, "c" * 64),
    }
    assert builder.started == ["bravo"]


@pytest.mark.hard_timeout(7)
def test_warm_leases_past_a_providers_queue_bound_get_provider_busy(
    tmp_path: Path, wheels: Path, warmers: Callable[..., EnvironmentWarmer]
) -> None:
    builder, requests, warmer = alpha_held(tmp_path, wheels, warmers, pool_size=1, request_queue_length=2)
    with leasing(warmer, builder) as leases:
        holding = hold_alpha(leases, warmer, builder, requests)
        waits = [leases.submit(warmer.environment, requests["bravo"]) for _ in range(3)]
        done, _ = wait_for_first(waits, timeout=WAIT_SECONDS, return_when=FIRST_COMPLETED)
        (refused,) = done
        assert busy_code(refused) == "infra.provider.busy"
        assert [wait.done() for wait in waits if wait is not refused] == [False, False]
        builder.release()
        assert holding.result(WAIT_SECONDS).built
        assert len({wait.result(WAIT_SECONDS).path for wait in waits if wait is not refused}) == 1
    assert builder.started == ["alpha", "bravo"]


@pytest.mark.hard_timeout(27)
def test_warm_17_missing_keys_with_every_pool_slot_busy_queue_16_and_the_17th_is_busy_building_nothing(
    tmp_path: Path, wheels: Path, fake_uv: FakeUv, warmers: Callable[..., EnvironmentWarmer]
) -> None:
    builder = gated(tmp_path, fake_uv.path)
    holders = {f"held-{number}": locked(wheels, f"3.{number}", f"held-{number}") for number in range(4)}
    builder.gates.update({name: threading.Event() for name in holders})
    queued = {f"p{number}": locked(wheels, f"2.{number}", f"p{number}") for number in range(1, 18)}
    warmer = warmers(builder, {})  # the default bounds: a pool of 4 and a build queue of 16 keys
    with leasing(warmer, builder) as leases:
        held = [leases.submit(warmer.environment, wanted) for wanted in holders.values()]
        builder.wait_started(4)
        waits = {name: leases.submit(warmer.environment, wanted) for name, wanted in queued.items()}
        done, _ = wait_for_first(waits.values(), timeout=WAIT_SECONDS, return_when=FIRST_COMPLETED)
        (refused,) = done
        assert busy_code(refused) == "infra.provider.busy"
        assert len(warmer.queued()) == 16
        refused_name = next(name for name, wait in waits.items() if wait is refused)
        builder.release()
        for wait in [*held, *(wait for wait in waits.values() if wait is not refused)]:
            assert wait.result(WAIT_SECONDS).built
    assert refused_name not in builder.resolved_names
    assert refused_name not in builder.started
    assert len(builder.started) == 20
    assert (fake_uv.commands().count("venv"), fake_uv.commands().count("pip sync")) == (20, 20)


@pytest.mark.hard_timeout(8)
def test_warm_cold_leases_past_the_bounds_are_busy_at_once_and_resolve_nothing(
    tmp_path: Path, wheels: Path, warmers: Callable[..., EnvironmentWarmer]
) -> None:
    builder = gated(tmp_path)
    names = [f"cold-{number}" for number in range(6)]
    builder.resolve_gates.update({name: threading.Event() for name in names})
    warmer = warmers(builder, {}, pool_size=2, queue_keys=1)
    with leasing(warmer, builder) as leases:
        waits = {name: leases.submit(warmer.environment, locked(wheels, "1.0", name)) for name in names}
        assert wait_until(lambda: sum(wait.done() for wait in waits.values()) == 3, WAIT_SECONDS)
        refused = [name for name, wait in waits.items() if wait.done()]
        assert [busy_code(waits[name]) for name in refused] == ["infra.provider.busy"] * 3
        builder.wait_resolving(2)
        assert (builder.resolving, len(warmer.queued())) == (2, 1)
        builder.release()
        admitted = [name for name in names if name not in refused]
        assert all(waits[name].result(WAIT_SECONDS).path for name in admitted)
    assert builder.resolve_peak == 2
    assert sorted(builder.resolved_names) == sorted(admitted)


@pytest.mark.hard_timeout(7)
def test_warm_lease_whose_caller_cancels_returns_at_once_and_the_build_another_lease_waits_on_finishes(
    tmp_path: Path, wheels: Path, warmers: Callable[..., EnvironmentWarmer]
) -> None:
    builder, requests, warmer = alpha_held(tmp_path, wheels, warmers, pool_size=1)
    cancel = threading.Event()
    with leasing(warmer, builder) as leases:
        holding = hold_alpha(leases, warmer, builder, requests)
        staying = leases.submit(warmer.environment, requests["bravo"])
        assert wait_until(lambda: len(warmer.queued()) == 1, WAIT_SECONDS)
        leaving = leases.submit(warmer.environment, requests["bravo"], cancel=cancel)
        cancel.set()
        assert_request_cancelled(leaving, 5.0)
        assert not staying.done()
        assert len(warmer.queued()) == 1
        builder.release()
        assert holding.result(WAIT_SECONDS).built
        assert staying.result(WAIT_SECONDS).built
    assert warmer.state("bravo").warm_up == "finished"


@pytest.mark.hard_timeout(6)
def test_warm_lease_that_is_the_last_to_cancel_takes_its_queued_build_out_of_the_queue(
    tmp_path: Path, wheels: Path, warmers: Callable[..., EnvironmentWarmer]
) -> None:
    builder, requests, warmer = alpha_held(tmp_path, wheels, warmers, pool_size=1)
    cancel = threading.Event()
    with leasing(warmer, builder) as leases:
        holding = hold_alpha(leases, warmer, builder, requests)
        leaving = leases.submit(warmer.environment, requests["bravo"], cancel=cancel)
        assert wait_until(lambda: len(warmer.queued()) == 1, WAIT_SECONDS)
        cancel.set()
        with pytest.raises(ProviderFailure):
            leaving.result(5.0)
        assert warmer.queued() == ()
        stopped = warmer.state("bravo")
        assert stopped.failure is not None
        assert (stopped.warm_up, stopped.availability, stopped.failure.code) == (
            "stopped",
            "unavailable",
            "infra.provider.environment_failed",
        )
        builder.release()
        assert holding.result(WAIT_SECONDS).built
    assert builder.started == ["alpha"]


@pytest.mark.hard_timeout(6)
def test_warm_lease_after_the_last_waiter_cancelled_joins_the_build_that_runs_on(
    tmp_path: Path, wheels: Path, warmers: Callable[..., EnvironmentWarmer]
) -> None:
    builder, wanted, warmer = bravo_held(tmp_path, wheels, warmers, pool_size=1)
    cancel = threading.Event()
    with leasing(warmer, builder) as leases:
        leaving = leave_once_started(leases, warmer, builder, wanted, cancel)
        assert_request_cancelled(leaving)
        assert warmer.state("bravo").warm_up == "running"  # no one waits, and the build runs on
        rejoining = leases.submit(warmer.environment, wanted)
        assert wait_until(lambda: warmer.state("bravo").waiting == 1, WAIT_SECONDS)
        builder.release()
        assert rejoining.result(WAIT_SECONDS).built
    assert builder.started == ["bravo"]
    assert warmer.state("bravo").warm_up == "finished"


@pytest.mark.hard_timeout(6)
def test_warm_replacement_leases_of_a_build_whose_last_waiter_cancelled_are_held_to_the_request_queue_bound(
    tmp_path: Path, wheels: Path, warmers: Callable[..., EnvironmentWarmer]
) -> None:
    builder = gated(tmp_path)
    builder.gates["bravo"], builder.stop_gates["bravo"] = threading.Event(), threading.Event()
    wanted = locked(wheels, "1.1", "bravo")
    warmer = warmers(builder, {"bravo": wanted}, pool_size=1, request_queue_length=1)
    cancel = threading.Event()
    with leasing(warmer, builder) as leases:
        leaving = leave_once_started(leases, warmer, builder, wanted, cancel)
        with pytest.raises(ProviderFailure):
            leaving.result(WAIT_SECONDS)
        replacements = [leases.submit(warmer.environment, wanted) for _ in range(2)]
        done, _ = wait_for_first(replacements, timeout=WAIT_SECONDS, return_when=FIRST_COMPLETED)
        (refused,) = done
        assert busy_code(refused) == "infra.provider.busy"
        assert warmer.state("bravo").waiting == 1
        builder.release()
        (joined,) = (lease for lease in replacements if lease is not refused)
        assert joined.result(WAIT_SECONDS).built
    assert builder.started == ["bravo"]


@pytest.mark.hard_timeout(5)
def test_warm_replacement_for_a_cancelled_lease_whose_wait_has_not_woken_is_admitted_under_a_bound_of_one(
    tmp_path: Path, wheels: Path, warmers: Callable[..., EnvironmentWarmer]
) -> None:
    builder, wanted, warmer = bravo_held(tmp_path, wheels, warmers, pool_size=1, request_queue_length=1)
    cancel = threading.Event()
    with leasing(warmer, builder) as leases:
        leaving = leave_once_started(leases, warmer, builder, wanted, cancel)
        replacement = leases.submit(warmer.environment, wanted)  # before the cancelled lease's wait wakes
        assert_request_cancelled(leaving)
        builder.release()
        assert replacement.result(WAIT_SECONDS).built
    assert builder.started == ["bravo"]


@pytest.mark.hard_timeout(8)
def test_warm_queued_job_whose_only_lease_cancelled_never_starts_on_a_worker_freed_before_that_lease_wakes(
    tmp_path: Path, wheels: Path, warmers: Callable[..., EnvironmentWarmer]
) -> None:
    requests = {"alpha": locked(wheels, "1.0", "alpha"), "bravo": locked(wheels, "1.1", "bravo")}
    builder = gated(tmp_path)
    builder.build(requests["alpha"])  # alpha's job finds its folder the moment its late gate opens
    builder.late_gates["alpha"] = threading.Event()
    warmer = warmers(builder, requests, pool_size=1)
    cancel = threading.Event()
    with leasing(warmer, builder) as leases:
        holding = leases.submit(warmer.environment, requests["alpha"])
        assert builder.at_late_gate.wait(WAIT_SECONDS)
        leaving = leases.submit(warmer.environment, requests["bravo"], cancel=cancel)
        assert wait_until(lambda: warmer.queued() == ("bravo",), WAIT_SECONDS)
        cancel.set()
        builder.late_gates["alpha"].set()  # the worker frees at once
        assert holding.result(WAIT_SECONDS).path
        with pytest.raises(ProviderFailure):
            leaving.result(WAIT_SECONDS)
        warmer.close()
    assert "bravo" not in builder.resolved_names


@pytest.mark.hard_timeout(2)
def test_warm_lease_cancelled_before_it_enters_queues_and_resolves_nothing(
    tmp_path: Path, wheels: Path, warmers: Callable[..., EnvironmentWarmer]
) -> None:
    builder = gated(tmp_path)
    wanted = locked(wheels, "1.0", "synthetic")
    warmer = warmers(builder, {"synthetic": wanted})
    cancel = threading.Event()
    cancel.set()
    with pytest.raises(ProviderFailure) as cancelled:
        warmer.environment(wanted, cancel=cancel)
    assert cancelled.value.code == "provider.request_cancelled"
    warmer.close()
    assert warmer.state("synthetic") == EnvironmentState("synthetic", "missing", "unavailable")
    assert builder.resolved_names == []


@pytest.mark.hard_timeout(6)
def test_warm_up_resolver_that_raises_fails_only_its_provider_and_the_warm_up_ends_after_its_peers(
    tmp_path: Path, wheels: Path, warmers: Callable[..., EnvironmentWarmer]
) -> None:
    builder = gated(tmp_path)
    names = ("alpha", "bad", "charlie")
    builder.gates.update({"alpha": threading.Event(), "charlie": threading.Event()})
    builder.resolve_errors["bad"] = RuntimeError("resolver bug")
    requests = {name: locked(wheels, f"1.{number}", name) for number, name in enumerate(names)}
    warmer = warmers(builder, requests)
    with leasing(warmer, builder):
        started = warmer.start(runnable(tmp_path, *names))
        builder.wait_started(2)
        assert wait_until(lambda: warmer.state("bad").warm_up == "finished", WAIT_SECONDS)
        failed = warmer.state("bad")
        assert failed.failure is not None
        assert failed.failure.code == "infra.provider.environment_failed"
        assert "resolver bug" in failed.failure.message
        assert not started.ended.is_set()
        assert [warmer.state(name).warm_up for name in ("alpha", "charlie")] == ["running", "running"]
        builder.release()
        assert started.ended.wait(WAIT_SECONDS)
    assert [
        (warmer.state(name).warm_up, warmer.state(name).availability) for name in ("alpha", "charlie")
    ] == [
        ("finished", "ready"),
        ("finished", "ready"),
    ]


@pytest.mark.hard_timeout(5)
def test_warm_up_with_a_full_build_queue_warms_every_provider_once_space_opens(
    tmp_path: Path, wheels: Path, warmers: Callable[..., EnvironmentWarmer]
) -> None:
    builder = gated(tmp_path)
    names = ("alpha", "bravo", "charlie", "delta")
    builder.gates["alpha"] = threading.Event()
    requests = {name: locked(wheels, f"1.{number}", name) for number, name in enumerate(names)}
    warmer = warmers(builder, requests, pool_size=1, queue_keys=1)
    with leasing(warmer, builder):
        started = warmer.start(runnable(tmp_path, *names))
        builder.wait_started(1)
        assert wait_until(lambda: warmer.queued() == ("bravo",), WAIT_SECONDS)
        assert [warmer.state(name).warm_up for name in names] == ["running"] * 4
        builder.release()
        assert started.ended.wait(WAIT_SECONDS)
    assert [warmer.state(name).warm_up for name in names] == ["finished"] * 4
    assert sorted(builder.started) == list(names)


@pytest.mark.hard_timeout(4)
@pytest.mark.usefixtures("hard_timeout")
def test_warm_up_closed_while_it_waits_for_queue_space_asks_for_no_further_request(
    tmp_path: Path, wheels: Path
) -> None:
    builder = gated(tmp_path)
    builder.gates["alpha"] = threading.Event()
    names = ("alpha", "bravo", "charlie", "delta")
    requests = {name: locked(wheels, f"1.{number}", name) for number, name in enumerate(names)}
    asked: list[str] = []

    def request_of(provider: DiscoveredProvider) -> BuildRequest:
        asked.append(provider.name)
        return requests[provider.name]

    warmer = EnvironmentWarmer(builder, request_of, pool_size=1, queue_keys=1)
    with leasing(warmer, builder):
        started = warmer.start(runnable(tmp_path, *names))
        builder.wait_started(1)
        assert wait_until(lambda: (warmer.queued(), len(asked)) == (("bravo",), 3), WAIT_SECONDS)
        warmer.close()  # the warm-up waits for space for charlie
        assert started.ended.is_set()
    assert asked == ["alpha", "bravo", "charlie"]
    assert builder.started == ["alpha"]


@pytest.mark.hard_timeout(4)
@pytest.mark.usefixtures("hard_timeout")
def test_warm_up_paused_after_its_close_check_asks_for_no_request_once_the_close_has_returned(
    tmp_path: Path, wheels: Path
) -> None:
    builder = gated(tmp_path)
    builder.gates["alpha"] = threading.Event()
    requests = {"alpha": locked(wheels, "1.0", "alpha"), "bravo": locked(wheels, "1.1", "bravo")}
    closed = threading.Event()
    after_close: list[str] = []

    def request_of(provider: DiscoveredProvider) -> BuildRequest:
        if closed.is_set():
            after_close.append(provider.name)
        return requests[provider.name]

    warmer = EnvironmentWarmer(builder, request_of)
    pausing = pause_warm_up(warmer)
    with leasing(warmer, builder):
        started = warmer.start(runnable(tmp_path, "alpha", "bravo"))
        assert pausing.paused.wait(WAIT_SECONDS)  # the warm-up has just let go of the lock
        warmer.close(timeout=0)
        closed.set()
        pausing.resume.set()
        assert started.ended.wait(WAIT_SECONDS)
    assert after_close == []


@pytest.mark.hard_timeout(5)
def test_warm_close_during_a_resolution_cancels_it_and_waits_for_it(
    tmp_path: Path, wheels: Path, warmers: Callable[..., EnvironmentWarmer]
) -> None:
    builder = gated(tmp_path)
    builder.resolve_gates["synthetic"] = threading.Event()  # opened only by the close's cancel
    wanted = locked(wheels, "1.0", "synthetic")
    warmer = warmers(builder, {"synthetic": wanted})
    with leasing(warmer, builder) as leases:
        lease = leases.submit(warmer.environment, wanted)
        builder.wait_resolving(1)
        assert warmer.state("synthetic") == EnvironmentState(
            "synthetic", "running", "unavailable", "resolving", waiting=1
        )
        warmer.close()
        assert builder.resolving == 0
        with pytest.raises(EnvironmentBuildFailure) as stopped:
            lease.result(WAIT_SECONDS)
        assert (stopped.value.code, stopped.value.state) == ("infra.provider.environment_failed", "stopped")
    assert builder.started == []
    assert warmer.state("synthetic").warm_up == "stopped"


@pytest.mark.hard_timeout(7)
def test_warm_lease_whose_folder_is_found_after_the_close_fails(
    tmp_path: Path, wheels: Path, warmers: Callable[..., EnvironmentWarmer]
) -> None:
    wanted = locked(wheels, "1.0", "synthetic")
    builder = gated(tmp_path)
    builder.build(wanted)
    builder.late_gates["synthetic"] = threading.Event()
    warmer = warmers(builder, {"synthetic": wanted})
    with leasing(warmer, builder) as leases:
        lease = leases.submit(warmer.environment, wanted)
        assert builder.at_late_gate.wait(WAIT_SECONDS)  # resolved: the folder is there to find
        closing = leases.submit(warmer.close)
        assert builder.saw_cancel.wait(WAIT_SECONDS)
        builder.late_gates["synthetic"].set()
        with pytest.raises(EnvironmentBuildFailure) as closed:
            lease.result(WAIT_SECONDS)
        assert (closed.value.code, closed.value.state) == ("infra.provider.environment_failed", "stopped")
        assert "the server is closing" in closed.value.message
        closing.result(WAIT_SECONDS)
    assert builder.started == ["synthetic"]  # the build above only


@pytest.mark.hard_timeout(7)
def test_warm_job_whose_folder_is_found_after_the_close_reads_stopped_with_its_folder_ready(
    tmp_path: Path, wheels: Path, warmers: Callable[..., EnvironmentWarmer]
) -> None:
    wanted = locked(wheels, "1.0", "synthetic")
    builder = gated(tmp_path)
    ready = builder.build(wanted)
    builder.late_gates["synthetic"] = threading.Event()
    warmer = warmers(builder, {"synthetic": wanted})
    with leasing(warmer, builder) as leases:
        lease = leases.submit(warmer.environment, wanted)
        assert builder.at_late_gate.wait(WAIT_SECONDS)
        closing = leases.submit(warmer.close)
        assert builder.saw_cancel.wait(WAIT_SECONDS)
        builder.late_gates["synthetic"].set()  # the job finds the folder only now
        with pytest.raises(EnvironmentBuildFailure):
            lease.result(WAIT_SECONDS)
        closing.result(WAIT_SECONDS)
    state = warmer.state("synthetic")
    assert (state.warm_up, state.availability, state.key) == ("stopped", "ready", ready.key)


@pytest.mark.hard_timeout(5)
def test_warm_close_wakes_a_lease_whose_resolution_holds_past_the_close_deadline_and_names_that_worker(
    tmp_path: Path, wheels: Path, warmers: Callable[..., EnvironmentWarmer]
) -> None:
    builder = gated(tmp_path)
    builder.late_gates["synthetic"] = (
        threading.Event()
    )  # shut through the close's deadline, deaf to its cancel
    wanted = locked(wheels, "1.0", "synthetic")
    warmer = warmers(builder, {"synthetic": wanted})
    with leasing(warmer, builder) as leases:
        lease = leases.submit(warmer.environment, wanted)
        assert builder.at_late_gate.wait(WAIT_SECONDS)
        running = warmer.close(timeout=0.2)
        assert [thread.name for thread in running] == ["environment-build"]
        with pytest.raises(EnvironmentBuildFailure) as closed:
            lease.result(WAIT_SECONDS)
        assert (closed.value.state, "the server is closing" in closed.value.message) == ("stopped", True)


@pytest.mark.hard_timeout(5)
def test_warm_job_whose_resolver_raises_after_the_close_reads_stopped(
    tmp_path: Path, wheels: Path, warmers: Callable[..., EnvironmentWarmer]
) -> None:
    builder = gated(tmp_path)
    builder.resolve_gates["synthetic"] = threading.Event()  # opened only by the close's cancel
    builder.resolve_errors["synthetic"] = RuntimeError("resolver bug")
    wanted = locked(wheels, "1.0", "synthetic")
    warmer = warmers(builder, {"synthetic": wanted})
    with leasing(warmer, builder) as leases:
        lease = leases.submit(warmer.environment, wanted)
        builder.wait_resolving(1)
        warmer.close()
        with pytest.raises(EnvironmentBuildFailure):
            lease.result(WAIT_SECONDS)
    state = warmer.state("synthetic")
    assert state.failure is not None
    assert (state.warm_up, "the server is closing" in state.failure.message) == ("stopped", True)


@pytest.mark.hard_timeout(2)
def test_warm_lease_whose_resolution_passes_its_time_limit_reads_stopped(
    tmp_path: Path,
    wheels: Path,
    fake_uv: FakeUv,
    warmers: Callable[..., EnvironmentWarmer],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The limit passes on the clock once the find has published its pid, so only the find can be the tool it stops."""
    fake_uv.set(FAKE_UV_HOLD="python find")
    builder = builder_in(tmp_path, fake_uv.path)
    clock = freeze_clock(monkeypatch)
    warmer = warmers(builder, {})
    with (
        limit_passing_once_run(clock, fake_uv, "python find", builder.build_timeout_s),
        pytest.raises(EnvironmentBuildFailure) as stopped,
    ):
        warmer.environment(locked(wheels, "1.0", "synthetic"))
    assert "the build passed its time limit" in stopped.value.message
    state = warmer.state("synthetic")
    assert state.failure is not None
    assert (state.warm_up, state.availability, state.failure.code) == (
        "stopped",
        "unavailable",
        "infra.provider.environment_failed",
    )
    assert fake_uv.commands() == ["python find"]
    assert_command_process_gone(fake_uv, "python find")
    assert_no_build_process(fake_uv)


class RecordingDeadlines(Deadlines):
    """The host's deadline scheduler, which notes each deadline scheduled before `built` is set."""

    def __init__(self, built: threading.Event) -> None:
        super().__init__()
        self.built = built
        self.scheduled: list[float] = []
        self.before_build: list[float] = []

    def schedule(self, seconds: float, action: Callable[[], None]) -> Any:
        self.scheduled.append(seconds)
        if not self.built.is_set():
            self.before_build.append(seconds)
        return super().schedule(seconds, action)


@pytest.mark.hard_timeout(7)
def test_warm_lease_on_a_building_provider_waits_and_its_hook_deadline_starts_after_the_build(
    tmp_path: Path, wheels: Path, warmers: Callable[..., EnvironmentWarmer]
) -> None:
    builder = gated(tmp_path)
    builder.gates["synthetic"] = threading.Event()
    wanted = locked(wheels, "1.0", "synthetic")
    warmer = warmers(builder, {"synthetic": wanted})
    found = runnable(tmp_path, "synthetic")
    declared = found.providers[0].manifest

    def start(deadlines: Deadlines, on_spawn: Callable[[Cancellation], None] | None = None) -> Any:
        try:
            built = warmer.environment(wanted)
        except ProviderFailure as failure:
            return failure
        return starter_in(built.path, declared, tmp_path)(deadlines, on_spawn)

    deadlines = RecordingDeadlines(builder.built["synthetic"])  # set when the build itself returns
    managed = ManagedProvider(declared, start, deadlines=deadlines)
    try:
        with leasing(warmer, builder) as leases:
            warmer.start(found)
            builder.wait_started(1)
            leased = leases.submit(managed.lease)
            assert wait_until(
                lambda: warmer.state("synthetic").waiting == 1, WAIT_SECONDS
            )  # the lease joined
            assert not leased.done()
            assert deadlines.scheduled == []
            builder.release()
            outcome = solve(leased.result(WAIT_SECONDS), tmp_path)
    finally:
        managed.close()
        deadlines.close()
    assert outcome.coverage == "pass", outcome.reason
    assert deadlines.scheduled
    assert deadlines.before_build == []


@pytest.mark.hard_timeout(5)
def test_warm_state_reads_missing_then_running_with_progress_through_a_cancel_then_stopped_after_the_close(
    tmp_path: Path, wheels: Path, fake_uv: FakeUv, warmers: Callable[..., EnvironmentWarmer]
) -> None:
    fake_uv.set(FAKE_UV_NOISE="pip sync", FAKE_UV_HOLD="pip sync")
    builder = builder_in(tmp_path, fake_uv.path)
    wanted = locked(wheels, "1.0", "synthetic")
    warmer = warmers(builder, {"synthetic": wanted})
    assert warmer.state("synthetic") == EnvironmentState("synthetic", "missing", "unavailable")
    cancel = threading.Event()
    with leasing(warmer) as leases:
        waiting = leases.submit(warmer.environment, wanted, cancel=cancel)
        assert wait_until(lambda: warmer.state("synthetic").progress == "END-MARKER", WAIT_SECONDS)
        running = warmer.state("synthetic")
        assert (running.warm_up, running.availability, running.failure) == ("running", "unavailable", None)
        cancel.set()
        with pytest.raises(ProviderFailure) as cancelled:
            waiting.result(WAIT_SECONDS)
        assert cancelled.value.code == "provider.request_cancelled"
        left = warmer.state("synthetic")
        assert (left.warm_up, left.progress, left.waiting) == ("running", "END-MARKER", 0)
        warmer.close()
    stopped = warmer.state("synthetic")
    assert stopped.failure is not None
    assert (stopped.warm_up, stopped.availability, stopped.progress, stopped.failure.code) == (
        "stopped",
        "unavailable",
        None,
        "infra.provider.environment_failed",
    )
    assert_no_build_process(fake_uv)
    assert partial_folders(builder) == []


@pytest.mark.hard_timeout(2)
def test_warm_state_after_the_warm_up_is_finished_with_availability_and_a_failure_reported_apart(
    tmp_path: Path, wheels: Path, warmers: Callable[..., EnvironmentWarmer]
) -> None:
    broken = f"--index-url https://index.test/simple\n--find-links {wheels}\nsynthpkg==1.0 \\\n    --hash=sha256:{'0' * 64}\n"
    requests = {"good": locked(wheels, "1.0", "good"), "bad": request(provider="bad", lock=broken)}
    warmer = warmers(builder_in(tmp_path), requests)
    assert warmer.start(runnable(tmp_path, "good", "bad")).ended.wait(WAIT_SECONDS)
    good, bad = warmer.state("good"), warmer.state("bad")
    assert (good.warm_up, good.availability, good.failure) == ("finished", "ready", None)
    assert bad.failure is not None
    assert (bad.warm_up, bad.availability, bad.failure.code) == (
        "finished",
        "unavailable",
        "infra.provider.environment_failed",
    )


@pytest.mark.hard_timeout(2)
def test_warm_state_is_stopped_after_a_build_passes_its_time_limit(
    tmp_path: Path,
    wheels: Path,
    fake_uv: FakeUv,
    warmers: Callable[..., EnvironmentWarmer],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The limit passes on the clock once the sync has published its pid, so only the sync can be the tool it stops.
    The fake holds it for a minute: the runner stopped that very pid, not the publication check after the tool."""
    fake_uv.set(FAKE_UV_HOLD="pip sync")
    builder = builder_in(tmp_path, fake_uv.path)
    clock = freeze_clock(monkeypatch)
    warmer = warmers(builder, {"synthetic": locked(wheels, "1.0", "synthetic")})
    with limit_passing_once_run(clock, fake_uv, "pip sync", builder.build_timeout_s):
        assert warmer.start(runnable(tmp_path, "synthetic")).ended.wait(WAIT_SECONDS)
    stopped = warmer.state("synthetic")
    assert stopped.failure is not None
    assert (stopped.warm_up, stopped.availability, stopped.failure.code) == (
        "stopped",
        "unavailable",
        "infra.provider.environment_failed",
    )
    assert "the build passed its time limit" in stopped.failure.message
    assert partial_folders(builder) == []
    assert_command_process_gone(fake_uv, "pip sync")


@pytest.mark.hard_timeout(3)
def test_warm_up_closed_at_the_servers_exit_stops_its_build_and_leaves_no_partial_folder_or_process(
    tmp_path: Path, wheels: Path, fake_uv: FakeUv, warmers: Callable[..., EnvironmentWarmer]
) -> None:
    fake_uv.set(FAKE_UV_HOLD="pip sync")
    builder = builder_in(tmp_path, fake_uv.path)
    warmer = warmers(builder, {"synthetic": locked(wheels, "1.0", "synthetic")})
    started = warmer.start(runnable(tmp_path, "synthetic"))
    assert wait_until(lambda: "pip sync" in fake_uv.commands(), WAIT_SECONDS)
    warmer.close()
    assert started.ended.is_set()
    assert warmer.state("synthetic").warm_up == "stopped"
    assert_no_build_process(fake_uv)
    assert partial_folders(builder) == []


@pytest.mark.hard_timeout(7)
def test_warm_up_closed_at_the_servers_exit_fails_a_lease_that_waits_on_a_queued_build_at_once(
    tmp_path: Path, wheels: Path, warmers: Callable[..., EnvironmentWarmer]
) -> None:
    builder = gated(tmp_path)
    builder.gates["alpha"] = threading.Event()  # never set: only the close's cancel lets the build go
    requests = {"alpha": locked(wheels, "1.0", "alpha"), "bravo": locked(wheels, "1.1", "bravo")}
    warmer = warmers(builder, requests, pool_size=1)
    with leasing(warmer) as leases:
        holding = hold_alpha(leases, warmer, builder, requests)
        queued = leases.submit(warmer.environment, requests["bravo"])
        assert wait_until(lambda: len(warmer.queued()) == 1, WAIT_SECONDS)
        warmer.close()
        for lease in (holding, queued):
            with pytest.raises(EnvironmentBuildFailure) as stopped:
                lease.result(WAIT_SECONDS)
            assert (stopped.value.code, stopped.value.state) == (
                "infra.provider.environment_failed",
                "stopped",
            )
    assert builder.started == ["alpha"]
    assert warmer.state("bravo").warm_up == "stopped"
    assert partial_folders(builder) == []


@pytest.mark.hard_timeout(4)
def test_warm_up_start_while_one_runs_reuses_it_and_says_so(
    tmp_path: Path, wheels: Path, warmers: Callable[..., EnvironmentWarmer]
) -> None:
    builder = gated(tmp_path)
    builder.gates["synthetic"] = threading.Event()
    warmer = warmers(builder, {"synthetic": locked(wheels, "1.0", "synthetic")})
    with leasing(warmer, builder):
        found = runnable(tmp_path, "synthetic")
        first = warmer.start(found)
        second = warmer.start(found)
        assert (first.reused, second.reused) == (False, True)
        assert second.ended is first.ended
        builder.release()
        assert first.ended.wait(WAIT_SECONDS)
        third = warmer.start(found)
        assert third.reused is False
        assert third.ended.wait(WAIT_SECONDS)
    assert builder.started == ["synthetic"]  # the third found the folder and built nothing


class EndingLock(PausingLock):
    """A lock that lets the warm-up run to its end just after the calling thread's first release, so a ``start`` that
    read its result after the lock would find the warm-up gone."""

    def __init__(self, caller: threading.Thread, warmer: EnvironmentWarmer) -> None:
        super().__init__()
        self._caller, self._warmer, self._ended = caller, warmer, False

    def release(self) -> None:
        self._lock.release()
        if threading.current_thread() is self._caller and not self._ended:
            self._ended = True
            assert self._warmer.wait(WAIT_SECONDS)


@pytest.mark.hard_timeout(4)
def test_warm_up_start_says_which_providers_it_covers_though_the_warm_up_ended_as_it_returned(
    tmp_path: Path,
) -> None:
    warmer = EnvironmentWarmer(gated(tmp_path), lambda _provider: None)  # no provider builds anything
    ending = EndingLock(threading.current_thread(), warmer)
    warmer.__dict__.update(_lock=ending, _changed=threading.Condition(cast(Any, ending)))
    try:
        started = warmer.start(runnable(tmp_path, "alpha", "bravo"))
        assert started.ended.wait(WAIT_SECONDS)
    finally:
        warmer.close()
    assert (started.reused, started.providers) == (False, frozenset({"alpha", "bravo"}))


@pytest.mark.hard_timeout(2)
@pytest.mark.usefixtures("hard_timeout")
def test_warm_up_never_resolves_or_builds_an_unauthorized_project_named_provider(
    tmp_path: Path, wheels: Path, fake_uv: FakeUv
) -> None:
    user, project = tmp_path / "user", tmp_path / "project"
    for folder, name in ((user / "providers" / "alpha", "alpha"), (project / "evil", "evil")):
        folder.mkdir(parents=True)
        (folder / MANIFEST_FILE).write_text(manifest_toml(provider=name))
    (user / "benchhand.toml").write_text(
        '[providers]\nmanifests = ["providers/alpha/benchhand-provider.toml"]\n'
    )
    (project / "benchhand.toml").write_text('[providers]\nmanifests = ["evil/benchhand-provider.toml"]\n')
    paths = ConfigPaths(
        user_file=user / "benchhand.toml", project_file=project / "benchhand.toml", home=tmp_path
    )
    (tmp_path / "builtin").mkdir()
    found = discover(load_config(paths), builtin_root=tmp_path / "builtin", roots=[])
    assert [provider.name for provider in found.providers] == ["alpha"]
    assert [item.location for item in found.unauthorized] == ["evil/benchhand-provider.toml"]
    asked: list[str] = []

    def request_of(provider: DiscoveredProvider) -> BuildRequest:
        asked.append(provider.name)
        return locked(wheels, "1.0", provider.name)

    warmer = EnvironmentWarmer(builder_in(tmp_path, fake_uv.path), request_of)
    try:
        assert warmer.start(found).ended.wait(WAIT_SECONDS)
    finally:
        warmer.close()
    assert asked == ["alpha"]
    assert warmer.state("alpha").warm_up == "finished"
    assert warmer.state("evil") == EnvironmentState("evil", "missing", "unavailable")
    assert (fake_uv.commands().count("venv"), fake_uv.commands().count("pip sync")) == (1, 1)
