# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The job service's storage limits within one session (spec 004 FR-049, FR-055): a worker output over the fixed
result cap fails the job and reaches the finaliser as none, and the journal's row and age limits are applied again
after each final write, deleting the pruned rows' files."""

from __future__ import annotations

import contextlib
import itertools
import json
from datetime import UTC, datetime, timedelta, tzinfo
from functools import partial
from pathlib import Path
from types import TracebackType
from typing import Any

import pytest
from benchhand_contracts.models.jobs.job_schema import JobSettings, JobStatus
from benchhand_core.jobs import (
    Answered,
    Delivered,
    JobService,
    JobSpec,
    JobStart,
    JobWork,
    WorkLaunch,
    WorkSpec,
    cancel_job,
    job_result,
    job_status,
)
from benchhand_core.jobs import journal as journal_module
from benchhand_core.jobs import service as service_module
from benchhand_core.jobs.finalise import FinishedJob
from benchhand_core.jobs.journal import JobJournal, JournalBusy, Pruning
from benchhand_core.jobs.keys import IDEMPOTENCY_KEY_FIELD
from benchhand_core.jobs.limits import RESULT_MAX_BYTES
from benchhand_core.middleware.digest import arguments_digest, canonical_json
from conftest import Pids
from job_support import EMPTY_RESULT, STARTUP_SECONDS, WAIT_PRELUDE, journal_row, python, rows, wait_until

WRITES_OUTPUT = "import os; open(os.environ['BENCHHAND_JOB_RESULT'], 'w').write('{\"answer\": 42}')"
OVER_CAP = f"import os; open(os.environ['BENCHHAND_JOB_RESULT'], 'wb').write(b'7' * {RESULT_MAX_BYTES + 1})"
OVER_CAP_NOTE = f"the job's output was over the fixed {RESULT_MAX_BYTES}-byte result cap, so it wasn't read"


class RecordingFinaliser:
    """A finaliser that keeps the final status and output as JSON, remembering each finished job it was handed and
    the bytes it returned."""

    def __init__(self) -> None:
        self.finished: list[FinishedJob] = []
        self.returned: list[bytes] = []

    def finalise(self, finished: FinishedJob) -> bytes:
        self.finished.append(finished)
        output = None if finished.output is None else finished.output.decode()
        kept = {"status": finished.status.value, "output": output}
        self.returned.append(json.dumps(kept, sort_keys=True, separators=(",", ":")).encode())
        return self.returned[-1]


def clock(offset: timedelta = timedelta(0), tick: timedelta = timedelta(0)) -> type[datetime]:
    """A stand-in for a jobs module's `datetime`: the real time plus `offset`, and `tick` further on at each reading,
    so jobs finished one after another are each older than the next."""
    readings = itertools.count(1)

    class Clock(datetime):
        @classmethod
        def now(cls, tz: tzinfo | None = None) -> datetime:
            return datetime.now(tz) + offset + tick * next(readings)

    return Clock


def start_of(code: str, finaliser: object | None = None) -> JobStart:
    return JobStart(
        tool="jobs.start",
        arguments={},
        spec=JobSpec("kernel/build", python(code)),
        finaliser=finaliser or EMPTY_RESULT,  # type: ignore[arg-type]  # the test finaliser meets ResultFinaliser
    )


def run_to_end(service: JobService, code: str, finaliser: object | None = None) -> str:
    job_id = service.start(start_of(code, finaliser)).job_id
    assert wait_until(lambda: service.status(job_id).status in service_module.TERMINAL, STARTUP_SECONDS)
    return job_id


def job_files(project: Path, job_id: str) -> list[Path]:
    logs = project.resolve() / ".benchhand" / "logs" / "jobs"
    return [logs / f"{job_id}{suffix}" for suffix in (".log", ".output.json", ".result.json")]


def capped(monkeypatch: pytest.MonkeyPatch, **limits: int) -> None:
    monkeypatch.setattr(service_module, "JobJournal", partial(JobJournal, settings=JobSettings(**limits)))


# -- a worker output over the result cap ---------------------------------------------------------------------------


def test_an_output_over_the_cap_fails_a_job_that_exited_0_and_is_finalised_once_with_none(
    service: JobService,
) -> None:
    finaliser = RecordingFinaliser()
    job_id = run_to_end(service, OVER_CAP, finaliser)
    handle = service.status(job_id)
    assert (handle.status, handle.exit_code, handle.error) == (JobStatus.failed, 0, OVER_CAP_NOTE)
    service.reap()
    [job] = finaliser.finished
    assert (job.status, job.output) == (JobStatus.failed, None)
    outcome = job_result(service, job_id)
    assert isinstance(outcome, Delivered), outcome
    assert canonical_json(outcome.payload.result) == finaliser.returned[0]


def test_an_output_over_the_cap_of_a_failed_job_keeps_its_own_error_first(service: JobService) -> None:
    finaliser = RecordingFinaliser()
    job_id = run_to_end(service, OVER_CAP + "; raise SystemExit(3)", finaliser)
    handle = service.status(job_id)
    assert (handle.status, handle.error) == (
        JobStatus.failed,
        f"the job exited with status 3; {OVER_CAP_NOTE}",
    )
    [job] = finaliser.finished
    assert job.output is None


# -- pruning after each final write --------------------------------------------------------------------------------


def test_the_row_cap_holds_within_a_session_and_the_pruned_rows_files_go(
    project: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    capped(monkeypatch, journal_max_rows=5)
    monkeypatch.setattr(service_module, "datetime", clock(tick=timedelta(seconds=1)))
    with JobService(project, grace_seconds=0.5) as service:
        finished = [run_to_end(service, WRITES_OUTPUT) for _ in range(8)]
        assert set(rows(project)) == set(finished[3:])
        assert not any(path.exists() for job_id in finished[:3] for path in job_files(project, job_id))
        assert all(path.exists() for job_id in finished[3:] for path in job_files(project, job_id))


def test_a_row_that_passes_the_retention_during_a_session_is_pruned_at_the_next_final_write(
    project: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    with JobService(project, grace_seconds=0.5) as service:
        first = run_to_end(service, WRITES_OUTPUT)
        a_month_on = clock(offset=timedelta(days=JobSettings().journal_retention_days + 1))
        monkeypatch.setattr(service_module, "datetime", a_month_on)
        monkeypatch.setattr(journal_module, "datetime", a_month_on)
        assert set(rows(project)) == {first}  # nothing is pruned before a final write
        second = run_to_end(service, WRITES_OUTPUT)
        assert set(rows(project)) == {second}
        assert not any(path.exists() for path in job_files(project, first))


def test_a_running_job_takes_no_place_under_the_row_cap_and_is_never_pruned(
    project: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    capped(monkeypatch, journal_max_rows=2)
    monkeypatch.setattr(service_module, "datetime", clock(tick=timedelta(seconds=1)))
    with JobService(project, grace_seconds=0.5) as service:
        # A job that runs until the service ends it: the cap must not count it, and nothing waits on the sleep.
        running = service.start(start_of("import time; time.sleep(600)")).job_id
        assert wait_until(lambda: service.status(running).status is JobStatus.running, STARTUP_SECONDS)
        done = [run_to_end(service, WRITES_OUTPUT) for _ in range(3)]
        kept = rows(project)
        assert set(kept) == {running, *done[1:]}  # the cap of two counts the finished rows only
        assert kept[running]["status"] == "running"
        assert all(path.exists() for job_id in done[1:] for path in job_files(project, job_id))
        assert not any(path.exists() for path in job_files(project, done[0]))
        assert job_files(project, running)[0].exists()  # its log


def frozen_with_ids(monkeypatch: pytest.MonkeyPatch, *job_ids: str) -> None:
    """Freeze the service's clock, so every job finishes in the same second, and hand out `job_ids` in order."""
    moment = datetime.now(UTC)

    class Frozen(datetime):
        @classmethod
        def now(cls, tz: tzinfo | None = None) -> datetime:
            return moment.astimezone(tz)

    monkeypatch.setattr(service_module, "datetime", Frozen)
    ids = iter(job_ids)
    monkeypatch.setattr(JobService, "_new_job_id", lambda _self: next(ids))


def test_a_tie_of_finished_at_keeps_the_job_that_finished_last(
    project: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Two jobs finish in the same second, and the id of the one that finishes last sorts first: the cap of one
    keeps it, by the order the rows turned final, not by id."""
    capped(monkeypatch, journal_max_rows=1)
    frozen_with_ids(monkeypatch, "b00000000001", "a00000000002")
    with JobService(project, grace_seconds=0.5) as service:
        first = run_to_end(service, WRITES_OUTPUT)
        last = run_to_end(service, WRITES_OUTPUT)
        assert (first, last) == ("b00000000001", "a00000000002")
        assert set(rows(project)) == {last}
        assert isinstance(job_result(service, last), Delivered)
        assert not any(path.exists() for path in job_files(project, first))


def test_a_tie_of_finished_at_is_broken_by_finish_order_not_start_order(
    project: Path, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """Three jobs finish in the same second, the one started first finishing last with the lowest id: the cap of two
    keeps the two that finished last."""
    capped(monkeypatch, journal_max_rows=2)
    frozen_with_ids(monkeypatch, "a00000000001", "c00000000002", "b00000000003")
    release = tmp_path / "release"
    waits = WAIT_PRELUDE + (
        f"import pathlib\nwait_until(lambda: pathlib.Path({str(release)!r}).exists(), 120, what='the test to release it')\n"
    )
    with JobService(project, grace_seconds=0.5) as service:
        last = service.start(start_of(waits + WRITES_OUTPUT)).job_id
        assert wait_until(lambda: service.status(last).status is JobStatus.running, STARTUP_SECONDS)
        first, second = (run_to_end(service, WRITES_OUTPUT) for _ in range(2))
        assert (
            service.status(last).status is JobStatus.running
        )  # the job started first is still running: it ends last
        release.touch()
        assert wait_until(lambda: service.status(last).status in service_module.TERMINAL, STARTUP_SECONDS)
        assert set(rows(project)) == {second, last}
        assert not any(path.exists() for path in job_files(project, first))


def test_repeated_launch_failures_stay_within_the_row_cap(
    project: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    capped(monkeypatch, journal_max_rows=2)
    launched: list[str] = []

    def launch(launch: WorkLaunch) -> JobWork:
        launched.append(launch.job_id)
        raise FileNotFoundError("no provider")

    with JobService(project, grace_seconds=0.5) as service:
        for _ in range(4):
            with pytest.raises(FileNotFoundError):
                service.start(
                    JobStart("jobs.start", {}, WorkSpec("provider/request", launch), finaliser=EMPTY_RESULT)
                )
        kept = rows(project)
    assert set(kept) == set(launched[2:])
    assert all(row["error"] == service_module.LAUNCH_FAILED for row in kept.values())
    assert not any(path.exists() for job_id in launched[:2] for path in job_files(project, job_id))


def test_startup_prunes_after_it_writes_the_abandoned_rows_interrupted_and_deletes_the_files_of_every_pruned_job(
    project: Path, monkeypatch: pytest.MonkeyPatch, pids: Pids
) -> None:
    capped(monkeypatch, journal_max_rows=2)
    with JobService(project, grace_seconds=0.5) as service:
        finished = [run_to_end(service, WRITES_OUTPUT) for _ in range(2)]
    assert all(path.exists() for job_id in finished for path in job_files(project, job_id))
    assert journal_row(project, pids)["status"] == "running"  # its owner ended
    capped(monkeypatch, journal_max_rows=1)
    with JobService(project, grace_seconds=0.5) as service:
        assert service.start_report.interrupted == ("stale0000001",)
        assert set(service.start_report.pruned) == set(finished)
    assert set(rows(project)) == {"stale0000001"}
    assert not any(path.exists() for job_id in finished for path in job_files(project, job_id))


def test_a_status_ask_that_writes_a_row_interrupted_prunes_to_the_row_cap(
    project: Path, monkeypatch: pytest.MonkeyPatch, pids: Pids
) -> None:
    capped(monkeypatch, journal_max_rows=1)
    with JobService(project, grace_seconds=0.5) as service:
        run_to_end(service, WRITES_OUTPUT)
        journal_row(project, pids)  # another service's job, its owner ended after this service started
        assert service.status("stale0000001").status is JobStatus.interrupted
        assert set(rows(project)) == {"stale0000001"}  # pruned in the same operation (FR-055), no later call


@pytest.mark.parametrize("ask", ["kept_result", "cancel"])
def test_a_judging_ask_on_an_idle_service_prunes_in_the_same_operation(
    project: Path, monkeypatch: pytest.MonkeyPatch, pids: Pids, ask: str
) -> None:
    """#308 r3 delta: FR-055 prunes after each final write, so a lookup or cancel that writes a row `interrupted`
    prunes before it returns, with no later call to carry it."""
    capped(monkeypatch, journal_max_rows=1)
    with JobService(project, grace_seconds=0.5) as service:
        run_to_end(service, WRITES_OUTPUT)
        journal_row(project, pids)
        with contextlib.suppress(Exception):  # kept_result has no result to serve; the judging is what counts
            getattr(service, ask)("stale0000001")
        kept = rows(project)
        assert set(kept) == {"stale0000001"}
        assert kept["stale0000001"]["status"] == "interrupted"


@pytest.mark.parametrize("operation", [job_status, cancel_job])
def test_the_public_reply_of_a_row_the_prune_evicts_keeps_its_interrupted_answer(
    project: Path, monkeypatch: pytest.MonkeyPatch, pids: Pids, operation: Any
) -> None:
    """#308 r3 delta 2: the handle and the rerun action come from one judged entry, so a prune that evicts the row
    right after judging it (here a clock that went back, so the row sorts oldest) can't turn the reply unknown."""
    capped(monkeypatch, journal_max_rows=1)
    with JobService(project, grace_seconds=0.5) as service:
        monkeypatch.setattr(service_module, "datetime", clock(offset=timedelta(hours=1)))
        run_to_end(service, WRITES_OUTPUT)
        monkeypatch.setattr(service_module, "datetime", datetime)
        journal_row(project, pids)
        outcome = operation(service, "stale0000001")
        assert "stale0000001" not in rows(project)  # the prune did evict it
        assert isinstance(outcome, Answered), outcome
        assert outcome.handle.status is JobStatus.interrupted
        assert outcome.rerun_call is not None


def test_a_claim_takeover_that_writes_the_old_holder_interrupted_prunes_to_the_row_cap(
    project: Path, monkeypatch: pytest.MonkeyPatch, pids: Pids
) -> None:
    capped(monkeypatch, journal_max_rows=1)
    arguments: dict[str, Any] = {IDEMPOTENCY_KEY_FIELD: "build:1"}
    keyed = JobStart(
        "jobs.start",
        arguments,
        JobSpec("kernel/build", python("import time; time.sleep(600)")),  # runs until the service ends it
        finaliser=EMPTY_RESULT,
    )
    with JobService(project, grace_seconds=0.5) as service:
        finished = run_to_end(service, WRITES_OUTPUT)
        journal_row(
            project,
            pids,
            tool="jobs.start",
            arguments=arguments,
            idempotencyKey="build:1",
            inputsDigest=arguments_digest(arguments, IDEMPOTENCY_KEY_FIELD),
        )
        fresh = service.start(keyed).job_id
        kept = rows(project)
        assert set(kept) == {"stale0000001", fresh}
        assert kept["stale0000001"]["status"] == "interrupted"
        assert not any(path.exists() for path in job_files(project, finished))


def test_a_prune_that_finds_the_writer_busy_stays_due_and_the_next_call_prunes(
    project: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    capped(monkeypatch, journal_max_rows=1)
    monkeypatch.setattr(service_module, "datetime", clock(tick=timedelta(seconds=1)))
    prune = JobJournal.prune
    busy: list[bool] = []

    def busy_once(journal: JobJournal) -> Pruning:
        if not busy:
            busy.append(True)
            raise JournalBusy()
        return prune(journal)

    with JobService(project, grace_seconds=0.5) as service:
        first = run_to_end(service, WRITES_OUTPUT)
        monkeypatch.setattr(JobJournal, "prune", busy_once)
        second = run_to_end(service, WRITES_OUTPUT)  # its final write's prune finds the writer busy
        assert busy and set(rows(project)) == {first, second}
        service.status(second)
        assert set(rows(project)) == {second}
        assert not any(path.exists() for path in job_files(project, first))


# -- the bounded read of a worker output ---------------------------------------------------------------------------


class ReadSpy:
    """Stands in for the service module's `open`, recording the size of each read of a file it opened, and growing
    the file by `grow` bytes just before the read, after the service's fstat."""

    def __init__(self, path: Path, grow: int = 0) -> None:
        self.path = path
        self.grow = grow
        self.reads: list[int] = []

    def __call__(self, *args: Any, **kwargs: Any) -> Any:
        stream = open(*args, **kwargs)  # noqa: SIM115 - the caller's with block closes it
        spy = self

        class Spied:
            def __enter__(self) -> Spied:
                stream.__enter__()
                return self

            def __exit__(
                self,
                exc_type: type[BaseException] | None,
                exc: BaseException | None,
                traceback: TracebackType | None,
            ) -> None:
                stream.__exit__(exc_type, exc, traceback)

            def fileno(self) -> int:
                return stream.fileno()

            def read(self, size: int = -1) -> bytes:
                spy.reads.append(size)
                with spy.path.open("ab") as growing:
                    growing.write(b"7" * spy.grow)
                return stream.read(size)

        return Spied()


def test_a_worker_output_already_over_the_cap_is_not_read(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    output = tmp_path / "output.json"
    output.write_bytes(b"7" * (RESULT_MAX_BYTES + 1))
    spy = ReadSpy(output)
    monkeypatch.setattr(service_module, "open", spy, raising=False)
    with pytest.raises(service_module._OutputOverCap):
        service_module._worker_output(output)
    assert spy.reads == []


def test_a_worker_output_that_grows_past_the_cap_after_its_fstat_is_read_to_one_byte_over(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    output = tmp_path / "output.json"
    output.write_bytes(b"7" * RESULT_MAX_BYTES)
    spy = ReadSpy(output, grow=RESULT_MAX_BYTES)
    monkeypatch.setattr(service_module, "open", spy, raising=False)
    with pytest.raises(service_module._OutputOverCap):
        service_module._worker_output(output)
    assert spy.reads == [RESULT_MAX_BYTES + 1]


def test_a_pruned_rows_link_is_skipped_and_a_failed_delete_never_fails_the_prune(
    project: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    capped(monkeypatch, journal_max_rows=1)
    monkeypatch.setattr(service_module, "datetime", clock(tick=timedelta(seconds=1)))
    elsewhere = project / "elsewhere.json"
    elsewhere.write_text("the user's")
    with JobService(project, grace_seconds=0.5) as service:
        first = run_to_end(service, WRITES_OUTPUT)
        log, output, result = job_files(project, first)
        output.unlink()
        output.symlink_to(elsewhere)
        result.unlink()
        result.mkdir()  # unlink refuses a folder
        second = run_to_end(service, WRITES_OUTPUT)
        assert service.status(second).status is JobStatus.succeeded
        assert set(rows(project)) == {second}
    assert not log.exists()
    assert output.is_symlink() and elsewhere.read_text() == "the user's"
    assert result.is_dir()
