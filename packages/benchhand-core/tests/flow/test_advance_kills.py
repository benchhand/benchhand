# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""A ``flow.advance`` killed between the install of ``benchhand.toml`` and the store of its reply, in a real process
(design-v8.7 §5 Flow graph; beads bhn-sfrdp and bhn-8p0z5) [C-17].

A child forks from the test, builds the server's chain, opens a copy of lamp-fdm and runs one ``flow.advance``,
paused at a fault point of the one-path write (:mod:`benchhand_core.project.faults`), such as ``installed``: the new
stage is in ``benchhand.toml`` and no result is stored yet. The test stops it there with ``SIGKILL``, which runs no
cleanup. A retry of the same ``op_id`` in a new session, whose open recovers the write, returns the reply the killed
move gave, never ``flow.no_transition`` for the move it already made. Only the write's own records prove that it
installed the move: an editor's save of the same bytes earns the ``op_id`` nothing, and an install a kill hid is an
unknown outcome. A refused move changes no file, the stage record included."""

from __future__ import annotations

import ctypes
import errno
import json
import os
import shutil
import signal
import tomllib
import traceback
from pathlib import Path
from typing import Any

import pytest
from benchhand_contracts import Finding
from benchhand_core.middleware import ServerSession
from benchhand_core.project import onepath, plan_records, stage_record
from benchhand_core.project import refs as store_refs
from benchhand_core.project.faults import fault_hook
from benchhand_core.project.onepath import pending_paths
from benchhand_core.project.open import Opened, open_project
from benchhand_core.project.pause import PAUSE_AT, PAUSE_DIR, pause, signal_file
from benchhand_core.project.plan_records import read_result, result_ref
from benchhand_core.project.stage_record import STAGE_EDITED, STAGE_UNRECORDED
from benchhand_core.project.ulid import new_ulid
from benchhand_core.storage import atomic
from git_support import lamp, plain_git, repository
from pause_support import wait_until_ready
from project.decision_support import Inputs, Project, codes, server
from project.plan_support import copy, site_at

pytestmark = pytest.mark.usefixtures(plain_git.__name__)

SETTINGS = "benchhand.toml"
RECORD = ".benchhand/flow-stage.json"
INSTALLED = "installed"  # the one-path write's fault point once the path holds its goal, before its result
SYNCED = "plan.synced"  # the one-path write's fault point once its plan and staged goal are synced, before the install
LINKED = "goal.linked"  # a link install's fault point once the goal has the path's name, before its marker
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


def _killed_at(folder: Path, arguments: dict[str, Any], point: str) -> None:
    """Run one ``flow.advance`` in a forked child, paused at ``point``, and kill it there. The child is killed and
    reaped whatever the wait raises, a timeout included, so no paused child outlives the test."""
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
            with fault_hook(pause):
                outcome.write_text(json.dumps(child.call("flow.advance", arguments)))
        except BaseException:
            outcome.write_text(json.dumps({"error": traceback.format_exc()}))
            status = 1
        finally:
            os._exit(status)
    try:
        wait_until_ready(
            signal_file(pauses, point, "ready"),
            # WNOWAIT leaves a child that left unreaped, so the kill below never reaches another process
            lambda: os.waitid(os.P_PID, pid, os.WEXITED | os.WNOHANG | os.WNOWAIT) is not None,
            lambda: f"the child left before {point}: {outcome.read_text()}",
        )
    finally:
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


def _found(envelope: dict[str, Any], code: str) -> list[dict[str, Any]]:
    return [each for each in envelope.get("findings", []) if each["code"] == code]


def _save(folder: Path, data: bytes) -> None:
    """An editor's save of ``benchhand.toml``: ``data`` written to another file, then renamed over it."""
    replacement = folder / f"{SETTINGS}.swp"
    replacement.write_bytes(data)
    replacement.replace(folder / SETTINGS)


def _staged_goal(folder: Path) -> bytes:
    """The goal bytes the one write plan a kill left has staged."""
    (plan,) = pending_paths(folder)
    return (plan.parent / "goal").read_bytes()


def _no_rename(monkeypatch: pytest.MonkeyPatch) -> None:
    """A file system that refuses the no-replace rename's flag, so the goal is installed by a link; the child
    inherits it."""

    def rename(src_fd: int, src: bytes, dst_fd: int, dst: bytes) -> int:
        ctypes.set_errno(errno.EINVAL)
        return -1

    monkeypatch.setattr(atomic, "_load_rename_new", lambda: rename)


def _bytes(path: Path) -> bytes | None:
    return path.read_bytes() if path.exists() else None


def test_a_retry_of_an_advance_killed_before_its_result_returns_the_move_it_made(
    run: tuple[Inputs, Any], folder: Path
) -> None:
    """bhn-sfrdp: the kill leaves the new stage installed and no result. The next open's recovery stores the reply
    the move put in its plan, so the retry gets the payload an advance that wasn't killed gives, not
    ``flow.no_transition``, and moves nothing further."""
    arguments = {"op_id": new_ulid(), "to": TO}
    unkilled = copy(folder, "unkilled")
    _killed_at(folder, arguments, INSTALLED)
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
    record = folder / RECORD
    record.mkdir(parents=True)  # a folder at the record's name: no write of the record succeeds
    arguments = {"op_id": new_ulid(), "to": TO}
    unkilled = copy(folder, "unkilled")
    _killed_at(folder, arguments, INSTALLED)

    retried = _session(run, folder).call("flow.advance", arguments)
    live = _session(run, unkilled)
    first = live.call("flow.advance", arguments)
    again = live.call("flow.advance", arguments)

    assert (retried["status"], again["status"]) == ("ok", "ok"), (retried, again)
    begun = _found(first, STAGE_UNRECORDED)[0]  # the start's; the live call's second one records its end
    assert "the stage ground is set" in begun["message"], begun
    assert _found(retried, STAGE_UNRECORDED) == _found(again, STAGE_UNRECORDED) == [begun]


def test_an_editor_save_of_the_staged_stage_after_a_kill_before_the_install_earns_the_op_id_nothing(
    run: tuple[Inputs, Any], folder: Path
) -> None:
    """PR #1867 review r1, P1: the kill comes once the plan and its goal are synced, before the install, and an
    editor then saves the very bytes the move staged. The path holding the goal is no proof that this ``op_id``
    installed it, so no result is stored: the editor's bytes stay, the retry moves from the stage the editor set
    and is ``flow.no_transition``, and the stage is named as edited by hand."""
    op_id = new_ulid()
    _killed_at(folder, {"op_id": op_id, "to": TO}, SYNCED)
    goal = _staged_goal(folder)
    _save(folder, goal)

    project = _session(run, folder)
    retried = project.call("flow.advance", {"op_id": op_id, "to": TO})

    assert (retried["status"], codes(retried)) == ("refused", ["flow.no_transition"]), retried
    assert (folder / SETTINGS).read_bytes() == goal
    assert read_result(site_at(folder), op_id) is None
    assert pending_paths(folder) == []
    assert [each["subject"] for each in _found(project.call("flow.guide", {}), STAGE_EDITED)] == [TO]


def _plan_cap(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(onepath, "RECORD_CAP", 256)


def _result_cap(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(plan_records, "_RESULT_CAP", 64)


@pytest.mark.parametrize("capped", [_plan_cap, _result_cap], ids=["plan", "result"])
@pytest.mark.parametrize("prior", ["absent", "edited"])
def test_an_advance_refused_as_too_large_writes_nothing_and_leaves_a_hand_edit_named(
    run: tuple[Inputs, Any], folder: Path, monkeypatch: pytest.MonkeyPatch, capped: Any, prior: str
) -> None:
    """PR #1867 review r1, P1: a reply long enough makes a plan or a result the next open couldn't read back, and
    that move is ``write.plan_too_large`` before anything is written. ``benchhand.toml`` and the stage record keep
    their bytes, a record that was absent stays absent, and a stage set by hand after the last move is still named
    as edited: the refusal never records it as a move's. The caps are lowered here; a flow's own reply seldom comes
    near 64 KiB."""
    project = _session(run, folder)
    to = TO
    if prior == "edited":
        assert project.call("flow.advance", {"op_id": new_ulid(), "to": TO})["status"] == "ok"
        text = (folder / SETTINGS).read_text(encoding="utf-8")
        (folder / SETTINGS).write_text(text.replace(f'stage = "{TO}"', 'stage = "specify"'), encoding="utf-8")
        to = "concept"
    before = ((folder / SETTINGS).read_bytes(), _bytes(folder / RECORD))
    capped(monkeypatch)

    refused = project.call("flow.advance", {"op_id": new_ulid(), "to": to})

    assert (refused["status"], codes(refused)) == ("refused", ["write.plan_too_large"]), refused
    assert ((folder / SETTINGS).read_bytes(), _bytes(folder / RECORD)) == before
    assert pending_paths(folder) == []
    monkeypatch.undo()
    edited = _found(_session(run, folder).call("flow.guide", {}), STAGE_EDITED)
    assert [each["subject"] for each in edited] == (["specify"] if prior == "edited" else [])


@pytest.mark.parametrize("saved", ["other", "goal"])
@pytest.mark.parametrize("prior", ["absent", "edited"])
def test_an_advance_an_editor_save_refuses_mid_write_puts_the_stage_record_back_as_it_was(
    run: tuple[Inputs, Any], folder: Path, prior: str, saved: str
) -> None:
    """An editor's save between the move's read and its install is ``write.conflict``, and the move had recorded
    its start by then: the refusal puts the record back byte for byte, or removes it when there was none, so a
    stage set by hand before the move is still named as edited. A save of the very bytes the move staged is a
    conflict too, never the move's own install (PR #1867 review r1): no result is stored, and the editor's stage is
    named as edited."""
    project = _session(run, folder)
    to = TO
    if prior == "edited":
        assert project.call("flow.advance", {"op_id": new_ulid(), "to": TO})["status"] == "ok"
        text = (folder / SETTINGS).read_text(encoding="utf-8")
        (folder / SETTINGS).write_text(text.replace(f'stage = "{TO}"', 'stage = "specify"'), encoding="utf-8")
        to = "concept"
    record = _bytes(folder / RECORD)
    note = (folder / SETTINGS).read_bytes() + b"\n# an editor's note\n"
    written: list[bytes] = []

    def save_at_synced(point: str) -> None:
        if point == SYNCED:
            written.append(_staged_goal(folder) if saved == "goal" else note)
            _save(folder, written[0])

    op_id = new_ulid()
    with fault_hook(save_at_synced):
        refused = project.call("flow.advance", {"op_id": op_id, "to": to})

    assert (refused["status"], codes(refused)) == ("refused", ["write.conflict"]), refused
    assert ((folder / SETTINGS).read_bytes(), _bytes(folder / RECORD)) == (written[0], record)
    assert read_result(site_at(folder), op_id) is None
    edited = _found(_session(run, folder).call("flow.guide", {}), STAGE_EDITED)
    named = {("absent", "other"): [], ("absent", "goal"): [], ("edited", "other"): ["specify"]}
    assert [each["subject"] for each in edited] == named.get((prior, saved), ["concept"])


def test_a_start_the_stage_record_couldnt_hold_is_judged_too_large_before_any_record_write(
    run: tuple[Inputs, Any], folder: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """PR #1867 review r1: the reply fits the plan cap as it is, and wouldn't once it carries the warning of a start
    the stage record couldn't hold. The move judges its size with that warning before it writes the record, so the
    refusal comes before any write of the record is tried, and nothing changes."""
    sizes: list[int] = []
    real = onepath._plan_bytes

    def measured(plan: Any) -> bytes:
        data = real(plan)
        sizes.append(len(data))
        return data

    with monkeypatch.context() as spied:
        spied.setattr(onepath, "_plan_bytes", measured)
        moved = _session(run, copy(folder, "measured")).call("flow.advance", {"op_id": new_ulid(), "to": TO})
    assert moved["status"] == "ok" and not _found(moved, STAGE_UNRECORDED), moved
    (folder / RECORD).mkdir(parents=True)  # no write of the record would succeed, so the start would warn
    tried: list[bytes | None] = []
    monkeypatch.setattr(stage_record, "_write", lambda _folder, data: tried.append(data) or "not tried")
    monkeypatch.setattr(onepath, "RECORD_CAP", min(sizes))  # the plan without the warning fits, just
    before = (folder / SETTINGS).read_bytes()

    refused = _session(run, folder).call("flow.advance", {"op_id": new_ulid(), "to": TO})

    assert (refused["status"], codes(refused)) == ("refused", ["write.plan_too_large"]), refused
    assert tried == []
    assert (folder / SETTINGS).read_bytes() == before
    assert pending_paths(folder) == []


def test_a_link_install_killed_at_its_link_and_saved_over_is_an_unknown_outcome_never_run_again(
    run: tuple[Inputs, Any], folder: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """PR #1867 review r1, P2: with no no-replace rename, a kill right after the link leaves the goal's kept name
    and no ``installed`` marker, and an editor's save over ``benchhand.toml`` then hides whether the move was
    installed. The retry neither returns the move's reply nor runs the move again: it is ``flow.outcome_unknown``,
    each time, the stored record names the kept name, and the editor's bytes stay."""
    _no_rename(monkeypatch)
    op_id = new_ulid()
    _killed_at(folder, {"op_id": op_id, "to": TO}, LINKED)
    edited = (folder / SETTINGS).read_bytes() + b"\n# an editor's note\n"
    _save(folder, edited)

    project = _session(run, folder)
    again = project.call("flow.advance", {"op_id": op_id, "to": TO})
    twice = project.call("flow.advance", {"op_id": op_id, "to": TO})

    assert (again["status"], codes(again)) == ("refused", ["flow.outcome_unknown"]), again
    assert (twice["status"], codes(twice)) == ("refused", ["flow.outcome_unknown"]), twice
    kept = sorted((folder / ".benchhand" / "recovered").glob(f"*/kept-*/{SETTINGS}"))
    stored = read_result(site_at(folder), op_id)
    assert stored is not None and not isinstance(stored, Finding), stored
    assert len(kept) == 1 and kept[0].relative_to(folder).as_posix() in stored.reply.model_dump()["kept"]
    assert (folder / SETTINGS).read_bytes() == edited
    assert pending_paths(folder) == []


def test_an_advance_whose_result_ref_fails_its_sync_once_returns_its_first_reply_on_retry(
    run: tuple[Inputs, Any], folder: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """PR #1867 review r1: the move is installed and its result ref created, and the ref's sync fails once, so the
    call reports no result yet and keeps its plan. The retry's recovery syncs the ref again and the retry returns
    the first reply: the move is installed once, as in a copy whose advance didn't fail, and the plan is gone."""
    arguments = {"op_id": new_ulid(), "to": TO}
    unkilled = copy(folder, "unkilled")
    project = _session(run, folder)
    loose = site_at(folder).store.common_dir.joinpath(
        *result_ref(site_at(folder), arguments["op_id"]).split("/")
    )
    real = store_refs.sync_file

    def failing(path: Path) -> None:
        if path == loose:
            raise OSError(errno.EIO, "injected")
        real(path)

    with monkeypatch.context() as patched:
        patched.setattr(store_refs, "sync_file", failing)
        failed = project.call("flow.advance", arguments)
    assert failed["status"] != "ok", failed

    retried = project.call("flow.advance", arguments)
    first = _session(run, unkilled).call("flow.advance", arguments)

    assert (retried["status"], first["status"]) == ("ok", "ok"), (retried, first)
    assert retried["payload"] == first["payload"]
    assert (folder / SETTINGS).read_bytes() == (unkilled / SETTINGS).read_bytes()
    assert pending_paths(folder) == []
