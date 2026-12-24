# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""Idempotency keys on a start (spec 004 FR-019 to FR-028, FR-044, SC-002, SC-003, SC-007; research R5; critique
C1; security review S6): research R5's table of replay, conflict and fresh run, the claim that moves on a fresh run,
and the refusal of a keyed start while the journal is unavailable.

Services share one real project and its state database; workers are real processes, counted as they are spawned.
"""

from __future__ import annotations

import os
import sqlite3
import threading
from collections.abc import Callable, Iterator
from contextlib import ExitStack, closing, contextmanager, suppress
from functools import partial
from pathlib import Path
from typing import Any

import pytest
from benchhand_contracts.models.jobs.job_schema import JobHandle, JobJournalEntry, JobSettings, JobStatus
from benchhand_core.jobs import (
    JobService,
    JobSpec,
    JobStart,
    JournalUnavailableRefusal,
    KeyConflict,
    recovery,
)
from benchhand_core.jobs import process as process_module
from benchhand_core.jobs import service as service_module
from benchhand_core.jobs.database import JobsDatabaseFile
from benchhand_core.jobs.journal import JobJournal, JournalOffReason, StartTransaction
from benchhand_core.jobs.process import SupervisedProcess
from benchhand_core.jobs.recovery import OwnerState
from conftest import Pids
from job_support import (
    EMPTY_RESULT,
    STARTUP_SECONDS,
    python,
    rows,
    service_child,
)
from pydantic import JsonValue
from wait_support import wait_until

KEY = "build:LMP-0003"
SLEEP = python("import time; time.sleep(600)")
CALL: dict[str, JsonValue] = {
    "kind": "kernel/build",
    "arguments": {"version": "LMP-0003"},
    "idempotency_key": KEY,
}
UNKEYED_CALL = {name: value for name, value in CALL.items() if name != "idempotency_key"}


def keyed(argv: list[str] = SLEEP, *, tool: str = "jobs.start", **changes: JsonValue) -> JobStart:
    """A start of CALL by `tool`, with the call's fields that `changes` names replaced."""
    return JobStart(tool, CALL | changes, JobSpec("kernel/build", argv), finaliser=EMPTY_RESULT)


def claims(project: Path) -> dict[str, str | None]:
    """Each row's claim_key column, by job id."""
    with closing(sqlite3.connect(project / ".benchhand" / "jobs.sqlite")) as connection:
        return dict(connection.execute("SELECT job_id, claim_key FROM jobs").fetchall())


def same_job(handle: JobHandle) -> tuple[Any, ...]:
    """What a replay shows of the job that ran (FR-044)."""
    return handle.job_id, handle.created_at, handle.idempotency_key, handle.inputs_digest


def finished(service: JobService, job_id: str) -> JobHandle:
    wait_until(
        lambda: service.status(job_id).status in service_module.TERMINAL,
        STARTUP_SECONDS,
        what="service.status(job_id).status in service_module.TERMINAL",
    )
    return service.status(job_id)


@pytest.fixture
def spawned(monkeypatch: pytest.MonkeyPatch) -> list[SupervisedProcess]:
    """Every worker this process spawned, in order."""
    workers: list[SupervisedProcess] = []

    def spawn(*args: Any, **kwargs: Any) -> SupervisedProcess:
        workers.append(SupervisedProcess(*args, **kwargs))
        return workers[-1]

    monkeypatch.setattr(process_module, "SupervisedProcess", spawn)
    return workers


@pytest.fixture
def services() -> Iterator[ExitStack]:
    with ExitStack() as stack:
        yield stack


def open_service(project: Path, services: ExitStack) -> JobService:
    return services.enter_context(JobService(project, grace_seconds=0.5))


def test_twenty_concurrent_keyed_starts_with_the_same_inputs_start_exactly_one_process(
    project: Path, services: ExitStack, monkeypatch: pytest.MonkeyPatch, spawned: list[SupervisedProcess]
) -> None:
    """SC-002, FR-023. Ports reference test_store.py:216, test_concurrent_writers_of_one_key_leave_exactly_one_record:
    twenty services in one process, each starting on a thread of its own, leave one row with the claim and one
    process, and every start answers that job."""
    wait = JobSettings(
        writer_wait_ms=int(STARTUP_SECONDS * 1000)
    )  # contention on a loaded host isn't the test
    monkeypatch.setattr(service_module, "JobJournal", partial(JobJournal, settings=wait))
    starters = [open_service(project, services) for _ in range(20)]
    barrier = threading.Barrier(len(starters))
    answers: list[JobHandle | Exception] = []

    def start(service: JobService) -> None:
        barrier.wait()
        try:
            answers.append(service.start(keyed()))
        except Exception as error:  # noqa: BLE001 - every answer is asserted below
            answers.append(error)

    threads = [threading.Thread(target=start, args=(service,)) for service in starters]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()
    job_ids = {answer.job_id for answer in answers if isinstance(answer, JobHandle)}
    assert len(answers) == 20 and len(job_ids) == 1, answers
    assert len(spawned) == 1
    assert claims(project) == {job_ids.pop(): KEY}


@pytest.mark.parametrize(
    "other",
    [keyed(arguments={"version": "LMP-0004"}), keyed(tool="version.parts")],
    ids=["other arguments", "another tool"],
)
def test_the_same_key_with_other_inputs_or_another_tool_is_refused_with_key_conflict_and_starts_nothing(
    project: Path, services: ExitStack, spawned: list[SupervisedProcess], other: JobStart
) -> None:
    """SC-003, FR-022. Ports reference test_store.py:205,
    test_the_first_writer_of_a_key_wins_and_a_different_second_record_is_a_finding: the first start keeps the key
    and its row, and the refusal names the key and the job that holds it."""
    service = open_service(project, services)
    first = service.start(keyed())
    before = rows(project)
    with pytest.raises(KeyConflict) as raised:
        service.start(other)
    refusal = raised.value
    assert refusal.code == "jobs.key_conflict"
    assert KEY in str(refusal)
    assert [(action.tool, action.arguments) for action in refusal.next_actions] == [
        ("jobs.status", {"job_id": first.job_id})
    ]
    assert rows(project) == before
    assert claims(project) == {first.job_id: KEY}
    assert len(spawned) == 1
    assert [handle.job_id for handle in service.list_jobs()] == [first.job_id]


@pytest.mark.parametrize("ending", [JobStatus.failed, JobStatus.cancelled])
def test_a_key_whose_job_failed_or_was_cancelled_starts_a_fresh_run_and_the_old_job_keeps_its_request_key(
    project: Path, services: ExitStack, spawned: list[SupervisedProcess], ending: JobStatus
) -> None:
    """FR-028, critique C1. Ports reference test_store.py:229, test_a_stale_record_gives_way_to_the_next_claim: the
    claim moves to the fresh run, and the old job id still answers its final status with the key it ran under,
    here and from another service."""
    service = open_service(project, services)
    if ending is JobStatus.failed:
        old = service.start(keyed(python("raise SystemExit(3)")))
        assert finished(service, old.job_id).status is JobStatus.failed
    else:
        old = service.start(keyed())
        assert service.cancel(old.job_id).status is JobStatus.cancelled
    fresh = service.start(keyed())
    assert fresh.job_id != old.job_id
    assert (fresh.status, fresh.idempotency_key, fresh.inputs_digest) == (
        JobStatus.running,
        KEY,
        old.inputs_digest,
    )
    assert claims(project) == {old.job_id: None, fresh.job_id: KEY}
    assert rows(project)[old.job_id]["idempotencyKey"] == KEY
    for asked in (service, open_service(project, services)):
        answer = asked.status(old.job_id)
        assert (answer.status, answer.idempotency_key) == (ending, KEY)
    assert len(spawned) == 2


def test_a_keyed_start_below_the_limit_starts_fresh_once_its_key_s_failed_job_ended_with_no_poll(
    project: Path, services: ExitStack, spawned: list[SupervisedProcess]
) -> None:
    """PR #1158 delta review (P2): a job of the key that failed and that no one polled still reads `running` in
    the journal. A keyed start below `max_running_jobs` reaps it first, so it starts a fresh run rather than
    replay the old row, and the old job answers `failed`."""
    service = open_service(project, services)
    old = service.start(keyed(python("raise SystemExit(3)")))
    spawned[0].wait(STARTUP_SECONDS)
    fresh = service.start(keyed())
    assert fresh.job_id != old.job_id
    assert (fresh.status, service.status(old.job_id).status) == (JobStatus.running, JobStatus.failed)
    assert claims(project) == {old.job_id: None, fresh.job_id: KEY}
    assert len(spawned) == 2


def test_an_interrupted_jobs_rerun_call_with_its_key_starts_a_fresh_run_under_that_key(
    project: Path, services: ExitStack, pids: Pids, spawned: list[SupervisedProcess]
) -> None:
    """FR-028, FR-012: the re-run call of a job whose service was killed carries the key, and making it starts a
    fresh run that takes the claim, while the old job answers `interrupted`."""
    owner = service_child(project, [("jobs.start", CALL, "kernel/build", SLEEP)])
    [old_id] = owner.job_ids
    pids.known += [owner.process.pid, rows(project)[old_id]["process"]["pid"]]
    owner.kill()
    service = open_service(project, services)
    call = service.rerun_call(old_id)
    assert call.arguments == CALL
    fresh = service.start(
        JobStart(call.tool, call.arguments, JobSpec("kernel/build", SLEEP), finaliser=EMPTY_RESULT)
    )
    assert (fresh.status, fresh.idempotency_key) == (JobStatus.running, KEY)
    assert claims(project) == {old_id: None, fresh.job_id: KEY}
    assert service.status(old_id).status is JobStatus.interrupted
    assert len(spawned) == 1


def test_a_keyed_start_judges_the_claim_holder_whose_service_died_after_this_one_opened(
    project: Path,
    services: ExitStack,
    pids: Pids,
    spawned: list[SupervisedProcess],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Research R5, FR-055: the claim holder's owner is judged before the start transaction, never while it holds
    the writer. While its owner runs, the start replays it; once its owner and the job's supervisor are gone, the
    same start writes it `interrupted` and runs fresh."""
    writer_held = held_writer(monkeypatch)
    judged_while_held: list[bool] = []

    def judge(entry: JobJournalEntry) -> OwnerState:
        judged_while_held.append(bool(writer_held))
        return recovery.judge_owner(entry)

    monkeypatch.setattr(service_module, "judge_owner", judge)
    owner = service_child(project, [("jobs.start", CALL, "kernel/build", SLEEP)])
    [old_id] = owner.job_ids
    pids.known += [owner.process.pid, rows(project)[old_id]["process"]["pid"]]
    try:
        service = open_service(project, services)
        assert service.start_report.interrupted == ()
        assert service.start(keyed()).job_id == old_id
    finally:
        owner.kill()
    entry = JobJournalEntry.model_validate(rows(project)[old_id])
    wait_until(
        lambda: recovery.judge_owner(entry) is OwnerState.gone,
        STARTUP_SECONDS,
        what="recovery.judge_owner(entry) is OwnerState.gone",
    )
    fresh = service.start(keyed())
    assert fresh.job_id != old_id
    assert rows(project)[old_id]["status"] == "interrupted"
    assert claims(project) == {old_id: None, fresh.job_id: KEY}
    assert len(spawned) == 1
    assert judged_while_held and not any(judged_while_held)


def held_writer(monkeypatch: pytest.MonkeyPatch) -> list[bool]:
    """A list that holds one item while a start transaction holds the writer, and none otherwise."""
    held: list[bool] = []
    start = JobJournal.start

    @contextmanager
    def holding(journal: JobJournal) -> Iterator[StartTransaction]:
        with start(journal) as transaction:
            held.append(True)
            try:
                yield transaction
            finally:
                held.pop()

    monkeypatch.setattr(JobJournal, "start", holding)
    return held


def judged(
    monkeypatch: pytest.MonkeyPatch, state: OwnerState, before: Callable[[], object] = lambda: None
) -> None:
    """Every owner of a claim holder judges `state`, after `before` runs."""

    def judge(entry: JobJournalEntry) -> OwnerState:
        before()
        return state

    monkeypatch.setattr(service_module, "judge_owner", judge)


@pytest.mark.parametrize("state", [OwnerState.owned, OwnerState.unverifiable])
def test_a_keyed_start_replays_a_claim_holder_whose_owner_is_not_gone(
    project: Path,
    services: ExitStack,
    spawned: list[SupervisedProcess],
    monkeypatch: pytest.MonkeyPatch,
    state: OwnerState,
) -> None:
    """Research R5, R6: an owner that runs, or one that can't be checked from here, leaves its row as written, and the
    start replays it."""
    first = open_service(project, services)
    second = open_service(project, services)  # opened first: its own start judges every row too (FR-011)
    old = first.start(keyed())
    judged(monkeypatch, state)
    assert second.start(keyed()).job_id == old.job_id
    assert rows(project)[old.job_id]["status"] == "running"
    assert claims(project) == {old.job_id: KEY}
    assert len(spawned) == 1


def test_a_claim_holder_that_changed_after_it_was_judged_gone_is_not_written_interrupted(
    project: Path, services: ExitStack, spawned: list[SupervisedProcess], monkeypatch: pytest.MonkeyPatch
) -> None:
    """Research R5: the start transaction reads the holder again. Cancelled between the judging and the transaction,
    it keeps its own final status, and the start takes the table as the row now reads: a fresh run."""
    first = open_service(project, services)
    second = open_service(project, services)
    old = first.start(keyed())
    judged(monkeypatch, OwnerState.gone, before=lambda: first.cancel(old.job_id))
    fresh = second.start(keyed())
    assert fresh.job_id != old.job_id
    assert rows(project)[old.job_id]["status"] == "cancelled"
    assert claims(project) == {old.job_id: None, fresh.job_id: KEY}
    assert len(spawned) == 2


def test_a_key_conflict_is_refused_before_the_claim_holder_is_judged_or_written(
    project: Path, services: ExitStack, spawned: list[SupervisedProcess], monkeypatch: pytest.MonkeyPatch
) -> None:
    """FR-022: another request's start is refused with jobs.key_conflict whatever the holder's owner, so a failed
    recovery write can't stand in for the conflict."""
    old = open_service(project, services).start(keyed())
    second = open_service(project, services)
    judged(monkeypatch, OwnerState.gone)

    def failing(transaction: StartTransaction, entry: JobJournalEntry) -> None:
        raise RuntimeError("the recovery write failed")

    monkeypatch.setattr(StartTransaction, "write", failing)
    with pytest.raises(KeyConflict) as raised:
        second.start(keyed(arguments={"version": "LMP-0004"}))
    assert raised.value.job_id == old.job_id
    assert rows(project)[old.job_id]["status"] == "running"
    assert len(spawned) == 1


def test_a_key_with_no_row_starts_a_new_job_and_after_the_database_is_rebuilt_an_earlier_key_starts_fresh(
    project: Path, services: ExitStack, spawned: list[SupervisedProcess]
) -> None:
    """FR-027, SC-007: a key the journal never saw starts a job; a succeeded one replays while its row lasts; once
    the state database is deleted and rebuilt, the same key starts a new job."""
    with JobService(project, grace_seconds=0.5) as service:
        first = service.start(keyed(python("pass")))
        assert claims(project) == {first.job_id: KEY}
        assert finished(service, first.job_id).status is JobStatus.succeeded
        assert same_job(service.start(keyed(python("pass")))) == same_job(first)
    for suffix in ("", "-wal", "-shm"):
        Path(f"{project / '.benchhand' / 'jobs.sqlite'}{suffix}").unlink(missing_ok=True)
    later = open_service(project, services)
    again = later.start(keyed())
    assert again.job_id != first.job_id and again.status is JobStatus.running
    assert claims(project) == {again.job_id: KEY}
    assert len(spawned) == 2


@pytest.mark.skipif(os.geteuid() == 0, reason="root writes a read-only file")
def test_a_keyed_start_while_the_journal_is_unavailable_is_refused_with_the_same_keyed_start_first(
    project: Path, services: ExitStack, spawned: list[SupervisedProcess]
) -> None:
    """FR-025, security review S6: the refusal says why, its first next action is the same start with the same key,
    to make in a new session once the cause is fixed, and the start without the key is a separate choice that warns
    of a second run. With no job of the key in this session there is no jobs.status action. An unkeyed start still
    runs (A-5)."""
    database = project.resolve() / ".benchhand" / "jobs.sqlite"
    JobService(project).close()
    database.chmod(0o444)
    service = open_service(project, services)
    assert service.start_report.journal_off_reason is JournalOffReason.read_only
    with pytest.raises(JournalUnavailableRefusal) as raised:
        service.start(keyed())
    refusal = raised.value
    assert refusal.code == "jobs.journal_unavailable"
    assert "read_only" in str(refusal)
    same, keyless = refusal.next_actions
    assert (same.tool, same.arguments) == ("jobs.start", CALL)
    assert str(database) in same.reason and "read_only" in same.reason
    assert "open a new session" in same.reason
    assert (keyless.tool, keyless.arguments) == ("jobs.start", UNKEYED_CALL)
    assert "twice" in keyless.reason
    assert (spawned, service.list_jobs()) == ([], [])
    unkeyed = service.start(
        JobStart(
            "jobs.start", keyless.arguments or {}, JobSpec("kernel/build", SLEEP), finaliser=EMPTY_RESULT
        )
    )
    assert unkeyed.status is JobStatus.running


@pytest.mark.parametrize("runs", [True, False], ids=["running", "finished"])
def test_a_keyed_start_refused_for_the_journal_offers_the_status_of_this_sessions_job_of_the_key(
    project: Path, monkeypatch: pytest.MonkeyPatch, spawned: list[SupervisedProcess], runs: bool
) -> None:
    """FR-025: the journal turns off after a job was started with the key. While that job runs, the keyed start's
    second next action is jobs.status of that job, between the keyed start and the keyless choice; once it
    finished, there is no jobs.status action. Nothing else is spawned."""
    connections: list[sqlite3.Connection] = []

    class RecordingStateDatabase(JobsDatabaseFile):
        def connect(self, wait_ms: int) -> sqlite3.Connection:
            connections.append(super().connect(wait_ms))
            return connections[-1]

    monkeypatch.setattr(service_module, "JobsDatabaseFile", RecordingStateDatabase)
    service = JobService(project, grace_seconds=0.5)
    try:
        earlier = service.start(keyed(SLEEP if runs else python("pass")))
        if not runs:
            assert finished(service, earlier.job_id).status is JobStatus.succeeded
        connections[-1].execute("PRAGMA query_only = ON")  # every write now fails with SQLITE_READONLY
        service.start(
            JobStart("jobs.start", UNKEYED_CALL, JobSpec("kernel/build", SLEEP), finaliser=EMPTY_RESULT)
        )  # turns it off
        with pytest.raises(JournalUnavailableRefusal) as raised:
            service.start(keyed())
        actions = [(action.tool, action.arguments) for action in raised.value.next_actions]
        assert actions == [
            ("jobs.start", CALL),
            *([("jobs.status", {"job_id": earlier.job_id})] if runs else []),
            ("jobs.start", UNKEYED_CALL),
        ]
        assert (service.status(earlier.job_id).status is JobStatus.running) is runs
        assert len(spawned) == 2
    except BaseException:
        with suppress(ExceptionGroup):
            service.close()
        raise
    if not runs:
        service.close()
        return
    with pytest.raises(ExceptionGroup):  # the running job's outcome, which the journal, off, never took
        service.close()


def test_a_keyed_start_in_a_second_service_replays_the_firsts_running_then_succeeded_job(
    project: Path, services: ExitStack, spawned: list[SupervisedProcess], tmp_path: Path
) -> None:
    """FR-021, FR-044: the replay shows the job that ran, with its original jobId, createdAt, idempotencyKey and
    inputsDigest, while it runs and after it succeeded, and spawns nothing."""
    go = tmp_path / "go"
    waits = python(
        "import os, sys, time\ndeadline = time.monotonic() + 120\n"
        "while not os.path.exists(sys.argv[1]) and time.monotonic() < deadline: time.sleep(0.01)",
        str(go),
    )
    first = open_service(project, services)
    second = open_service(project, services)
    started = first.start(keyed(waits))
    replayed = second.start(keyed(waits))
    assert replayed.status is JobStatus.running
    assert same_job(replayed) == same_job(started)
    go.touch()
    assert finished(first, started.job_id).status is JobStatus.succeeded
    done = second.start(keyed(waits))
    assert done.status is JobStatus.succeeded
    assert same_job(done) == same_job(started)
    assert claims(project) == {started.job_id: KEY}
    assert len(spawned) == 1


def test_a_keyed_start_judges_an_orphaned_claim_holder_as_every_recovery_path_does(
    project: Path,
    services: ExitStack,
    spawned: list[SupervisedProcess],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Review #299 r2: startup and `jobs.status` write an `orphaned` row `interrupted` (FR-011), so the keyed start
    does too. Otherwise status would interrupt a row that the keyed start replays. The first service stands in for
    one whose owner is gone, so its own close can't record the row it no longer owns."""
    first = JobService(project, grace_seconds=0.5)
    second = open_service(project, services)
    old = first.start(keyed())
    judged(monkeypatch, OwnerState.orphaned)
    fresh = second.start(keyed())
    assert fresh.job_id != old.job_id
    assert rows(project)[old.job_id]["status"] == "interrupted"
    assert claims(project) == {old.job_id: None, fresh.job_id: KEY}
    with pytest.raises(ExceptionGroup):
        first.close()
