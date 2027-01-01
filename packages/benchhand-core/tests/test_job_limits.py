# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The admission and writer limits of a start (spec 004 FR-007, FR-050, FR-055; security review S5): the running-job
limit, and the two waits on the journal's writer. Each is checked through `start_job`, over a real service, real
processes and the project's real state database, and answers the finding table's code.

A start's argument size has no limit here: it is the chain's bound (spec 011 FR-069), and `jobs.arguments_too_large`
is retired (data-model.md, Finding codes).

An unkeyed start whose journal is busy runs from memory (FR-007), so the writer cases that refuse start with a key,
the one start that needs the journal's claim.
"""

from __future__ import annotations

import os
import sqlite3
import time
from collections.abc import Iterator, Sequence
from contextlib import ExitStack, closing
from functools import partial
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from benchhand_contracts.models.envelope.envelope_schema import EnvelopeStatus
from benchhand_contracts.models.jobs.job_schema import JobSettings, JobStatus
from benchhand_core.jobs import (
    JobService,
    JobSpec,
    JobStart,
    Refused,
    Replayed,
    Started,
    job_status,
    start_job,
)
from benchhand_core.jobs import journal as journal_module
from benchhand_core.jobs import process as process_module
from benchhand_core.jobs import service as service_module
from benchhand_core.jobs.database import JobsDatabaseFile
from benchhand_core.jobs.journal import JobJournal
from job_support import (
    EMPTY_RESULT,
    STARTUP_SECONDS,
    python,
    rows,
    unkeyed,
)
from wait_support import wait_until

# A job that runs until the test ends it: nothing waits on the sleep.
SLEEP = python("import time; time.sleep(600)")
WRITER_WAIT_MS = 300
KEY = "build:LMP-0003"


def sleeper() -> JobStart:
    """An unkeyed start of a job that runs until it is stopped."""
    return unkeyed(JobSpec("kernel/build", SLEEP))


def keyed(argv: Sequence[str]) -> JobStart:
    arguments = {"kind": "kernel/build", "arguments": {"version": "LMP-0003"}, "idempotency_key": KEY}
    return JobStart("jobs.start", arguments, JobSpec("kernel/build", list(argv)), finaliser=EMPTY_RESULT)


def keyed_sleep() -> JobStart:
    return keyed(SLEEP)


@pytest.fixture
def services() -> Iterator[ExitStack]:
    with ExitStack() as stack:
        yield stack


def open_service(project: Path, services: ExitStack, **limits: Any) -> JobService:
    return services.enter_context(JobService(project, grace_seconds=0.5, **limits))


@pytest.fixture
def spawns(monkeypatch: pytest.MonkeyPatch) -> list[Any]:
    """Every worker a service spawned: a start that is refused or answers busy leaves this as it was."""
    spawned: list[Any] = []
    supervised = process_module.SupervisedProcess

    def spawn(*args: Any, **kwargs: Any) -> Any:
        spawned.append(supervised(*args, **kwargs))
        return spawned[-1]

    monkeypatch.setattr(process_module, "SupervisedProcess", spawn)
    return spawned


def writer_limits(monkeypatch: pytest.MonkeyPatch, **limits: int) -> None:
    """Give the journals that services open from here on the writer limits `limits` name."""
    monkeypatch.setattr(service_module, "JobJournal", partial(JobJournal, settings=JobSettings(**limits)))


def refusal_of(outcome: object) -> Refused:
    assert isinstance(outcome, Refused), outcome
    return outcome


def assert_retry_is_the_same_call(busy: Refused, start: JobStart) -> None:
    """A busy refusal advertises one next action: the start's own tool and validated arguments, to call again."""
    [action] = busy.next_actions
    assert (action.tool, action.arguments, action.needs_user) == (start.tool, start.arguments, False)


# -- max_running_jobs ----------------------------------------------------------------------------------------------


def test_a_start_past_max_running_jobs_is_refused_before_any_row_and_the_journal_stays_available(
    project: Path, services: ExitStack, spawns: list[Any]
) -> None:
    service = open_service(project, services, max_running_jobs=2)
    first, second = (start_job(service, sleeper()) for _ in range(2))
    assert isinstance(first, Started) and isinstance(second, Started)
    committed = set(rows(project))

    refused = refusal_of(start_job(service, sleeper()))

    assert (refused.code, refused.status) == ("jobs.too_many_running", EnvelopeStatus.refused)
    assert "2" in refused.finding.message
    assert [action.tool for action in refused.next_actions] == ["jobs.status"]
    (next_action,) = refused.next_actions
    assert (next_action.arguments or {}).get("job_id") in {first.handle.job_id, second.handle.job_id}
    assert set(rows(project)) == committed == {first.handle.job_id, second.handle.job_id}
    assert len(spawns) == 2
    assert len(service.list_jobs()) == 2
    assert service.journal_off_reason is None
    # The journal still takes a start once a job ends: a keyed one, which needs it.
    service.cancel(first.handle.job_id)
    later = start_job(service, keyed(SLEEP))
    assert isinstance(later, Started)
    assert later.handle.job_id in rows(project)
    assert len(spawns) == 3


def test_a_keyed_replay_of_the_running_job_at_the_limit_answers_its_handle_and_creates_nothing(
    project: Path, services: ExitStack, spawns: list[Any]
) -> None:
    """FR-021: the retry of a dropped call is the recovery path, so the limit applies to a call that would create
    a job, not to one that replays."""
    service = open_service(project, services, max_running_jobs=1)
    original = start_job(service, keyed(SLEEP))
    assert isinstance(original, Started)

    replayed = start_job(service, keyed(SLEEP))

    assert isinstance(replayed, Replayed)
    assert replayed.handle.job_id == original.handle.job_id
    assert set(rows(project)) == {original.handle.job_id}
    assert len(spawns) == 1
    assert len(service.list_jobs()) == 1


def test_a_new_keyed_start_at_the_limit_is_refused_before_any_row_or_claim(
    project: Path, services: ExitStack, spawns: list[Any]
) -> None:
    service = open_service(project, services, max_running_jobs=1)
    running = start_job(service, sleeper())
    assert isinstance(running, Started)

    committed = set(rows(project))

    refused = refusal_of(start_job(service, keyed(SLEEP)))

    assert refused.code == "jobs.too_many_running"
    assert (set(rows(project)), len(spawns), service.journal_off_reason) == (committed, 1, None)
    service.cancel(running.handle.job_id)
    later = start_job(service, keyed(SLEEP))  # the key was not claimed by the refused start
    assert isinstance(later, Started) and later.handle.job_id in rows(project)


def test_a_job_that_has_ended_no_longer_counts_toward_max_running_jobs(
    project: Path, services: ExitStack, spawns: list[Any]
) -> None:
    """The limit is on jobs that run, not on jobs started: nothing reaped the ended one before this start asks."""
    service = open_service(project, services, max_running_jobs=1)
    assert isinstance(start_job(service, unkeyed(JobSpec("kernel/build", python("pass")))), Started)
    wait_until(spawns[0].exited, STARTUP_SECONDS, what="spawns[0].exited")
    assert isinstance(start_job(service, sleeper()), Started)


def test_the_limit_is_per_service(project: Path, services: ExitStack) -> None:
    """FR-055: a second service of the project runs its own jobs, whatever the first runs."""
    first = open_service(project, services, max_running_jobs=1)
    second = open_service(project, services, max_running_jobs=1)
    assert isinstance(start_job(first, sleeper()), Started)
    assert refusal_of(start_job(first, sleeper())).code == "jobs.too_many_running"
    assert isinstance(start_job(second, sleeper()), Started)


def test_a_start_over_the_limit_is_refused_the_same_with_the_journal_off(
    project: Path, services: ExitStack
) -> None:
    """SC-007: an admission limit holds from memory, as it would with the journal on."""
    if os.geteuid() == 0:
        pytest.skip("root writes a read-only file")
    JobService(project).close()  # creates the state file
    (project / ".benchhand" / "jobs.sqlite").chmod(0o444)
    service = open_service(project, services, max_running_jobs=1)
    assert isinstance(start_job(service, sleeper()), Started)
    assert service.journal_off_reason is not None

    assert refusal_of(start_job(service, sleeper())).code == "jobs.too_many_running"
    assert len(service.list_jobs()) == 1


@pytest.mark.parametrize("bad", [0, -1, True, 2.5, "8"])
def test_max_running_jobs_is_an_int_of_at_least_one(project: Path, bad: Any) -> None:
    with pytest.raises(ValueError, match="max_running_jobs"):
        JobService(project, max_running_jobs=bad)


# -- writer_wait_ms and writer_hold_ms -----------------------------------------------------------------------------


def test_a_start_that_waits_past_writer_wait_ms_answers_busy_and_spawns_nothing(
    project: Path, services: ExitStack, monkeypatch: pytest.MonkeyPatch, spawns: list[Any]
) -> None:
    writer_limits(monkeypatch, writer_wait_ms=WRITER_WAIT_MS)
    waits: list[tuple[int, int]] = []

    class RecordingDatabase(JobsDatabaseFile):
        def connect(self, wait_ms: int) -> sqlite3.Connection:
            connection = super().connect(wait_ms)
            waits.append((wait_ms, connection.execute("PRAGMA busy_timeout").fetchone()[0]))
            return connection

    monkeypatch.setattr(service_module, "JobsDatabaseFile", RecordingDatabase)
    service = open_service(project, services)
    with closing(sqlite3.connect(project / ".benchhand" / "jobs.sqlite")) as other:
        other.execute("BEGIN IMMEDIATE")  # another connection holds the writer
        busy = refusal_of(start_job(service, keyed(SLEEP)))
        other.execute("ROLLBACK")

    assert (busy.code, busy.status) == ("jobs.journal_busy", EnvelopeStatus.error)
    # The configured wait was used, not the 5,000 ms default: the journal asked for it, and SQLite holds it.
    assert waits == [(WRITER_WAIT_MS, WRITER_WAIT_MS)]
    assert (spawns, rows(project), service.list_jobs()) == ([], {}, [])
    assert service.journal_off_reason is None  # a lock is contention, not a failure
    retried = start_job(service, keyed(SLEEP))  # the same call, once the writer is free
    assert isinstance(retried, Started) and retried.handle.job_id in rows(project)
    assert len(spawns) == 1


def test_an_unkeyed_start_during_a_writer_wait_answers_busy_and_spawns_nothing(
    project: Path, services: ExitStack, monkeypatch: pytest.MonkeyPatch, spawns: list[Any]
) -> None:
    """The contract's `writer_wait_ms` (bhn-ewpkx): past it a start answers jobs.journal_busy and nothing is
    spawned, keyed or not. A job the journal never took would lose its record at a restart, so none runs."""
    writer_limits(monkeypatch, writer_wait_ms=50)
    service = open_service(project, services)
    start = sleeper()
    with closing(sqlite3.connect(project / ".benchhand" / "jobs.sqlite")) as other:
        other.execute("BEGIN IMMEDIATE")
        busy = refusal_of(start_job(service, start))
        other.execute("ROLLBACK")

    assert (busy.code, busy.status) == ("jobs.journal_busy", EnvelopeStatus.error)
    assert_retry_is_the_same_call(busy, start)
    assert (spawns, rows(project), service.list_jobs()) == ([], {}, [])
    assert service.journal_off_reason is None
    retried = start_job(service, sleeper())  # the same call, once the writer is free
    assert isinstance(retried, Started) and retried.handle.job_id in rows(project)
    assert len(spawns) == 1


@pytest.mark.parametrize("make_start", [keyed_sleep, sleeper], ids=["keyed", "unkeyed"])
def test_a_start_transaction_that_holds_the_writer_past_writer_hold_ms_rolls_back_and_answers_busy(
    project: Path, services: ExitStack, monkeypatch: pytest.MonkeyPatch, spawns: list[Any], make_start: Any
) -> None:
    """The start transaction inserts its row, then is held past the limit (SQLite's trace callback runs on the
    journal's connection as each statement starts). Leaving the block finds the hold over: all of it rolls back.

    A start without a key answers busy too (bhn-ewpkx): the job's row was never written, so it would lose its
    record at a restart, and the contract says nothing is spawned.

    The hold is read from a clock the test moves, never from the host's: the insert holds the writer by moving the
    clock past the limit, and a start that does not move it can never run past 50 ms, however loaded the host is."""
    writer_limits(monkeypatch, writer_hold_ms=50)
    clock = [0.0]
    monkeypatch.setattr(journal_module, "time", SimpleNamespace(monotonic=lambda: clock[0]))
    slow = [True]

    class SlowInsertDatabase(JobsDatabaseFile):
        def connect(self, wait_ms: int) -> sqlite3.Connection:
            connection = super().connect(wait_ms)
            connection.set_trace_callback(self.held)
            return connection

        @staticmethod
        def held(sql: str) -> None:
            if sql.startswith("INSERT INTO jobs"):
                if slow[0]:
                    clock[0] += 0.4
                else:
                    # A deliberate stall, not a wait: a loaded host lets real time pass while the hold's clock does not,
                    # and the start must still go through.
                    time.sleep(0.1)

    monkeypatch.setattr(service_module, "JobsDatabaseFile", SlowInsertDatabase)
    service = open_service(project, services)

    start = make_start()
    busy = refusal_of(start_job(service, start))

    assert (busy.code, busy.status) == ("jobs.journal_busy", EnvelopeStatus.error)
    assert_retry_is_the_same_call(busy, start)
    assert (spawns, rows(project), service.list_jobs()) == ([], {}, [])
    assert service.journal_off_reason is None
    slow[0] = False
    retried = start_job(service, make_start())
    assert isinstance(retried, Started) and retried.handle.job_id in rows(project)
    answer = job_status(service, retried.handle.job_id)
    assert answer.handle.status is JobStatus.running  # type: ignore[union-attr]  # an Answered
    assert len(spawns) == 1
