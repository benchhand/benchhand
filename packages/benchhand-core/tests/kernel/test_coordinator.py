# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""A build's job kinds (spec 016, FR-060, FR-061; research R16, R18), against spec 004's real job service and
spec 011's real chain.

``model/build``, ``kernel/build_parts`` and ``kernel/build_assemble`` are own-tool kinds, so ``jobs.start`` refuses
each and journals nothing. ``kernel.jobs.child_start`` checks a child's stage, parent and provider before anything
is journaled, and the journal holds each start's arguments as its caller gave them. A child's recovery action is its
parent's ``model.build`` call, read from the parent's row, and after a restart each interrupted job of a build
offers that call. The two private descriptors
are in the internal registry, which no surface's view or dispatch reaches. The parent's work here is an in-process
stand-in that runs until the test ends it: the build coordinator that is the real work is spec 016's next task."""

from __future__ import annotations

import copy
import json
import os
import signal
import subprocess
import sys
import textwrap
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

BUILD_JOBS = "https://benchhand.dev/contracts/kernel/build-jobs.schema.json"
BUILD_CALL: dict[str, Any] = {
    "version": "0.1.0",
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

    def accept_cancel(self) -> bool:
        return not self.exited()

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
                tool="release.compose",
                arguments={},
                spec=WorkSpec(kind="release/compose", launcher=launcher_of(HeldWork())),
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
            child_start(
                service, arguments, work, parent_job_id=arguments["parent_job_id"], finaliser=EMPTY_RESULT
            )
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
                parent_job_id=parent,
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


def test_two_builds_on_one_service_with_crossed_parent_ids_are_refused(
    service: JobService, project: Path
) -> None:
    first_work, second_work = HeldWork(), HeldWork()
    first = start_parent(service, first_work)
    second_call = {**BUILD_CALL, "parts": ["LMP-0005"], "idempotency_key": "build:2026-12-18:02"}
    second = running(
        service,
        service.start(parent_start(second_call, launcher_of(second_work), finaliser=EMPTY_RESULT)).job_id,
    )
    journaled = set(rows(project))

    for coordinator, named in ((first, second), (second, first)):
        with pytest.raises(BuildJobMismatch, match=f"name the parent {named}") as refused:
            child_start(
                service,
                child_arguments("PartsJobInput", named),
                child_work(PARTS_KIND),
                parent_job_id=coordinator,
                finaliser=EMPTY_RESULT,
            )
        assert refused.value.code == "kernel.build_job_mismatch"
    assert set(rows(project)) == journaled

    child = service.start(
        child_start(
            service,
            child_arguments("PartsJobInput", second),
            child_work(PARTS_KIND),
            parent_job_id=second,
            finaliser=EMPTY_RESULT,
        )
    ).job_id
    assert rows(project)[child]["recoveryAction"] == {"tool": "model.build", "arguments": second_call}
    first_work.finish()
    second_work.finish()


# A job service in a child process that starts a parent build and one child of each kind under it, prints the
# three job ids on a line each, then sleeps until it is killed. argv: the project root, the model.build call, and
# the parts and assemble child inputs, each as JSON with the parent's id left for the script to fill in.
BUILD_SERVICE_CHILD = textwrap.dedent("""
    import json, os, sys, time
    from benchhand_contracts.models.jobs.job_schema import JobStatus, ProcessIdentity
    from benchhand_core.jobs import JobService, WorkSpec
    from benchhand_core.kernel.jobs import ASSEMBLE_KIND, PARTS_KIND, child_start, parent_start
    class Held:
        identity = ProcessIdentity(pid=os.getpid(), identity="an in-process build stand-in")
        def exited(self): return False
        def accept_cancel(self): return True
        def terminate(self, grace_seconds): return 1
    class Held123d(Held):
        provider_id = "kernel-build123d"
    class Empty:
        def finalise(self, finished): return b"{}"
    service = JobService(sys.argv[1])
    parent = service.start(parent_start(json.loads(sys.argv[2]), lambda launch: Held(), finaliser=Empty())).job_id
    while service.status(parent).status is not JobStatus.running:
        time.sleep(0.05)
    print(parent, flush=True)
    for kind, arguments in ((PARTS_KIND, sys.argv[3]), (ASSEMBLE_KIND, sys.argv[4])):
        work = WorkSpec(kind=kind, launcher=lambda launch: Held123d(), provider_id="kernel-build123d")
        start = child_start(
            service, {**json.loads(arguments), "parent_job_id": parent}, work, parent_job_id=parent,
            finaliser=Empty(),
        )
        print(service.start(start).job_id, flush=True)
    time.sleep(600)
""")


def test_after_a_restart_an_interrupted_child_offers_its_parents_model_build_call(project: Path) -> None:
    """FR-061: after the server that ran a build is killed, the next one answers the parent and each child
    ``interrupted``, and the next action of each is the parent's ``model.build`` call with its original arguments,
    never a child's private tool."""
    process = subprocess.Popen(
        [
            sys.executable,
            "-c",
            BUILD_SERVICE_CHILD,
            str(project),
            json.dumps(BUILD_CALL),
            json.dumps(child_arguments("PartsJobInput", "")),
            json.dumps(child_arguments("AssembleJobInput", "")),
        ],
        stdout=subprocess.PIPE,
        text=True,
    )
    assert process.stdout is not None
    try:
        parent, parts, assemble = (process.stdout.readline().strip() for _ in range(3))
    finally:
        process.send_signal(signal.SIGKILL)
        process.wait(timeout=60)
        process.stdout.close()
    assert parent and parts and assemble, "the build service did not report its three jobs"

    with JobService(project, grace_seconds=0.5) as service:
        answers = {job_id: service.status_answer(job_id) for job_id in (parent, parts, assemble)}
        reruns = {job_id: service.rerun_call(job_id) for job_id in (parent, parts, assemble)}

    build = ("model.build", BUILD_CALL)
    assert {job_id: handle.status for job_id, (handle, _) in answers.items()} == dict.fromkeys(
        (parent, parts, assemble), JobStatus.interrupted
    )
    assert {
        job_id: (rerun.tool, rerun.arguments) for job_id, (_, rerun) in answers.items() if rerun
    } == dict.fromkeys((parent, parts, assemble), build)
    assert {job_id: (rerun.tool, rerun.arguments) for job_id, rerun in reruns.items()} == dict.fromkeys(
        (parent, parts, assemble), build
    )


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
