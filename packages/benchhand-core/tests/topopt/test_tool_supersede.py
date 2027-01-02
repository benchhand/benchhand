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
accepted, so it is running when the newer job starts. A case with a run starts two provider processes: measured on a
loaded fleet worker, 1.6 to 3.5 s a case with 0.5 to 0.9 s of setup (noisy, not a benchmark), so all but the first are
in the heavy tier (``tests/heavy-tests.txt``)."""

from __future__ import annotations

import threading
from collections.abc import Iterator
from dataclasses import dataclass
from functools import partial
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from api.test_build_supersede import _Service, _Work
from benchhand_contracts.models.jobs.job_schema import JobStatus
from benchhand_core.jobs import service as service_module
from benchhand_core.kernel.build_job import BuildCall, BuildDone, build_version
from benchhand_core.middleware.descriptors import KERNEL_TOOLS_FLAG
from benchhand_core.project.ulid import new_ulid
from benchhand_core.record.finding import error
from benchhand_core.tools import analysis_topopt, build_running, thread_work
from benchhand_core.tools.thread_work import ThreadWork
from benchhand_core.topopt import TopoptOutcome
from benchhand_core.topopt import run as run_module
from kernel.test_build_job import FakeKernel
from project.save_support import saved
from test_job_start_transaction import COMMIT, Faults, FaultyStateDatabase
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
    """PR-justified: analysis/topopt and model/build's supersede; the one end-to-end proof on pull requests that a
    newer build stops an older run through the shared registry, since the nightly run is too late for an agent
    iterating inside a stage; the other integration cases are in the heavy tier, and the registry's cases guard
    pull requests."""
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


class _HeldFailure:
    """Every run fails at once with ``topopt.mesh_refused``, and the first one's work is held after it returned its
    report, before the report is written and the work ends, until a cancel of it was asked: the window in which a
    cancel accepted after the report was serialized would be credited to no newer job (PR #1920, P2)."""

    def __init__(self, monkeypatch: pytest.MonkeyPatch) -> None:
        self.ending, self.asked = threading.Event(), threading.Event()
        self._first = threading.Lock()
        write = thread_work.write_atomic
        accept = ThreadWork.accept_cancel

        def failed(*_args: Any) -> TopoptOutcome:
            return TopoptOutcome(finding=error("topopt.mesh_refused", TOOL, "the fixture refuses to mesh"))

        def held(path: Path, data: bytes) -> None:
            if self._first.acquire(blocking=False):
                self.ending.set()
                assert self.asked.wait(WAIT_SECONDS)
            write(path, data)

        def asked(work: ThreadWork) -> bool:
            try:
                return accept(work)
            finally:
                self.asked.set()

        monkeypatch.setattr(analysis_topopt, "run_topopt", failed)
        monkeypatch.setattr(thread_work, "write_atomic", held)
        monkeypatch.setattr(ThreadWork, "accept_cancel", asked)


def test_a_newer_job_never_claims_a_cancel_of_a_failed_run_whose_report_names_no_newer_job(
    server: Server, built: Built, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The failed run's report is settled with the cancel's reason under the work's own gate, so a cancel asked
    after it is refused: the newer call notes the run as past its commit point, never as cancelled by it, and the
    run keeps its own failure."""
    held = _HeldFailure(monkeypatch)
    started = server.call(TOOL, built.arguments())
    assert started["status"] == "pending", started
    assert held.ending.wait(WAIT_SECONDS)
    newer = _newer(built)

    answer = server.call(TOOL, newer.arguments())

    kept = _kept(server, str(started["job"]["job_id"]))
    notes = [each["message"] for each in answer.get("findings", []) if each["code"] == SUPERSEDED]
    assert "topopt.mesh_refused" in [each["code"] for each in kept["findings"]], kept
    assert "superseded_by" not in kept.get("payload", {}), kept
    assert len(notes) == 1 and "past its commit point" in notes[0] and "ended failed" in notes[0], answer


@pytest.fixture
def faults(monkeypatch: pytest.MonkeyPatch) -> Faults:
    """The journal faults of the server's job service, made after this fixture (``test_job_start_transaction``)."""
    armed = Faults()
    monkeypatch.setattr(service_module, "JobsDatabaseFile", partial(FaultyStateDatabase, faults=armed))
    return armed


def test_a_run_whose_start_a_later_journal_access_confirmed_is_registered_and_superseded(
    faults: Faults, server: Server, built: Built, monkeypatch: pytest.MonkeyPatch
) -> None:
    """PR #1920 review r1 (P2): a start whose COMMIT raised after its row reached the file answers
    ``jobs.start_undetermined``, and a later journal access confirms and launches it. The run registers as it
    launches, supersedable since its version was the newest then, so a newer version's run supersedes it (at
    dbf408731 only the call's own start registered, so the run was never registered and ran on)."""
    held = _HeldFirst(monkeypatch)
    faults.arm(COMMIT, "after")
    undetermined = server.call(TOOL, built.arguments())
    assert "jobs.start_undetermined" in [each["code"] for each in undetermined["findings"]], undetermined
    server.call("jobs.status", {"job_id": new_ulid()})  # a journal access confirms and launches it
    assert held.reached.wait(WAIT_SECONDS)
    newer = _newer(built)

    answer = server.call(TOOL, newer.arguments())

    assert answer["status"] == "pending", answer
    assert _superseded(answer) == [built.version]
    assert _kept(server, answer["job"]["job_id"])["status"] == "ok"


class _Gate:
    """The registry's lock, whose first taker waits before it takes it until ``go`` is set."""

    def __init__(self) -> None:
        self.waiting, self.go = threading.Event(), threading.Event()
        self._lock = threading.Lock()
        self._first = threading.Lock()

    def __enter__(self) -> None:
        if self._first.acquire(blocking=False):
            self.waiting.set()
            assert self.go.wait(WAIT_SECONDS)
        self._lock.acquire()

    def __exit__(self, exc_type: object, exc: object, traceback: object) -> None:
        self._lock.release()


@pytest.fixture
def gate(monkeypatch: pytest.MonkeyPatch) -> _Gate:
    """The lock of the registry the server made after this fixture."""
    made = _Gate()
    init = build_running.Running.__init__

    def gated(registry: build_running.Running) -> None:
        init(registry)
        registry.lock = made  # type: ignore[assignment]

    monkeypatch.setattr(build_running.Running, "__init__", gated)
    return made


def test_a_call_that_waited_for_the_registry_decides_at_its_launch_whether_its_version_is_the_newest(
    gate: _Gate, server: Server, built: Built, monkeypatch: pytest.MonkeyPatch
) -> None:
    """PR #1920 review r1 (P2): a call of the older version held just before the registry's lock, while a newer
    version is saved and its run sweeps the registry, launches a run of a version that wasn't the newest: it is
    never registered as supersedable, so a later run of the newer version leaves it, as any look back at an old
    version (at dbf408731 the call had decided before the lock, and registered a run the sweep had missed)."""
    held = _HeldFirst(monkeypatch)
    older: dict[str, Any] = {}
    caller = threading.Thread(target=lambda: older.update(server.call(TOOL, built.arguments())))
    caller.start()
    assert gate.waiting.wait(WAIT_SECONDS)
    newer = _newer(built)
    gate.go.set()
    caller.join(WAIT_SECONDS)
    assert older["status"] == "pending", older
    assert held.reached.wait(WAIT_SECONDS)

    answer = server.call(TOOL, newer.arguments())

    assert _superseded(answer) == [], answer
    assert server.call("jobs.status", {"job_id": older["job"]["job_id"]})["payload"]["status"] == "running"
    held.accepted.set()
    assert [_kept(server, str(each["job"]["job_id"]))["status"] for each in (older, answer)] == ["ok", "ok"]


# --- the registry's own cases -----------------------------------------------------------------------------------


def _registry(tmp_path: Path) -> tuple[build_running.Running, dict[str, _Work]]:
    """A registry with a running build ``job-build`` and a running topology run ``job-run``, both of 0.1.0."""
    running = build_running.Running()
    works = {job_id: _Work(tmp_path, job_id) for job_id in ("job-build", "job-run")}
    builds = build_running.Builds(tmp_path, "a" * 40, None, None, False)
    service = _Service(works)
    service.status = lambda job_id: SimpleNamespace(job_id=job_id, status=JobStatus.running)  # type: ignore[attr-defined]
    running.admitted(build_running.Admitted("job-build", tmp_path, "0.1.0", works["job-build"], True, builds))
    running.admitted(build_running.Admitted("job-run", tmp_path, "0.1.0", works["job-run"], True))
    assert running.settle_admitted(service) == []  # type: ignore[arg-type]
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


def test_a_run_admitted_while_the_lock_is_held_registers_at_the_next_settle_and_supersedes_older_runs(
    tmp_path: Path,
) -> None:
    """The in-process guard of late admission on pull requests: ``admitted`` never takes the registry's lock, so a
    launch on the job thread while a call holds it returns at once, and the next ``settle_admitted`` registers
    the run and supersedes the older topology run; a run launched as not the newest supersedes nothing."""
    running, works = _registry(tmp_path)
    works["job-late"] = _Work(tmp_path, "job-late")
    works["job-hotfix"] = _Work(tmp_path, "job-hotfix")
    service = _Service(works)
    service.status = lambda job_id: SimpleNamespace(job_id=job_id, status=JobStatus.running)  # type: ignore[attr-defined]

    with running.lock:
        launcher = threading.Thread(
            target=running.admitted,
            args=(build_running.Admitted("job-late", tmp_path, "0.2.0", works["job-late"], True),),
        )
        launcher.start()
        launcher.join(WAIT_SECONDS)
        assert not launcher.is_alive()
        running.admitted(build_running.Admitted("job-hotfix", tmp_path, "0.1.1", works["job-hotfix"], False))
        notes = running.settle_admitted(service)  # type: ignore[arg-type]

    assert [(note.code, note.subject) for note in notes] == [(SUPERSEDED, "0.1.0")]
    assert works["job-run"].superseded_by() == build_running.Superseder("job-late", "0.2.0")
    assert (works["job-build"].superseded_by(), works["job-hotfix"].superseded_by()) == (None, None)
    assert running.settle_admitted(service) == []  # type: ignore[arg-type]


@dataclass
class _ValuePort:
    """A job service port that compares by value and has no hash, as a dataclass port over one service does."""

    service: str


def test_model_build_and_analysis_topopt_share_one_registry_per_job_service() -> None:
    """By the port's identity: two ports that compare equal are two services' registries, and a port that compares
    by value still gets one registry (a hash of it would fail)."""
    port, twin = _ValuePort("jobs"), _ValuePort("jobs")

    assert port == twin
    assert build_running.running_of(port) is build_running.running_of(port)  # type: ignore[arg-type]
    assert build_running.running_of(port) is not build_running.running_of(twin)  # type: ignore[arg-type]
