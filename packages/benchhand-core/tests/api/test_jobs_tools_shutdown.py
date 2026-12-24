# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""A ``jobs.*`` call the job thread refused at shutdown is ``refused``, through the shipped registry, wiring and
chain (spec 014, research R11, data-model.md ``JobThread``; bead bhn-3ca0.speckit.implement.8).

The port stands in for a job thread whose queue closed at the first end signal: ``run`` raises
``JobServiceShuttingDown`` and never runs the operation, as ``JobThread.run`` does. A ``jobs.status`` of a succeeded
build reads its kept result in a second operation, for its evidence: when the queue closed between the two, the call
is refused the same way, never answered ``build.evidence_missing`` (PR #1227 review r1)."""

from __future__ import annotations

import json
from collections.abc import Callable
from pathlib import Path
from typing import Any, NoReturn

import pytest
from benchhand_contracts.models.jobs.job_schema import JobHandle
from benchhand_core.jobs import JobService
from benchhand_core.jobs.operations import Answered
from benchhand_core.kernel.jobs import PARENT_KIND
from benchhand_core.middleware import CallContext, JobServiceShuttingDown, ServerSession, Surface
from middleware.test_build import SHIPPED_FLAGS, Inputs, build_chain

JOB_ID = "job-0123456789abcdef"


class ClosedPort:
    """A job port whose queue is closed: it refuses every operation and records that none ran."""

    def __init__(self) -> None:
        self.refused = 0

    def run[T](self, operation: Callable[[JobService], T], /) -> NoReturn:
        self.refused += 1
        raise JobServiceShuttingDown("the job service is shutting down")


class ClosingPort(ClosedPort):
    """A job port whose queue closes after its first operation, which answers a succeeded build's handle."""

    def __init__(self) -> None:
        super().__init__()
        self.answered = False

    def run[T](self, operation: Callable[[JobService], T], /) -> T:  # type: ignore[override]
        if self.answered:
            return super().run(operation)
        self.answered = True
        return Answered(BUILT)  # type: ignore[return-value]


BUILT = JobHandle.model_validate(
    {
        "jobId": JOB_ID,
        "kind": PARENT_KIND,
        "idempotencyKey": None,
        "inputsDigest": "0" * 64,
        "status": "succeeded",
        "progress": {"fraction": 1.0, "message": None},
        "resultPath": None,
        "logPath": "/logs/job.log",
        "exitCode": 0,
        "error": None,
        "createdAt": "2026-12-24T00:00:00Z",
        "startedAt": "2026-12-24T00:00:00Z",
        "finishedAt": "2026-12-24T00:00:01Z",
    }
)
"""A succeeded build's handle."""


def _call(project: Path, port: ClosedPort, tool: str) -> dict[str, Any]:
    inputs = Inputs(project_root=project, session=ServerSession(), jobs=port)
    _registry, chain = build_chain(inputs, defined_flags=SHIPPED_FLAGS, enabled_flags=())
    context = CallContext(
        project_root=project,
        session_id="s",
        call_id="c-1",
        benchhand_version="0.0.0",
        surface=Surface.mcp,
    )

    return chain.call(tool, json.dumps({"job_id": JOB_ID}).encode(), context).model_dump(
        mode="json", exclude_none=True
    )


@pytest.mark.parametrize("tool", ["jobs.status", "jobs.result", "jobs.cancel"])
def test_a_job_call_refused_at_shutdown_is_refused_with_the_same_call_as_its_next_action(
    project: Path, tool: str
) -> None:
    port = ClosedPort()

    answer = _call(project, port, tool)

    assert (answer["status"], [finding["code"] for finding in answer["findings"]]) == (
        "refused",
        ["jobs.shutting_down"],
    )
    assert answer["reason"] == "the server is shutting down, so the job operation didn't run"
    assert [(each["tool"], each["arguments"], each["needs_user"]) for each in answer["next_actions"]] == [
        (tool, {"job_id": JOB_ID}, True)
    ]
    assert port.refused == 1


@pytest.mark.parametrize("tool", ["jobs.status", "jobs.cancel"])
def test_a_succeeded_build_whose_evidence_read_the_queue_refused_is_refused_not_missing_its_evidence(
    project: Path, tool: str
) -> None:
    port = ClosingPort()

    answer = _call(project, port, tool)

    assert (answer["status"], [finding["code"] for finding in answer["findings"]]) == (
        "refused",
        ["jobs.shutting_down"],
    )
    assert [(each["tool"], each["arguments"]) for each in answer["next_actions"]] == [
        (tool, {"job_id": JOB_ID})
    ]
    assert (port.answered, port.refused) == (True, 1)
