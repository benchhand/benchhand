# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The synthetic read and write tools, and the real chain around them, built from the installed packages."""

from __future__ import annotations

import json
import time
from dataclasses import dataclass, field
from pathlib import Path

from benchhand_contracts import schema_at
from benchhand_contracts.models.envelope.envelope_schema import EnvelopeStatus
from benchhand_contracts.models.tool.descriptor_schema import (
    Access,
    BenchhandToolDescriptorProvisional,
    ExecutionMode,
    StageGateClass,
    ToolAnnotations,
)
from benchhand_contracts.models.tool.registry_schema import ContractReference
from benchhand_core.envelope.builder import ResultParts, build
from benchhand_core.middleware import (
    BoundTool,
    CallContext,
    CallState,
    Chain,
    ChainSlots,
    Envelope,
    JsonObject,
    Surface,
    ToolSchemas,
)
from benchhand_core.middleware.digest import arguments_digest
from benchhand_core.middleware.registry import REGISTRY_FOLDER

READ, WRITE = "synthetic.read", "synthetic.write"
CONTRACTS = "https://benchhand.github.io/benchhand/contracts/"
INPUT_ID = f"{CONTRACTS}jobs/tools.schema.json#/$defs/JobStartInput"
"""Both tools take a ``kind`` and a free ``arguments`` object, so a call near 10 KB validates."""
OUTPUT_BUNDLE = json.loads((REGISTRY_FOLDER / "jobs.status.output.schema.json").read_text(encoding="utf-8"))
"""Both tools return the payload of ``jobs.status``; no synthetic tool is registered, so its bundle stands in."""
PAYLOAD: JsonObject = {
    "jobId": "job-0001",
    "kind": "synthetic/sweep",
    "idempotencyKey": None,
    "inputsDigest": arguments_digest({}, None),
    "status": "succeeded",
    "progress": {"fraction": 1.0, "message": "done"},
    "resultPath": "/synthetic/job-0001.json",
    "logPath": "/synthetic/job-0001.log",
    "exitCode": 0,
    "error": None,
    "createdAt": "2026-11-25T05:08:13Z",
    "startedAt": "2026-11-25T05:08:14Z",
    "finishedAt": "2026-11-25T05:09:14Z",
}


def arguments(marker: str, **extra: object) -> JsonObject:
    """Arguments both tools' input contract accepts; ``marker`` is a value the audit must never repeat."""
    return {"kind": "synthetic/sweep", "arguments": {"marker": marker, **extra}}  # type: ignore[dict-item]


def _descriptor(name: str, access: Access) -> BenchhandToolDescriptorProvisional:
    return BenchhandToolDescriptorProvisional(
        name=name,
        title=name,
        description=f"The synthetic tool {name}.",
        access=access,
        stage_gate_class=StageGateClass.none,
        execution_mode=ExecutionMode.sync,
        phase=2,
        annotations=ToolAnnotations(
            read_only=access is Access.read, destructive=False, idempotent=True, open_world=False
        ),
    )


@dataclass
class Bench:
    """The chain over one record copy, the body time of each call, and the call counter."""

    project: Path
    input_path: str
    chain: Chain = field(init=False)
    body_seconds: list[float] = field(default_factory=list)
    calls: int = 0

    def __post_init__(self) -> None:
        schemas = ToolSchemas(
            input=ContractReference.model_validate({"id": INPUT_ID, "version": "0.1.0"}),
            payload=ContractReference.model_validate(OUTPUT_BUNDLE["x-payload"]),
            input_schema=schema_at(INPUT_ID),
            output_schema=OUTPUT_BUNDLE,
        )
        tools = {
            READ: BoundTool(_descriptor(READ, Access.read), self._read),
            WRITE: BoundTool(_descriptor(WRITE, Access.write), self._write),
        }
        self.chain = Chain(tools, ChainSlots(), schemas={name: schemas for name in tools})

    def _read(self, call: CallState) -> Envelope:
        started = time.perf_counter()
        with call.report.open_input(self.input_path) as handle:
            handle.read()
        envelope = build(ResultParts(status=EnvelopeStatus.ok, payload=PAYLOAD))
        self.body_seconds.append(time.perf_counter() - started)
        return envelope

    def _write(self, call: CallState) -> Envelope:
        started = time.perf_counter()
        envelope = build(ResultParts(status=EnvelopeStatus.ok, payload=PAYLOAD))
        self.body_seconds.append(time.perf_counter() - started)
        return envelope

    def context(self) -> CallContext:
        self.calls += 1
        return CallContext(
            project_root=self.project,
            session_id="chain-run",
            call_id=f"call-{self.calls}",
            benchhand_version="0.0.0",
            surface=Surface.mcp,
        )
