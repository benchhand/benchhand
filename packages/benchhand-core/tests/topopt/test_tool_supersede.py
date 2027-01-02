# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""A newer version supersedes this server's running topology runs of older versions (bead bhn-nmsvn; design note
"iterate inside any stage" §6, slice 7), through the shipped chain, a real job service and the fixture solver
providers of ``topopt/test_tool.py``.

``analysis.topopt`` keeps its runs in the registry ``model.build`` keeps over the job service
(:func:`~benchhand_core.tools.build_running.running_of`). A build of the newest mainline version cancels an older
version's running topology run, and a topology run of it cancels the older version's run: the new call answers
``topopt.superseded``, and the cancelled run's kept failure report keeps a payload that names the newer job and
version in ``superseded_by`` and no field, and it publishes nothing. A run of a version that wasn't the newest as it
started is left running. The registry's own cases say which kinds each call supersedes.

Each older run is held inside its job, once both providers answered (``build_record``), until its cancel is
accepted, so it is running when the newer job starts. Each case starts two provider processes, about a second."""

from __future__ import annotations

import threading
from collections.abc import Iterator
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from api.test_build_supersede import _Service, _Work
from api.test_build_tools import Port
from benchhand_contracts.models.jobs.job_schema import JobStatus
from benchhand_core.jobs import JobService
from benchhand_core.kernel.build_job import BuildCall, BuildDone, build_version
from benchhand_core.middleware.descriptors import KERNEL_TOOLS_FLAG
from benchhand_core.project.ulid import new_ulid
from benchhand_core.tools import build_running
from benchhand_core.tools.thread_work import ThreadWork
from benchhand_core.topopt import run as run_module
from kernel.test_build_job import FakeKernel
from project.save_support import saved
from wait_support import poll

from topopt.test_run import features_of
from topopt.test_tool import CACHE, TOOL, WAIT_SECONDS, Built, Server, _built, _serving

SUPERSEDED = "topopt.superseded"
"""The note a newer job's call gives for each topology run it superseded. ``model.build`` is behind
``kernel-tools``, which this server turns on."""


@pytest.fixture
def built(tmp_path: Path) -> Built:
    return _built(tmp_path / "project")


@pytest.fixture
def server(tmp_path: Path, built: Built) -> Iterator[Server]:
    with _serving(tmp_path / "server", built, (KERNEL_TOOLS_FLAG,)) as found:
        yield found


class _HeldFirst:
    """The first run that reaches ``build_record`` waits there until a cancel of its work is accepted; every later
    run goes on at once."""

    def __init__(self, monkeypatch: pytest.MonkeyPatch) -> None:
        self.reached, self.accepted = threading.Event(), threading.Event()
        self._first = threading.Lock()
        record = run_module.build_record
        accept = ThreadWork.accept_cancel

        def held(*args: Any) -> Any:
            if self._first.acquire(blocking=False):
                self.reached.set()
                assert self.accepted.wait(WAIT_SECONDS)
            return record(*args)

        def accepted(work: ThreadWork) -> bool:
            taken = accept(work)
            if taken:
                self.accepted.set()
            return taken

        monkeypatch.setattr(run_module, "build_record", held)
        monkeypatch.setattr(ThreadWork, "accept_cancel", accepted)


def _newer(built: Built) -> Built:
    """A newer version of the cantilever, saved and built into its job directory."""
    (built.folder / "spec.md").write_text("A cantilever's design space, iterated.\n", encoding="utf-8")
    version = saved(built.world.save("iterated")).version
    done = build_version(built.world.open(), FakeKernel(features=features_of), BuildCall(version, new_ulid()))
    assert isinstance(done, BuildDone) and not done.failed, done
    return Built(built.world, version, done.job_id)


def _held_run(server: Server, held: _HeldFirst, built: Built) -> str:
    started = server.call(TOOL, built.arguments())
    assert started["status"] == "pending", started
    assert held.reached.wait(WAIT_SECONDS)
    return str(started["job"]["job_id"])


def _kept(server: Server, job_id: str) -> dict[str, Any]:
    assert poll(
        lambda: (
            server.call("jobs.status", {"job_id": job_id})["payload"]["status"] not in ("queued", "running")
        ),
        WAIT_SECONDS,
    )
    return server.call("jobs.result", {"job_id": job_id})["payload"]["result"]  # type: ignore[no-any-return]


def _superseded(answer: dict[str, Any]) -> list[str]:
    return [each["subject"] for each in answer.get("findings", []) if each["code"] == SUPERSEDED]


def _no_field(built: Built) -> bool:
    cache = built.folder / CACHE / "topopt"
    return not cache.exists() or [each.name for each in cache.iterdir()] == []


def test_a_build_of_a_newer_version_cancels_the_older_version_s_topology_run_which_names_it_and_publishes_nothing(
    server: Server, built: Built, monkeypatch: pytest.MonkeyPatch
) -> None:
    held = _HeldFirst(monkeypatch)
    old = _held_run(server, held, built)
    newer = _newer(built)

    answer = server.call("model.build", {"version": newer.version})

    assert answer["status"] == "pending", answer
    assert _superseded(answer) == [built.version]
    kept = _kept(server, old)
    assert server.call("jobs.status", {"job_id": old})["payload"]["status"] == "cancelled"
    assert kept["status"] == "error" and "topopt.cancelled" in [each["code"] for each in kept["findings"]]
    assert kept["payload"]["superseded_by"] == {"job_id": answer["job"]["job_id"], "version": newer.version}
    assert {"field", "record_path", "record", "next_action"}.isdisjoint(kept["payload"])
    assert (kept["payload"]["version"], kept["payload"]["build_job"]) == (built.version, built.job_id)
    assert _no_field(built)


def test_a_topology_run_of_a_newer_version_cancels_the_older_version_s_run(
    server: Server, built: Built, monkeypatch: pytest.MonkeyPatch
) -> None:
    held = _HeldFirst(monkeypatch)
    old = _held_run(server, held, built)
    newer = _newer(built)

    answer = server.call(TOOL, newer.arguments())

    assert answer["status"] == "pending", answer
    assert _superseded(answer) == [built.version]
    kept = _kept(server, old)
    assert kept["payload"]["superseded_by"] == {"job_id": answer["job"]["job_id"], "version": newer.version}
    done = _kept(server, answer["job"]["job_id"])
    assert done["status"] == "ok" and "superseded_by" not in done["payload"], done


def test_a_topology_run_of_an_older_version_started_after_a_newer_save_is_left_running(
    server: Server, built: Built, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A run of a version that wasn't the newest mainline one as it started, as on a look back at an old version,
    neither supersedes nor is superseded."""
    held = _HeldFirst(monkeypatch)
    newer = _newer(built)
    old = _held_run(server, held, built)

    answer = server.call("model.build", {"version": newer.version})

    assert answer["status"] == "pending", answer
    assert _superseded(answer) == []
    assert server.call("jobs.status", {"job_id": old})["payload"]["status"] == "running"
    held.accepted.set()
    kept = _kept(server, old)
    assert kept["status"] == "ok" and "superseded_by" not in kept["payload"], kept


# --- the registry's own cases -----------------------------------------------------------------------------------


def _registry(tmp_path: Path) -> tuple[build_running.Running, dict[str, _Work]]:
    """A registry with a running build ``job-build`` and a running topology run ``job-run``, both of 0.1.0."""
    running = build_running.Running()
    works = {job_id: _Work(tmp_path, job_id) for job_id in ("job-build", "job-run")}
    handle: Any = SimpleNamespace(job_id="job-build", status=JobStatus.running)
    builds = build_running.Builds(tmp_path, "a" * 40, None, None)
    running.started(builds, handle, "0.1.0", (works["job-build"], True))
    run: Any = SimpleNamespace(job_id="job-run", status=JobStatus.running)
    service = _Service(works)
    service.status = lambda job_id: SimpleNamespace(job_id=job_id, status=JobStatus.running)  # type: ignore[attr-defined]
    running.started_run(tmp_path, run, "0.1.0", (works["job-run"], True), service)  # type: ignore[arg-type]
    return running, works


def test_a_build_s_call_supersedes_older_builds_and_topology_runs_each_with_its_own_code(
    tmp_path: Path,
) -> None:
    running, works = _registry(tmp_path)
    by = build_running.Superseder("job-new", "0.2.0")

    notes = running.supersede(tmp_path, by, _Service(works))  # type: ignore[arg-type]

    assert sorted(note.code for note in notes) == ["build.superseded", SUPERSEDED]
    assert [works[each].superseded_by() for each in ("job-build", "job-run")] == [by, by]


def test_a_topology_run_s_call_supersedes_only_older_topology_runs(tmp_path: Path) -> None:
    """A build kept running with ``supersede: false`` stays so when a topology run of a newer version starts."""
    running, works = _registry(tmp_path)
    by = build_running.Superseder("job-new", "0.2.0")

    notes = running.supersede(tmp_path, by, _Service(works), build_running.TOPOPT)  # type: ignore[arg-type]

    assert [note.code for note in notes] == [SUPERSEDED]
    assert (works["job-build"].superseded_by(), works["job-run"].superseded_by()) == (None, by)


def test_model_build_and_analysis_topopt_share_one_registry_per_job_service(tmp_path: Path) -> None:
    """By the service's identity: two ports that compare equal, as two dataclass ports over one service do, are two
    services' registries, and a port that compares by value still gets one registry (a hash of it would fail)."""
    service = JobService(tmp_path, grace_seconds=0.5)
    try:
        port, twin = Port(service), Port(service)

        assert port == twin
        assert build_running.running_of(port) is build_running.running_of(port)
        assert build_running.running_of(port) is not build_running.running_of(twin)
    finally:
        service.close()
