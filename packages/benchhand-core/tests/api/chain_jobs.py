# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""Starts jobs the way a tool body does: through a real ``Chain``, with the finaliser of ``CallState.job_finaliser()``
(spec 004 B5, bhn-3rzy; spec 011 FR-062).

Phase 3 registers the real ``jobs.start`` tool. Until then a body stands in for it: it starts the job with the
``JobStart`` or the ``JobStartInput`` a test gives it, but with the chain's finaliser. ``start_kind_job`` runs it as
``jobs.start`` under the published contracts, whose payload is ``NoPayload``. ``start_job`` runs it as the synthetic
tool ``SYNTHETIC_START``, whose output contract takes any object, or the payload a test gives it, so that a job's
result can carry one. The chain writes the call's audit entry and stamp as it does for any call, and builds each
job's finalised result when the job ends."""

from __future__ import annotations

import itertools
import json
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field, replace
from importlib.resources import files

from benchhand_contracts import schema_at
from benchhand_contracts.models.envelope.envelope_schema import EnvelopeStatus
from benchhand_contracts.models.jobs.job_schema import JobStatus
from benchhand_contracts.models.jobs.tools_schema import JobStartInput
from benchhand_contracts.models.tool.descriptor_schema import ExecutionMode
from benchhand_contracts.models.tool.registry_schema import ContractReference
from benchhand_core.envelope.builder import ResultParts, build
from benchhand_core.jobs import (
    Delivered,
    JobKinds,
    JobService,
    JobStart,
    Refused,
    Replayed,
    Started,
    StartOutcome,
    job_result,
)
from benchhand_core.jobs import (
    start_job as start_job_with_its_finaliser,
)
from benchhand_core.jobs import (
    start_kind_job as start_kind_job_with_its_finaliser,
)
from benchhand_core.jobs.finalise import FinishedJob, ResultFinaliser
from benchhand_core.jobs.keys import IDEMPOTENCY_KEY_FIELD
from benchhand_core.middleware import BoundTool, CallContext, CallState, Chain, Envelope, Surface
from benchhand_core.middleware.audit import AUDIT_PATH
from benchhand_core.middleware.registry import ToolSchemas
from middleware.conftest import CONTRACTS, NO_PAYLOAD_ID, tool_descriptor
from middleware.test_audit_step import entries_in
from pydantic import JsonValue
from wait_support import wait_until

JOBS_START = "jobs.start"
SYNTHETIC_START = "synthetic.jobs_start"
"""The tool ``start_job`` calls: a ``jobs.start`` whose payload contract a test may choose."""
JOB_START_INPUT_ID = f"{CONTRACTS}jobs/tools.schema.json#/$defs/JobStartInput"
NO_ARGUMENTS: dict[str, JsonValue] = {"kind": "kernel/build", "arguments": {}}
"""The arguments of an unkeyed jobs.start call that passes its input contract."""
_CALLS = itertools.count(1)


@dataclass
class CountingFinaliser:
    """Wraps a finaliser and keeps each ``FinishedJob`` it was handed and the bytes it returned."""

    inner: ResultFinaliser
    handed: list[FinishedJob] = field(default_factory=list)
    returned: list[bytes] = field(default_factory=list)

    def finalise(self, finished: FinishedJob) -> bytes:
        self.handed.append(finished)
        result = self.inner.finalise(finished)
        self.returned.append(result)
        return result


@dataclass
class Counted:
    """A ``wrap`` for ``start_job`` that counts: it wraps each chain finaliser in a ``CountingFinaliser`` and keeps
    them in the order the jobs were started."""

    finalisers: list[CountingFinaliser] = field(default_factory=list)

    def __call__(self, inner: ResultFinaliser) -> ResultFinaliser:
        counting = CountingFinaliser(inner)
        self.finalisers.append(counting)
        return counting

    @property
    def handed(self) -> list[FinishedJob]:
        """Every job any finaliser was handed, in the order it was handed."""
        return [finished for counting in self.finalisers for finished in counting.handed]

    @property
    def returned(self) -> dict[str, bytes]:
        """The bytes each finalised job was given, by job id."""
        return {
            finished.job_id: result
            for counting in self.finalisers
            for finished, result in zip(counting.handed, counting.returned, strict=True)
        }


def output_schema(payload: dict[str, object] | None = None) -> dict[str, object]:
    """The synthetic tool's output contract: an envelope whose payload is ``payload``, any object by default."""
    return {
        "$id": f"{CONTRACTS}tools/{SYNTHETIC_START}.output.schema.json",
        "properties": {"payload": payload if payload is not None else {"type": "object"}},
    }


def _synthetic_schemas(payload: dict[str, object] | None) -> ToolSchemas:
    return ToolSchemas(
        input=ContractReference.model_validate({"id": JOB_START_INPUT_ID, "version": "0.1.0"}),
        payload=ContractReference.model_validate({"id": NO_PAYLOAD_ID, "version": "0.1.0"}),
        input_schema=schema_at(JOB_START_INPUT_ID),
        output_schema=output_schema(payload),
    )


def published_schemas() -> ToolSchemas:
    """The contracts of ``jobs.start`` as the tool registry publishes them: the bundled input and output schemas,
    whose payload is ``NoPayload``."""
    folder = files("benchhand_contracts") / "tools"
    [entry] = [
        tool
        for tool in json.loads((folder / "registry.json").read_text())["tools"]
        if tool["descriptor"]["name"] == JOBS_START
    ]
    return ToolSchemas(
        input=ContractReference.model_validate(entry["input"]),
        payload=ContractReference.model_validate(entry["payload"]),
        input_schema=json.loads((folder / entry["input_schema"]).read_text()),
        output_schema=json.loads((folder / entry["output_schema"]).read_text()),
    )


def start_job(
    service: JobService,
    start: JobStart,
    *,
    wrap: Callable[[ResultFinaliser], ResultFinaliser] | None = None,
    payload: dict[str, object] | None = None,
) -> StartOutcome:
    """``start_job`` on ``service`` for the call of ``SYNTHETIC_START`` with ``start``'s arguments, whose job is of
    that tool in place of ``start``'s own (the finaliser refuses a job of another tool) and takes the chain's
    finaliser in place of ``start``'s own, wrapped by ``wrap`` if given, and whose payload contract is
    ``payload``. The outcome is the one the operation answered; an error it raised is raised here."""
    return _called(
        service,
        start.arguments,
        lambda finaliser: start_job_with_its_finaliser(
            service, replace(start, tool=SYNTHETIC_START, finaliser=finaliser)
        ),
        wrap,
        (SYNTHETIC_START, _synthetic_schemas(payload)),
    )


def waiting_call(
    service: JobService,
    start: JobStart,
    *,
    wrap: Callable[[ResultFinaliser], ResultFinaliser] | None = None,
    patience_seconds: float = 30.0,
) -> tuple[Envelope, str]:
    """The call of ``SYNTHETIC_START`` whose body starts ``start``'s job, waits for it to end and returns the job's
    finalised result, as a tool that waits does (spec 016 FR-016). The answer is the envelope the chain sends back to
    the caller and the job's id. A job that doesn't end within ``patience_seconds`` fails the test."""
    ended: list[str] = []

    def body(call: CallState) -> Envelope:
        finaliser = call.job_finaliser()
        outcome = start_job_with_its_finaliser(
            service,
            replace(start, tool=SYNTHETIC_START, finaliser=finaliser if wrap is None else wrap(finaliser)),
        )
        assert isinstance(outcome, Started), outcome
        job_id = outcome.handle.job_id
        answers: list[object] = []

        def delivered() -> bool:
            answers.append(job_result(service, job_id))
            return isinstance(answers[-1], Delivered)

        wait_until(delivered, patience_seconds, what=f"the job {job_id} to end (last answer: {answers[-1:]})")
        result = answers[-1]
        assert isinstance(result, Delivered)
        ended.append(job_id)
        return Envelope.model_validate(result.payload.result)

    descriptor = tool_descriptor(SYNTHETIC_START).model_copy(
        update={"execution_mode": ExecutionMode.sync_or_job, "idempotency_key": IDEMPOTENCY_KEY_FIELD}
    )
    chain = Chain(
        {SYNTHETIC_START: BoundTool(descriptor, body)}, schemas={SYNTHETIC_START: _synthetic_schemas(None)}
    )
    context = CallContext(
        project_root=service.project_root,
        session_id="session",
        call_id=f"call-{next(_CALLS)}",
        benchhand_version="0.0.0",
        surface=Surface.mcp,
    )
    answered = chain.call(SYNTHETIC_START, json.dumps(start.arguments).encode(), context)
    assert ended, "the call's body didn't see its job end"
    return answered, ended[0]


def start_kind_job(service: JobService, kinds: JobKinds, request: JobStartInput) -> StartOutcome:
    """``start_kind_job`` for the ``jobs.start`` call ``request``, under the published contracts, whose job takes
    the chain's finaliser."""
    arguments = request.model_dump(mode="json", exclude_none=True)
    return _called(
        service,
        arguments,
        lambda finaliser: start_kind_job_with_its_finaliser(service, kinds, request, finaliser),
        None,
        (JOBS_START, published_schemas()),
    )


def _called(
    service: JobService,
    arguments: Mapping[str, JsonValue],
    run: Callable[[ResultFinaliser], StartOutcome],
    wrap: Callable[[ResultFinaliser], ResultFinaliser] | None,
    tool: tuple[str, ToolSchemas],
) -> StartOutcome:
    name, schemas = tool
    seen: list[StartOutcome] = []
    raised: list[Exception] = []

    def body(call: CallState) -> Envelope:
        finaliser = call.job_finaliser()
        try:
            seen.append(run(finaliser if wrap is None else wrap(finaliser)))
        except Exception as error:  # the chain would turn it into an error envelope, so keep it for the test
            raised.append(error)
            raise
        return _envelope_of(seen[0])

    descriptor = tool_descriptor(name).model_copy(
        update={"execution_mode": ExecutionMode.sync_or_job, "idempotency_key": IDEMPOTENCY_KEY_FIELD}
    )
    chain = Chain({name: BoundTool(descriptor, body)}, schemas={name: schemas})
    context = CallContext(
        project_root=service.project_root,
        session_id="session",
        call_id=f"call-{next(_CALLS)}",
        benchhand_version="0.0.0",
        surface=Surface.mcp,
    )
    chain.call(name, json.dumps(arguments).encode(), context)
    if raised:
        raise raised[0]
    assert seen, "the call didn't reach the body of the starting tool"
    return seen[0]


def _envelope_of(outcome: StartOutcome) -> Envelope:
    if isinstance(outcome, Refused):
        return build(
            ResultParts(
                status=outcome.status, findings=[outcome.finding], next_actions=list(outcome.next_actions)
            )
        )
    if isinstance(outcome, Replayed) and outcome.status is JobStatus.succeeded:
        return build(ResultParts(status=EnvelopeStatus.ok, payload={"jobId": outcome.handle.job_id}))
    return build(ResultParts(status=EnvelopeStatus.pending, job=outcome.handle))


def audit_entries(service: JobService) -> list[dict[str, object]]:
    """Every audit entry of the service's project, each checked against its contract."""
    folder = service.project_root / AUDIT_PATH
    return entries_in(folder) if folder.exists() else []


@dataclass(frozen=True)
class CallAudit:
    """The audit entries of the call that started a job: the pending entry its start wrote, and the entries that
    finalising the job wrote after it."""

    pending: dict[str, object]
    completions: list[dict[str, object]]


def call_audit(service: JobService, job_id: str) -> CallAudit:
    """The audit entries of the call whose pending entry has the job id ``job_id``, matched by that call's id, so
    that an entry of the call with another job id is counted, not skipped. Exactly one entry of the call is
    pending."""
    entries = audit_entries(service)
    pending = EnvelopeStatus.pending.value
    [started] = [entry for entry in entries if entry.get("job_id") == job_id and entry["status"] == pending]
    of_call = [entry for entry in entries if entry["call_id"] == started["call_id"]]
    assert [entry for entry in of_call if entry["status"] == pending] == [started]
    return CallAudit(started, [entry for entry in of_call if entry["status"] != pending])


def completion_entry(service: JobService, job_id: str) -> dict[str, object]:
    """The one completion entry of the call that started the job ``job_id``, whose job id is the job's."""
    [completion] = call_audit(service, job_id).completions
    assert completion["job_id"] == job_id
    return completion
