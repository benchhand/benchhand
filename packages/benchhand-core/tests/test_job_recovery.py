# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""Jobs another service started, answered from their journal rows, ported from the prototype's run record tests.

A row's owner and supervisor are judged, never signalled: owners that still run, orphans, reused ids, a supervisor
that ended unreaped, another host, a service killed outright, and a second service of the same project. A row whose
owner is gone is written `interrupted` at the service's start, or when it is asked about (spec 004 FR-011, research
R6); a cancel of it answers `interrupted`.
"""

from __future__ import annotations

import os
import sqlite3
import subprocess
import sys
from contextlib import closing
from functools import partial
from pathlib import Path

import pytest
from benchhand_contracts.models.envelope.envelope_schema import EnvelopeStatus
from benchhand_contracts.models.jobs.job_schema import JobJournalEntry, JobSettings, JobStatus
from benchhand_core.jobs import JobError, JobService, JobSpec, JobUnverifiable, cancel_job
from benchhand_core.jobs import journal as journal_module
from benchhand_core.jobs import service as service_module
from benchhand_core.jobs.identity import process_identity
from benchhand_core.jobs.journal import JobJournal, JournalBusy, JournalOffReason, JournalUnavailable
from benchhand_core.jobs.operations import Refused
from benchhand_core.jobs.recovery import OwnerState, judge_owner
from conftest import Pids
from job_support import (
    FAMILY,
    journal_row,
    python,
    read_only_write,
    rows,
    running,
    service_child,
    unkeyed,
)
from wait_support import wait_until


def test_a_row_whose_ids_were_reused_is_interrupted_and_never_signalled(project: Path, pids: Pids) -> None:
    """Ported from reference test_process_lifecycle.py:308."""
    other = pids.sleeper()
    reused = {"pid": other.pid, "identity": "an earlier process"}
    journal_row(project, pids, owner=reused, process=reused)
    service = JobService(project)
    assert service.start_report.interrupted == ("stale0000001",)
    cancelled = service.cancel("stale0000001")
    assert (cancelled.status, cancelled.exit_code) == (JobStatus.interrupted, None)
    assert rows(project)["stale0000001"]["status"] == "interrupted"
    assert other.poll() is None


def test_an_orphaned_job_is_interrupted_and_never_signalled(project: Path, pids: Pids) -> None:
    """Ported from reference test_process_lifecycle.py:293: the owner is gone and its supervisor, still running,
    ends the group; nothing here signals it."""
    supervisor = pids.sleeper()
    journal_row(project, pids, process={"pid": supervisor.pid, "identity": process_identity(supervisor.pid)})
    service = JobService(project, grace_seconds=0.3)
    assert service.status("stale0000001").status == JobStatus.interrupted
    assert service.cancel("stale0000001").status == JobStatus.interrupted
    assert supervisor.poll() is None
    assert rows(project)["stale0000001"]["status"] == "interrupted"


def test_a_supervisor_that_ended_but_was_not_reaped_does_not_keep_its_job_orphaned(
    project: Path, pids: Pids
) -> None:
    zombie = subprocess.Popen([sys.executable, "-c", "pass"])  # ended, and nobody reaps it
    try:
        wait_until(lambda: not running(zombie.pid), 30, what="not running(zombie.pid)")
        identity = process_identity(zombie.pid)
        assert identity is not None  # a zombie keeps its identity ...
        journal_row(project, pids, process={"pid": zombie.pid, "identity": identity})
        cancelled = JobService(project).cancel("stale0000001")
    finally:
        zombie.wait()
    assert cancelled.status == JobStatus.interrupted  # ... but it no longer runs


def test_a_job_whose_processes_ended_after_startup_is_interrupted_when_cancelled(
    project: Path, pids: Pids
) -> None:
    """Research R6's behaviour change: the job already ended with its owner, so a cancel answers `interrupted`."""
    service = JobService(project)
    journal_row(project, pids)
    cancelled = service.cancel("stale0000001")
    assert (cancelled.status, cancelled.exit_code) == (JobStatus.interrupted, None)
    assert rows(project)["stale0000001"]["status"] == "interrupted"


def test_a_stale_job_whose_interruption_the_journal_cannot_take_is_not_reported_interrupted(
    project: Path, pids: Pids, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A write that turns the journal off saves no judgement, so the caller is told and the row stays as it was."""
    service = JobService(project)
    journal_row(project, pids)
    monkeypatch.setattr(journal_module, "_write", read_only_write)
    with pytest.raises(JournalUnavailable) as raised:
        service.cancel("stale0000001")
    assert raised.value.reason is JournalOffReason.read_only
    assert rows(project)["stale0000001"]["status"] == "running"


def test_cancelling_a_stale_job_the_journal_cannot_take_answers_journal_unavailable(
    project: Path, pids: Pids, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The operation's own fallback names the code: the service raises JournalUnavailable, which has none."""
    service = JobService(project)
    journal_row(project, pids)
    monkeypatch.setattr(journal_module, "_write", read_only_write)
    outcome = cancel_job(service, "stale0000001")
    assert isinstance(outcome, Refused)
    assert (outcome.status, outcome.code) == (EnvelopeStatus.error, "jobs.journal_unavailable")
    assert rows(project)["stale0000001"]["status"] == "running"


def test_a_stale_job_whose_interruption_the_journal_only_queued_is_not_cancelled_until_written(
    project: Path, pids: Pids, monkeypatch: pytest.MonkeyPatch
) -> None:
    """FR-008: a writer that holds the database through the judgement leaves the write queued. A cancel is told,
    the row stays as it was, and a later call writes the queued `interrupted`."""
    monkeypatch.setattr(
        service_module, "JobJournal", partial(JobJournal, settings=JobSettings(writer_wait_ms=50))
    )
    service = JobService(project)
    journal_row(project, pids)
    with closing(sqlite3.connect(project / ".benchhand" / "state.sqlite")) as writer:
        writer.execute("BEGIN IMMEDIATE")
        with pytest.raises(JournalBusy):
            service.cancel("stale0000001")
        with pytest.raises(JournalBusy):  # a retry reads the queued judgement, which is not yet the row's
            service.cancel("stale0000001")
        assert rows(project)["stale0000001"]["status"] == "running"
        writer.execute("COMMIT")
    assert service.status("stale0000001").status is JobStatus.interrupted
    assert rows(project)["stale0000001"]["status"] == "interrupted"


def test_the_start_report_leaves_out_an_interruption_the_journal_only_queued(
    project: Path, pids: Pids, monkeypatch: pytest.MonkeyPatch
) -> None:
    """FR-008: a writer that takes the database after the start read the row leaves the judgement queued, so the
    report lists no interruption the row doesn't hold. The job answers `interrupted` from the queued write, and a
    later call writes it."""
    monkeypatch.setattr(
        service_module, "JobJournal", partial(JobJournal, settings=JobSettings(writer_wait_ms=50))
    )
    journal_row(project, pids)
    with closing(sqlite3.connect(project / ".benchhand" / "state.sqlite")) as writer:

        def judged_while_a_writer_holds_the_database(entry: JobJournalEntry) -> OwnerState:
            writer.execute("BEGIN IMMEDIATE")
            return judge_owner(entry)

        monkeypatch.setattr(service_module, "judge_owner", judged_while_a_writer_holds_the_database)
        service = JobService(project)
        assert service.start_report.interrupted == ()
        assert rows(project)["stale0000001"]["status"] == "running"
        writer.execute("COMMIT")
    assert service.status("stale0000001").status is JobStatus.interrupted
    assert rows(project)["stale0000001"]["status"] == "interrupted"


def test_a_job_whose_owner_runs_is_left_alone(project: Path, pids: Pids) -> None:
    holder = pids.sleeper()
    journal_row(project, pids, owner={"pid": holder.pid, "identity": process_identity(holder.pid)})
    with pytest.raises(JobError, match="owned by process"):
        JobService(project).cancel("stale0000001")
    assert rows(project)["stale0000001"]["status"] == "running"


def test_a_job_of_another_host_cannot_be_cancelled_from_here(project: Path, pids: Pids) -> None:
    journal_row(project, pids, "elsewhere0001", host="another-host")
    service = JobService(project)
    with pytest.raises(JobUnverifiable, match="cannot be checked from this host"):
        service.cancel("elsewhere0001")
    with pytest.raises(JobUnverifiable, match="cannot be checked from this host"):
        service.status("elsewhere0001")
    assert rows(project)["elsewhere0001"]["status"] == "running"


def test_a_service_killed_outright_takes_its_jobs_with_it(project: Path, pids: Pids) -> None:
    marker = project / "pids"
    owner = service_child(project, [("jobs.start", {}, "kernel/build", python(FAMILY, str(marker)))])
    try:
        [job_id] = owner.job_ids
        child, grandchild = pids.family(marker)
        supervisor = rows(project)[job_id]["process"]["pid"]
        pids.known += [owner.process.pid, supervisor]
    finally:
        owner.kill()  # nothing of the service can clean up
    pids.assert_gone(supervisor, child, grandchild)
    assert (
        rows(project)[job_id]["status"] == "running"
    )  # the row outlives the session; the next service judges it
    cancelled = JobService(project).cancel(job_id)
    assert (cancelled.status, cancelled.exit_code) == (JobStatus.interrupted, None)


def test_a_second_service_of_the_project_leaves_the_first_ones_jobs(project: Path) -> None:
    with JobService(project, grace_seconds=0.2) as first:
        handle = first.start(unkeyed(JobSpec("kernel/build", python("import time; time.sleep(600)"))))
        second = JobService(project)
        assert second.start_report.interrupted == ()
        assert second.status(handle.job_id).status == JobStatus.running
        assert second.list_jobs() == []  # live state is each service's own (FR-001)
        assert os.getpid() == rows(project)[handle.job_id]["owner"]["pid"]
