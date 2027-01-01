# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The job thread and the edge's ``JobServicePort`` (spec 014, B5; research R4 and R11; data-model.md,
``JobThread``; bead bhn-3ca0.1): spec 004's operations over a real job service, real jobs and the project's real
state database, run from worker threads."""

from __future__ import annotations

import ast
import sqlite3
import sys
import threading
from collections.abc import Callable, Iterator
from pathlib import Path
from typing import Any

import pytest
from benchhand.server import job_thread, jobs_port
from benchhand.server.job_thread import JobThread
from benchhand_contracts.models.config.benchhand_schema import ServerSettings
from benchhand_contracts.models.envelope.envelope_schema import EnvelopeStatus
from benchhand_contracts.models.jobs.job_schema import JobStatus
from benchhand_core.jobs import (
    Answered,
    JobService,
    JobSpec,
    JobStart,
    Refused,
    Started,
    cancel_job,
    job_result,
    job_status,
    start_job,
)
from benchhand_core.jobs.finalise import FinishedJob
from benchhand_core.middleware import JobServicePort, JobServiceShuttingDown, JobServiceUnavailable
from wait_support import wait_until

IN_FLIGHT = ServerSettings().max_in_flight_calls
"""``server.max_in_flight_calls``' default, 8."""
WAIT_S = 120.0
SLEEP = [sys.executable, "-c", "import time; time.sleep(600)"]


class EmptyResult:
    def finalise(self, finished: FinishedJob) -> bytes:
        return b"{}"


class RecordedService(JobService):
    """The job service, with each close recorded with the thread that ran it."""

    closes: list[int]

    def close(self) -> None:
        self.closes.append(threading.get_ident())
        super().close()


@pytest.fixture
def project(tmp_path: Path) -> Path:
    root = tmp_path / "project"
    root.mkdir()
    return root


@pytest.fixture
def connections(monkeypatch: pytest.MonkeyPatch) -> list[int]:
    """The thread of every SQLite connection opened while the test runs."""
    opened: list[int] = []
    connect = sqlite3.connect

    def recorded(*args: Any, **kwargs: Any) -> sqlite3.Connection:
        opened.append(threading.get_ident())
        return connect(*args, **kwargs)

    monkeypatch.setattr(sqlite3, "connect", recorded)
    return opened


@pytest.fixture
def closes() -> list[int]:
    return []


@pytest.fixture
def jobs(project: Path, closes: list[int]) -> Iterator[JobThread]:
    def open_service() -> JobService:
        service = RecordedService(project, grace_seconds=0.5)
        service.closes = closes
        return service

    thread = JobThread.start(open_service)
    try:
        yield thread
    finally:
        thread.close().result(WAIT_S)


def started(port: JobServicePort) -> str:
    outcome = port.run(
        lambda service: start_job(
            service, JobStart("jobs.start", {}, JobSpec("kernel/build", SLEEP), finaliser=EmptyResult())
        )
    )
    assert isinstance(outcome, Started)
    return outcome.handle.job_id


def on_workers(count: int, work: Callable[[int], Any]) -> list[Any]:
    """``work(i)`` on ``count`` worker threads released at once, each one's answer or what it raised."""
    answers: list[Any] = [None] * count
    together = threading.Barrier(count)

    def worker(index: int) -> None:
        together.wait(WAIT_S)
        try:
            answers[index] = work(index)
        except BaseException as error:  # noqa: BLE001 - the test reads it
            answers[index] = error

    workers = [threading.Thread(target=worker, args=(index,)) for index in range(count)]
    for thread in workers:
        thread.start()
    for thread in workers:
        thread.join(WAIT_S)
    assert not any(thread.is_alive() for thread in workers)
    return answers


def test_every_port_call_runs_on_the_one_job_thread_that_opened_the_journal_connection(
    project: Path, connections: list[int], closes: list[int]
) -> None:
    """Research R4: the service and its journal connection are opened on the job thread, and each operation from
    any worker thread runs there, so a connection never leaves the thread that opened it."""
    ran: list[int] = []

    def open_service() -> JobService:
        service = RecordedService(project, grace_seconds=0.5)
        service.closes = closes
        return service

    jobs = JobThread.start(open_service)
    job_id = started(jobs)

    def status(_: int) -> Any:
        def operation(service: JobService) -> Any:
            ran.append(threading.get_ident())
            return job_status(service, job_id)

        return jobs.run(operation)

    answers = on_workers(IN_FLIGHT, status)
    jobs.close().result(WAIT_S)

    assert [(type(answer), answer.handle.status) for answer in answers] == [
        (Answered, JobStatus.running)
    ] * IN_FLIGHT
    assert jobs.ident not in (None, threading.get_ident())
    assert connections and set(connections) == {jobs.ident}
    assert set(ran) == {jobs.ident}
    assert closes == [jobs.ident]


def test_operations_from_max_in_flight_worker_threads_at_once_all_answer(jobs: JobThread) -> None:
    """Research R4: ``jobs.status``, ``jobs.result`` and ``jobs.cancel`` from ``server.max_in_flight_calls``
    worker threads at once, on live jobs, all answer, and none raises ``sqlite3.ProgrammingError``."""
    job_ids = [started(jobs) for _ in range(IN_FLIGHT)]
    operations = (job_status, job_result, cancel_job)

    answers = on_workers(
        IN_FLIGHT, lambda index: jobs.run(lambda service: operations[index % 3](service, job_ids[index]))
    )

    assert not [answer for answer in answers if isinstance(answer, BaseException)]
    for index, answer in enumerate(answers):
        if index % 3 == 0:
            assert isinstance(answer, Answered) and answer.handle.status == JobStatus.running
        elif index % 3 == 1:
            assert isinstance(answer, Refused)
            assert (answer.status, answer.code) == (EnvelopeStatus.refused, "jobs.not_finalised")
        else:
            assert isinstance(answer, Answered) and answer.handle.status == JobStatus.cancelled


def test_at_the_first_end_signal_the_queue_closes_and_an_operation_not_yet_started_never_runs(
    jobs: JobThread, closes: list[int]
) -> None:
    """Research R11: an operation queued behind the running one gets the ``shutting-down`` outcome and never runs;
    the running one finishes; the service's close is the last item the thread takes."""
    order: list[str] = []
    active, release = threading.Event(), threading.Event()

    def running(service: JobService) -> str:
        order.append("running")
        active.set()
        release.wait(WAIT_S)
        return "finished"

    def queued(service: JobService) -> str:
        order.append("queued")
        return "ran"

    first = threading.Thread(target=lambda: order.append(jobs.run(running)))
    first.start()
    assert active.wait(WAIT_S)
    (second,) = on_workers_started(lambda: jobs.run(queued))
    wait_until(lambda: jobs.waiting == 1, WAIT_S, what="the second call to queue behind the first")

    service_closed = jobs.close()
    second.join(WAIT_S)
    assert isinstance(second.answer, JobServiceShuttingDown)
    assert str(second.answer) == "the job service is shutting down"
    assert not service_closed.done()  # the running operation still holds the thread

    release.set()
    first.join(WAIT_S)
    assert service_closed.result(WAIT_S) is None
    assert order == ["running", "finished"]
    assert closes == [jobs.ident]
    with pytest.raises(JobServiceShuttingDown):
        jobs.run(queued)
    assert jobs.close() is service_closed  # a second end signal changes nothing
    assert closes == [jobs.ident]


def test_stopping_intake_refuses_a_queued_operation_and_leaves_the_service_open_until_close(
    jobs: JobThread, closes: list[int]
) -> None:
    """Research R11; PR #1203 review r1 (P2): at the first end signal the queued operation is refused and every
    later one too, while the running one finishes; the service is closed only by ``close``, at cleanup."""
    active, release = threading.Event(), threading.Event()

    def running(service: JobService) -> str:
        active.set()
        release.wait(WAIT_S)
        return "finished"

    (first,) = on_workers_started(lambda: jobs.run(running))
    assert active.wait(WAIT_S)
    (second,) = on_workers_started(lambda: jobs.run(lambda service: "ran"))
    wait_until(lambda: jobs.waiting == 1, WAIT_S, what="the second call to queue behind the first")

    jobs.stop_intake()
    second.join(WAIT_S)
    release.set()
    first.join(WAIT_S)

    assert isinstance(second.answer, JobServiceShuttingDown)
    assert first.answer == "finished"
    with pytest.raises(JobServiceShuttingDown):
        jobs.run(lambda service: "ran")
    assert closes == []
    assert jobs.close().result(WAIT_S) is None
    assert closes == [jobs.ident]


class Submitter(threading.Thread):
    def __init__(self, work: Callable[[], Any]) -> None:
        super().__init__()
        self._work = work
        self.answer: Any = None

    def run(self) -> None:
        try:
            self.answer = self._work()
        except BaseException as error:  # noqa: BLE001 - the test reads it
            self.answer = error


def on_workers_started(*works: Callable[[], Any]) -> list[Submitter]:
    submitters = [Submitter(work) for work in works]
    for submitter in submitters:
        submitter.start()
    return submitters


def test_shutting_down_is_the_unavailable_outcome_a_body_already_refuses() -> None:
    """A body that refuses ``JobServiceUnavailable`` refuses the ``shutting-down`` outcome too: it never reads
    it as an answer."""
    assert issubclass(JobServiceShuttingDown, JobServiceUnavailable)


def test_a_service_that_fails_to_open_fails_the_start(project: Path) -> None:
    def failing() -> JobService:
        raise OSError("no state folder")

    with pytest.raises(OSError, match="^no state folder$"):
        JobThread.start(failing)


def test_the_job_thread_holds_no_jobs_body() -> None:
    """The thread runs the operations it is given; the ``jobs.*`` bodies are T027's (bhn-3ca0.speckit.implement.7),
    bound in ``benchhand_core.tools.wiring``. The module imports no tool module and no job operation."""
    tree = ast.parse(Path(job_thread.__file__).read_text(encoding="utf-8"))
    imported = {
        node.module for node in ast.walk(tree) if isinstance(node, ast.ImportFrom) and node.module is not None
    } | {alias.name for node in ast.walk(tree) if isinstance(node, ast.Import) for alias in node.names}

    assert sorted(name for name in imported if name.startswith("benchhand")) == [
        "benchhand_core.jobs.service",
        "benchhand_core.middleware",
    ]


class _Failing(RuntimeError):
    """What the posted operation raises."""


def test_a_posted_operation_that_raises_is_logged_by_its_type_and_the_thread_goes_on(
    jobs: JobThread, caplog: pytest.LogCaptureFixture
) -> None:
    """PR #1805 review r1 (P2): an operation nobody waits for, as a watcher's reap, that raises is logged with its
    type, and the thread takes the next operation (at ed83b73ee the failure was kept in a future nobody read)."""

    def fails(_service: JobService) -> None:
        raise _Failing("a message that isn't logged")

    jobs.post(fails)

    assert jobs.run(lambda _service: "next") == "next"
    assert [record.getMessage() for record in caplog.records if record.name == "benchhand.server"] == [
        "a job operation nobody waits for failed: _Failing"
    ]


class _BusyJournal:
    """A service stand-in whose journal takes the deferred final row at the ``busy``-th catch-up after the reap."""

    def __init__(self, busy: int) -> None:
        self.busy = busy
        self.reaped: list[str] = []
        self.catch_ups = 0
        self.written = threading.Event()

    def reap_job(self, job_id: str) -> None:
        self.reaped.append(job_id)

    def close(self) -> None:
        return None

    def catch_up(self) -> bool:
        self.catch_ups += 1
        if self.catch_ups < self.busy:
            return False
        self.written.set()
        return True


def test_a_watcher_s_reap_into_a_busy_journal_catches_up_until_the_row_is_written_and_then_stops(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """PR #1805 review r1 (P2): a final row the journal was too busy to take at the watcher's reap is written by a
    later catch-up the reap scheduled, with no call about any job; once written, no more catch-ups run, and they are
    bounded (at ed83b73ee the row waited for the next call)."""
    monkeypatch.setattr(jobs_port, "CATCH_UP_S", (0.01, 0.01, 0.01))
    busy, never = _BusyJournal(busy=3), _BusyJournal(busy=100)
    threads = [JobThread.start(lambda service=service: service) for service in (busy, never)]  # type: ignore[misc]
    try:
        for thread in threads:
            thread.post(jobs_port._reaper(thread, "job-1"))
        assert busy.written.wait(WAIT_S), "the deferred row was never caught up"
        wait_until(lambda: never.catch_ups == 4, WAIT_S, what="the bounded catch-ups to run")
        threading.Event().wait(0.2)  # a quiet period: a catch-up past the bound has no event to wait for
    finally:
        for thread in threads:
            thread.close().result(WAIT_S)

    assert (busy.reaped, busy.catch_ups) == (["job-1"], 3)
    assert (never.reaped, never.catch_ups) == (["job-1"], 4)
