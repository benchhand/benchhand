# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""``record.write_exploration`` killed at its pause points in a real process (bead bhn-bn3w.9.28, M6.10b) [C-17].

A child forks from the test, builds the server's chain, opens the project and makes one call with a pause point
armed (:mod:`benchhand_core.project.pause`); the test kills it there with ``SIGKILL``, which runs no cleanup. A
create killed after its install keeps its number for the retry of its ``op_id``, and a round's write plan killed
after its first path is finished by ``--resume`` or ``--abort``, as a decision's are."""

from __future__ import annotations

import errno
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
from benchhand_contracts.models.store.intent_schema import IntentFormat
from benchhand_core.middleware.digest import canonical_json
from benchhand_core.project import plan_created
from benchhand_core.project.pause import PAUSE_AT, PAUSE_DIR, signal_file
from benchhand_core.project.plan import ABORT, RESUME, Replayed, replay, replay_directions
from benchhand_core.project.plan_records import INTENT_FILE, read_intent
from benchhand_core.project.slots import TMP_DIR
from benchhand_core.project.ulid import new_ulid
from git_support import plain_git

from .decision_support import Inputs, Project, codes, open_project, server
from .plan_support import Child, copy, editor_save, intent_exists, site_at, slot_bytes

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


# --- recovery as main has it, kept by bead bhn-5trm5 (PR #1264 delta review) -----------------------------------

ROUND_3 = f"{FOLDER}/round-03.toml"
_ROUND_3_BY_HAND = """round = 3
title = "An editor's round"
date = "2026-12-24"

[[concepts]]
id = "lever"
label = "Lever"
status = "open"
"""


def _fated_add(project: Project, target: dict[str, Any]) -> dict[str, Any]:
    """Round 1 with an open ``source`` written, and the arguments of the add of round 2 that holds ``target`` and
    merges round 1's ``source`` into it: its plan installs round 2, then round 1's fates."""
    created = project.call(WRITE, {"op_id": new_ulid(), "action": "create", "title": "Harness anchor"})
    assert created["status"] == "ok", created
    first = {"title": "One", "concepts": [{"id": "source", "label": "Source", "status": "open"}]}
    added = project.call(
        WRITE, {"op_id": new_ulid(), "action": "add_round", "exploration": "EX-001", "round": first}
    )
    assert added["status"] == "ok", added
    return {
        "op_id": new_ulid(),
        "action": "add_round",
        "exploration": "EX-001",
        "round": {"title": "Two", "concepts": [target]},
        "fates": [{"id": "source", "status": "merged", "into": "target", "reason": "One part"}],
    }


def test_an_add_killed_before_its_fates_resumes_though_an_editor_added_the_next_round(
    project: Project,
) -> None:
    """Killed once round 2 is installed and before round 1's fates, an editor adds round 3 by hand. The resume is
    offered and writes only round 1's fates, so the merge finds its target and rounds 2 and 3 keep their bytes:
    no abort is needed, which would take round 2 away and leave round 3 after a gap (PR #1264 delta review, P1)."""
    target = {"id": "target", "label": "Target", "status": "dropped", "reason": "Too big"}
    _killed_at(project.folder, _fated_add(project, target), f"installed({ROUND_2})")
    (project.folder / ROUND_3).write_text(_ROUND_3_BY_HAND, encoding="utf-8")
    before = {path: (project.folder / path).read_bytes() for path in (ROUND_2, ROUND_3)}

    directions = replay_directions(site_at(project.folder))
    resumed = replay(site_at(project.folder), RESUME)

    assert directions is not None and RESUME in directions.possible, directions
    assert isinstance(resumed, Replayed) and resumed.finished, resumed
    assert resumed.findings == ()
    fate = tomllib.loads((project.folder / ROUND_1).read_text(encoding="utf-8"))["concepts"][0]
    assert (fate["status"], fate["into"]) == ("merged", "target")
    assert {path: (project.folder / path).read_bytes() for path in before} == before
    assert not intent_exists(project.folder)


def _as_main_wrote_it(folder: Path, rewritten: list[str]) -> None:
    """The interrupted intent as a benchhand before bead bhn-hn71l leaves it: ``benchhand.intent/1``, and no
    witness of the paths it ``rewritten``, since only a created path had one."""
    site = site_at(folder)
    repo = site.store.repo
    name = site.state.ref("intent")
    commit = repo[repo.references[name].target].peel(pygit2.Commit)
    found = read_intent(site)
    assert isinstance(found, tuple), found
    legacy = found[1].model_copy(update={"format": IntentFormat.benchhand_intent_1})
    builder = repo.TreeBuilder(commit.tree)
    data = canonical_json(legacy.model_dump(mode="json", by_alias=True))
    builder.insert(INTENT_FILE, repo.create_blob(data), pygit2.enums.FileMode.BLOB)
    again = repo.create_commit(
        None, commit.author, commit.committer, commit.message, builder.write(), commit.parent_ids
    )
    repo.references[name].set_target(again)
    for path in rewritten:
        for each in (folder / TMP_DIR).glob(f"created-*/{path}"):
            each.unlink()


def test_an_abort_of_an_intent_main_wrote_with_no_witness_of_its_rewritten_round_runs_the_add_back(
    project: Project,
) -> None:
    """Killed once both rounds are installed, the intent as main leaves it: ``benchhand.intent/1``, with no witness
    of the rewritten round 1. The abort is offered, puts round 1's bytes back, removes round 2 and clears the
    intent, as on main (PR #1264 delta review, P2)."""
    arguments = _fated_add(project, {"id": "target", "label": "Target", "status": "open"})
    held = (project.folder / ROUND_1).read_bytes()
    _killed_at(project.folder, arguments, f"installed({ROUND_1})")
    _as_main_wrote_it(project.folder, [ROUND_1])

    directions = replay_directions(site_at(project.folder))
    aborted = replay(site_at(project.folder), ABORT)

    assert directions is not None and ABORT in directions.possible, directions
    assert isinstance(aborted, Replayed) and aborted.finished, aborted
    assert aborted.findings == ()
    assert (project.folder / ROUND_1).read_bytes() == held
    assert not (project.folder / ROUND_2).exists()
    assert not intent_exists(project.folder)


# --- benchhand.intent/2: the witnesses of every install and the round-history guard (bead bhn-hn71l) -------------

_CLOSED = [{"id": "knob", "label": "Knob rocker", "status": "dropped", "reason": "Too big"}]
_SKETCH = f"{FOLDER}/sketches/knob.png"
_ROUND_2_BY_HAND = """round = 2
title = "An editor's round"
date = "2026-12-24"

[[concepts]]
id = "knob"
label = "Knob rocker"
status = "open"
"""


def _sketched_update(project: Project, concepts: list[dict[str, Any]]) -> dict[str, Any]:
    """Round 1 of ``concepts`` written, and the arguments of an update of it that imports a sketch of ``knob``: its
    plan installs the sketch, then round 1."""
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


def _intent_format(folder: Path) -> str:
    found = read_intent(site_at(folder))
    assert isinstance(found, tuple), found
    return found[1].format.value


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
    round 1. The plan never published that file, so no abort is offered, and the abort keeps the file, inode and
    mode, as ``write.conflict``, and moves nothing into a slot."""
    _killed_at(project.folder, _sketched_update(project, CONCEPTS), "intent.created")
    planned = _planned_bytes(project.folder, ROUND_1)
    editor_save(project.folder / ROUND_1, planned)
    (project.folder / ROUND_1).chmod(0o600)
    before = _identity(project.folder / ROUND_1)

    directions = replay_directions(site_at(project.folder))
    abort = replay(site_at(project.folder), ABORT)

    assert directions is not None and directions.possible == (RESUME,), directions
    assert isinstance(abort, Replayed) and not abort.finished, abort
    assert [(each.code, each.path) for each in abort.findings] == [("write.conflict", ROUND_1)]
    assert ((project.folder / ROUND_1).read_bytes(), _identity(project.folder / ROUND_1)) == (planned, before)
    assert slot_bytes(project.folder) == []
    assert _intent_format(project.folder) == "benchhand.intent/2"


def test_the_guide_names_the_abort_s_refusal_not_a_stored_resume_when_an_editor_saved_the_plan_s_bytes(
    project: Project,
) -> None:
    """As above, no abort is offered and no result is stored: the guide gives resume with the abort's refusal, and
    never says the plan stored its resume (PR #1268 review r1, P2)."""
    _killed_at(project.folder, _sketched_update(project, CONCEPTS), "intent.created")
    editor_save(project.folder / ROUND_1, _planned_bytes(project.folder, ROUND_1))
    _reopened(project)

    guided = project.call("flow.guide", {})

    actions = guided["next_actions"]
    assert [(a["tool"], a["arguments"], a["needs_user"]) for a in actions] == [
        ("write.replay", {"direction": "resume"}, False)
    ]
    assert [(each["code"], each.get("path")) for each in guided["findings"]] == [("write.conflict", ROUND_1)]
    assert "stored its resume" not in actions[0]["reason"], actions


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
    arguments = {
        "op_id": new_ulid(),
        "action": "add_round",
        "exploration": "EX-001",
        "round": {"title": "First", "concepts": CONCEPTS},
        "sketches": [{"concept": "knob", "from": "render.png"}],
    }
    _killed_at(project.folder, arguments, f"installed({_SKETCH})")
    replaced: list[tuple[int, int, int]] = []
    real = plans.pause

    def editor_at(point: str) -> None:
        if point == f"classified({_SKETCH})" and not replaced:
            editor_save(project.folder / _SKETCH, PNG)
            replaced.append(_identity(project.folder / _SKETCH))
        real(point)

    monkeypatch.setattr(plans, "pause", editor_at)

    abort = replay(site_at(project.folder), ABORT)

    assert isinstance(abort, Replayed) and not abort.finished, abort
    assert [(each.code, each.path) for each in abort.findings] == [("write.conflict", _SKETCH)]
    assert ((project.folder / _SKETCH).read_bytes(), [_identity(project.folder / _SKETCH)]) == (PNG, replaced)
    assert not (project.folder / ROUND_1).exists()


def test_an_abort_that_meets_an_editor_s_save_of_the_fated_round_changes_neither_round(
    project: Project,
) -> None:
    """Round 2 merges round 1's ``source`` into its ``target``; the add is killed once its fates are written into
    round 1, and an editor saves round 1 again with the same bytes, a new file. The abort can't undo those fates,
    so it is not offered, and it is ``write.conflict`` before it changes any path: round 2 stays, and the merge
    still finds its target (PR #1264 review r1, P3)."""
    arguments = _fated_add(project, {"id": "target", "label": "Target", "status": "open"})
    _killed_at(project.folder, arguments, f"installed({ROUND_1})")
    editor_save(project.folder / ROUND_1, (project.folder / ROUND_1).read_bytes())
    before = {path: (project.folder / path).read_bytes() for path in (ROUND_1, ROUND_2)}
    identity = _identity(project.folder / ROUND_1)

    directions = replay_directions(site_at(project.folder))
    abort = replay(site_at(project.folder), ABORT)

    assert directions is not None and directions.possible == (RESUME,), directions
    assert isinstance(abort, Replayed) and not abort.finished, abort
    assert [(each.code, each.path) for each in abort.findings] == [("write.conflict", ROUND_1)]
    assert {path: (project.folder / path).read_bytes() for path in before} == before
    assert _identity(project.folder / ROUND_1) == identity
    fate = tomllib.loads(before[ROUND_1].decode())["concepts"][0]
    targets = [concept["id"] for concept in tomllib.loads(before[ROUND_2].decode())["concepts"]]
    assert (fate["status"], fate["into"], targets) == ("merged", "target", ["target"])
    assert [path for path, _ in slot_bytes(project.folder)] == [ROUND_1]  # only the resume's own displacement


def test_a_resume_after_an_editor_added_a_round_past_the_one_the_update_replaces_is_round_closed(
    project: Project,
) -> None:
    """Round 1 leaves no concept open. Killed after the update's sketch is installed, before round 1, an editor
    adds a valid round 2 by hand, so round 1 is history: no resume is offered, the resume refuses before it moves
    anything, and both rounds keep their bytes."""
    _killed_at(project.folder, _sketched_update(project, _CLOSED), f"installed({_SKETCH})")
    (project.folder / ROUND_2).write_text(_ROUND_2_BY_HAND, encoding="utf-8")
    before = {path: (project.folder / path).read_bytes() for path in (ROUND_1, ROUND_2)}

    directions = replay_directions(site_at(project.folder))
    resumed = replay(site_at(project.folder), RESUME)

    assert directions is not None and directions.possible == (ABORT,), directions
    assert isinstance(resumed, Replayed) and not resumed.finished, resumed
    assert [(each.code, each.path) for each in resumed.findings] == [("exploration.round_closed", ROUND_1)]
    assert {path: (project.folder / path).read_bytes() for path in before} == before
    assert intent_exists(project.folder)


def test_the_abort_a_round_closed_resume_names_keeps_the_editor_s_round_and_its_predecessor(
    project: Project,
) -> None:
    """The refused resume above names ``--abort``: it takes only the plan's sketch away, so round 1, which the
    editor's round 2 follows, keeps its bytes, and the history has no gap."""
    _killed_at(project.folder, _sketched_update(project, _CLOSED), f"installed({_SKETCH})")
    (project.folder / ROUND_2).write_text(_ROUND_2_BY_HAND, encoding="utf-8")
    before = {path: (project.folder / path).read_bytes() for path in (ROUND_1, ROUND_2)}

    aborted = replay(site_at(project.folder), ABORT)

    assert isinstance(aborted, Replayed) and aborted.finished, aborted
    assert {path: (project.folder / path).read_bytes() for path in before} == before
    assert not (project.folder / _SKETCH).exists()
    assert not intent_exists(project.folder)


def test_a_resume_of_a_round_already_in_place_finishes_though_an_editor_added_the_next_round(
    project: Project,
) -> None:
    """The add of a closed round 1 is killed once round 1 is installed, before any result is stored; an editor adds
    a valid round 2 by hand. The resume writes nothing, as round 1 is already in place, so it finishes and leaves
    both rounds byte for byte, instead of refusing and leading to an abort that leaves round 2 with no round 1
    (PR #1264 review r1, P2)."""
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
    aborted = replay(site_at(project.folder), ABORT)
    kept = {path: (project.folder / path).read_bytes() for path in before}
    resumed = replay(site_at(project.folder), RESUME)

    # The abort would remove round 1, which the editor's round 2 follows: it is never offered, and refuses with
    # both rounds as they were (PR #1268 review r1, P1).
    assert directions is not None and directions.possible == (RESUME,), directions
    assert isinstance(aborted, Replayed) and not aborted.finished, aborted
    assert [(each.code, each.path) for each in aborted.findings] == [("exploration.round_closed", ROUND_1)]
    assert kept == before
    assert isinstance(resumed, Replayed) and resumed.finished, resumed
    assert resumed.findings == ()
    assert {path: (project.folder / path).read_bytes() for path in before} == before
    assert not intent_exists(project.folder)


_ROUND_2_NAMES_THE_SKETCH = _ROUND_2_BY_HAND + 'sketch = "sketches/knob.png"\n'


def test_a_resume_after_an_editor_added_a_round_that_names_the_update_s_sketch_keeps_the_sketch(
    project: Project,
) -> None:
    """As in the round-closed resume above, but the editor's round 2 names ``sketches/knob.png``, which the
    interrupted update already installed. The abort would remove that sketch, so it is refused and not offered;
    the resume is, as on main, and finishes with the sketch and round 2 kept (PR #1268 review r1, P1)."""
    _killed_at(project.folder, _sketched_update(project, _CLOSED), f"installed({_SKETCH})")
    (project.folder / ROUND_2).write_text(_ROUND_2_NAMES_THE_SKETCH, encoding="utf-8")
    sketch = (project.folder / _SKETCH).read_bytes()

    directions = replay_directions(site_at(project.folder))
    aborted = replay(site_at(project.folder), ABORT)
    kept = (project.folder / _SKETCH).read_bytes()
    resumed = replay(site_at(project.folder), RESUME)

    assert directions is not None and directions.possible == (RESUME,), directions
    assert isinstance(aborted, Replayed) and not aborted.finished, aborted
    assert [(each.code, each.path) for each in aborted.findings] == [("write.conflict", _SKETCH)]
    assert kept == sketch
    assert isinstance(resumed, Replayed) and resumed.finished, resumed
    assert resumed.findings == ()
    assert (project.folder / _SKETCH).read_bytes() == sketch
    assert (project.folder / ROUND_2).read_text(encoding="utf-8") == _ROUND_2_NAMES_THE_SKETCH
    assert not intent_exists(project.folder)


def test_a_resume_of_an_intent_main_wrote_ignores_a_round_an_editor_added_as_main_does(
    project: Project,
) -> None:
    """The update killed after its sketch, as above, but its intent as main leaves it, ``benchhand.intent/1``: the
    round-history guard is ``/2``'s, so the resume finishes as on main, and the editor's round 2 keeps its bytes."""
    _killed_at(project.folder, _sketched_update(project, _CLOSED), f"installed({_SKETCH})")
    _as_main_wrote_it(project.folder, [ROUND_1])
    (project.folder / ROUND_2).write_text(_ROUND_2_BY_HAND, encoding="utf-8")

    resumed = replay(site_at(project.folder), RESUME)

    assert isinstance(resumed, Replayed) and resumed.finished, resumed
    assert resumed.findings == ()
    title = tomllib.loads((project.folder / ROUND_1).read_text(encoding="utf-8"))["title"]
    assert title == "First, drawn"
    assert (project.folder / ROUND_2).read_text(encoding="utf-8") == _ROUND_2_BY_HAND


# --- PR #1268 review r1 -------------------------------------------------------------------------------------------


def test_an_abort_of_a_sketch_repair_whose_round_keeps_its_bytes_removes_only_the_sketch(
    project: Project,
) -> None:
    """The update ran, then its ``knob.png`` was removed; the same update again, with a fresh ``op_id``, gives round
    1 its own bytes back and imports the sketch anew. Killed once the sketch is installed, the abort removes only
    that sketch: round 1 is already at the abort's goal, so it needs no witness, keeps its file and the intent
    clears (PR #1268 review r1, P1)."""
    arguments = _sketched_update(project, CONCEPTS)
    done = project.call(WRITE, arguments)
    assert done["status"] == "ok", done
    (project.folder / _SKETCH).unlink()
    held = (project.folder / ROUND_1).read_bytes()
    again = {**arguments, "op_id": new_ulid(), "sha256": hashlib.sha256(held).hexdigest()}
    _killed_at(project.folder, again, f"installed({_SKETCH})")
    before = _identity(project.folder / ROUND_1)

    assert _planned_bytes(project.folder, ROUND_1) == held
    aborted = replay(site_at(project.folder), ABORT)

    assert isinstance(aborted, Replayed) and aborted.finished, aborted
    assert aborted.findings == ()
    assert not (project.folder / _SKETCH).exists()
    assert ((project.folder / ROUND_1).read_bytes(), _identity(project.folder / ROUND_1)) == (held, before)
    assert not intent_exists(project.folder)


def _sketched_add(project: Project) -> dict[str, Any]:
    created = project.call(WRITE, {"op_id": new_ulid(), "action": "create", "title": "Harness anchor"})
    assert created["status"] == "ok", created
    (project.folder / "render.png").write_bytes(PNG)
    return {
        "op_id": new_ulid(),
        "action": "add_round",
        "exploration": "EX-001",
        "round": {"title": "First", "concepts": CONCEPTS},
        "sketches": [{"concept": "knob", "from": "render.png"}],
    }


def test_an_abort_killed_once_it_displaced_an_editor_s_same_byte_sketch_puts_it_back_on_the_next_abort(
    project: Project,
) -> None:
    """The add is killed once its sketch is installed. As an abort classifies the sketch, an editor replaces it with
    a new file of the same bytes; the abort moves that file into its slot and is killed before it checks it. The
    next abort settles the slot: its file is not the one the plan published, so it goes back to the sketch's path,
    the editor's inode, as ``write.conflict``, and the intent stays (PR #1268 review r1, P1)."""
    _killed_at(project.folder, _sketched_add(project), f"installed({_SKETCH})")
    classified, displaced = f"classified({_SKETCH})", f"displaced({_SKETCH})"
    child = Child(project.folder, lambda site: replay(site, ABORT), [classified, displaced])
    child.wait_for(classified)
    editor_save(project.folder / _SKETCH, PNG)
    editor = _identity(project.folder / _SKETCH)
    child.release(classified)
    child.wait_for(displaced)
    child.kill()
    assert not (project.folder / _SKETCH).exists()

    again = replay(site_at(project.folder), ABORT)

    assert isinstance(again, Replayed) and not again.finished, again
    assert [(each.code, each.path) for each in again.findings] == [("write.conflict", _SKETCH)]
    assert ((project.folder / _SKETCH).read_bytes(), _identity(project.folder / _SKETCH)) == (PNG, editor)
    assert slot_bytes(project.folder) == []
    assert not (project.folder / ROUND_1).exists()
    assert intent_exists(project.folder)


def test_an_abort_that_meets_an_editor_s_save_of_the_fated_round_as_it_classifies_it_keeps_the_merge_target(
    project: Project, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Round 2 merges round 1's ``source`` into its ``target``; the add is killed once its fates are written. As the
    abort classifies round 1, an editor saves it with the same bytes, a new file. The abort puts it back as
    ``write.conflict`` before it removes round 2, so the merge still finds its target (PR #1268 review r1, P1)."""
    from benchhand_core.project import plan as plans

    arguments = _fated_add(project, {"id": "target", "label": "Target", "status": "open"})
    _killed_at(project.folder, arguments, f"installed({ROUND_1})")
    before = {path: (project.folder / path).read_bytes() for path in (ROUND_1, ROUND_2)}
    saved: list[tuple[int, int, int]] = []
    real = plans.pause

    def editor_at(point: str) -> None:
        if point == f"classified({ROUND_1})" and not saved:
            editor_save(project.folder / ROUND_1, before[ROUND_1])
            saved.append(_identity(project.folder / ROUND_1))
        real(point)

    monkeypatch.setattr(plans, "pause", editor_at)

    abort = replay(site_at(project.folder), ABORT)

    assert isinstance(abort, Replayed) and not abort.finished, abort
    assert [(each.code, each.path) for each in abort.findings] == [("write.conflict", ROUND_1)]
    assert [_identity(project.folder / ROUND_1)] == saved
    assert {path: (project.folder / path).read_bytes() for path in before} == before
    targets = [concept["id"] for concept in tomllib.loads(before[ROUND_2].decode())["concepts"]]
    assert targets == ["target"]


class _NoLinks:
    """The ``os`` module as :mod:`~benchhand_core.project.plan_created` sees it on a file system that refuses hard
    links and has the no-replace rename."""

    def __getattr__(self, name: str) -> Any:
        return getattr(os, name)

    @staticmethod
    def link(*_arguments: Any, **_keywords: Any) -> None:
        raise OSError(errno.EOPNOTSUPP, "hard links are not supported here")


def test_an_abort_of_an_update_whose_witness_links_were_refused_restores_the_round(
    project: Project, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The file system refuses every witness's link. The update is killed once its round 1 is rewritten; the user
    removes the imported sketch, which an abort keeps for want of a witness, as on main. The abort then restores
    round 1 and clears the intent, as on main: the plan marked the refused link before it published the round
    (PR #1268 review r1, P1)."""
    arguments = _sketched_update(project, CONCEPTS)
    held = (project.folder / ROUND_1).read_bytes()
    monkeypatch.setattr(plan_created, "os", _NoLinks())
    _killed_at(project.folder, arguments, f"installed({ROUND_1})")
    assert (project.folder / ROUND_1).read_bytes() != held
    (project.folder / _SKETCH).unlink()

    directions = replay_directions(site_at(project.folder))
    aborted = replay(site_at(project.folder), ABORT)

    assert directions is not None and ABORT in directions.possible, directions
    assert isinstance(aborted, Replayed) and aborted.finished, aborted
    assert aborted.findings == ()
    assert (project.folder / ROUND_1).read_bytes() == held
    assert not intent_exists(project.folder)
