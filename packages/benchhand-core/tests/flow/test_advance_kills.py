# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""A ``flow.advance`` killed between the install of ``benchhand.toml`` and the store of its reply, in a real process
(design-v8.7 §5 Flow graph; beads bhn-sfrdp and bhn-8p0z5) [C-17].

A child forks from the test, builds the server's chain, opens a copy of lamp-fdm and runs one ``flow.advance``,
paused at the one-path write's ``installed`` fault point (:mod:`benchhand_core.project.faults`): the new stage is in
``benchhand.toml`` and no result is stored yet. The test stops it there with ``SIGKILL``, which runs no cleanup. A
retry of the same ``op_id`` in a new session, whose open recovers the write, returns the reply the killed move gave,
never ``flow.no_transition`` for the move it already made. A move whose plan, reply included, the next open couldn't
read back is refused before anything is written."""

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
from benchhand_core.middleware import ServerSession
from benchhand_core.project import onepath
from benchhand_core.project.faults import fault_hook
from benchhand_core.project.onepath import pending_paths
from benchhand_core.project.open import Opened, open_project
from benchhand_core.project.pause import PAUSE_AT, PAUSE_DIR, pause, signal_file
from benchhand_core.project.stage_record import STAGE_UNRECORDED
from benchhand_core.project.ulid import new_ulid
from git_support import lamp, plain_git, repository
from pause_support import wait_until_ready
from project.decision_support import Inputs, Project, server
from project.plan_support import copy

pytestmark = pytest.mark.usefixtures(plain_git.__name__)

SETTINGS = "benchhand.toml"
INSTALLED = "installed"  # the one-path write's fault point once the path holds its goal, before its result
TO = "intent"


@pytest.fixture(scope="module")
def run() -> tuple[Inputs, Any]:
    return server()


@pytest.fixture
def folder(tmp_path: Path) -> Path:
    """A copy of lamp-fdm at the first stage in a repository, opened once so its store exists."""
    project = repository(lamp(tmp_path / "lamp"))
    assert isinstance(open_project(project, init=True, adopt_repository=True), Opened)
    return project


def _killed_after_install(folder: Path, arguments: dict[str, Any]) -> None:
    """Run one ``flow.advance`` in a forked child, paused at ``installed``, and kill it there."""
    pauses = folder.parent / f"pauses-{new_ulid()}"
    pauses.mkdir()
    outcome = pauses / "outcome.json"
    pid = os.fork()
    if pid == 0:  # the child: run, write the reply, and leave without any of pytest's cleanup
        status = 0
        try:
            os.environ[PAUSE_DIR], os.environ[PAUSE_AT] = str(pauses), INSTALLED
            inputs, chain = server()
            child = Project(chain, inputs.session, folder)
            assert child.call("project.open", {"folder": str(folder)})["status"] == "ok"
            with fault_hook(pause):
                outcome.write_text(json.dumps(child.call("flow.advance", arguments)))
        except BaseException:
            outcome.write_text(json.dumps({"error": traceback.format_exc()}))
            status = 1
        finally:
            os._exit(status)
    wait_until_ready(
        signal_file(pauses, INSTALLED, "ready"),
        lambda: bool(os.waitpid(pid, os.WNOHANG)[0]),
        lambda: f"the child left before {INSTALLED}: {outcome.read_text()}",
    )
    os.kill(pid, signal.SIGKILL)
    os.waitpid(pid, 0)
    shutil.rmtree(pauses)


def _session(run: tuple[Inputs, Any], folder: Path) -> Project:
    """A new server session bound to the project in ``folder`` by ``project.open``, whose recovery runs."""
    inputs, chain = run
    inputs.session.current = ServerSession()
    opened = Project(chain, inputs.session, folder)
    envelope = opened.call("project.open", {"folder": str(folder)})
    assert envelope["status"] == "ok", envelope
    return opened


def _stage(folder: Path) -> str | None:
    return tomllib.loads((folder / SETTINGS).read_text(encoding="utf-8")).get("flow", {}).get("stage")


def _unrecorded(envelope: dict[str, Any]) -> list[dict[str, Any]]:
    return [each for each in envelope.get("findings", []) if each["code"] == STAGE_UNRECORDED]


def test_a_retry_of_an_advance_killed_before_its_result_returns_the_move_it_made(
    run: tuple[Inputs, Any], folder: Path
) -> None:
    """bhn-sfrdp: the kill leaves the new stage installed and no result. The next open's recovery stores the reply
    the move put in its plan, so the retry gets the payload an advance that wasn't killed gives, not
    ``flow.no_transition``, and moves nothing further."""
    arguments = {"op_id": new_ulid(), "to": TO}
    unkilled = copy(folder, "unkilled")
    _killed_after_install(folder, arguments)
    assert _stage(folder) == TO
    assert pending_paths(folder), "the kill left no plan, so it came after the result"

    retried = _session(run, folder).call("flow.advance", arguments)
    first = _session(run, unkilled).call("flow.advance", arguments)

    assert (retried["status"], first["status"]) == ("ok", "ok"), (retried, first)
    assert retried["payload"] == first["payload"]
    assert retried["payload"]["stage"] == TO
    assert pending_paths(folder) == []
    assert _stage(folder) == TO


def test_a_retry_of_an_advance_killed_before_its_result_repeats_the_stage_begun_warning(
    run: tuple[Inputs, Any], folder: Path
) -> None:
    """bhn-8p0z5: a move whose start ``.benchhand/flow-stage.json`` couldn't record warns with
    ``project.stage_unrecorded``. The retry after the kill repeats that warning from the stored reply, as the
    move gave it, so it says as much about the stage record as the reply the kill lost; so does a retry of a move
    that finished. A replay that carried any warning used to fail as ``chain.tool.failed``."""
    record = folder / ".benchhand" / "flow-stage.json"
    record.mkdir(parents=True)  # a folder at the record's name: no write of the record succeeds
    arguments = {"op_id": new_ulid(), "to": TO}
    unkilled = copy(folder, "unkilled")
    _killed_after_install(folder, arguments)

    retried = _session(run, folder).call("flow.advance", arguments)
    live = _session(run, unkilled)
    first = live.call("flow.advance", arguments)
    again = live.call("flow.advance", arguments)

    assert (retried["status"], again["status"]) == ("ok", "ok"), (retried, again)
    begun = _unrecorded(first)[0]  # the start's; the live call's second one records its end
    assert "the stage ground is set" in begun["message"], begun
    assert _unrecorded(retried) == _unrecorded(again) == [begun]


def test_an_advance_whose_plan_is_past_the_read_cap_moves_nothing_and_puts_the_stage_record_back(
    run: tuple[Inputs, Any], folder: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The plan carries the reply, so a reply long enough makes a plan the next open couldn't read back. That move
    is ``write.plan_too_large`` before anything is written: the stage stays, and the record of the start it had
    begun is put back to the stage it left. The cap is lowered here; a flow's own reply seldom comes near 64 KiB."""
    project = _session(run, folder)
    assert project.call("flow.advance", {"op_id": new_ulid(), "to": TO})["status"] == "ok"
    record = folder / ".benchhand" / "flow-stage.json"
    recorded = json.loads(record.read_text())
    monkeypatch.setattr(onepath, "RECORD_CAP", 256)

    refused = project.call("flow.advance", {"op_id": new_ulid(), "to": "specify"})

    assert [each["code"] for each in refused["findings"]] == ["write.plan_too_large"], refused
    assert _stage(folder) == TO
    assert json.loads(record.read_text()) == recorded == {"format": "benchhand.flow-stage/1", "stage": TO}
    assert pending_paths(folder) == []
