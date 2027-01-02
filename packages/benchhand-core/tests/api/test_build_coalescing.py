# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""A ``model.build`` call while a build of the same inputs runs (bead bhn-2folh), through the shipped chain, a real
job service and the real provider host of ``test_build_tools``: which calls follow the running job, and which start
their own (PR #1805 review r1)."""

from __future__ import annotations

import json
import sqlite3
import threading
from collections.abc import Iterator
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from benchhand_contracts.models.jobs.job_schema import JobStatus
from benchhand_core.jobs.errors import UnknownJob
from benchhand_core.kernel import build_job
from benchhand_core.tools import build_running, model_build
from kernel.test_build_fea import CONVERGING, FakeSolver, SolverAccessor, beam
from kernel.test_build_reuse import KEYS, Kernel

from api.test_build_tools import MADE, WAIT_SECONDS, Server, lamp, locked, make_server, server

__all__ = ["lamp", "locked", "server"]  # the fixtures of test_build_tools this module's tests use

COALESCED = "build.coalesced"
KEY_CONFLICT = "jobs.key_conflict"


def _build_rows(folder: Path) -> list[str]:
    """The job id of every ``model/build`` row of the project's jobs journal, read straight from the file."""
    connection = sqlite3.connect(folder / ".benchhand" / "jobs.sqlite")
    try:
        found = connection.execute("SELECT entry FROM jobs").fetchall()
    finally:
        connection.close()
    entries = [json.loads(entry) for (entry,) in found]
    return sorted(entry["jobId"] for entry in entries if entry["kind"] == "model/build")


def _codes(answer: dict[str, Any]) -> list[str]:
    return [each["code"] for each in answer.get("findings", [])]


@pytest.fixture
def held(server: Server, monkeypatch: pytest.MonkeyPatch) -> Iterator[tuple[str, threading.Event]]:
    """An unkeyed build of every part of the server's version, held at its assemble stage until the event is set:
    its job id and the event. The build is released and finished at the fixture's end."""
    assembling, release = threading.Event(), threading.Event()
    assemble = build_job._assemble

    def holding(*args: Any) -> None:
        assembling.set()
        assert release.wait(WAIT_SECONDS), "the test never released the assemble stage"
        assemble(*args)

    monkeypatch.setattr(build_job, "_assemble", holding)
    job_id = server.build({"version": server.version})
    assert assembling.wait(WAIT_SECONDS), "the held build never reached its assemble stage"
    try:
        yield job_id, release
    finally:
        release.set()
        server.finished(job_id)


def test_a_key_another_build_claimed_is_refused_even_while_a_build_of_the_call_s_inputs_runs(
    server: Server, monkeypatch: pytest.MonkeyPatch
) -> None:
    """PR #1805 review r1 (P1): key ``K`` claimed by a build of one part, a build of every part running unkeyed, a
    build of every part under ``K`` is ``jobs.key_conflict`` and starts no job (at ed83b73ee it followed the running
    build, pending with ``build.coalesced``). Over 1 s: provider processes."""
    keyed = {"version": server.version, "parts": [MADE[0]], "idempotency_key": "build:claimed"}
    claimed = server.build(keyed)
    assert server.finished(claimed)["payload"]["status"] == "succeeded"
    assemble = build_job._assemble
    assembling, release = threading.Event(), threading.Event()

    def holding(*args: Any) -> None:
        assembling.set()
        assert release.wait(WAIT_SECONDS), "the test never released the assemble stage"
        assemble(*args)

    monkeypatch.setattr(build_job, "_assemble", holding)
    running = server.build({"version": server.version})
    try:
        assert assembling.wait(WAIT_SECONDS), "the unkeyed build never reached its assemble stage"
        conflict = server.call("model.build", {"version": server.version, "idempotency_key": "build:claimed"})
    finally:
        release.set()
    server.finished(running)

    assert (conflict["status"], _codes(conflict), conflict.get("job")) == ("refused", [KEY_CONFLICT], None)
    assert _build_rows(server.folder) == sorted([claimed, running])


def test_a_fresh_key_while_a_build_of_the_call_s_inputs_runs_names_its_own_job_which_a_retry_replays(
    server: Server, held: tuple[str, threading.Event]
) -> None:
    """PR #1805 review r1 (P1): a build of every part under a fresh key, while an unkeyed one runs, starts its own
    job under that key, and the same call once both builds ended replays that job (at ed83b73ee it followed the
    running build and claimed no key, so the retry started a third build). Over 1 s: provider processes."""
    running, release = held
    arguments = {"version": server.version, "idempotency_key": "build:fresh"}
    first = server.call("model.build", arguments)
    release.set()
    assert first["status"] == "pending", first
    keyed = first["job"]["job_id"]
    assert server.finished(keyed)["payload"]["status"] == "succeeded"
    server.finished(running)

    again = server.call("model.build", arguments)

    assert (COALESCED in _codes(first), keyed != running) == (False, True), first
    assert (again["status"], again["job"]["job_id"]) == ("pending", keyed), again
    assert _build_rows(server.folder) == sorted([running, keyed])


def test_a_build_after_its_providers_manifest_changed_never_follows_the_running_build(
    server: Server, held: tuple[str, threading.Event]
) -> None:
    """PR #1805 review r1 (P2): an edit of a provider's manifest after the running build's discovery makes an
    unkeyed build of the same inputs start a job of its own, which the changed manifest refuses, as any fresh call's
    is; it never follows the running build (at ed83b73ee it did). Over 1 s: provider processes."""
    running, _release = held
    manifest = server.tmp_path / "user" / "kernel" / "benchhand-provider.toml"
    manifest.write_text(manifest.read_text(encoding="utf-8") + "# edited\n", encoding="utf-8")

    again = server.call("model.build", {"version": server.version})

    assert COALESCED not in _codes(again), again
    assert again.get("job", {}).get("job_id") != running, again


class _Journal:
    """A job service port over fixed job handles, by job id: an id it doesn't hold is an unknown job."""

    def __init__(self, handles: dict[str, Any]) -> None:
        self.handles = handles

    def run(self, operation: Any, /) -> Any:
        return operation(self)

    def status(self, job_id: str) -> Any:
        if job_id not in self.handles:
            raise UnknownJob(job_id)
        return self.handles[job_id]


def _handle(job_id: str, status: str) -> Any:
    """A stand-in for a job handle: its job id and status, all ``Running`` reads of one."""
    return SimpleNamespace(job_id=job_id, status=JobStatus(status))


def test_a_lookup_drops_every_ended_build_not_only_the_one_it_asks_for(tmp_path: Path) -> None:
    """PR #1805 review r1 (P2): a lookup of one build drops the entry of another build whose job ended, so the map
    holds only builds that may still run (at ed83b73ee an ended build stayed until a call for it came again)."""
    running = build_running.Running()
    ended = build_running.Builds(tmp_path, "a" * 40, None, None, False)
    live = build_running.Builds(tmp_path, "b" * 40, None, None, False)
    work: Any = SimpleNamespace()
    for job_id, builds in (("job-ended", ended), ("job-live", live)):
        running.admitted(build_running.Admitted(job_id, tmp_path, "0.1.0", work, False, builds))
    both = _Journal(
        {"job-ended": _handle("job-ended", "running"), "job-live": _handle("job-live", "running")}
    )
    assert running.settle_admitted(both) == []  # type: ignore[arg-type]
    journal = _Journal(
        {"job-ended": _handle("job-ended", "succeeded"), "job-live": _handle("job-live", "running")}
    )

    found = running.running(build_running.Builds(tmp_path, "c" * 40, None, None, False), journal)  # type: ignore[arg-type]

    assert (found, running.running(live, journal)) == (None, journal.handles["job-live"])  # type: ignore[arg-type]
    assert running.running(ended, _Journal({"job-ended": _handle("job-ended", "running")})) is None  # type: ignore[arg-type]


def test_a_fresh_build_while_a_build_that_may_reuse_fea_runs_starts_its_own_job_and_solves_live(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Slice 4 review r1 (P1): with the beam's load case warm in the result cache and a normal build of it in
    flight, an unkeyed ``fresh: true`` build starts its own job, which solves live and lists no reused result;
    a call with ``fresh`` omitted or false still follows the running build (at d55d1fcd7 the fresh call followed
    it and got its cached solve). Over 1 s: a provider host and three in-process builds."""
    project, version = beam(tmp_path)
    held, release, solvers = threading.Event(), threading.Event(), {True: [], False: []}
    real = model_build.build_version

    def building(opened: Any, _host: Any, call: Any, _keys: Any, _solver: Any) -> Any:
        solver = FakeSolver(CONVERGING, key="tools-1")
        solvers[call.fresh].append(solver)
        if not call.fresh and len(solvers[False]) == 2:  # the second normal build waits in flight
            held.set()
            assert release.wait(WAIT_SECONDS), "the test never released the held build"
        return real(opened, Kernel(), call, SolverAccessor(dict(KEYS)), solver)

    monkeypatch.setattr(model_build, "build_version", building)
    server = make_server(tmp_path, project, version)
    try:
        warm = server.build({"version": version})
        server.finished(warm)  # kept as a failed build, with no env/lock.txt, once its solve is stored
        running = server.build({"version": version})
        assert held.wait(WAIT_SECONDS), "the normal build never started"
        followed = [
            server.call("model.build", {"version": version, **extra}) for extra in ({}, {"fresh": False})
        ]
        fresh = server.call("model.build", {"version": version, "fresh": True})
        release.set()
        server.finished(running)
        assert fresh["status"] == "pending", fresh
        server.finished(fresh["job"]["job_id"])
    finally:
        release.set()
        server.close()

    assert [(each["job"]["job_id"], COALESCED in _codes(each)) for each in followed] == [(running, True)] * 2
    assert (fresh["job"]["job_id"] != running, COALESCED in _codes(fresh)) == (True, False), fresh
    [live] = solvers[True]
    assert live.solves() == 3
    receipt = json.loads((server.job_dir(fresh["job"]["job_id"]) / "receipt.json").read_bytes())
    assert "reused_results" not in receipt
    assert solvers[False][1].solves() == 0  # the normal build it didn't follow reused the warm solve
