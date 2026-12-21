# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The `--through-chain` steps: `version.parts` and `version.seal` called through spec 011's shipped registry, wiring
and chain on the record copy (spec 003 Phase 3 review gate, bead bhn-mol-9jv.5). They follow `setup` of the
standard run and replace everything after it.

The seal runs twice: in the call, from a run with no job service, and as its own job, from a run with a real job
service and an `idempotency_key` (FR-050). `version.parts` reads the unsealed project, then each sealed version, and
must leave the record folder and the sealed folder byte-identical. Each envelope is checked against the tool's
bundled output schema, and the job's kept result must hold one completion entry in the audit log, so the chain
finalised it once (spec 011, FR-062).

The shipped stage check is `StageCheckUnavailable` (`STUB(bhn-ibwg)`), which refuses every seal. The first seal
call uses it, and must be refused with no change on disk. The later ones use `AllowStageCheck`, a labelled stand-in
that allows every stage, as the tests of the tools do (`ShippedFlowStandIn`); the run says so in each step it
applies to. A call holds no record value: the steps report statuses, verdicts, finding codes and counts only."""

from __future__ import annotations

import hashlib
import json
import re
import time
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from datetime import UTC, datetime
from importlib.resources import files
from pathlib import Path
from typing import Any

from benchhand.flags import FLAGS
from benchhand_contracts import violations
from benchhand_contracts.models.envelope.envelope_schema import EnvelopeStatus
from benchhand_contracts.models.jobs.job_schema import JobStatus
from benchhand_contracts.models.record.bundle_manifest_schema import VersionPart
from benchhand_core.jobs import Delivered, JobService, job_result
from benchhand_core.middleware import (
    CallContext,
    ChainSlots,
    Envelope,
    JobServicePort,
    Surface,
    build_chain,
)
from benchhand_core.middleware.audit import AUDIT_PATH
from benchhand_core.middleware.policy import StageAllowed, StageDecision
from benchhand_core.storage.hashing import snapshot
from benchhand_core.storage.objects import FilesystemObjectStore
from benchhand_core.storage.staging import BuildWriter
from referencing import Registry
from referencing.jsonschema import DRAFT202012

from .run import ACTIONS, JOB_ID, ChainCall, Outcome, Run, RunInputs, StepAction

PART_NUMBER = re.compile(r"[A-Z]{2,5}-[0-9]{4}")
SEAL = "version.seal"
PARTS = "version.parts"
SECOND_JOB_ID = "storage-run-2"
# The calls that ran under the stand-in stage check (`AllowStageCheck`); the shipped-check call and the parts calls did not.
STAND_IN_STEPS = frozenset({"seal-call", "seal-job-start", "seal-job-result"})
SEAL_KEY = "storage-run:seal:1"
JOB_WAIT_SECONDS = 120.0
NOT_SEALED = "version.not_sealed"
STAGE_UNKNOWN = "chain.policy.stage_unknown"
"""The finding code of the shipped stage check's refusal: it can't reach an answer (spec 011, FR-032)."""
CONTRACTS = files("benchhand_contracts")
OUTPUTS: dict[str, dict[str, Any]] = {
    name: json.loads((CONTRACTS / f"tools/{name}.output.schema.json").read_text(encoding="utf-8"))
    for name in (SEAL, PARTS)
}
"""The bundled output (envelope) schema of each tool: the contract every result it sends meets."""
REGISTRY = Registry().with_resources(
    [(schema["$id"], DRAFT202012.create_resource(schema)) for schema in OUTPUTS.values()]
)
JOB_ENDED = frozenset({JobStatus.succeeded, JobStatus.failed, JobStatus.cancelled})


class AllowStageCheck:
    """A labelled stand-in for spec 001's stage check, which doesn't exist yet (`STUB(bhn-ibwg)`): it allows
    every tool of class `seal`, as `ShippedFlowStandIn` does at a stage that runs the seal."""

    def check(self, context: CallContext, stage_gate_class: Any) -> StageDecision:
        return StageAllowed()


@dataclass
class _Port:
    """The job port of a run over a real job service."""

    service: JobService

    def run[T](self, operation: Callable[[JobService], T], /) -> T:
        return operation(self.service)


def _codes(wire: Mapping[str, Any]) -> tuple[str, ...]:
    return tuple(sorted({finding["code"] for finding in wire.get("findings", [])}))


def _call(  # noqa: PLR0913 - the project, the tool and its arguments, then the run's job port and stage check
    root: Path,
    tool: str,
    arguments: Mapping[str, Any],
    call_id: str,
    *,
    jobs: JobServicePort | None = None,
    stage_check: Any = None,
) -> tuple[Envelope, float]:
    """`tool` through the shipped registry, wiring and chain, as one MCP call; its own seconds."""
    inputs = RunInputs(root) if jobs is None else RunInputs(root, jobs=jobs)
    slots = ChainSlots() if stage_check is None else ChainSlots(stage_check=stage_check)
    _registry, chain = build_chain(
        inputs, defined_flags={flag.key for flag in FLAGS}, enabled_flags=(), slots=slots
    )
    context = CallContext(
        project_root=root,
        session_id="storage-run",
        call_id=call_id,
        benchhand_version="0.0.0",
        surface=Surface.mcp,
    )
    started = time.perf_counter()
    shown = chain.call(tool, json.dumps(dict(arguments)).encode(), context)
    return shown, time.perf_counter() - started


def _record(run: Run, step: str, tool: str, wire: Mapping[str, Any], seconds: float) -> ChainCall:
    """Keep what the envelope's wire form says, judged against the tool's bundled output schema."""
    broken = violations(OUTPUTS[tool]["$id"], dict(wire), registry=REGISTRY)
    job = wire.get("job")
    made = ChainCall(
        step=step,
        tool=tool,
        status=wire["status"],
        verdict=wire.get("verdict"),
        finding_codes=_codes(wire),
        valid=not broken,
        job_id=job["jobId"] if isinstance(job, Mapping) else None,
        seconds=seconds,
    )
    run.calls.append(made)
    return made


def _shown(made: ChainCall) -> str:
    return (
        f"{made.tool}: status {made.status}, verdict {made.verdict}, "
        f"findings {', '.join(made.finding_codes) or 'none'}, "
        f"valid against the output schema: {made.valid}, call {made.seconds:.3f} s"
    )


def _tree(project: Path) -> str:
    """One digest of the record folder `design/` and the sealed folder, each file by path and content: what a read
    tool must leave as it was."""
    digest = hashlib.sha256()
    for folder in (project / "design", project / ".benchhand" / "sealed"):
        for path in sorted(folder.rglob("*")) if folder.is_dir() else ():
            if path.is_file():
                relative = path.relative_to(project).as_posix()
                digest.update(f"{relative}\0{hashlib.sha256(path.read_bytes()).hexdigest()}\n".encode())
    return digest.hexdigest()


def _versions(project: Path) -> list[str]:
    folder = project / ".benchhand/sealed/versions"
    return sorted(path.name for path in folder.iterdir() if path.is_dir()) if folder.is_dir() else []


def _audit(project: Path) -> list[dict[str, Any]]:
    folder = project / AUDIT_PATH
    lines = (line for path in sorted(folder.glob("*.jsonl")) for line in path.read_text().splitlines())
    return [json.loads(line) for line in lines if line] if folder.is_dir() else []


def parts_unsealed(run: Run) -> Outcome:
    """`version.parts` on a project with no sealed version: an error with `version.not_sealed`, and no change."""
    before = _tree(run.project)
    shown, seconds = _call(run.project, PARTS, {}, "parts-unsealed")
    made = _record(run, "parts-unsealed", PARTS, shown.to_wire(), seconds)
    expected = (
        made.status == EnvelopeStatus.error.value
        and made.finding_codes == (NOT_SEALED,)
        and made.valid
        and _tree(run.project) == before
    )
    return expected, _shown(made)


def seal_shipped(run: Run) -> Outcome:
    """`version.seal` with the shipped stage check: refused with no change on disk, as no stage check is built."""
    before = _tree(run.project)
    shown, seconds = _call(run.project, SEAL, {}, "seal-shipped")
    made = _record(run, "seal-shipped", SEAL, shown.to_wire(), seconds)
    expected = (
        made.status == EnvelopeStatus.refused.value
        and made.finding_codes == (STAGE_UNKNOWN,)
        and made.valid
        and _tree(run.project) == before
        and _versions(run.project) == []
    )
    return expected, f"{_shown(made)}; nothing sealed: {_versions(run.project) == []}"


def seal_call(run: Run) -> Outcome:
    """`version.seal` in the call, from a run with no job service, under the labelled stage-check stand-in."""
    shown, seconds = _call(run.project, SEAL, {}, "seal-call", stage_check=AllowStageCheck())
    wire = shown.to_wire()
    made = _record(run, "seal-call", SEAL, wire, seconds)
    payload = wire.get("payload") or {}
    expected = (
        made.status == EnvelopeStatus.ok.value
        and made.valid
        and made.job_id is None
        and payload.get("version") == "v1"
        and payload.get("build_digest") == run.build_digest
        and _versions(run.project) == ["v1"]
    )
    return expected, (
        f"{_shown(made)}; version {payload.get('version')}, {len(payload.get('carried', []))} carried, "
        f"{len(payload.get('not_carried', []))} not carried, staging removed "
        f"{len(payload.get('staging_removed', []))}; stage check: the stand-in"
    )


def _parts(run: Run, step: str, version: str) -> Outcome:
    """`version.parts` of `version`: ok, with the version's own payload, leaving record and sealed folders as they
    were."""
    before = _tree(run.project)
    shown, seconds = _call(run.project, PARTS, {"version": version}, step)
    wire = shown.to_wire()
    made = _record(run, step, PARTS, wire, seconds)
    payload = wire.get("payload") or {}
    unchanged = _tree(run.project) == before
    expected = (
        made.status == EnvelopeStatus.ok.value
        and made.valid
        and payload.get("version") == version
        and unchanged
    )
    return expected, (
        f"{_shown(made)}; version {payload.get('version')}, {len(payload.get('parts', []))} parts, "
        f"record and sealed folders byte-identical: {unchanged}"
    )


def _ended(service: JobService, job_id: str) -> bool:
    deadline = time.monotonic() + JOB_WAIT_SECONDS
    while time.monotonic() < deadline:
        service.reap()
        if service.status(job_id).status in JOB_ENDED:
            return True
        time.sleep(0.05)
    return False


def _completions(project: Path, job_id: str) -> int:
    """The audit entries that finalised the job `job_id`: its completion entries, not the pending one."""
    return sum(
        1
        for entry in _audit(project)
        if entry.get("job_id") == job_id and entry.get("status") != EnvelopeStatus.pending.value
    )


def _part_numbers(project: Path) -> list[str]:
    """The part numbers the record's `design/parts/` folders name, as the parts contract spells them."""
    folder = project / "design" / "parts"
    names = sorted(path.name for path in folder.iterdir() if path.is_dir()) if folder.is_dir() else []
    return [name for name in names if PART_NUMBER.fullmatch(name)]


def staged_parts_build(run: Run, job_id: str) -> Outcome:
    """A build by the staged-build writer, not a kernel: one text output, and one generated binary for each part
    folder of the record, listed as that part's output. A record with no part folder gets one assembly-wide
    binary."""
    layout = run.layout
    store = FilesystemObjectStore(layout)
    writer = BuildWriter.start(layout, job_id)
    writer.write_output("metrics/report.json", json.dumps({"written_by": "storage_run"}).encode())
    source = run.work / "storage-run.stl"
    source.write_bytes(b"solid storage_run\nendsolid storage_run\n")
    stored = store.put(source)
    numbers = _part_numbers(run.project)
    parts: dict[str, VersionPart] = {}
    for number in numbers or [None]:
        output = f"parts/{number or 'storage-run'}.stl"
        writer.link_binary(stored, output)
        if number:
            parts[number] = VersionPart(outputs=[output])
    run.build_digest = writer.complete(snapshot(layout.root), parts, completed_at=datetime.now(UTC))
    return len(run.build_digest) == 64, f"build digest {run.build_digest[:12]}, {len(numbers)} parts listed"


def build_first(run: Run) -> Outcome:
    return staged_parts_build(run, JOB_ID)


def build_second(run: Run) -> Outcome:
    return staged_parts_build(run, SECOND_JOB_ID)


def seal_job(run: Run) -> Outcome:
    """`version.seal` with an `idempotency_key`, so it runs as its own job of a real job service: the call answers
    `pending`, and the job's kept result is an ok envelope that validates, with one completion entry."""
    with JobService(run.project, grace_seconds=0.5) as service:
        shown, seconds = _call(
            run.project,
            SEAL,
            {"idempotency_key": SEAL_KEY},
            "seal-job",
            jobs=_Port(service),
            stage_check=AllowStageCheck(),
        )
        started = _record(run, "seal-job-start", SEAL, shown.to_wire(), seconds)
        job = shown.job
        if started.status != EnvelopeStatus.pending.value or job is None or not started.valid:
            return False, f"{_shown(started)}; no job was started"
        ended = _ended(service, job.job_id)
        delivered = job_result(service, job.job_id)
    if not ended or not isinstance(delivered, Delivered):
        return (
            False,
            f"{_shown(started)}; job {job.kind} ended: {ended}, result kept: {isinstance(delivered, Delivered)}",
        )
    result = delivered.payload.result
    final = _record(run, "seal-job-result", SEAL, result, 0.0)
    completions = _completions(run.project, job.job_id)
    payload = result.get("payload") or {}
    expected = (
        job.kind == "version/seal"
        and final.status == EnvelopeStatus.ok.value
        and final.valid
        and payload.get("version") == "v2"
        and completions == 1
        and _versions(run.project) == ["v1", "v2"]
    )
    return expected, (
        f"{_shown(started)}; job kind {job.kind}; result: status {final.status}, "
        f"findings {', '.join(final.finding_codes) or 'none'}, valid: {final.valid}, "
        f"version {payload.get('version')}; completion entries {completions}; stage check: the stand-in"
    )


def chain_steps() -> tuple[tuple[str, StepAction], ...]:
    """The steps of `--through-chain`, after the first (`copy` or `convert`)."""
    return (
        ("repository", ACTIONS["repository"]),
        ("setup", ACTIONS["setup"]),
        ("parts-unsealed", parts_unsealed),
        ("build", build_first),
        ("result-1", ACTIONS["result-1"]),
        ("result-2", ACTIONS["result-2"]),
        ("seal-shipped", seal_shipped),
        ("seal-call", seal_call),
        ("parts-v1", lambda run: _parts(run, "parts-v1", "v1")),
        ("build-2", build_second),
        ("seal-job", seal_job),
        ("parts-v2", lambda run: _parts(run, "parts-v2", "v2")),
    )
