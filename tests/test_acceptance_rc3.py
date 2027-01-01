# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""Release candidate 3 acceptance (docs/release/candidates.md): the tool chain of spec 011, the result envelope of
spec 008 and the jobs of spec 004, run from installed wheels outside this checkout. The release gate runs it as
`pytest -m rc3`.

The project is a copy of the reference lamp-arm `hw/` record. A synthetic read tool runs through the real chain and
gives a valid envelope and one audit line. A job service process starts a short job and a long one through a
synthetic `sync_or_job` tool, whose body passes the call's own finaliser to `start_job`, and is then killed with
SIGKILL. A new service in a new process judges the long job `interrupted`, with the call that started it, and
serves the short job's kept result.

Left out because main does not give the wheels a public way to do it: the registered `jobs.*` tools (Phase 3 and
4), so a synthetic tool stands in for `jobs.start`, and any command-line tool call.

The wheels come from tests/_rc_wheels.py: with BENCHHAND_RC_DIST set, the release's own.
"""

from __future__ import annotations

import json
import shutil
import signal
from pathlib import Path

import pytest
from _rc_wheels import ROOT, UV, first_line, install_wheels, ok, start

LAMP_ARM_HW = ROOT / "reference" / "examples" / "lamp-arm" / "hw"
REPORT_SECONDS = 120.0
"""How long the test waits for the job service process to report its two jobs."""

# One xdist group, so `-n 4 --dist loadgroup` builds the module's venv once, on one worker (`task test-wheel`).
pytestmark = [
    pytest.mark.wheel,
    pytest.mark.rc3,
    pytest.mark.xdist_group("rc3"),
    pytest.mark.skipif(UV is None, reason="needs uv"),
]

# A chain of the six real steps around one synthetic tool, from the installed wheels' public names. The tool takes
# jobs.start's input contract (a `kind` and an `arguments` object) and returns an object payload.
ONE_TOOL_CHAIN = """
import sys

import benchhand_core
from benchhand_contracts import schema_at
from benchhand_contracts.models.tool.descriptor_schema import (
    Access,
    ToolDescriptor,
    ExecutionMode,
    StageGateClass,
    ToolAnnotations,
)
from benchhand_contracts.models.tool.registry_schema import ContractReference
from benchhand_core.middleware import BoundTool, CallContext, Chain, Surface, ToolSchemas

assert not benchhand_core.__file__.startswith(sys.argv[1]), benchhand_core.__file__
CONTRACTS = "https://benchhand.dev/contracts/"
INPUT_ID = f"{CONTRACTS}jobs/tools.schema.json#/$defs/JobStartInput"
NO_PAYLOAD_ID = f"{CONTRACTS}tool/descriptor.schema.json#/$defs/NoPayload"


def one_tool_chain(name, mode, body, **descriptor):
    bound = BoundTool(
        ToolDescriptor(
            name=name,
            title=name,
            description=f"The rc.3 acceptance tool {name}.",
            access=Access.read,
            stage_gate_class=StageGateClass.none,
            execution_mode=mode,
            phase=2,
            annotations=ToolAnnotations(read_only=True, destructive=False, idempotent=True, open_world=False),
            **descriptor,
        ),
        body,
    )
    schemas = ToolSchemas(
        input=ContractReference.model_validate({"id": INPUT_ID, "version": "0.1.0"}),
        payload=ContractReference.model_validate({"id": NO_PAYLOAD_ID, "version": "0.1.0"}),
        input_schema=schema_at(INPUT_ID),
        output_schema={
            "$id": f"{CONTRACTS}tools/{name}.output.schema.json",
            "properties": {"payload": {"type": "object"}},
        },
    )
    return Chain({name: bound}, schemas={name: schemas})


def context(project, call_id):
    return CallContext(
        project_root=project, session_id="rc3", call_id=call_id, benchhand_version="0.0.0", surface=Surface.mcp
    )
"""

# The read tool reads one record file through the call's report. Its envelope and stamp pass their contracts, the
# stamp names that file by path and digest, and the call's one audit line passes tool/audit, carries the same
# stamp and doesn't repeat the argument value.
TOOL_CALL = (
    ONE_TOOL_CHAIN
    + """
import hashlib
import json
from pathlib import Path

from benchhand_contracts import AuditEntry, ProvenanceStamp
from benchhand_contracts import Envelope as CheckedEnvelope
from benchhand_contracts.models.envelope.envelope_schema import EnvelopeStatus
from benchhand_core.envelope import ResultParts, build
from benchhand_core.middleware.audit import AUDIT_PATH

project = Path(sys.argv[2])
INPUT = "hw/product.yaml"
MARKER = "rc3-argument-marker-5f0c"


def read(call):
    with call.report.open_input(INPUT) as handle:
        size = len(handle.read())
    return build(ResultParts(status=EnvelopeStatus.ok, payload={"bytes": size}))


chain = one_tool_chain("rc3.read", ExecutionMode.sync, read)
raw = json.dumps({"kind": "rc3/read", "arguments": {"marker": MARKER}}).encode()
wire = chain.call("rc3.read", raw, context(project, "call-1")).to_wire()
data = (project / INPUT).read_bytes()
assert (wire["status"], wire.get("findings", []), wire["payload"]) == ("ok", [], {"bytes": len(data)}), wire
CheckedEnvelope.model_validate(wire)
ProvenanceStamp.model_validate(wire["provenance"])
assert wire["provenance"]["inputs"] == [{"path": INPUT, "sha256": hashlib.sha256(data).hexdigest()}], wire

audit = sorted((project / AUDIT_PATH).glob("*.jsonl"))
lines = [line for path in audit for line in path.read_text(encoding="utf-8").splitlines()]
assert len(lines) == 1, lines
entry = json.loads(lines[0])
AuditEntry.model_validate(entry)
assert (entry["call_id"], entry["tool"], entry["status"]) == ("call-1", "rc3.read", "ok"), entry
assert entry["provenance"] == wire["provenance"], entry
assert MARKER not in lines[0]
print("ok")
"""
)

# The job service process. Its tool's body starts the job of its call with the call's own finaliser. It waits until
# the short job succeeded and the long one runs, prints both ids as one JSON line, and waits to be killed.
OWNER = (
    ONE_TOOL_CHAIN
    + """
import json
import time
from pathlib import Path

from benchhand_contracts.models.envelope.envelope_schema import EnvelopeStatus
from benchhand_contracts.models.jobs.job_schema import JobStatus
from benchhand_core.envelope import ResultParts, build
from benchhand_core.jobs import Answered, JobService, JobSpec, JobStart, Started, job_status, start_job

project = Path(sys.argv[2])
# The checkout's shared wait, which the installed wheels lack.
sys.path.insert(0, str(Path(sys.argv[1]) / "tools" / "pytest_env"))
from wait_support import wait_until

ARGV = {
    "rc3/short": [
        sys.executable,
        "-c",
        "import json, os; open(os.environ['BENCHHAND_JOB_RESULT'], 'w').write(json.dumps({'swept': 3}))",
    ],
    "rc3/long": [sys.executable, "-c", "import time; time.sleep(600)"],  # a job that runs until the test kills it
}
service = JobService(project)
started = []


def body(call):
    kind = call.arguments["kind"]
    start = JobStart("rc3.start", call.arguments, JobSpec(kind, ARGV[kind]), finaliser=call.job_finaliser())
    outcome = start_job(service, start)
    assert isinstance(outcome, Started), outcome
    started.append(outcome.handle.job_id)
    return build(ResultParts(status=EnvelopeStatus.pending, job=outcome.handle))


def reached(job_id, status):
    answer = job_status(service, job_id)
    return isinstance(answer, Answered) and answer.handle.status is status


def run(kind, status, call_id):
    raw = json.dumps({"kind": kind, "arguments": {}}).encode()
    wire = chain.call("rc3.start", raw, context(project, call_id)).to_wire()
    assert wire["status"] == "pending", wire
    job_id = started.pop()
    wait_until(lambda: reached(job_id, status), 60, what=f"job {job_id} to reach {status.value}", interval=0.05)
    return job_id


chain = one_tool_chain("rc3.start", ExecutionMode.sync_or_job, body, idempotency_key="idempotency_key")
short = run("rc3/short", JobStatus.succeeded, "call-1")
long = run("rc3/long", JobStatus.running, "call-2")
print(json.dumps({"short": short, "long": long}), flush=True)
time.sleep(600)  # the process stays up until the test kills it: what the test restarts from
"""
)

# A new job service on the killed one's project, in a new process: what it reports and answers, as one JSON line.
# The short job's kept result must pass the envelope contract here, inside the installed wheels.
RECOVER = """
import json
import sys
from pathlib import Path

import benchhand_core
from benchhand_contracts import Envelope as CheckedEnvelope
from benchhand_core.jobs import Answered, Delivered, JobService, job_result, job_status

assert not benchhand_core.__file__.startswith(sys.argv[1]), benchhand_core.__file__
project, short, long = Path(sys.argv[2]), sys.argv[3], sys.argv[4]


def answer(service, job_id):
    status, result = job_status(service, job_id), job_result(service, job_id)
    assert isinstance(status, Answered), status
    rerun = status.rerun_call
    facts = {
        "status": status.handle.status.value,
        "exit_code": status.handle.exit_code,
        "rerun": None if rerun is None else {"tool": rerun.tool, "arguments": rerun.arguments},
    }
    if isinstance(result, Delivered):
        CheckedEnvelope.model_validate(result.payload.result)
        return {**facts, "result": result.payload.result}
    return {**facts, "refused": result.code}


with JobService(project) as service:
    report = service.start_report
    print(json.dumps({
        "journal_available": report.journal_available,
        "interrupted": list(report.interrupted),
        "short": answer(service, short),
        "long": answer(service, long),
    }))
"""


@pytest.fixture(scope="module")
def venv(tmp_path_factory: pytest.TempPathFactory) -> Path:
    """A fresh venv holding every workspace wheel: the release's, or ones built from this checkout."""
    return install_wheels(tmp_path_factory.mktemp("rc3"))


@pytest.fixture
def project(tmp_path: Path) -> Path:
    """A project root holding a copy of the reference lamp-arm `hw/` record."""
    root = tmp_path / "lamp-arm"
    shutil.copytree(LAMP_ARM_HW, root / "hw")
    return root


@pytest.fixture(scope="module")
def recovered(venv: Path, tmp_path_factory: pytest.TempPathFactory) -> dict:
    """The new service's answers once the job service process that started both jobs was killed with SIGKILL."""
    project = tmp_path_factory.mktemp("rc3-jobs") / "lamp-arm"
    shutil.copytree(LAMP_ARM_HW, project / "hw")
    python = venv / "bin" / "python"
    owner = start(project, python, "-c", OWNER, ROOT, project)
    assert owner.stdout is not None
    try:
        line = first_line(owner.stdout, REPORT_SECONDS)  # the whole line, bounded, a partial one included
    finally:
        owner.kill()
        owner.wait(timeout=REPORT_SECONDS)
        owner.stdout.close()
    assert line, "the job service process reported no jobs; its stderr is in the captured output"
    assert owner.returncode == -signal.SIGKILL
    ids = json.loads(line)
    answers = json.loads(
        ok(project, python, "-c", RECOVER, ROOT, project, ids["short"], ids["long"], timeout=REPORT_SECONDS)
    )
    return {"ids": ids, **answers}


def test_a_tool_call_through_the_chain_returns_a_valid_envelope_and_one_audit_line(
    venv: Path, project: Path
) -> None:
    assert (
        ok(project, venv / "bin" / "python", "-c", TOOL_CALL, ROOT, project, timeout=REPORT_SECONDS).strip()
        == "ok"
    )


def test_a_job_whose_service_was_killed_is_interrupted_with_its_rerun_call(recovered: dict) -> None:
    assert recovered["journal_available"] is True
    assert recovered["interrupted"] == [recovered["ids"]["long"]]
    assert recovered["long"] == {
        "status": "interrupted",
        "exit_code": None,
        "rerun": {"tool": "rc3.start", "arguments": {"kind": "rc3/long", "arguments": {}}},
        "refused": "jobs.not_finalised",
    }


def test_a_short_jobs_kept_result_is_served_after_the_restart(recovered: dict) -> None:
    short = recovered["short"]
    assert (short["status"], short["exit_code"], short["rerun"]) == ("succeeded", 0, None)
    assert (short["result"]["status"], short["result"]["payload"]) == ("ok", {"swept": 3}), short["result"]
