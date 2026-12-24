# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The ``jobs.*`` tools over a stdio child: a dropped call, a reconnect, and a busy job thread at shutdown (spec 014,
FR-036, FR-006, User Story 4 scenarios 1 and 3, SC-008, Phase 3 part; research R4 and R11; bead
bhn-3ca0.speckit.implement.8; PR #1227 review r1).

Each test runs ``benchhand mcp`` as its own process, as ``test_server_lifecycle.py`` does, and shares its world:
a lamp-fdm copy with a saved version no build has built, so the server's ``project.open`` starts a ``model.build``
job through spec 004's job service, and that job's provider, ``lifecycle_provider.py``, enters a ``kernel/build``
request it never answers. The server runs through ``jobs_launcher.py``, whose probes and gates give each step of a
test an acknowledgment to wait for, so the order of the steps never rests on timing. Where a real grace could decide
an outcome, the launcher hands that timer to the test: the shutdown's clock stands still while the test holds the
server at an acknowledgment, and a job's TERM to KILL grace ends when the test sends the supervisor its kill-now
signal. Envelopes are read as structured content; no test bounds how long anything takes, and the exit deadline's
arithmetic is ``test_lifecycle.py``'s, on a clock it controls.

Over 1 s each: every test starts a server process and a provider. They run in the heavy tier
(``tests/heavy-tests.txt``)."""

from __future__ import annotations

import hashlib
import json
import os
import signal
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
    World,
    _builds,
    _end,
    _provider,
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


def _lines(path: Path) -> list[str]:
    return path.read_text().splitlines() if path.exists() else []


def _finished(server: Server, arguments: dict[str, str]) -> dict[str, Any]:
    """The job's ``jobs.status`` envelope once the job left ``queued`` and ``running``."""
    answers: list[dict[str, Any]] = []

    def left() -> bool:
        answers.append(server.call("jobs.status", arguments))
        return answers[-1]["payload"]["status"] not in ("queued", "running")

    _until(left, "the job never finished")
    return answers[-1]


def _row(lamp: Path, job_id: str) -> dict[str, Any]:
    """The job's row of the project's jobs journal, read straight from the file."""
    [row] = [each for each in _builds(lamp) if each["jobId"] == job_id]
    return row


def _audit(lamp: Path, tool: str) -> list[dict[str, Any]]:
    """Every audit entry of ``tool`` in the project, in the order they were written."""
    folder = lamp / ".benchhand" / "logs" / "audit"
    lines = [line for path in sorted(folder.glob("*.jsonl")) for line in path.read_text().splitlines()]
    return [entry for entry in map(json.loads, lines) if entry["tool"] == tool]


def _dropping(world: World, gate: Path, cancelled: Path) -> Server:
    """A server whose first ``jobs.result`` holds at ``gate`` and which acknowledges each cancel in ``cancelled``."""
    gate.mkdir()
    environ = (("RESULT_GATE", str(gate)), ("CANCELLED_MARK", str(cancelled)))
    return Server(world, Options(launcher=JOBS_LAUNCHER, environ=environ))


def test_acceptance_a_new_client_fetches_the_status_and_result_by_id_after_a_dropped_jobs_result_call(
    tmp_path: Path, reaper: set[int]
) -> None:
    """FR-036, FR-020, US4 scenarios 1 and 3: a ``jobs.result`` call is held in its body; the client cancels it, and
    the server acknowledges the cancel before the hold ends. The provider and the job run on: the provider and its
    helper are live and the journal says ``running``. The dropped call still ran, as its audit entry says, and
    left the job alone. The build then fails and the client goes away, and the server's cleanup ends the provider
    and its helper. A new client, a new server process on the project, fetches the job's status and result by its
    id: the result is the kept file whose digest the journal holds, both as the first server left them, and no byte
    of either changed by the new call; its stamp is that call's own audit entry."""
    world = _world(tmp_path, "release")
    gate, cancelled = tmp_path / "result-gate", tmp_path / "cancelled"
    server = _dropping(world, gate, cancelled)
    assert server.call("project.open", {})["status"] == "ok"
    provider = _provider(world)
    [job] = _builds(world.lamp)
    job_id = job["jobId"]
    arguments = {"job_id": job_id}

    dropped = server.ask("tools/call", {"name": "jobs.result", "arguments": arguments})
    _until((gate / "held").exists, "the jobs.result call never reached its body")
    server.send({"jsonrpc": "2.0", "method": "notifications/cancelled", "params": {"requestId": dropped}})
    _until(lambda: json.dumps(dropped) in _lines(cancelled), "the server never processed the cancel")
    (gate / "go").write_text("")
    during = server.call("jobs.status", arguments)
    provider_ran_on = (_running(provider.pid), _running(provider.helper))
    journal_during = _row(world.lamp, job_id)["status"]
    (world.signals / "release").write_text("")
    failed = _finished(server, arguments)
    _end(server, "eof")
    assert server.exited() == 0
    gone_at_the_exit = (_running(provider.pid), _running(provider.helper), _remaining(reaper))
    kept_path = world.lamp / ".benchhand" / "logs" / "jobs" / f"{job_id}.result.json"
    kept, digest = kept_path.read_bytes(), _row(world.lamp, job_id)["resultSha256"]

    again = Server(world, Options())
    status = again.call("jobs.status", arguments)
    result = again.call("jobs.result", arguments)
    _end(again, "eof")
    assert again.exited() == 0

    assert (during["status"], during["payload"]["jobId"], during["payload"]["status"]) == (
        "ok",
        job_id,
        "running",
    )
    assert (provider_ran_on, journal_during) == ((True, True), "running")
    assert failed["payload"]["status"] == "failed"
    assert gone_at_the_exit == (False, False, [])
    assert [(entry["status"], entry["finding_codes"]) for entry in _audit(world.lamp, "jobs.result")][0] == (
        "refused",
        ["jobs.not_finalised"],
    )
    assert (status["status"], status["payload"]["jobId"], status["payload"]["status"]) == (
        "ok",
        job_id,
        "failed",
    )
    assert hashlib.sha256(kept).hexdigest() == digest
    assert (kept_path.read_bytes(), _row(world.lamp, job_id)["resultSha256"]) == (kept, digest)
    assert (result["status"], result["payload"]["job"]["jobId"], result["payload"]["job"]["status"]) == (
        "ok",
        job_id,
        "failed",
    )
    assert result["payload"]["result"] == json.loads(kept)
    last = _audit(world.lamp, "jobs.result")[-1]
    assert (last["status"], last["provenance"]) == ("ok", result["provenance"])


def test_acceptance_a_job_that_ignores_term_holds_the_job_thread_and_a_status_queued_behind_it_is_refused_at_sigterm(
    tmp_path: Path, reaper: set[int]
) -> None:
    """FR-006, research R11, US4: ``jobs.cancel`` on a job whose command and its helper take TERM and go on. The job
    service's TERM to KILL grace is held open (``HELD_JOB_GRACE``), so both handlers run and write their ``term``
    files with the command and its helper still alive inside the grace, the cancel still running. A ``jobs.status``
    of the job is admitted and waits behind it: the server runs one call at a time. The test then ends the grace by
    the supervisor's kill-now signal; the group's KILL ends the cancel's stop, and the launcher's gate holds the job
    thread once the cancel returned. On SIGTERM the job port's ``stop_intake`` returns, which the launcher
    acknowledges; the shutdown's clock stands still meanwhile (``LIFECYCLE_CLOCK``), so no grace runs out while the
    test waits there. Only then is the cancel released. The status reaches the closed job queue, so it is
    ``refused`` with ``jobs.shutting_down``, the same call as its next action, and its operation never runs. The
    cancel answers ``ok`` with the job ``cancelled``. Once both replies came the clock runs on, the server exits 0,
    and the job's command and its helper, its group, are gone before the fixture's teardown."""
    folder, gate, clock = tmp_path / "job", tmp_path / "cancel-gate", tmp_path / "clock"
    for each in (folder, gate, clock):
        each.mkdir()
    admitted, ran, intake = tmp_path / "admitted", tmp_path / "ran", tmp_path / "intake"
    environ = (
        ("ADMITTED_MARK", str(admitted)),
        ("RAN_MARK", str(ran)),
        ("INTAKE_MARK", str(intake)),
        ("CANCEL_GATE", str(gate)),
        ("SEED_TOOL", "flow.guide"),
        ("SEED_DIR", str(folder)),
        ("HELD_JOB_GRACE", "1"),
        ("LIFECYCLE_CLOCK", str(clock)),
    )
    server = Server(_world(tmp_path, "quiet"), Options(launcher=JOBS_LAUNCHER, environ=environ))
    started = server.call("flow.guide", {})
    job_id = started["job"]["jobId"]
    arguments = {"job_id": job_id}
    _until((folder / "ready").exists, "the job's command and helper never took their handlers")
    command, helper, supervisor = map(int, (folder / "ready").read_text().split())

    cancel = server.ask("tools/call", {"name": "jobs.cancel", "arguments": arguments})
    _until((folder / "term").exists, "the cancel never sent TERM to the job's command")
    _until((folder / "helper-term").exists, "the cancel never sent TERM to the job's helper")
    alive_after_term = (_running(command), _running(helper), (gate / "cancelled").exists())
    status = server.ask("tools/call", {"name": "jobs.status", "arguments": arguments})
    _until(lambda: "jobs.status" in _lines(admitted), "the status was never admitted behind the cancel")
    os.kill(supervisor, signal.SIGUSR1)
    _until((gate / "cancelled").exists, "the cancel never returned after the group's KILL")
    _end(server, "SIGTERM")
    _until(intake.exists, "the first end signal never closed the job queue")
    (gate / "release").write_text("")

    refused = server.reply(status, WATCHDOG_S)
    cancelled = server.reply(cancel, WATCHDOG_S)
    (clock / "go").write_text("")
    assert server.exited() == 0
    left = _remaining(reaper)

    assert alive_after_term == (True, True, False)
    assert refused is not None
    envelope = refused["result"]["structuredContent"]
    assert (envelope["status"], [finding["code"] for finding in envelope["findings"]]) == (
        "refused",
        ["jobs.shutting_down"],
    )
    assert [(each["tool"], each["arguments"], each["needs_user"]) for each in envelope["next_actions"]] == [
        ("jobs.status", arguments, True)
    ]
    assert _lines(ran) == []
    assert cancelled is not None
    answer = cancelled["result"]["structuredContent"]
    assert (answer["status"], answer["payload"]["jobId"], answer["payload"]["status"]) == (
        "ok",
        job_id,
        "cancelled",
    )
    assert (gate / "cancelled").read_text() == job_id
    assert (left, _running(command), _running(helper)) == ([], False, False)
