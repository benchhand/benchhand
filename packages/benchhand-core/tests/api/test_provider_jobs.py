# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""Provider-backed jobs (spec 010 FR-047 to FR-050, SC-010; research R15): one request on the connection of a
synthetic provider, run as the `JobWork` of spec 004's job service, with real processes. The tests whose names
hold `chain` start the job from the body of a synthetic `sync-or-job` tool through spec 011's `Chain.call`."""

from __future__ import annotations

import json
import time
from collections.abc import Callable, Iterator
from dataclasses import dataclass, field, replace
from pathlib import Path
from typing import Any

import benchhand_core.providers.deadlines as deadlines_module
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
from benchhand_core.jobs.keys import IDEMPOTENCY_KEY_FIELD
from benchhand_core.middleware import BoundTool, CallContext, CallState, Chain, Surface
from benchhand_core.middleware.registry import ToolSchemas
from benchhand_core.providers import ManagedProvider, ProviderLease
from benchhand_core.providers.jobs import ProviderRequestWork, provider_request_spec
from job_support import EMPTY_RESULT, Pids, wait_until
from middleware.conftest import NO_PAYLOAD_ID
from pydantic import JsonValue

from api.chain_jobs import JOB_START_INPUT_ID, completion_entry, output_schema
from api.test_chain_acceptance import checked_stamp, descriptor
from api.test_provider_residency import WAIT_SECONDS, Starter, in_flight, manifest, running, serve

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
        self, lease: ProviderLease, *, key: str | None = None, **input_fields: Any
    ) -> tuple[str, Recording]:
        """Start a job of one `kernel/build` request on `lease`; its job id and what launched its work."""
        method, params = request(self.next_number(), **input_fields)
        spec = provider_request_spec(KIND, self.service, lease, method, params)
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

    def make(*, resident: bool, **config: Any) -> tuple[Starter, ManagedProvider]:
        declared = manifest(resident=resident)
        folder = tmp_path / f"provider-{len(made)}"
        folder.mkdir()
        starter = Starter(folder, declared, pids, **config)
        managed = ManagedProvider(declared, starter)
        made.append((starter, managed))
        return starter, managed

    yield make
    for _, managed in made:
        managed.close()
    for starter, _ in made:
        for process in starter.processes:
            process.close()


def progress_of(bench: Bench, job_id: str) -> JobProgress:
    return bench.service.status(job_id).progress


# ---- FR-048: progress


def test_a_provider_jobs_progress_reaches_the_job_service(bench: Bench) -> None:
    starter, managed = bench.starter_for(resident=True)
    half = {
        "jsonrpc": "2.0",
        "method": "$/progress",
        "params": {"id": "@id", "fraction": 0.5, "message": "half"},
    }
    job_id, _ = bench.start(managed.lease(), hold="held", before_result=[half])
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
    job_id, recording = bench.start(managed.lease())
    bench.ended(job_id)
    [work] = recording.works
    assert work.provider_id == "synthetic"

    def kind(providers: frozenset[str]) -> JobKind[JobProgress]:
        def factory(arguments: JobProgress) -> Any:
            return provider_request_spec(
                "test/provider", bench.service, managed.lease(), *request(bench.next_number())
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
    approved = JobKinds()
    approved.register(kind(frozenset({"synthetic"})))
    start = approved.start_of(
        "test/provider",
        {"fraction": None, "message": None},
        project_root=bench.service.project_root,
        finaliser=EMPTY_RESULT,
    )
    assert start.spec.provider_id == "synthetic"  # type: ignore[union-attr]


def test_a_finished_request_reports_exit_status_0_and_a_failed_one_1(bench: Bench) -> None:
    _, managed = bench.starter_for(resident=True)
    answered, answered_work = bench.start(managed.lease())
    assert bench.ended(answered) is JobStatus.succeeded
    assert bench.service.status(answered).exit_code == 0
    assert answered_work.works[0].terminate(GRACE) == 0

    _, failing = bench.starter_for(resident=True, fault="hook-error")
    failed, failed_work = bench.start(failing.lease())
    assert bench.ended(failed) is JobStatus.failed
    assert bench.service.status(failed).exit_code == 1
    assert failed_work.works[0].terminate(GRACE) == 1


# ---- FR-049, SC-010: cancel


@pytest.mark.parametrize("on_cancel", ["cancelled", None], ids=["honoured", "ignored"])
def test_cancelling_ends_the_job_cancelled_within_the_grace_plus_1_s(
    bench: Bench, on_cancel: str | None
) -> None:
    starter, managed = bench.starter_for(resident=True)
    job_id, _ = bench.start(managed.lease(), hold="held", on_cancel=on_cancel)
    assert wait_until(lambda: "kernel/build" in starter.methods(1), WAIT_SECONDS)
    began = time.monotonic()
    handle = bench.service.cancel(job_id)
    elapsed = time.monotonic() - began
    assert handle.status is JobStatus.cancelled
    assert elapsed < GRACE + 1
    assert starter.methods(1).count("$/cancelRequest") == 1
    if on_cancel is None:
        assert elapsed >= GRACE  # the provider ignored it: the group was killed at the end of the grace
        assert starter.processes[0].wait(WAIT_SECONDS) != 0
    else:
        assert elapsed < GRACE
        assert running(starter.processes[0].pid)


def test_the_kill_of_an_ignoring_resident_provider_fails_its_other_request_provider_exited(
    bench: Bench,
) -> None:
    starter, managed = bench.starter_for(resident=True)
    lease = managed.lease()
    job_id, _ = bench.start(lease, hold="held")
    other = in_flight(lease, 99)
    assert wait_until(lambda: starter.methods(1).count("kernel/build") == 2, WAIT_SECONDS)
    assert bench.service.cancel(job_id).status is JobStatus.cancelled
    failure = other.result(WAIT_SECONDS).failure
    assert failure is not None
    assert failure.code == "infra.provider.exited"


# ---- FR-050: several jobs, a dropped call, a busy provider


def test_two_jobs_on_one_resident_provider_share_an_identity_and_finish_separately(bench: Bench) -> None:
    starter, managed = bench.starter_for(resident=True)
    first, first_recording = bench.start(managed.lease(), hold="one")
    second, second_recording = bench.start(managed.lease(), hold="two")
    assert wait_until(lambda: starter.methods(1).count("kernel/build") == 2, WAIT_SECONDS)
    [one], [two] = first_recording.works, second_recording.works
    assert one.identity == two.identity
    assert one.identity.pid == starter.processes[0].pid
    starter.release("one")
    assert bench.ended(first) is JobStatus.succeeded
    assert bench.status(second) is JobStatus.running
    assert not two.exited()
    starter.release("two")
    assert bench.ended(second) is JobStatus.succeeded


def test_dropping_the_starting_call_doesnt_end_the_request_and_its_end_releases_the_lease(
    bench: Bench,
) -> None:
    starter, managed = bench.starter_for(resident=False)
    with managed.lease() as lease:  # the tool's lease, released as its call ends
        job_id, _ = bench.start(lease, hold="held")
        assert wait_until(lambda: "kernel/build" in starter.methods(1), WAIT_SECONDS)
    time.sleep(0.5)
    assert bench.status(job_id) is JobStatus.running
    assert "shutdown" not in starter.methods(1)
    starter.release("held")
    assert bench.ended(job_id) is JobStatus.succeeded
    assert starter.processes[0].wait(WAIT_SECONDS) == 0  # the request's end gave the last hold back
    assert starter.methods(1)[-2:] == ["shutdown", "exit"]


def test_a_second_request_to_the_resident_provider_is_served_while_the_job_runs(bench: Bench) -> None:
    starter, managed = bench.starter_for(resident=True)
    job_id, _ = bench.start(managed.lease(), hold="held")
    assert wait_until(lambda: "kernel/build" in starter.methods(1), WAIT_SECONDS)
    assert serve(managed.lease(), 50).coverage == "pass"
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
        lease = managed.lease()
        method, params = request(bench.next_number(), hold="held")
        spec = provider_request_spec(KIND, bench.service, lease, method, params)
        start = JobStart(JOB, call.arguments or {}, spec, finaliser=call.job_finaliser())
        outcome = start_job(bench.service, start)
        if not isinstance(outcome, Started):
            lease.release()  # a replay launched nothing, so the lease stays the tool's to give back
        if isinstance(outcome, Started | Replayed):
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
    second, _ = chained.call("sweep:2")
    assert second.status is EnvelopeStatus.pending
    assert first.job is not None and second.job is not None
    assert second.job.job_id == first.job.job_id
    assert chained.started == [1, 0]  # started once, replayed once
    assert len(chained.service.list_jobs()) == 1
    assert serve(managed.lease(), 60).coverage == "pass"  # the one resident connection serves both
    assert starter.methods(1).count("kernel/build") == 2  # the job's request and this one, not a third
    assert starter.starts == 1
    starter.release("held")
    assert wait_until(
        lambda: chained.service.status(first.job.job_id).status is JobStatus.succeeded, WAIT_SECONDS
    )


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


def test_closing_the_host_through_the_chain_ends_the_request_and_leaves_no_provider_process(
    chain_bench: tuple[ChainBench, Starter, ManagedProvider],
) -> None:
    chained, starter, managed = chain_bench
    envelope, _ = chained.call("sweep:4")
    assert envelope.job is not None
    job_id = envelope.job.job_id
    assert wait_until(lambda: "kernel/build" in starter.methods(1), WAIT_SECONDS)
    chained.service.close()
    managed.close()
    assert chained.service.status(job_id).status is JobStatus.cancelled
    assert starter.processes[0].wait(WAIT_SECONDS) is not None
    assert not running(starter.processes[0].pid)
