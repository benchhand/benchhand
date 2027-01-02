# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""A ``model.build`` of a newer version supersedes this server's running builds of older versions, through the
shipped chain, a real job service and the fixture kernel provider (bead bhn-fv377; design note "iterate inside any
stage" §2).

Iterating inside a stage is edit, save, build: the build of the newest mainline version cancels the older
version's build, the new call answers ``build.superseded`` for it, and the cancelled job's kept payload names the
new job and version in ``superseded_by``. A cancelled build is never credited. ``supersede: false`` keeps the old
build running, as do a build of a version that isn't the newest and a build started while a newer version existed,
such as a hotfix; ``benchhand/tests/api/test_server_build.py`` runs the real ``project.open`` for its own builds.
Every running job of one build is superseded, and a replay of a key supersedes nothing. A cancel that comes after
the old build's commit point isn't accepted, and the note says so. The registry's own cases run over a real
``ThreadWork`` and a stand-in service: who won a cancel, and a stop that timed out after it was accepted.

Each older build is held inside its job at a point of the build (``_Held``) until its cancel is accepted or the
test lets it go, so it is running when the newer build starts."""

from __future__ import annotations

import re
import threading
import time
from collections.abc import Iterator
from contextlib import AbstractContextManager
from functools import partial
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from benchhand_contracts.models.jobs.job_schema import JobStatus, ProcessIdentity
from benchhand_core.jobs import service as service_module
from benchhand_core.jobs.work import WaitTimedOut
from benchhand_core.kernel import build_job
from benchhand_core.project.ulid import new_ulid
from benchhand_core.tools import build_running, thread_work
from launch_support import LOCKED, launch_in
from project.save_support import World, saved, world
from test_job_start_transaction import COMMIT, Faults, FaultyStateDatabase

from api.test_build_tools import KNUCKLE, WAIT_SECONDS, Server, make_server


@pytest.fixture(autouse=True)
def _locked(monkeypatch: pytest.MonkeyPatch) -> None:
    launch_in(monkeypatch, LOCKED)


@pytest.fixture
def lamp(tmp_path: Path) -> World:
    return world(tmp_path, lamp=True)


@pytest.fixture
def server(tmp_path: Path, lamp: World) -> Iterator[Server]:
    found = make_server(tmp_path, lamp, saved(lamp.save("the lamp")).version)
    try:
        yield found
    finally:
        found.close()


class _Held:
    """The first ``count`` builds that reach ``point`` each wait there, on its work's thread, until a cancel of its
    work is asked or ``release`` is set."""

    def __init__(self, monkeypatch: pytest.MonkeyPatch, point: str, count: int = 1) -> None:
        self.reached, self.release = threading.Event(), threading.Event()
        self._count = count
        self._waits: dict[threading.Thread, threading.Event] = {}
        self._lock = threading.Lock()
        accept = thread_work.ThreadWork.accept_cancel

        def accepted(work: thread_work.ThreadWork) -> bool:
            taken = accept(work)
            with (
                self._lock
            ):  # accepted, the build stops at its next gate; settled, the cancel waits for its end
                wait = self._waits.get(work._thread)  # type: ignore[arg-type]  # noqa: SLF001 - the work's own thread
            if wait is not None:
                wait.set()
            return taken

        monkeypatch.setattr(thread_work.ThreadWork, "accept_cancel", accepted)
        if point == "checks":
            publish = build_job.publish_in_job

            def held(job: Any, relative: str, data: bytes) -> Any:
                published = publish(job, relative, data)
                if relative == build_job.CHECKS_FILE:
                    self._hold()
                return published

            monkeypatch.setattr(build_job, "publish_in_job", held)
        else:  # past the commit point: the receipt is written once the work settled
            write = build_job.write_receipt

            def written(*args: Any, **kwargs: Any) -> Any:
                self._hold()
                return write(*args, **kwargs)

            monkeypatch.setattr(build_job, "write_receipt", written)

    def _hold(self) -> None:
        with self._lock:
            if len(self._waits) >= self._count:
                return
            wait = self._waits[threading.current_thread()] = threading.Event()
            if len(self._waits) == self._count:
                self.reached.set()
        due = time.monotonic() + WAIT_SECONDS
        while not (wait.is_set() or self.release.is_set()) and time.monotonic() < due:
            wait.wait(0.05)


def _newer(server: Server, lamp: World, radius: str = "9.5") -> str:
    """Save a version whose knuckle radius is ``radius``."""
    part = lamp.folder / KNUCKLE
    part.write_text(re.sub(r"knuckle_r = [0-9.]+", f"knuckle_r = {radius}", part.read_text()))
    return saved(lamp.save(f"a knuckle of {radius}")).version


def _started(server: Server, arguments: dict[str, Any]) -> dict[str, Any]:
    answer = server.call("model.build", arguments)
    assert answer["status"] == "pending", answer
    return answer


def _superseded(answer: dict[str, Any]) -> list[str]:
    return [each["message"] for each in answer.get("findings", []) if each["code"] == "build.superseded"]


def _held_build(server: Server, held: _Held, arguments: dict[str, Any]) -> str:
    job_id = str(_started(server, arguments)["job"]["job_id"])
    assert held.reached.wait(WAIT_SECONDS)
    return job_id


def test_a_build_of_a_newer_version_cancels_the_running_build_of_the_older_one_and_names_itself_there(
    server: Server, lamp: World, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Over 1 s: two builds through a provider process. PR-justified: it is iterating inside a stage end to end, and a
    break leaves an old build running beside the new one or credits it."""
    held = _Held(monkeypatch, "checks")
    old = _held_build(server, held, {"version": server.version})
    newer = _newer(server, lamp)

    answer = _started(server, {"version": newer})
    new = answer["job"]["job_id"]

    [note] = _superseded(answer)
    assert old in note and new in note and "was cancelled" in note, note
    assert server.finished(old)["payload"]["status"] == "cancelled"
    kept = server.call("jobs.result", {"job_id": old})["payload"]["result"]
    assert kept["status"] == "error", kept
    assert kept["payload"]["superseded_by"] == {"job_id": new, "version": newer}
    assert server.finished(new)["payload"]["status"] == "succeeded"
    assert "superseded_by" not in server.call("jobs.result", {"job_id": new})["payload"]["result"]["payload"]


@pytest.fixture
def faults(monkeypatch: pytest.MonkeyPatch) -> Faults:
    """The journal faults of the server's job service, made after this fixture (``test_job_start_transaction``)."""
    armed = Faults()
    monkeypatch.setattr(service_module, "JobsDatabaseFile", partial(FaultyStateDatabase, faults=armed))
    return armed


def test_a_build_whose_start_a_later_journal_access_confirmed_is_registered_and_superseded(
    faults: Faults, server: Server, lamp: World, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Bead bhn-3qs3w (PR #1920 review r1, P2's build sibling): a start whose COMMIT raised after its row reached
    the file answers ``jobs.start_undetermined``, and a later journal access confirms and launches it. The build
    registers as it launches, supersedable since its version was the newest then, so a newer version's build
    supersedes it (at dbf408731 only the call's own start registered, so the build was never registered and ran
    on beside the new one)."""
    held = _Held(monkeypatch, "checks")
    faults.arm(COMMIT, "after")
    undetermined = server.call("model.build", {"version": server.version})
    assert "jobs.start_undetermined" in [each["code"] for each in undetermined["findings"]], undetermined
    server.call("jobs.status", {"job_id": new_ulid()})  # a journal access confirms and launches it
    assert held.reached.wait(WAIT_SECONDS)
    newer = _newer(server, lamp)

    answer = _started(server, {"version": newer})

    [note] = _superseded(answer)
    assert "was cancelled" in note and server.version in note, note
    assert server.finished(answer["job"]["job_id"])["payload"]["status"] == "succeeded"


def _kept_running(server: Server, held: _Held, old: str, answer: dict[str, Any]) -> None:
    """The older build wasn't superseded: no finding, and it runs on to its own end once let go."""
    assert _superseded(answer) == []
    assert server.call("jobs.status", {"job_id": old})["payload"]["status"] == "running"
    held.release.set()
    assert server.finished(old)["payload"]["status"] == "succeeded"
    assert "superseded_by" not in server.call("jobs.result", {"job_id": old})["payload"]["result"]["payload"]


def test_an_older_build_is_left_running_when_the_newer_call_opts_out_with_supersede_false(
    server: Server, lamp: World, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Over 1 s: two builds through a provider process; nightly (tests/heavy-tests.txt)."""
    held = _Held(monkeypatch, "checks")
    old = _held_build(server, held, {"version": server.version})

    answer = _started(server, {"version": _newer(server, lamp), "supersede": False})

    _kept_running(server, held, old, answer)
    assert server.finished(answer["job"]["job_id"])["payload"]["status"] == "succeeded"


def test_a_build_of_a_version_that_was_not_the_newest_supersedes_nothing(
    server: Server, lamp: World, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Over 1 s: two builds through a provider process; nightly (tests/heavy-tests.txt). V1 builds, then V2 and V3
    are saved and V2 builds: V2 is newer than V1 but not the newest, so it is no iteration and V1 runs on (PR #1885
    review r1: with two versions the ordering check alone kept this green)."""
    held = _Held(monkeypatch, "checks")
    old = _held_build(server, held, {"version": server.version})
    second = _newer(server, lamp, "9.5")
    _newer(server, lamp, "10.0")

    answer = _started(server, {"version": second})

    _kept_running(server, held, old, answer)
    assert server.finished(answer["job"]["job_id"])["payload"]["status"] == "succeeded"


def test_a_hotfix_build_started_while_a_newer_version_existed_is_never_superseded_later(
    server: Server, lamp: World, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Over 1 s: two builds through a provider process; nightly (tests/heavy-tests.txt). V2 is saved, a hotfix
    build of V1 starts, then V3 is saved and built: V1's build was historical when it started, so V3 leaves it
    running (PR #1885 review r1, P2: at e75e246f5 V3 cancelled it)."""
    first = server.version
    _newer(server, lamp, "9.5")
    held = _Held(monkeypatch, "checks")
    hotfix = _held_build(server, held, {"version": first})

    answer = _started(server, {"version": _newer(server, lamp, "10.0")})

    _kept_running(server, held, hotfix, answer)
    assert server.finished(answer["job"]["job_id"])["payload"]["status"] == "succeeded"


def test_every_running_build_of_one_version_is_superseded_and_a_replay_of_its_key_changes_nothing(
    server: Server, lamp: World, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Over 1 s: three builds through a provider process; nightly (tests/heavy-tests.txt). Two keyed calls start two
    jobs of the same build, and a retry under the first key replays its job: the newer version's build cancels both,
    and each names it (PR #1885 review r1, P2: at e75e246f5 the registry kept one job per build, and the replay's
    unlaunched work replaced the first job's, so one job ran on and the other lost its ``superseded_by``)."""
    held = _Held(monkeypatch, "checks", count=2)
    first = _started(server, {"version": server.version, "idempotency_key": "first"})["job"]["job_id"]
    second = _started(server, {"version": server.version, "idempotency_key": "second"})["job"]["job_id"]
    assert held.reached.wait(WAIT_SECONDS)
    assert _started(server, {"version": server.version, "idempotency_key": "first"})["job"]["job_id"] == first
    newer = _newer(server, lamp)

    answer = _started(server, {"version": newer})
    new = answer["job"]["job_id"]

    notes = _superseded(answer)
    assert len(notes) == 2 and all("was cancelled" in note for note in notes), notes
    for old in (first, second):
        assert server.finished(old)["payload"]["status"] == "cancelled"
        kept = server.call("jobs.result", {"job_id": old})["payload"]["result"]
        assert kept["payload"]["superseded_by"] == {"job_id": new, "version": newer}, kept
    assert server.finished(new)["payload"]["status"] == "succeeded"


def test_an_older_build_past_its_commit_point_is_not_cancelled_and_its_note_says_so(
    server: Server, lamp: World, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Over 1 s: two builds through a provider process; nightly (tests/heavy-tests.txt). The old build is held after
    its work settled and before its receipt is written, so the cancel isn't accepted and carries no
    ``superseded_by``. The stop still waits for its work, which then stops before its attach, so it fails with
    ``build.attach_stopped``, as any ``jobs.cancel`` past the commit point leaves a build: never credited, and a
    retry under its key runs again."""
    held = _Held(monkeypatch, "receipt")
    old = _held_build(server, held, {"version": server.version})

    answer = _started(server, {"version": _newer(server, lamp)})

    [note] = _superseded(answer)
    assert old in note and "past its commit point" in note and "it ended failed" in note, note
    kept = server.call("jobs.result", {"job_id": old})["payload"]["result"]
    assert "superseded_by" not in kept["payload"], kept
    assert "build.attach_stopped" in [each["code"] for each in kept["findings"]]
    assert server.finished(answer["job"]["job_id"])["payload"]["status"] == "succeeded"


class _Work:
    """A build's work for ``Running`` over a real ``ThreadWork`` that never runs: its cancel is accepted or not as
    the service's is."""

    def __init__(self, tmp_path: Path, name: str) -> None:
        identity = ProcessIdentity(pid=1, identity="test")
        self.thread = thread_work.ThreadWork(identity, tmp_path / name, name)

    def superseding(self, by: build_running.Superseder) -> AbstractContextManager[None]:
        return self.thread.offering(by)

    def superseded_by(self) -> build_running.Superseder | None:
        reason = self.thread.cancel_reason
        return reason if isinstance(reason, build_running.Superseder) else None


class _Service:
    """A job service port whose cancel asks the work of its job to accept it, and whose stop times out when
    ``stuck``, as a build's stop past its grace does."""

    def __init__(self, works: dict[str, _Work], *, stuck: bool = False) -> None:
        self.works, self.stuck = works, stuck

    def run(self, operation: Any, /) -> Any:
        return operation(self)

    def cancel_answer(self, job_id: str) -> tuple[Any, None]:
        accepted = self.works[job_id].thread.accept_cancel()
        if self.stuck:
            raise WaitTimedOut(f"the job {job_id} did not end")
        return SimpleNamespace(
            job_id=job_id, status=JobStatus.cancelled if accepted else JobStatus.succeeded
        ), None


def _registered(tmp_path: Path, jobs: dict[str, str]) -> tuple[build_running.Running, dict[str, _Work]]:
    """A registry of a running, supersedable build of version ``jobs[job_id]`` for each job id."""
    running = build_running.Running()
    works = {job_id: _Work(tmp_path, job_id) for job_id in jobs}
    builds = build_running.Builds(tmp_path, "a" * 40, None, None, False)
    for job_id, version in jobs.items():
        running.admitted(
            build_running.Admitted(job_id, tmp_path, version, works[job_id], True, builds, False)
        )
    service: Any = _Service(works)
    service.status = lambda job_id: SimpleNamespace(job_id=job_id, status=JobStatus.running)
    assert running.settle_admitted(service) == []
    return running, works


def test_two_running_jobs_of_one_build_are_both_superseded(tmp_path: Path) -> None:
    """PR #1885 review r1 (P2): the registry holds every running job by its id, so two jobs of the same build are
    both cancelled (at e75e246f5 it kept the last one per build and the other ran on)."""
    running, works = _registered(tmp_path, {"job-a": "0.1.0", "job-b": "0.1.0"})
    by = build_running.Superseder("job-new", "0.2.0")

    notes = running.supersede(tmp_path, by, _Service(works))  # type: ignore[arg-type]

    assert [note.message.split(" which ")[1] for note in notes] == [build_running._CANCELLED] * 2  # noqa: SLF001
    assert [works[each].superseded_by() for each in ("job-a", "job-b")] == [by, by]


def test_a_cancel_another_caller_had_accepted_first_is_not_credited_to_the_newer_build(
    tmp_path: Path,
) -> None:
    """PR #1885 review r1 (P2): a ``jobs.cancel`` the service accepted before the supersession keeps its own
    reason: the build names no superseder, and the note says another cancel came first (at e75e246f5 the reason
    was written before the cancel was decided, so the manual cancel read as supersession)."""
    running, works = _registered(tmp_path, {"job-old": "0.1.0"})
    assert works["job-old"].thread.accept_cancel()  # the user's jobs.cancel, accepted first

    [note] = running.supersede(tmp_path, build_running.Superseder("job-new", "0.2.0"), _Service(works))  # type: ignore[arg-type]

    assert note.message.endswith(build_running._ALREADY), note.message  # noqa: SLF001
    assert works["job-old"].superseded_by() is None


def test_a_stop_that_times_out_after_its_cancel_was_accepted_keeps_the_first_superseder(
    tmp_path: Path,
) -> None:
    """PR #1885 review r1 (P2): a supersession whose cancel was accepted and whose stop then timed out is reported
    as still stopping and leaves the registry, and a third version's build neither cancels it again nor renames
    its superseder (at e75e246f5 the timeout kept it registered and the third build overwrote the reason)."""
    running, works = _registered(tmp_path, {"job-old": "0.1.0"})
    stuck = _Service(works, stuck=True)
    second = build_running.Superseder("job-second", "0.2.0")

    [note] = running.supersede(tmp_path, second, stuck)  # type: ignore[arg-type]
    later = running.supersede(tmp_path, build_running.Superseder("job-third", "0.3.0"), stuck)  # type: ignore[arg-type]
    with works["job-old"].superseding(build_running.Superseder("job-third", "0.3.0")):
        works["job-old"].thread.accept_cancel()  # a cancel accepted again keeps the first reason

    assert note.message.endswith(build_running._STOPPING), note.message  # noqa: SLF001
    assert later == []
    assert works["job-old"].superseded_by() == second


def test_work_that_concluded_refuses_a_later_cancel_and_one_that_came_first_keeps_its_superseder(
    tmp_path: Path,
) -> None:
    """PR #1920 review r1 (P2): work concludes just before it writes its report, its failure's included, so a
    cancel asked after a report that names no newer job is refused and never noted as cancelled; one accepted
    before is named in the report (at dbf408731 a failed job read the reason, then stayed cancellable)."""
    running, works = _registered(tmp_path, {"job-done": "0.1.0"})
    taken = _Work(tmp_path, "job-taken")
    first = build_running.Superseder("job-first", "0.2.0")
    with taken.superseding(first):
        assert taken.thread.accept_cancel()

    reasons = [works["job-done"].thread.conclude(), taken.thread.conclude()]
    [note] = running.supersede(tmp_path, build_running.Superseder("job-new", "0.3.0"), _Service(works))  # type: ignore[arg-type]

    assert reasons == [None, first]
    assert note.message.endswith(
        "was past its commit point, so the cancel didn't take and it ended succeeded"
    )
    assert works["job-done"].superseded_by() is None
