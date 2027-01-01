# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The server's autosaver (``server/autosave.py``; design-v8.7 §5 Open step 6; bead bhn-sixao), on real git.

Each test binds a session to a copy of the lamp and drives :class:`~benchhand.server.autosave.ServerAutosave` as the
server does: ``sync`` where the session may have bound, after each call, and with ``opened`` after a
``project.open``. The core's autosaver is the real one; its interval is long unless the test needs a pass, so no
test counts on how long anything takes, and each wait ends on what a pass did
(``tests/autosave_support.py``). ``api/test_server_autosave.py`` runs the same through ``benchhand mcp``."""

from __future__ import annotations

import logging
import shutil
import threading
from collections.abc import Iterator
from pathlib import Path

import benchhand.server.autosave as server_autosave
import benchhand_core.project.autosave as core_autosave
import pytest
from autosave_support import LAMP_FDM, drafted, edit, git, linked, project, until
from benchhand.server.autosave import ServerAutosave, _Passes
from benchhand_contracts import Finding
from benchhand_contracts.models.common.finding_schema import Severity
from benchhand_core.middleware import ProjectBinding, ServerSession
from benchhand_core.project.autosave import Autosaver
from benchhand_core.project.open import open_project

SLOW = 1_000_000.0
"""An interval no test reaches: the autosaver starts and never passes."""
FAST = 0.001
THREAD = "benchhand-autosave"


def _live() -> int:
    return sum(1 for thread in threading.enumerate() if thread.name == THREAD and thread.is_alive())


def _session(root: Path) -> ServerSession:
    return ServerSession(ProjectBinding(root, "option", None))


@pytest.fixture(autouse=True)
def _none_left(monkeypatch: pytest.MonkeyPatch) -> Iterator[list[str]]:
    """The worktree id of each autosaver a test starts, and a check at its end that none runs on."""
    started: list[str] = []
    start = Autosaver.start

    def recorded(self: Autosaver) -> None:
        started.append(self._opened.worktree_id)
        start(self)

    monkeypatch.setattr(Autosaver, "start", recorded)
    yield started
    assert _live() == 0


def test_an_unsaved_edit_becomes_a_draft_and_stop_ends_the_thread(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(server_autosave, "INTERVAL_SECONDS", FAST)
    folder = project(tmp_path / "lamp")
    autosave = ServerAutosave(_session(folder))

    autosave.sync()
    edit(folder, "an unsaved edit")
    until(lambda: drafted(folder, "an unsaved edit"), "the edit was never drafted")
    autosave.stop()

    assert _live() == 0


def test_an_unbound_session_starts_nothing(tmp_path: Path, _none_left: list[str]) -> None:
    autosave = ServerAutosave(ServerSession())

    autosave.sync()
    autosave.sync(opened=True)

    assert _none_left == []


def test_a_folder_no_open_recorded_gets_its_autosaver_at_its_open(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, _none_left: list[str]
) -> None:
    """A project no ``project.open`` recorded in this worktree has nothing to draft for: the next plain ``sync``
    doesn't look again, the one after an open does."""
    monkeypatch.setattr(server_autosave, "INTERVAL_SECONDS", SLOW)
    folder = tmp_path / "lamp"
    shutil.copytree(LAMP_FDM, folder)
    git(folder, "init", "-q")
    autosave = ServerAutosave(_session(folder.resolve()))

    autosave.sync()
    assert open_project(folder.resolve(), init=True).__class__.__name__ == "Opened"
    autosave.sync()
    before = list(_none_left)
    autosave.sync(opened=True)
    autosave.stop()

    assert (before, len(_none_left)) == ([], 1)


def test_an_autosaver_that_ended_on_a_stale_open_is_replaced_at_the_next_sync(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, _none_left: list[str]
) -> None:
    """Worktree A's folder moves and worktree B takes its path: A's pass gives ``project.stale_open`` and ends. The
    next ``sync``, of any call, starts one for B, and B's edit is drafted: one autosaver runs, not two."""
    monkeypatch.setattr(server_autosave, "INTERVAL_SECONDS", FAST)
    primary = project(tmp_path / "primary")
    folder = tmp_path / "a"
    first = linked(primary, folder)
    autosave = ServerAutosave(_session(folder.resolve()))
    autosave.sync()
    git(primary, "worktree", "move", str(folder), str(tmp_path / "a-moved"))
    second = linked(primary, folder)
    assert second.worktree_id != first.worktree_id

    until(lambda: _live() == 0, "the stale autosaver's passes never ended")
    autosave.sync()
    edit(folder, "an edit in the new worktree")
    until(
        lambda: drafted(folder, "an edit in the new worktree", worktree=second.worktree_id),
        "the new worktree's edit was never drafted",
    )
    live = _live()
    autosave.stop()

    assert (_none_left, live) == ([first.worktree_id, second.worktree_id], 1)


def test_an_open_of_another_worktree_replaces_the_autosaver_that_still_runs(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, _none_left: list[str]
) -> None:
    """The interval is too long for A's autosaver to notice the move, so it runs when ``project.open`` finds B at
    the folder: it is stopped, and B's started. One runs, never two."""
    monkeypatch.setattr(server_autosave, "INTERVAL_SECONDS", SLOW)
    primary = project(tmp_path / "primary")
    folder = tmp_path / "a"
    first = linked(primary, folder)
    autosave = ServerAutosave(_session(folder.resolve()))
    autosave.sync()
    git(primary, "worktree", "move", str(folder), str(tmp_path / "a-moved"))
    second = linked(primary, folder)

    autosave.sync()  # a plain sync finds one running and looks no further
    same = list(_none_left)
    autosave.sync(opened=True)
    live = _live()
    autosave.sync(opened=True)  # the same open again replaces nothing
    autosave.stop()

    assert (same, _none_left, live) == ([first.worktree_id], [first.worktree_id, second.worktree_id], 1)


def test_nothing_starts_after_stop(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, _none_left: list[str]
) -> None:
    monkeypatch.setattr(server_autosave, "INTERVAL_SECONDS", SLOW)
    autosave = ServerAutosave(_session(project(tmp_path / "lamp")))
    autosave.sync()

    autosave.stop()
    autosave.stop()
    autosave.sync(opened=True)

    assert len(_none_left) == 1


def test_a_failing_autosaver_is_logged_never_raised_and_started_again_at_the_next_sync(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture, _none_left: list[str]
) -> None:
    """A pass that raises ends its thread. The server logs the error's type alone, its text may hold a path, and the
    next call's ``sync`` starts another."""
    monkeypatch.setattr(server_autosave, "INTERVAL_SECONDS", FAST)

    def failing(_opened: object) -> None:
        raise OSError("/a/path/that/must/not/be/logged")

    monkeypatch.setattr(core_autosave, "take_draft", failing)
    folder = project(tmp_path / "lamp")
    autosave = ServerAutosave(_session(folder))
    with caplog.at_level(logging.WARNING, logger="benchhand.server"):
        autosave.sync()
        until(lambda: _live() == 0, "the failing autosaver never ended")
        autosave.sync()
        until(lambda: len(_none_left) == 2 and _live() == 0, "the next sync never started another")
        autosave.stop()

    assert [record.getMessage() for record in caplog.records] == ["the autosaver ended: OSError"] * 2


def test_a_finding_that_is_not_a_wait_is_logged_once_for_each_change_of_code(
    caplog: pytest.LogCaptureFixture,
) -> None:
    passes = _Passes()

    def finding(code: str) -> Finding:
        return Finding(code=code, severity=Severity.error, subject="project", message="holds /a/path")

    with caplog.at_level(logging.WARNING, logger="benchhand.server"):
        for code in (
            "write.interrupted",
            "storage.busy",
            "save.files_changing",
            "save.files_changing",
            "storage.busy",
            "save.files_changing",
        ):
            passes(finding(code))

    assert [record.getMessage() for record in caplog.records] == [
        "the autosaver's pass gave save.files_changing",
        "the autosaver's pass gave save.files_changing",
    ]
