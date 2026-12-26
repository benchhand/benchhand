# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""A decision retitle's live run, settled back when an editor moves a file of its plan away, or puts a folder where
a file was (bhn-tw6t2, mutmut "no tests"; design-v8.7 §5 Decisions, step 5) [INV-1, C-17].

``test_decision_kills.py`` runs the same scenes in a forked child, which mutmut's stats and a coverage run can't see.
Here the retitle runs on a thread of this process, stopped at the plan's own pause points
(:mod:`benchhand_core.project.pause`), so the editor's action is at an exact point with no timing in it and the
plan's settle-back code runs where both measure it. What each case pins is the reply's codes and what is left on disk
and in the store: the plan's changes taken back, the intent gone and the ``op_id`` free, or the intent kept for
``--resume`` and ``--abort`` when a path stops; a folder an editor put where a file was, back at its path and never
over a file made there since.
"""

from __future__ import annotations

import os
import threading
import time
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest
from benchhand_contracts import Finding
from benchhand_core.project.faults import fault_hook
from benchhand_core.project.pause import PAUSE_AT, PAUSE_DIR, pause, signal_file
from benchhand_core.project.plan import ABORT, replay
from benchhand_core.project.ulid import new_ulid
from git_support import plain_git

from .decision_support import Inputs, Project, codes, server
from .decision_support import open_project as open_through_chain
from .plan_support import intent_exists, site_at, slots

pytestmark = pytest.mark.usefixtures(plain_git.__name__)

PINS = "decisions/DR-003-press-fit-pivot-pins.md"
SHOULDER = "decisions/DR-003-pins-with-a-shoulder.md"
SHOP = "decisions/DR-003-shop-pins.md"
BUSHINGS = "decisions/DR-004-bushings.md"
SPEC = "spec.md"
SPEC_TEXT = "# Lamp\n\nThe pins: [DR-003](decisions/DR-003-press-fit-pivot-pins.md#why).\n"
EDITED = "\nAn editor's line.\n"
_WAIT_SECONDS = 20.0
_POLL_SECONDS = 0.002


@pytest.fixture(scope="module")
def run() -> tuple[Inputs, Any]:
    return server()


@pytest.fixture
def project(run: tuple[Inputs, Any], tmp_path: Path) -> Project:
    inputs, chain = run
    return open_through_chain(inputs, chain, tmp_path)


@pytest.fixture
def pauses(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[Path]:
    """The folder the pause points signal in; each case arms its own points."""
    folder = tmp_path / "pauses"
    folder.mkdir()
    monkeypatch.setenv(PAUSE_DIR, str(folder))
    monkeypatch.delenv(PAUSE_AT, raising=False)
    yield folder


class Retitle:
    """``record.write_decision`` of ``arguments`` on a thread, with the plan's pause points ``points`` armed: the test
    acts once :meth:`wait` returns for a point, :meth:`release` lets the plan go on, and :meth:`finish` gives the
    reply."""

    def __init__(self, project: Project, arguments: dict[str, Any], pauses: Path, *points: str) -> None:
        self.pauses = pauses
        self.reply: dict[str, Any] = {}
        self.failure: BaseException | None = None
        os.environ[PAUSE_AT] = ",".join(points)
        self.thread = threading.Thread(target=self._run, args=(project, arguments))
        self.thread.start()
        self.wait(points[0])

    def _run(self, project: Project, arguments: dict[str, Any]) -> None:
        try:
            with fault_hook(pause):
                self.reply = project.write(**arguments)
        except BaseException as error:  # reported by `finish`, on the test's thread
            self.failure = error

    def wait(self, point: str) -> None:
        """Return once the plan stands at ``point``; a plan that left first fails the test."""
        ready = signal_file(self.pauses, point, "ready")
        deadline = time.monotonic() + _WAIT_SECONDS
        while not ready.exists():
            self.thread.join(_POLL_SECONDS)
            assert self.thread.is_alive(), f"the retitle left before {point}: {self.failure!r} {self.reply}"
            assert time.monotonic() < deadline, f"the retitle never reached {point}"

    def release(self, point: str) -> None:
        signal_file(self.pauses, point, "go").write_bytes(b"")

    def finish(self, *points: str) -> dict[str, Any]:
        for point in points:
            self.release(point)
        self.thread.join(_WAIT_SECONDS)
        assert not self.thread.is_alive(), "the retitle never left its pause point"
        os.environ.pop(PAUSE_AT, None)
        assert self.failure is None, repr(self.failure)
        return self.reply


def _cited(project: Project) -> dict[str, Any]:
    """DR-003 with a spec and a second decision that cite it: a retitle rewrites both."""
    replies = [project.create(title) for title in ("Print in PETG", "Use M3 screws", "Press-fit pivot pins")]
    (project.folder / SPEC).write_text(SPEC_TEXT, encoding="utf-8")
    project.create("Bushings", body="See [the pins](DR-003-press-fit-pivot-pins.md).\n")
    return replies[2]


def _arguments(created: dict[str, Any]) -> dict[str, Any]:
    return {
        "op_id": new_ulid(),
        "decision_id": "DR-003",
        "sha256": created["sha256"],
        "title": "Pins with a shoulder",
    }


def _bytes(folder: Path, *paths: str) -> dict[str, bytes]:
    return {path: (folder / path).read_bytes() for path in paths}


def test_a_decision_moved_after_every_other_path_installed_takes_all_of_them_back_and_frees_the_op_id(
    project: Project, pauses: Path
) -> None:
    created = _cited(project)
    arguments = _arguments(created)
    before = _bytes(project.folder, PINS, SPEC, BUSHINGS)
    point = f"installed({BUSHINGS})"
    retitle = Retitle(project, arguments, pauses, point)
    assert (project.folder / SHOULDER).is_file()
    assert (project.folder / SPEC).read_bytes() != before[SPEC]
    (project.folder / PINS).rename(project.folder / SHOP)

    reply = retitle.finish(point)

    assert (reply["status"], codes(reply)) == ("refused", ["write.conflict"]), reply
    assert "payload" not in reply
    assert not (project.folder / SHOULDER).exists()
    assert _bytes(project.folder, SPEC, BUSHINGS) == {path: before[path] for path in (SPEC, BUSHINGS)}
    assert (project.folder / SHOP).read_bytes() == before[PINS]
    assert intent_exists(project.folder) is False
    assert isinstance(replay(site_at(project.folder), ABORT), Finding)  # write.not_interrupted
    # the op_id is free: once the editor puts the file back, the same call goes through
    (project.folder / SHOP).rename(project.folder / PINS)
    again = project.write(**arguments)
    assert again["status"] == "ok", again
    assert (again["payload"]["decision"], again["payload"]["path"]) == ("DR-003", SHOULDER)


def test_a_path_that_stops_the_settling_back_keeps_the_intent_for_resume_and_abort(
    project: Project, pauses: Path
) -> None:
    created = _cited(project)
    arguments = _arguments(created)
    pins = (project.folder / PINS).read_bytes()
    point = f"installed({BUSHINGS})"
    retitle = Retitle(project, arguments, pauses, point)
    (project.folder / PINS).rename(project.folder / SHOP)
    saved = (project.folder / SPEC).read_bytes() + EDITED.encode()
    (project.folder / SPEC).write_bytes(saved)  # neither the plan's start nor its goal

    reply = retitle.finish(point)

    assert reply["status"] == "refused", reply
    assert codes(reply) == ["write.conflict", "write.conflict"]
    assert [finding.get("path") for finding in reply["findings"]][-1] == SPEC
    assert (project.folder / SPEC).read_bytes() == saved
    assert (project.folder / SHOP).read_bytes() == pins
    assert intent_exists(project.folder) is True
    retried = project.write(**arguments)
    assert (retried["status"], codes(retried)) == ("refused", ["write.interrupted"]), retried


def test_a_folder_put_where_a_file_of_the_plan_was_goes_back_to_its_path(
    project: Project, pauses: Path
) -> None:
    created = _cited(project)
    point = f"classified({SPEC})"
    retitle = Retitle(project, _arguments(created), pauses, point)
    spec = project.folder / SPEC
    spec.unlink()
    spec.mkdir()
    (spec / "note.txt").write_text("a checkout's folder\n", encoding="utf-8")

    reply = retitle.finish(point)

    assert reply["status"] == "refused", reply
    assert codes(reply) == ["write.conflict"]
    assert [finding.get("path") for finding in reply["findings"]] == [SPEC]
    assert (spec / "note.txt").read_text(encoding="utf-8") == "a checkout's folder\n"
    assert slots(project.folder) == []  # nothing of the plan is left holding it
    assert intent_exists(project.folder) is True


def test_a_folder_in_a_slot_stays_there_when_a_file_was_made_at_its_path_meanwhile(
    project: Project, pauses: Path
) -> None:
    created = _cited(project)
    classified, displaced = f"classified({SPEC})", f"displaced({SPEC})"
    retitle = Retitle(project, _arguments(created), pauses, classified, displaced)
    spec = project.folder / SPEC
    spec.unlink()
    spec.mkdir()
    (spec / "note.txt").write_text("a checkout's folder\n", encoding="utf-8")
    retitle.release(classified)
    retitle.wait(displaced)
    spec.write_text("an editor's new file\n", encoding="utf-8")

    reply = retitle.finish(displaced)

    assert reply["status"] == "refused", reply
    assert codes(reply) == ["write.conflict"]
    assert spec.read_text(encoding="utf-8") == "an editor's new file\n"
    (held,) = slots(project.folder)
    assert held.record.path == SPEC
    assert (held.file / "note.txt").read_text(encoding="utf-8") == "a checkout's folder\n"
    assert intent_exists(project.folder) is True
