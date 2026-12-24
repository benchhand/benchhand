# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The jobs cases of ``tests/test_acceptance_rc3.py``, through the real ``jobs.*`` tools (design-v8.7 §13, §14 M3.7;
INV-16; bead bhn-ni4ib.8).

rc3 started a short job and a long one from a job service process through a synthetic tool, killed the service with
SIGKILL, and read both from a new service with ``jobs.status`` and ``jobs.result`` stood in for. Here the service
child starts both, the short one ends and keeps its result in ``.benchhand/jobs.sqlite``, and the child is killed
mid-job. A new server, with a new job service, then answers through the shipped registry, wiring and chain on the
``mcp`` surface: ``jobs.status`` shows the long job ``interrupted``, with the call that started it as the next
action, and ``jobs.result`` serves the short job's kept result. The chain and envelope case of rc3 stays there."""

from __future__ import annotations

import json
import select
import subprocess
from collections.abc import Callable, Iterator
from pathlib import Path
from typing import Any

import pytest
from benchhand_core.jobs import JobService
from benchhand_core.middleware import CallContext, ServerSession, Surface
from job_support import ServiceChild, python, rows
from middleware.test_build import SHIPPED_FLAGS, Inputs, build_chain

SHORT = python("print('short')")
LONG = python("import time; time.sleep(600)")
SHORT_CALL = {"kind": "collision/sweep", "arguments": {"pairs": ["a", "b"]}}
LONG_CALL = {"kind": "kernel/build", "arguments": {"mesh": "fine"}}
WAIT_SECONDS = 60.0
# A job service in a child process: it starts the short job and follows it until it succeeded and kept its result,
# then starts the long one, prints both ids on one line and sleeps until it is killed, as rc3's service did.
CHILD = """
import json, sys, time
from benchhand_core.jobs import Answered, JobService, JobSpec, JobStart, job_status
from benchhand_contracts.models.jobs.job_schema import JobStatus
class Empty:
    def finalise(self, finished):
        return b"{}"
service = JobService(sys.argv[1])
calls = json.loads(sys.argv[2])
def start(tool, arguments, kind, argv):
    return service.start(JobStart(tool, arguments, JobSpec(kind, argv), finaliser=Empty())).job_id
short = start(*calls[0])
deadline = time.monotonic() + 60
while time.monotonic() < deadline:
    answer = job_status(service, short)
    if isinstance(answer, Answered) and answer.handle.status is JobStatus.succeeded:
        break
    time.sleep(0.05)
long = start(*calls[1])
print(short, long, flush=True)
time.sleep(600)
"""


class Port:
    def __init__(self, service: JobService) -> None:
        self.service = service

    def run[T](self, operation: Callable[[JobService], T], /) -> T:
        return operation(self.service)


@pytest.fixture
def restarted(
    project: Path, pids: Any
) -> Iterator[tuple[Callable[[str, dict[str, Any]], dict[str, Any]], list[str]]]:
    """A server whose job service was killed with a short job ended and a long one running, opened again: its
    ``call`` and the two job ids, short first."""
    calls = [
        ("jobs.start", SHORT_CALL, "collision/sweep", SHORT),
        ("jobs.start", LONG_CALL, "kernel/build", LONG),
    ]
    process = subprocess.Popen(
        python(CHILD, str(project), json.dumps(calls)), stdout=subprocess.PIPE, text=True
    )
    owner = ServiceChild(process, [])
    try:
        assert process.stdout is not None
        ready, _, _ = select.select([process.stdout], [], [], WAIT_SECONDS)
        assert ready, "the service child did not report its jobs in time"
        short, long = process.stdout.readline().split()
        pids.known += [process.pid, rows(project)[long]["process"]["pid"]]
        assert rows(project)[short]["status"] == "succeeded"
    finally:
        owner.kill()
    service = JobService(project, grace_seconds=0.5)
    inputs = Inputs(project_root=project, session=ServerSession(), jobs=Port(service))
    _registry, chain = build_chain(inputs, defined_flags=SHIPPED_FLAGS, enabled_flags=())

    def call(tool: str, arguments: dict[str, Any]) -> dict[str, Any]:
        context = CallContext(
            project_root=project,
            session_id="s",
            call_id=f"c-{tool}",
            benchhand_version="0.0.0",
            surface=Surface.mcp,
        )
        return chain.call(tool, json.dumps(arguments).encode(), context).model_dump(
            mode="json", exclude_none=True
        )

    try:
        yield call, [short, long]
    finally:
        service.close()


def test_a_job_whose_server_was_killed_is_interrupted_with_its_rerun_call(restarted: Any) -> None:
    """INV-16: the interrupted job, read through jobs.status after the restart."""
    call, (_short, long) = restarted

    answer = call("jobs.status", {"job_id": long})

    assert (answer["status"], answer["payload"]["status"]) == ("ok", "interrupted"), answer
    assert [(each["tool"], each["arguments"]) for each in answer["next_actions"]] == [
        ("jobs.start", LONG_CALL)
    ]


def test_a_short_job_s_kept_result_is_served_after_the_restart(restarted: Any) -> None:
    """INV-16: the short job's kept result, read through jobs.result after the restart."""
    call, (short, _long) = restarted

    answer = call("jobs.result", {"job_id": short})

    assert answer["status"] == "ok", answer
    assert (answer["payload"]["job"]["jobId"], answer["payload"]["job"]["status"]) == (short, "succeeded")
    assert answer["payload"]["result"] == {}
