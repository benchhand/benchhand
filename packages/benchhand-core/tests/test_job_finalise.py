# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The finaliser seam of a job: FinishedJob, and the ResultFinaliser protocol that each start carries."""

from __future__ import annotations

import dataclasses
from pathlib import Path

import pytest
from benchhand_contracts.models.jobs.job_schema import JobStatus
from benchhand_core.jobs import JobSpec, JobStart
from benchhand_core.jobs.finalise import FinishedJob, ResultFinaliser


def _finished(status: JobStatus = JobStatus.succeeded, output: bytes | None = b"{}") -> FinishedJob:
    return FinishedJob(
        job_id="abc123def456", tool="jobs.start", arguments={"kind": "demo"}, status=status, output=output
    )


def test_finished_job_holds_what_the_finaliser_needs() -> None:
    finished = _finished(output=b'{"n": 1}')
    assert (finished.job_id, finished.tool, finished.arguments, finished.status, finished.output) == (
        "abc123def456",
        "jobs.start",
        {"kind": "demo"},
        JobStatus.succeeded,
        b'{"n": 1}',
    )
    with pytest.raises(dataclasses.FrozenInstanceError):
        finished.status = JobStatus.failed  # type: ignore[misc]


@pytest.mark.parametrize("status", [JobStatus.succeeded, JobStatus.failed, JobStatus.cancelled])
def test_finished_job_takes_each_final_status(status: JobStatus) -> None:
    assert _finished(status).status is status


@pytest.mark.parametrize("status", [JobStatus.interrupted, JobStatus.queued, JobStatus.running])
def test_finished_job_refuses_a_status_that_is_not_finalised(status: JobStatus) -> None:
    with pytest.raises(ValueError, match=status.value):
        _finished(status)


def test_job_start_carries_the_finaliser_it_is_given(tmp_path: Path) -> None:
    spec = JobSpec(kind="demo", argv=["true"], cwd=tmp_path)

    class Mine:
        def finalise(self, finished: FinishedJob) -> bytes:
            return b"{}"

    mine: ResultFinaliser = Mine()
    assert JobStart(tool="jobs.start", arguments={}, spec=spec, finaliser=mine).finaliser is mine


def test_job_start_has_no_default_finaliser(tmp_path: Path) -> None:
    spec = JobSpec(kind="demo", argv=["true"], cwd=tmp_path)
    with pytest.raises(TypeError, match="finaliser"):
        JobStart(tool="jobs.start", arguments={}, spec=spec)  # type: ignore[call-arg]
