# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The journal fallback (spec 004 FR-007 to FR-009, SC-007 unkeyed part, critique C5): jobs answer from memory when
the state database is deleted, read-only or locked; a transient failure keeps the journal on and writes the
outcome at the next call, a durable one turns it off; and the start prunes finished rows by age and by the row
cap, with their files, never an unfinished row.

SQLite keeps writing to a database file that was deleted or made read-only while its connection is open, so a
running service notices neither; it turns the journal off only when SQLite reports the failure. A new service
reports a read-only file in its StartReport and recreates a deleted one.
"""

from __future__ import annotations

import os
import socket
import sqlite3
from contextlib import closing
from datetime import UTC, datetime, timedelta
from functools import partial
from pathlib import Path
from typing import Any

import pytest
from benchhand_contracts import Finding
from benchhand_contracts.models.jobs.job_schema import JobHandle, JobJournalEntry, JobSettings, JobStatus
from benchhand_core.jobs import JobService, JobSpec, UnknownJob
from benchhand_core.jobs import journal as journal_module
from benchhand_core.jobs import service as service_module
from benchhand_core.jobs.journal import (
    JobJournal,
    JobsStateDatabase,
    JournalBusy,
    JournalOffReason,
    JournalWrite,
    OutcomesUnwritten,
)
from conftest import Pids
from job_support import STARTUP_SECONDS, journal_row, python, rows, unkeyed, wait_until

SLEEP = JobSpec("kernel/build", python("import time; time.sleep(600)"))
RESULT = b'{"ok": true}'
WRITES_RESULT = JobSpec(
    "kernel/build", python(f"import os; open(os.environ['BENCHHAND_JOB_RESULT'], 'wb').write({RESULT!r})")
)
JOB_FILES = (".log", ".output.json", ".result.json")


def finished(service: JobService, job_id: str) -> JobHandle:
    assert wait_until(lambda: service.status(job_id).status in service_module.TERMINAL, STARTUP_SECONDS)
    return service.status(job_id)


def state_file(project: Path) -> Path:
    return project / ".benchhand" / "state.sqlite"


def answers_from_memory(service: JobService) -> None:
    """An unkeyed start, status, result and cancel of this session all answer (SC-007)."""
    running = service.start(unkeyed(SLEEP))
    done = service.start(unkeyed(WRITES_RESULT))
    assert finished(service, done.job_id).status is JobStatus.succeeded
    assert service.read_result(done.job_id) == RESULT
    assert service.status(running.job_id).status is JobStatus.running
    assert service.cancel(running.job_id).status is JobStatus.cancelled
    assert service.status(running.job_id).status is JobStatus.cancelled


def test_a_running_service_answers_from_memory_after_its_state_file_is_deleted(project: Path) -> None:
    with JobService(project, grace_seconds=0.2) as service:
        earlier = service.start(unkeyed(SLEEP))
        for suffix in ("", "-wal", "-shm"):
            Path(f"{state_file(project)}{suffix}").unlink(missing_ok=True)
        answers_from_memory(service)
        assert service.status(earlier.job_id).status is JobStatus.running
    with JobService(
        project
    ) as later:  # a new file: the earlier jobs are unknown, and a keyed re-run starts fresh
        assert later.start_report.journal_available
        with pytest.raises(UnknownJob):
            later.status(earlier.job_id)


def assert_reset_findings_once(project: Path, findings: tuple[Finding, ...]) -> None:
    """`state.reset` and `jobs.journal_reset` each appear once, and each names the kept `.corrupt-` copy."""
    [kept] = [path.name for path in state_file(project).parent.iterdir() if ".corrupt-" in path.name]
    assert kept.startswith("state.sqlite.corrupt-")
    assert sorted(finding.code for finding in findings) == ["jobs.journal_reset", "state.reset"]
    assert all(kept in finding.message for finding in findings)


def test_a_corrupt_state_file_is_reset_and_the_start_report_lists_the_reset_findings(project: Path) -> None:
    """Spec 003 FR-041: a torn file is moved aside and a fresh one started. Its `state.reset` and
    `jobs.journal_reset` findings reach `StartReport.findings`, and the journal is on."""
    state_file(project).parent.mkdir()
    state_file(project).write_bytes(b"not a database, torn mid-write " * 64)
    with JobService(project, grace_seconds=0.2) as service:
        report = service.start_report
        assert report.journal_available
        assert_reset_findings_once(project, report.findings)
        assert service.take_findings() == ()  # the start's findings were taken into the report
    with JobService(project, grace_seconds=0.2) as later:
        assert later.start_report.findings == ()


@pytest.mark.skipif(os.geteuid() == 0, reason="root writes a read-only file")
def test_a_read_only_state_file_leaves_jobs_answering_from_memory(project: Path) -> None:
    with JobService(project, grace_seconds=0.2) as service:
        service.start(unkeyed(SLEEP))
        state_file(project).chmod(0o444)
        answers_from_memory(service)  # the open connection still writes
    before = rows(project)
    with JobService(project, grace_seconds=0.2) as later:
        assert later.start_report.journal_off_reason is JournalOffReason.read_only
        assert not later.start_report.journal_available
        answers_from_memory(later)
    assert rows(project) == before


def test_a_write_the_database_refuses_as_read_only_turns_the_journal_off_and_jobs_answer_from_memory(
    project: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A durable failure (C5): a real SQLITE_READONLY at a final write turns the journal off for the session."""
    connections: list[sqlite3.Connection] = []

    class RecordingStateDatabase(JobsStateDatabase):
        def connect(self, wait_ms: int) -> sqlite3.Connection:
            connections.append(super().connect(wait_ms))
            return connections[-1]

    monkeypatch.setattr(service_module, "JobsStateDatabase", RecordingStateDatabase)
    service = JobService(project, grace_seconds=0.2)
    earlier = service.start(unkeyed(SLEEP))
    connections[-1].execute("PRAGMA query_only = ON")  # every write now fails with SQLITE_READONLY
    assert service.cancel(earlier.job_id).status is JobStatus.cancelled
    answers_from_memory(service)
    assert set(rows(project)) == {earlier.job_id}  # nothing written once the journal is off
    assert rows(project)[earlier.job_id]["status"] == "running"
    with pytest.raises(ExceptionGroup) as raised:
        service.close()
    [unwritten] = raised.value.exceptions
    assert isinstance(unwritten, OutcomesUnwritten) and unwritten.job_ids == (earlier.job_id,)


def test_a_database_locked_past_writer_wait_keeps_the_journal_on_and_writes_the_outcome_next_call(
    project: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Contention (C5): a lock queues the final write, the answers come from memory, and the next call writes it."""
    monkeypatch.setattr(
        service_module, "JobJournal", partial(JobJournal, settings=JobSettings(writer_wait_ms=50))
    )
    with JobService(project, grace_seconds=0.2) as service:
        earlier = service.start(unkeyed(SLEEP))
        with closing(sqlite3.connect(state_file(project))) as writer:
            writer.execute("BEGIN IMMEDIATE")
            answers_from_memory(service)
            assert service.cancel(earlier.job_id).status is JobStatus.cancelled
            assert rows(project)[earlier.job_id]["status"] == "running"
            writer.execute("COMMIT")
        assert service.status(earlier.job_id).status is JobStatus.cancelled
        assert rows(project)[earlier.job_id]["status"] == "cancelled"  # written at this call
        later = service.start(unkeyed(SLEEP))
        assert rows(project)[later.job_id]["status"] == "running"  # the journal stayed on


def test_a_reset_by_a_reconnect_after_a_busy_start_is_taken_once_and_not_in_the_start_report(
    project: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Spec 004 FR-007: a start the writer's lock blocks leaves the journal on, and the reconnect that then
    resets a torn file reports `jobs.journal_reset` with the kept copy's name at the next `take_findings`, which
    clears it."""
    state_file(project).parent.mkdir()
    state_file(project).write_bytes(b"not a database, torn mid-write " * 64)
    busy_connects = [2]  # the start's two attempts: the pruning and the judging of unfinished rows

    class BusyAtStart(JobsStateDatabase):
        def connect(self, wait_ms: int) -> sqlite3.Connection:
            if busy_connects[0]:
                busy_connects[0] -= 1
                raise JournalBusy
            return super().connect(wait_ms)

    monkeypatch.setattr(service_module, "JobsStateDatabase", BusyAtStart)
    with JobService(project, grace_seconds=0.2) as service:
        assert service.start_report.journal_available
        assert service.start_report.findings == ()
        assert service.take_findings() == ()  # the file is still torn
        handle = service.start(unkeyed(SLEEP))  # reconnects, which resets the file
        assert handle.job_id in rows(project)
        assert_reset_findings_once(project, service.take_findings())
        assert service.take_findings() == ()
        service.cancel(handle.job_id)


def test_a_failed_final_write_is_retried_with_the_same_outcome(
    service: JobService, project: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """FR-008: a final write that fails keeps the outcome in memory, answers it, and writes it at the next call."""
    handle = service.start(unkeyed(SLEEP))
    write = journal_module._write
    broken = [True]

    def flaky(connection: sqlite3.Connection, columns: Any) -> None:
        if broken[0] and columns.status == "cancelled":
            raise sqlite3.OperationalError("disk I/O error")
        write(connection, columns)

    monkeypatch.setattr(journal_module, "_write", flaky)
    assert service.cancel(handle.job_id).status is JobStatus.cancelled  # the real outcome, not an error
    assert service.status(handle.job_id).status is JobStatus.cancelled  # asked again: still from memory
    assert rows(project)[handle.job_id]["status"] == "running"  # the journal still waits for it
    broken[0] = False
    assert service.status(handle.job_id).status is JobStatus.cancelled  # not failed by the signal
    assert rows(project)[handle.job_id]["status"] == "cancelled"  # written at this call


# -- pruning at start ----------------------------------------------------------------------------


def ago(days: int) -> str:
    return (datetime.now(UTC) - timedelta(days=days)).strftime("%Y-%m-%dT%H:%M:%SZ")


def job_files(project: Path, job_id: str) -> list[Path]:
    return [project / ".benchhand" / "logs" / "jobs" / f"{job_id}{suffix}" for suffix in JOB_FILES]


def committed(project: Path, pids: Pids, job_id: str, finished_days_ago: int | None) -> str:
    """Commit a row of a service that ended, `running`, or `succeeded` that many days ago, with the files the
    service writes for it. Returns the job id."""
    created = ago(400 if finished_days_ago is None else finished_days_ago)
    running = journal_row(project, pids, job_id, createdAt=created, host=socket.gethostname())
    if finished_days_ago is not None:
        entry = running | {"status": "succeeded", "exitCode": 0, "finishedAt": created}
        with closing(JobJournal(JobsStateDatabase(project))) as journal:
            assert journal.write(JobJournalEntry.model_validate(entry)) is JournalWrite.written
    for path in job_files(project, job_id):
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(job_id)
    return job_id


def test_the_start_prunes_rows_finished_before_the_retention_with_their_files_and_never_an_unfinished_row(
    project: Path, pids: Pids
) -> None:
    old = committed(project, pids, "old000000001", finished_days_ago=40)
    recent = committed(project, pids, "recent000001", finished_days_ago=1)
    unfinished = committed(project, pids, "running00001", finished_days_ago=None)
    chosen = project / "my-result.json"  # a result path the caller chose is the caller's
    chosen.write_text("kept")
    with JobService(project) as service:
        assert service.start_report.pruned == (old,)
    assert set(rows(project)) == {recent, unfinished}
    assert not any(path.exists() for path in job_files(project, old))
    assert all(path.exists() for job_id in (recent, unfinished) for path in job_files(project, job_id))
    assert chosen.read_text() == "kept"


def test_the_start_prunes_the_oldest_finished_rows_past_the_row_cap(
    project: Path, pids: Pids, monkeypatch: pytest.MonkeyPatch
) -> None:
    unfinished = {committed(project, pids, f"running0000{n}", finished_days_ago=None) for n in (1, 2)}
    by_age = [committed(project, pids, f"finished000{days}", finished_days_ago=days) for days in (4, 3, 2, 1)]
    monkeypatch.setattr(
        service_module, "JobJournal", partial(JobJournal, settings=JobSettings(journal_max_rows=3))
    )
    with JobService(project) as service:
        assert service.start_report.pruned == tuple(by_age[:3])  # oldest first
    assert set(rows(project)) == unfinished | {by_age[3]}
    assert not any(path.exists() for job_id in by_age[:3] for path in job_files(project, job_id))


def test_unfinished_rows_take_no_place_under_the_row_cap_and_are_never_pruned(
    project: Path, pids: Pids, monkeypatch: pytest.MonkeyPatch
) -> None:
    # Another host's rows stay unfinished at the start, unverifiable (FR-016); the cap counts finished rows only.
    unfinished = {
        journal_row(project, pids, f"running0000{n}", host="another-host")["jobId"] for n in (1, 2, 3)
    }
    older, newer = (committed(project, pids, f"finished000{days}", finished_days_ago=days) for days in (2, 1))
    monkeypatch.setattr(
        service_module, "JobJournal", partial(JobJournal, settings=JobSettings(journal_max_rows=1))
    )
    with JobService(project) as service:
        assert service.start_report.pruned == (older,)
    assert set(rows(project)) == unfinished | {newer}
