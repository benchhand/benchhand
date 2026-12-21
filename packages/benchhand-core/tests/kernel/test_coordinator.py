# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""A build's job kinds and its coordinator (spec 016, FR-016, FR-057, FR-058, FR-060 to FR-062, FR-064, FR-067,
FR-071; research R16, R18), against spec 004's real job service, spec 011's real chain and spec 010's real host.

``model/build``, ``kernel/build_parts`` and ``kernel/build_assemble`` are own-tool kinds, so ``jobs.start`` refuses
each and journals nothing. ``kernel.jobs.child_start`` checks a child's stage, parent and provider before anything
is journaled, and the journal holds each start's arguments as its caller gave them. A child's recovery action is its
parent's ``model.build`` call, read from the parent's row, and after a restart each interrupted job of a build
offers that call. The two private descriptors
are in the internal registry, which no surface's view or dispatch reaches. The first tests run the parent's work as
an in-process stand-in that runs until the test ends it; the rest run the build coordinator against two fake
kernel providers (``build_bench``)."""

from __future__ import annotations

import copy
import errno
import json
import os
import signal
import subprocess
import sys
import textwrap
import threading
import time
from collections import Counter
from collections.abc import Callable, Iterator, Mapping
from contextlib import ExitStack
from dataclasses import replace
from importlib.resources import files
from pathlib import Path
from typing import Any

import benchhand_core.kernel.coordinator as coordinator_module
import benchhand_core.providers.deadlines as deadlines_module
import pytest
from benchhand_contracts import schema_at, violations
from benchhand_contracts.models.envelope.envelope_schema import EnvelopeStatus
from benchhand_contracts.models.jobs.job_schema import JobStatus, ProcessIdentity
from benchhand_contracts.models.jobs.tools_schema import JobStartInput
from benchhand_contracts.models.kernel.build_jobs_schema import BuildJobResult
from benchhand_contracts.models.provider.protocol_schema import KernelPartRequest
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
from benchhand_core.jobs.journal import JobJournal, StartUndetermined
from benchhand_core.kernel import build, header, keys
from benchhand_core.kernel.build import Plan
from benchhand_core.kernel.coordinator import (
    BuildOrder,
    PartOrder,
    Pending,
    Preflight,
    Waited,
    estimate_seconds,
)
from benchhand_core.kernel.jobs import (
    ASSEMBLE_KIND,
    PARENT_KIND,
    PARTS_KIND,
    BuildJobMismatch,
    child_start,
    parent_start,
)
from benchhand_core.kernel.staging import BuiltPart
from benchhand_core.middleware import CallContext, Surface
from benchhand_core.middleware import findings as codes
from benchhand_core.storage.hashing import snapshot
from benchhand_core.storage.layout import ProjectLayout
from benchhand_core.storage.seal import SealOutcome, SealRefused, seal
from benchhand_core.storage.staging import BuildWriter
from job_support import EMPTY_RESULT, rows, wait_until
from jsonschema import Draft202012Validator
from middleware.test_build import SHIPPED_FLAGS, Inputs, build_chain
from record_support import convert

from kernel.build_bench import BUILD_CALL as BENCH_CALL
from kernel.build_bench import (
    INPUTS,
    RAW_OUTPUT,
    RECORD,
    Bench,
    artifact,
    order,
    part,
    part_key,
    preflight,
    sha,
    stored_part,
    with_snapshot,
)
from kernel.build_bench import context as context_of
from kernel.test_build import HEADER as LAMP_ARM_HEADER
from kernel.test_build import LAMP_ARM_HW, LockEnvironments
from kernel.test_build import MADE as LAMP_ARM_MADE

BUILD_JOBS = "https://benchhand.github.io/benchhand/contracts/kernel/build-jobs.schema.json"
BUILD_PAYLOAD = "https://benchhand.github.io/benchhand/contracts/model/build.schema.json#/$defs/BuildPayload"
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
        def settled(self): return False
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


# ---- the build coordinator (FR-016, FR-057, FR-058, FR-062, FR-064, FR-067, FR-071; research R16) --------------

HOLD = {"hold": "go"}
"""A fake provider's config that holds each request until ``Bench.release``."""
MODEL_ERROR = {
    "code": "kernel.model_failed",
    "message": "ValueError: fillet radius 4.0 is larger than the edge allows",
    "file": "design/parts/LMP-0001/model.py",
    "line": 42,
}
TESTS = Path(__file__).resolve().parent.parent


@pytest.fixture
def benches(project: Path, tmp_path: Path) -> Iterator[Any]:
    """Makes a ``Bench`` over a job service of its own, released and closed at the end."""
    made: list[Bench] = []
    with ExitStack() as stack:

        def make(*, max_running_jobs: int = 8, bound: int = 16, **configs: dict[str, Any]) -> Bench:
            service = stack.enter_context(
                JobService(project, grace_seconds=0.5, max_running_jobs=max_running_jobs)
            )
            bench = Bench(project, tmp_path / f"bench-{len(made)}", service=service, bound=bound, **configs)
            made.append(bench)
            return bench

        yield make
        for bench in made:
            bench.release()
        for bench in made:
            bench.close()


def staged_files(bench: Bench, job_id: str) -> list[str]:
    folder = bench.staging(job_id)
    return sorted(str(path.relative_to(folder)) for path in folder.rglob("*") if path.is_file())


def by_provider(bench: Bench) -> dict[str, list[tuple[str, list[str]]]]:
    return {name: [(e["stage"], e["names"]) for e in fake.requests()] for name, fake in bench.fakes.items()}


def status_of(bench: Bench, job_id: str) -> JobStatus:
    return bench.service.status(job_id).status


def child_of(bench: Bench, provider: str) -> str:
    """The id of the parts child the build started for ``provider``."""
    assert wait_until(
        lambda: any(
            rows(bench.project)[c.job_id]["arguments"]["provider"] == provider for c in bench.children()
        ),
        60.0,
    )
    return next(
        c.job_id
        for c in bench.children()
        if rows(bench.project)[c.job_id]["arguments"]["provider"] == provider
    )


def test_a_two_kernel_build_returns_one_handle_and_runs_one_request_per_provider_connection(
    benches: Any,
) -> None:
    bench = benches()

    answer = bench.start()

    assert isinstance(answer, Waited)
    job_id = answer.handle.job_id
    assert answer.handle.status is JobStatus.succeeded
    assert json.loads(answer.result) == {
        "job_id": job_id,
        "parts": [{"pn": "LMP-0001", "state": "built"}, {"pn": "LMP-0002", "state": "built"}],
        "assembly": "built",
    }
    assert [handle.job_id for handle in bench.service.list_jobs() if handle.kind == "model/build"] == [job_id]
    assert by_provider(bench) == {
        "kernel-cadquery": [("parts", ["LMP-0001"])],
        "kernel-build123d": [("parts", ["LMP-0002"]), ("assemble", ["lamp"])],
    }
    assert sorted(Counter(entry["pid"] for entry in bench.requests()).values()) == [1, 1, 1]
    assert staged_files(bench, job_id) == [
        "build.json",
        "build/models/lamp/product.glb",
        "build/models/lamp/product.step",
        "build/models/lamp/scene.glb",
        "build/models/lamp/scene.step",
        "build/parts/LMP-0001.build.json",
        "build/parts/LMP-0001.glb",
        "build/parts/LMP-0001.step",
        "build/parts/LMP-0002.build.json",
        "build/parts/LMP-0002.glb",
        "build/parts/LMP-0002.step",
    ]


def test_the_parent_progress_sums_the_parts_of_every_child_and_never_decreases(benches: Any) -> None:
    bench = benches(cadquery={**HOLD, "progress": [0.5]}, build123d=HOLD)
    built = order(
        bench.project,
        ("LMP-0001", "kernel-cadquery"),
        ("LMP-0003", "kernel-cadquery"),
        ("LMP-0002", "kernel-build123d"),
    )
    answers = bench.start_in_thread(built, {**BENCH_CALL, "parts": ["LMP-0001", "LMP-0003", "LMP-0002"]})
    parent = bench.parent()
    seen: list[float] = []

    def fraction() -> float | None:
        value = bench.service.status(parent).progress.fraction
        if value is not None and (not seen or seen[-1] != value):
            seen.append(value)
        return value

    # two cadquery parts half done and one build123d part not begun, of three parts and the assembly
    assert wait_until(lambda: fraction() == 0.25, 60.0)
    bench.release()
    assert wait_until(lambda: answers, 60.0)
    fraction()

    assert answers[0].handle.status is JobStatus.succeeded
    assert seen == sorted(seen)
    assert (seen[0], seen[-1]) == (0.25, 1.0)


def test_cancelling_the_parent_cancels_every_active_child_and_stages_nothing(benches: Any) -> None:
    bench = benches(cadquery=HOLD, build123d=HOLD)
    answers = bench.start_in_thread()
    assert bench.held(2)
    parent = bench.parent()
    assert {status_of(bench, child.job_id) for child in bench.children()} == {JobStatus.running}

    bench.service.cancel(parent)

    assert status_of(bench, parent) is JobStatus.cancelled
    assert [status_of(bench, child.job_id) for child in bench.children()] == [JobStatus.cancelled] * 2
    assert not bench.staging(parent).exists()
    assert wait_until(lambda: answers, 60.0)
    output = bench.output(parent)
    assert [finding["code"] for finding in output["findings"]] == ["kernel.build_cancelled"]
    assert output["payload"]["parts"] == [
        {"pn": "LMP-0001", "state": "cancelled"},
        {"pn": "LMP-0002", "state": "cancelled"},
    ]


def failing_build(benches: Any) -> tuple[Bench, str]:
    """A build whose cadquery part fails while the build123d child is still held: the parent's id."""
    bench = benches(cadquery={"fail": {"LMP-0001": MODEL_ERROR}}, build123d=HOLD)
    answers = bench.start_in_thread()
    assert wait_until(lambda: answers, 60.0), "the failed build never ended"
    return bench, answers[0].handle.job_id


def test_a_failing_child_cancels_the_other_and_stages_nothing(benches: Any) -> None:
    bench, parent = failing_build(benches)

    assert status_of(bench, parent) is JobStatus.failed
    assert status_of(bench, child_of(bench, "kernel-build123d")) is JobStatus.cancelled
    assert not bench.staging(parent).exists()
    assert bench.output(parent)["payload"] == {
        "job_id": parent,
        "parts": [
            {"pn": "LMP-0001", "state": "failed", "error": MODEL_ERROR},
            {"pn": "LMP-0002", "state": "cancelled"},
        ],
        "assembly": "not_run",
    }


def test_a_model_failure_ends_the_parent_failed_with_the_part_file_and_line_first(benches: Any) -> None:
    bench, parent = failing_build(benches)

    first = bench.output(parent)["findings"][0]

    assert first == {
        "code": "kernel.model_failed",
        "severity": "error",
        "path": "design/parts/LMP-0001/model.py",
        "line": 42,
        "subject": "LMP-0001",
        "message": "LMP-0001: ValueError: fillet radius 4.0 is larger than the edge allows",
    }


def test_a_failed_child_after_a_sibling_completed_keeps_the_siblings_rows_and_stages_nothing(
    benches: Any,
) -> None:
    bench = benches(cadquery={**HOLD, "fail": {"LMP-0001": MODEL_ERROR}})
    answers = bench.start_in_thread()
    assert wait_until(
        lambda: status_of(bench, child_of(bench, "kernel-build123d")) is JobStatus.succeeded, 60.0
    )

    bench.release("kernel-cadquery")

    assert wait_until(lambda: answers, 60.0)
    parent = answers[0].handle.job_id
    assert status_of(bench, parent) is JobStatus.failed
    assert bench.output(parent)["payload"]["parts"] == [
        {"pn": "LMP-0001", "state": "failed", "error": MODEL_ERROR},
        {"pn": "LMP-0002", "state": "built"},
    ]
    assert not bench.staging(parent).exists()


def test_staging_is_written_only_after_the_last_child_finishes(benches: Any) -> None:
    bench = benches(build123d=HOLD)
    answers = bench.start_in_thread()
    assert wait_until(
        lambda: status_of(bench, child_of(bench, "kernel-cadquery")) is JobStatus.succeeded, 60.0
    )
    parent = bench.parent()

    assert staged_files(bench, parent) == []
    bench.release()

    assert wait_until(lambda: answers, 60.0)
    assert answers[0].handle.status is JobStatus.succeeded
    assert "build/parts/LMP-0001.step" in staged_files(bench, parent)


def refused_build(benches: Any) -> tuple[Bench, Any, float]:
    bench = benches(max_running_jobs=2, cadquery=HOLD, build123d=HOLD)
    began = time.monotonic()
    answer = bench.start()
    return bench, answer, time.monotonic() - began


def test_a_child_refused_for_the_job_limit_fails_the_parent_at_once(
    benches: Any, project: Path, tmp_path: Path
) -> None:
    bench, answer, seconds = refused_build(benches)

    parent = answer.handle.job_id
    assert answer.handle.status is JobStatus.failed
    assert (
        seconds < deadlines_module.CANCEL_GRACE_SECONDS + 5.0
    )  # the cancel of the started child, no slot wait
    assert [child.status for child in bench.children()] == [JobStatus.cancelled]
    assert not bench.staging(parent).exists()

    roomy = benches(max_running_jobs=3)
    assert (
        roomy.start(call={**BENCH_CALL, "idempotency_key": "build:roomy"}).handle.status
        is JobStatus.succeeded
    )


def test_a_refused_slot_is_the_parents_first_finding(benches: Any) -> None:
    bench, answer, _ = refused_build(benches)

    output = bench.output(answer.handle.job_id)

    assert output["findings"][0]["code"] == "jobs.too_many_running"
    # build123d's child starts first, in provider order, and cadquery's is refused
    assert output["payload"]["parts"] == [
        {"pn": "LMP-0001", "state": "not_run"},
        {"pn": "LMP-0002", "state": "cancelled"},
    ]


@pytest.mark.parametrize(("case", "slots"), [("every part reused", 1), ("one kernel", 2), ("two kernels", 3)])
def test_a_build_holds_the_parent_and_one_slot_per_kernel_at_once(
    benches: Any, case: str, slots: int
) -> None:
    """T040: the slots of ``docs/contract/kernel.md``, as the least ``jobs.max_running_jobs`` that builds."""
    # the short bench holds each request, so a child never ends and frees its slot before the next one starts
    fits = benches(max_running_jobs=slots)
    short = benches(max_running_jobs=slots - 1, cadquery=HOLD, build123d=HOLD) if slots > 1 else None
    built = {
        "every part reused": BuildOrder(
            requested=("LMP-0001",), reused=(stored_part("LMP-0001"),), inputs=INPUTS
        ),
        "one kernel": order(fits.project, ("LMP-0001", "kernel-cadquery")),
        "two kernels": order(fits.project),
    }[case]

    checked = preflight(built.requested)  # the record makes exactly the parts this build-all call requests
    assert fits.start(built, {"idempotency_key": "build:fits"}, checked).handle.status is JobStatus.succeeded
    if short is not None:
        assert (
            short.start(built, {"idempotency_key": "build:short"}, checked).handle.status is JobStatus.failed
        )


def test_a_build_that_ends_inside_the_sync_window_returns_the_parent_jobs_finalised_result(
    benches: Any,
) -> None:
    bench = benches()

    answer = bench.start()

    job_id = answer.handle.job_id
    assert isinstance(answer, Waited)
    assert (
        answer.result
        == (bench.project / ".benchhand" / "logs" / "jobs" / f"{job_id}.result.json").read_bytes()
    )
    assert json.loads(answer.result) == bench.service.kept_result(job_id).result
    assert json.loads(answer.result)["job_id"] == job_id
    assert (bench.staging(job_id) / "build.json").is_file()


@pytest.mark.parametrize("coverage", [{}, {"coverage": "fail"}])
def test_a_child_result_that_fails_its_contract_fails_the_child_and_the_parent(
    benches: Any, coverage: dict[str, Any]
) -> None:
    """A reply that can't be projected onto ``BuildJobResult`` fails its child, whatever its coverage says."""
    bench = benches(cadquery={"bad_output": True, **coverage}, build123d=HOLD)

    answer = bench.start()

    parent = answer.handle.job_id
    child = child_of(bench, "kernel-cadquery")
    assert answer.handle.status is JobStatus.failed
    assert status_of(bench, child) is JobStatus.failed
    assert [f["code"] for f in bench.service.kept_result(child).result["findings"]] == [
        "chain.job.output_invalid"
    ]
    assert bench.output(parent)["findings"][0]["code"] == "chain.job.output_invalid"
    assert not bench.staging(parent).exists()


def assert_failed_and_unstaged(bench: Bench, answer: Any, code: str) -> dict[str, Any]:
    """The failed parent's output, once its first finding is ``code`` and it left no staging folder."""
    parent = answer.handle.job_id
    assert answer.handle.status is JobStatus.failed
    output = bench.output(parent)
    assert output["findings"][0]["code"] == code
    assert not bench.staging(parent).exists()  # no build.json, nothing a seal could select
    return output


def test_a_parts_reply_missing_a_requested_row_fails_the_parent_and_writes_no_build_json(
    benches: Any,
) -> None:
    """A two-part request with no assembly, answered with every artifact verified but one row, earns no credit."""
    bench = benches(cadquery={"omit_rows": ["LMP-0003"]})
    built = order(
        bench.project, ("LMP-0001", "kernel-cadquery"), ("LMP-0003", "kernel-cadquery"), trees=False
    )

    answer = bench.start(built, {**BENCH_CALL, "parts": ["LMP-0001", "LMP-0003"]})

    output = assert_failed_and_unstaged(bench, answer, "kernel.reply_mismatch")
    assert [(row["pn"], row["state"]) for row in output["payload"]["parts"]] == [
        ("LMP-0001", "failed"),
        ("LMP-0003", "failed"),
    ]
    assert_child_failed(bench, "kernel-cadquery", "kernel.reply_mismatch")


def assert_child_failed(bench: Bench, provider: str, code: str) -> dict[str, Any]:
    """The first finding of the failed child ``provider``'s result, once its code is ``code``."""
    child = child_of(bench, provider)
    assert status_of(bench, child) is JobStatus.failed
    first = bench.service.kept_result(child).result["findings"][0]
    assert first["code"] == code
    return first


def test_a_parts_reply_with_no_rows_fails_its_child_and_the_parent(benches: Any) -> None:
    """A reply with every artifact and ``parts: []`` doesn't answer its request, so its child fails too."""
    bench = benches(cadquery={"omit_rows": "*"})
    built = order(bench.project, ("LMP-0001", "kernel-cadquery"), trees=False)

    answer = bench.start(built, {**BENCH_CALL, "parts": ["LMP-0001"]})

    assert_failed_and_unstaged(bench, answer, "kernel.reply_mismatch")
    assert_child_failed(bench, "kernel-cadquery", "kernel.reply_mismatch")


def test_a_child_whose_part_fails_ends_failed_with_the_part_error_first(benches: Any) -> None:
    """A reply whose coverage is ``fail`` fails its child, and the child's result keeps the part's error."""
    bench = benches(cadquery={"fail": {"LMP-0001": MODEL_ERROR}})
    built = order(bench.project, ("LMP-0001", "kernel-cadquery"), trees=False)

    answer = bench.start(built, {**BENCH_CALL, "parts": ["LMP-0001"]})

    output = assert_failed_and_unstaged(bench, answer, "kernel.model_failed")
    assert output["payload"]["parts"] == [{"pn": "LMP-0001", "state": "failed", "error": MODEL_ERROR}]
    first = assert_child_failed(bench, "kernel-cadquery", "kernel.model_failed")
    assert (first["path"], first["line"], first["subject"]) == (
        "design/parts/LMP-0001/model.py",
        42,
        "LMP-0001",
    )


def test_a_large_row_mismatch_names_the_first_differing_row_and_the_counts() -> None:
    """A reordered reply of 3,000 parts gets a short diagnostic, so the failure report stays under its cap."""
    names = tuple(f"LMP-{n:04d}" for n in range(3000))
    output = {"stage": "parts", "parts": [{"pn": pn} for pn in reversed(names)]}

    message = coordinator_module._reply_mismatch("kernel/build_parts", names, output)

    assert message is not None
    assert len(message) < 300
    assert "3000 rows for a request of 3000" in message
    assert "row 1 answers LMP-2999 where the request asked for LMP-0000" in message


def _two_orders(root: Path) -> BuildOrder:
    """``LMP-0001`` in a ``PartOrder`` to each provider, requested once."""
    built = order(root, ("LMP-0001", "kernel-cadquery"), trees=False)
    return replace(built, parts=(*built.parts, part("LMP-0001", "kernel-build123d", root)))


def _reusing(
    keys: tuple[str | None, str | None] | None = None, kernel: str = "cadquery"
) -> Callable[[Path], BuildOrder]:
    """A build of ``LMP-0001`` that reuses its stored ``kernel`` build, whose stored and current keys are
    ``keys``."""
    stored = stored_part("LMP-0001", kernel, keys=keys)
    return lambda _root: BuildOrder(requested=("LMP-0001",), reused=(stored,), inputs=INPUTS)


def _one(root: Path) -> BuildOrder:
    return order(root, ("LMP-0001", "kernel-cadquery"), trees=False)


def _asking(root: Path, **fields: str) -> BuildOrder:
    """``_one`` with its request's ``fields`` replaced."""
    built = _one(root)
    asked = built.parts[0]
    return replace(built, parts=(replace(asked, request={**asked.request, **fields}),))


ONE = {**BENCH_CALL, "parts": ["LMP-0001"]}
ALL = {"idempotency_key": "build:all"}
REFUSED_ORDERS: dict[str, tuple[Callable[[Path], BuildOrder], dict[str, Any]]] = {
    "an empty order for a build-all call": (lambda _root: BuildOrder(requested=(), inputs=INPUTS), ALL),
    "a requested part twice": (lambda root: replace(_one(root), requested=("LMP-0001", "LMP-0001")), ALL),
    "a duplicate part across two orders": (_two_orders, ONE),
    "a part in an order and a reuse": (
        lambda root: replace(_one(root), reused=(stored_part("LMP-0001"),)),
        ONE,
    ),
    "a requested part left out of dispatch": (
        lambda root: replace(_one(root), requested=("LMP-0001", "LMP-0002")),
        {**BENCH_CALL, "parts": ["LMP-0001", "LMP-0002"]},
    ),
    "an order that drops a part the call names": (_one, {**BENCH_CALL, "parts": ["LMP-0001", "LMP-0002"]}),
    "a part built that isn't requested": (
        lambda root: replace(order(root, trees=False), requested=("LMP-0001",)),
        ONE,
    ),
    "a request for another part": (
        lambda root: replace(
            _one(root), parts=(replace(part("LMP-0002", "kernel-cadquery", root), pn="LMP-0001"),)
        ),
        ONE,
    ),
    "a part built with another kernel than the call's": (_one, {**ONE, "kernel": "build123d"}),
    "reuse with the wrong kernel": (_reusing(), {**ONE, "kernel": "build123d"}),
    "reuse of another kernel than its header's, with no kernel in the call": (
        _reusing(kernel="build123d"),
        ONE,
    ),
    "a part asking for its header's kernel, sent to another provider": (
        lambda root: replace(_one(root), parts=(replace(_one(root).parts[0], provider="kernel-build123d"),)),
        ONE,
    ),
    "a part asking for another kernel than its header's, at its header's provider": (
        lambda root: _asking(root, kernel="build123d"),
        ONE,
    ),
    "a part built from another model than its header's": (
        lambda root: _asking(root, model=str(root / "design" / "parts" / "LMP-0002" / "model.py")),
        ONE,
    ),
    "a part whose order names another model path than its header's": (
        lambda root: replace(_one(root), parts=(replace(_one(root).parts[0], path="design/other.py"),)),
        ONE,
    ),
    "unkeyed reuse": (_reusing((None, None)), ONE),
    "reuse whose key isn't the current one": (_reusing((part_key("LMP-0001"), sha(b"another key"))), ONE),
    "reuse with no current key": (_reusing((part_key("LMP-0001"), None)), ONE),
    "a build-all order that leaves out a made part": (_one, ALL),
    "a build-all order in another order than the record's": (
        lambda root: order(
            root, ("LMP-0003", "kernel-cadquery"), ("LMP-0001", "kernel-cadquery"), trees=False
        ),
        ALL,
    ),
    "a part the call names that the record doesn't make": (
        lambda root: order(root, ("LMP-0009", "kernel-cadquery"), trees=False),
        {**BENCH_CALL, "parts": ["LMP-0009"]},
    ),
    "an order of another snapshot than its preflight": (_one, ONE),
}
PREFLIGHTS: dict[str, Any] = {
    "a build-all order that leaves out a made part": preflight(("LMP-0001", "LMP-0002")),
    "a build-all order in another order than the record's": preflight(("LMP-0001", "LMP-0003")),
    "an order of another snapshot than its preflight": preflight(inputs={"assembly.yaml": sha(b"other")}),
}
"""The preflight of each case whose record isn't the bench's ``RECORD``."""


@pytest.mark.parametrize("case", list(REFUSED_ORDERS))
def test_an_order_that_breaks_the_rule_fails_before_any_child_and_writes_no_build_json(
    benches: Any, case: str
) -> None:
    """``order_refusal``: the order and its preflight are of one snapshot; the requested parts are the call's, each
    made by the record, or for a build-all call every made part of the preflight's plan, non-empty and each once; dispatch and reuse split them exactly; a reused record names the call's kernel and
    carries the current key. Otherwise nothing starts."""
    bench = benches()
    made, call = REFUSED_ORDERS[case]

    answer = bench.start(made(bench.project), call, PREFLIGHTS.get(case))

    output = assert_failed_and_unstaged(bench, answer, "kernel.build_failed")
    assert bench.children() == []
    assert bench.requests() == []
    assert {row["state"] for row in output["payload"]["parts"]} <= {"not_run"}


@pytest.mark.parametrize(
    "call",
    [{**BENCH_CALL, "parts": ["LMP-0001", "LMP-0002"]}, ALL],
    ids=["the call names both", "the record makes both"],
)
def test_a_refused_order_that_drops_a_requested_part_still_reports_it(
    benches: Any, call: dict[str, Any]
) -> None:
    """The failure report has a row for each part the call requests, not for each part the untrusted order keeps."""
    bench = benches()

    answer = bench.start(_one(bench.project), call, preflight(("LMP-0001", "LMP-0002")))

    output = assert_failed_and_unstaged(bench, answer, "kernel.build_failed")
    assert output["payload"]["parts"] == [
        {"pn": "LMP-0001", "state": "not_run"},
        {"pn": "LMP-0002", "state": "not_run"},
    ]


def test_a_build_all_order_that_omits_a_made_part_never_publishes_the_rest(benches: Any) -> None:
    """Review P0: a two-part record, the full input hashes and no assembly tree, and a build-all order that builds
    only the first part. The order can't name the parts it requests: the record's preflight does, so the build fails
    before any child starts, reports both parts and writes no build.json a seal could select."""
    bench = benches()

    answer = bench.start(_one(bench.project), ALL, preflight(("LMP-0001", "LMP-0002")))

    output = assert_failed_and_unstaged(bench, answer, "kernel.build_failed")
    assert bench.requests() == []
    assert [row["pn"] for row in output["payload"]["parts"]] == ["LMP-0001", "LMP-0002"]


def _expecting_two_solids(root: Path) -> BuildOrder:
    built = _one(root)
    asked = built.parts[0]
    return replace(built, parts=(replace(asked, request={**asked.request, "expectedSolids": 2}),))


@pytest.mark.parametrize(
    ("made", "config"),
    [(_expecting_two_solids, {}), (_one, {"kernel": "build123d"})],
    ids=["a record of 1 solid for a request of 2", "a record of another kernel than the request's"],
)
def test_a_passing_reply_whose_record_contradicts_its_request_earns_no_credit(
    benches: Any, made: Callable[[Path], BuildOrder], config: dict[str, Any]
) -> None:
    """FR-008, FR-025: a passing row with verified artifacts still fails its child when its record names another
    kernel than its request, or measures other solids than the request expects."""
    bench = benches(cadquery=config)

    answer = bench.start(made(bench.project), ONE)

    output = assert_failed_and_unstaged(bench, answer, "kernel.reply_mismatch")
    assert output["payload"]["parts"][0]["state"] == "failed"
    assert_child_failed(bench, "kernel-cadquery", "kernel.reply_mismatch")


@pytest.mark.parametrize("readback", [{"valid": False}, {"solids_match": False}])
def test_a_record_whose_readback_fails_blocks_publication(benches: Any, readback: dict[str, Any]) -> None:
    """FR-025: a passing row whose record reads its STEP back invalid, or with other solids, stages nothing."""
    bench = benches(cadquery={"readback": readback})
    built = order(bench.project, ("LMP-0001", "kernel-cadquery"), trees=False)

    answer = bench.start(built, {**BENCH_CALL, "parts": ["LMP-0001"]})

    assert_failed_and_unstaged(bench, answer, "kernel.record_refused")


def test_a_record_whose_agreement_is_unknown_still_stages(benches: Any) -> None:
    """FR-024: an abstaining agreement passes the part, so its build publishes."""
    bench = benches(cadquery={"readback": {"agreement": "unknown"}})
    built = order(bench.project, ("LMP-0001", "kernel-cadquery"), trees=False)

    answer = bench.start(built, {**BENCH_CALL, "parts": ["LMP-0001"]})

    assert answer.handle.status is JobStatus.succeeded
    assert (bench.staging(answer.handle.job_id) / "build.json").is_file()


def test_an_assembly_reply_whose_coverage_fails_fails_the_parent_and_writes_no_build_json(
    benches: Any,
) -> None:
    """An assembly reply with every expected artifact and ``coverage: fail`` assembles nothing."""
    bench = benches(build123d={"coverage": "fail"})

    answer = bench.start(
        order(bench.project, ("LMP-0001", "kernel-cadquery")), {**BENCH_CALL, "parts": ["LMP-0001"]}
    )

    output = assert_failed_and_unstaged(bench, answer, "kernel.reply_mismatch")
    assert by_provider(bench)["kernel-build123d"] == [("assemble", ["lamp"])]
    assert output["payload"]["assembly"] == "not_run"
    assembler = next(
        c.job_id for c in bench.children() if rows(bench.project)[c.job_id]["kind"] == "kernel/build_assemble"
    )
    assert status_of(bench, assembler) is JobStatus.failed
    assert bench.service.kept_result(assembler).result["findings"][0]["code"] == "kernel.reply_mismatch"


def test_a_child_start_confirmed_only_after_its_parent_failed_never_sends_its_request(
    benches: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A child start whose journal confirmation was inconclusive fails the parent; when a later reread confirms
    its row, the launch the service kept is refused before it sends anything."""
    bench = benches()
    confirm, reread = JobJournal.confirm_queued, JobJournal.reread
    confirmed: list[str] = []

    def first_only(journal: JobJournal, job_id: str, owner: ProcessIdentity) -> Any:
        if confirmed:  # the parent's start is confirmed, each child's is undetermined
            raise StartUndetermined
        confirmed.append(job_id)
        return confirm(journal, job_id, owner)

    def unreadable(journal: JobJournal, job_id: str) -> Any:
        if job_id not in confirmed:  # a child's row stays unconfirmed while the build runs
            raise StartUndetermined
        return reread(journal, job_id)

    with monkeypatch.context() as patch:
        patch.setattr(JobJournal, "confirm_queued", first_only)
        patch.setattr(JobJournal, "reread", unreadable)
        answer = bench.start()
        assert_failed_and_unstaged(bench, answer, "jobs.start_undetermined")

    bench.service.reap()  # the reread now confirms the child's row, and its kept launch runs

    assert [child.status for child in bench.children()] == [JobStatus.failed]
    assert bench.requests() == []


def test_a_disk_error_writing_a_child_result_fails_the_child_and_its_parent(
    benches: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    bench = benches()
    write = coordinator_module.write_atomic

    def full(path: Path, data: bytes, **kwargs: Any) -> None:
        if b'"artifacts"' in data:  # a child's projected result
            raise OSError(errno.ENOSPC, "No space left on device")
        write(path, data, **kwargs)

    monkeypatch.setattr(coordinator_module, "write_atomic", full)
    built = order(bench.project, ("LMP-0001", "kernel-cadquery"), trees=False)

    answer = bench.start(built, {**BENCH_CALL, "parts": ["LMP-0001"]})

    assert_failed_and_unstaged(bench, answer, "kernel.build_failed")
    assert [child.status for child in bench.children()] == [JobStatus.failed]
    assert bench.service.reap() == []


def test_a_report_write_that_fails_after_publication_leaves_the_build_succeeded(
    benches: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    """FR-071: publication settles success, so a report that can't be written doesn't reverse it."""
    bench = benches()
    write = coordinator_module.write_atomic

    def full(path: Path, data: bytes, **kwargs: Any) -> None:
        if b'"assembly"' in data and b'"findings"' not in data:  # the published build's report
            raise OSError(errno.ENOSPC, "No space left on device")
        write(path, data, **kwargs)

    monkeypatch.setattr(coordinator_module, "write_atomic", full)

    answer = bench.start()

    assert answer.handle.status is JobStatus.succeeded
    assert (bench.staging(answer.handle.job_id) / "build.json").is_file()


def test_a_child_cancelled_directly_reports_its_parts_cancelled(benches: Any) -> None:
    """FR-064: a child stopped through jobs.cancel fails the build, and its parts are cancelled, not failed."""
    bench = benches(cadquery=HOLD, build123d=HOLD)
    answers = bench.start_in_thread()
    assert bench.held(2)

    bench.service.cancel(child_of(bench, "kernel-cadquery"))

    assert wait_until(lambda: answers, 60.0)
    parent = answers[0].handle.job_id
    assert status_of(bench, parent) is JobStatus.failed
    output = bench.output(parent)
    assert output["findings"]
    assert output["payload"]["parts"] == [
        {"pn": "LMP-0001", "state": "cancelled"},
        {"pn": "LMP-0002", "state": "cancelled"},
    ]


def test_jobs_result_on_a_child_id_returns_a_chain_finalised_envelope(benches: Any) -> None:
    bench = benches()
    bench.start()
    child = child_of(bench, "kernel-cadquery")
    schema = json.loads(
        (
            files("benchhand_contracts") / "internal_tools" / "kernel.build_parts.output.schema.json"
        ).read_bytes()
    )

    envelope = bench.service.kept_result(child).result

    assert isinstance(envelope, dict)
    assert list(Draft202012Validator(schema).iter_errors(envelope)) == []
    assert envelope["status"] == "ok"
    assert envelope["provenance"]["tool"] == "kernel.build_parts"
    payload = BuildJobResult.model_validate(envelope["payload"]).model_dump(
        mode="json", by_alias=True, exclude_none=True
    )
    assert payload == envelope["payload"]
    assert [(a["pn"], a["role"]) for a in payload["artifacts"]] == [
        ("LMP-0001", "step"),
        ("LMP-0001", "glb"),
        ("LMP-0001", "part-build"),
    ]


def test_a_child_payload_names_artifacts_by_role_and_digest_not_by_path(benches: Any) -> None:
    bench = benches()
    parent = bench.start().handle.job_id
    child = child_of(bench, "kernel-build123d")

    payload = bench.service.kept_result(child).result["payload"]

    assert "/" not in json.dumps(payload)
    record = next(a for a in payload["artifacts"] if a["role"] == "part-build")
    staged = (bench.staging(parent) / "build" / "parts" / "LMP-0002.build.json").read_bytes()
    assert json.loads(staged)["pn"] == "LMP-0002"
    assert sorted(payload["output"]["parts"][0]) == ["pn", "seconds", "sourceSha256", "status", "warnings"]
    assert record["bytes"] > 0


@pytest.mark.parametrize(
    ("config", "kind"),
    [
        ({"record_elsewhere": True}, "kernel/build_parts"),
        ({"files_elsewhere": True}, "kernel/build_assemble"),
    ],
    ids=["a part row naming another record", "a model naming another file"],
)
def test_a_passing_reply_naming_other_files_than_its_destinations_earns_no_credit(
    benches: Any, config: dict[str, Any], kind: str
) -> None:
    """protocol.tsp: a passing row's ``record`` is its request's ``outputs.record`` relative to ``outDir``, and an
    assembled model's ``files`` are its request's destinations. A reply that names others, with every artifact
    verified, fails its child and stages nothing."""
    bench = benches(build123d=config)

    answer = bench.start()

    assert_failed_and_unstaged(bench, answer, "kernel.reply_mismatch")
    [child] = [c.job_id for c in bench.children() if c.kind == kind and c.status is JobStatus.failed]
    assert bench.service.kept_result(child).result["findings"][0]["code"] == "kernel.reply_mismatch"


@pytest.mark.parametrize("files", ["absent", "empty"])
def test_an_assembly_reply_whose_model_has_no_files_fails_its_contract_and_writes_no_build_json(
    benches: Any, files: str
) -> None:
    """Review P1, protocol.tsp: each assembled model's ``files`` is a nonempty list. The raw reply is checked
    against the provider's output contract before its paths are stripped, so a passing reply with all four
    artifacts verified and no ``files`` on its model fails its child and stages nothing."""
    bench = benches(build123d={"no_files": files})

    answer = bench.start()

    assert_failed_and_unstaged(bench, answer, "chain.job.output_invalid")
    [child] = [c.job_id for c in bench.children() if c.kind == "kernel/build_assemble"]
    assert status_of(bench, child) is JobStatus.failed


def test_a_failed_row_with_a_line_and_no_file_names_the_model_and_keeps_the_payload_valid(
    benches: Any,
) -> None:
    """Review P1, protocol.tsp: a provider may give a failure's ``line`` without its ``file``. The part's row names
    its ``model.py``, as its finding does, so the payload meets ``BuildPayload`` (a line needs a file) and its
    sibling rows aren't withheld with it."""
    located = {key: value for key, value in MODEL_ERROR.items() if key != "file"}
    bench = benches(cadquery={"fail": {"LMP-0001": located}})

    answer = bench.start()

    output = assert_failed_and_unstaged(bench, answer, "kernel.model_failed")
    assert output["payload"]["parts"][0] == {"pn": "LMP-0001", "state": "failed", "error": MODEL_ERROR}
    assert violations(BUILD_PAYLOAD, output["payload"]) == []


def _lamp_arm(project: Path) -> None:
    """The lamp-arm record, its four made parts with a cadquery header, in ``project``."""
    convert(LAMP_ARM_HW, project)
    for pn in LAMP_ARM_MADE:
        model = project / "design" / "parts" / pn / "model.py"
        model.write_text(LAMP_ARM_HEADER + model.read_text(encoding="utf-8"), encoding="utf-8")


def _lamp_arm_order(project: Path, inputs: Mapping[str, str]) -> BuildOrder:
    """A build of the lamp arm's made parts, each order with the sha256 of its real ``model.py``."""
    parts = tuple(
        replace(made, source_sha256=sha((project / made.path).read_bytes()))
        for made in (part(pn, "kernel-cadquery", project) for pn in LAMP_ARM_MADE)
    )
    return BuildOrder(requested=tuple(LAMP_ARM_MADE), parts=parts, inputs=inputs)


@pytest.mark.parametrize(
    ("hashed", "code"),
    [("now", "kernel.build_failed"), ("by the preflight", "version.record_changed")],
    ids=["an order hashed after the edit", "an order with the preflight's hashes"],
)
def test_a_record_edited_between_its_preflight_and_its_order_is_refused_before_any_child(
    benches: Any, project: Path, hashed: str, code: str
) -> None:
    """Review P0, ADR-0026: ``build.prepare`` gives the plan and the input hashes of one read of a real record. An
    ordinary edit after it, before the order is made, is refused whatever hashes the order carries: other hashes
    than the plan's fail the rule, and the plan's fail against the build's launch snapshot. No child starts and no
    build.json is written."""
    _lamp_arm(project)
    plan = build.prepare(project, LockEnvironments())
    assert isinstance(plan, Plan)
    model = project / "design" / "parts" / "LMP-0002" / "model.py"
    model.write_text(model.read_text(encoding="utf-8") + "\n# an ordinary edit\n", encoding="utf-8")
    bench = benches()
    inputs = snapshot(project) if hashed == "now" else plan.inputs

    answer = bench.start(_lamp_arm_order(project, inputs), ALL, Preflight(plan))

    output = assert_failed_and_unstaged(bench, answer, code)
    assert bench.children() == []
    assert bench.requests() == []
    assert [row["pn"] for row in output["payload"]["parts"]] == LAMP_ARM_MADE


def test_a_real_record_unedited_since_its_preflight_builds(benches: Any, project: Path) -> None:
    """The control of the case above: the same order of the same record, unedited, builds and stages."""
    _lamp_arm(project)
    plan = build.prepare(project, LockEnvironments())
    assert isinstance(plan, Plan)
    bench = benches()

    answer = bench.start(_lamp_arm_order(project, plan.inputs), ALL, Preflight(plan))

    assert answer.handle.status is JobStatus.succeeded
    staged = json.loads((bench.staging(answer.handle.job_id) / "build.json").read_bytes())
    assert {pn: row["source_sha256"] for pn, row in staged["parts"].items()} == {
        pn: sha((project / "design" / "parts" / pn / "model.py").read_bytes()) for pn in LAMP_ARM_MADE
    }


def _files_below(folder: Path) -> dict[str, bytes | None]:
    """Every entry below ``folder`` by relative path: a file's bytes, None for a folder."""
    return {
        path.relative_to(folder).as_posix(): (path.read_bytes() if path.is_file() else None)
        for path in sorted(folder.rglob("*"))
    }


@pytest.mark.parametrize("subset", [True, False], ids=["one made part of four", "every made part"])
def test_a_build_of_a_subset_of_the_made_parts_builds_and_is_never_sealed_as_a_version(
    benches: Any, project: Path, subset: bool
) -> None:
    """Review P1, spec 003: a call's ``parts`` limits what the build makes, and the build of that subset succeeds and
    stages. The seal refuses it with ``version.build_incomplete``: no version is published and staging is
    byte-identical, since it has no verified row for every made part of the record its inputs hash. The build of
    every made part of the same record seals: the control."""
    _lamp_arm(project)
    plan = build.prepare(project, LockEnvironments())
    assert isinstance(plan, Plan)
    full = _lamp_arm_order(project, plan.inputs)
    built = replace(full, requested=(LAMP_ARM_MADE[0],), parts=full.parts[:1]) if subset else full
    call = {**BENCH_CALL, "parts": [LAMP_ARM_MADE[0]]} if subset else ALL
    bench = benches()

    answer = bench.start(built, call, Preflight(plan))

    assert answer.handle.status is JobStatus.succeeded
    staged = bench.project / ".benchhand" / "staging"
    before = _files_below(staged)
    assert f"{answer.handle.job_id}/build.json" in before
    layout = ProjectLayout(bench.project)
    outcome = seal(layout, environ={})
    if subset:
        assert isinstance(outcome, SealRefused)
        assert [each.code for each in outcome.findings] == ["version.build_incomplete"]
        assert not layout.sealed_version("v1").exists()
        assert _files_below(staged) == before
    else:
        assert isinstance(outcome, SealOutcome), outcome
        assert outcome.version == "v1"
        assert (layout.sealed_version("v1") / "manifest.json").is_file()


def _case_insensitive(monkeypatch: pytest.MonkeyPatch) -> None:
    """From now on every volume behaves as a case-insensitive one does: a lookup by a name its folder doesn't
    list finds the entry listed in another case, as ``part.yaml`` opens ``Part.yaml``. A listing still gives
    each entry's own spelling. Only a lookup that would fail is folded, so nothing else changes."""
    listdir, opened, lstat, stat = os.listdir, os.open, os.lstat, os.stat

    def folded(path: Any, dir_fd: int | None) -> str | None:
        if isinstance(path, int):
            return None
        text = os.fsdecode(path)
        parent, name = os.path.split(text)
        below = os.path.join(os.readlink(f"/proc/self/fd/{dir_fd}"), parent) if dir_fd is not None else parent
        try:
            entries = listdir(below or ".")
        except OSError:
            return None
        found = next((each for each in entries if each != name and each.casefold() == name.casefold()), None)
        return None if found is None else os.path.join(parent, found)

    def folding(call: Any) -> Any:
        def lookup(path: Any, *args: Any, dir_fd: int | None = None, **kwargs: Any) -> Any:
            try:
                return call(path, *args, dir_fd=dir_fd, **kwargs)
            except FileNotFoundError:
                other = folded(path, dir_fd)
                if other is None:
                    raise
                return call(other, *args, dir_fd=dir_fd, **kwargs)

        return lookup

    for name, call in (("open", opened), ("lstat", lstat), ("stat", stat)):
        monkeypatch.setattr(os, name, folding(call))


@pytest.mark.skipif(not Path("/proc/self/fd").is_dir(), reason="the simulated volume names a folder by /proc")
def test_a_part_record_spelt_part_yaml_on_a_case_insensitive_volume_is_never_a_made_part_left_out_at_seal(
    benches: Any, project: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Review P1 on PR #797: on a case-insensitive project and scratch volume, simulated here, ``LMP-0004``'s record
    is saved as ``Part.yaml``, which a lookup of ``part.yaml`` opens. A made part's record is the entry its folder
    lists as exactly ``part.yaml``, so the preflight refuses it with ``record.misspelt`` instead of reading it as a
    made part. A build of the other three parts from the same inputs stages, and the seal refuses it by the same
    rule: no version leaves out a part the record reader could read. Staging is byte-identical."""
    _lamp_arm(project)
    record = project / "design" / "parts" / "LMP-0004" / "part.yaml"
    record.rename(record.with_name("Part.yaml"))
    _case_insensitive(monkeypatch)
    assert (
        project / "design" / "parts" / "LMP-0004" / "part.yaml"
    ).is_file()  # the volume opens it by that name

    refused = build.prepare(project, LockEnvironments())

    assert isinstance(refused, build.Refused)
    assert [each.path for each in refused.findings if each.code == "record.misspelt"] == [
        "design/parts/LMP-0004/Part.yaml"
    ]
    three = tuple(LAMP_ARM_MADE[:3])
    inputs = snapshot(project)
    assert "parts/LMP-0004/Part.yaml" in inputs
    headers = []
    for pn in three:
        path = f"design/parts/{pn}/model.py"
        text = (project / path).read_text(encoding="utf-8")
        headers.append(header.PartHeader(pn, path, header.parse_header(text, path)))
    plan = Plan(tuple(headers), header.group_by_kernel(headers), inputs)
    full = _lamp_arm_order(project, inputs)
    built = replace(full, requested=three, parts=full.parts[:3])
    bench = benches()

    answer = bench.start(built, {**BENCH_CALL, "parts": list(three)}, Preflight(plan))

    assert answer.handle.status is JobStatus.succeeded
    staged = bench.project / ".benchhand" / "staging"
    before = _files_below(staged)
    layout = ProjectLayout(bench.project)
    outcome = seal(layout, environ={})
    assert isinstance(outcome, SealRefused), outcome
    assert [each.code for each in outcome.findings] == ["record.misspelt"]
    assert not layout.sealed_version("v1").exists()
    assert _files_below(staged) == before


def test_a_row_reporting_another_model_source_than_its_plans_earns_no_credit(benches: Any) -> None:
    """Review P1, FR-020: a passing row reports the sha256 of the model source the provider executed. One that isn't
    the plan's digest of the part's ``model.py``, such as a model saved and undone during the build, fails its
    child with ``kernel.reply_mismatch`` and stages nothing, every artifact verified."""
    bench = benches(cadquery={"source": {"LMP-0001": "model LMP-0001, saved during the build"}})

    answer = bench.start()

    assert_failed_and_unstaged(bench, answer, "kernel.reply_mismatch")
    [child] = [
        c.job_id for c in bench.children() if c.kind == "kernel/build_parts" and c.status is JobStatus.failed
    ]
    assert bench.service.kept_result(child).result["findings"][0]["code"] == "kernel.reply_mismatch"


HELPER = {"name": "helper.py", "read": "helper-read", "hold": "helper-restored"}
"""A fake provider's config that builds each part from the helper beside its model, and holds once it has read it."""


def test_a_helper_edited_and_restored_while_its_part_builds_is_built_and_credited_from_the_snapshot(
    benches: Any, project: Path
) -> None:
    """Review P0, FR-020: ``LMP-0001``'s ``model.py`` imports a helper beside it. The helper is saved with other bytes
    once the part's request is under way, read by the provider, and then restored before publication. The part is
    built from the plan's private snapshot, so its geometry is of the helper's original bytes, the ones its staged
    inputs and its row credit, and the snapshot is released once the build is over."""
    _lamp_arm(project)
    helper = project / "design" / "parts" / "LMP-0001" / "helper.py"
    original = b"WIDTH = 20.0\n"
    helper.write_bytes(original)
    plan = build.prepare(project, LockEnvironments())
    assert isinstance(plan, Plan)
    assert plan.snapshot is not None
    assert plan.inputs["parts/LMP-0001/helper.py"] == sha(original)
    full = _lamp_arm_order(project, plan.inputs)
    built = replace(full, requested=(LAMP_ARM_MADE[0],), parts=full.parts[:1])
    bench = benches(cadquery={**HOLD, "helper": HELPER})
    release = bench.fakes["kernel-cadquery"].folder

    answers = bench.start_in_thread(built, {**BENCH_CALL, "parts": [LAMP_ARM_MADE[0]]}, Preflight(plan))
    assert bench.held(1)
    helper.write_bytes(b"WIDTH = 99.0\n")  # saved while the part's request is under way
    bench.release("kernel-cadquery")
    assert wait_until(lambda: (release / HELPER["read"]).exists(), 60.0)
    helper.write_bytes(original)  # and undone before publication
    (release / HELPER["hold"]).touch()

    assert wait_until(lambda: answers, 60.0)
    assert answers[0].handle.status is JobStatus.succeeded
    staged = bench.staging(answers[0].handle.job_id)
    manifest = json.loads((staged / "build.json").read_bytes())
    assert manifest["inputs"]["parts/LMP-0001/helper.py"] == sha(original)
    assert manifest["parts"]["LMP-0001"]["source_sha256"] == plan.inputs["parts/LMP-0001/model.py"]
    step = (staged / "build" / "parts" / "LMP-0001.step").read_bytes()
    assert step.endswith(f" with helper {sha(original)}".encode())
    assert plan.snapshot.released
    assert not plan.snapshot.root.exists()


@pytest.mark.parametrize(
    ("force", "code"),
    [
        pytest.param(
            False,
            "kernel.model_failed",
            id="the-write-raises",
            marks=pytest.mark.skipif(os.geteuid() == 0, reason="root writes past a read-only mode"),
        ),
        pytest.param(True, "kernel.build_failed", id="the-write-is-allowed"),
    ],
)
def test_a_model_that_overwrites_a_part_local_input_before_it_builds_gets_no_credit(
    benches: Any, project: Path, force: bool, code: str
) -> None:
    """Review P0 on PR #797, FR-020: ``LMP-0001``'s model writes a generated ``dimensions.json`` over the one beside
    it, in the plan's snapshot, before it builds from it. The snapshot is read-only, so the write fails and so does
    the part; a write the worker makes possible all the same, by giving the file its write mode back, is found when
    the snapshot is hashed again once the child is over. Either way the build fails, nothing is staged, and the live
    file and the plan's inputs keep the original bytes."""
    _lamp_arm(project)
    dimensions = project / "design" / "parts" / "LMP-0001" / "dimensions.json"
    original = b'{"width_mm": 20}\n'
    dimensions.write_bytes(original)
    plan = build.prepare(project, LockEnvironments())
    assert isinstance(plan, Plan)
    assert plan.snapshot is not None
    assert plan.inputs["parts/LMP-0001/dimensions.json"] == sha(original)
    full = _lamp_arm_order(project, plan.inputs)
    built = replace(full, requested=(LAMP_ARM_MADE[0],), parts=full.parts[:1])
    generated = {"name": "dimensions.json", "data": '{"width_mm": 99}\n', "force": force}
    bench = benches(cadquery={"write_input": generated})

    answer = bench.start(built, {**BENCH_CALL, "parts": [LAMP_ARM_MADE[0]]}, Preflight(plan))

    output = assert_failed_and_unstaged(bench, answer, code)
    if force:
        assert "design/parts/LMP-0001/dimensions.json" in output["findings"][0]["message"]
    assert dimensions.read_bytes() == original
    assert plan.snapshot.released
    assert not plan.snapshot.root.exists()


def test_a_snapshot_is_read_only_to_its_workers(project: Path, tmp_path: Path) -> None:
    """Review P0 on PR #797: every file and folder of a plan's snapshot, its root included, is read-only once
    copied, and its release removes it all the same."""
    _lamp_arm(project)
    plan = build.prepare(project, LockEnvironments())
    assert isinstance(plan, Plan)
    assert plan.snapshot is not None
    root = plan.snapshot.root
    entries = [root, *root.rglob("*")]
    assert len(entries) > 2
    assert all(entry.stat().st_mode & 0o222 == 0 for entry in entries)
    assert plan.snapshot.changes(plan.inputs) is None
    plan.release()
    assert not root.exists()
    assert not root.parent.exists()


REUSE_ENABLED = keys.Runtime("kernel-cadquery", "e" * 64)
"""A runtime whose environment key covers the provider's code, so its stored parts may stand in (``keys.eligible``)."""


def _keyed(made: PartOrder, plan: Plan) -> PartOrder:
    """``made`` with the part key of the plan's snapshot, as the order's maker keys it with reuse enabled."""
    outputs = {"step": "/out/part.step", "glb": "/out/part.glb", "record": "/out/build.json"}
    request = KernelPartRequest.model_validate({**made.request, "outputs": outputs})
    files = keys.part_files(plan.inputs, made.pn)
    return replace(made, part_key=keys.part_key(request, files, REUSE_ENABLED))


def _stored_from(staged: Path, made: PartOrder) -> BuiltPart:
    """The part ``made`` as the staged build at ``staged`` holds it, with ``made``'s part key as the current one."""
    pn, parts = made.pn, staged / "build" / "parts"
    files = {"step": f"{pn}.step", "glb": f"{pn}.glb", "part-build": f"{pn}.build.json"}
    names = {"step": "part.step", "glb": "part.glb", "part-build": "build.json"}
    artifacts = {
        role: artifact(f"parts/{pn}/{names[role]}", role, (parts / name).read_bytes())
        for role, name in files.items()
    }
    return BuiltPart(pn, made.source_sha256, artifacts, made.part_key, made.rev)


def _reads(name: str) -> dict[str, str]:
    """A fake provider's ``helper`` config that builds each part from the file ``name``, relative to its model's
    folder, as a model reads a file relative to its own ``__file__``, and doesn't wait once it has read it."""
    return {"name": name, "read": "table-read", "hold": "table-read"}


def test_an_edit_to_a_consumed_dotfile_input_prevents_reuse_of_the_part_built_before_it(
    benches: Any, project: Path
) -> None:
    """Review P1 on PR #797, FR-020: with reuse enabled, ``LMP-0001`` is built from a snapshot that holds the
    ``.cad/dimensions.json`` beside its model, which its model reads relative to its own file: the first STEP names
    that file's sha256. The key's files are the files the snapshot copied, a dot-prefixed one too, so once that file
    is edited the part's key changes and the row the first build staged isn't reused: admission refuses it. With
    the file as it was, the same row is reused."""
    _lamp_arm(project)
    dimensions = project / "design" / "parts" / "LMP-0001" / ".cad" / "dimensions.json"
    dimensions.parent.mkdir()
    original = b'{"width_mm": 20}\n'
    dimensions.write_bytes(original)
    bench = benches(cadquery={"helper": _reads(".cad/dimensions.json")})
    pn = LAMP_ARM_MADE[0]
    call = {**BENCH_CALL, "parts": [pn]}

    def planned() -> tuple[Plan, PartOrder]:
        plan = build.prepare(project, LockEnvironments())
        assert isinstance(plan, Plan)
        assert "parts/LMP-0001/.cad/dimensions.json" in plan.inputs
        return plan, _keyed(_lamp_arm_order(project, plan.inputs).parts[0], plan)

    first, made = planned()
    built = bench.start(
        BuildOrder(requested=(pn,), parts=(made,), inputs=first.inputs), call, Preflight(first)
    )
    assert built.handle.status is JobStatus.succeeded
    step = (bench.staging(built.handle.job_id) / "build" / "parts" / f"{pn}.step").read_bytes()
    assert step.endswith(f" with helper {sha(original)}".encode())
    staged = _stored_from(bench.staging(built.handle.job_id), made)
    assert json.loads(staged.artifacts["part-build"].data)["part_key"] == made.part_key

    dimensions.write_bytes(b'{"width_mm": 99}\n')
    edited, current = planned()
    assert current.part_key != made.part_key
    reusing = BuildOrder(
        requested=(pn,), reused=(replace(staged, part_key=current.part_key),), inputs=edited.inputs
    )
    answer = bench.start(reusing, {**call, "idempotency_key": "build:edited"}, Preflight(edited))

    output = assert_failed_and_unstaged(bench, answer, "kernel.build_failed")
    assert "no part key equal to the current one" in output["findings"][0]["message"]
    assert output["payload"]["parts"] == [{"pn": pn, "state": "not_run"}]

    dimensions.write_bytes(original)
    restored, again = planned()
    assert again.part_key == made.part_key
    control = BuildOrder(
        requested=(pn,), reused=(replace(staged, part_key=again.part_key),), inputs=restored.inputs
    )
    reused = bench.start(control, {**call, "idempotency_key": "build:restored"}, Preflight(restored))
    assert reused.handle.status is JobStatus.succeeded
    assert bench.output(reused.handle.job_id)["parts"] == [{"pn": pn, "state": "reused"}]


def test_an_edit_to_a_shared_table_outside_the_part_folder_prevents_reuse_of_the_part_built_before_it(
    benches: Any, project: Path
) -> None:
    """Review P1 on PR #797, FR-020: with reuse enabled, ``LMP-0001``'s model reads the shared table
    ``design/tables/dimensions.json``, outside its part folder, by a path relative to its own file, so its first
    STEP names that table's sha256. The part key covers only the part's folder, so once the table is edited the key
    still matches the row the first build staged. That row was built from another full input map than the new
    plan's, so admission refuses it, and nothing is staged. With no edit, the same row is reused."""
    _lamp_arm(project)
    table = project / "design" / "tables" / "dimensions.json"
    table.parent.mkdir()
    original = b'{"width_mm": 20}\n'
    table.write_bytes(original)
    bench = benches(cadquery={"helper": _reads("../../tables/dimensions.json")})
    pn = LAMP_ARM_MADE[0]
    call = {**BENCH_CALL, "parts": [pn]}

    def planned() -> tuple[Plan, PartOrder]:
        plan = build.prepare(project, LockEnvironments())
        assert isinstance(plan, Plan)
        assert plan.inputs["tables/dimensions.json"] == sha(table.read_bytes())
        return plan, _keyed(_lamp_arm_order(project, plan.inputs).parts[0], plan)

    def reusing(stored: BuiltPart, plan: Plan, current: PartOrder, key: str) -> Any:
        order = BuildOrder(
            requested=(pn,), reused=(replace(stored, part_key=current.part_key),), inputs=plan.inputs
        )
        return bench.start(order, {**call, "idempotency_key": key}, Preflight(plan))

    first, made = planned()
    built = bench.start(
        BuildOrder(requested=(pn,), parts=(made,), inputs=first.inputs), call, Preflight(first)
    )
    assert built.handle.status is JobStatus.succeeded
    step = (bench.staging(built.handle.job_id) / "build" / "parts" / f"{pn}.step").read_bytes()
    assert step.endswith(f" with helper {sha(original)}".encode())
    staged = _stored_from(bench.staging(built.handle.job_id), made)
    assert json.loads(staged.artifacts["part-build"].data)["inputs_digest"] == keys.inputs_digest(
        first.inputs
    )

    unedited, again = planned()
    assert again.part_key == made.part_key
    reused = reusing(staged, unedited, again, "build:unedited")
    assert reused.handle.status is JobStatus.succeeded
    assert bench.output(reused.handle.job_id)["parts"] == [{"pn": pn, "state": "reused"}]

    table.write_bytes(b'{"width_mm": 99}\n')
    edited, current = planned()
    assert current.part_key == made.part_key  # the part key alone can't see the table
    answer = reusing(staged, edited, current, "build:edited")

    output = assert_failed_and_unstaged(bench, answer, "kernel.build_failed")
    assert "another input map of the record than its plan's" in output["findings"][0]["message"]
    assert output["payload"]["parts"] == [{"pn": pn, "state": "not_run"}]


def test_an_empty_folder_in_the_live_tree_changes_neither_the_plan_nor_the_bytes_a_build_reads(
    benches: Any, project: Path
) -> None:
    """Review P1 on PR #797, FR-020 (owner's decision, 2026-12-21): a model's inputs are the snapshot's files, read
    relative to its own file, and a folder is no input. ``LMP-0001``'s model reads ``design/tables/alternate.json``
    when a folder ``design/tables/alternate/`` is beside the tables, else ``dimensions.json``. Once an empty
    ``alternate/`` is made in the live tree, the plan's inputs and the part key are the same, the snapshot holds no
    such folder, a cold build still reads ``dimensions.json``, and the row the first build staged is reused."""
    _lamp_arm(project)
    tables = project / "design" / "tables"
    tables.mkdir()
    dimensions, alternate = b'{"width_mm": 20}\n', b'{"width_mm": 99}\n'
    (tables / "dimensions.json").write_bytes(dimensions)
    (tables / "alternate.json").write_bytes(alternate)
    reads = {
        **_reads("../../tables/dimensions.json"),
        "when_folder": "../../tables/alternate",
        "instead": "../../tables/alternate.json",
    }
    bench = benches(cadquery={"helper": reads})
    pn = LAMP_ARM_MADE[0]
    call = {**BENCH_CALL, "parts": [pn]}

    def planned() -> tuple[Plan, PartOrder]:
        plan = build.prepare(project, LockEnvironments())
        assert isinstance(plan, Plan)
        assert plan.snapshot is not None
        assert not (plan.snapshot.root / "design" / "tables" / "alternate").exists()
        return plan, _keyed(_lamp_arm_order(project, plan.inputs).parts[0], plan)

    def cold(plan: Plan, made: PartOrder, key: str) -> Any:
        order = BuildOrder(requested=(pn,), parts=(made,), inputs=plan.inputs)
        built = bench.start(order, {**call, "idempotency_key": key}, Preflight(plan))
        assert built.handle.status is JobStatus.succeeded
        return built

    first, made = planned()
    built = cold(first, made, "build:first")
    step = (bench.staging(built.handle.job_id) / "build" / "parts" / f"{pn}.step").read_bytes()
    assert step.endswith(f" with helper {sha(dimensions)}".encode())
    staged = _stored_from(bench.staging(built.handle.job_id), made)

    (tables / "alternate").mkdir()
    again, current = planned()
    assert dict(again.inputs) == dict(first.inputs)
    assert current.part_key == made.part_key
    rebuilt = cold(again, current, "build:again")
    step = (bench.staging(rebuilt.handle.job_id) / "build" / "parts" / f"{pn}.step").read_bytes()
    assert step.endswith(f" with helper {sha(dimensions)}".encode())

    warm, keyed = planned()
    order = BuildOrder(
        requested=(pn,), reused=(replace(staged, part_key=keyed.part_key),), inputs=warm.inputs
    )
    reused = bench.start(order, {**call, "idempotency_key": "build:warm"}, Preflight(warm))
    assert reused.handle.status is JobStatus.succeeded
    assert bench.output(reused.handle.job_id)["parts"] == [{"pn": pn, "state": "reused"}]


def test_a_cached_row_of_another_model_than_the_plans_is_refused_at_admission(benches: Any) -> None:
    """Review P1, FR-020: plan A holds ``LMP-0001``'s ``model.py`` as the bench record has it. The order reuses a
    genuine stored build whose part key matches the current one, but which was built from model B, a temporary
    edit. Admission refuses it before anything is staged or reported reused: no child starts, the part is
    ``not_run`` and no build.json is written."""
    bench = benches()
    of_b = replace(stored_part("LMP-0001"), source_sha256=sha(b"model LMP-0001, a temporary edit"))
    reusing = BuildOrder(requested=("LMP-0001",), reused=(of_b,), inputs=INPUTS)

    answer = bench.start(reusing, {**BENCH_CALL, "parts": ["LMP-0001"]})

    output = assert_failed_and_unstaged(bench, answer, "kernel.build_failed")
    assert "model source" in output["findings"][0]["message"]
    assert output["payload"]["parts"] == [{"pn": "LMP-0001", "state": "not_run"}]
    assert bench.children() == []
    control = BuildOrder(requested=("LMP-0001",), reused=(stored_part("LMP-0001"),), inputs=INPUTS)
    reused = bench.start(control, {**BENCH_CALL, "parts": ["LMP-0001"], "idempotency_key": "build:control"})
    assert reused.handle.status is JobStatus.succeeded
    assert bench.output(reused.handle.job_id)["parts"] == [{"pn": "LMP-0001", "state": "reused"}]


def test_admission_digests_the_plans_input_map_once_for_every_reused_part(
    benches: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Review P2 on PR #797, FR-020: a build-all order that reuses all eight made parts is admitted, twice, while
    the plan's full input map is digested once: the plan holds the digest, and each reused row is compared with it,
    not with a fresh digest of the whole map."""
    bench = benches()
    every = BuildOrder(requested=RECORD, reused=tuple(stored_part(pn) for pn in RECORD), inputs=INPUTS)
    checked = with_snapshot(preflight(RECORD, build123d=()), bench.project, bench.folder)
    digested: list[dict[str, str]] = []
    digest_of = keys.inputs_digest

    def counted(inputs: Mapping[str, str]) -> str:
        digested.append(dict(inputs))
        return digest_of(inputs)

    monkeypatch.setattr(keys, "inputs_digest", counted)
    try:
        assert coordinator_module.order_refusal(ALL, every, checked, bench.project) is None
        assert coordinator_module.order_refusal(ALL, every, checked, bench.project) is None
    finally:
        checked.plan.release()

    assert digested == [INPUTS]


def test_a_preflight_with_no_snapshot_or_one_another_build_runs_from_builds_nothing(benches: Any) -> None:
    """Review P0, FR-020: a build reads nothing of the live tree, so a preflight that holds no private snapshot of
    the record starts no child; nor does a second build handed the snapshot a first build already claimed."""
    bench = benches(cadquery=HOLD, build123d=HOLD)
    one = order(bench.project, ("LMP-0001", "kernel-cadquery"), trees=False)
    call = {**BENCH_CALL, "parts": ["LMP-0001"]}
    bare = preflight()

    answer = bench.coordinator.start(call, one, context_of(bench.project), RAW_OUTPUT, preflight=bare)

    assert_failed_and_unstaged(bench, answer, "kernel.build_failed")
    assert bench.requests() == []
    held = with_snapshot(bare, bench.project, bench.folder)
    first = bench.start_in_thread(one, {**call, "idempotency_key": "build:first"}, held)
    assert bench.held(1)
    second = bench.start(one, {**call, "idempotency_key": "build:second"}, held)
    assert_failed_and_unstaged(bench, second, "kernel.build_failed")
    assert len(bench.requests()) == 1
    bench.release()
    assert wait_until(lambda: first, 60.0)
    assert first[0].handle.status is JobStatus.succeeded


def test_the_wait_or_pending_choice_is_made_before_the_parent_starts(benches: Any) -> None:
    bench = benches(cadquery=HOLD)
    long = order(bench.project, *((f"LMP-{n:04d}", "kernel-cadquery") for n in range(1, 8)), workers=1)
    short = order(bench.project)
    assert (estimate_seconds(long), estimate_seconds(short)) == (40.0, 10.0)

    # every part of the long build goes to cadquery, so every header names cadquery
    pending = bench.start(long, {"idempotency_key": "build:long"}, preflight(long.requested, build123d=()))

    assert isinstance(pending, Pending)
    assert pending.handle.status in (JobStatus.queued, JobStatus.running)
    assert status_of(bench, pending.handle.job_id) is JobStatus.running
    bench.release()
    waited = bench.start(short, {"idempotency_key": "build:short"}, preflight(short.requested))
    assert isinstance(waited, Waited)
    kept = bench.project / ".benchhand" / "logs" / "jobs" / f"{waited.handle.job_id}.result.json"
    assert waited.result == kept.read_bytes()


class Gate:
    """Holds the build's thread at one point of its staging until ``open``, and says when it got there."""

    def __init__(self) -> None:
        self.reached = threading.Event()
        self.opened = threading.Event()

    def hold(self) -> None:
        self.reached.set()
        assert self.opened.wait(60.0), "the test never opened the gate"


def test_cancel_before_publication_leaves_no_build_json_and_after_it_the_build_stands(
    benches: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    bench = benches()
    before, after, asked = Gate(), Gate(), threading.Event()
    write_output, complete, settled = (
        BuildWriter.write_output,
        BuildWriter.complete,
        coordinator_module._Build.settled,
    )

    def writing(writer: BuildWriter, *args: Any, **kwargs: Any) -> Any:
        if writer.job_id == ids.get("before"):
            before.hold()
        return write_output(writer, *args, **kwargs)

    def completing(writer: BuildWriter, *args: Any, **kwargs: Any) -> Any:
        digest = complete(writer, *args, **kwargs)
        if writer.job_id == ids.get("after"):
            after.hold()
        return digest

    def asking(work: Any) -> bool:
        answer = settled(work)
        asked.set()
        return answer

    ids: dict[str, str] = {}
    monkeypatch.setattr(BuildWriter, "write_output", writing)
    monkeypatch.setattr(BuildWriter, "complete", completing)
    monkeypatch.setattr(coordinator_module._Build, "settled", asking)

    for name, gate in (("before", before), ("after", after)):
        asked.clear()
        known = set(bench._parents())
        answers = bench.start_in_thread(call={**BENCH_CALL, "idempotency_key": f"build:{name}"})
        assert wait_until(lambda known=known: set(bench._parents()) - known, 60.0)
        (ids[name],) = set(bench._parents()) - known
        assert gate.reached.wait(60.0), f"the build never reached its gate {name}"
        cancel = threading.Thread(target=bench.service.cancel, args=(ids[name],), daemon=True)
        cancel.start()
        if name == "before":
            assert asked.wait(60.0)
        gate.opened.set()
        cancel.join(60.0)
        assert wait_until(lambda answers=answers: answers, 60.0)

    assert status_of(bench, ids["before"]) is JobStatus.cancelled
    assert not bench.staging(ids["before"]).exists()
    assert status_of(bench, ids["after"]) is JobStatus.succeeded
    assert (bench.staging(ids["after"]) / "build.json").is_file()
    assert bench.service.cancel(ids["after"]).status is JobStatus.succeeded


def test_a_disk_error_in_the_staging_write_fails_the_parent_and_leaves_no_build_json(
    benches: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    bench = benches()

    def full(writer: BuildWriter, *args: Any, **kwargs: Any) -> None:
        raise OSError(errno.ENOSPC, "No space left on device")

    monkeypatch.setattr(BuildWriter, "write_output", full)

    answer = bench.start()

    assert answer.handle.status is JobStatus.failed
    assert bench.output(answer.handle.job_id)["findings"][0]["code"] == "kernel.staging_failed"
    assert not bench.staging(answer.handle.job_id).exists()


# A server in a child process that runs one build on the bench: argv is the project, the bench's folder and the mode.
# `held`: both parts requests are held, and the script prints the parent's id and the two children's once they run.
# `before` and `after`: the build is held just before or just after spec 003 writes build.json, and the script
# prints the parent's id there. Then it sleeps until it is killed.
SERVER_CHILD = textwrap.dedent("""
    import json, sys, threading, time
    from pathlib import Path
    from benchhand_core.jobs import JobService
    from benchhand_core.storage.staging import BuildWriter
    from kernel.build_bench import Bench
    project, folder, mode = Path(sys.argv[1]), Path(sys.argv[2]), sys.argv[3]
    service = JobService(project, grace_seconds=0.5)
    hold = {"hold": "go"} if mode == "held" else {}
    bench = Bench(project, folder, service=service, cadquery=hold, build123d=hold)
    complete = BuildWriter.complete
    def stopped(writer, *args, **kwargs):
        if mode == "before":
            print(writer.job_id, flush=True)
            time.sleep(600)
        digest = complete(writer, *args, **kwargs)
        print(writer.job_id, flush=True)
        time.sleep(600)
    BuildWriter.complete = stopped
    threading.Thread(target=bench.start, daemon=True).start()
    if mode == "held":
        parent = bench.parent()
        while len([c for c in bench.children() if c.status.value == "running"]) < 2:
            time.sleep(0.05)
        print(parent, *(c.job_id for c in bench.children()), flush=True)
    time.sleep(600)
""")


def killed_server(project: Path, folder: Path, mode: str) -> list[str]:
    """The job ids the server printed, once it was killed with SIGKILL."""
    environment = {
        **os.environ,
        "PYTHONPATH": os.pathsep.join([str(TESTS), os.environ.get("PYTHONPATH", "")]),
    }
    process = subprocess.Popen(
        [sys.executable, "-c", SERVER_CHILD, str(project), str(folder), mode],
        stdout=subprocess.PIPE,
        text=True,
        env=environment,
    )
    assert process.stdout is not None
    try:
        ids = process.stdout.readline().split()
    finally:
        process.send_signal(signal.SIGKILL)
        process.wait(timeout=60)
        process.stdout.close()
    assert ids, "the server never reported its build"
    return ids


def test_a_restart_mid_build_answers_interrupted_removes_staging_and_names_the_model_build_rerun(
    project: Path, tmp_path: Path
) -> None:
    parent, *children = killed_server(project, tmp_path / "bench", "held")
    staged = project / ".benchhand" / "staging" / parent
    assert staged.is_dir()

    with JobService(project, grace_seconds=0.5) as service:
        answers = {job_id: service.status_answer(job_id) for job_id in (parent, *children)}

    assert len(children) == 2
    assert {job_id: handle.status for job_id, (handle, _) in answers.items()} == dict.fromkeys(
        (parent, *children), JobStatus.interrupted
    )
    assert {
        job_id: (rerun.tool, rerun.arguments) for job_id, (_, rerun) in answers.items() if rerun
    } == dict.fromkeys((parent, *children), ("model.build", BENCH_CALL))
    assert not staged.exists()


@pytest.mark.parametrize("mode", ["before", "after"])
def test_death_just_before_and_just_after_publication(project: Path, tmp_path: Path, mode: str) -> None:
    """FR-071: a server that dies before build.json leaves a folder the next start removes; one that dies after it
    leaves a complete staged build, which stays. Either way the build answers interrupted with the model.build
    re-run."""
    (parent,) = killed_server(project, tmp_path / "bench", mode)
    staged = project / ".benchhand" / "staging" / parent

    with JobService(project, grace_seconds=0.5) as service:
        handle, rerun = service.status_answer(parent)

    assert handle.status is JobStatus.interrupted
    assert rerun is not None and (rerun.tool, rerun.arguments) == ("model.build", BENCH_CALL)
    if mode == "before":
        assert not staged.exists()
    else:
        assert (staged / "build.json").is_file()
        assert (staged / "build" / "parts" / "LMP-0001.step").is_file()


def test_a_second_server_leaves_a_running_build_and_its_folder_alone(benches: Any, project: Path) -> None:
    bench = benches(cadquery=HOLD, build123d=HOLD)
    answers = bench.start_in_thread()
    assert bench.held(2)
    parent = bench.parent()
    jobs = [parent, *(child.job_id for child in bench.children())]

    with JobService(project, grace_seconds=0.5) as second:
        assert [second.status(job_id).status for job_id in jobs] == [JobStatus.running] * 3
        assert second.start_report.interrupted == ()

    assert bench.staging(parent).is_dir()
    bench.release()
    assert wait_until(lambda: answers, 60.0)
    assert answers[0].handle.status is JobStatus.succeeded
    assert (bench.staging(parent) / "build.json").is_file()


def test_two_overlapping_mixed_kernel_builds_never_exceed_the_server_worker_bound(benches: Any) -> None:
    bench = benches(bound=3, cadquery=HOLD, build123d=HOLD)
    first = order(
        bench.project,
        ("LMP-0001", "kernel-cadquery"),
        ("LMP-0003", "kernel-cadquery"),
        ("LMP-0002", "kernel-build123d"),
        ("LMP-0004", "kernel-build123d"),
    )
    second = order(
        bench.project,
        ("LMP-0005", "kernel-cadquery"),
        ("LMP-0007", "kernel-cadquery"),
        ("LMP-0006", "kernel-build123d"),
        ("LMP-0008", "kernel-build123d"),
    )
    # each part's header names the kernel it is sent to: a part sent elsewhere is refused (see REFUSED_ORDERS)
    build123d = ("LMP-0002", "LMP-0004", "LMP-0006", "LMP-0008")
    firsts = bench.start_in_thread(
        first, {"idempotency_key": "build:first"}, preflight(first.requested, build123d=build123d)
    )
    seconds = bench.start_in_thread(
        second, {"idempotency_key": "build:second"}, preflight(second.requested, build123d=build123d)
    )
    assert bench.held(2)
    time.sleep(1.0)  # a request the bound let through would arrive by now

    held = bench.requests()
    assert sum(entry["workers"] for entry in held) <= 3
    assert len(held) < 4  # at least one parts request waits for a worker
    bench.release()
    assert wait_until(lambda: firsts and seconds, 60.0)
    answers = firsts + seconds

    assert [answer.handle.status for answer in answers] == [JobStatus.succeeded] * 2
    assert all((entry["workers"] or 1) >= 1 for entry in bench.requests())
    assert most_workers_at_once(bench) <= 3


def most_workers_at_once(bench: Bench) -> int:
    """The most workers the providers' requests held at one time, an assembly request holding one."""
    events: list[tuple[float, int]] = []
    for fake in bench.fakes.values():
        log = fake.log()
        ends = {(entry["pid"], entry["answered"]): entry["at"] for entry in log if "answered" in entry}
        for entry in (each for each in log if "request" in each):
            workers = entry["workers"] or 1
            events += [(entry["at"], workers), (ends[(entry["pid"], entry["request"])], -workers)]
    held = most = 0
    for _, change in sorted(events, key=lambda event: (event[0], event[1])):
        held += change
        most = max(most, held)
    return most
