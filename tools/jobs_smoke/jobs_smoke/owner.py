# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The job service process of the smoke. Run by path, ``python owner.py <project>``, so it needs no import of this
package. It starts a short job and a long one the way a tool body does, through a real ``Chain`` that gives each job
its finaliser, waits until the short one succeeded and the long one runs, prints their ids as one JSON line, and then
waits to be killed."""

from __future__ import annotations

import itertools
import json
import sys
import time
from pathlib import Path

from benchhand_contracts import schema_at
from benchhand_contracts.models.envelope.envelope_schema import EnvelopeStatus
from benchhand_contracts.models.jobs.job_schema import JobStatus
from benchhand_contracts.models.tool.descriptor_schema import (
    Access,
    BenchhandToolDescriptorProvisional,
    ExecutionMode,
    StageGateClass,
    ToolAnnotations,
)
from benchhand_contracts.models.tool.registry_schema import ContractReference
from benchhand_core.envelope.builder import ResultParts, build
from benchhand_core.jobs import Answered, JobService, JobSpec, JobStart, Started, job_status, start_job
from benchhand_core.middleware import BoundTool, CallContext, CallState, Chain, Envelope, Surface, ToolSchemas

TOOL = "synthetic.jobs_start"
SHORT_KIND, LONG_KIND = "smoke/short", "smoke/long"
SHORT_ARGV = [
    sys.executable,
    "-c",
    "import json, os; open(os.environ['BENCHHAND_JOB_RESULT'], 'w').write(json.dumps({'swept': 3}))",
]
LONG_ARGV = [sys.executable, "-c", "import time; time.sleep(600)"]
WAIT_SECONDS = 60.0
"""How long the owner waits for a job to reach the status the smoke needs, before it gives up."""
CONTRACTS = "https://benchhand.github.io/benchhand/contracts/"
INPUT_ID = f"{CONTRACTS}jobs/tools.schema.json#/$defs/JobStartInput"
NO_PAYLOAD_ID = f"{CONTRACTS}tool/descriptor.schema.json#/$defs/NoPayload"
_CALLS = itertools.count(1)


def _chain(service: JobService, started: list[Started]) -> Chain:
    """A chain with one tool, a stand-in for ``jobs.start``, whose body starts the job of the call it runs."""
    descriptor = BenchhandToolDescriptorProvisional(
        name=TOOL,
        title=TOOL,
        description=f"The synthetic tool {TOOL}.",
        access=Access.read,
        stage_gate_class=StageGateClass.none,
        execution_mode=ExecutionMode.sync_or_job,
        phase=2,
        idempotency_key="idempotency_key",
        annotations=ToolAnnotations(read_only=True, destructive=False, idempotent=True, open_world=False),
    )
    schemas = ToolSchemas(
        input=ContractReference.model_validate({"id": INPUT_ID, "version": "0.1.0"}),
        payload=ContractReference.model_validate({"id": NO_PAYLOAD_ID, "version": "0.1.0"}),
        input_schema=schema_at(INPUT_ID),
        output_schema={
            "$id": f"{CONTRACTS}tools/{TOOL}.output.schema.json",
            "properties": {"payload": {"type": "object"}},
        },
    )

    def body(call: CallState) -> Envelope:
        if call.arguments is None:
            raise RuntimeError("the call has no validated arguments")
        kind = str(call.arguments["kind"])
        argv = SHORT_ARGV if kind == SHORT_KIND else LONG_ARGV
        start = JobStart(TOOL, call.arguments, JobSpec(kind, argv), finaliser=call.job_finaliser())
        outcome = start_job(service, start)
        if not isinstance(outcome, Started):
            raise RuntimeError(f"the job was not started: {type(outcome).__name__}")
        started.append(outcome)
        return build(ResultParts(status=EnvelopeStatus.pending, job=outcome.handle))

    return Chain({TOOL: BoundTool(descriptor, body)}, schemas={TOOL: schemas})


def _wait_for(service: JobService, job_id: str, status: JobStatus) -> None:
    deadline = time.monotonic() + WAIT_SECONDS
    while time.monotonic() < deadline:
        answer = job_status(service, job_id)
        if isinstance(answer, Answered) and answer.handle.status is status:
            return
        time.sleep(0.05)
    raise RuntimeError(f"a job did not reach {status.value} within {WAIT_SECONDS} seconds")


def _start(chain: Chain, service: JobService, started: list[Started], kind: str) -> str:
    context = CallContext(
        project_root=service.project_root,
        session_id="jobs-smoke",
        call_id=f"call-{next(_CALLS)}",
        benchhand_version="0.0.0",
        surface=Surface.mcp,
    )
    chain.call(TOOL, json.dumps({"kind": kind, "arguments": {}}).encode(), context)
    if not started:
        raise RuntimeError("the call did not start a job")
    return started.pop().handle.job_id


def main(project: Path) -> None:
    service = JobService(project)
    started: list[Started] = []
    chain = _chain(service, started)
    short = _start(chain, service, started, SHORT_KIND)
    _wait_for(service, short, JobStatus.succeeded)
    long = _start(chain, service, started, LONG_KIND)
    _wait_for(service, long, JobStatus.running)
    print(json.dumps({"short": short, "long": long}), flush=True)
    time.sleep(WAIT_SECONDS * 10)  # until the smoke kills this process


if __name__ == "__main__":
    main(Path(sys.argv[1]))
