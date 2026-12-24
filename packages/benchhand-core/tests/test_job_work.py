# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The JobWork seam (spec 004 FR-056, research R18): the service runs work through the protocol, and an
in-process work that is no command shares the one job lifecycle."""

from __future__ import annotations

import os
import sys
from collections.abc import Iterator
from pathlib import Path

import pytest
from benchhand_contracts.models.jobs.job_schema import JobStatus, ProcessIdentity
from benchhand_core.jobs import JobError, JobService, JobStart, JobWork, WorkLaunch, WorkSpec
from benchhand_core.jobs import service as service_module
from benchhand_core.jobs.database import JobsDatabaseFile
from benchhand_core.jobs.identity import process_identity
from benchhand_core.jobs.journal import JobJournal
from benchhand_core.jobs.process import BoundedLog, SupervisedProcess
from benchhand_core.jobs.staging import job_ended
from conftest import Pids
from job_support import EMPTY_RESULT, journal_row, rows

GRACE = 0.5
IN_PROCESS = ProcessIdentity(pid=os.getpid(), identity="an in-process work")


class SyntheticWork:
    """A work with no process of its own: the test decides when it is over, and what status it reports."""

    def __init__(
        self, identity: ProcessIdentity = IN_PROCESS, provider_id: str | None = "provider-a"
    ) -> None:
        self.identity = identity
        self.provider_id = provider_id
        self.status: int | None = None
        self.terminated_with: list[float] = []

    def finish(self, status: int) -> None:
        self.status = status

    def exited(self) -> bool:
        return self.status is not None

    def accept_cancel(self) -> bool:
        return not self.exited()

    def terminate(self, grace_seconds: float) -> int:
        self.terminated_with.append(grace_seconds)
        if self.status is None:
            self.status = 1  # stopped from outside: a failure
        return self.status


def start_of(work: JobWork, kind: str = "provider/request") -> JobStart:
    return JobStart(
        tool="jobs.start", arguments={}, spec=WorkSpec(kind, lambda launch: work), finaliser=EMPTY_RESULT
    )


@pytest.fixture
def jobs(project: Path) -> Iterator[JobService]:
    with JobService(project, grace_seconds=GRACE) as service:
        yield service


def test_exited_of_the_work_decides_that_the_job_is_done(jobs: JobService, project: Path) -> None:
    work = SyntheticWork()
    handle = jobs.start(start_of(work))
    assert handle.status is JobStatus.running
    assert jobs.status(handle.job_id).status is JobStatus.running  # nothing ended it
    assert work.terminated_with == []
    assert rows(project)[handle.job_id]["process"] == {"pid": IN_PROCESS.pid, "identity": IN_PROCESS.identity}
    work.finish(0)
    assert jobs.status(handle.job_id).status is JobStatus.succeeded


def test_cancel_calls_terminate_with_the_grace_period(jobs: JobService) -> None:
    work = SyntheticWork()
    handle = jobs.start(start_of(work))
    cancelled = jobs.cancel(handle.job_id)
    assert work.terminated_with == [GRACE]
    assert cancelled.status is JobStatus.cancelled


@pytest.mark.parametrize(
    ("status", "expected", "error"),
    [(0, JobStatus.succeeded, None), (1, JobStatus.failed, "the job exited with status 1")],
)
def test_the_exit_status_of_the_work_decides_the_outcome(
    jobs: JobService, status: int, expected: JobStatus, error: str | None
) -> None:
    work = SyntheticWork()
    handle = jobs.start(start_of(work))
    work.finish(status)
    ended = jobs.status(handle.job_id)
    assert (ended.status, ended.exit_code, ended.error) == (expected, status, error)


def test_the_provider_id_is_read_through_the_protocol(project: Path, tmp_path: Path) -> None:
    work: JobWork = SyntheticWork(provider_id="provider-a")
    assert work.provider_id == "provider-a"
    with (tmp_path / "log").open("ab") as log:
        supervised: JobWork = SupervisedProcess(
            [sys.executable, "-c", "pass"],
            cwd=project,
            env=dict(os.environ),
            output=BoundedLog(log),
            grace_seconds=GRACE,
        )
        try:
            assert supervised.provider_id is None
            assert supervised.identity.identity == process_identity(supervised.identity.pid)
        finally:
            supervised.terminate(GRACE)


def test_the_work_is_built_after_the_queued_row_is_committed(jobs: JobService, project: Path) -> None:
    """FR-050: the launcher sees the committed `queued` row, and its failure fails the job as a launch failure."""
    seen: list[dict[str, object]] = []

    def launch(launch: WorkLaunch) -> JobWork:
        seen.append(rows(project)[launch.job_id])
        assert launch.grace_seconds == GRACE
        raise FileNotFoundError("no provider")

    with pytest.raises(FileNotFoundError):
        jobs.start(JobStart("jobs.start", {}, WorkSpec("provider/request", launch), finaliser=EMPTY_RESULT))
    [row] = seen
    assert (row["status"], row["process"]) == ("queued", None)
    [failed] = rows(project).values()
    assert (failed["status"], failed["error"]) == ("failed", service_module.LAUNCH_FAILED)


def test_two_jobs_that_share_an_identity_are_started_and_stopped_one_by_one(
    jobs: JobService, project: Path, pids: Pids
) -> None:
    resident = pids.sleeper()
    identity = ProcessIdentity(pid=resident.pid, identity=process_identity(resident.pid) or "")
    first, second = SyntheticWork(identity), SyntheticWork(identity)
    one = jobs.start(start_of(first))
    two = jobs.start(start_of(second))
    assert rows(project)[one.job_id]["process"] == rows(project)[two.job_id]["process"]
    first.finish(0)
    assert jobs.status(one.job_id).status is JobStatus.succeeded
    assert jobs.status(two.job_id).status is JobStatus.running
    assert jobs.cancel(two.job_id).status is JobStatus.cancelled
    assert second.terminated_with == [GRACE]
    assert resident.poll() is None  # the shared identity was never signalled


def test_jobs_that_share_an_identity_are_judged_separately_after_a_restart(project: Path, pids: Pids) -> None:
    """The rows of two jobs name one live process. Each is judged by its own owner, and neither signals it."""
    resident = pids.sleeper()
    shared = {"pid": resident.pid, "identity": process_identity(resident.pid)}
    live_owner = pids.sleeper()
    journal_row(
        project,
        pids,
        "shared000001",
        process=shared,
        owner={"pid": live_owner.pid, "identity": process_identity(live_owner.pid)},
    )
    journal_row(project, pids, "shared000002", process=shared)  # its owner ended
    restarted = JobService(project, grace_seconds=GRACE)
    assert restarted.start_report.interrupted == ("shared000002",)
    with pytest.raises(JobError, match="owned by process"):
        restarted.cancel("shared000001")
    assert restarted.cancel("shared000002").status is JobStatus.interrupted
    assert resident.poll() is None
    assert {job_id: row["status"] for job_id, row in rows(project).items()} == {
        "shared000001": "running",
        "shared000002": "interrupted",
    }


def test_the_service_names_no_process_type() -> None:
    folder = Path(service_module.__file__).parent
    for name in ("service", "service_journal", "service_lifecycle", "service_reads", "specs", "kept_output"):
        assert "SupervisedProcess" not in (folder / f"{name}.py").read_text(), name


class TerminateFails(SyntheticWork):
    """A work whose `terminate` raises every time, whether or not it is over."""

    def terminate(self, grace_seconds: float) -> int:
        self.terminated_with.append(grace_seconds)
        raise RuntimeError("the provider connection is gone")


def test_a_terminate_that_raises_on_ended_work_fails_that_job_and_spares_the_others(
    jobs: JobService, project: Path
) -> None:
    broken, healthy = TerminateFails(), SyntheticWork()
    one = jobs.start(start_of(broken))
    two = jobs.start(start_of(healthy))
    broken.finish(0)
    healthy.finish(0)
    handles = {handle.job_id: handle for handle in jobs.list_jobs()}
    failed = handles[one.job_id]
    assert failed.status is JobStatus.failed
    assert "terminate raised RuntimeError" in (failed.error or "")
    assert "connection is gone" not in (failed.error or "")  # the exception's text stays out of the record
    assert handles[two.job_id].status is JobStatus.succeeded
    assert {row["status"] for row in rows(project).values()} == {"failed", "succeeded"}


def test_live_work_whose_terminate_raises_stays_tracked_until_it_ends_and_its_cancel_still_counts(
    jobs: JobService,
) -> None:
    work = TerminateFails()
    handle = jobs.start(start_of(work))
    with pytest.raises(RuntimeError, match="connection is gone"):
        jobs.cancel(handle.job_id)
    assert jobs.status(handle.job_id).status is JobStatus.running  # still tracked for the next reap
    work.finish(0)
    ended = jobs.status(handle.job_id)
    assert (
        ended.status is JobStatus.cancelled
    )  # the service accepted the cancel; the work's own end came after
    assert "terminate raised RuntimeError" in (ended.error or "")


class RaisesOnce(SyntheticWork):
    """A work whose first `terminate` raises while it still runs, as a stop that timed out does."""

    def __init__(self) -> None:
        super().__init__()
        self.raised = False

    def terminate(self, grace_seconds: float) -> int:
        if not self.raised:
            self.raised = True
            raise RuntimeError("the stop timed out")
        return super().terminate(grace_seconds)


def test_live_work_whose_terminate_raised_on_a_cancel_ends_cancelled_at_the_reap_that_reads_its_status(
    jobs: JobService,
) -> None:
    work = RaisesOnce()
    handle = jobs.start(start_of(work))
    with pytest.raises(RuntimeError, match="timed out"):
        jobs.cancel(handle.job_id)
    work.finish(0)
    ended = jobs.status(handle.job_id)
    assert (ended.status, ended.exit_code) == (JobStatus.cancelled, 0)


class StopsThenRaises(SyntheticWork):
    """A work whose `terminate` stops it, then raises while reading its exit status."""

    def terminate(self, grace_seconds: float) -> int:
        self.terminated_with.append(grace_seconds)
        self.finish(0)
        raise RuntimeError("the status read failed")


def test_work_that_a_failing_terminate_stopped_is_ended_once_at_close_as_cancelled(project: Path) -> None:
    work = StopsThenRaises()
    jobs = JobService(project, grace_seconds=GRACE)
    handle = jobs.start(start_of(work))
    jobs.close()
    assert rows(project)[handle.job_id]["status"] == "cancelled"  # the close stopped it
    assert work.terminated_with == [GRACE]


class IdentityFails(SyntheticWork):
    """A work started by its launcher whose identity can't be read."""

    @property  # type: ignore[override]
    def identity(self) -> ProcessIdentity:
        raise OSError("the identity can't be read")

    @identity.setter
    def identity(self, value: ProcessIdentity) -> None:
        pass


def test_work_whose_identity_read_fails_after_the_launch_is_stopped(jobs: JobService, project: Path) -> None:
    work = IdentityFails()
    with pytest.raises(OSError, match="identity"):
        jobs.start(start_of(work))
    assert work.terminated_with == [GRACE]
    [row] = rows(project).values()
    assert (row["status"], row["error"]) == ("failed", service_module.LAUNCH_FAILED)
    assert [handle.status for handle in jobs.list_jobs()] == [JobStatus.failed]


class UnstoppedSupervisor(SyntheticWork):
    """A real supervisor's work whose stop raises and leaves it running, as a stop that timed out does."""

    def __init__(self, supervisor: SupervisedProcess) -> None:
        super().__init__(supervisor.identity, provider_id=None)

    def terminate(self, grace_seconds: float) -> int:
        self.terminated_with.append(grace_seconds)
        raise RuntimeError("the stop timed out")


def test_a_failed_launch_whose_stop_raised_names_its_supervisor_so_a_seal_waits_for_it(
    jobs: JobService, project: Path, tmp_path: Path
) -> None:
    """Review r1 of #608, P2: a launch that fails after its work started, whose stop raised, can't confirm the work
    ended. Its failed row names the supervisor, and the seal's question (`job_ended`) answers live until that
    supervisor is gone."""
    supervisor = SupervisedProcess(
        [sys.executable, "-c", "import time; time.sleep(600)"],
        cwd=tmp_path,
        env=os.environ,
        output=None,
        grace_seconds=1,
    )
    try:
        work = UnstoppedSupervisor(supervisor)

        def launch(launch: WorkLaunch) -> JobWork:
            os.close(launch.log.file.fileno())  # the log's close then fails, after the work started
            return work

        with pytest.raises(OSError):
            jobs.start(
                JobStart("jobs.start", {}, WorkSpec("provider/request", launch), finaliser=EMPTY_RESULT)
            )
        [(job_id, row)] = rows(project).items()
        assert (row["status"], row["error"]) == ("failed", service_module.LAUNCH_FAILED)
        assert row["process"] == supervisor.identity.model_dump(mode="json")
        journal = JobJournal(JobsDatabaseFile(project))
        try:
            assert job_ended(journal, job_id) is False
            supervisor.terminate()
            assert job_ended(journal, job_id) is True
        finally:
            journal.close()
    finally:
        supervisor.terminate()


def test_work_whose_log_fails_to_close_after_the_launch_is_stopped(jobs: JobService, project: Path) -> None:
    work = SyntheticWork()

    def launch(launch: WorkLaunch) -> JobWork:
        launch.log.file.write(b"buffered, flushed when the service closes the log")
        os.close(launch.log.file.fileno())  # the flush on close then fails
        return work

    with pytest.raises(OSError):
        jobs.start(JobStart("jobs.start", {}, WorkSpec("provider/request", launch), finaliser=EMPTY_RESULT))
    assert work.terminated_with == [GRACE]
    [row] = rows(project).values()
    assert (row["status"], row["error"]) == ("failed", service_module.LAUNCH_FAILED)
