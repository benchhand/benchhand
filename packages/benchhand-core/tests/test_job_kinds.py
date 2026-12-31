# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The kinds jobs.start runs (spec 004 FR-048, FR-054; research R12, R13, R18; SC-011): host code registers each
one, the start checks refuse before anything is journaled or spawned, and a kind's command runs without a shell,
inside the project root, with the allowlisted environment."""

from __future__ import annotations

import json
import os
import subprocess
import sys
from collections.abc import Iterator, Mapping
from dataclasses import replace
from pathlib import Path

import benchhand_contracts
import pytest
from benchhand_contracts.models.jobs.job_schema import (
    JobHandle,
    JobJournalEntry,
    JobProgress,
    JobStatus,
    OwnToolJobKind,
    ProcessIdentity,
    ReRunCall,
)
from benchhand_core.jobs import (
    ExecutableNotApproved,
    JobKind,
    JobKinds,
    JobService,
    JobSpec,
    KindRequiresOwnTool,
    ProviderNotApproved,
    UnknownKind,
    WorkLaunch,
    WorkSpec,
)
from benchhand_core.jobs.kinds import INHERITED_ENVIRONMENT
from benchhand_core.tools.wiring.jobs import JOB_KINDS
from job_support import (
    EMPTY_RESULT,
    rows,
)
from pydantic import JsonValue, ValidationError
from wait_support import wait_until

STARTUP_SECONDS = 120.0
# The job writes its arguments, its working folder and its environment as JSON to the file its first argument names.
REPORTS = (
    "import json, os, sys\n"
    "with open(sys.argv[1], 'w') as seen:\n"
    "    json.dump({'argv': sys.argv[2:], 'cwd': os.getcwd(), 'env': dict(os.environ)}, seen)\n"
)
# The call a row of the non-repeatable test/provider kind names when its kept result is gone.
PROVIDER_RECOVERY = ReRunCall(tool="test.recover", arguments={"from": "test/provider"})


class SyntheticWork:
    """In-process work that names a provider; the test decides when it is over."""

    def __init__(self, provider_id: str | None) -> None:
        self.identity = ProcessIdentity(pid=os.getpid(), identity="an in-process work")
        self.provider_id = provider_id
        self.status: int | None = None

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
def service(project: Path) -> Iterator[JobService]:
    with JobService(project, grace_seconds=0.5) as jobs:
        yield jobs


@pytest.fixture
def spawned(monkeypatch: pytest.MonkeyPatch) -> list[object]:
    """The argument vectors of every process started from here on, recorded at `subprocess.Popen`."""
    calls: list[object] = []
    popen = subprocess.Popen

    def recording(args: object, *rest: object, **options: object) -> object:
        calls.append(args)
        return popen(args, *rest, **options)  # type: ignore[call-overload]

    monkeypatch.setattr(subprocess, "Popen", recording)
    return calls


def start(service: JobService, kinds: JobKinds, name: str, arguments: Mapping[str, JsonValue]) -> JobHandle:
    return service.start(
        kinds.start_of(name, arguments, project_root=service.project_root, finaliser=EMPTY_RESULT)
    )


def finished(service: JobService, job_id: str) -> JobHandle:
    wait_until(
        lambda: service.status(job_id).status not in (JobStatus.queued, JobStatus.running),
        STARTUP_SECONDS,
        what="service.status(job_id).status not in (JobStatus.queued, JobStatus.running)",
    )
    return service.status(job_id)


def reporting_kind(
    seen: Path,
    *,
    name: str = "test/report",
    executables: frozenset[str] = frozenset({sys.executable}),
    cwd: Path | None = None,
    env: Mapping[str, str] | None = None,
) -> JobKind[JobProgress]:
    """A kind whose command reports what it got to `seen`, with the arguments' message as its one argument."""

    def factory(arguments: JobProgress) -> JobSpec:
        argv = [sys.executable, "-c", REPORTS, str(seen), arguments.message or ""]
        return JobSpec(name, argv, cwd=cwd, env=dict(env or {}))

    return JobKind(name, JobProgress, repeatable=True, factory=factory, executables=executables)


def provider_kind(
    work: SyntheticWork, launched: list[WorkLaunch], *, declared: str | None
) -> JobKind[JobProgress]:
    def launcher(launch: WorkLaunch) -> SyntheticWork:
        launched.append(launch)
        return work

    def factory(arguments: JobProgress) -> WorkSpec:
        del arguments
        return WorkSpec("test/provider", launcher, provider_id=declared)

    return JobKind(
        "test/provider",
        JobProgress,
        repeatable=False,
        factory=factory,
        providers=frozenset({"provider-a"}),
        recovery_action=PROVIDER_RECOVERY,
    )


def nothing_started(service: JobService, project: Path) -> bool:
    return rows(project) == {} and service.list_jobs() == []


@pytest.mark.parametrize("kind", list(OwnToolJobKind))
def test_an_own_tool_kind_is_refused_with_its_tool_as_the_next_action(
    service: JobService, project: Path, spawned: list[object], kind: OwnToolJobKind
) -> None:
    tool = kind.value.replace("/", ".")
    with pytest.raises(KindRequiresOwnTool) as refused:
        start(service, JobKinds(), kind.value, {"version": "v3"})
    assert refused.value.code == "jobs.kind_requires_own_tool"
    assert kind.value in str(refused.value) and tool in str(refused.value)
    assert (refused.value.next_action.tool, refused.value.next_action.arguments) == (tool, {"version": "v3"})
    assert nothing_started(service, project)
    assert spawned == []


@pytest.mark.parametrize("kind", list(OwnToolJobKind))
def test_registering_an_own_tool_kind_raises(kind: OwnToolJobKind, tmp_path: Path) -> None:
    kinds = JobKinds()
    with pytest.raises(ValueError, match="own tool"):
        kinds.register(reporting_kind(tmp_path / "seen.json", name=kind.value))
    assert kinds.get(kind.value) is None


@pytest.mark.parametrize("kind", ["version/seal", "release/package"])
def test_a_kind_of_a_retired_tool_is_an_unknown_kind_not_a_next_action_to_an_unknown_tool(
    service: JobService, project: Path, kind: str
) -> None:
    """The v8 registry holds neither version.seal nor release.package, so a refusal that sent the agent to one would
    send it to a tool the server answers with chain.dispatch.unknown_tool (bead bhn-frwtm)."""
    with pytest.raises(UnknownKind) as unknown:
        start(service, JobKinds(), kind, {"version": "v3"})
    assert unknown.value.code == "jobs.unknown_kind"
    assert nothing_started(service, project)


def _job_start_examples() -> list[dict[str, JsonValue]]:
    schema = json.loads(
        (Path(benchhand_contracts.__file__).parent / "schemas" / "jobs" / "tools.schema.json").read_text(
            "utf-8"
        )
    )
    return schema["$defs"]["JobStartInput"]["examples"]


@pytest.mark.parametrize("example", _job_start_examples(), ids=lambda example: str(example["kind"]))
def test_a_published_jobs_start_example_is_refused_by_the_shipped_wiring_and_starts_nothing(
    service: JobService, project: Path, example: dict[str, JsonValue]
) -> None:
    """The shipped server registers no kind for ``jobs.start`` (bead bhn-frwtm), so the contract's examples of its
    arguments are schema-only: the wiring's registry answers each with ``jobs.unknown_kind`` and no row is written."""
    arguments = example["arguments"]
    assert isinstance(arguments, dict)
    with pytest.raises(UnknownKind) as unknown:
        start(service, JOB_KINDS, str(example["kind"]), arguments)
    assert unknown.value.code == "jobs.unknown_kind"
    assert nothing_started(service, project)


def test_an_unregistered_kind_is_an_unknown_kind(service: JobService, project: Path) -> None:
    with pytest.raises(UnknownKind) as unknown:
        start(service, JobKinds(), "test/missing", {})
    assert unknown.value.code == "jobs.unknown_kind"
    assert nothing_started(service, project)


def test_arguments_the_kind_model_refuses_leave_no_row(service: JobService, project: Path) -> None:
    kinds = JobKinds()
    kinds.register(reporting_kind(project / "seen.json"))
    with pytest.raises(ValidationError):
        start(service, kinds, "test/report", {"fraction": 2, "message": None})
    assert nothing_started(service, project)
    assert not (project / "seen.json").exists()


def test_a_registration_records_whether_the_kind_is_repeatable(tmp_path: Path) -> None:
    kinds = JobKinds()
    kinds.register(reporting_kind(tmp_path / "seen.json"))
    kinds.register(provider_kind(SyntheticWork("provider-a"), [], declared="provider-a"))
    registered = [kinds.get(name) for name in ("test/report", "test/provider")]
    assert [kind.repeatable for kind in registered if kind is not None] == [True, False]


def test_a_kind_that_is_not_repeatable_needs_a_recovery_action(tmp_path: Path) -> None:
    kinds = JobKinds()
    unrecoverable = replace(
        provider_kind(SyntheticWork("provider-a"), [], declared="provider-a"), recovery_action=None
    )
    with pytest.raises(ValueError, match="recovery action"):
        kinds.register(unrecoverable)
    with pytest.raises(ValueError, match="recovery action"):
        kinds.register(replace(reporting_kind(tmp_path / "seen.json"), recovery_action=PROVIDER_RECOVERY))
    assert kinds.get("test/provider") is None and kinds.get("test/report") is None


def test_a_row_records_the_recovery_action_of_a_kind_that_is_not_repeatable(
    service: JobService, project: Path
) -> None:
    kinds = JobKinds()
    kinds.register(reporting_kind(project / "seen.json"))
    kinds.register(provider_kind(SyntheticWork("provider-a"), [], declared="provider-a"))
    provider = start(service, kinds, "test/provider", {"fraction": None, "message": None})
    report = start(service, kinds, "test/report", {"fraction": None, "message": "x"})
    recorded = {
        job_id: JobJournalEntry.model_validate(row).recovery_action for job_id, row in rows(project).items()
    }
    assert recorded == {provider.job_id: PROVIDER_RECOVERY, report.job_id: None}


def test_a_kind_name_registers_once(tmp_path: Path) -> None:
    kinds = JobKinds()
    kinds.register(reporting_kind(tmp_path / "seen.json"))
    with pytest.raises(ValueError, match="already registered"):
        kinds.register(reporting_kind(tmp_path / "other.json"))


def test_a_kind_command_runs_without_a_shell(service: JobService, project: Path) -> None:
    seen = project / "seen.json"
    kinds = JobKinds()
    kinds.register(reporting_kind(seen))
    handle = start(service, kinds, "test/report", {"fraction": None, "message": "a; touch pwned"})
    assert finished(service, handle.job_id).status is JobStatus.succeeded
    assert json.loads(seen.read_text())["argv"] == ["a; touch pwned"]
    assert not (project / "pwned").exists()
    assert rows(project)[handle.job_id]["arguments"] == {
        "kind": "test/report",
        "arguments": {"fraction": None, "message": "a; touch pwned"},
    }


def test_an_executable_outside_the_registration_is_refused(
    service: JobService, project: Path, spawned: list[object]
) -> None:
    seen = project / "seen.json"
    kinds = JobKinds()
    kinds.register(reporting_kind(seen, executables=frozenset({"/usr/bin/true"})))
    with pytest.raises(ExecutableNotApproved) as refused:
        start(service, kinds, "test/report", {"fraction": None, "message": "x"})
    assert (refused.value.code, refused.value.executable) == ("jobs.executable_not_approved", sys.executable)
    assert nothing_started(service, project)
    assert not seen.exists()
    assert spawned == []


def test_a_provider_outside_the_registration_is_refused_and_never_started(
    service: JobService, project: Path
) -> None:
    launched: list[WorkLaunch] = []
    kinds = JobKinds()
    kinds.register(provider_kind(SyntheticWork("provider-z"), launched, declared="provider-z"))
    with pytest.raises(ProviderNotApproved) as refused:
        start(service, kinds, "test/provider", {"fraction": None, "message": None})
    assert (refused.value.code, refused.value.provider_id) == ("jobs.provider_not_approved", "provider-z")
    assert nothing_started(service, project)
    assert launched == []


def test_a_listed_provider_runs(service: JobService, project: Path) -> None:
    work = SyntheticWork("provider-a")
    launched: list[WorkLaunch] = []
    kinds = JobKinds()
    kinds.register(provider_kind(work, launched, declared="provider-a"))
    handle = start(service, kinds, "test/provider", {"fraction": None, "message": None})
    assert (handle.status, [launch.job_id for launch in launched]) == (JobStatus.running, [handle.job_id])
    work.status = 0
    assert finished(service, handle.job_id).status is JobStatus.succeeded


@pytest.mark.parametrize("cwd", [Path(".."), Path("/")])
def test_a_working_folder_outside_the_project_root_is_refused(
    service: JobService, project: Path, cwd: Path
) -> None:
    seen = project / "seen.json"
    kinds = JobKinds()
    kinds.register(reporting_kind(seen, cwd=cwd))
    with pytest.raises(ValueError, match="inside the project root"):
        start(service, kinds, "test/report", {"fraction": None, "message": "x"})
    assert nothing_started(service, project)
    assert not seen.exists()


def test_a_working_folder_inside_the_project_root_runs(service: JobService, project: Path) -> None:
    seen = project / "seen.json"
    (project / "work").mkdir()
    kinds = JobKinds()
    kinds.register(reporting_kind(seen, cwd=Path("work")))
    handle = start(service, kinds, "test/report", {"fraction": None, "message": "x"})
    assert finished(service, handle.job_id).status is JobStatus.succeeded
    assert json.loads(seen.read_text())["cwd"] == str((project / "work").resolve())


def test_a_variable_off_the_allowlist_does_not_reach_the_job(
    service: JobService, project: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("BENCHHAND_TEST_UNLISTED", "kept out")
    seen = project / "seen.json"
    kinds = JobKinds()
    factory_env = {
        "BENCHHAND_TEST_FACTORY": "kept out",
        "BENCHHAND_TEST_LISTED": "listed by the registration",
    }
    kinds.register(
        replace(reporting_kind(seen, env=factory_env), env_names=frozenset({"BENCHHAND_TEST_LISTED"}))
    )
    handle = start(service, kinds, "test/report", {"fraction": None, "message": "x"})
    assert finished(service, handle.job_id).status is JobStatus.succeeded
    env = json.loads(seen.read_text())["env"]
    assert "BENCHHAND_TEST_UNLISTED" not in env
    assert "BENCHHAND_TEST_FACTORY" not in env
    assert env["BENCHHAND_JOB_ID"] == handle.job_id
    assert env["BENCHHAND_TEST_LISTED"] == "listed by the registration"
    assert env.get("PATH") == os.environ.get("PATH")
    job_vars = {"BENCHHAND_JOB_ID", "BENCHHAND_JOB_RESULT", "BENCHHAND_TEST_LISTED"}
    # macOS adds __CF_USER_TEXT_ENCODING to every process it starts.
    assert set(env) - job_vars - INHERITED_ENVIRONMENT <= {"__CF_USER_TEXT_ENCODING"}
