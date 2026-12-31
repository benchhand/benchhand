# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""A ``flow.loop_back`` stopped after each path of its write plan in a real process (design-v8.7 §5 Flow graph,
Loop back; §14 M3.8; bead bhn-ni4ib.38).

A child forks from the test, builds the server's chain, opens a copy of lamp-fdm at ``layout`` and runs one
``flow.loop_back`` with a pause point armed (:mod:`benchhand_core.project.pause`). The test stops it there with
``SIGKILL``, which runs no cleanup. ``--resume`` in one copy and ``--abort`` in another each leave both files of the
plan, the decision and ``benchhand.toml``, at one side: the decision present and the stage at ``specify``, or no
decision and the stage at ``layout``."""

from __future__ import annotations

import json
import os
import shutil
import signal
import tomllib
import traceback
from pathlib import Path
from typing import Any

import pytest
from benchhand_core.project.open import Opened, open_project
from benchhand_core.project.pause import PAUSE_AT, PAUSE_DIR, signal_file
from benchhand_core.project.plan import ABORT, RESUME, Replayed, replay
from benchhand_core.project.ulid import new_ulid
from git_support import lamp, plain_git, repository
from pause_support import wait_until_ready
from project.decision_support import Inputs, Project, server
from project.plan_support import copy, site_at

pytestmark = pytest.mark.usefixtures(plain_git.__name__)

DECISION = "decisions/DR-001-loop-back-from-layout-to-specify.md"
SETTINGS = "benchhand.toml"


@pytest.fixture(scope="module")
def run() -> tuple[Inputs, Any]:
    return server()


@pytest.fixture
def folder(tmp_path: Path) -> Path:
    """A copy of lamp-fdm at ``layout`` in a repository, opened once so its store exists."""
    project = repository(lamp(tmp_path / "lamp"))
    with (project / SETTINGS).open("a", encoding="utf-8") as settings:
        settings.write('\n[flow]\nstage = "layout"\n')
    assert isinstance(open_project(project, init=True, adopt_repository=True), Opened)
    return project


def _killed_at(folder: Path, point: str) -> None:
    """Run one ``flow.loop_back`` in a forked child with ``point`` armed, and kill it there."""
    pauses = folder.parent / f"pauses-{new_ulid()}"
    pauses.mkdir()
    outcome = pauses / "outcome.json"
    arguments = {"op_id": new_ulid(), "stage": "specify", "reason": "The pivot needs a requirement"}
    pid = os.fork()
    if pid == 0:  # the child: run, write the reply, and leave without any of pytest's cleanup
        status = 0
        try:
            os.environ[PAUSE_DIR], os.environ[PAUSE_AT] = str(pauses), point
            inputs, chain = server()
            child = Project(chain, inputs.session, folder)
            assert child.call("project.open", {"folder": str(folder)})["status"] == "ok"
            outcome.write_text(json.dumps(child.call("flow.loop_back", arguments)))
        except BaseException:
            outcome.write_text(json.dumps({"error": traceback.format_exc()}))
            status = 1
        finally:
            os._exit(status)
    ready = signal_file(pauses, point, "ready")
    wait_until_ready(
        ready,
        lambda: bool(os.waitpid(pid, os.WNOHANG)[0]),
        lambda: f"the child left before {point}: {outcome.read_text()}",
    )
    os.kill(pid, signal.SIGKILL)
    os.waitpid(pid, 0)
    shutil.rmtree(pauses)


def _stage(folder: Path) -> str | None:
    return tomllib.loads((folder / SETTINGS).read_text(encoding="utf-8")).get("flow", {}).get("stage")


def _decisions(folder: Path) -> list[str]:
    held = folder / "decisions"
    return sorted(path.name for path in held.iterdir()) if held.is_dir() else []


@pytest.mark.parametrize(
    ("point", "left"),
    [
        (f"installed({DECISION})", ("layout", [Path(DECISION).name])),
        (f"installed({SETTINGS})", ("specify", [Path(DECISION).name])),
    ],
)
def test_a_loop_back_killed_after_each_path_ends_with_both_files_at_one_side(
    folder: Path, point: str, left: tuple[str, list[str]]
) -> None:
    """Killed between its two installs, the working tree holds the proposed decision at the old stage, half a
    move, until open reports ``write.interrupted`` and a resume or an abort settles both files."""
    _killed_at(folder, point)
    assert (_stage(folder), _decisions(folder)) == left
    resumed, aborted = copy(folder, "resume"), copy(folder, "abort")
    for each in (resumed, aborted):
        opened = open_project(each)
        assert isinstance(opened, Opened), opened
        assert [finding.code for finding in opened.findings] == ["write.interrupted"]

    resume = replay(site_at(resumed), RESUME)
    abort = replay(site_at(aborted), ABORT)

    assert isinstance(resume, Replayed) and resume.finished and resume.findings == ()
    assert isinstance(abort, Replayed) and abort.finished and abort.findings == ()
    assert (_stage(resumed), _decisions(resumed), resume.stage) == (
        "specify",
        [Path(DECISION).name],
        "specify",
    )
    assert resume.decision is not None and resume.decision.status.value == "proposed"
    assert (_stage(aborted), _decisions(aborted), abort.stage) == ("layout", [], "layout")


EDITOR = "decisions/DR-001-editor-choice.md"
EDITOR_BYTES = (
    b'+++\nid = "DR-001"\ntitle = "Editor choice"\nstatus = "proposed"\ndate = "2026-12-24"\n+++\n'
    b"A decision an editor wrote while the loop back was interrupted.\n"
)


def test_a_loop_back_killed_before_its_paths_never_resumes_over_a_decision_an_editor_gave_its_id(
    folder: Path, run: tuple[Inputs, Any]
) -> None:
    """Killed once its intent exists and before any path, then an editor writes a valid ``DR-001`` under another
    slug: the guide offers no resume, a direct resume is ``write.conflict``, the stage stays at ``layout``, the
    editor's file keeps its bytes and no second ``DR-001`` is made (PR #1180 review r1, P1 #2)."""
    _killed_at(folder, "intent.created")
    (folder / "decisions").mkdir(exist_ok=True)
    (folder / EDITOR).write_bytes(EDITOR_BYTES)
    inputs, chain = run
    inputs.session.current = type(inputs.session.current)()
    project = Project(chain, inputs.session, folder)
    assert project.call("project.open", {"folder": str(folder)})["status"] == "ok"

    guided = project.call("flow.guide", {})
    resume = replay(site_at(folder), RESUME)

    offered = [action["arguments"] for action in guided["next_actions"] if action["tool"] == "write.replay"]
    assert {"direction": "resume"} not in offered, guided
    assert "write.conflict" in [finding["code"] for finding in guided["findings"]], guided
    assert isinstance(resume, Replayed) and not resume.finished, resume
    assert [finding.code for finding in resume.findings] == ["write.conflict"]
    assert (_stage(folder), _decisions(folder)) == ("layout", [Path(EDITOR).name])
    assert (folder / EDITOR).read_bytes() == EDITOR_BYTES


def test_a_resume_that_meets_a_decision_an_editor_gave_its_id_after_its_check_takes_its_own_back(
    folder: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Killed once its intent exists and before any path; the resume checks the id, then an editor writes a valid
    ``DR-001`` under another slug before the resume installs its own file: the resume stops before the stage moves,
    takes its own unchanged file back, and leaves the editor's file the only ``DR-001``, with the plan still there
    to replay (PR #1180 review r2, P0 #2)."""
    from benchhand_core.project import plan as plans
    from benchhand_core.project.plan import interrupted

    _killed_at(folder, "intent.created")
    real = plans.pause

    def editor_at(point: str) -> None:
        if point == f"folder.opened({DECISION})":
            (folder / EDITOR).write_bytes(EDITOR_BYTES)
        real(point)

    monkeypatch.setattr(plans, "pause", editor_at)

    resume = replay(site_at(folder), RESUME)

    assert isinstance(resume, Replayed) and not resume.finished, resume
    assert [finding.code for finding in resume.findings] == ["write.conflict"]
    assert (_stage(folder), _decisions(folder)) == ("layout", [Path(EDITOR).name])
    assert (folder / EDITOR).read_bytes() == EDITOR_BYTES
    assert interrupted(site_at(folder)) is not None
    monkeypatch.setattr(plans, "pause", real)
    abort = replay(site_at(folder), ABORT)
    assert isinstance(abort, Replayed) and abort.finished, abort
    assert (_stage(folder), _decisions(folder)) == ("layout", [Path(EDITOR).name])
