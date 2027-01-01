# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The job logs folder, ``.benchhand/logs/jobs/`` (bead bhn-iwpkv): a link at it, a link above it or a file in its place
is ``jobs.log_folder_refused`` with no row and nothing written, and a plain folder still runs a job."""

from __future__ import annotations

import json
import threading
from functools import partial
from pathlib import Path

import pytest
from benchhand_contracts.models.jobs.job_schema import JobStatus
from benchhand_core.jobs import JobService, JobStart, Refused, WorkSpec, start_job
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


def _failing_start(body: object) -> JobStart:
    """A job whose work on a thread runs ``body`` at once."""

    def launcher(launch: object) -> object:
        return start_thread(launch, lambda _work: body, "test-job")  # type: ignore[arg-type]

    return JobStart(
        tool="jobs.start",
        arguments={},
        spec=WorkSpec("test/thread", launcher),  # type: ignore[arg-type]
        finaliser=EMPTY_RESULT,  # type: ignore[arg-type]
    )


def _refused_findings() -> tuple[bytes | None, int]:
    finding = {
        "code": "infra.provider.manifest_changed",
        "severity": "error",
        "message": "the manifest changed",
    }
    note = {"code": "build.note", "severity": "info", "message": "a note"}
    return json.dumps({"findings": [finding, note]}).encode(), 1


def _raises() -> tuple[bytes | None, int]:
    raise RuntimeError("the work broke")


@pytest.mark.parametrize(
    ("body", "line"),
    [
        (_refused_findings, "benchhand: infra.provider.manifest_changed: the manifest changed\n"),
        (_raises, "benchhand: the job failed: RuntimeError: the work broke\n"),
    ],
)
def test_a_failed_thread_job_writes_why_it_failed_to_its_log(
    project: Path, service: JobService, body: object, line: str
) -> None:
    """Bead bhn-krsec: the owner's M5 build job failed with an empty log. A thread's work that fails writes each
    error finding of its output, or what it raised, to the job's log; a finding that isn't an error isn't logged."""
    outcome = start_job(service, _failing_start(body))

    assert not isinstance(outcome, Refused), outcome
    job_id = outcome.handle.job_id
    assert ended(service, job_id) is JobStatus.failed
    assert (project / JOBS / f"{job_id}.log").read_text(encoding="utf-8") == line
