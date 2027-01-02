# SPDX-FileCopyrightText: 2027 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The server's wait of a ``jobs.status`` that gives ``wait_s`` (``benchhand.server.job_wait``; bead bhn-etzaf):
which answers it follows, the pool its slices wait on, its bound and what its notifications carry (GPT r1 on #1836).
The wait over a real build, on the stdio server, is ``api/test_server_build.py``'s."""

from __future__ import annotations

import uuid
from collections.abc import Awaitable, Callable

import anyio
import anyio.to_thread
import pytest
from benchhand.server import job_wait
from benchhand.server.job_wait import Waited, live, wait_of, waited
from benchhand_contracts.envelope import Envelope
from benchhand_contracts.models.envelope.envelope_schema import EnvelopeStatus
from benchhand_core.envelope.builder import ResultParts, build
from benchhand_core.jobs.changes import JOB_CHANGES
from benchhand_core.record.finding import error

HANG_S = 30.0
"""How long a test lets a wait run before it counts it hung: only a wait that breaks its bound reaches it."""


def _running() -> str:
    job_id = f"job-{uuid.uuid4().hex}"
    JOB_CHANGES.started(job_id)
    return job_id


def _asked(job_id: str, wait_s: float) -> Waited:
    asked = wait_of("jobs.status", f'{{"job_id": "{job_id}", "wait_s": {wait_s}}}'.encode())
    assert asked is not None
    return asked


def _never() -> bool:
    return False


def _bounded(work: Callable[[], Awaitable[bool]]) -> bool:
    async def run() -> bool:
        with anyio.fail_after(HANG_S):
            return await work()

    return anyio.run(run)


def test_only_an_ok_answer_of_a_queued_or_running_job_is_waited_after() -> None:
    """A call the contract refuses, as one with an argument it doesn't know, answers at once with no notification,
    however live its job; so does an ``ok`` answer of a job that ended."""
    refused = build(
        ResultParts(
            status=EnvelopeStatus.error,
            findings=[error("input.invalid", "jobs.status", "unknown argument", subject="args")],
        )
    )
    running = _envelope("running")

    assert live(running)
    assert live(_envelope("queued"))
    assert not live(_envelope("succeeded"))
    assert not live(refused)


def _envelope(status: str) -> Envelope:
    handle = {"jobId": "job-1", "kind": "build", "status": status}
    return build(ResultParts(status=EnvelopeStatus.ok, payload=handle))


def test_waiting_calls_take_no_thread_of_the_pool_the_server_reads_requests_with() -> None:
    """stdio intake runs on anyio's default thread pool. Waiting calls, more than the pool of waits holds, borrow
    none of it, so any number of them leaves a request's intake free; those past the pool's width wait their turn
    and still end by their ``wait_s``."""
    job_id = _running()
    borrowed: list[float] = []

    async def many() -> bool:
        results: list[bool] = []

        async def one() -> None:
            results.append(await waited(_asked(job_id, 0.5), None, _never))

        async with anyio.create_task_group() as group:
            for _ in range(job_wait.MAX_WAITERS + 4):
                group.start_soon(one)
            await anyio.sleep(0.1)
            borrowed.append(anyio.to_thread.current_default_thread_limiter().borrowed_tokens)
        return results == [False] * (job_wait.MAX_WAITERS + 4)

    try:
        assert _bounded(many)
    finally:
        JOB_CHANGES.ended(job_id)
    assert borrowed == [0]


def test_a_notification_the_client_never_takes_ends_the_wait_by_its_wait_s() -> None:
    """The wait's bound holds the notifications it sends too: one that never goes out ends with the wait."""
    job_id = _running()

    async def stuck(_progress: float, _message: str | None) -> None:
        await anyio.sleep_forever()

    async def wait() -> bool:
        async def change() -> None:
            await anyio.sleep(0.05)
            JOB_CHANGES.progressed(job_id, 0.5, "checks running")

        found = False
        async with anyio.create_task_group() as group:
            group.start_soon(change)
            found = await waited(_asked(job_id, 0.5), stuck, _never)
        return found

    try:
        assert _bounded(wait)
    finally:
        JOB_CHANGES.ended(job_id)


def test_changes_before_the_wait_looks_coalesce_into_one_notification_of_the_latest_and_the_end_ends_it() -> (
    None
):
    """The job service keeps a job's latest change alone: two stages before the waiting call looks again send one
    notification, of the later stage, and the job's end, which can follow at once, ends the wait for the call to
    answer with the job's final status."""
    job_id = _running()
    asked = _asked(job_id, 30)
    JOB_CHANGES.progressed(job_id, 0.3, "assemble running")
    JOB_CHANGES.progressed(job_id, 0.6, "checks running")
    sent: list[tuple[float, str | None]] = []

    async def notify(progress: float, message: str | None) -> None:
        sent.append((progress, message))
        JOB_CHANGES.ended(job_id)

    assert _bounded(lambda: waited(asked, notify, _never))
    assert sent == [(0.6, "checks running")]


@pytest.mark.parametrize("arguments", ['{"job_id": "j", "wait_s": 0}', '{"job_id": "j", "wait_s": 61}', "[]"])
def test_a_wait_the_contract_refuses_is_no_wait(arguments: str) -> None:
    assert wait_of("jobs.status", arguments.encode()) is None
