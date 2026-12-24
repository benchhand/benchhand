# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The ``jobs.*`` tools over a stdio child: a dropped call, a reconnect, and a busy job thread at shutdown (spec 014,
FR-036, FR-006, User Story 4 scenarios 1 and 3, SC-008, Phase 3 part; research R4 and R11; bead
bhn-3ca0.speckit.implement.8).

Each test runs ``benchhand mcp`` as its own process, as ``test_server_lifecycle.py`` does, and shares its world:
a lamp-fdm copy with a saved version no build has built, so the server's ``project.open`` starts a ``model.build``
job through spec 004's job service, and that job's provider, ``lifecycle_provider.py``, enters a ``kernel/build``
request it never answers. That file is the barrier each test waits for. Envelopes are read as structured content;
no test bounds how long anything takes, and the exit deadline's arithmetic is ``test_lifecycle.py``'s.

Over 1 s each: every test starts a server process and a provider. They run in the heavy tier
(``tests/heavy-tests.txt``)."""

from __future__ import annotations

import sys
import time
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest
import test_server_lifecycle as lifecycle
from test_server_lifecycle import (
    POLL_S,
    WATCHDOG_S,
    Options,
    Server,
    _building,
    _builds,
    _end,
    _remaining,
    _running,
    _world,
)

JOBS_LAUNCHER = Path(__file__).with_name("jobs_launcher.py")

reaper = lifecycle.reaper
"""The fixture of ``test_server_lifecycle.py`` that makes the test process the subreaper of what it starts."""

pytestmark = pytest.mark.skipif(not sys.platform.startswith("linux"), reason="the child subreaper is Linux's")


def _until(found: Callable[[], bool], what: str) -> None:
    """Wait until ``found`` holds; the watchdog fails a test whose wait never ends."""
    deadline = time.monotonic() + WATCHDOG_S
    while not found():
        assert time.monotonic() < deadline, what
        time.sleep(POLL_S)


def _finished(server: Server, arguments: dict[str, str]) -> dict[str, Any]:
    """The job's ``jobs.status`` envelope once the job left ``queued`` and ``running``."""
    answers: list[dict[str, Any]] = []

    def left() -> bool:
        answers.append(server.call("jobs.status", arguments))
        return answers[-1]["payload"]["status"] not in ("queued", "running")

    _until(left, "the job never finished")
    return answers[-1]


def test_acceptance_a_new_client_fetches_the_status_and_result_by_id_after_a_dropped_jobs_result_call(
    tmp_path: Path, reaper: set[int]
) -> None:
    """FR-036, US4 scenario 1: the client drops its ``jobs.result`` call with a cancel, and the job keeps running:
    its provider runs on and ``jobs.status`` says ``running``. The build then fails, the client goes away, and a new
    client, a new server process on the project, fetches the job's status and result by its id."""
    world = _world(tmp_path, "release")
    server, provider = _building(world)
    [job] = _builds(world.lamp)
    arguments = {"job_id": job["jobId"]}

    dropped = server.ask("tools/call", {"name": "jobs.result", "arguments": arguments})
    server.send({"jsonrpc": "2.0", "method": "notifications/cancelled", "params": {"requestId": dropped}})
    during = server.call("jobs.status", arguments)
    provider_ran_on = _running(provider.pid)
    (world.signals / "release").write_text("")
    failed = _finished(server, arguments)
    _end(server, "eof")
    assert server.exited() == 0

    again = Server(world, Options())
    status = again.call("jobs.status", arguments)
    result = again.call("jobs.result", arguments)
    _end(again, "eof")
    assert again.exited() == 0

    assert (during["status"], during["payload"]["jobId"], during["payload"]["status"]) == (
        "ok",
        job["jobId"],
        "running",
    )
    assert provider_ran_on
    assert failed["payload"]["status"] == "failed"
    assert (status["status"], status["payload"]["jobId"], status["payload"]["status"]) == (
        "ok",
        job["jobId"],
        "failed",
    )
    assert (result["status"], result["payload"]["job"]["jobId"], result["payload"]["job"]["status"]) == (
        "ok",
        job["jobId"],
        "failed",
    )
    assert "chain.job.not_succeeded" in [
        finding["code"] for finding in result["payload"]["result"]["findings"]
    ]


def test_acceptance_a_job_that_ignores_term_holds_the_job_thread_and_a_status_queued_behind_it_is_refused_at_sigterm(
    tmp_path: Path, reaper: set[int]
) -> None:
    """FR-006, research R11, US4: ``jobs.cancel`` on a job whose command takes TERM and goes on holds the job thread
    through the TERM to KILL grace; the command's ``term`` file says the cancel is inside it. A ``jobs.status`` then
    waits behind the cancel: the server runs one call at a time, and the launcher's probe reports the status admitted.
    On SIGTERM the job queue closes, so when the cancel is over and the status reaches the port, it is ``refused`` with
    ``jobs.shutting_down`` and its operation never runs. The grace outlasts the cancel, so the server delivers that
    answer and exits 0 by its exit deadline, and the job's command, its group, is gone."""
    folder = tmp_path / "job"
    folder.mkdir()
    admitted, ran = tmp_path / "admitted", tmp_path / "ran"
    environ = (
        ("ADMITTED_MARK", str(admitted)),
        ("RAN_MARK", str(ran)),
        ("SEED_TOOL", "flow.guide"),
        ("SEED_DIR", str(folder)),
        ("GRACE_S", "4"),
    )
    server = Server(
        _world(tmp_path, "quiet"),
        Options(limits=("server.shutdown_grace_s=30",), launcher=JOBS_LAUNCHER, environ=environ),
    )
    started = server.call("flow.guide", {})
    arguments = {"job_id": started["job"]["jobId"]}
    _until((folder / "ready").exists, "the job's command never took its handler")

    cancel = server.ask("tools/call", {"name": "jobs.cancel", "arguments": arguments})
    _until((folder / "term").exists, "the cancel never sent TERM to the job's group")
    status = server.ask("tools/call", {"name": "jobs.status", "arguments": arguments})
    _until(lambda: "jobs.status" in admitted.read_text().split(), "the status never waited behind the cancel")
    _end(server, "SIGTERM")

    refused = server.reply(status, WATCHDOG_S)
    cancelled = server.reply(cancel, WATCHDOG_S)
    assert server.exited() == 0

    assert refused is not None
    envelope = refused["result"]["structuredContent"]
    assert (envelope["status"], [finding["code"] for finding in envelope["findings"]]) == (
        "refused",
        ["jobs.shutting_down"],
    )
    assert not ran.exists()
    assert cancelled is not None
    assert cancelled["result"]["structuredContent"]["payload"]["status"] == "cancelled"
    assert _remaining(reaper) == []
    assert not _running(int((folder / "ready").read_text()))
