# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""``benchhand mcp`` takes automatic drafts (design-v8.7 §5 Open step 6; M5.1; bead bhn-sixao).

Each test runs ``benchhand mcp`` as its own process through ``benchhand.cli.main`` (``autosave_launcher.py``, which
shortens the autosaver's interval and records each autosaver's start and stop and the threads alive at the exit),
in a copy of the lamp that is already an opened, committed project. The client sends no write call: the server binds
the working directory at ``initialized``, and its autosaver drafts what the test edits in the folder, as an editor
would.

No test bounds how long anything takes. The interval only makes the next pass come soon; a wait here is a watchdog
(``autosave_support.until``), which only fails a test that hangs, and each ends on what the server did: a draft
that holds the edit, a line the launcher wrote. Over 1 s each: every test starts a server process. They run in
the heavy tier (``tests/heavy-tests.txt``)."""

from __future__ import annotations

import os
import sys
from pathlib import Path

import pytest
from autosave_support import drafted, edit, git, linked, project, until
from test_server_lifecycle import Options, Server, World, _end, reaper

LAUNCHER = Path(__file__).with_name("autosave_launcher.py")
INTERVAL = "0.01"
THREAD = "benchhand-autosave"

__all__ = ["reaper"]

pytestmark = pytest.mark.skipif(not sys.platform.startswith("linux"), reason="the child subreaper is Linux's")


def _world(tmp_path: Path, folder: Path) -> World:
    """The host of a server in ``folder``: shipped flags, no user configuration, state in the test's folder."""
    import benchhand.flags as flags  # noqa: PLC0415

    environ = {
        "BENCHHAND_STATE_DIR": str(tmp_path / "state"),
        "PATH": os.environ.get("PATH", ""),
        "HOME": str(tmp_path),
        "XDG_CONFIG_HOME": str(tmp_path / "xdg"),
    }
    if "PYTHONPATH" in os.environ:  # the server process runs the code this test imports
        environ["PYTHONPATH"] = os.environ["PYTHONPATH"]
    return World(
        tmp_path, folder, flags.FLAGS_FILE, tmp_path / "signals", tmp_path / "xdg" / "benchhand", environ
    )


class Marks:
    """What the launcher wrote of the server's autosavers, in order."""

    def __init__(self, path: Path) -> None:
        self.path = path

    def lines(self) -> list[str]:
        return self.path.read_text().splitlines() if self.path.exists() else []

    def each(self, kind: str) -> list[str]:
        """The rest of each line of ``kind``."""
        return [
            line.split(" ", 1)[1] if " " in line else ""
            for line in self.lines()
            if line.split(" ")[0] == kind
        ]


def _server(tmp_path: Path, folder: Path, *limits: str, block: bool = False) -> tuple[Server, Marks]:
    mark = tmp_path / "autosave-marks"
    environ = [("AUTOSAVE_INTERVAL", INTERVAL), ("AUTOSAVE_MARK", str(mark))]
    if block:
        environ.append(("AUTOSAVE_BLOCK", str(tmp_path / "blocked-passes")))
    return Server(
        _world(tmp_path, folder), Options(limits=limits, launcher=LAUNCHER, environ=tuple(environ))
    ), Marks(mark)


@pytest.mark.parametrize("how", ["eof", "SIGTERM"])
def test_an_unsaved_edit_becomes_a_draft_with_no_write_call_and_the_end_stops_the_autosaver(
    tmp_path: Path, reaper: set[int], how: str
) -> None:
    """The server binds the lamp at start and makes no write call. The edit in the folder is drafted by the
    autosaver alone; the server's end then stops it, before the exit, and no autosave thread is alive at the exit."""
    folder = project(tmp_path / "lamp")
    server, marks = _server(tmp_path, folder)
    until(lambda: len(marks.each("start")) == 1, "the server never started an autosaver")

    edit(folder, "typed in an editor")
    until(lambda: drafted(folder, "typed in an editor"), "the edit was never drafted")
    _end(server, how)

    assert server.exited() == 0
    (started,) = marks.each("start")
    assert marks.each("stop") == [started]
    (threads,) = marks.each("exit")
    assert THREAD not in threads.split()


def test_a_pass_that_never_returns_does_not_hold_the_exit(tmp_path: Path, reaper: set[int]) -> None:
    """The autosaver's pass blocks for ever, as one stuck on a lock would. The shutdown still ends the process with
    status 0 by its exit deadline: the thread is a daemon, and its stop is a step of the cleanup, not a wait of the
    exit."""
    folder = project(tmp_path / "lamp")
    server, marks = _server(tmp_path, folder, "server.shutdown_grace_s=1", block=True)
    until(lambda: (tmp_path / "blocked-passes").exists(), "the autosaver never made a pass")

    server.end_input()

    assert server.exited() == 0
    assert len(marks.each("stop")) == 1  # the cleanup tried to stop it
    (threads,) = marks.each("exit")
    assert THREAD in threads.split()  # still blocked when the process ended


def test_a_project_open_after_the_worktree_changed_replaces_the_autosaver_with_one_for_the_new_worktree(
    tmp_path: Path, reaper: set[int]
) -> None:
    """The server is bound to linked worktree A's folder. A is moved and worktree B is added at its path, and the
    client opens the project again, which is what ``project.stale_open`` tells it to do. The autosaver of A is
    stopped and one for B started, never two, and B's edit is drafted, under B's drafts."""
    primary = project(tmp_path / "primary")
    folder = tmp_path / "a"
    first = linked(primary, folder)
    server, marks = _server(tmp_path, folder.resolve())
    until(lambda: marks.each("start") == [first.worktree_id], "the server never started A's autosaver")

    git(primary, "worktree", "move", str(folder), str(tmp_path / "a-moved"))
    second = linked(primary, folder)
    assert server.call("project.open", {})["status"] == "ok"
    edit(folder, "an edit in worktree B")
    until(
        lambda: drafted(folder, "an edit in worktree B", worktree=second.worktree_id),
        "B's edit was never drafted",
    )
    server.end_input()

    assert server.exited() == 0
    assert marks.each("start") == [first.worktree_id, second.worktree_id]
    assert sorted(marks.each("stop")) == sorted([first.worktree_id, second.worktree_id])
    (threads,) = marks.each("exit")
    assert THREAD not in threads.split()
