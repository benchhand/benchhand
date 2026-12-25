# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""``record.write_exploration`` killed at its pause points in a real process (bead bhn-bn3w.9.28, M6.10b) [C-17].

A child forks from the test, builds the server's chain, opens the project and makes one call with a pause point
armed (:mod:`benchhand_core.project.pause`); the test kills it there with ``SIGKILL``, which runs no cleanup. A
create killed after its install keeps its number for the retry of its ``op_id``, and a round's write plan killed
after its first path is finished by ``--resume`` or ``--abort``, as a decision's are."""

from __future__ import annotations

import hashlib
import json
import os
import shutil
import signal
import time
import tomllib
import traceback
from pathlib import Path
from typing import Any

import pygit2
import pytest
from benchhand_core.project.pause import PAUSE_AT, PAUSE_DIR, signal_file
from benchhand_core.project.plan import ABORT, RESUME, Replayed, replay, replay_directions
from benchhand_core.project.plan_records import read_intent
from benchhand_core.project.ulid import new_ulid
from git_support import plain_git

from .decision_support import Inputs, Project, codes, open_project, server
from .plan_support import copy, editor_save, intent_exists, site_at, slot_bytes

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


PNG = b"\x89PNG\r\n\x1a\n" + b"\x00" * 24


def test_an_abort_keeps_a_sketch_an_editor_copied_to_the_planned_name_with_the_plan_s_bytes(
    project: Project,
) -> None:
    """Killed at ``intent.created``, before any path is installed; an editor copies the same image to the sketch's
    planned name. The abort finds the plan's bytes there, but the plan never published that file, so it keeps the
    editor's file with its bytes and mode as a conflict, and adds no round; once the file is moved aside the abort
    finishes (PR #1243 review r1, P1)."""
    created = project.call(WRITE, {"op_id": new_ulid(), "action": "create", "title": "Harness anchor"})
    assert created["status"] == "ok", created
    (project.folder / "render.png").write_bytes(PNG)
    arguments = {
        "op_id": new_ulid(),
        "action": "add_round",
        "exploration": "EX-001",
        "round": {"title": "First", "concepts": CONCEPTS},
        "sketches": [{"concept": "knob", "from": "render.png"}],
    }
    _killed_at(project.folder, arguments, "intent.created")
    sketch = project.folder / FOLDER / "sketches" / "knob.png"
    sketch.parent.mkdir(exist_ok=True)
    sketch.write_bytes(PNG)
    sketch.chmod(0o600)

    abort = replay(site_at(project.folder), ABORT)

    assert isinstance(abort, Replayed) and not abort.finished, abort
    assert [(each.code, each.path) for each in abort.findings] == [
        ("write.conflict", f"{FOLDER}/sketches/knob.png")
    ]
    assert (sketch.read_bytes(), sketch.stat().st_mode & 0o777) == (PNG, 0o600)
    assert not (project.folder / ROUND_1).exists()
    moved = project.folder / "knob-aside.png"
    sketch.rename(moved)
    again = replay(site_at(project.folder), ABORT)
    assert isinstance(again, Replayed) and again.finished, again
    assert (moved.read_bytes(), not (project.folder / ROUND_1).exists()) == (PNG, True)
    assert not intent_exists(project.folder)


def test_an_abort_still_removes_a_sketch_the_plan_published(project: Project) -> None:
    """Killed after the sketch is installed: the file there is the one the plan published, so the abort removes
    it and adds no round."""
    created = project.call(WRITE, {"op_id": new_ulid(), "action": "create", "title": "Harness anchor"})
    assert created["status"] == "ok", created
    (project.folder / "render.png").write_bytes(PNG)
    sketch = f"{FOLDER}/sketches/knob.png"
    arguments = {
        "op_id": new_ulid(),
        "action": "add_round",
        "exploration": "EX-001",
        "round": {"title": "First", "concepts": CONCEPTS},
        "sketches": [{"concept": "knob", "from": "render.png"}],
    }
    _killed_at(project.folder, arguments, f"installed({sketch})")
    assert (project.folder / sketch).read_bytes() == PNG

    abort = replay(site_at(project.folder), ABORT)

    assert isinstance(abort, Replayed) and abort.finished, abort
    assert not (project.folder / sketch).exists()
    assert not (project.folder / ROUND_1).exists()
    assert list((project.folder / ".benchhand" / "tmp").glob("created-*")) == []


def test_an_update_killed_after_its_sketch_whose_round_an_editor_moved_is_never_recreated_on_resume(
    project: Project,
) -> None:
    """Killed after the update's sketch is installed; an editor moves round 1 away. The resume finds the round it
    rewrites gone, with no slot of the plan holding it, so it is a conflict: round 1 isn't recreated and the moved
    bytes stay as they were (PR #1243 review r1, P1)."""
    _round_1(project)
    (project.folder / "render.png").write_bytes(PNG)
    sha256 = hashlib.sha256((project.folder / ROUND_1).read_bytes()).hexdigest()
    arguments = {
        "op_id": new_ulid(),
        "action": "update_round",
        "exploration": "EX-001",
        "number": 1,
        "sha256": sha256,
        "round": {"title": "First, drawn", "concepts": CONCEPTS},
        "sketches": [{"concept": "knob", "from": "render.png"}],
    }
    _killed_at(project.folder, arguments, f"installed({FOLDER}/sketches/knob.png)")
    moved = project.folder / "round-01.moved"
    held = (project.folder / ROUND_1).read_bytes()
    (project.folder / ROUND_1).rename(moved)

    resumed = replay(site_at(project.folder), RESUME)

    assert isinstance(resumed, Replayed) and not resumed.finished, resumed
    assert [(each.code, each.path) for each in resumed.findings] == [("write.conflict", ROUND_1)]
    assert not (project.folder / ROUND_1).exists()
    assert moved.read_bytes() == held


# --- the hardening of bead bhn-5trm5 (PR #1243 delta review) ---------------------------------------------------

_CLOSED = [{"id": "knob", "label": "Knob rocker", "status": "dropped", "reason": "Too big"}]


def _sketched_update(project: Project, concepts: list[dict[str, Any]]) -> dict[str, Any]:
    """Round 1 of ``concepts`` written, and the arguments of an update of it that imports a sketch of ``knob``."""
    created = project.call(WRITE, {"op_id": new_ulid(), "action": "create", "title": "Harness anchor"})
    assert created["status"] == "ok", created
    first = {"title": "First", "concepts": concepts}
    added = project.call(
        WRITE, {"op_id": new_ulid(), "action": "add_round", "exploration": "EX-001", "round": first}
    )
    assert added["status"] == "ok", added
    (project.folder / "render.png").write_bytes(PNG)
    return {
        "op_id": new_ulid(),
        "action": "update_round",
        "exploration": "EX-001",
        "number": 1,
        "sha256": hashlib.sha256((project.folder / ROUND_1).read_bytes()).hexdigest(),
        "round": {"title": "First, drawn", "concepts": concepts},
        "sketches": [{"concept": "knob", "from": "render.png"}],
    }


def _planned_bytes(folder: Path, path: str) -> bytes:
    """The bytes the interrupted plan installs at ``path``, read from its intent."""
    site = site_at(folder)
    found = read_intent(site)
    assert isinstance(found, tuple), found
    target = next(entry.target for entry in found[1].plan if entry.path == path)
    return site.store.repo[target].peel(pygit2.Blob).data


def _identity(path: Path) -> tuple[int, int, int]:
    info = path.stat()
    return info.st_ino, info.st_dev, info.st_mode


def test_an_abort_keeps_a_round_an_editor_saved_with_the_plan_s_target_bytes(project: Project) -> None:
    """Killed at ``intent.created``, before any install; an editor saves the update's exact planned bytes over
    round 1. The plan never published that file, so the abort keeps it, inode and mode, as ``write.conflict``,
    and moves nothing into a slot."""
    arguments = _sketched_update(project, CONCEPTS)
    _killed_at(project.folder, arguments, "intent.created")
    planned = _planned_bytes(project.folder, ROUND_1)
    editor_save(project.folder / ROUND_1, planned)
    (project.folder / ROUND_1).chmod(0o600)
    before = _identity(project.folder / ROUND_1)

    abort = replay(site_at(project.folder), ABORT)

    assert isinstance(abort, Replayed) and not abort.finished, abort
    assert [(each.code, each.path) for each in abort.findings] == [("write.conflict", ROUND_1)]
    assert ((project.folder / ROUND_1).read_bytes(), _identity(project.folder / ROUND_1)) == (planned, before)
    assert slot_bytes(project.folder) == []


def test_an_abort_keeps_a_sketch_an_editor_replaced_with_the_same_bytes_as_it_classified_it(
    project: Project, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Killed after the sketch is installed; as the abort classifies the sketch, an editor replaces it with a new
    file of the same bytes. The abort checks the file it displaced against the one the plan published, so it puts
    the editor's file back, as ``write.conflict``, and adds no round."""
    from benchhand_core.project import plan as plans

    created = project.call(WRITE, {"op_id": new_ulid(), "action": "create", "title": "Harness anchor"})
    assert created["status"] == "ok", created
    (project.folder / "render.png").write_bytes(PNG)
    sketch = f"{FOLDER}/sketches/knob.png"
    arguments = {
        "op_id": new_ulid(),
        "action": "add_round",
        "exploration": "EX-001",
        "round": {"title": "First", "concepts": CONCEPTS},
        "sketches": [{"concept": "knob", "from": "render.png"}],
    }
    _killed_at(project.folder, arguments, f"installed({sketch})")
    replaced: list[tuple[int, int, int]] = []
    real = plans.pause

    def editor_at(point: str) -> None:
        if point == f"classified({sketch})" and not replaced:
            editor_save(project.folder / sketch, PNG)
            replaced.append(_identity(project.folder / sketch))
        real(point)

    monkeypatch.setattr(plans, "pause", editor_at)

    abort = replay(site_at(project.folder), ABORT)

    assert isinstance(abort, Replayed) and not abort.finished, abort
    assert [(each.code, each.path) for each in abort.findings] == [("write.conflict", sketch)]
    assert ((project.folder / sketch).read_bytes(), [_identity(project.folder / sketch)]) == (PNG, replaced)
    assert not (project.folder / ROUND_1).exists()


_ROUND_2_BY_HAND = """round = 2
title = "An editor's round"
date = "2026-12-24"

[[concepts]]
id = "knob"
label = "Knob rocker"
status = "open"
"""


def test_a_resume_after_an_editor_added_a_round_past_the_one_the_update_replaces_is_round_closed(
    project: Project,
) -> None:
    """Round 1 leaves no concept open. Killed after the update's sketch is installed, an editor adds a valid round
    2 by hand, so round 1 is history: the resume refuses before it moves anything, and both rounds keep their
    bytes."""
    arguments = _sketched_update(project, _CLOSED)
    _killed_at(project.folder, arguments, f"installed({FOLDER}/sketches/knob.png)")
    (project.folder / ROUND_2).write_text(_ROUND_2_BY_HAND, encoding="utf-8")
    before = {path: (project.folder / path).read_bytes() for path in (ROUND_1, ROUND_2)}

    resumed = replay(site_at(project.folder), RESUME)

    assert isinstance(resumed, Replayed) and not resumed.finished, resumed
    assert [(each.code, each.path) for each in resumed.findings] == [("exploration.round_closed", ROUND_1)]
    assert {path: (project.folder / path).read_bytes() for path in before} == before
    assert intent_exists(project.folder)


def test_a_resume_of_a_round_already_in_place_finishes_though_an_editor_added_the_next_round(
    project: Project,
) -> None:
    """The add of a closed round 1 is killed once round 1 is installed, before any result is stored; an editor adds
    a valid round 2 by hand. The resume writes nothing, as round 1 is already in place, so it finishes and leaves
    both rounds byte for byte, instead of refusing and leading to an abort that leaves round 2 with no round 1
    (bead bhn-5trm5, review r1 P1)."""
    created = project.call(WRITE, {"op_id": new_ulid(), "action": "create", "title": "Harness anchor"})
    assert created["status"] == "ok", created
    arguments = {
        "op_id": new_ulid(),
        "action": "add_round",
        "exploration": "EX-001",
        "round": {"title": "First", "concepts": _CLOSED},
    }
    _killed_at(project.folder, arguments, f"installed({ROUND_1})")
    (project.folder / ROUND_2).write_text(_ROUND_2_BY_HAND, encoding="utf-8")
    before = {path: (project.folder / path).read_bytes() for path in (ROUND_1, ROUND_2)}

    directions = replay_directions(site_at(project.folder))
    resumed = replay(site_at(project.folder), RESUME)

    assert directions is not None and RESUME in directions.possible, directions
    assert isinstance(resumed, Replayed) and resumed.finished, resumed
    assert resumed.findings == ()
    assert {path: (project.folder / path).read_bytes() for path in before} == before
    assert not intent_exists(project.folder)


def test_an_abort_that_meets_an_editor_s_save_of_the_fated_round_changes_neither_round(
    project: Project,
) -> None:
    """Round 2 merges round 1's ``source`` into its ``target``; the add is killed once its fates are written into
    round 1, and an editor saves round 1 again with the same bytes, a new file. The abort can't undo those fates,
    so it is ``write.conflict`` before it changes any path: round 2 stays, and the merge still finds its target
    (bead bhn-5trm5, review r1 P1)."""
    created = project.call(WRITE, {"op_id": new_ulid(), "action": "create", "title": "Harness anchor"})
    assert created["status"] == "ok", created
    first = {"title": "One", "concepts": [{"id": "source", "label": "Source", "status": "open"}]}
    added = project.call(
        WRITE, {"op_id": new_ulid(), "action": "add_round", "exploration": "EX-001", "round": first}
    )
    assert added["status"] == "ok", added
    arguments = {
        "op_id": new_ulid(),
        "action": "add_round",
        "exploration": "EX-001",
        "round": {"title": "Two", "concepts": [{"id": "target", "label": "Target", "status": "open"}]},
        "fates": [{"id": "source", "status": "merged", "into": "target", "reason": "One part"}],
    }
    _killed_at(project.folder, arguments, f"installed({ROUND_1})")
    editor_save(project.folder / ROUND_1, (project.folder / ROUND_1).read_bytes())
    before = {path: (project.folder / path).read_bytes() for path in (ROUND_1, ROUND_2)}
    identity = _identity(project.folder / ROUND_1)

    abort = replay(site_at(project.folder), ABORT)

    assert isinstance(abort, Replayed) and not abort.finished, abort
    assert [(each.code, each.path) for each in abort.findings] == [("write.conflict", ROUND_1)]
    assert {path: (project.folder / path).read_bytes() for path in before} == before
    assert _identity(project.folder / ROUND_1) == identity
    fate = tomllib.loads(before[ROUND_1].decode())["concepts"][0]
    targets = [concept["id"] for concept in tomllib.loads(before[ROUND_2].decode())["concepts"]]
    assert (fate["status"], fate["into"], targets) == ("merged", "target", ["target"])
    assert [path for path, _ in slot_bytes(project.folder)] == [ROUND_1]  # only the resume's own displacement
