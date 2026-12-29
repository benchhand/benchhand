# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The `--through-chain` steps: `version.parts` called through spec 011's shipped registry, wiring and chain on the
record copy (spec 003 Phase 3 review gate, bead bhn-mol-9jv.5). They follow `setup` of the standard run and replace
everything after it.

`version.parts` reads the unsealed project, then each version the storage seal publishes, and must leave the record
folder and the sealed folder byte-identical. Each envelope is checked against the tool's bundled output schema. The
`version.seal` tool is gone (design-v8.7 §14, M5.7b), so the two versions are sealed by the storage seal itself, not
through the chain. A call holds no record value: the steps report statuses, verdicts, finding codes and counts
only."""

from __future__ import annotations

import hashlib
import json
import re
import time
from collections.abc import Mapping
from datetime import UTC, datetime
from importlib.resources import files
from pathlib import Path
from typing import Any

from benchhand.flags import FLAGS
from benchhand_contracts import violations
from benchhand_contracts.models.envelope.envelope_schema import EnvelopeStatus
from benchhand_contracts.models.record.bundle_manifest_schema import VersionPart
from benchhand_core.middleware import CallContext, Envelope, Surface, build_chain
from benchhand_core.storage.hashing import snapshot
from benchhand_core.storage.objects import FilesystemObjectStore
from benchhand_core.storage.seal import SealOutcome, seal
from benchhand_core.storage.staging import BuildWriter
from referencing import Registry
from referencing.jsonschema import DRAFT202012

from .run import ACTIONS, JOB_ID, ChainCall, Outcome, Run, RunInputs, StepAction

PART_NUMBER = re.compile(r"[A-Z]{2,5}-[0-9]{4}")
PARTS = "version.parts"
SECOND_JOB_ID = "storage-run-2"
NOT_SEALED = "version.not_sealed"
CONTRACTS = files("benchhand_contracts")
OUTPUTS: dict[str, dict[str, Any]] = {
    name: json.loads((CONTRACTS / f"tools/{name}.output.schema.json").read_text(encoding="utf-8"))
    for name in (PARTS,)
}
"""The bundled output (envelope) schema of each tool: the contract every result it sends meets."""
REGISTRY = Registry().with_resources(
    [(schema["$id"], DRAFT202012.create_resource(schema)) for schema in OUTPUTS.values()]
)


def _codes(wire: Mapping[str, Any]) -> tuple[str, ...]:
    return tuple(sorted({finding["code"] for finding in wire.get("findings", [])}))


def _call(root: Path, tool: str, arguments: Mapping[str, Any], call_id: str) -> tuple[Envelope, float]:
    """`tool` through the shipped registry, wiring and chain, as one MCP call; its own seconds."""
    _registry, chain = build_chain(
        RunInputs(root), defined_flags={flag.key for flag in FLAGS}, enabled_flags=()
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


def seal_version(run: Run, version: str) -> Outcome:
    """The storage seal of the latest completed staged build, as version `version`: the versions `version.parts`
    reads next."""
    outcome = seal(run.layout)
    if not isinstance(outcome, SealOutcome):
        return False, f"refused: {', '.join(sorted({finding.code for finding in outcome.findings}))}"
    expected = outcome.version == version and outcome.build_digest == run.build_digest
    return (
        expected,
        f"{outcome.version}, manifest {outcome.manifest_sha256[:12]}, sealed: {_versions(run.project)}",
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


def chain_steps() -> tuple[tuple[str, StepAction], ...]:
    """The steps of `--through-chain`, after the first (`copy` or `convert`)."""
    return (
        ("repository", ACTIONS["repository"]),
        ("setup", ACTIONS["setup"]),
        ("parts-unsealed", parts_unsealed),
        ("build", build_first),
        ("result-1", ACTIONS["result-1"]),
        ("result-2", ACTIONS["result-2"]),
        ("seal-1", lambda run: seal_version(run, "v1")),
        ("parts-v1", lambda run: _parts(run, "parts-v1", "v1")),
        ("build-2", build_second),
        ("seal-2", lambda run: seal_version(run, "v2")),
        ("parts-v2", lambda run: _parts(run, "parts-v2", "v2")),
    )
