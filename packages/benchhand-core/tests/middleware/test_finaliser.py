# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The chain's result finaliser (spec 011, FR-062; research R11; quickstart.md, scenario 12), through the real
chain and its real validation, provenance and audit steps, over a synthetic sync-or-job tool and a stand-in job
service that follows spec 004's ``ResultFinaliser`` protocol (bhn-dpom)."""

from __future__ import annotations

import hashlib
import itertools
import json
from collections.abc import Mapping
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import pytest
from benchhand_contracts import schema_at
from benchhand_contracts.models.envelope.envelope_schema import EnvelopeStatus
from benchhand_contracts.models.jobs.job_schema import JobHandle, JobStatus
from benchhand_contracts.models.tool.descriptor_schema import ExecutionMode
from benchhand_contracts.models.tool.registry_schema import ContractReference
from benchhand_core.envelope.builder import ResultParts, build
from benchhand_core.jobs import JobSpec, JobStart
from benchhand_core.jobs.finalise import FinishedJob, ResultFinaliser
from benchhand_core.middleware import BoundTool, CallContext, CallState, Chain, Envelope, Surface, findings
from benchhand_core.middleware.audit import AUDIT_PATH, AuditStep
from benchhand_core.middleware.digest import arguments_digest, canonical_json
from benchhand_core.middleware.registry import ToolSchemas
from pydantic import JsonValue

from .conftest import CONTRACTS, NO_PAYLOAD_ID, encoded, no_argument_schemas, tool_descriptor
from .recording import Log, spy_on_cut
from .test_audit_step import entries_in

SWEEP = "example.sweep"
"""A sync-or-job tool whose body reads one input, then starts its work as a job and answers ``pending``."""
JOB_STATUS_INPUT_ID = f"{CONTRACTS}jobs/tools.schema.json#/$defs/JobStatusInput"
ARGUMENTS: dict[str, JsonValue] = {"job_id": "lamp-sweep"}
"""The sweep's arguments: any object its input contract, ``JobStatusInput``, accepts."""
INPUT = "notes.txt"
INPUT_BYTES = b"the lamp's sweep notes\n"
PAYLOAD = {"pairs": 30}
"""A payload the sweep's output schema accepts."""
LOOKUP = "example.result"
"""A stand-in for ``jobs.result``: its payload nests a job's kept result unchanged."""


@dataclass
class StandInJobService:
    """Spec 004's service as far as the finaliser sees it: ``start`` keeps the ``JobStart``, and a job that ends
    hands its finaliser one ``FinishedJob`` and keeps the bytes it returns with their sha256. A job a restart
    interrupted is never finalised. ``end_during_start`` ends the job inside ``start``, before the body returns."""

    end_during_start: tuple[JobStatus, bytes | None] | None = None
    starts: dict[str, JobStart] = field(default_factory=dict)
    kept: dict[str, bytes] = field(default_factory=dict)
    result_sha256: dict[str, str] = field(default_factory=dict)
    interrupted: set[str] = field(default_factory=set)
    _ids: itertools.count[int] = field(default_factory=itertools.count)

    def start(self, start: JobStart) -> JobHandle:
        job_id = f"job{next(self._ids)}"
        self.starts[job_id] = start
        if self.end_during_start is not None:
            self.end(job_id, *self.end_during_start)
        return _running_handle(job_id, start.arguments)

    def end(self, job_id: str, status: JobStatus, output: bytes | None) -> bytes:
        start = self.starts[job_id]
        result = start.finaliser.finalise(FinishedJob(job_id, start.tool, start.arguments, status, output))
        self.kept[job_id] = result
        self.result_sha256[job_id] = hashlib.sha256(result).hexdigest()
        return result

    def interrupt(self, job_id: str) -> None:
        self.interrupted.add(job_id)


def _running_handle(job_id: str, arguments: Mapping[str, JsonValue]) -> JobHandle:
    return JobHandle.model_validate(
        {
            "jobId": job_id,
            "kind": "example/sweep",
            "idempotencyKey": None,
            "inputsDigest": arguments_digest(arguments, None),
            "status": "running",
            "progress": {"fraction": 0.0, "message": "pair 0 of 30"},
            "resultPath": None,
            "logPath": f"/home/user/lamp/.benchhand/logs/jobs/{job_id}.log",
            "exitCode": None,
            "error": None,
            "createdAt": "2026-11-25T05:08:13Z",
            "startedAt": "2026-11-25T05:08:14Z",
            "finishedAt": None,
        }
    )


def _sweep_body(service: StandInJobService) -> BoundTool:
    descriptor = tool_descriptor(SWEEP).model_copy(update={"execution_mode": ExecutionMode.sync_or_job})

    def body(call: CallState) -> Envelope:
        with call.report.open_input(INPUT) as handle:
            handle.read()
        assert call.arguments is not None
        finaliser: ResultFinaliser = call.job_finaliser()
        spec = JobSpec(kind="example/sweep", argv=["true"])
        handle_of_job = service.start(JobStart(SWEEP, call.arguments, spec, finaliser=finaliser))
        return build(ResultParts(status=EnvelopeStatus.pending, job=handle_of_job))

    return BoundTool(descriptor, body)


def _sweep_schemas() -> ToolSchemas:
    """The sweep's contracts: ``JobStatusInput`` in, and an output schema whose payload holds a whole ``pairs``."""
    payload = {"type": "object", "required": ["pairs"], "properties": {"pairs": {"type": "integer"}}}
    return ToolSchemas(
        input=ContractReference.model_validate({"id": JOB_STATUS_INPUT_ID, "version": "0.1.0"}),
        payload=ContractReference.model_validate({"id": NO_PAYLOAD_ID, "version": "0.1.0"}),
        input_schema=schema_at(JOB_STATUS_INPUT_ID),
        output_schema={
            "$id": f"{CONTRACTS}tools/{SWEEP}.output.schema.json",
            "properties": {"payload": payload},
        },
    )


@dataclass
class Started:
    """One sweep call through the chain, its pending envelope and the stand-in service it started a job on."""

    service: StandInJobService
    pending: Envelope
    job_id: str
    project: Path

    def end(self, status: JobStatus = JobStatus.succeeded, output: bytes | None = None) -> dict[str, Any]:
        """End the job and return its kept result, checked to be RFC 8785 canonical JSON."""
        result = self.service.end(self.job_id, status, output)
        wire = json.loads(result)
        assert canonical_json(wire) == result
        return wire

    def finish(self, finished: FinishedJob) -> dict[str, Any]:
        """Hand the job's finaliser ``finished`` as it is."""
        return json.loads(self.service.starts[self.job_id].finaliser.finalise(finished))

    def audit(self) -> list[dict[str, Any]]:
        return entries_in(self.project / AUDIT_PATH)


def _context(project: Path) -> CallContext:
    return CallContext(
        project_root=project,
        session_id="session",
        call_id="call-1",
        benchhand_version="0.0.0",
        surface=Surface.mcp,
    )


def _start(project: Path, service: StandInJobService | None = None) -> Started:
    service = service or StandInJobService()
    chain = Chain({SWEEP: _sweep_body(service)}, schemas={SWEEP: _sweep_schemas()})
    pending = chain.call(SWEEP, encoded(ARGUMENTS), _context(project))
    assert pending.status is EnvelopeStatus.pending, pending.findings
    assert pending.job is not None
    return Started(service, pending, pending.job.job_id, project)


def _codes(wire: Mapping[str, Any]) -> list[str]:
    return [finding["code"] for finding in wire["findings"]]


@pytest.fixture
def project(tmp_path: Path) -> Path:
    folder = tmp_path / "project"
    folder.mkdir()
    (folder / INPUT).write_bytes(INPUT_BYTES)
    return folder


def test_the_pending_start_carries_the_sweeps_stamp_and_an_audit_entry_with_the_job_id(project: Path) -> None:
    started = _start(project)

    stamp = started.pending.to_wire()["provenance"]
    assert stamp["tool"] == SWEEP
    assert stamp["inputs"] == [{"path": INPUT, "sha256": hashlib.sha256(INPUT_BYTES).hexdigest()}]
    assert [(entry["status"], entry["tool"], entry.get("job_id")) for entry in started.audit()] == [
        ("pending", SWEEP, started.job_id)
    ]


def test_a_succeeded_job_is_validated_stamped_audited_once_and_kept_as_rfc_8785_bytes(project: Path) -> None:
    started = _start(project)

    result = started.end(output=json.dumps(PAYLOAD).encode())

    assert result["status"] == "ok"
    assert result["payload"] == PAYLOAD
    assert result["provenance"] == started.pending.to_wire()["provenance"]
    start_entry, completion = started.audit()
    assert (completion["status"], completion["tool"], completion["job_id"]) == ("ok", SWEEP, started.job_id)
    assert completion["arguments_sha256"] == start_entry["arguments_sha256"]
    assert completion["provenance"] == result["provenance"]
    kept = started.service.kept[started.job_id]
    assert started.service.result_sha256[started.job_id] == hashlib.sha256(kept).hexdigest()


def test_a_payload_the_sweeps_output_schema_refuses_fails_validation(project: Path) -> None:
    started = _start(project)

    result = started.end(output=json.dumps({"pairs": "thirty"}).encode())

    assert result["status"] == "error"
    assert findings.VALIDATION_RESULT_INVALID in _codes(result)
    assert "payload" not in result
    assert [entry["status"] for entry in started.audit()] == ["pending", "error"]


def test_a_second_call_for_the_same_job_returns_equal_bytes_and_writes_no_audit_entry(project: Path) -> None:
    started = _start(project)
    first = started.service.end(started.job_id, JobStatus.succeeded, json.dumps(PAYLOAD).encode())
    entries = started.audit()

    again = started.service.end(started.job_id, JobStatus.succeeded, json.dumps(PAYLOAD).encode())

    assert again == first
    assert started.audit() == entries


@pytest.mark.parametrize(
    ("tool", "arguments"),
    [("example.other", ARGUMENTS), (SWEEP, {"job_id": "another-sweep"})],
    ids=["another tool", "other arguments"],
)
def test_a_finished_job_of_another_tool_or_other_arguments_is_a_mismatch(
    project: Path, tool: str, arguments: dict[str, JsonValue]
) -> None:
    started = _start(project)

    output = json.dumps(PAYLOAD).encode()
    result = started.finish(FinishedJob(started.job_id, tool, arguments, JobStatus.succeeded, output))

    assert result["status"] == "error"
    assert _codes(result) == [findings.JOB_MISMATCH]
    assert "payload" not in result
    assert [(entry["status"], entry.get("job_id")) for entry in started.audit()][1:] == [
        ("error", started.job_id)
    ]


@pytest.mark.parametrize("status", [JobStatus.succeeded, JobStatus.failed, JobStatus.cancelled])
def test_a_job_with_no_output_gives_output_invalid(project: Path, status: JobStatus) -> None:
    started = _start(project)

    result = started.end(status, None)

    assert result["status"] == "error"
    assert _codes(result) == [findings.JOB_OUTPUT_INVALID]
    assert result["provenance"]["tool"] == SWEEP
    assert [(entry["status"], entry.get("job_id")) for entry in started.audit()][1:] == [
        ("error", started.job_id)
    ]


DEEP_ARRAY = b"[" * 600 + b"]" * 600
"""An array nested 600 levels: within the JSON decoder's limit, past the stack the outbound pass needs."""


@pytest.mark.parametrize(
    "output",
    [
        b"{",
        b"NaN",
        b"[1e999]",
        b"null",
        DEEP_ARRAY,
        b'{"pairs": 1, "pairs": 30}',
        b'{"pairs": 30, "detail": [{"a": 1, "a": 1}]}',
    ],
    ids=["not JSON", "NaN", "infinity", "null", "nested 600 levels", "repeated member", "nested repeat"],
)
def test_output_that_is_not_a_payload_gives_output_invalid(project: Path, output: bytes) -> None:
    started = _start(project)

    result = started.end(output=output)

    assert result["status"] == "error"
    assert _codes(result) == [findings.JOB_OUTPUT_INVALID]
    assert "payload" not in result
    assert [(entry["status"], entry.get("job_id")) for entry in started.audit()][1:] == [
        ("error", started.job_id)
    ]


def _nested(levels: int) -> list[Any]:
    """``levels`` arrays, each holding the next."""
    value: list[Any] = []
    for _ in range(levels - 1):
        value = [value]
    return value


def test_output_nested_to_the_cap_is_kept_and_one_level_past_it_is_refused(project: Path) -> None:
    """MAX_OUTPUT_DEPTH counts the outermost object as one level. The sweep's schema allows extra properties, so a
    payload whose ``detail`` takes it to 64 levels is kept, and one level more is ``chain.job.output_invalid``."""
    at_cap = _start(project).end(output=json.dumps({**PAYLOAD, "detail": _nested(63)}).encode())
    past_cap = _start(project).end(output=json.dumps({**PAYLOAD, "detail": _nested(64)}).encode())

    assert at_cap["status"] == "ok"
    assert past_cap["status"] == "error"
    assert _codes(past_cap) == [findings.JOB_OUTPUT_INVALID]


@pytest.mark.parametrize("status", [JobStatus.failed, JobStatus.cancelled])
def test_a_failed_or_cancelled_job_with_output_gives_not_succeeded_and_drops_the_output(
    project: Path, status: JobStatus
) -> None:
    started = _start(project)

    result = started.end(status, json.dumps(PAYLOAD).encode())

    assert result["status"] == "error"
    assert _codes(result) == [findings.JOB_NOT_SUCCEEDED]
    assert status.value in result["findings"][0]["message"]
    assert "payload" not in result


REPORT_FINDING = {
    "code": "kernel.part.failed",
    "severity": "error",
    "path": "design/parts/LMP-0001/part.py",
    "line": 12,
    "message": "LMP-0001 failed at line 12: the sketch isn't closed.",
}
"""A typed finding of a failed build's part, as a worker reports it."""
REPORT_PAYLOAD = {
    "pairs": 3,
    "parts": [{"part": "LMP-0001", "built": False}, {"part": "LMP-0002", "built": True}],
}


@pytest.mark.parametrize("status", [JobStatus.failed, JobStatus.cancelled])
def test_a_failure_report_keeps_the_jobs_findings_first_and_its_payload(
    project: Path, status: JobStatus
) -> None:
    started = _start(project)
    output = json.dumps({"findings": [REPORT_FINDING], "payload": REPORT_PAYLOAD}).encode()

    result = started.end(status, output)

    assert result["status"] == "error"
    assert _codes(result) == ["kernel.part.failed", findings.JOB_NOT_SUCCEEDED]
    assert result["findings"][0] == REPORT_FINDING
    assert status.value in result["findings"][1]["message"]
    assert result["payload"] == REPORT_PAYLOAD
    assert result["provenance"]["tool"] == SWEEP
    assert "LMP-0001" in result["guidance"]
    assert [(entry["status"], entry.get("job_id")) for entry in started.audit()][1:] == [
        ("error", started.job_id)
    ]


def test_a_failure_report_without_a_payload_keeps_its_findings(project: Path) -> None:
    started = _start(project)

    result = started.end(JobStatus.failed, json.dumps({"findings": [REPORT_FINDING]}).encode())

    assert _codes(result) == ["kernel.part.failed", findings.JOB_NOT_SUCCEEDED]
    assert "payload" not in result


@pytest.mark.parametrize(
    "report",
    [
        {"findings": []},
        {"findings": [{"code": "kernel.part.failed"}]},
        {"findings": [REPORT_FINDING], "payload": [1]},
        {"findings": [REPORT_FINDING], "extra": 1},
        {"payload": REPORT_PAYLOAD},
        PAYLOAD,
        {"findings": [REPORT_FINDING], "payload": None},
    ],
    ids=[
        "no findings",
        "untyped finding",
        "payload not an object",
        "extra key",
        "no findings key",
        "a payload",
        "a null payload",
    ],
)
def test_output_that_is_not_a_failure_report_is_still_unused(project: Path, report: dict[str, Any]) -> None:
    started = _start(project)

    result = started.end(JobStatus.failed, json.dumps(report).encode())

    assert _codes(result) == [findings.JOB_NOT_SUCCEEDED]
    assert "payload" not in result


def test_a_failure_report_with_a_repeated_member_is_not_used(project: Path) -> None:
    started = _start(project)
    findings_json = json.dumps([REPORT_FINDING])
    output = f'{{"findings": {findings_json}, "payload": {{"pairs": 3}}, "payload": {{"pairs": 4}}}}'

    result = started.end(JobStatus.failed, output.encode())

    assert _codes(result) == [findings.JOB_NOT_SUCCEEDED]
    assert "payload" not in result


def test_a_failure_report_never_keeps_a_chain_owned_after_cut_marker(project: Path) -> None:
    started = _start(project)
    marked = {**REPORT_FINDING, "after_cut": True}

    result = started.end(JobStatus.failed, json.dumps({"findings": [marked]}).encode())

    assert _codes(result) == ["kernel.part.failed", findings.JOB_NOT_SUCCEEDED]
    assert all("after_cut" not in finding for finding in result["findings"])


def test_a_failure_reports_findings_are_in_severity_order_with_the_workers_order_within_each(
    project: Path,
) -> None:
    """The builder sorts by severity and keeps the order within one, so ``chain.job.not_succeeded``, an error
    added after the worker's, follows the worker's errors and comes before its warnings and infos."""
    started = _start(project)
    reported = [
        {**REPORT_FINDING, "severity": "info", "code": "kernel.note.a"},
        {**REPORT_FINDING, "severity": "warning", "code": "kernel.warn.a"},
        {**REPORT_FINDING, "severity": "error", "code": "kernel.err.a"},
        {**REPORT_FINDING, "severity": "warning", "code": "kernel.warn.b"},
        {**REPORT_FINDING, "severity": "error", "code": "kernel.err.b"},
        {**REPORT_FINDING, "severity": "info", "code": "kernel.note.b"},
    ]

    result = started.end(JobStatus.failed, json.dumps({"findings": reported}).encode())

    assert _codes(result) == [
        "kernel.err.a",
        "kernel.err.b",
        findings.JOB_NOT_SUCCEEDED,
        "kernel.warn.a",
        "kernel.warn.b",
        "kernel.note.a",
        "kernel.note.b",
    ]


def test_a_failure_reports_payload_that_breaks_the_output_schema_is_withheld_and_its_findings_kept(
    project: Path,
) -> None:
    started = _start(project)
    output = json.dumps({"findings": [REPORT_FINDING], "payload": {"pairs": "three"}}).encode()

    result = started.end(JobStatus.failed, output)

    assert result["status"] == "error"
    assert "payload" not in result
    assert _codes(result) == [
        findings.VALIDATION_RESULT_INVALID,
        "kernel.part.failed",
        findings.JOB_NOT_SUCCEEDED,
    ]


def test_an_interrupted_job_is_never_finalised_and_has_no_completion_entry(project: Path) -> None:
    started = _start(project)

    started.service.interrupt(started.job_id)

    assert started.job_id not in started.service.kept
    assert [entry["status"] for entry in started.audit()] == ["pending"]
    with pytest.raises(ValueError, match="interrupted"):
        FinishedJob(started.job_id, SWEEP, ARGUMENTS, JobStatus.interrupted, None)


def test_a_job_that_ends_before_its_starting_call_returns_is_not_stamped(project: Path) -> None:
    service = StandInJobService(end_during_start=(JobStatus.succeeded, json.dumps(PAYLOAD).encode()))
    started = _start(project, service)

    result = json.loads(service.kept[started.job_id])

    assert result["status"] == "ok"
    assert "provenance" not in result
    assert _codes(result) == [findings.PROVENANCE_NOT_STAMPED]
    assert "provenance" not in started.audit()[0]  # the completion entry, written while the start still ran


def test_a_step_that_fails_while_finalising_gives_its_failure_outcome(
    project: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    started = _start(project)

    def failing_commit(self: AuditStep, call: CallState) -> None:
        raise RuntimeError("the audit failed")

    monkeypatch.setattr(AuditStep, "commit", failing_commit)
    result = started.end(output=json.dumps(PAYLOAD).encode())

    assert result["status"] == "ok"
    assert result["payload"] == PAYLOAD
    assert _codes(result) == [findings.AUDIT_NOT_WRITTEN]
    assert [entry["status"] for entry in started.audit()] == ["pending"]


def test_the_kept_result_is_refreshed_and_not_cut_and_its_lookup_is_cut(
    project: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    log = spy_on_cut(Log(), monkeypatch)
    service = StandInJobService(end_during_start=(JobStatus.succeeded, json.dumps(PAYLOAD).encode()))
    started = _start(project, service)
    assert log.events == ["cut"]  # the start's own pending result
    kept = json.loads(service.kept[started.job_id])

    def lookup(call: CallState) -> Envelope:
        return build(ResultParts(status=EnvelopeStatus.ok, payload={"result": kept}))

    lookup_tool = BoundTool(tool_descriptor(LOOKUP), lookup)
    chain = Chain({LOOKUP: lookup_tool}, schemas={LOOKUP: no_argument_schemas(LOOKUP)})
    looked_up = chain.call(LOOKUP, encoded({}), _context(project))

    # The provenance step's warning came after the build, and the refresh wrote the guidance from it.
    assert _codes(kept) == [findings.PROVENANCE_NOT_STAMPED]
    assert findings.PROVENANCE_NOT_STAMPED in kept["guidance"]
    assert looked_up.to_wire()["payload"] == {"result": kept}
    assert log.events == ["cut", "cut"]  # the lookup's send, and nothing for the kept result
