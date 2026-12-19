# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""A build's job kinds (spec 016, FR-060, FR-061; research R16, R18), against spec 004's real job service and
spec 011's real chain.

``model/build``, ``kernel/build_parts`` and ``kernel/build_assemble`` are own-tool kinds, so ``jobs.start`` refuses
each and journals nothing. ``kernel.jobs.child_start`` checks a child's stage, parent and provider before anything
is journaled, and the journal holds each start's arguments as its caller gave them. The two private descriptors
are in the internal registry, which no surface's view or dispatch reaches. The parent's work here is an in-process
stand-in that runs until the test ends it: the build coordinator that is the real work is spec 016's next task."""

from __future__ import annotations

import copy
import json
import os
from collections.abc import Iterator
from contextlib import ExitStack
from importlib.resources import files
from pathlib import Path
from typing import Any

import pytest
from benchhand_contracts import schema_at
from benchhand_contracts.models.envelope.envelope_schema import EnvelopeStatus
from benchhand_contracts.models.jobs.job_schema import JobStatus, ProcessIdentity
from benchhand_contracts.models.jobs.tools_schema import JobStartInput
from benchhand_core.jobs import (
    JobKinds,
    JobService,
    JobStart,
    ProviderNotApproved,
    Refused,
    WorkLaunch,
    WorkSpec,
    start_kind_job,
)
from benchhand_core.kernel.jobs import (
    ASSEMBLE_KIND,
    PARENT_KIND,
    PARTS_KIND,
    BuildJobMismatch,
    child_start,
    parent_start,
)
from benchhand_core.middleware import CallContext, Surface
from benchhand_core.middleware import findings as codes
from job_support import EMPTY_RESULT, rows, wait_until
from middleware.test_build import SHIPPED_FLAGS, Inputs, build_chain

BUILD_JOBS = "https://benchhand.github.io/benchhand/contracts/kernel/build-jobs.schema.json"
BUILD_CALL: dict[str, Any] = {
    "parts": ["LMP-0003", "LMP-0004"],
    "kernel": "build123d",
    "idempotency_key": "build:2026-12-18:01",
}
"""The arguments of a model.build call, as the agent sent them."""
INTERNAL_TOOLS = ("kernel.build_parts", "kernel.build_assemble")


class HeldWork:
    """In-process work that runs until ``finish`` ends it, for one provider or none."""

    def __init__(self, provider_id: str | None = None) -> None:
        self.identity = ProcessIdentity(pid=os.getpid(), identity="an in-process build stand-in")
        self.provider_id = provider_id
        self.status: int | None = None

    def finish(self) -> None:
        self.status = 0

    def exited(self) -> bool:
        return self.status is not None

    def settled(self) -> bool:
        return self.exited()

    def terminate(self, grace_seconds: float) -> int:
        del grace_seconds
        if self.status is None:
            self.status = 1
        return self.status


@pytest.fixture
def services(project: Path) -> Iterator[ExitStack]:
    with ExitStack() as stack:
        yield stack


@pytest.fixture
def service(project: Path, services: ExitStack) -> JobService:
    return services.enter_context(JobService(project, grace_seconds=0.5))


def launcher_of(work: HeldWork) -> Any:
    def launch(launch: WorkLaunch) -> HeldWork:
        del launch
        return work

    return launch


def running(service: JobService, job_id: str) -> str:
    assert wait_until(lambda: service.status(job_id).status is JobStatus.running, 60.0)
    return job_id


def start_parent(service: JobService, work: HeldWork, key: str = "build:2026-12-18:01") -> str:
    """The id of a running parent build of ``service`` for ``BUILD_CALL`` under the idempotency key ``key``, whose
    work is ``work``."""
    start = parent_start({**BUILD_CALL, "idempotency_key": key}, launcher_of(work), finaliser=EMPTY_RESULT)
    return running(service, service.start(start).job_id)


def child_arguments(name: str, parent_job_id: str) -> dict[str, Any]:
    """The contract's example child input ``name``, under ``parent_job_id``."""
    example = copy.deepcopy(schema_at(BUILD_JOBS)["$defs"][name]["examples"][0])
    return {**example, "parent_job_id": parent_job_id}


def child_work(kind: str, provider_id: str | None = "kernel-build123d") -> WorkSpec:
    return WorkSpec(kind=kind, launcher=launcher_of(HeldWork(provider_id)), provider_id=provider_id)


def context(project: Path, surface: Surface) -> CallContext:
    return CallContext(
        project_root=project, session_id="s", call_id="c1", benchhand_version="0.3.0", surface=surface
    )


@pytest.mark.parametrize("kind", [PARENT_KIND, PARTS_KIND, ASSEMBLE_KIND])
def test_jobs_start_refuses_every_build_kind_as_an_own_tool_kind(
    service: JobService, project: Path, kind: str
) -> None:
    arguments = child_arguments("PartsJobInput", "build-01JDQ4") if kind != PARENT_KIND else dict(BUILD_CALL)
    request = JobStartInput(kind=kind, arguments=arguments)

    outcome = start_kind_job(service, JobKinds(), request, EMPTY_RESULT)

    assert isinstance(outcome, Refused)
    assert outcome.code == "jobs.kind_requires_own_tool"
    assert [(action.tool, action.arguments) for action in outcome.next_actions] == [
        (kind.replace("/", "."), arguments)
    ]
    assert rows(project) == {}
    assert service.list_jobs() == []


def test_a_child_start_with_a_wrong_parent_stage_or_provider_is_refused_before_journaling(
    service: JobService, project: Path, services: ExitStack
) -> None:
    parent_work = HeldWork()
    parent = start_parent(service, parent_work)
    other = services.enter_context(JobService(project, grace_seconds=0.5))
    elsewhere = start_parent(other, HeldWork(), "build:elsewhere")
    seal = running(
        service,
        service.start(
            JobStart(
                tool="version.seal",
                arguments={},
                spec=WorkSpec(kind="version/seal", launcher=launcher_of(HeldWork())),
                finaliser=EMPTY_RESULT,
            )
        ).job_id,
    )
    finished = start_parent(service, done := HeldWork(), "build:finished")
    done.finish()
    assert wait_until(
        lambda: service.status(finished).status not in (JobStatus.queued, JobStatus.running), 60.0
    )
    journaled = set(rows(project))

    def refusal(kind: str, arguments: dict[str, Any], work: WorkSpec) -> Exception:
        assert work.kind == kind
        with pytest.raises((BuildJobMismatch, ProviderNotApproved)) as refused:
            child_start(service, arguments, work, parent_arguments=BUILD_CALL, finaliser=EMPTY_RESULT)
        return refused.value

    cases = {
        "a parts input on the assemble kind": refusal(
            ASSEMBLE_KIND, child_arguments("PartsJobInput", parent), child_work(ASSEMBLE_KIND)
        ),
        "an assemble input on the parts kind": refusal(
            PARTS_KIND, child_arguments("AssembleJobInput", parent), child_work(PARTS_KIND)
        ),
        "the parent kind as a child": refusal(
            PARENT_KIND, child_arguments("PartsJobInput", parent), child_work(PARENT_KIND)
        ),
        "a parent of another server": refusal(
            PARTS_KIND, child_arguments("PartsJobInput", elsewhere), child_work(PARTS_KIND)
        ),
        "a parent that isn't a build": refusal(
            PARTS_KIND, child_arguments("PartsJobInput", seal), child_work(PARTS_KIND)
        ),
        "a parent that isn't running": refusal(
            PARTS_KIND, child_arguments("PartsJobInput", finished), child_work(PARTS_KIND)
        ),
        "no such parent": refusal(
            PARTS_KIND, child_arguments("PartsJobInput", "nosuchjob001"), child_work(PARTS_KIND)
        ),
        "work for another kernel provider than the arguments name": refusal(
            PARTS_KIND, child_arguments("PartsJobInput", parent), child_work(PARTS_KIND, "kernel-cadquery")
        ),
        "work for a provider that isn't a kernel provider": refusal(
            PARTS_KIND, child_arguments("PartsJobInput", parent), child_work(PARTS_KIND, "solver-calculix")
        ),
        "work for no provider": refusal(
            PARTS_KIND, child_arguments("PartsJobInput", parent), child_work(PARTS_KIND, None)
        ),
    }

    assert {case: getattr(error, "code", None) for case, error in cases.items()} == {
        "a parts input on the assemble kind": "kernel.build_job_mismatch",
        "an assemble input on the parts kind": "kernel.build_job_mismatch",
        "the parent kind as a child": "kernel.build_job_mismatch",
        "a parent of another server": "kernel.build_job_mismatch",
        "a parent that isn't a build": "kernel.build_job_mismatch",
        "a parent that isn't running": "kernel.build_job_mismatch",
        "no such parent": "kernel.build_job_mismatch",
        "work for another kernel provider than the arguments name": "kernel.build_job_mismatch",
        "work for a provider that isn't a kernel provider": "jobs.provider_not_approved",
        "work for no provider": "jobs.provider_not_approved",
    }
    assert set(rows(project)) == journaled
    assert service.status(parent).status is JobStatus.running
    parent_work.finish()


def test_the_parents_journaled_arguments_equal_the_model_build_call(
    service: JobService, project: Path
) -> None:
    parent_work = HeldWork()
    parent = start_parent(service, parent_work)
    parts = child_arguments("PartsJobInput", parent)
    assemble = child_arguments("AssembleJobInput", parent)
    children = {
        kind: service.start(
            child_start(
                service,
                arguments,
                child_work(kind),
                parent_arguments=BUILD_CALL,
                finaliser=EMPTY_RESULT,
            )
        ).job_id
        for kind, arguments in ((PARTS_KIND, parts), (ASSEMBLE_KIND, assemble))
    }

    journal = rows(project)

    assert (journal[parent]["tool"], journal[parent]["kind"]) == ("model.build", "model/build")
    assert journal[parent]["arguments"] == BUILD_CALL
    assert journal[parent]["idempotencyKey"] == "build:2026-12-18:01"
    assert journal[parent]["recoveryAction"] is None
    for kind, arguments in ((PARTS_KIND, parts), (ASSEMBLE_KIND, assemble)):
        row = journal[children[kind]]
        assert (row["tool"], row["kind"]) == (kind.replace("/", "."), kind)
        assert row["arguments"] == arguments
        assert row["recoveryAction"] == {"tool": "model.build", "arguments": BUILD_CALL}
    parent_work.finish()


def test_a_model_build_call_its_input_refuses_starts_no_parent() -> None:
    with pytest.raises(ValueError, match="idempotency_key"):
        parent_start({"idempotency_key": "not a key"}, launcher_of(HeldWork()), finaliser=EMPTY_RESULT)


@pytest.mark.parametrize("surface", [Surface.mcp, Surface.debug, Surface.cli])
def test_the_internal_descriptors_are_listed_and_dispatched_on_no_surface(
    surface: Surface, tmp_path: Path
) -> None:
    internal = json.loads((files("benchhand_contracts") / "internal_tools" / "registry.json").read_bytes())
    assert sorted(entry["descriptor"]["name"] for entry in internal["tools"]) == sorted(INTERNAL_TOOLS)
    registry, chain = build_chain(Inputs(), defined_flags=SHIPPED_FLAGS, enabled_flags=SHIPPED_FLAGS)
    view = registry.view(surface)
    assert "model.build" in view  # kernel-tools is on, so a missing child descriptor isn't the flag's doing

    assert [tool for tool in INTERNAL_TOOLS if tool in view] == []
    for tool, example in zip(INTERNAL_TOOLS, ("PartsJobInput", "AssembleJobInput"), strict=True):
        arguments = child_arguments(example, "build-01JDQ4")
        result = chain.call(tool, json.dumps(arguments).encode(), context(tmp_path, surface))
        assert result.status is EnvelopeStatus.error
        assert result.payload is None
        assert [finding.code for finding in result.findings] == [codes.DISPATCH_UNKNOWN_TOOL]
