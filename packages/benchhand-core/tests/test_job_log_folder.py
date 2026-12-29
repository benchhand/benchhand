# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The job logs folder, ``.benchhand/logs/jobs/`` (bead bhn-iwpkv): the service opens it from the project folder down
with no link followed before it starts a job, and holds the project to the folder the job started in for each write of
the job's end. A link at it, or a project moved while the job ran, ends in ``jobs.log_folder_refused`` or a job with no
kept result, and nothing is written where the link or the other folder is."""

from __future__ import annotations

import threading
from functools import partial
from pathlib import Path

import pytest
from benchhand_contracts.models.jobs.job_schema import JobStatus
from benchhand_core.jobs import JobService, JobStart, Refused, WorkSpec, start_job
from benchhand_core.jobs.finalise import FinishedJob
from benchhand_core.jobs.service import TERMINAL
from benchhand_core.tools.thread_work import start_thread
from job_support import EMPTY_RESULT, STARTUP_SECONDS, rows, wait_until

JOBS = ".benchhand/logs/jobs"


def thread_start(gate: threading.Event, finaliser: object = EMPTY_RESULT) -> JobStart:
    """A job whose work runs on a thread, waits for ``gate`` and returns an output."""

    def run(_work: object) -> partial[tuple[bytes | None, int]]:
        def body() -> tuple[bytes | None, int]:
            assert gate.wait(STARTUP_SECONDS)
            return b'{"answer": 42}', 0

        return body  # type: ignore[return-value]

    def launcher(launch: object) -> object:
        return start_thread(launch, run, "test-job")  # type: ignore[arg-type]

    return JobStart(
        tool="jobs.start",
        arguments={},
        spec=WorkSpec("test/thread", launcher),  # type: ignore[arg-type]
        finaliser=finaliser,  # type: ignore[arg-type]
    )


def swap_project(project: Path, tmp_path: Path, how: str) -> Path:
    """Move the project folder aside, and put another folder with its own ``.benchhand/logs/jobs`` at its path: a real
    folder, or a link to one. Returns the other folder."""
    project.rename(tmp_path / "moved")
    other = tmp_path / "other"
    (other / JOBS).mkdir(parents=True)
    if how == "link":
        project.symlink_to(other, target_is_directory=True)
    else:
        other.rename(project)
        other = project
    return other


def ended(service: JobService, job_id: str) -> JobStatus:
    assert wait_until(lambda: service.status(job_id).status in TERMINAL, STARTUP_SECONDS)
    return service.status(job_id).status


@pytest.mark.parametrize("place", [JOBS, ".benchhand/logs"])
def test_a_link_at_the_job_logs_folder_or_above_it_is_refused_and_the_sibling_stays_empty(
    project: Path, tmp_path: Path, service: JobService, place: str
) -> None:
    sibling = tmp_path / "sibling"
    sibling.mkdir()
    (project / place).parent.mkdir(parents=True, exist_ok=True)
    (project / place).symlink_to(sibling, target_is_directory=True)
    gate = threading.Event()

    outcome = start_job(service, thread_start(gate))

    assert isinstance(outcome, Refused), outcome
    assert (outcome.status.value, outcome.finding.code) == ("refused", "jobs.log_folder_refused")
    assert list(sibling.iterdir()) == []
    assert rows(project) == {}


def test_a_file_in_the_place_of_the_job_logs_folder_is_refused_and_keeps_its_bytes(
    project: Path, service: JobService
) -> None:
    (project / ".benchhand/logs").mkdir(parents=True)
    (project / JOBS).write_bytes(b"a file")

    outcome = start_job(service, thread_start(threading.Event()))

    assert isinstance(outcome, Refused), outcome
    assert outcome.finding.code == "jobs.log_folder_refused"
    assert (project / JOBS).read_bytes() == b"a file"


def test_a_job_in_a_real_job_logs_folder_writes_its_log_output_and_kept_result_there(
    project: Path, service: JobService
) -> None:
    gate = threading.Event()
    gate.set()

    outcome = start_job(service, thread_start(gate))

    assert not isinstance(outcome, Refused), outcome
    job_id = outcome.handle.job_id
    assert ended(service, job_id) is JobStatus.succeeded
    logs = project / JOBS
    assert sorted(each.name for each in logs.iterdir()) == [
        f"{job_id}.log",
        f"{job_id}.output.json",
        f"{job_id}.result.json",
    ]
    assert (logs / f"{job_id}.output.json").read_bytes() == b'{"answer": 42}'


@pytest.mark.parametrize("how", ["folder", "link"])
def test_a_project_moved_while_the_job_runs_gets_no_output_of_the_job(
    project: Path, tmp_path: Path, service: JobService, how: str
) -> None:
    gate = threading.Event()
    outcome = start_job(service, thread_start(gate))
    assert not isinstance(outcome, Refused), outcome
    other = swap_project(project, tmp_path, how)

    gate.set()

    assert ended(service, outcome.handle.job_id) is JobStatus.failed
    assert list((other / JOBS).iterdir()) == []


@pytest.mark.parametrize("how", ["folder", "link"])
def test_a_project_moved_before_the_job_is_finalised_gets_no_kept_result(
    project: Path, tmp_path: Path, service: JobService, how: str
) -> None:
    moved: list[Path] = []

    class Moving:
        def finalise(self, finished: FinishedJob) -> bytes:
            moved.append(swap_project(project, tmp_path, how))
            return b"{}"

    gate = threading.Event()
    gate.set()
    outcome = start_job(service, thread_start(gate, Moving()))
    assert not isinstance(outcome, Refused), outcome

    assert ended(service, outcome.handle.job_id) is JobStatus.succeeded
    [other] = moved
    assert list((other / JOBS).iterdir()) == []
    assert service.status(outcome.handle.job_id).error == (
        "the job's result was not kept: finalising it raised LogFolderRefused"
    )
