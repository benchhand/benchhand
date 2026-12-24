# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""A ``jobs.*`` call the job thread refused at shutdown is ``refused``, through the shipped registry, wiring and
chain (spec 014, research R11, data-model.md ``JobThread``; bead bhn-3ca0.speckit.implement.8).

The port stands in for a job thread whose queue closed at the first end signal: ``run`` raises
``JobServiceShuttingDown`` and never runs the operation, as ``JobThread.run`` does."""

from __future__ import annotations

import json
from collections.abc import Callable
from pathlib import Path
from typing import Any, NoReturn

import pytest
from benchhand_core.jobs import JobService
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


@pytest.mark.parametrize("tool", ["jobs.status", "jobs.result", "jobs.cancel"])
def test_a_job_call_refused_at_shutdown_is_refused_with_the_same_call_as_its_next_action(
    project: Path, tool: str
) -> None:
    port = ClosedPort()
    inputs = Inputs(project_root=project, session=ServerSession(), jobs=port)
    _registry, chain = build_chain(inputs, defined_flags=SHIPPED_FLAGS, enabled_flags=())
    context = CallContext(
        project_root=project,
        session_id="s",
        call_id="c-1",
        benchhand_version="0.0.0",
        surface=Surface.mcp,
    )

    answer: dict[str, Any] = chain.call(tool, json.dumps({"job_id": JOB_ID}).encode(), context).model_dump(
        mode="json", exclude_none=True
    )

    assert (answer["status"], [finding["code"] for finding in answer["findings"]]) == (
        "refused",
        ["jobs.shutting_down"],
    )
    assert answer["reason"] == "the server is shutting down, so the job operation didn't run"
    assert [(each["tool"], each["arguments"], each["needs_user"]) for each in answer["next_actions"]] == [
        (tool, {"job_id": JOB_ID}, True)
    ]
    assert port.refused == 1
