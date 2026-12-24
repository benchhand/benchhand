# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""``record.write_exploration`` killed at its pause points in a real process (bead bhn-bn3w.9.28, M6.10b) [C-17].

A child forks from the test, builds the server's chain, opens the project and makes one call with a pause point
armed (:mod:`benchhand_core.project.pause`); the test kills it there with ``SIGKILL``, which runs no cleanup. A
create killed after its install keeps its number for the retry of its ``op_id``, and a round's write plan killed
after its first path is finished by ``--resume`` or ``--abort``, as a decision's are."""

from __future__ import annotations

import json
import os
import shutil
import signal
import time
import tomllib
import traceback
from pathlib import Path
from typing import Any

import pytest
from benchhand_core.project.pause import PAUSE_AT, PAUSE_DIR, signal_file
from benchhand_core.project.plan import ABORT, RESUME, Replayed, replay
from benchhand_core.project.ulid import new_ulid
from git_support import plain_git

from .decision_support import Inputs, Project, codes, open_project, server
from .plan_support import copy, intent_exists, site_at

pytestmark = pytest.mark.usefixtures(plain_git.__name__)

_WAIT_SECONDS = 20.0
WRITE = "record.write_exploration"
FOLDER = "explorations/EX-001-harness-anchor"
ROUND_1 = f"{FOLDER}/round-01.toml"
ROUND_2 = f"{FOLDER}/round-02.toml"
CONCEPTS = [
    {"id": "knob", "label": "Knob rocker", "status": "open"},
    {"id": "pawl", "label": "Pawl anchor", "status": "open"},
]
FATES = [{"id": "knob", "status": "carried"}, {"id": "pawl", "status": "dropped", "reason": "Frost"}]


@pytest.fixture(scope="module")
def run() -> tuple[Inputs, Any]:
    return server()


@pytest.fixture
def project(run: tuple[Inputs, Any], tmp_path: Path) -> Project:
    inputs, chain = run
    return open_project(inputs, chain, tmp_path)


def _killed_at(folder: Path, arguments: dict[str, Any], point: str) -> None:
    """Make one ``record.write_exploration`` call in a forked child with ``point`` armed, and kill it there."""
    pauses = folder.parent / f"pauses-{new_ulid()}"
    pauses.mkdir()
    outcome = pauses / "outcome.json"
    pid = os.fork()
    if pid == 0:  # the child: run, write the reply, and leave without any of pytest's cleanup
        status = 0
        try:
            os.environ[PAUSE_DIR], os.environ[PAUSE_AT] = str(pauses), point
            inputs, chain = server()
            child = Project(chain, inputs.session, folder)
            assert child.call("project.open", {"folder": str(folder)})["status"] == "ok"
            outcome.write_text(json.dumps(child.call(WRITE, arguments)))
        except BaseException:
            outcome.write_text(json.dumps({"error": traceback.format_exc()}))
            status = 1
        finally:
            os._exit(status)
    ready = signal_file(pauses, point, "ready")
    deadline = time.monotonic() + _WAIT_SECONDS
    while not ready.exists():
        done, _ = os.waitpid(pid, os.WNOHANG)
        assert not done, f"the child left before {point}: {outcome.read_text()}"
        assert time.monotonic() < deadline, f"the child never reached {point}"
        time.sleep(0.002)
    os.kill(pid, signal.SIGKILL)
    os.waitpid(pid, 0)
    shutil.rmtree(pauses)


def _reopened(project: Project) -> dict[str, Any]:
    """The project opened again through the chain, as a new session after the kill opens it."""
    opened = project.call("project.open", {"folder": str(project.folder)})
    assert opened["status"] == "ok", opened
    return opened


def test_a_create_killed_after_its_install_keeps_its_number_for_the_retry(project: Project) -> None:
    op_id = new_ulid()
    arguments = {"op_id": op_id, "action": "create", "title": "Harness anchor"}
    _killed_at(project.folder, arguments, "exploration.installed")
    _reopened(project)

    again = project.call(WRITE, arguments)
    second = project.call(WRITE, {"op_id": new_ulid(), "action": "create", "title": "Cable exit"})

    assert again["status"] == "ok", again
    assert (again["payload"]["exploration"], again["payload"]["path"]) == (
        "EX-001",
        f"{FOLDER}/exploration.toml",
    )
    assert second["status"] == "ok", second
    assert second["payload"]["exploration"] == "EX-002"


def _round_1(project: Project) -> None:
    created = project.call(WRITE, {"op_id": new_ulid(), "action": "create", "title": "Harness anchor"})
    assert created["status"] == "ok", created
    first = {"title": "First", "concepts": CONCEPTS}
    added = project.call(
        WRITE, {"op_id": new_ulid(), "action": "add_round", "exploration": "EX-001", "round": first}
    )
    assert added["status"] == "ok", added


def _statuses(folder: Path) -> list[str]:
    round_1 = tomllib.loads((folder / ROUND_1).read_text(encoding="utf-8"))
    return [concept["status"] for concept in round_1["concepts"]]


def test_a_round_plan_killed_after_its_first_path_is_finished_by_resume_or_abort(project: Project) -> None:
    """The plan writes round 2, then round 1's fates. Killed between them, a retry is refused while the plan is
    interrupted; ``--resume`` ends with both files written and the retry returns round 2, ``--abort`` with
    neither."""
    _round_1(project)
    op_id = new_ulid()
    arguments = {
        "op_id": op_id,
        "action": "add_round",
        "exploration": "EX-001",
        "round": {"title": "Second", "concepts": CONCEPTS[:1]},
        "fates": FATES,
    }
    _killed_at(project.folder, arguments, f"installed({ROUND_2})")
    aborted = copy(project.folder, "abort")
    _reopened(project)

    blocked = project.call(WRITE, arguments)
    resumed = replay(site_at(project.folder), RESUME)
    again = project.call(WRITE, arguments)
    abort = replay(site_at(aborted), ABORT)

    assert codes(blocked) == ["write.interrupted"]
    assert isinstance(resumed, Replayed) and resumed.finished and resumed.exploration is not None
    assert (resumed.exploration.round, _statuses(project.folder)) == (2, ["carried", "dropped"])
    assert again["status"] == "ok", again
    assert again["payload"] == resumed.exploration.model_dump(mode="json", exclude_none=True)
    assert isinstance(abort, Replayed) and abort.finished and abort.exploration is None
    assert (not (aborted / ROUND_2).exists(), _statuses(aborted)) == (True, ["open", "open"])
    assert not intent_exists(project.folder) and not intent_exists(aborted)
