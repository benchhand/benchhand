# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""A ``model.build`` of a newer version supersedes this server's running builds of older versions, through the
shipped chain, a real job service and the fixture kernel provider (bead bhn-fv377; design note "iterate inside any
stage" §2).

Iterating inside a stage is edit, save, build: the build of the newest mainline version cancels the older
version's build, the new call answers ``build.superseded`` for it, and the cancelled job's kept payload names the
new job and version in ``superseded_by``. A cancelled build is never credited. ``supersede: false`` keeps the old
build running, as do a build ``project.open`` started on its own (an ``open-attach:`` key) and a build of an older
version while a newer one exists. A cancel that comes after the old build's commit point isn't accepted, and the note says so.

Each older build is held inside its job at a point of the build (``_Held``) until its cancel is accepted or the
test lets it go, so it is running when the newer build starts."""

from __future__ import annotations

import threading
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest
from benchhand_core.kernel import build_job
from benchhand_core.tools import thread_work
from launch_support import LOCKED, launch_in
from project.save_support import World, saved, world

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
    """The first build that reaches ``point`` waits there until a cancel of it is asked or ``release`` is set."""

    def __init__(self, monkeypatch: pytest.MonkeyPatch, point: str) -> None:
        self.reached, self.release = threading.Event(), threading.Event()
        self._first = threading.Lock()
        accept = thread_work.ThreadWork.accept_cancel

        def accepted(work: thread_work.ThreadWork) -> bool:
            taken = accept(work)
            self.release.set()  # accepted, the build stops at its next gate; settled, the cancel waits for its end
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
        if self._first.acquire(blocking=False):
            self.reached.set()
            self.release.wait(WAIT_SECONDS)


def _newer(server: Server, lamp: World) -> str:
    part = lamp.folder / KNUCKLE
    part.write_text(part.read_text().replace("knuckle_r = 9.0", "knuckle_r = 9.5"))
    return saved(lamp.save("a larger knuckle")).version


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
    """Over 1 s: two builds through a provider process. PR tier: it is iterating inside a stage end to end, and a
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


def _kept_running(server: Server, held: _Held, old: str, answer: dict[str, Any]) -> None:
    """The older build wasn't superseded: no finding, and it runs on to its own end once let go."""
    assert _superseded(answer) == []
    assert server.call("jobs.status", {"job_id": old})["payload"]["status"] == "running"
    held.release.set()
    assert server.finished(old)["payload"]["status"] == "succeeded"
    assert "superseded_by" not in server.call("jobs.result", {"job_id": old})["payload"]["result"]["payload"]


@pytest.mark.parametrize(
    ("older", "newer"),
    [
        ({}, {"supersede": False}),
        ({"idempotency_key": "open-attach:" + "0" * 40}, {}),
    ],
    ids=["the new call opts out with supersede false", "the old build is one project.open started"],
)
def test_an_older_build_is_left_running_when_the_call_opts_out_or_the_old_build_is_the_open_s(
    server: Server,
    lamp: World,
    monkeypatch: pytest.MonkeyPatch,
    older: dict[str, Any],
    newer: dict[str, Any],
) -> None:
    """Over 1 s: two builds through a provider process; nightly."""
    held = _Held(monkeypatch, "checks")
    old = _held_build(server, held, {"version": server.version, **older})
    version = _newer(server, lamp)

    answer = _started(server, {"version": version, **newer})

    _kept_running(server, held, old, answer)
    assert server.finished(answer["job"]["job_id"])["payload"]["status"] == "succeeded"


def test_a_build_of_an_older_version_while_a_newer_one_exists_supersedes_nothing(
    server: Server, lamp: World, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Over 1 s: two builds through a provider process; nightly. A hotfix-like build of the older version is no
    iteration: the newer version's running build is left alone."""
    first = server.version
    held = _Held(monkeypatch, "checks")
    newer = _held_build(server, held, {"version": _newer(server, lamp)})

    answer = _started(server, {"version": first})

    _kept_running(server, held, newer, answer)
    assert server.finished(answer["job"]["job_id"])["payload"]["status"] == "succeeded"


def test_an_older_build_past_its_commit_point_is_not_cancelled_and_its_note_says_so(
    server: Server, lamp: World, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Over 1 s: two builds through a provider process; nightly. The old build is held after its work settled and
    before its receipt is written, so the cancel isn't accepted and carries no ``superseded_by``. The stop still
    waits for its work, which then stops before its attach, so it fails with ``build.attach_stopped``, as any
    ``jobs.cancel`` past the commit point leaves a build: never credited, and a retry under its key runs again."""
    held = _Held(monkeypatch, "receipt")
    old = _held_build(server, held, {"version": server.version})

    answer = _started(server, {"version": _newer(server, lamp)})

    [note] = _superseded(answer)
    assert old in note and "past its commit point" in note and "it ended failed" in note, note
    kept = server.call("jobs.result", {"job_id": old})["payload"]["result"]
    assert "superseded_by" not in kept["payload"], kept
    assert "build.attach_stopped" in [each["code"] for each in kept["findings"]]
    assert server.finished(answer["job"]["job_id"])["payload"]["status"] == "succeeded"
