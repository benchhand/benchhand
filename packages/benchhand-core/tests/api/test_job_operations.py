# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The lifecycle operations start_job, job_status and cancel_job (spec 004 FR-029 to FR-032, FR-046, FR-047,
SC-009; research R7; critique C4, C8; task-level review T6, T10): typed outcomes over a real service, real
processes and the project's real state database, run in process.

Every case of data-model.md's finding table that these operations reach is answered with an outcome whose
finding carries that code, and none raises.
"""

from __future__ import annotations

import os
import re
import sqlite3
import sys
import threading
from collections.abc import Callable, Iterator, Sequence
from contextlib import ExitStack, closing
from dataclasses import dataclass, replace
from datetime import UTC, datetime
from functools import partial
from pathlib import Path
from typing import Any

import pytest
from benchhand_contracts.models.envelope.envelope_schema import EnvelopeStatus
from benchhand_contracts.models.jobs.job_schema import (
    JobJournalEntry,
    JobProgress,
    JobSettings,
    JobStatus,
    ProcessIdentity,
    ReRunCall,
)
from benchhand_contracts.models.jobs.tools_schema import JobStartInput
from benchhand_core.jobs import (
    Answered,
    JobKind,
    JobKinds,
    JobService,
    JobSpec,
    JobStart,
    Refused,
    Replayed,
    Started,
    Unknown,
    Unsupported,
    Unverifiable,
    WorkLaunch,
    WorkSpec,
    cancel_job,
    job_status,
)
from benchhand_core.jobs import process as process_module
from benchhand_core.jobs import service as service_module
from benchhand_core.jobs.journal import JobJournal, JobsStateDatabase, RowRefused, RowRule, StartUndetermined
from job_support import (
    EMPTY_RESULT,
    FAMILY,
    STARTUP_SECONDS,
    journal_row,
    python,
    rows,
    service_child,
    wait_until,
)
from pydantic import JsonValue

from api.chain_jobs import NO_ARGUMENTS, SYNTHETIC_START, completion_entry, start_job, start_kind_job

DATA_MODEL = Path(__file__).resolve().parents[4] / "specs" / "004-jobs" / "data-model.md"
SLEEP = python("import time; time.sleep(600)")
KEY = "build:LMP-0003"
CALL: dict[str, JsonValue] = {
    "kind": "kernel/build",
    "arguments": {"version": "LMP-0003"},
    "idempotency_key": KEY,
}
# The codes of the finding table that these three operations never answer, and why.
NOT_THESE_OPERATIONS = {
    "jobs.not_finalised": "jobs.result's (bhn-mol-zg6.4)",
    "jobs.result_missing": "jobs.result's (bhn-mol-zg6.4)",
    "jobs.result_too_large": "jobs.result's (bhn-mol-zg6.4)",
    "jobs.arguments_too_large": "superseded: the chain's argument bound refuses it first",
    "jobs.result_changed": "superseded: a read doesn't compare the digest",
}

Outcome = Any  # one of the operations' outcomes
Pids = Any  # tests/conftest.py's Pids fixture, which tests/api can't import by name


def keyed(argv: Sequence[str] = SLEEP, **changes: JsonValue) -> JobStart:
    """A jobs.start call of CALL, with the fields `changes` names replaced."""
    return JobStart("jobs.start", CALL | changes, JobSpec("kernel/build", list(argv)), finaliser=EMPTY_RESULT)


def command(argv: Sequence[str]) -> JobStart:
    """An unkeyed jobs.start of the command `argv`."""
    return JobStart("jobs.start", NO_ARGUMENTS, JobSpec("kernel/build", list(argv)), finaliser=EMPTY_RESULT)


def waits_for(go: Path) -> list[str]:
    """A command that runs until the file `go` exists, then succeeds."""
    return python(
        "import os, sys, time\ndeadline = time.monotonic() + 120\n"
        "while not os.path.exists(sys.argv[1]) and time.monotonic() < deadline: time.sleep(0.01)",
        str(go),
    )


def final(service: JobService, job_id: str) -> Answered:
    def ended() -> bool:
        answer = job_status(service, job_id)
        return isinstance(answer, Answered) and answer.handle.status not in (
            JobStatus.queued,
            JobStatus.running,
        )

    assert wait_until(ended, STARTUP_SECONDS)
    answer = job_status(service, job_id)
    assert isinstance(answer, Answered)
    return answer


@pytest.fixture
def services() -> Iterator[ExitStack]:
    with ExitStack() as stack:
        yield stack


def open_service(project: Path, services: ExitStack) -> JobService:
    return services.enter_context(JobService(project, grace_seconds=0.5))


# -- the lifecycle -------------------------------------------------------------------------------------------------


def test_a_job_whose_starting_caller_was_abandoned_runs_on_and_a_second_caller_fetches_it_by_id(
    project: Path, services: ExitStack
) -> None:
    """FR-029, FR-030: the starting caller's thread starts the job, drops its answer and ends. The job runs on and
    is reported by its id, and a caller on another thread fetches that job's status: still running."""
    service = open_service(project, services)
    caller = threading.Thread(target=lambda: start_job(service, command(SLEEP)))  # the outcome is dropped
    caller.start()
    caller.join(STARTUP_SECONDS)
    assert not caller.is_alive()
    (reported,) = service.list_jobs()
    assert set(rows(project)) == {reported.job_id}
    answers: list[Outcome] = []
    second = threading.Thread(target=lambda: answers.append(job_status(service, reported.job_id)))
    second.start()
    second.join(STARTUP_SECONDS)
    (answer,) = answers
    assert isinstance(answer, Answered)
    assert (answer.handle.job_id, answer.handle.status) == (reported.job_id, JobStatus.running)


@pytest.mark.parametrize(
    ("code", "status"), [(0, JobStatus.succeeded), (3, JobStatus.failed)], ids=["succeeded", "failed"]
)
def test_a_fresh_service_answers_a_finished_jobs_recorded_final_status(
    project: Path, code: int, status: JobStatus
) -> None:
    """FR-032, T10: the service that ran the job is closed; a fresh one on the project, which never held the job,
    answers its recorded final status from the journal."""
    with JobService(project, grace_seconds=0.5) as first:
        started = start_job(first, command(python(f"raise SystemExit({code})")))
        assert isinstance(started, Started)
        recorded = final(first, started.handle.job_id).handle
    assert recorded.status is status
    with JobService(project, grace_seconds=0.5) as fresh:
        answer = job_status(fresh, recorded.job_id)
        assert fresh.list_jobs() == []
    assert isinstance(answer, Answered) and answer.rerun_call is None
    assert (answer.handle.status, answer.handle.exit_code, answer.handle.finished_at) == (
        status,
        code,
        recorded.finished_at,
    )


def test_cancel_job_twice_answers_cancelled_both_times_and_a_fresh_service_keeps_it(
    project: Path, pids: Pids, tmp_path: Path
) -> None:
    """FR-047: TERM, the grace period, then KILL stops a family that ignores TERM. The second cancel finds the job
    ended and answers the same status, and so does a fresh service's cancel."""
    written = tmp_path / "family"
    with JobService(project, grace_seconds=0.5) as service:
        started = start_job(service, command(python(FAMILY, str(written))))
        assert isinstance(started, Started)
        family = pids.family(written)
        job_id = started.handle.job_id
        answers = [cancel_job(service, job_id), cancel_job(service, job_id)]
        pids.assert_gone(*family)
    with JobService(project, grace_seconds=0.5) as fresh:
        answers.append(cancel_job(fresh, job_id))
    for answer in answers:
        assert isinstance(answer, Answered)
        assert answer.handle.status is JobStatus.cancelled
    assert rows(project)[job_id]["status"] == "cancelled"


def test_a_job_of_a_second_live_service_is_refused_with_owned_elsewhere_and_keeps_running(
    project: Path, services: ExitStack
) -> None:
    """FR-047, FR-013: the cancel is refused with jobs.owned_elsewhere and a jobs.status next action, nothing
    signals the job, and its status still answers running."""
    owner = service_child(project, [("jobs.start", {}, "kernel/build", SLEEP)])
    try:
        (job_id,) = owner.job_ids
        service = open_service(project, services)
        refused = cancel_job(service, job_id)
        assert isinstance(refused, Refused)
        assert (refused.status, refused.code) == (EnvelopeStatus.refused, "jobs.owned_elsewhere")
        assert [(action.tool, action.arguments) for action in refused.next_actions] == [
            ("jobs.status", {"job_id": job_id})
        ]
        answer = job_status(service, job_id)
        assert isinstance(answer, Answered) and answer.handle.status is JobStatus.running
    finally:
        owner.kill()


def test_a_replay_answers_the_running_job_then_the_succeeded_job(
    project: Path, services: ExitStack, tmp_path: Path
) -> None:
    """FR-021, critique C4: the same key and inputs replay the job that ran. While it runs the replay's status is
    running, which spec 24 answers pending; once it succeeded it is succeeded, which spec 24 answers ok."""
    go = tmp_path / "go"
    first = open_service(project, services)
    second = open_service(project, services)
    started = start_job(first, keyed(waits_for(go)))
    assert isinstance(started, Started) and started.handle.status is JobStatus.running
    running = start_job(second, keyed(waits_for(go)))
    assert isinstance(running, Replayed)
    assert (running.handle.job_id, running.status) == (started.handle.job_id, JobStatus.running)
    go.touch()
    assert final(first, started.handle.job_id).handle.status is JobStatus.succeeded
    for service in (first, second):
        succeeded = start_job(service, keyed(waits_for(go)))
        assert isinstance(succeeded, Replayed)
        assert (succeeded.handle.job_id, succeeded.status) == (started.handle.job_id, JobStatus.succeeded)
    assert set(rows(project)) == {started.handle.job_id}


def test_an_interrupted_job_answers_with_the_call_that_started_it(project: Path, services: ExitStack) -> None:
    """FR-011, FR-012: a job whose service was killed answers interrupted with its re-run call, the starting call's
    tool and arguments, key included. A cancel keeps that status and answers the same call."""
    owner = service_child(project, [("jobs.start", CALL, "kernel/build", SLEEP)])
    (job_id,) = owner.job_ids
    owner.kill()
    service = open_service(project, services)
    for answer in (job_status(service, job_id), cancel_job(service, job_id)):
        assert isinstance(answer, Answered)
        assert answer.handle.status is JobStatus.interrupted
        assert answer.rerun_call == ReRunCall(tool="jobs.start", arguments=CALL)


@pytest.mark.skipif(os.geteuid() == 0, reason="root writes a read-only file")
def test_an_unknown_job_while_the_journal_is_off_says_the_journal_is_unavailable(
    project: Path, services: ExitStack
) -> None:
    """Research R7: with the journal off, the id may have been journaled, so the unknown-job finding says so."""
    JobService(project).close()
    (project / ".benchhand" / "state.sqlite").chmod(0o444)
    answer = job_status(open_service(project, services), "earlier00001")
    assert isinstance(answer, Unknown) and answer.code == "jobs.unknown_job"
    assert "job journal is unavailable (read_only)" in answer.finding.message


# -- launches and errors outside the finding table ---------------------------------------------------------------


def launch_failed_job(service: JobService, outcome: Outcome) -> str:
    """The id of the one job of `service`, which `outcome` answers as `jobs.launch_failed`: failed, with that error."""
    assert isinstance(outcome, Refused), outcome
    assert (outcome.status, outcome.code) == (EnvelopeStatus.error, "jobs.launch_failed")
    (job,) = service.list_jobs()
    assert (job.status, job.error) == (JobStatus.failed, service_module.LAUNCH_FAILED)
    assert job.job_id in outcome.finding.message
    return job.job_id


def test_an_identity_probe_that_fails_at_launch_is_launch_failed_and_the_legacy_start_raises_it(
    project: Path, services: ExitStack, monkeypatch: pytest.MonkeyPatch
) -> None:
    """FR-050: the launch of the job's program fails when its supervisor's identity can't be probed, as when `ps`
    times out. The service records the job failed, and start_job answers jobs.launch_failed with the error's type,
    not its text. JobService.start raises the probe's error as before."""
    service = open_service(project, services)

    def timed_out(pid: int) -> str | None:
        raise Unsupported("ps timed out after 5 seconds") from TimeoutError("ps")

    monkeypatch.setattr(process_module, "process_identity", timed_out)
    outcome = start_job(service, command(SLEEP))
    launch_failed_job(service, outcome)
    assert isinstance(outcome, Refused)
    assert "Unsupported" in outcome.finding.message and "ps timed out" not in outcome.finding.message
    with pytest.raises(Unsupported, match="ps timed out") as raised:
        service.start(command(SLEEP))
    assert isinstance(raised.value.__cause__, TimeoutError)  # the probe's own cause survives the legacy start


def test_a_running_row_the_journal_refuses_stops_the_work_as_a_launch_failure(
    project: Path, services: ExitStack, monkeypatch: pytest.MonkeyPatch
) -> None:
    """#304 r3: a running row the journal refuses is part of the launch. The work is stopped and the job recorded
    failed, so start_job answers jobs.launch_failed, and no answer tells the caller to start work that runs."""
    service = open_service(project, services)
    write = JobJournal.write

    def refuse_running(journal: JobJournal, entry: Any) -> Any:
        if entry.status is JobStatus.running:
            raise RowRefused(RowRule.valid_entry)
        return write(journal, entry)

    monkeypatch.setattr(JobJournal, "write", refuse_running)
    outcome = start_job(service, command(SLEEP))
    monkeypatch.setattr(JobJournal, "write", write)
    launch_failed_job(service, outcome)
    assert isinstance(outcome, Refused)
    assert "RowRefused" in outcome.finding.message


def test_a_launch_failure_whose_failed_row_the_journal_refuses_is_not_called_recorded(
    project: Path, services: ExitStack, monkeypatch: pytest.MonkeyPatch
) -> None:
    """#304 r3: when the journal refuses the failed row of a launch that failed, the answer is the journal's error,
    never jobs.launch_failed, whose message says the row is written. Nothing runs."""
    service = open_service(project, services)
    write = JobJournal.write

    def refuse_failed(journal: JobJournal, entry: Any) -> Any:
        if entry.status is JobStatus.failed:
            raise RowRefused(RowRule.valid_entry)
        return write(journal, entry)

    def timed_out(pid: int) -> str | None:
        raise Unsupported("ps timed out after 5 seconds")

    monkeypatch.setattr(process_module, "process_identity", timed_out)
    monkeypatch.setattr(JobJournal, "write", refuse_failed)
    outcome = start_job(service, command(SLEEP))
    monkeypatch.setattr(JobJournal, "write", write)
    assert isinstance(outcome, Refused), outcome
    assert outcome.code == "jobs.journal_busy"
    assert "recorded failed" not in outcome.finding.message
    assert all(job.status is not JobStatus.running for job in service.list_jobs())


def test_a_launcher_that_refuses_its_input_raises_value_error(
    project: Path, services: ExitStack, monkeypatch: pytest.MonkeyPatch
) -> None:
    """#304 r2: a launcher's ValueError is the caller's bug (docs/contract/jobs.md), not jobs.launch_failed."""
    service = open_service(project, services)

    def refuses(launch: Any) -> Any:
        raise ValueError("bad launch input")

    monkeypatch.setattr(service_module, "_launcher_of", lambda spec: refuses)
    with pytest.raises(ValueError, match="bad launch input"):
        start_job(service, command(SLEEP))


def unconfirmed(*args: Any) -> None:
    """JobJournal.confirm_queued as if the reread after the commit failed."""
    raise StartUndetermined


def start_unconfirmed_then_retry(
    service: JobService, start: JobStart, monkeypatch: pytest.MonkeyPatch
) -> Outcome:
    """`start` once with the reread after its commit failing, then the same call again, whose reread confirms the
    row. The first answer is jobs.start_undetermined, with the journal's own uncertain message and the same call as
    its next action. Returns the retry's answer."""
    with monkeypatch.context() as patch:
        patch.setattr(JobJournal, "confirm_queued", unconfirmed)
        first = start_job(service, start)
    assert isinstance(first, Refused)
    assert (first.status, first.code) == (EnvelopeStatus.error, "jobs.start_undetermined")
    assert first.finding.message == str(StartUndetermined())
    assert [(action.tool, action.arguments) for action in first.next_actions] == [
        (SYNTHETIC_START, start.arguments)
    ]
    return start_job(service, start)


def test_a_retry_that_confirms_an_unconfirmed_start_answers_its_running_job_as_replayed(
    project: Path, services: ExitStack, monkeypatch: pytest.MonkeyPatch
) -> None:
    """FR-050: the retry spawns the confirmed row's job, which the earlier call started, so it is Replayed."""
    service = open_service(project, services)
    outcome = start_unconfirmed_then_retry(service, keyed(), monkeypatch)
    assert isinstance(outcome, Replayed)
    assert outcome.status is JobStatus.running
    assert set(rows(project)) == {outcome.handle.job_id}


def test_a_retry_whose_confirmed_start_fails_to_launch_answers_launch_failed(
    project: Path, services: ExitStack, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """FR-050: the retry confirms the row, its program is missing, and the start answers jobs.launch_failed, not
    the failed job as a replay. JobService.start, unchanged, answers the failed job's handle on such a retry and
    raises the launch's error on a fresh start."""
    service = open_service(project, services)
    missing = [str(tmp_path / "no-such-program")]
    start = keyed(missing)
    job_id = launch_failed_job(service, start_unconfirmed_then_retry(service, start, monkeypatch))
    assert rows(project)[job_id]["status"] == "failed"
    as_started = replace(start, tool=SYNTHETIC_START)  # the tool start_job's calls run as
    with pytest.raises(FileNotFoundError):
        service.start(as_started)  # the failed row's key starts a fresh run (FR-024), whose launch fails too
    legacy = replace(keyed(missing, idempotency_key="build:LMP-0004"), tool=SYNTHETIC_START)
    with monkeypatch.context() as patch:
        patch.setattr(JobJournal, "confirm_queued", unconfirmed)
        with pytest.raises(StartUndetermined):
            service.start(legacy)
    handle = service.start(legacy)
    assert (handle.status, handle.error) == (JobStatus.failed, service_module.LAUNCH_FAILED)
    assert len(rows(project)) == 3


class StopFails:
    """A work with no process of its own whose stop raises an OSError until `fail` is cleared."""

    provider_id = None

    def __init__(self) -> None:
        self.identity = ProcessIdentity(pid=os.getpid(), identity="an in-process work")
        self.fail = True

    def exited(self) -> bool:
        return False

    def settled(self) -> bool:
        return self.exited()

    def terminate(self, grace_seconds: float) -> int:
        if self.fail:
            raise OSError("the job's process group can't be signalled")
        return 1


def test_errors_outside_the_finding_table_raise_and_are_no_launch_failure(
    project: Path, services: ExitStack
) -> None:
    """A JobStart built wrong raises its ValueError. An OSError that stops a running job's work is no case of the
    finding table, so cancel_job raises it rather than answer jobs.launch_failed; the job runs on."""
    service = open_service(project, services)
    with pytest.raises(ValueError, match="needs a command"):
        start_job(service, command([]))
    work = StopFails()
    started = start_job(
        service,
        JobStart(
            "jobs.start",
            NO_ARGUMENTS,
            WorkSpec("provider/request", lambda launch: work),
            finaliser=EMPTY_RESULT,
        ),
    )
    assert isinstance(started, Started)
    try:
        with pytest.raises(OSError, match="can't be signalled"):
            cancel_job(service, started.handle.job_id)
        assert service.status(started.handle.job_id).status is JobStatus.running
    finally:
        work.fail = False  # the service's close stops it


# -- SC-009 ----------------------------------------------------------------------------------------------------------

JOURNAL_ROWS = 300
FEW_ROWS = 20


def fill_journal(project: Path, pids: Pids, count: int = JOURNAL_ROWS) -> list[str]:
    """Commit `count` succeeded rows of a service that ended: one through the journal, and copies of its
    columns under other ids, in one transaction. Returns their ids."""
    template = "perf00000000"
    queued = JobJournalEntry.model_validate(journal_row(project, pids, job_id=template, status="queued"))
    now = datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")
    done = queued.model_dump() | {"status": JobStatus.succeeded, "exit_code": 0, "started_at": now}
    journal = JobJournal(JobsStateDatabase(project))
    try:
        journal.write(JobJournalEntry.model_validate(done | {"finished_at": now}))
    finally:
        journal.close()
    ids = [f"perf{number:08d}" for number in range(count)]
    with closing(sqlite3.connect(project / ".benchhand" / "state.sqlite")) as connection:
        status, finished_at, entry = connection.execute(
            "SELECT status, finished_at, entry FROM jobs WHERE job_id = ?", (template,)
        ).fetchone()
        with connection:
            connection.executemany(
                "INSERT INTO jobs (job_id, claim_key, status, finished_at, entry) VALUES (?, NULL, ?, ?, ?)",
                [(job_id, status, finished_at, entry.replace(template, job_id)) for job_id in ids[1:]],
            )
    return ids


def test_a_fresh_service_answers_for_a_job_it_did_not_start_from_the_journal(
    project: Path, pids: Pids, services: ExitStack
) -> None:
    """SC-009: a fresh service asks for jobs it didn't start, so every answer comes from the journal through the
    public operation."""
    ids = fill_journal(project, pids)
    service = open_service(project, services)
    assert service.start_report.pruned == ()
    assert service.list_jobs() == []
    for job_id in (ids[0], ids[JOURNAL_ROWS // 2], ids[-1]):
        answer = job_status(service, job_id)
        assert isinstance(answer, Answered)
        assert (answer.handle.job_id, answer.handle.status, answer.rerun_call) == (
            job_id,
            JobStatus.succeeded,
            None,
        )
    assert service.list_jobs() == []


class StatementLog:
    """Each statement the journal's connections run, as SQLite's trace callback reports it."""

    def __init__(self, monkeypatch: pytest.MonkeyPatch) -> None:
        self.statements: list[str] = []
        connect = JobsStateDatabase.connect
        log = self.statements

        def traced(database: JobsStateDatabase, wait_ms: int) -> sqlite3.Connection:
            connection = connect(database, wait_ms)
            connection.set_trace_callback(log.append)
            return connection

        monkeypatch.setattr(JobsStateDatabase, "connect", traced)

    def on_the_jobs_table(self) -> list[str]:
        return [sql for sql in self.statements if "FROM jobs" in sql]


def status_statements(
    project: Path, pids: Pids, services: ExitStack, monkeypatch: pytest.MonkeyPatch, size: int
) -> tuple[str, list[str]]:
    """The asked id and the statements on the jobs table that one `job_status` of a fresh service runs, over a
    journal of `size` rows."""
    ids = fill_journal(project, pids, size)
    log = StatementLog(monkeypatch)
    service = open_service(project, services)
    log.statements.clear()
    asked = ids[size // 2]
    assert isinstance(job_status(service, asked), Answered)
    return asked, log.on_the_jobs_table()


def test_a_status_call_reads_only_the_row_of_the_job_it_asks_for(
    project: Path, pids: Pids, services: ExitStack, monkeypatch: pytest.MonkeyPatch
) -> None:
    """SC-009: the work of a status call is one row, however many the journal holds. It runs one statement on the
    jobs table, that row's by its primary key, and the plan of that statement is a search and not a scan."""
    asked, statements = status_statements(project, pids, services, monkeypatch, JOURNAL_ROWS)
    assert len(statements) == 1
    (read,) = statements
    assert read.endswith(f"FROM jobs WHERE job_id = '{asked}'")
    with closing(sqlite3.connect(project / ".benchhand" / "state.sqlite")) as connection:
        plan = [row[3] for row in connection.execute(f"EXPLAIN QUERY PLAN {read}")]
    assert plan == ["SEARCH jobs USING INDEX sqlite_autoindex_jobs_1 (job_id=?)"]


def test_a_status_call_runs_the_same_statements_over_a_small_journal_and_a_large_one(
    tmp_path: Path, pids: Pids, monkeypatch: pytest.MonkeyPatch
) -> None:
    """SC-009: the statements don't grow with the journal, so a status call is not linear in its rows."""
    runs = []
    for name, size in (("few", FEW_ROWS), ("many", JOURNAL_ROWS)):
        project = tmp_path / name
        project.mkdir()
        with ExitStack() as services:
            asked, statements = status_statements(project, pids, services, monkeypatch, size)
        runs.append([sql.replace(asked, "ID") for sql in statements])
    assert runs[0] == runs[1] and len(runs[0]) == 1


# -- the finding table -----------------------------------------------------------------------------------------------


def finding_table() -> dict[str, str]:
    """Each code of data-model.md's finding table, with its result: `error`, `refused` or `none`."""
    text = DATA_MODEL.read_text()
    section = text.split("## Finding codes", 1)[1].split("\n## ", 1)[0]
    return dict(re.findall(r"^\| `(jobs\.[a-z_]+)` \| [^|]+ \| `?(error|refused|none)", section, re.M))


@dataclass
class Case:
    """What a case of the finding table needs: the project, its services and the test's patches."""

    project: Path
    pids: Pids
    services: ExitStack
    monkeypatch: pytest.MonkeyPatch
    tmp_path: Path

    def service(self) -> JobService:
        return open_service(self.project, self.services)

    def start_kind(self, kind: JobKind[Any] | None, name: str) -> Outcome:
        kinds = JobKinds()
        if kind is not None:
            kinds.register(kind)
        arguments = {"fraction": None, "message": None}  # valid JobProgress arguments
        return start_kind_job(self.service(), kinds, JobStartInput(kind=name, arguments=arguments))


def unknown_job(case: Case) -> list[Outcome]:
    service = case.service()
    return [job_status(service, "nosuchjob001"), cancel_job(service, "nosuchjob001")]


def unknown_kind(case: Case) -> list[Outcome]:
    return [case.start_kind(None, "test/none")]


def executable_not_approved(case: Case) -> list[Outcome]:
    def factory(arguments: JobProgress) -> JobSpec:
        return JobSpec("test/report", ["/bin/echo", "hello"])

    kind = JobKind(
        "test/report", JobProgress, repeatable=True, factory=factory, executables=frozenset({sys.executable})
    )
    return [case.start_kind(kind, "test/report")]


def provider_not_approved(case: Case) -> list[Outcome]:
    def launcher(launch: WorkLaunch) -> Any:
        raise AssertionError("a refused provider's work is never launched")

    def factory(arguments: JobProgress) -> WorkSpec:
        return WorkSpec("test/provider", launcher, provider_id="provider-b")

    kind = JobKind(
        "test/provider",
        JobProgress,
        repeatable=False,
        factory=factory,
        providers=frozenset({"provider-a"}),
        recovery_action=ReRunCall(tool="test.recover", arguments={}),
    )
    return [case.start_kind(kind, "test/provider")]


def kind_requires_own_tool(case: Case) -> list[Outcome]:
    return [case.start_kind(None, "version/seal")]


def key_conflict(case: Case) -> list[Outcome]:
    service = case.service()
    assert isinstance(start_job(service, keyed()), Started)
    return [start_job(service, keyed(arguments={"version": "LMP-0004"}))]


def journal_unavailable(case: Case) -> list[Outcome]:
    if os.geteuid() == 0:
        pytest.skip("root writes a read-only file")
    JobService(case.project).close()
    (case.project / ".benchhand" / "state.sqlite").chmod(0o444)
    return [start_job(case.service(), keyed())]


def journal_busy(case: Case) -> list[Outcome]:
    settings = JobSettings(writer_wait_ms=50)
    case.monkeypatch.setattr(service_module, "JobJournal", partial(JobJournal, settings=settings))
    service = case.service()
    with closing(sqlite3.connect(case.project / ".benchhand" / "state.sqlite")) as writer:
        writer.execute("BEGIN IMMEDIATE")
        outcome = start_job(service, keyed())
        writer.execute("ROLLBACK")
    return [outcome]


def too_many_running(case: Case) -> list[Outcome]:
    service = JobService(case.project, grace_seconds=0.5, max_running_jobs=1)
    case.services.enter_context(service)
    assert isinstance(start_job(service, command(SLEEP)), Started)
    return [start_job(service, command(SLEEP))]


def start_undetermined(case: Case) -> list[Outcome]:
    case.monkeypatch.setattr(JobJournal, "confirm_queued", unconfirmed)
    return [start_job(case.service(), keyed())]


def launch_failed(case: Case) -> list[Outcome]:
    missing = str(case.tmp_path / "no-such-program")
    return [start_job(case.service(), command([missing]))]


def owned_elsewhere(case: Case) -> list[Outcome]:
    owner = service_child(case.project, [("jobs.start", {}, "kernel/build", SLEEP)])
    case.services.callback(owner.kill)
    return [cancel_job(case.service(), owner.job_ids[0])]


def unverifiable(case: Case) -> list[Outcome]:
    journal_row(case.project, case.pids, job_id="remote000001", host="elsewhere.invalid")
    service = case.service()
    return [job_status(service, "remote000001"), cancel_job(service, "remote000001")]


CASES: dict[str, Callable[[Case], list[Outcome]]] = {
    "jobs.unknown_job": unknown_job,
    "jobs.unknown_kind": unknown_kind,
    "jobs.executable_not_approved": executable_not_approved,
    "jobs.provider_not_approved": provider_not_approved,
    "jobs.kind_requires_own_tool": kind_requires_own_tool,
    "jobs.key_conflict": key_conflict,
    "jobs.journal_unavailable": journal_unavailable,
    "jobs.journal_busy": journal_busy,
    "jobs.too_many_running": too_many_running,
    "jobs.start_undetermined": start_undetermined,
    "jobs.launch_failed": launch_failed,
    "jobs.owned_elsewhere": owned_elsewhere,
    "jobs.unverifiable": unverifiable,
}
# The outcome type of the codes that get one of their own; every other case is Refused.
OWN_OUTCOMES: dict[str, type] = {"jobs.unknown_job": Unknown, "jobs.unverifiable": Unverifiable}
# Next actions the finding table names, by code.
NEXT_TOOLS = {
    "jobs.kind_requires_own_tool": ["version.seal"],
    "jobs.key_conflict": ["jobs.status"],
    "jobs.journal_unavailable": [
        SYNTHETIC_START,
        SYNTHETIC_START,
    ],  # start_job's calls run as the synthetic tool
    "jobs.start_undetermined": [SYNTHETIC_START],
    "jobs.owned_elsewhere": ["jobs.status"],
    "jobs.too_many_running": ["jobs.status"],
}


def test_every_code_of_the_finding_table_is_a_case_here_or_named_as_another_operations() -> None:
    table = finding_table()
    assert len(table) == 18
    assert set(table) == set(CASES) | set(NOT_THESE_OPERATIONS)
    assert not set(CASES) & set(NOT_THESE_OPERATIONS)


@pytest.fixture
def case(
    project: Path, pids: Pids, services: ExitStack, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> Case:
    return Case(project, pids, services, monkeypatch, tmp_path)


@pytest.mark.parametrize("code", sorted(CASES))
def test_each_case_of_the_finding_table_is_an_outcome_with_its_code_and_result(code: str, case: Case) -> None:
    """Data-model.md's finding table: the operation returns, never raises, and its finding carries the code, with
    the table's result and next actions."""
    outcomes = CASES[code](case)
    result = finding_table()[code]
    for outcome in outcomes:
        assert isinstance(outcome, OWN_OUTCOMES.get(code, Refused)), outcome
        assert outcome.code == code
        assert outcome.finding.severity.value == "error"
        if isinstance(outcome, Refused):
            assert outcome.status.value == result
            assert [action.tool for action in outcome.next_actions] == NEXT_TOOLS.get(code, [])


WRITES_EMPTY_OBJECT = python("import os; open(os.environ['BENCHHAND_JOB_RESULT'], 'w').write('{}')")


def test_a_kind_job_ends_under_the_published_jobs_start_contracts_with_an_ok_completion(case: Case) -> None:
    """The published jobs.start has NoPayload, an empty object, as its payload contract. A job whose worker
    output is `{}` passes that contract through the chain's finaliser: it succeeds, and its completion audit entry
    is ok under the tool name jobs.start."""

    def factory(arguments: JobProgress) -> JobSpec:
        return JobSpec("test/report", WRITES_EMPTY_OBJECT)

    kinds = JobKinds()
    kinds.register(
        JobKind(
            "test/report",
            JobProgress,
            repeatable=True,
            factory=factory,
            executables=frozenset({sys.executable}),
        )
    )
    service = case.service()
    request = JobStartInput(kind="test/report", arguments={"fraction": None, "message": None})
    started = start_kind_job(service, kinds, request)
    assert isinstance(started, Started)
    job_id = started.handle.job_id
    assert final(service, job_id).handle.status is JobStatus.succeeded
    completion = completion_entry(service, job_id)
    assert (completion["tool"], completion["status"]) == ("jobs.start", "ok")
    assert rows(case.project)[job_id]["resultSha256"]


def test_kind_arguments_the_kinds_model_refuses_are_an_error_that_names_the_field_and_not_its_value(
    case: Case,
) -> None:
    """A jobs.start whose arguments fail the kind's model returns, with chain.validation.argument_invalid; nothing
    is journaled."""

    def factory(arguments: JobProgress) -> JobSpec:
        raise AssertionError("refused arguments never reach the factory")

    kinds = JobKinds()
    kinds.register(JobKind("test/report", JobProgress, repeatable=True, factory=factory))
    request = JobStartInput(kind="test/report", arguments={"fraction": 7.25})
    outcome = start_kind_job(case.service(), kinds, request)
    assert isinstance(outcome, Refused)
    assert (outcome.status, outcome.code) == (EnvelopeStatus.error, "chain.validation.argument_invalid")
    assert "/fraction" in outcome.finding.message and "7.25" not in outcome.finding.message
    assert rows(case.project) == {}
