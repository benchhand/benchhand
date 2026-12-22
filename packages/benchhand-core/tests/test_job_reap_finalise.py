# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""Finalising a job when the service reaps it (spec 004 FR-049, FR-051, FR-057): the start's finaliser is called
once with the finished job, its bytes are kept in a host-owned result file apart from the worker's output, and the
journal holds that file's path and sha256."""

from __future__ import annotations

import gc
import hashlib
import json
import signal
import subprocess
import sys
import textwrap
import weakref
from pathlib import Path

import pytest
from benchhand_contracts.models.jobs.job_schema import JobHandle, JobStatus
from benchhand_core.jobs import JobService, JobSpec, JobStart, WorkSpec
from benchhand_core.jobs import process as process_module
from benchhand_core.jobs import service as service_module
from benchhand_core.jobs.finalise import FinishedJob
from benchhand_core.middleware.digest import canonical_json
from conftest import Pids
from job_support import (
    EMPTY_RESULT,
    STARTUP_SECONDS,
    python,
    rows,
    running,
)
from wait_support import wait_until

WRITES_OUTPUT = "import os; open(os.environ['BENCHHAND_JOB_RESULT'], 'w').write('{\"answer\": 42}')"
ARGUMENTS = {"kind": "kernel/build", "idempotency_key": "build-1", "nested": {"depth": [1, 2]}}


class CountingFinaliser:
    """A finaliser that remembers every finished job it was handed and returns the RFC 8785 JSON of its status and
    output."""

    def __init__(self) -> None:
        self.finished: list[FinishedJob] = []
        self.returned: list[bytes] = []

    def finalise(self, finished: FinishedJob) -> bytes:
        self.finished.append(finished)
        output = None if finished.output is None else json.loads(finished.output)
        self.returned.append(canonical_json({"status": finished.status.value, "output": output}))
        return self.returned[-1]


class RaisingFinaliser:
    def finalise(self, finished: FinishedJob) -> bytes:
        raise RuntimeError("finaliser-said-this")


def start_of(code: str, finaliser: object, *, arguments: dict | None = None) -> JobStart:
    return JobStart(
        tool="jobs.start",
        arguments=ARGUMENTS if arguments is None else arguments,
        spec=JobSpec("kernel/build", python(code)),
        finaliser=finaliser,  # type: ignore[arg-type]  # the test finalisers meet ResultFinaliser
    )


def finished(service: JobService, job_id: str) -> JobHandle:
    wait_until(
        lambda: service.status(job_id).status in service_module.TERMINAL,
        STARTUP_SECONDS,
        what="service.status(job_id).status in service_module.TERMINAL",
    )
    return service.status(job_id)


def kept(project: Path, job_id: str) -> Path:
    return project.resolve() / ".benchhand" / "logs" / "jobs" / f"{job_id}.result.json"


def test_a_succeeded_job_is_finalised_with_its_call_and_output(service: JobService, project: Path) -> None:
    finaliser = CountingFinaliser()
    handle = finished(service, service.start(start_of(WRITES_OUTPUT, finaliser)).job_id)
    assert handle.status is JobStatus.succeeded
    [job] = finaliser.finished
    assert (job.job_id, job.tool, dict(job.arguments), job.status) == (
        handle.job_id,
        "jobs.start",
        ARGUMENTS,
        JobStatus.succeeded,
    )
    assert job.output == b'{"answer": 42}'


def test_the_kept_result_is_apart_from_the_output_and_its_digest_is_journaled(
    service: JobService, project: Path
) -> None:
    finaliser = CountingFinaliser()
    handle = finished(service, service.start(start_of(WRITES_OUTPUT, finaliser)).job_id)
    result = kept(project, handle.job_id)
    output = result.with_name(f"{handle.job_id}.output.json")
    assert output.read_bytes() == b'{"answer": 42}'  # the worker's output stays as it wrote it
    assert result.read_bytes() == finaliser.returned[0]
    assert json.loads(result.read_bytes()) == {"status": "succeeded", "output": {"answer": 42}}
    row = rows(project)[handle.job_id]
    assert row["resultPath"] == str(result)
    assert row["resultSha256"] == hashlib.sha256(result.read_bytes()).hexdigest()
    assert row["resultSha256"] == hashlib.sha256(finaliser.returned[0]).hexdigest()


def test_a_failed_worker_with_no_output_is_finalised_with_none(service: JobService, project: Path) -> None:
    finaliser = CountingFinaliser()
    handle = finished(service, service.start(start_of("raise SystemExit(3)", finaliser)).job_id)
    [job] = finaliser.finished
    assert (job.status, job.output) == (JobStatus.failed, None)
    assert json.loads(kept(project, handle.job_id).read_bytes()) == {"status": "failed", "output": None}
    assert rows(project)[handle.job_id]["error"] == "the job exited with status 3"


def test_a_cancelled_job_is_finalised(service: JobService, project: Path) -> None:
    finaliser = CountingFinaliser()
    handle = service.start(start_of("import time; time.sleep(60)", finaliser))
    cancelled = service.cancel(handle.job_id)
    assert cancelled.status is JobStatus.cancelled
    assert [(job.status, job.output) for job in finaliser.finished] == [(JobStatus.cancelled, None)]
    assert rows(project)[handle.job_id]["resultPath"] == str(kept(project, handle.job_id))


def test_a_job_is_finalised_once_however_often_it_is_reaped(service: JobService) -> None:
    finaliser = CountingFinaliser()
    handle = finished(service, service.start(start_of(WRITES_OUTPUT, finaliser)).job_id)
    service.reap()
    service.list_jobs()
    service.status(handle.job_id)
    service.cancel(handle.job_id)
    service.close()
    assert len(finaliser.finished) == 1


def test_a_reaped_job_lets_go_of_its_finaliser(service: JobService) -> None:
    """The finaliser, and whatever it caches, such as the chain finaliser's returned bytes, goes with its one call
    rather than living as long as the session."""
    finaliser = CountingFinaliser()
    held = weakref.ref(finaliser)
    handle = finished(service, service.start(start_of(WRITES_OUTPUT, finaliser)).job_id)
    assert handle.status is JobStatus.succeeded
    del finaliser
    gc.collect()
    assert held() is None


def test_a_reused_output_path_hands_the_next_job_no_earlier_output(
    service: JobService, project: Path
) -> None:
    target = project / "seal.json"
    finaliser = CountingFinaliser()
    for code in (WRITES_OUTPUT, "pass"):
        spec = JobSpec("version/seal", python(code), result_path=target)
        finished(service, service.start(JobStart("version.seal", {}, spec, finaliser=finaliser)).job_id)
    assert [job.output for job in finaliser.finished] == [b'{"answer": 42}', None]
    assert not target.exists()


def test_a_job_whose_owner_went_is_never_finalised(project: Path, pids: Pids) -> None:
    """A job left `running` by a service killed outright is never finalised: its finaliser went with the service,
    and a later service ends the row `interrupted` without one."""
    marker = project / "finalised"
    owner_code = textwrap.dedent(f"""
        import time
        from pathlib import Path
        from benchhand_core.jobs import JobService, JobSpec, JobStart

        class Marking:
            def finalise(self, finished):
                Path({str(marker)!r}).write_text(finished.status.value)
                return b"{{}}"

        service = JobService({str(project)!r})
        command = [{sys.executable!r}, "-c", "import time; time.sleep(600)"]
        handle = service.start(JobStart("jobs.start", {{}}, JobSpec("kernel/build", command), finaliser=Marking()))
        print(handle.job_id, flush=True)
        time.sleep(600)
    """)
    owner = subprocess.Popen([sys.executable, "-c", owner_code], stdout=subprocess.PIPE, text=True)
    assert owner.stdout is not None
    try:
        job_id = owner.stdout.readline().strip()
        supervisor = rows(project)[job_id]["process"]["pid"]
        pids.known += [owner.pid, supervisor]
        owner.send_signal(signal.SIGKILL)
    finally:
        owner.wait()
        owner.stdout.close()
    wait_until(lambda: not running(supervisor), STARTUP_SECONDS, what="not running(supervisor)")
    assert JobService(project).cancel(job_id).status is JobStatus.interrupted
    row = rows(project)[job_id]
    assert (row["resultPath"], row["resultSha256"]) == (None, None)
    assert not marker.exists()
    assert not kept(project, job_id).exists()


def test_a_finaliser_that_raises_leaves_the_final_status_and_names_only_its_type(
    service: JobService, project: Path
) -> None:
    handle = finished(service, service.start(start_of(WRITES_OUTPUT, RaisingFinaliser())).job_id)
    assert handle.status is JobStatus.succeeded
    row = rows(project)[handle.job_id]
    assert (row["status"], row["resultPath"], row["resultSha256"]) == ("succeeded", None, None)
    assert row["error"] == "the job's result was not kept: finalising it raised RuntimeError"
    assert "finaliser-said-this" not in json.dumps(row)
    assert not kept(project, handle.job_id).exists()


def test_a_failed_job_whose_finaliser_raises_keeps_its_own_error(service: JobService, project: Path) -> None:
    handle = finished(service, service.start(start_of("raise SystemExit(3)", RaisingFinaliser())).job_id)
    assert (handle.status, handle.error) == (
        JobStatus.failed,
        "the job exited with status 3; the job's result was not kept: finalising it raised RuntimeError",
    )


def test_output_and_a_result_over_the_cap_are_not_kept_but_the_digest_is(
    service: JobService, project: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(service_module, "RESULT_MAX_BYTES", 8)
    finaliser = CountingFinaliser()
    handle = finished(service, service.start(start_of(WRITES_OUTPUT, finaliser)).job_id)
    [job] = finaliser.finished
    assert job.output is None  # the worker's 14 bytes are over the cap, and so is what the finaliser returns
    row = rows(project)[handle.job_id]
    assert (row["resultPath"], row["resultSha256"]) == (
        None,
        hashlib.sha256(finaliser.returned[0]).hexdigest(),
    )
    assert not kept(project, handle.job_id).exists()


@pytest.mark.parametrize(
    "spec",
    [
        JobSpec("kernel/build", python("pass"), result_path=Path("mine.json")),
        WorkSpec("provider/request", lambda launch: pytest.fail("launched"), result_path=Path("mine.json")),
    ],
    ids=["command", "work"],
)
def test_a_jobs_start_kind_that_names_a_result_path_is_refused(
    service: JobService, project: Path, monkeypatch: pytest.MonkeyPatch, spec: JobSpec | WorkSpec
) -> None:
    spawned: list[object] = []
    monkeypatch.setattr(process_module, "SupervisedProcess", lambda *args, **kwargs: spawned.append(args))
    with pytest.raises(ValueError, match=f"{spec.kind} job can't choose its result path"):
        service.start(JobStart("jobs.start", {}, spec, finaliser=EMPTY_RESULT))
    assert (spawned, service.list_jobs(), rows(project)) == ([], [], {})


def test_an_output_path_inside_the_job_logs_folder_is_refused_and_deletes_nothing(
    service: JobService, project: Path
) -> None:
    first = finished(service, service.start(start_of(WRITES_OUTPUT, CountingFinaliser())).job_id)
    earlier = kept(project, first.job_id)
    assert earlier.is_file()
    spec = JobSpec("version/seal", python("pass"), result_path=earlier)
    with pytest.raises(ValueError, match="logs/jobs"):
        service.start(JobStart("version.seal", {}, spec, finaliser=CountingFinaliser()))  # type: ignore[arg-type]
    assert earlier.is_file()
    assert len(rows(project)) == 1
