# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The start transaction (spec 004 FR-024, FR-028, FR-050): the row is committed and confirmed before the worker is
spawned, and a start whose commit or reread can't be confirmed spawns nothing until a reread decides it.

Faults are real SQLite errors raised at one statement of a service's journal connection: before the insert, at
the COMMIT (rolled back, or after the row reached the file) and at the reread. Workers are counted by process
identity, and two services share one project.
"""

from __future__ import annotations

import sqlite3
import threading
import time
from collections.abc import Iterator
from contextlib import ExitStack, closing
from functools import partial
from pathlib import Path
from types import SimpleNamespace
from typing import Any, cast

import pytest
from benchhand_contracts.models.jobs.job_schema import JobHandle, JobSettings, JobStatus, ReRunCall
from benchhand_core.jobs import JobService, JobSpec, JobStart
from benchhand_core.jobs import database as database_module
from benchhand_core.jobs import journal as journal_module
from benchhand_core.jobs import process as process_module
from benchhand_core.jobs import service as service_module
from benchhand_core.jobs.database import JobsDatabaseFile
from benchhand_core.jobs.identity import process_runs
from benchhand_core.jobs.journal import JobJournal, JournalBusy, JournalWriteFailed, StartUndetermined
from benchhand_core.jobs.keys import JournalUnavailableRefusal, KeyConflict
from benchhand_core.jobs.process import SupervisedProcess
from benchhand_core.middleware.parse import MAX_ARGUMENTS_DEPTH
from job_support import (
    EMPTY_RESULT,
    STARTUP_SECONDS,
    python,
    rows,
)
from pydantic import JsonValue
from wait_support import wait_until

KEY = "build:LMP-0003"
SLEEP = python("import time; time.sleep(600)")
INSERT, COMMIT, REREAD = "insert", "commit", "reread"


class Faults:
    """The statements of one service's journal connection that fail, and how often. `before` raises without
    running the statement; `after` runs it, then raises, as a COMMIT whose row reached the file does."""

    def __init__(self) -> None:
        self.armed: dict[str, tuple[str, int, int]] = {}

    def arm(
        self, statement: str, when: str = "before", *, times: int = 1, code: int = sqlite3.SQLITE_IOERR
    ) -> None:
        self.armed[statement] = (when, times, code)

    def take(self, sql: str, in_transaction: bool) -> tuple[str, int] | None:
        statement = _statement(sql, in_transaction)
        if statement is None or statement not in self.armed:
            return None
        when, times, code = self.armed[statement]
        if times == 1:
            del self.armed[statement]
        else:
            self.armed[statement] = (when, times - 1, code)
        return when, code


def _statement(sql: str, in_transaction: bool) -> str | None:
    if sql.startswith("INSERT INTO jobs"):
        return INSERT
    if sql == "COMMIT":
        return COMMIT
    if sql.endswith("FROM jobs WHERE job_id = ?") and not in_transaction:
        return REREAD
    return None


def _error(code: int) -> sqlite3.OperationalError:
    error = sqlite3.OperationalError("injected SQLite failure")
    error.sqlite_errorcode = code  # type: ignore[attr-defined]
    return error


class FaultyConnection:
    """The journal's real connection, with the armed statements failing."""

    def __init__(self, connection: sqlite3.Connection, faults: Faults) -> None:
        self._connection = connection
        self._faults = faults

    def execute(self, sql: str, parameters: Any = ()) -> sqlite3.Cursor:
        fault = self._faults.take(sql, self._connection.in_transaction)
        if fault is not None and fault[0] == "before":
            raise _error(fault[1])
        cursor = self._connection.execute(sql, parameters)  # the journal's own literal statement, forwarded
        if fault is not None:
            raise _error(fault[1])
        return cursor

    def __getattr__(self, name: str) -> Any:
        return getattr(self._connection, name)


class FaultyStateDatabase(JobsDatabaseFile):
    def __init__(self, project_root: Path, faults: Faults, **options: Any) -> None:
        super().__init__(project_root, **options)
        self._faults = faults

    def connect(self, wait_ms: int) -> sqlite3.Connection:
        return cast(sqlite3.Connection, FaultyConnection(super().connect(wait_ms), self._faults))


class Hold:
    """A start transaction held open after its INSERT, at its COMMIT, the writer with it, until the test releases
    it. SQLite's trace callback runs on the journal's real connection as each statement starts."""

    def __init__(self) -> None:
        self.inserted = threading.Event()
        self.released = threading.Event()
        self._inserting = False

    def traced(self, sql: str) -> None:
        if sql.startswith("INSERT INTO jobs"):
            self._inserting = True
        elif sql == "COMMIT" and self._inserting and not self.inserted.is_set():
            self.inserted.set()
            self.released.wait(STARTUP_SECONDS)


class HoldingStateDatabase(JobsDatabaseFile):
    def __init__(self, project_root: Path, hold: Hold, **options: Any) -> None:
        super().__init__(project_root, **options)
        self._hold = hold

    def connect(self, wait_ms: int) -> sqlite3.Connection:
        connection = super().connect(wait_ms)
        connection.set_trace_callback(self._hold.traced)
        return connection


class Spawns:
    """Every worker the services spawned, each checked at its spawn: its row is committed and `queued`, with no
    process, and no worker spawned before it still runs. With `journaled` False, the journal is off and the job
    has no row to check."""

    def __init__(self, project: Path) -> None:
        self.project = project
        self.workers: list[SupervisedProcess] = []
        self.journaled = True

    def spawn(self, *args: Any, **kwargs: Any) -> SupervisedProcess:
        if self.journaled:
            row = rows(self.project)[kwargs["env"]["BENCHHAND_JOB_ID"]]
            assert (row["status"], row["process"]) == ("queued", None)
        assert self.alive() == 0, "another worker still runs"
        worker = SupervisedProcess(*args, **kwargs)
        self.workers.append(worker)
        return worker

    def alive(self) -> int:
        return sum(process_runs(worker.identity.pid, worker.identity.identity) for worker in self.workers)


@pytest.fixture
def spawns(project: Path, monkeypatch: pytest.MonkeyPatch) -> Spawns:
    recorder = Spawns(project)
    monkeypatch.setattr(process_module, "SupervisedProcess", recorder.spawn)
    return recorder


@pytest.fixture
def services() -> Iterator[ExitStack]:
    with ExitStack() as stack:
        yield stack


def open_service(
    project: Path,
    services: ExitStack,
    monkeypatch: pytest.MonkeyPatch,
    faults: Faults | None = None,
    hold: Hold | None = None,
) -> JobService:
    """A service of `project`, closed at the end of the test, whose journal connection fails as `faults` say, or
    holds its first start transaction as `hold` says."""
    with monkeypatch.context() as patch:
        if faults is not None:
            patch.setattr(service_module, "JobsDatabaseFile", partial(FaultyStateDatabase, faults=faults))
        if hold is not None:
            patch.setattr(service_module, "JobsDatabaseFile", partial(HoldingStateDatabase, hold=hold))
        service = JobService(project, grace_seconds=0.5)
    return services.enter_context(service)


def keyed(argv: list[str] = SLEEP, key: str = KEY) -> JobStart:
    arguments = {"kind": "kernel/build", "arguments": {"version": "LMP-0003"}, "idempotency_key": key}
    return JobStart("jobs.start", arguments, JobSpec("kernel/build", argv), finaliser=EMPTY_RESULT)


def claims(project: Path) -> dict[str, str | None]:
    """Each row's claim_key column, by job id."""
    with closing(sqlite3.connect(project / ".benchhand" / "jobs.sqlite")) as connection:
        return dict(connection.execute("SELECT job_id, claim_key FROM jobs").fetchall())


def raw_row(project: Path, job_id: str) -> tuple[Any, ...]:
    with closing(sqlite3.connect(project / ".benchhand" / "jobs.sqlite")) as connection:
        return connection.execute(
            "SELECT claim_key, status, finished_at, entry FROM jobs WHERE job_id = ?", (job_id,)
        ).fetchone()


def finished(service: JobService, job_id: str) -> JobHandle:
    wait_until(
        lambda: service.status(job_id).status in service_module.TERMINAL,
        STARTUP_SECONDS,
        what="service.status(job_id).status in service_module.TERMINAL",
    )
    return service.status(job_id)


def undetermined(service: JobService, start: JobStart) -> StartUndetermined:
    with pytest.raises(StartUndetermined) as raised:
        service.start(start)
    error = raised.value
    assert error.code == "jobs.start_undetermined"
    assert error.retry == ReRunCall(tool=start.tool, arguments=dict(start.arguments))
    return error


def test_the_worker_is_spawned_only_once_its_row_is_committed_with_the_claim_and_confirmed(
    project: Path, services: ExitStack, monkeypatch: pytest.MonkeyPatch, spawns: Spawns
) -> None:
    service = open_service(project, services, monkeypatch)
    handle = service.start(keyed())
    assert len(spawns.workers) == 1  # the spawn hook saw the committed queued row
    assert claims(project) == {handle.job_id: KEY}
    assert handle.status is JobStatus.running


class LateCommit(JobsDatabaseFile):
    """A loaded machine's start: its COMMIT is still syncing the WAL when `writer_hold_ms` passes. The
    journal's clock reads past every deadline once the WAL has grown since the COMMIT began, so the deadline
    passes after SQLite wrote the commit and before the statement returns."""

    def __init__(self, project_root: Path, **options: Any) -> None:
        super().__init__(project_root, **options)
        self._wal = project_root / ".benchhand" / "jobs.sqlite-wal"
        self._at_commit: int | None = None

    def connect(self, wait_ms: int) -> sqlite3.Connection:
        connection = super().connect(wait_ms)
        connection.set_trace_callback(self._traced)
        return connection

    def _traced(self, sql: str) -> None:
        if sql == "COMMIT" and self._at_commit is None:
            self._at_commit = self._wal.stat().st_size

    def monotonic(self) -> float:
        written = self._at_commit is not None and self._wal.stat().st_size > self._at_commit
        return time.monotonic() + (3600.0 if written else 0.0)


def test_a_start_whose_commit_reached_the_file_as_writer_hold_passed_is_confirmed_and_spawned_once(
    project: Path, services: ExitStack, monkeypatch: pytest.MonkeyPatch, spawns: Spawns
) -> None:
    """bhn-ewm0h: a commit past the hold that SQLite already wrote isn't reported as interrupted, so the start
    is confirmed, not `jobs.start_undetermined`, and its one worker runs."""
    late = LateCommit(project)
    monkeypatch.setattr(journal_module, "time", SimpleNamespace(monotonic=late.monotonic))
    with monkeypatch.context() as patch:
        patch.setattr(service_module, "JobsDatabaseFile", lambda *_args, **_options: late)
        service = services.enter_context(JobService(project, grace_seconds=0.5))
    handle = service.start(keyed())
    assert handle.status is JobStatus.running
    assert len(spawns.workers) == 1  # the spawn hook saw the committed queued row
    assert claims(project) == {handle.job_id: KEY}


def test_a_keyed_start_that_waits_past_writer_wait_behind_another_start_raises_busy_and_spawns_nothing(
    project: Path, services: ExitStack, monkeypatch: pytest.MonkeyPatch, spawns: Spawns
) -> None:
    """FR-055: the first start holds the writer with its queued row inserted, past the second's writer wait. The
    second answers jobs.journal_busy rather than run from memory without the claim, and the first, released,
    commits, confirms and spawns the key's one worker."""
    settings = JobSettings(writer_wait_ms=100, writer_hold_ms=60_000)
    monkeypatch.setattr(service_module, "JobJournal", partial(JobJournal, settings=settings))
    hold = Hold()
    first = open_service(project, services, monkeypatch, hold=hold)
    second = open_service(project, services, monkeypatch)
    handles: dict[str, JobHandle] = {}
    thread = threading.Thread(target=lambda: handles.update(first=first.start(keyed())))
    thread.start()
    try:
        assert hold.inserted.wait(STARTUP_SECONDS)
        with pytest.raises(JournalBusy):
            second.start(keyed())
        assert (spawns.workers, second.list_jobs()) == ([], [])
    finally:
        hold.released.set()
        thread.join()
    assert handles["first"].status is JobStatus.running
    assert claims(project) == {handles["first"].job_id: KEY}
    assert len(spawns.workers) == 1


def test_a_keyed_start_whose_journal_open_times_out_on_its_check_raises_busy_and_spawns_nothing(
    project: Path, services: ExitStack, monkeypatch: pytest.MonkeyPatch, spawns: Spawns
) -> None:
    """FR-025: an open whose integrity check passes its deadline can't read the key's claim, so a keyed start
    answers jobs.journal_busy rather than run from memory; an unkeyed one still runs from memory, and the journal
    stays on, so once the check finishes the keyed start replays the job that holds the claim."""
    first = open_service(project, services, monkeypatch).start(keyed(python("pass")))
    wait_until(lambda: spawns.alive() == 0, STARTUP_SECONDS, what="spawns.alive() == 0")
    with monkeypatch.context() as patch:
        patch.setattr(database_module, "_QUICK_CHECK_S", -1.0)  # every check ends past its deadline
        later = open_service(project, services, monkeypatch)
        with pytest.raises(JournalBusy):
            later.start(keyed(python("pass")))
        assert (len(spawns.workers), later.list_jobs()) == (1, [])
        spawns.journaled = False
        unkeyed = later.start(
            JobStart(
                "jobs.start", {"kind": "kernel/build"}, JobSpec("kernel/build", SLEEP), finaliser=EMPTY_RESULT
            )
        )
        assert len(spawns.workers) == 2 and unkeyed.job_id not in rows(project)
    spawns.journaled = True
    assert later.start(keyed(python("pass"))).job_id == first.job_id
    assert len(spawns.workers) == 2


def test_a_keyed_start_whose_arguments_differ_only_as_true_and_1_is_not_a_retry_of_the_unconfirmed_one(
    project: Path, services: ExitStack, monkeypatch: pytest.MonkeyPatch, spawns: Spawns
) -> None:
    """The retry match compares canonical digests, as the claim does, so the second call reaches the claim
    check, which refuses it with jobs.key_conflict: another request holds the key."""
    faults = Faults()
    service = open_service(project, services, monkeypatch, faults)

    def flagged(clean: JsonValue) -> JobStart:
        arguments = {"kind": "kernel/build", "arguments": {"clean": clean}, "idempotency_key": KEY}
        return JobStart("jobs.start", arguments, JobSpec("kernel/build", SLEEP), finaliser=EMPTY_RESULT)

    faults.arm(COMMIT, "after")
    undetermined(service, flagged(True))
    [job_id] = rows(project)
    with pytest.raises(KeyConflict):
        service.start(flagged(1))
    assert [handle.job_id for handle in service.list_jobs()] == [job_id]  # the first, spawned by the reread
    assert len(spawns.workers) == 1


def test_a_failure_before_the_commit_leaves_no_row_no_worker_and_the_key_unclaimed(
    project: Path, services: ExitStack, monkeypatch: pytest.MonkeyPatch, spawns: Spawns
) -> None:
    faults = Faults()
    service = open_service(project, services, monkeypatch, faults)
    faults.arm(INSERT)
    with pytest.raises(JournalWriteFailed):
        service.start(keyed())
    assert (rows(project), spawns.workers, service.list_jobs()) == ({}, [], [])
    handle = service.start(keyed())  # the key was never claimed
    assert claims(project) == {handle.job_id: KEY}


def test_a_fresh_run_that_fails_before_its_commit_leaves_the_old_row_and_its_claim_as_they_were(
    project: Path, services: ExitStack, monkeypatch: pytest.MonkeyPatch, spawns: Spawns
) -> None:
    """FR-024, FR-028: the claim's clear and the insert roll back together. resultPath and resultSha256 stay
    null until the finaliser (B5), so the row's bytes stand for them."""
    faults = Faults()
    service = open_service(project, services, monkeypatch, faults)
    old = service.start(keyed(python("raise SystemExit(3)")))
    assert finished(service, old.job_id).status is JobStatus.failed
    before = raw_row(project, old.job_id)
    assert before[0] == KEY
    faults.arm(INSERT)  # after the clear of the old row's claim, in the same transaction
    with pytest.raises(JournalWriteFailed):
        service.start(keyed(python("raise SystemExit(3)")))
    assert raw_row(project, old.job_id) == before
    assert set(rows(project)) == {old.job_id}
    assert len(spawns.workers) == 1


def test_a_commit_that_rolled_back_spawns_nothing_and_an_overlapping_retry_starts_one_job(
    project: Path, services: ExitStack, monkeypatch: pytest.MonkeyPatch, spawns: Spawns
) -> None:
    faults = Faults()
    first = open_service(project, services, monkeypatch, faults)
    second = open_service(project, services, monkeypatch)
    faults.arm(COMMIT)  # the COMMIT raises and its transaction rolls back
    undetermined(first, keyed())
    assert (rows(project), spawns.workers) == ({}, [])

    barrier = threading.Barrier(2)
    handles: dict[str, JobHandle] = {}

    def start(name: str, service: JobService) -> None:
        barrier.wait()
        handles[name] = service.start(keyed())

    threads = [threading.Thread(target=start, args=pair) for pair in (("first", first), ("second", second))]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()
    assert handles["first"].job_id == handles["second"].job_id  # the later one replayed the other's job
    assert claims(project) == {handles["first"].job_id: KEY}  # one row, one claim
    assert len(spawns.workers) == 1


def test_a_commit_that_committed_spawns_its_row_once_on_the_retry_and_another_service_replays_it(
    project: Path, services: ExitStack, monkeypatch: pytest.MonkeyPatch, spawns: Spawns
) -> None:
    faults = Faults()
    first = open_service(project, services, monkeypatch, faults)
    second = open_service(project, services, monkeypatch)
    faults.arm(COMMIT, "after")  # the row reached the file, then the COMMIT raised
    undetermined(first, keyed())
    [job_id] = rows(project)
    assert spawns.workers == []

    replayed = second.start(keyed())
    assert (replayed.job_id, replayed.status) == (job_id, JobStatus.queued)
    assert spawns.workers == []

    retried = first.start(keyed())
    assert (retried.job_id, retried.status) == (job_id, JobStatus.running)
    assert first.start(keyed()).job_id == job_id
    assert second.start(keyed()).status is JobStatus.running
    assert len(spawns.workers) == 1
    assert claims(project) == {job_id: KEY}


def test_a_failed_reread_spawns_nothing_until_a_reread_confirms_the_row(
    project: Path, services: ExitStack, monkeypatch: pytest.MonkeyPatch, spawns: Spawns
) -> None:
    faults = Faults()
    service = open_service(project, services, monkeypatch, faults)
    faults.arm(REREAD, times=2)  # the start's reread and the retry's
    undetermined(service, keyed())
    undetermined(service, keyed())  # still unread: still undetermined
    [job_id] = rows(project)
    assert spawns.workers == []
    assert [handle.job_id for handle in service.list_jobs()] == [job_id]  # the next journal access spawned it
    assert service.start(keyed()).job_id == job_id
    assert len(spawns.workers) == 1


def test_an_unkeyed_start_whose_reread_failed_is_spawned_once_by_its_retry(
    project: Path, services: ExitStack, monkeypatch: pytest.MonkeyPatch, spawns: Spawns
) -> None:
    faults = Faults()
    service = open_service(project, services, monkeypatch, faults)
    start = JobStart(
        "jobs.start",
        {"kind": "kernel/build", "arguments": {}},
        JobSpec("kernel/build", SLEEP),
        finaliser=EMPTY_RESULT,
    )
    faults.arm(REREAD)
    undetermined(service, start)
    [job_id] = rows(project)
    assert service.start(start).job_id == job_id
    assert len(spawns.workers) == 1


def test_an_unkeyed_retry_after_another_call_spawned_its_start_answers_that_job(
    project: Path, services: ExitStack, monkeypatch: pytest.MonkeyPatch, spawns: Spawns
) -> None:
    faults = Faults()
    service = open_service(project, services, monkeypatch, faults)
    start = JobStart(
        "jobs.start",
        {"kind": "kernel/build", "arguments": {}},
        JobSpec("kernel/build", SLEEP),
        finaliser=EMPTY_RESULT,
    )
    faults.arm(REREAD)
    undetermined(service, start)
    [job_id] = rows(project)
    assert [handle.job_id for handle in service.list_jobs()] == [job_id]  # this call's reread spawned it
    assert service.start(start).job_id == job_id  # the advertised retry, not a second worker
    assert len(spawns.workers) == 1


def test_following_the_saved_retry_after_the_caller_edits_its_nested_arguments_repeats_the_call_as_made(
    project: Path, services: ExitStack, monkeypatch: pytest.MonkeyPatch, spawns: Spawns
) -> None:
    """The advertised retry is a deep copy. A caller that keeps the action, edits its own nested options for
    another call, then follows the action, repeats the original call: one worker, the same job."""
    faults = Faults()
    service = open_service(project, services, monkeypatch, faults)
    options: dict[str, JsonValue] = {"clean": True}
    start = JobStart(
        "jobs.start",
        {"kind": "kernel/build", "arguments": options},
        JobSpec("kernel/build", SLEEP),
        finaliser=EMPTY_RESULT,
    )
    faults.arm(REREAD)
    retry = undetermined(service, start).retry
    assert retry is not None
    [job_id] = rows(project)
    assert [handle.job_id for handle in service.list_jobs()] == [job_id]  # the reread spawned it
    options["clean"] = False  # the caller reuses its options for another call
    again = JobStart(
        retry.tool, dict(retry.arguments), JobSpec("kernel/build", SLEEP), finaliser=EMPTY_RESULT
    )
    assert service.start(again).job_id == job_id
    assert len(spawns.workers) == 1


def test_a_caller_editing_its_nested_arguments_before_the_start_is_confirmed_leaves_the_row_it_wrote(
    project: Path, services: ExitStack, monkeypatch: pytest.MonkeyPatch, spawns: Spawns
) -> None:
    """The journal entry is a deep copy. A caller that grows its nested options past the entry depth while the
    start is unconfirmed doesn't change the row: the late spawn still writes running, which another service reads."""
    faults = Faults()
    service = open_service(project, services, monkeypatch, faults)
    options: dict[str, JsonValue] = {"clean": True}
    start = JobStart(
        "jobs.start",
        {"kind": "kernel/build", "arguments": options},
        JobSpec("kernel/build", SLEEP),
        finaliser=EMPTY_RESULT,
    )
    faults.arm(REREAD)
    undetermined(service, start)
    [job_id] = rows(project)
    deep: dict[str, JsonValue] = {}
    options["deep"] = deep
    for _ in range(MAX_ARGUMENTS_DEPTH + 5):
        deep["x"] = {}
        deep = deep["x"]  # type: ignore[assignment]
    assert [handle.job_id for handle in service.list_jobs()] == [job_id]  # the reread spawned it
    other = open_service(project, services, monkeypatch)
    assert other.status(job_id).status is JobStatus.running
    assert len(spawns.workers) == 1


def test_a_keyed_retry_after_its_start_was_confirmed_late_matches_the_call_as_made_not_the_callers_changed_mapping(
    project: Path, services: ExitStack, monkeypatch: pytest.MonkeyPatch, spawns: Spawns
) -> None:
    """The service captures the undetermined call's identity when it records the start. A caller that changes
    its arguments mapping afterwards makes a different request, which reaches the claim check and is refused."""
    faults = Faults()
    service = open_service(project, services, monkeypatch, faults)
    arguments: dict[str, JsonValue] = {"kind": "kernel/build", "arguments": {"clean": True}}
    arguments["idempotency_key"] = KEY
    faults.arm(REREAD)
    undetermined(
        service, JobStart("jobs.start", arguments, JobSpec("kernel/build", SLEEP), finaliser=EMPTY_RESULT)
    )
    [job_id] = rows(project)
    assert [handle.job_id for handle in service.list_jobs()] == [job_id]  # the reread spawned it
    arguments["arguments"] = {"clean": False}
    with pytest.raises(KeyConflict):
        service.start(
            JobStart("jobs.start", arguments, JobSpec("kernel/build", SLEEP), finaliser=EMPTY_RESULT)
        )
    assert len(spawns.workers) == 1


def test_an_undetermined_start_whose_commit_turned_the_journal_off_is_dropped_and_its_keyed_retry_is_refused(
    project: Path, services: ExitStack, monkeypatch: pytest.MonkeyPatch, spawns: Spawns
) -> None:
    """Nothing can confirm the first start, and it was never spawned. Its keyed retry can't claim the key with the
    journal off, so it is refused (FR-025), and the same call without the key runs from memory."""
    faults = Faults()
    service = open_service(project, services, monkeypatch, faults)
    faults.arm(COMMIT, code=sqlite3.SQLITE_READONLY)
    undetermined(service, keyed())
    spawns.journaled = False
    with pytest.raises(JournalUnavailableRefusal):
        service.start(keyed())
    assert (rows(project), spawns.workers, service.list_jobs()) == ({}, [], [])
    unkeyed = {name: value for name, value in keyed().arguments.items() if name != "idempotency_key"}
    handle = service.start(
        JobStart("jobs.start", unkeyed, JobSpec("kernel/build", SLEEP), finaliser=EMPTY_RESULT)
    )
    assert handle.status is JobStatus.running
    assert (rows(project), len(spawns.workers)) == ({}, 1)


def test_closing_spawns_no_unconfirmed_start(
    project: Path, services: ExitStack, monkeypatch: pytest.MonkeyPatch, spawns: Spawns
) -> None:
    faults = Faults()
    service = open_service(project, services, monkeypatch, faults)
    faults.arm(COMMIT, "after")
    undetermined(service, keyed())
    service.close()
    assert spawns.workers == []
    assert [row["status"] for row in rows(project).values()] == ["queued"]


def test_a_launch_that_fails_after_the_confirmed_commit_ends_the_row_failed_and_the_key_starts_fresh(
    project: Path, services: ExitStack, monkeypatch: pytest.MonkeyPatch, spawns: Spawns
) -> None:
    """FR-024: the ported test_a_program_that_cannot_start_leaves_no_record, under the commit-first rule."""
    service = open_service(project, services, monkeypatch)
    with pytest.raises(FileNotFoundError):
        service.start(keyed(["benchhand-no-such-program"]))
    [failed] = rows(project).values()
    assert (failed["status"], failed["error"]) == ("failed", service_module.LAUNCH_FAILED)
    fresh = service.start(keyed())
    assert fresh.job_id != failed["jobId"] and fresh.status is JobStatus.running
    assert claims(project) == {failed["jobId"]: None, fresh.job_id: KEY}
    assert rows(project)[failed["jobId"]]["idempotencyKey"] == KEY  # the old row keeps its request key
    assert len(spawns.workers) == 1
