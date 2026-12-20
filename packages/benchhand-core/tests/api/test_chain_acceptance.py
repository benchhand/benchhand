# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The final-chain acceptance test of spec 011 (FR-056, FR-060; SC-002, SC-004, SC-005; quickstart.md, scenario 4;
analyze C5): the Phase 2 entry check of FR-060. A synthetic read, write and sync-or-job tool, and a sync-or-job
``release`` tool, run through ``Chain.call`` with the real validation, policy, audit, provenance, cache and
telemetry steps. The cache and telemetry slots hold stand-ins, the stage check follows the shipped flow, and a job
runs as a real process of spec 004's ``JobService``, finalised through the chain's ``ResultFinaliser``. The test
prints the chain's overhead per call, the plan's under-5-ms estimate, and doesn't fail on it."""

from __future__ import annotations

import hashlib
import json
import statistics
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import pytest
from benchhand_contracts import AuditEntry, ProvenanceStamp, schema_at, violations
from benchhand_contracts import Envelope as CheckedEnvelope
from benchhand_contracts.models.envelope.envelope_schema import EnvelopeStatus
from benchhand_contracts.models.jobs.job_schema import JobStatus
from benchhand_contracts.models.record.common_schema import Stage
from benchhand_contracts.models.tool.descriptor_schema import (
    Access,
    ExecutionMode,
    StageGateClass,
    ToolAnnotations,
    ToolDescriptor,
)
from benchhand_contracts.models.tool.registry_schema import ContractReference
from benchhand_contracts.provenance import PROVENANCE_SCHEMA_ID
from benchhand_core.envelope.builder import ResultParts, build
from benchhand_core.jobs import JobService, JobSpec, JobStart
from benchhand_core.middleware import (
    BoundTool,
    CallContext,
    CallState,
    Chain,
    ChainSlots,
    Envelope,
    JsonObject,
    Surface,
    TelemetryRecord,
    ToolSchemas,
    findings,
)
from benchhand_core.middleware.audit import AUDIT_PATH
from benchhand_core.middleware.digest import arguments_digest, canonical_json
from benchhand_core.middleware.registry import REGISTRY_FOLDER
from job_support import STARTUP_SECONDS, python, rows, wait_until
from middleware.conftest import CONTRACTS, assert_findings_match_contract, encoded
from middleware.test_audit_step import entries_in
from middleware.test_policy_step import STAND_IN_CODE, ShippedFlowStandIn
from pydantic import JsonValue

READ, WRITE, JOB, RELEASE = "synthetic.read", "synthetic.write", "synthetic.job", "synthetic.release"
START_INPUT_ID = f"{CONTRACTS}jobs/tools.schema.json#/$defs/JobStartInput"
"""Every synthetic tool's input contract: a ``kind`` and a free ``arguments`` object, so the overhead run can send
arguments near 10 KB that validate."""
INPUT = "notes.txt"
INPUT_BYTES = b"the lamp's sweep notes\n"
OUTPUT_BUNDLE = json.loads((REGISTRY_FOLDER / "jobs.status.output.schema.json").read_text(encoding="utf-8"))
"""Every synthetic tool's output contract: the generated bundle of ``jobs.status``, the envelope whose payload is
a ``JobHandle``. No synthetic tool is registered, so the bundle stands in for the one a registry entry would name."""
PAYLOAD: JsonObject = {
    "jobId": "job-0001",
    "kind": "synthetic/sweep",
    "idempotencyKey": None,
    "inputsDigest": arguments_digest({}, None),
    "status": "succeeded",
    "progress": {"fraction": 1.0, "message": "pair 30 of 30"},
    "resultPath": "/home/user/lamp/.benchhand/jobs/job-0001.json",
    "logPath": "/home/user/lamp/.benchhand/logs/jobs/job-0001.log",
    "exitCode": 0,
    "error": None,
    "createdAt": "2026-11-25T05:08:13Z",
    "startedAt": "2026-11-25T05:08:14Z",
    "finishedAt": "2026-11-25T05:09:14Z",
}
"""A payload the output contract accepts: the job handle that the tools return and the job's worker writes."""
INVALID_PAYLOAD: JsonObject = {"pairs": 30}
"""A payload the output contract refuses: it is no job handle."""
WORKER = f"import os; open(os.environ['BENCHHAND_JOB_RESULT'], 'w').write({json.dumps(PAYLOAD)!r})"
OVERHEAD_GOAL_MS = 10.0
"""The plan's goal for the chain's overhead per call (plan.md, Performance Goals), an estimate the test reports."""
OVERHEAD_CALLS = 200


def arguments(*, as_job: bool = False, **extra: JsonValue) -> JsonObject:
    """Arguments every synthetic tool's input contract accepts; ``as_job`` makes a sync-or-job tool start a job."""
    return {"kind": "synthetic/sweep", "arguments": {"as_job": as_job, **extra}}


def descriptor(
    name: str,
    access: Access,
    mode: ExecutionMode = ExecutionMode.sync,
    stage_gate_class: StageGateClass = StageGateClass.none,
) -> ToolDescriptor:
    read = access is Access.read
    return ToolDescriptor(
        name=name,
        title=name,
        description=f"The synthetic tool {name}.",
        access=access,
        stage_gate_class=stage_gate_class,
        execution_mode=mode,
        phase=2,
        annotations=ToolAnnotations(read_only=read, destructive=False, idempotent=True, open_world=False),
    )


def schemas() -> ToolSchemas:
    return ToolSchemas(
        input=ContractReference.model_validate({"id": START_INPUT_ID, "version": "0.1.0"}),
        payload=ContractReference.model_validate(OUTPUT_BUNDLE["x-payload"]),
        input_schema=schema_at(START_INPUT_ID),
        output_schema=OUTPUT_BUNDLE,
    )


@dataclass
class KeyedCache:
    """A stand-in for the cache slot that answers a read tool's repeat of the same arguments. It keys each envelope
    it is offered by its stamp's tool and arguments digest, and keeps and answers deep copies, as ``cache.Cache``
    requires."""

    stored: dict[tuple[str, str], Envelope] = field(default_factory=dict)

    def lookup(self, call: CallState) -> Envelope | None:
        descriptor = call.descriptor
        if descriptor is None or descriptor.access is not Access.read or call.arguments is None:
            return None
        found = self.stored.get(
            (descriptor.name, arguments_digest(call.arguments, descriptor.idempotency_key))
        )
        return None if found is None else found.model_copy(deep=True)

    def store(self, envelope: Envelope) -> None:
        stamp = envelope.to_wire()["provenance"]
        if "arguments_sha256" in stamp:
            self.stored[(stamp["tool"], stamp["arguments_sha256"])] = envelope.model_copy(deep=True)


@dataclass
class StandInTelemetry:
    records: list[TelemetryRecord] = field(default_factory=list)

    def record(self, record: TelemetryRecord) -> None:
        self.records.append(record)


@dataclass
class Bench:
    """The synthetic tools on one chain over a project, with the job service, cache and telemetry they use and the
    runs of each body."""

    project: Path
    service: JobService
    chain: Chain
    telemetry: StandInTelemetry
    cache: KeyedCache
    runs: list[str] = field(default_factory=list)
    body_seconds: list[float] = field(default_factory=list)
    calls: int = 0

    def context(self) -> CallContext:
        self.calls += 1
        return CallContext(
            project_root=self.project,
            session_id="session",
            call_id=f"call-{self.calls}",
            benchhand_version="0.0.0",
            surface=Surface.mcp,
        )

    def call(self, tool: str, raw: bytes) -> tuple[Envelope, dict[str, Any]]:
        """Call ``tool`` through the chain on ``raw`` and return its envelope and the one audit entry it left."""
        before = len(self.audit())
        calling = self.context()
        result = self.chain.call(tool, raw, calling)
        entries = self.audit()
        assert len(entries) == before + 1, "the call left no audit entry, or more than one"
        entry = entries[-1]
        assert entry["call_id"] == calling.call_id
        return result, entry

    def audit(self) -> list[dict[str, Any]]:
        """Every audit entry, each checked against ``tool/audit`` and its generated model."""
        folder = self.project / AUDIT_PATH
        return entries_in(folder) if folder.exists() else []


def checked_stamp(result: Envelope, entry: dict[str, Any]) -> dict[str, Any]:
    """The envelope's one stamp, checked against ``tool/provenance`` and its generated model, with the envelope
    against the envelope contract and the audit entry naming the same stamp."""
    wire = result.to_wire()
    CheckedEnvelope.model_validate(wire)
    stamp = wire.get("provenance")
    assert stamp is not None, "the result carries no provenance stamp"
    assert violations(PROVENANCE_SCHEMA_ID, stamp) == []
    ProvenanceStamp.model_validate(stamp)
    assert entry["provenance"] == stamp
    AuditEntry.model_validate(entry)
    return stamp


def _body(bench_of: Callable[[], Bench], name: str) -> Callable[[CallState], Envelope]:
    """The body of each synthetic tool. The read tool reads one input. Asked ``reverse_points``, a body reverses
    its ``points`` argument in place. A sync-or-job tool asked ``as_job`` starts
    its work as a job of the real service with the chain's finaliser and answers ``pending``; else every tool
    answers ``ok`` at once, with a payload its output contract accepts, or ``INVALID_PAYLOAD`` when asked
    ``invalid_result``."""

    def body(call: CallState) -> Envelope:
        started = time.perf_counter()
        bench = bench_of()
        bench.runs.append(name)
        assert call.arguments is not None and call.descriptor is not None
        if name == READ:
            with call.report.open_input(INPUT) as handle:
                handle.read()
        given = call.arguments["arguments"]
        assert isinstance(given, dict)
        if given.get("reverse_points"):
            points = given["points"]
            assert isinstance(points, list)
            points.reverse()  # the body changes its own arguments in place, and uses them
        if call.descriptor.execution_mode is ExecutionMode.sync_or_job and given.get("as_job"):
            spec = JobSpec(kind="synthetic/sweep", argv=python(WORKER))
            start = JobStart(name, call.arguments, spec, finaliser=call.job_finaliser())
            envelope = build(ResultParts(status=EnvelopeStatus.pending, job=bench.service.start(start)))
        else:
            payload = INVALID_PAYLOAD if given.get("invalid_result") else PAYLOAD
            envelope = build(ResultParts(status=EnvelopeStatus.ok, payload=payload))
        bench.body_seconds.append(time.perf_counter() - started)
        return envelope

    return body


@pytest.fixture
def bench(project: Path, service: JobService) -> Bench:
    (project / INPUT).write_bytes(INPUT_BYTES)
    holder: list[Bench] = []
    declared = {
        READ: descriptor(READ, Access.read),
        WRITE: descriptor(WRITE, Access.write),
        JOB: descriptor(JOB, Access.write, ExecutionMode.sync_or_job),
        RELEASE: descriptor(RELEASE, Access.write, ExecutionMode.sync_or_job, StageGateClass.release),
    }
    tools = {name: BoundTool(declared[name], _body(lambda: holder[0], name)) for name in declared}
    telemetry, cache = StandInTelemetry(), KeyedCache()
    # At layout a seal may run and a release may not (spec 001, FR-046, FR-057).
    slots = ChainSlots(stage_check=ShippedFlowStandIn(Stage.layout), cache=cache, telemetry=telemetry)
    chain = Chain(tools, slots, schemas={name: schemas() for name in declared})
    holder.append(Bench(project, service, chain, telemetry, cache))
    return holder[0]


def wait_for_job(bench: Bench, job_id: str) -> None:
    """Reap the service until the job ends, which runs its finaliser."""

    def ended() -> bool:
        bench.service.reap()
        return bench.service.status(job_id).status not in (JobStatus.queued, JobStatus.running)

    assert wait_until(ended, STARTUP_SECONDS), f"the job {job_id} did not end within {STARTUP_SECONDS}s"


EVERY_CALL = [
    pytest.param(READ, arguments(), EnvelopeStatus.ok, id="read"),
    pytest.param(WRITE, arguments(), EnvelopeStatus.ok, id="write"),
    pytest.param(JOB, arguments(), EnvelopeStatus.ok, id="sync-or-job run sync"),
    pytest.param(JOB, arguments(as_job=True), EnvelopeStatus.pending, id="sync-or-job started as a job"),
    pytest.param(RELEASE, arguments(), EnvelopeStatus.refused, id="out-of-stage release"),
]


@pytest.mark.parametrize(("tool", "given", "status"), EVERY_CALL)
def test_every_call_leaves_one_audit_entry_and_one_stamp_that_validate(
    bench: Bench, tool: str, given: JsonObject, status: EnvelopeStatus
) -> None:
    result, entry = bench.call(tool, encoded(given))

    assert result.status is status, result.findings
    stamp = checked_stamp(result, entry)
    assert (stamp["tool"], entry["tool"], entry["status"]) == (tool, tool, status.value)
    assert stamp["arguments_sha256"] == entry["arguments_sha256"]
    assert stamp["contracts"]["input"]["id"] == START_INPUT_ID
    [seen] = bench.telemetry.records
    assert (seen.tool, seen.status, seen.cached) == (tool, status, False)
    if result.status is EnvelopeStatus.pending:
        assert result.job is not None
        assert entry["job_id"] == result.job.job_id


def test_the_read_tools_stamp_names_its_input_and_a_repeat_is_a_cache_hit_with_its_own_entry(
    bench: Bench,
) -> None:
    miss, miss_entry = bench.call(READ, encoded(arguments()))
    hit, hit_entry = bench.call(READ, encoded(arguments()))

    assert bench.runs == [READ]  # the body ran on the miss only
    miss_stamp, hit_stamp = checked_stamp(miss, miss_entry), checked_stamp(hit, hit_entry)
    assert [item["path"] for item in miss_stamp["inputs"]] == [INPUT]
    assert hit_stamp == miss_stamp | {"cached": True}
    assert [record.cached for record in bench.telemetry.records] == [False, True]


def test_identical_write_calls_carry_equal_stamps(bench: Bench) -> None:
    first, first_entry = bench.call(WRITE, encoded(arguments()))
    second, second_entry = bench.call(WRITE, encoded(arguments()))

    assert bench.runs == [WRITE, WRITE]  # a write tool is never answered from the cache
    assert checked_stamp(first, first_entry) == checked_stamp(second, second_entry)


MALFORMED = [
    pytest.param({"arguments": {}}, ("", "required"), id="no kind"),
    pytest.param({**arguments(), "extra": 1}, ("", "additionalProperties"), id="unknown field"),
    pytest.param(
        {"kind": "synthetic/sweep", "arguments": []}, ("/arguments", "type"), id="arguments not an object"
    ),
    pytest.param({"kind": 7, "arguments": {}}, ("/kind", "type"), id="kind not a string"),
]
"""Each malformed call with the one violation it holds: the JSON pointer of the offending argument and the last
segment of the schema path, which names the rule it breaks (FR-035)."""


@pytest.mark.parametrize("tool", [READ, WRITE, JOB, RELEASE])
@pytest.mark.parametrize(("given", "violation"), MALFORMED)
def test_a_malformed_call_gives_error_with_named_findings_and_still_its_entry_and_stamp(
    bench: Bench, tool: str, given: JsonObject, violation: tuple[str, str]
) -> None:
    result, entry = bench.call(tool, encoded(given))

    assert result.status is EnvelopeStatus.error
    assert {finding.code for finding in result.findings} == {findings.VALIDATION_ARGUMENT_INVALID}
    for finding in result.findings:
        assert finding.subject == tool
        assert finding.argument is not None
        assert finding.argument.schema_path.startswith(f"{CONTRACTS}jobs/")
    assert [
        (finding.argument.pointer, finding.argument.schema_path.rpartition("/")[2])
        for finding in result.findings
        if finding.argument is not None
    ] == [violation]
    assert_findings_match_contract(result.findings)
    assert bench.runs == []
    assert "arguments_sha256" not in checked_stamp(result, entry)
    assert entry["finding_codes"] == [finding.code for finding in result.findings]


@pytest.mark.parametrize("tool", [READ, WRITE, JOB])
def test_a_result_that_breaks_the_output_contract_gives_error_and_still_its_entry_and_stamp(
    bench: Bench, tool: str
) -> None:
    result, entry = bench.call(tool, encoded(arguments(invalid_result=True)))

    assert bench.runs == [tool]  # the body ran, and its result was refused
    assert result.status is EnvelopeStatus.error
    assert findings.VALIDATION_RESULT_INVALID in {finding.code for finding in result.findings}
    assert_findings_match_contract(result.findings)
    assert result.payload != INVALID_PAYLOAD
    assert (entry["tool"], entry["status"]) == (tool, "error")
    assert findings.VALIDATION_RESULT_INVALID in entry["finding_codes"]
    assert checked_stamp(result, entry)["tool"] == tool
    [seen] = bench.telemetry.records
    assert (seen.tool, seen.status) == (tool, EnvelopeStatus.error)


@pytest.mark.parametrize("tool", [READ, JOB])
def test_arguments_that_are_not_json_give_error_with_a_named_finding(bench: Bench, tool: str) -> None:
    result, entry = bench.call(tool, b"{not json")

    assert result.status is EnvelopeStatus.error
    assert_findings_match_contract(result.findings)
    assert bench.runs == []
    assert checked_stamp(result, entry)["tool"] == tool


@pytest.mark.parametrize("as_job", [False, True], ids=["called directly", "started as a job"])
def test_an_out_of_stage_release_is_refused_and_starts_no_job(bench: Bench, as_job: bool) -> None:
    result, entry = bench.call(RELEASE, encoded(arguments(as_job=as_job)))

    assert result.status is EnvelopeStatus.refused
    assert result.reason
    assert [(item.code, item.subject) for item in result.findings] == [(STAND_IN_CODE, RELEASE)]
    assert_findings_match_contract(result.findings)
    assert [action.tool for action in result.next_actions] == ["flow.transition"]
    assert bench.runs == []
    assert bench.service.list_jobs() == []
    assert (entry["status"], entry["reason_code"]) == ("refused", STAND_IN_CODE)
    checked_stamp(result, entry)


def test_a_job_started_through_the_chain_is_finalised_stamped_and_audited_once(bench: Bench) -> None:
    pending, start_entry = bench.call(JOB, encoded(arguments(as_job=True)))
    assert pending.status is EnvelopeStatus.pending, pending.findings
    assert pending.job is not None
    job_id = pending.job.job_id
    start_stamp = checked_stamp(pending, start_entry)

    wait_for_job(bench, job_id)
    bench.service.reap()  # a later reap finalises nothing again
    row = rows(bench.project)[job_id]
    kept = Path(row["resultPath"]).read_bytes()  # the kept result, not the worker's output (FR-051)

    assert row["resultSha256"] == hashlib.sha256(kept).hexdigest()
    result = json.loads(kept)
    assert canonical_json(result) == kept
    CheckedEnvelope.model_validate(result)
    assert (result["status"], result["payload"]) == ("ok", PAYLOAD)
    assert result["provenance"] == start_stamp
    assert violations(PROVENANCE_SCHEMA_ID, result["provenance"]) == []
    entries = bench.audit()
    assert [(entry["status"], entry.get("job_id")) for entry in entries] == [
        ("pending", job_id),
        ("ok", job_id),
    ]
    completion = entries[-1]
    assert completion["provenance"] == result["provenance"]
    assert completion["arguments_sha256"] == start_entry["arguments_sha256"]
    assert bench.service.status(job_id).status is JobStatus.succeeded


ORDERED = arguments(points=["p0", "p1", "p2"])
"""Valid arguments that hold an ordered list, which a step or body can reverse in place."""


def test_an_inbound_step_that_reverses_the_arguments_is_refused_and_nothing_credits_the_body(
    bench: Bench, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The reviewer's case on bhn-gs4g4: a successful inbound step reverses a list in place and the outbound
    telemetry raises before provenance. The call is refused before the body, its audit entry isn't ``ok``, and
    nothing is cached under the arguments' digest, so a later call of the same arguments runs the body."""
    steps = bench.chain._steps
    lookup = steps.cache.inbound

    def reverse_after_lookup(call: CallState) -> Envelope | None:
        answer = lookup(call)
        assert call.arguments is not None
        given = call.arguments["arguments"]
        assert isinstance(given, dict) and isinstance(given["points"], list)
        given["points"].reverse()
        return answer

    def telemetry_raises(call: CallState) -> None:
        raise RuntimeError("telemetry broke")

    monkeypatch.setattr(steps.cache, "inbound", reverse_after_lookup)
    monkeypatch.setattr(steps.telemetry, "outbound", telemetry_raises)
    result, entry = bench.call(READ, encoded(ORDERED))

    assert result.status is EnvelopeStatus.error
    assert [(item.code, item.subject) for item in result.findings] == [
        (findings.ARGUMENTS_CHANGED, "chain.cache")
    ]
    assert_findings_match_contract(result.findings)
    assert bench.runs == []
    assert entry["status"] == "error"
    assert entry["arguments_sha256"] == arguments_digest(ORDERED, None)
    assert bench.cache.stored == {}
    monkeypatch.undo()
    again, _ = bench.call(READ, encoded(ORDERED))
    assert again.status is EnvelopeStatus.ok
    assert bench.runs == [READ]


def test_a_body_that_changes_its_arguments_in_place_is_credited_with_the_validated_value(
    bench: Bench,
) -> None:
    """The stamp, the audit entry and the cache key are the digest of the arguments validation passed, not of the
    body's own edit, so a repeat of the same arguments is answered by the result they gave."""
    given = arguments(points=["p0", "p1", "p2"], reverse_points=True)
    validated = arguments_digest(given, None)
    result, entry = bench.call(READ, encoded(given))

    assert result.status is EnvelopeStatus.ok, result.findings
    stamp = checked_stamp(result, entry)
    assert stamp["arguments_sha256"] == entry["arguments_sha256"] == validated
    assert list(bench.cache.stored) == [(READ, validated)]
    hit, _ = bench.call(READ, encoded(given))
    assert hit.provenance is not None and hit.provenance.cached
    assert bench.runs == [READ]


def overhead_arguments() -> bytes:
    """Arguments just under 10 KB that the input contract accepts."""
    points: list[JsonValue] = []
    raw = encoded(arguments(points=points))
    while len(encoded(arguments(points=[*points, {"x": 0, "y": 0, "label": "p0000"}]))) < 10_000:
        index = len(points)
        points.append({"x": index, "y": index * 2, "label": f"p{index:04d}"})
        raw = encoded(arguments(points=points))
    assert 9_000 < len(raw) < 10_240
    return raw


def test_the_chains_overhead_per_call_is_reported(bench: Bench, capsys: pytest.CaptureFixture[str]) -> None:
    """The write tool reads no input, so no input hashing is timed. The overhead is each call's time less its
    body's, the audit append included. It is printed, never asserted: a loaded host times anything."""
    raw = overhead_arguments()
    bench.call(WRITE, raw)  # the first call creates and prunes the audit folder
    bench.body_seconds.clear()
    totals: list[float] = []
    timed: list[tuple[str, Envelope]] = []  # each call's id and result, checked after the timing
    for _ in range(OVERHEAD_CALLS):
        calling = bench.context()
        started = time.perf_counter()
        result = bench.chain.call(WRITE, raw, calling)
        totals.append(time.perf_counter() - started)
        timed.append((calling.call_id, result))
    overheads = sorted((total - body) * 1000 for total, body in zip(totals, bench.body_seconds, strict=True))
    median = statistics.median(overheads)
    p95 = overheads[int(len(overheads) * 0.95) - 1]
    with capsys.disabled():
        print(
            f"\nchain overhead per call, {len(raw)}-byte arguments, {OVERHEAD_CALLS} calls: "
            f"median {median:.2f} ms, p95 {p95:.2f} ms (goal under {OVERHEAD_GOAL_MS} ms, an estimate)"
        )
    entries = bench.audit()
    assert len(entries) == OVERHEAD_CALLS + 1
    for call_id, result in timed:
        assert result.status is EnvelopeStatus.ok, result.findings
        [entry] = [entry for entry in entries if entry["call_id"] == call_id]  # exactly one entry per call
        checked_stamp(result, entry)
