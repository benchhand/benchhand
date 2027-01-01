# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""Provider-backed jobs (spec 010 FR-047 to FR-050, SC-010; research R15): one request on the connection of a
synthetic provider, run as the `JobWork` of spec 004's job service, with real processes. The tests whose names
hold `chain` start the job from the body of a synthetic `sync-or-job` tool through spec 011's `Chain.call`."""

from __future__ import annotations

import json
import os
import threading
import time
from collections.abc import Callable, Iterator
from concurrent.futures import ThreadPoolExecutor
from contextlib import ExitStack
from dataclasses import dataclass, field, replace
from pathlib import Path
from typing import Any

import benchhand_core.providers.deadlines as deadlines_module
import benchhand_core.providers.jobs as jobs_module
import pytest
from benchhand_contracts import schema_at
from benchhand_contracts.models.envelope.envelope_schema import EnvelopeStatus
from benchhand_contracts.models.jobs.job_schema import JobProgress, JobStatus
from benchhand_contracts.models.tool.descriptor_schema import Access, ExecutionMode
from benchhand_contracts.models.tool.registry_schema import ContractReference
from benchhand_core.envelope.builder import ResultParts, build
from benchhand_core.jobs import (
    JobKind,
    JobKinds,
    JobService,
    JobStart,
    ProviderNotApproved,
    Replayed,
    Started,
    WorkLaunch,
    start_job,
)
from benchhand_core.jobs.journal import StartUndetermined
from benchhand_core.jobs.keys import IDEMPOTENCY_KEY_FIELD
from benchhand_core.jobs.service import LAUNCH_FAILED
from benchhand_core.middleware import BoundTool, CallContext, CallState, Chain, Surface
from benchhand_core.middleware.registry import ToolSchemas
from benchhand_core.providers import Deadlines, ManagedProvider
from benchhand_core.providers.jobs import ProviderRequestWork, provider_request_spec
from benchhand_core.storage.atomic import write_atomic
from job_support import EMPTY_RESULT, Pids, wait_until
from middleware.conftest import NO_PAYLOAD_ID
from pydantic import JsonValue
from test_job_start_transaction import COMMIT, Faults, open_service

from api.chain_jobs import JOB_START_INPUT_ID, completion_entry, output_schema
from api.provider_host.support import Clock, Gate
from api.test_chain_acceptance import checked_stamp, descriptor
from api.test_provider_lifetime import group_members
from api.test_provider_residency import (
    WAIT_SECONDS,
    Starter,
    group_of_parent,
    in_flight,
    manifest,
    running,
    serve,
)

GRACE = 0.5  # the cancel grace of these tests, which the protocol fixes at 5 s
KIND = "synthetic/sweep"
JOB = "synthetic.provider_job"


@dataclass
class Recording:
    """A launcher that keeps each work it launched, in order."""

    inner: Callable[[WorkLaunch], ProviderRequestWork]
    works: list[ProviderRequestWork] = field(default_factory=list)

    def __call__(self, launch: WorkLaunch) -> ProviderRequestWork:
        work = self.inner(launch)
        self.works.append(work)
        return work


@dataclass
class Bench:
    service: JobService
    starter_for: Callable[..., tuple[Starter, ManagedProvider]]
    numbers: list[int] = field(default_factory=list)

    def next_number(self) -> int:
        self.numbers.append(len(self.numbers) + 1)
        return self.numbers[-1]

    def start(
        self, provider: ManagedProvider, *, key: str | None = None, **input_fields: Any
    ) -> tuple[str, Recording]:
        """Start a job of one `kernel/build` request to `provider`; its job id and what launched its work. The
        test holds no lease: the launcher takes the job's own."""
        method, params = request(self.next_number(), **input_fields)
        spec = provider_request_spec(KIND, self.service, provider, method, params)
        recording = Recording(spec.launcher)  # type: ignore[arg-type]
        arguments: dict[str, JsonValue] = {} if key is None else {IDEMPOTENCY_KEY_FIELD: key}
        start = JobStart(JOB, arguments, replace(spec, launcher=recording), finaliser=EMPTY_RESULT)
        return self.service.start(start).job_id, recording

    def status(self, job_id: str) -> JobStatus:
        return self.service.status(job_id).status

    def ended(self, job_id: str) -> JobStatus:
        assert wait_until(
            lambda: self.status(job_id) not in (JobStatus.queued, JobStatus.running), WAIT_SECONDS
        ), "the job never ended"
        return self.status(job_id)


def request(number: int, **input_fields: Any) -> tuple[str, dict[str, Any]]:
    params = {"projectRoot": "/project", "outDir": f"/project/out/{number}", "input": input_fields}
    return "kernel/build", params


@pytest.fixture
def bench(service: JobService, starter_for: Callable[..., tuple[Starter, ManagedProvider]]) -> Bench:
    return Bench(service, starter_for)


@pytest.fixture
def starter_for(tmp_path: Path, pids: Pids, monkeypatch: pytest.MonkeyPatch) -> Iterator[Callable[..., Any]]:
    monkeypatch.setattr(deadlines_module, "CANCEL_GRACE_SECONDS", GRACE)
    made: list[tuple[Starter, ManagedProvider]] = []

    def make(
        *, resident: bool, deadlines: Deadlines | None = None, **config: Any
    ) -> tuple[Starter, ManagedProvider]:
        declared = manifest(resident=resident)
        folder = tmp_path / f"provider-{len(made)}"
        folder.mkdir()
        starter = Starter(folder, declared, pids, **config)
        managed = ManagedProvider(declared, starter, deadlines=deadlines)
        made.append((starter, managed))
        return starter, managed

    with ExitStack() as cleanup:  # every provider and process is closed, whichever close raises
        yield make
        for starter, managed in made:
            for process in starter.processes:
                cleanup.callback(process.close)
            cleanup.callback(managed.close)  # run first: the stack unwinds in reverse


def progress_of(bench: Bench, job_id: str) -> JobProgress:
    return bench.service.status(job_id).progress


class _HeldEnd:
    """The event a work's end is awaited on, whose wait is held by a gate: it ends when the work does or when the gate
    expires, and the gate records the timeout it was given."""

    def __init__(self, done: threading.Event, gate: Gate) -> None:
        self._done, self._gate = done, gate

    def set(self) -> None:
        self._done.set()

    def is_set(self) -> bool:
        return self._done.is_set()

    def wait(self, timeout: float | None = None) -> bool:
        self._gate.begin(timeout)
        while not self._done.is_set():
            if self._gate.expired.is_set():
                return False
            self._gate.expired.wait(0.005)
        return True


class HeldWrite:
    """The first output a provider job writes waits for `go`; every later one is written at once."""

    def __init__(self) -> None:
        self.entered = threading.Event()
        self.go = threading.Event()
        self.threads: list[str] = []
        self._lock = threading.Lock()

    def __call__(self, path: Path, data: bytes) -> None:
        with self._lock:
            first = not self.entered.is_set()
            self.entered.set()
            self.threads.append(threading.current_thread().name)
        if first:
            self.go.wait(WAIT_SECONDS)
        write_atomic(path, data)


@pytest.fixture
def held_write(service: JobService, monkeypatch: pytest.MonkeyPatch) -> Iterator[HeldWrite]:
    """Holds the first output write; it is let go before the service closes."""
    held = HeldWrite()
    monkeypatch.setattr(jobs_module, "write_atomic", held)
    yield held
    held.go.set()


# ---- FR-048: progress


def test_a_provider_jobs_progress_reaches_the_job_service(bench: Bench) -> None:
    starter, managed = bench.starter_for(resident=True)
    half = {
        "jsonrpc": "2.0",
        "method": "$/progress",
        "params": {"id": "@id", "fraction": 0.5, "message": "half"},
    }
    job_id, _ = bench.start(managed, hold="held", before_result=[half])
    assert wait_until(lambda: progress_of(bench, job_id).fraction == 0.5, WAIT_SECONDS)
    assert progress_of(bench, job_id).message == "half"
    assert bench.status(job_id) is JobStatus.running
    starter.release("held")
    assert bench.ended(job_id) is JobStatus.succeeded


# ---- FR-047: the provider id, and the exit status


def test_the_works_provider_id_is_the_providers_manifest_name_and_the_registration_must_list_it(
    bench: Bench,
) -> None:
    _, managed = bench.starter_for(resident=True)
    job_id, recording = bench.start(managed)
    bench.ended(job_id)
    [work] = recording.works
    assert work.provider_id == "synthetic"
    assert managed.leases == 0

    def kind(providers: frozenset[str]) -> JobKind[JobProgress]:
        def factory(arguments: JobProgress) -> Any:
            return provider_request_spec(
                "test/provider", bench.service, managed, *request(bench.next_number())
            )

        return JobKind(
            "test/provider",
            JobProgress,
            repeatable=True,
            factory=factory,
            providers=providers,
        )

    refused = JobKinds()
    refused.register(kind(frozenset({"another-provider"})))
    with pytest.raises(ProviderNotApproved):
        refused.start_of(
            "test/provider",
            {"fraction": None, "message": None},
            project_root=bench.service.project_root,
            finaliser=EMPTY_RESULT,
        )
    assert bench.service.list_jobs() == [bench.service.status(job_id)]
    assert managed.leases == 0  # the refused kind's work took no lease
    approved = JobKinds()
    approved.register(kind(frozenset({"synthetic"})))
    start = approved.start_of(
        "test/provider",
        {"fraction": None, "message": None},
        project_root=bench.service.project_root,
        finaliser=EMPTY_RESULT,
    )
    assert start.spec.provider_id == "synthetic"  # type: ignore[union-attr]
    assert managed.leases == 0  # nor does an approved one before its launch


def test_a_finished_request_reports_exit_status_0_and_a_failed_one_1_and_each_gives_its_lease_back(
    bench: Bench,
) -> None:
    _, managed = bench.starter_for(resident=True)
    answered, answered_work = bench.start(managed)
    assert bench.ended(answered) is JobStatus.succeeded
    assert bench.service.status(answered).exit_code == 0
    assert answered_work.works[0].terminate(GRACE) == 0
    assert managed.leases == 0

    failing_starter, failing = bench.starter_for(resident=False, fault="hook-error")
    failed, failed_work = bench.start(failing)
    assert bench.ended(failed) is JobStatus.failed
    assert bench.service.status(failed).exit_code == 1
    assert failed_work.works[0].terminate(GRACE) == 1
    assert failing.leases == 0
    assert failing_starter.processes[0].wait(WAIT_SECONDS) == 0  # the failed request gave the last hold back


def test_a_launch_that_fails_once_it_has_its_lease_gives_the_lease_back(
    bench: Bench, monkeypatch: pytest.MonkeyPatch
) -> None:
    _, managed = bench.starter_for(resident=True)

    def broken(*_: Any) -> ProviderRequestWork:
        raise OSError("the work could not be built")

    monkeypatch.setattr(jobs_module, "ProviderRequestWork", broken)
    with pytest.raises(OSError, match="could not be built"):
        bench.start(managed)
    [handle] = bench.service.list_jobs()
    assert (handle.status, handle.error) == (JobStatus.failed, LAUNCH_FAILED)
    assert managed.leases == 0


# ---- FR-047, spec 004 FR-050: a start the service launches later, or never


@pytest.fixture
def faulty(project: Path, monkeypatch: pytest.MonkeyPatch, bench: Bench) -> Iterator[tuple[Bench, Faults]]:
    """A bench on a service whose journal statements fail as its `Faults` say."""
    faults = Faults()
    with ExitStack() as services:
        yield Bench(open_service(project, services, monkeypatch, faults), bench.starter_for), faults


def test_a_start_the_service_launches_later_takes_its_lease_at_the_launch_and_gives_it_back_once(
    faulty: tuple[Bench, Faults],
) -> None:
    jobs, faults = faulty
    starter, managed = jobs.starter_for(resident=True)
    faults.arm(COMMIT, "after")  # the row reached the file, then the COMMIT raised
    with pytest.raises(StartUndetermined):
        jobs.start(managed, key="sweep:late", hold="held")
    assert (starter.starts, managed.leases) == (0, 0)  # nothing launched, so nothing leased
    job_id, _ = jobs.start(managed, key="sweep:late", hold="held")  # the retry's reread confirms it
    assert wait_until(lambda: "kernel/build" in starter.methods(1), WAIT_SECONDS)
    assert starter.methods(1).count("kernel/build") == 1
    assert managed.leases == 1
    starter.release("held")
    assert jobs.ended(job_id) is JobStatus.succeeded
    assert managed.leases == 0


@pytest.mark.parametrize("end", ["dropped", "closed"])
def test_a_start_whose_confirmation_is_dropped_or_whose_service_closes_first_takes_no_lease(
    faulty: tuple[Bench, Faults], end: str
) -> None:
    jobs, faults = faulty
    starter, managed = jobs.starter_for(resident=True)
    faults.arm(COMMIT, "before" if end == "dropped" else "after")
    with pytest.raises(StartUndetermined):
        jobs.start(managed, key="sweep:never", hold="held")
    if end == "dropped":
        assert jobs.service.list_jobs() == []  # the reread finds no row, and drops the start
    else:
        jobs.service.close()  # the close launches no unconfirmed start
    assert (starter.starts, managed.leases) == (0, 0)


# ---- FR-049, SC-010: cancel


@pytest.fixture
def clock() -> Iterator[Clock]:
    """A clock of the provider's timers that moves only when the test moves it."""
    controlled = Clock()
    yield controlled
    controlled.deadlines.close()


@pytest.mark.parametrize("on_cancel", ["cancelled", None], ids=["honoured", "ignored"])
def test_cancelling_ends_the_job_cancelled_by_the_cancel_or_the_kill_at_the_end_of_the_grace(
    bench: Bench, clock: Clock, on_cancel: str | None
) -> None:
    starter, managed = bench.starter_for(resident=True, deadlines=clock.deadlines)
    job_id, _ = bench.start(managed, hold="held", on_cancel=on_cancel)
    assert wait_until(lambda: "kernel/build" in starter.methods(1), WAIT_SECONDS)
    with ThreadPoolExecutor(1) as pool:
        cancelling = pool.submit(bench.service.cancel, job_id)
        assert wait_until(lambda: starter.methods(1).count("$/cancelRequest") == 1, WAIT_SECONDS)
        if on_cancel is None:
            # the provider ignores the cancel: until the clock reaches the end of the grace it is neither killed nor
            # is the job over
            assert clock.armed(GRACE)
            assert running(starter.processes[0].pid)
            assert not cancelling.done()
            clock.advance(GRACE)
        handle = cancelling.result(WAIT_SECONDS)
    assert handle.status is JobStatus.cancelled
    assert starter.methods(1).count("$/cancelRequest") == 1
    assert managed.leases == 0
    if on_cancel is None:
        assert starter.processes[0].wait(WAIT_SECONDS) != 0  # the group was killed at the end of the grace
    else:
        assert running(starter.processes[0].pid)  # honoured: the cancel ended it, and no group kill came


def test_a_cancel_whose_terminate_times_out_still_ends_the_job_cancelled_at_the_next_reap(
    bench: Bench, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The work's wait is cut below the cancel grace, so its terminate raises before the group kill ends it."""
    monkeypatch.setattr(jobs_module, "STOP_MARGIN_SECONDS", -GRACE / 2)
    starter, managed = bench.starter_for(resident=True)
    job_id, _ = bench.start(managed, hold="held")  # ignores the cancel
    assert wait_until(lambda: "kernel/build" in starter.methods(1), WAIT_SECONDS)
    with pytest.raises(TimeoutError):
        bench.service.cancel(job_id)
    assert starter.processes[0].wait(WAIT_SECONDS) != 0  # the grace ran out: the group was killed
    assert bench.ended(job_id) is JobStatus.cancelled
    assert managed.leases == 0


def test_a_cancel_whose_terminate_times_out_on_the_answers_write_keeps_the_job_until_it_ends_cancelled(
    bench: Bench, held_write: HeldWrite, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The provider honours the cancel, but the answer's write is held past the work's wait: the work hasn't
    exited, so the cancel raises and the job and its lease stay the work's. The cancel the service accepted still
    decides the status, at the reap after the write."""
    monkeypatch.setattr(deadlines_module, "CANCEL_GRACE_SECONDS", 5.0)
    monkeypatch.setattr(jobs_module, "STOP_MARGIN_SECONDS", -4.0)  # the work waits 1 s, far past the reply
    starter, managed = bench.starter_for(resident=True)
    job_id, _ = bench.start(managed, hold="held", on_cancel="cancelled")
    assert wait_until(lambda: "kernel/build" in starter.methods(1), WAIT_SECONDS)
    with pytest.raises(TimeoutError):
        bench.service.cancel(job_id)
    assert held_write.entered.is_set()
    assert bench.status(job_id) is JobStatus.running
    assert managed.leases == 1
    held_write.go.set()
    assert bench.ended(job_id) is JobStatus.cancelled
    assert managed.leases == 0


def test_a_cancel_after_the_answer_came_sends_nothing_and_the_job_keeps_its_answer(
    bench: Bench, held_write: HeldWrite
) -> None:
    starter, managed = bench.starter_for(resident=True)
    job_id, recording = bench.start(managed, hold="held", on_cancel="cancelled")
    assert wait_until(lambda: "kernel/build" in starter.methods(1), WAIT_SECONDS)
    starter.release("held")
    assert held_write.entered.wait(WAIT_SECONDS)  # answered: the output is still being written
    [work] = recording.works
    assert work.settled() and not work.exited()
    threading.Timer(GRACE / 2, held_write.go.set).start()
    handle = bench.service.cancel(job_id)
    assert (handle.status, handle.exit_code) == (JobStatus.succeeded, 0)
    assert "$/cancelRequest" not in starter.methods(1)
    assert managed.leases == 0


@pytest.fixture
def lease_ends(monkeypatch: pytest.MonkeyPatch) -> list[object]:
    """Each end of a lease that held a provider's process, in order."""
    ended: list[object] = []
    original = ManagedProvider.lease_ends

    def counted(managed: ManagedProvider, process: Any) -> None:
        ended.append(process)
        original(managed, process)

    monkeypatch.setattr(ManagedProvider, "lease_ends", counted)
    return ended


def answered_while_its_write_is_held(
    bench: Bench, held_write: HeldWrite, monkeypatch: pytest.MonkeyPatch
) -> tuple[str, Starter, ManagedProvider]:
    """A job whose request has its answer, whose write of that answer is held, and whose work waits 0.5 s for
    the write in a stop."""
    monkeypatch.setattr(jobs_module, "STOP_MARGIN_SECONDS", WRITE_WAIT - GRACE)
    starter, managed = bench.starter_for(resident=True)
    job_id, recording = bench.start(managed, hold="held", on_cancel="cancelled")
    assert wait_until(lambda: "kernel/build" in starter.methods(1), WAIT_SECONDS)
    starter.release("held")
    assert held_write.entered.wait(WAIT_SECONDS)
    [work] = recording.works
    assert work.settled() and not work.exited()
    return job_id, starter, managed


WRITE_WAIT = 0.5  # how long a stop of the held-write jobs waits for the write


def test_a_cancel_while_a_settled_answer_is_written_past_the_works_wait_never_fails_the_job(
    bench: Bench, held_write: HeldWrite, monkeypatch: pytest.MonkeyPatch, lease_ends: list[object]
) -> None:
    """The work keeps the job and its lease until the write ends: the cancel can't wait that long, so it raises,
    and the job, answered before the cancel, ends `succeeded` at the reap after the write."""
    job_id, starter, managed = answered_while_its_write_is_held(bench, held_write, monkeypatch)
    with pytest.raises(TimeoutError):
        bench.service.cancel(job_id)
    assert bench.status(job_id) is JobStatus.running
    assert managed.leases == 1
    held_write.go.set()
    assert bench.ended(job_id) is JobStatus.succeeded
    assert bench.service.status(job_id).exit_code == 0
    assert "$/cancelRequest" not in starter.methods(1)
    assert (managed.leases, len(lease_ends)) == (0, 1)


def test_a_writer_that_ends_right_after_the_works_wait_timed_out_is_recorded_with_its_real_outcome(
    bench: Bench, held_write: HeldWrite, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The write ends between the terminate's timeout and the service's recheck of `exited()`: the cancel still
    raises and keeps the job tracked, and the next reap, a status read, records `succeeded`, the saved answer, not a failure
    to read the exit status."""
    job_id, _, managed = answered_while_its_write_is_held(bench, held_write, monkeypatch)
    terminate = ProviderRequestWork.terminate

    def terminate_then_finish_the_write(work: ProviderRequestWork, grace_seconds: float) -> int:
        try:
            return terminate(work, grace_seconds)
        finally:
            held_write.go.set()
            assert wait_until(work.exited, WAIT_SECONDS)

    monkeypatch.setattr(ProviderRequestWork, "terminate", terminate_then_finish_the_write)
    with pytest.raises(TimeoutError):
        bench.service.cancel(job_id)
    handle = bench.service.status(job_id)  # reaps the work that ended: still tracked, not failed
    assert (handle.status, handle.exit_code, handle.error) == (JobStatus.succeeded, 0, None)
    assert managed.leases == 0


def test_closing_while_a_settled_answer_is_written_waits_for_the_write_and_keeps_the_jobs_success(
    bench: Bench, held_write: HeldWrite, monkeypatch: pytest.MonkeyPatch, lease_ends: list[object]
) -> None:
    """The close waits for the write within its bound, then raises with the job still the work's and its lease
    held. The close after the write ends records the job `succeeded`, and the lease is released once."""
    job_id, starter, managed = answered_while_its_write_is_held(bench, held_write, monkeypatch)
    monkeypatch.setattr(
        jobs_module, "STOP_MARGIN_SECONDS", 0.25
    )  # the wait is the cancel grace and this margin
    wait_gate = Gate()  # the work's wait for its end, held by the test in place of a timer
    terminate = ProviderRequestWork.terminate

    def holding_the_wait(work: ProviderRequestWork, grace_seconds: float) -> int:
        work._done = _HeldEnd(work._done, wait_gate)  # type: ignore[assignment]
        return terminate(work, grace_seconds)

    monkeypatch.setattr(ProviderRequestWork, "terminate", holding_the_wait)
    closed: list[BaseException] = []

    def close() -> None:
        try:
            bench.service.close()
        except BaseException as error:  # noqa: BLE001 - what the close raised is what the test reads
            closed.append(error)

    closing = threading.Thread(target=close, daemon=True)
    closing.start()
    assert wait_gate.entered.wait(WAIT_SECONDS)  # the close waits for the work's end, within its bound
    assert wait_gate.timeouts == [pytest.approx(GRACE + 0.25)]
    assert closing.is_alive()  # the write is held: the close has not given up, whatever the scheduler does
    wait_gate.expire()  # the bound runs out with the write still held
    closing.join(WAIT_SECONDS)
    assert not closing.is_alive()
    (raised_error,) = closed
    assert isinstance(raised_error, ExceptionGroup)
    assert raised_error.subgroup(TimeoutError) is not None
    assert bench.status(job_id) is JobStatus.running  # the work's still: not failed
    assert (managed.leases, lease_ends) == (1, [])
    held_write.go.set()
    assert wait_until(lambda: lease_ends != [], WAIT_SECONDS)
    bench.service.close()
    assert bench.status(job_id) is JobStatus.succeeded
    assert bench.service.status(job_id).exit_code == 0
    assert "$/cancelRequest" not in starter.methods(1)
    assert (managed.leases, len(lease_ends)) == (0, 1)


def test_a_cold_start_that_hangs_in_initialize_doesnt_hold_up_the_cancel_of_a_running_job(
    bench: Bench,
) -> None:
    """SC-010: the second job's launch starts its provider outside the service's lock, so the first job's
    cancel reaches its provider and ends the job as cancelled, without killing the provider, while the second
    provider still hangs in `initialize` (its timer is 60 s)."""
    starter, managed = bench.starter_for(resident=True)
    job_id, _ = bench.start(managed, hold="held", on_cancel="cancelled")
    assert wait_until(lambda: "kernel/build" in starter.methods(1), WAIT_SECONDS)
    cold_starter, cold = bench.starter_for(resident=True, fault="hang")
    launches: list[BaseException] = []

    def start_cold() -> None:
        try:
            bench.start(cold)
        except BaseException as error:  # noqa: BLE001 - the close of the stuck start fails its launch
            launches.append(error)

    starting = threading.Thread(target=start_cold, daemon=True)
    cancels: list[JobStatus] = []
    cancelling = threading.Thread(
        target=lambda: cancels.append(bench.service.cancel(job_id).status), daemon=True
    )
    try:
        starting.start()
        assert wait_until(lambda: "initialize" in cold_starter.methods(1), WAIT_SECONDS)
        cancelling.start()
        cancelling.join(WAIT_SECONDS)
        assert "$/cancelRequest" in starter.methods(1), "the cancel never reached the provider"
        assert cancels == [JobStatus.cancelled]
        assert starting.is_alive()  # the cold start still hangs: the cancel didn't wait for it
        assert running(starter.processes[0].pid)  # the provider answered the cancel: its group wasn't killed
    finally:
        cold.close()  # kills the stuck start, whose launch then fails
        starting.join(WAIT_SECONDS)
        cancelling.join(WAIT_SECONDS)
    assert len(launches) == 1
    assert managed.leases == 0 and cold.leases == 0


def test_a_cold_start_confirmed_late_during_a_cancel_doesnt_hold_the_cancel_of_another_job(
    faulty: tuple[Bench, Faults],
) -> None:
    """SC-010: a start whose confirmation failed is confirmed by the catch-up of an unrelated job's cancel. Its
    launch, which hangs in `initialize` (its timer is 60 s), runs on a thread of its own, so the cancel reaches
    its provider and ends its job as cancelled, without killing the provider."""
    jobs, faults = faulty
    starter, managed = jobs.starter_for(resident=True)
    job_id, _ = jobs.start(managed, hold="held", on_cancel="cancelled")
    assert wait_until(lambda: "kernel/build" in starter.methods(1), WAIT_SECONDS)
    cold_starter, cold = jobs.starter_for(resident=True, fault="hang")
    faults.arm(COMMIT, "after")  # the row reached the file, then the COMMIT raised
    with pytest.raises(StartUndetermined):
        jobs.start(cold, key="sweep:cold")
    assert cold_starter.starts == 0  # unconfirmed: nothing launched yet
    cancels: list[JobStatus] = []
    cancelling = threading.Thread(
        target=lambda: cancels.append(jobs.service.cancel(job_id).status), daemon=True
    )
    try:
        cancelling.start()
        cancelling.join(WAIT_SECONDS)
        assert "$/cancelRequest" in starter.methods(1), "the cancel never reached the provider"
        assert cancels == [JobStatus.cancelled]
        assert running(starter.processes[0].pid)  # the provider answered the cancel: its group wasn't killed
        assert wait_until(lambda: "initialize" in cold_starter.methods(1), WAIT_SECONDS)  # it did launch
    finally:
        cold.close()  # kills the stuck start, whose launch then fails
        cancelling.join(WAIT_SECONDS)
    assert (managed.leases, cold.leases) == (0, 0)


def test_the_kill_of_an_ignoring_resident_provider_fails_its_other_request_provider_exited(
    bench: Bench,
) -> None:
    starter, managed = bench.starter_for(resident=True)
    job_id, _ = bench.start(managed, hold="held")
    with managed.lease() as lease:
        other = in_flight(lease, 99)
        assert wait_until(lambda: starter.methods(1).count("kernel/build") == 2, WAIT_SECONDS)
        assert bench.service.cancel(job_id).status is JobStatus.cancelled
        failure = other.result(WAIT_SECONDS).failure
    assert failure is not None
    assert failure.code == "infra.provider.exited"


# ---- FR-050: several jobs, a dropped call, a busy provider


def test_two_jobs_on_one_resident_provider_share_an_identity_and_finish_separately(bench: Bench) -> None:
    starter, managed = bench.starter_for(resident=True)
    first, first_recording = bench.start(managed, hold="one")
    second, second_recording = bench.start(managed, hold="two")
    assert wait_until(lambda: starter.methods(1).count("kernel/build") == 2, WAIT_SECONDS)
    [one], [two] = first_recording.works, second_recording.works
    assert one.identity == two.identity
    assert one.identity.pid == starter.processes[0].pid
    assert managed.leases == 2
    starter.release("one")
    assert bench.ended(first) is JobStatus.succeeded
    assert bench.status(second) is JobStatus.running
    assert not two.exited()
    assert managed.leases == 1
    starter.release("two")
    assert bench.ended(second) is JobStatus.succeeded
    assert managed.leases == 0


def test_one_jobs_held_output_write_doesnt_hold_up_another_jobs_cancel_reply(
    bench: Bench, held_write: HeldWrite
) -> None:
    """The answer of the first job is written off the connection's reader, so the reader still reads the
    provider's reply to the second job's cancel within the grace, and the provider isn't killed."""
    starter, managed = bench.starter_for(resident=True)
    first, _ = bench.start(managed, hold="one")
    second, _ = bench.start(managed, hold="two", on_cancel="cancelled")
    assert wait_until(lambda: starter.methods(1).count("kernel/build") == 2, WAIT_SECONDS)
    starter.release("one")
    assert held_write.entered.wait(WAIT_SECONDS)
    assert bench.service.cancel(second).status is JobStatus.cancelled
    assert "$/cancelRequest" in starter.methods(1)
    # The reply was read while the first write was held: the group wasn't killed at the end of the grace.
    assert running(starter.processes[0].pid)
    assert "provider-reader" not in held_write.threads
    held_write.go.set()
    assert bench.ended(first) is JobStatus.succeeded
    assert managed.leases == 0


def test_the_job_holds_its_own_lease_so_a_dropped_call_doesnt_end_the_request_and_its_end_releases_it(
    bench: Bench,
) -> None:
    """The starting call holds no lease of its own and is gone once it answered `pending`: the work's lease alone
    keeps the provider, which isn't resident, up, and its release at the request's end shuts it down."""
    starter, managed = bench.starter_for(resident=False)
    job_id, _ = bench.start(managed, hold="held")
    assert wait_until(lambda: "kernel/build" in starter.methods(1), WAIT_SECONDS)
    assert managed.leases == 1
    time.sleep(0.5)  # a quiet period: the dropped call's end would end the job, with no event to wait for
    assert bench.status(job_id) is JobStatus.running
    assert "shutdown" not in starter.methods(1)
    starter.release("held")
    assert bench.ended(job_id) is JobStatus.succeeded
    assert managed.leases == 0
    assert starter.processes[0].wait(WAIT_SECONDS) == 0  # the request's end gave the last hold back
    assert starter.methods(1)[-2:] == ["shutdown", "exit"]


def test_a_second_request_to_the_resident_provider_is_served_while_the_job_runs(bench: Bench) -> None:
    starter, managed = bench.starter_for(resident=True)
    job_id, _ = bench.start(managed, hold="held")
    assert wait_until(lambda: "kernel/build" in starter.methods(1), WAIT_SECONDS)
    with managed.lease() as lease:
        assert serve(lease, 50).coverage == "pass"
    assert bench.status(job_id) is JobStatus.running
    assert starter.starts == 1
    starter.release("held")
    assert bench.ended(job_id) is JobStatus.succeeded


# ---- FR-047: the start passes spec 011's chain


@dataclass
class ChainBench:
    service: JobService
    chain: Chain
    project: Path
    started: list[int] = field(default_factory=list)
    calls: int = 0

    def call(self, key: str) -> tuple[Any, dict[str, Any]]:
        self.calls += 1
        context = CallContext(
            project_root=self.project,
            session_id="session",
            call_id=f"call-{self.calls}",
            benchhand_version="0.0.0",
            surface=Surface.mcp,
        )
        raw = json.dumps({"kind": KIND, "arguments": {}, IDEMPOTENCY_KEY_FIELD: key}).encode()
        envelope = self.chain.call(JOB, raw, context)
        audit = [e for e in self._audit() if e["call_id"] == context.call_id]
        return envelope, audit[0]

    def _audit(self) -> list[dict[str, Any]]:
        from api.chain_jobs import audit_entries  # noqa: PLC0415 - one use

        return audit_entries(self.service)


@pytest.fixture
def chain_bench(bench: Bench, project: Path) -> tuple[ChainBench, Starter, ManagedProvider]:
    starter, managed = bench.starter_for(resident=True)
    holder: list[ChainBench] = []

    def body(call: CallState) -> Any:
        method, params = request(bench.next_number(), hold="held", on_cancel="cancelled")
        spec = provider_request_spec(KIND, bench.service, managed, method, params)
        start = JobStart(JOB, call.arguments or {}, spec, finaliser=call.job_finaliser())
        outcome = start_job(bench.service, start)
        if isinstance(outcome, Started | Replayed):  # a replay launched nothing, so it took no lease
            holder[0].started.append(1 if isinstance(outcome, Started) else 0)
            return build(ResultParts(status=EnvelopeStatus.pending, job=outcome.handle))
        raise AssertionError(outcome)

    declared = descriptor(JOB, Access.write, ExecutionMode.sync_or_job).model_copy(
        update={"idempotency_key": IDEMPOTENCY_KEY_FIELD}
    )
    schemas = ToolSchemas(
        input=ContractReference.model_validate({"id": JOB_START_INPUT_ID, "version": "0.1.0"}),
        payload=ContractReference.model_validate({"id": NO_PAYLOAD_ID, "version": "0.1.0"}),
        input_schema=schema_at(JOB_START_INPUT_ID),
        output_schema=output_schema(),
    )
    chain = Chain({JOB: BoundTool(declared, body)}, schemas={JOB: schemas})
    holder.append(ChainBench(bench.service, chain, project))
    return holder[0], starter, managed


def test_a_provider_job_started_through_the_chain_answers_pending_with_the_job_id_in_stamp_and_audit(
    chain_bench: tuple[ChainBench, Starter, ManagedProvider],
) -> None:
    chained, starter, _ = chain_bench
    envelope, entry = chained.call("sweep:1")
    assert envelope.status is EnvelopeStatus.pending, envelope.findings
    assert envelope.job is not None
    job_id = envelope.job.job_id
    stamp = checked_stamp(envelope, entry)
    assert (stamp["tool"], entry["tool"], entry["status"]) == (JOB, JOB, "pending")
    assert entry["job_id"] == job_id
    assert wait_until(lambda: "kernel/build" in starter.methods(1), WAIT_SECONDS)
    starter.release("held")
    assert wait_until(lambda: chained.service.status(job_id).status is JobStatus.succeeded, WAIT_SECONDS)


def test_a_retry_through_the_chain_with_the_same_key_returns_the_same_job_and_sends_no_second_request(
    chain_bench: tuple[ChainBench, Starter, ManagedProvider],
) -> None:
    chained, starter, managed = chain_bench
    first, _ = chained.call("sweep:2")
    assert wait_until(lambda: "kernel/build" in starter.methods(1), WAIT_SECONDS)
    assert managed.leases == 1
    second, _ = chained.call("sweep:2")
    assert managed.leases == 1  # the replay took none
    assert second.status is EnvelopeStatus.pending
    assert first.job is not None and second.job is not None
    assert second.job.job_id == first.job.job_id
    assert chained.started == [1, 0]  # started once, replayed once
    assert len(chained.service.list_jobs()) == 1
    with managed.lease() as lease:
        assert serve(lease, 60).coverage == "pass"  # the one resident connection serves both
    assert starter.methods(1).count("kernel/build") == 2  # the job's request and this one, not a third
    assert starter.starts == 1
    starter.release("held")
    assert wait_until(
        lambda: chained.service.status(first.job.job_id).status is JobStatus.succeeded, WAIT_SECONDS
    )
    assert managed.leases == 0


def test_the_finaliser_of_the_chain_writes_one_completion_audit_entry_with_the_job_id(
    chain_bench: tuple[ChainBench, Starter, ManagedProvider],
) -> None:
    chained, starter, _ = chain_bench
    envelope, _ = chained.call("sweep:3")
    assert envelope.job is not None
    job_id = envelope.job.job_id
    assert wait_until(lambda: "kernel/build" in starter.methods(1), WAIT_SECONDS)
    starter.release("held")
    assert wait_until(lambda: chained.service.status(job_id).status is JobStatus.succeeded, WAIT_SECONDS)
    entry = completion_entry(chained.service, job_id)
    assert (entry["status"], entry["tool"], entry["job_id"]) == ("ok", JOB, job_id)
    chained.service.reap()
    assert completion_entry(chained.service, job_id) == entry  # still the one entry


def test_closing_the_host_through_the_chain_cancels_the_request_and_leaves_no_provider_process(
    chain_bench: tuple[ChainBench, Starter, ManagedProvider],
) -> None:
    """The resident provider honours the cancel, so it outlives the service's close: only the provider's own
    close, which runs whatever the service's close raised, ends its group and the child it started."""
    chained, starter, managed = chain_bench
    envelope, _ = chained.call("sweep:4")
    assert envelope.job is not None
    job_id = envelope.job.job_id
    assert wait_until(lambda: "kernel/build" in starter.methods(1), WAIT_SECONDS)
    child = starter.child(1)
    provider, group = group_of_parent(child)  # the child runs in the provider's group
    assert running(provider) and running(child) and group != os.getpgrp()
    try:
        chained.service.close()
    finally:
        managed.close()
    assert chained.service.status(job_id).status is JobStatus.cancelled
    assert starter.methods(1).count("$/cancelRequest") == 1
    assert starter.processes[0].wait(WAIT_SECONDS) == 0  # shut down by the host, not killed by the cancel
    assert starter.methods(1)[-2:] == ["shutdown", "exit"]
    assert wait_until(lambda: group_members(group) == [], WAIT_SECONDS)
    assert not running(provider) and not running(child)
