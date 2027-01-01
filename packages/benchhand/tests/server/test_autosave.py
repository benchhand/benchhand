# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The server's autosaver (``server/autosave.py``; design-v8.7 §5 Open step 6; bead bhn-sixao), on real git.

Each test binds a session to a copy of the lamp and drives :class:`~benchhand.server.autosave.ServerAutosave` as the
server does: ``sync`` where the session may have bound, after each call, and with ``opened`` after a
``project.open``. The core's autosaver is the real one; its interval is long unless the test needs a pass, and a pass
that a test must hold is held on an event (``Run.hold``), released by the test or at its end. No test counts on how
long anything takes: the join timeout is injected, and each wait ends on what a pass did
(``tests/autosave_support.py``). ``api/test_server_autosave.py`` runs the same through ``benchhand mcp``."""

from __future__ import annotations

import contextlib
import logging
import os
import shutil
import threading
from collections.abc import Callable, Iterator
from pathlib import Path

import anyio
import benchhand.server.autosave as server_autosave
import benchhand.server.serve as serve_module
import benchhand_core
import benchhand_core.project.autosave as core_autosave
import pytest
from autosave_support import LAMP_FDM, WATCHDOG_S, drafted, drafts, edit, git, linked, project, until
from benchhand.cli.edge import Host, build_edge
from benchhand.flags import file_provider
from benchhand.server.autosave import ServerAutosave, _Passes
from benchhand.server.lifecycle import STOP_ALLOWANCE_S, Lifecycle
from benchhand_contracts import Finding
from benchhand_contracts.models.common.finding_schema import Severity
from benchhand_core.middleware import ProjectBinding, ProjectSession, ServerSession
from benchhand_core.project.autosave import Autosaver
from benchhand_core.project.drafts import Drafted
from benchhand_core.project.open import NOT_OPENED, Refused, inspect_project, open_project
from pygit2 import Oid

SLOW = 1_000_000.0
"""An interval no test reaches: the autosaver starts and never passes."""
FAST = 0.001
NO_WAIT = 0.01
"""The join timeout a test injects where an autosaver's pass is held: it only has to be over before the test moves on."""
THREAD = "benchhand-autosave"
T = 1000.0
"""The instant of the first end signal on the test's clock."""
CONFIG = "benchhand.toml"


def _live() -> int:
    return sum(1 for thread in threading.enumerate() if thread.name == THREAD and thread.is_alive())


def _session(root: Path) -> ServerSession:
    return ServerSession(ProjectBinding(root, "option", None))


class Run:
    """What a test started: the worktree id of each autosaver, the autosavers, and the pass it holds. Its end
    releases the held pass and stops every autosaver, so a failed assertion leaves no live worker to the next test."""

    def __init__(self, monkeypatch: pytest.MonkeyPatch) -> None:
        self._monkeypatch = monkeypatch
        self.started: list[str] = []
        self.autosavers: list[Autosaver] = []
        self.made: list[ServerAutosave] = []
        self.entered = threading.Event()
        self.release = threading.Event()

    def make(self, session: ProjectSession, **keywords: float) -> ServerAutosave:
        made = ServerAutosave(session, **keywords)
        self.made.append(made)
        return made

    def hold(self, worktree_id: str | None = None) -> None:
        """Hold each pass of the autosaver of ``worktree_id``, any when None, inside the pass, until ``release``."""
        take = core_autosave.take_draft

        def held(opened: object) -> object:
            if worktree_id is None or getattr(opened, "worktree_id", None) == worktree_id:
                self.entered.set()
                self.release.wait(WATCHDOG_S)
            return take(opened)  # type: ignore[arg-type]

        self._monkeypatch.setattr(core_autosave, "take_draft", held)

    def close(self) -> None:
        self.release.set()
        for made in self.made:
            made.stop()
        for each in self.autosavers:
            with contextlib.suppress(Exception):
                each.stop(WATCHDOG_S)


@pytest.fixture(autouse=True)
def run(monkeypatch: pytest.MonkeyPatch) -> Iterator[Run]:
    """The autosavers a test starts, recorded, and a check at its end that none runs on."""
    current = Run(monkeypatch)
    start = Autosaver.start

    def recorded(self: Autosaver) -> None:
        current.started.append(self._opened.worktree_id)
        current.autosavers.append(self)
        start(self)

    monkeypatch.setattr(Autosaver, "start", recorded)
    yield current
    current.close()
    assert _live() == 0


def _linked_pair(tmp_path: Path) -> tuple[Path, Path, str]:
    """A primary project and a linked worktree ``a`` of it, opened: the primary, a's folder and a's worktree id."""
    primary = project(tmp_path / "primary")
    folder = tmp_path / "a"
    return primary, folder.resolve(), linked(primary, folder).worktree_id


def _replaced_by_another_worktree(primary: Path, folder: Path, tmp_path: Path) -> str:
    """Move ``folder``'s worktree away and add another at its path, opened: the new worktree's id."""
    git(primary, "worktree", "move", str(folder), str(tmp_path / "a-moved"))
    return linked(primary, folder).worktree_id


def _unreadable(folder: Path) -> Callable[[], None]:
    """Leave ``benchhand.toml`` as an editor might mid-save, and give what puts it back. An inspection refuses with a
    code that isn't ``project.not_opened``."""
    path = folder / CONFIG
    saved = path.read_bytes()
    path.write_text("= not toml [\n")
    refused = inspect_project(folder)
    assert isinstance(refused, Refused), refused
    assert refused.finding.code != NOT_OPENED, refused.finding.code

    def put_back() -> None:
        path.write_bytes(saved)

    return put_back


def test_an_unsaved_edit_becomes_a_draft_and_stop_ends_the_thread(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, run: Run
) -> None:
    monkeypatch.setattr(server_autosave, "INTERVAL_SECONDS", FAST)
    folder = project(tmp_path / "lamp")
    autosave = run.make(_session(folder))

    autosave.sync()
    edit(folder, "an unsaved edit")
    until(lambda: drafted(folder, "an unsaved edit"), "the edit was never drafted")
    autosave.stop()

    assert _live() == 0


def test_an_unbound_session_starts_nothing(run: Run) -> None:
    autosave = run.make(ServerSession())

    autosave.sync()
    autosave.sync(opened=True)

    assert run.started == []


def test_a_folder_no_open_recorded_gets_its_autosaver_at_its_open(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, run: Run
) -> None:
    """A project no ``project.open`` recorded in this worktree has nothing to draft for; the open that records it
    starts one."""
    monkeypatch.setattr(server_autosave, "INTERVAL_SECONDS", SLOW)
    folder = tmp_path / "lamp"
    shutil.copytree(LAMP_FDM, folder)
    git(folder, "init", "-q")
    autosave = run.make(_session(folder.resolve()))

    autosave.sync()
    before = list(run.started)
    assert open_project(folder.resolve(), init=True).__class__.__name__ == "Opened"
    autosave.sync(opened=True)

    assert (before, len(run.started)) == ([], 1)


def test_an_autosaver_that_ended_on_a_stale_open_is_replaced_at_the_next_sync(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, run: Run
) -> None:
    """Worktree A's folder moves and worktree B takes its path: A's pass gives ``project.stale_open`` and ends. The
    next ``sync``, of any call, starts one for B, and B's edit is drafted: one autosaver runs, not two."""
    monkeypatch.setattr(server_autosave, "INTERVAL_SECONDS", FAST)
    primary, folder, first = _linked_pair(tmp_path)
    autosave = run.make(_session(folder))
    autosave.sync()
    second = _replaced_by_another_worktree(primary, folder, tmp_path)
    assert second != first

    until(lambda: _live() == 0, "the stale autosaver's passes never ended")
    autosave.sync()
    edit(folder, "an edit in the new worktree")
    until(
        lambda: drafted(folder, "an edit in the new worktree", worktree=second),
        "the new worktree's edit was never drafted",
    )
    live = _live()
    autosave.stop()

    assert (run.started, live) == ([first, second], 1)


def test_an_open_of_another_worktree_replaces_the_autosaver_that_still_runs(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, run: Run
) -> None:
    """The interval is too long for A's autosaver to notice the move, so it runs when ``project.open`` finds B at
    the folder: it is stopped, and B's started. One runs, never two."""
    monkeypatch.setattr(server_autosave, "INTERVAL_SECONDS", SLOW)
    primary, folder, first = _linked_pair(tmp_path)
    autosave = run.make(_session(folder))
    autosave.sync()
    second = _replaced_by_another_worktree(primary, folder, tmp_path)

    autosave.sync()  # a plain sync finds one running and looks no further
    same = list(run.started)
    autosave.sync(opened=True)
    live = _live()
    autosave.sync(opened=True)  # the same open again replaces nothing
    autosave.stop()

    assert (same, run.started, live) == ([first], [first, second], 1)


def test_an_autosaver_whose_pass_outlives_the_stop_wait_holds_its_replacement_back_until_it_ends(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, run: Run
) -> None:
    """A's pass is held inside its capture past the injected join timeout, and ``project.open`` finds B at the
    folder. B doesn't start while A's pass runs, at this sync or the next; once A ended, the next ``sync`` starts B
    and B's edit is drafted."""
    monkeypatch.setattr(server_autosave, "INTERVAL_SECONDS", FAST)
    primary, folder, first = _linked_pair(tmp_path)
    run.hold(first)
    autosave = run.make(_session(folder), join_timeout=NO_WAIT)
    autosave.sync()
    assert run.entered.wait(WATCHDOG_S), "A's pass was never reached"
    second = _replaced_by_another_worktree(primary, folder, tmp_path)

    autosave.sync(opened=True)
    autosave.sync()
    autosave.sync(opened=True)
    during = list(run.started)
    run.release.set()
    until(lambda: _live() == 0, "A's pass never ended")
    autosave.sync()
    edit(folder, "an edit in worktree B")
    until(lambda: drafted(folder, "an edit in worktree B", worktree=second), "B's edit was never drafted")

    assert (during, run.started) == ([first], [first, second])


def test_an_inspection_that_refuses_for_a_moment_leaves_the_running_autosaver_to_draft_on(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, run: Run
) -> None:
    """An editor leaves ``benchhand.toml`` unreadable while ``project.open`` runs, and repairs it. The autosaver that
    ran is not stopped, and an edit after the repair is drafted by it, with no further ``project.open``."""
    monkeypatch.setattr(server_autosave, "INTERVAL_SECONDS", FAST)
    folder = project(tmp_path / "lamp")
    autosave = run.make(_session(folder))
    autosave.sync()
    repair = _unreadable(folder)

    autosave.sync(opened=True)
    repair()
    edit(folder, "an edit after the repair")
    until(lambda: drafted(folder, "an edit after the repair"), "the edit after the repair was never drafted")

    assert (len(run.started), _live()) == (1, 1)


def test_an_inspection_that_refuses_at_the_first_look_is_made_again_at_the_next_sync(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, run: Run
) -> None:
    """Only ``project.not_opened`` is taken as no project: a refusal of another code says nothing, and the next
    ordinary ``sync`` looks again."""
    monkeypatch.setattr(server_autosave, "INTERVAL_SECONDS", SLOW)
    folder = project(tmp_path / "lamp")
    repair = _unreadable(folder)
    autosave = run.make(_session(folder))

    autosave.sync()
    refused = list(run.started)
    repair()
    autosave.sync()

    assert (refused, len(run.started)) == ([], 1)


@pytest.mark.parametrize("running", [False, True])
def test_a_bound_folder_that_resolves_to_another_project_starts_and_replaces_nothing(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, run: Run, running: bool
) -> None:
    """The bound folder was moved, and a symlink to another opened project put at its path. ``project.open`` is
    refused for it, and the sync after it drafts nothing there: no autosaver starts for the other project, and one
    that runs is left."""
    monkeypatch.setattr(server_autosave, "INTERVAL_SECONDS", SLOW)
    other = project(tmp_path / "other")
    bound = project(tmp_path / "bound")
    autosave = run.make(_session(bound))
    if running:
        autosave.sync()
    bound.rename(tmp_path / "bound-moved")
    bound.symlink_to(other, target_is_directory=True)

    autosave.sync(opened=True)

    assert (len(run.started), drafts(other)) == (1 if running else 0, {})


def test_nothing_starts_after_stop(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, run: Run) -> None:
    monkeypatch.setattr(server_autosave, "INTERVAL_SECONDS", SLOW)
    autosave = run.make(_session(project(tmp_path / "lamp")))
    autosave.sync()

    autosave.stop()
    autosave.stop()
    autosave.sync(opened=True)

    assert len(run.started) == 1


def test_a_failing_autosaver_is_logged_never_raised_and_started_again_at_the_next_sync(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture, run: Run
) -> None:
    """A pass that raises ends its thread. The server logs the error's type alone, its text may hold a path, and the
    next call's ``sync`` starts another."""
    monkeypatch.setattr(server_autosave, "INTERVAL_SECONDS", FAST)

    def failing(_opened: object) -> None:
        raise OSError("/a/path/that/must/not/be/logged")

    monkeypatch.setattr(core_autosave, "take_draft", failing)
    folder = project(tmp_path / "lamp")
    autosave = run.make(_session(folder))
    with caplog.at_level(logging.WARNING, logger="benchhand.server"):
        autosave.sync()
        until(lambda: _live() == 0, "the failing autosaver never ended")
        autosave.sync()
        until(lambda: len(run.started) == 2 and _live() == 0, "the next sync never started another")
        autosave.stop()

    assert [record.getMessage() for record in caplog.records] == ["the autosaver ended: OSError"] * 2


def test_a_finding_that_is_not_a_wait_is_logged_once_for_each_change_of_code(
    caplog: pytest.LogCaptureFixture,
) -> None:
    """A pass's own finding, and a warning a draft taken carries (retention's ``gc.root_unreadable``), are logged by
    code alone, each when it appears after a pass without it."""
    passes = _Passes()

    def finding(code: str) -> Finding:
        return Finding(code=code, severity=Severity.error, subject="project", message="holds /a/path")

    def drafted_with(*codes: str) -> Drafted:
        return Drafted(None, Oid(raw=bytes(20)), findings=tuple(finding(code) for code in codes))

    with caplog.at_level(logging.WARNING, logger="benchhand.server"):
        passes(finding("write.interrupted"))
        passes(finding("storage.busy"))
        passes(finding("save.files_changing"))
        passes(finding("save.files_changing"))
        passes(finding("storage.busy"))
        passes(finding("save.files_changing"))
        passes(drafted_with("gc.root_unreadable"))
        passes(drafted_with("gc.root_unreadable", "save.files_changing"))
        passes(drafted_with())

    assert [record.getMessage() for record in caplog.records] == [
        "the autosaver's pass gave save.files_changing",
        "the autosaver's pass gave save.files_changing",
        "the autosaver's pass gave gc.root_unreadable",
        "the autosaver's pass gave save.files_changing",
    ]


class Clock:
    """A monotonic clock that moves only when the test moves it."""

    def __init__(self) -> None:
        self.now = T

    def __call__(self) -> float:
        return self.now


def test_the_exit_is_requested_at_the_deadline_while_the_autosaver_cleanup_is_still_held(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, run: Run
) -> None:
    """The autosaver's pass is held, so its stop can't return. The shutdown's clock passes the exit deadline, and the
    exit is requested before the pass is released: the stop is a step of cleanup, not a wait of the exit. Its join
    timeout, injected, is past the watchdog, so an exit that waited for the stop would fail the wait."""
    monkeypatch.setattr(server_autosave, "INTERVAL_SECONDS", FAST)
    run.hold()
    autosave = run.make(_session(project(tmp_path / "lamp")), join_timeout=2 * WATCHDOG_S)
    autosave.sync()
    assert run.entered.wait(WATCHDOG_S), "the autosaver's pass was never reached"
    clock, exited = Clock(), threading.Event()
    lifecycle = Lifecycle(0, [("autosave", autosave.stop)], exit=lambda _status: exited.set(), clock=clock)
    lifecycle.start()

    lifecycle.end_of_input()
    until(lambda: lifecycle.exit_deadline is not None, "the shutdown never fixed its exit deadline")
    clock.now = T + STOP_ALLOWANCE_S
    requested = exited.wait(WATCHDOG_S)
    held = not run.release.is_set()
    run.release.set()
    until(lambda: _live() == 0, "the autosaver never ended once released")

    assert (requested, held) == (True, True)


def test_a_server_bound_at_its_start_drafts_before_any_request(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, run: Run
) -> None:
    """``benchhand mcp --project`` binds at the start: its autosaver starts then, not at the first notification or
    call."""
    monkeypatch.setattr(server_autosave, "INTERVAL_SECONDS", SLOW)
    folder = project(tmp_path / "lamp")
    user = tmp_path / "user-config"
    user.mkdir()
    host = Host(
        cwd=tmp_path,
        user_config_dir=user,
        home=tmp_path,
        package_dir=Path(benchhand_core.__file__).parent,
        flag_provider=file_provider,
        environ={"BENCHHAND_STATE_DIR": str(tmp_path / "state"), "PATH": os.environ.get("PATH", "")},
    )
    edge = build_edge(folder, host, server=True)
    in_read, in_write = os.pipe()
    stdin = os.fdopen(in_write, "wb")
    served = threading.Thread(
        target=lambda: serve_module.serve(
            edge,
            stdin=os.fdopen(in_read, "rb"),
            stdout=anyio.wrap_file(open(os.devnull, "w")),  # noqa: SIM115, PTH123 - closed with the server
        ),
        daemon=True,
    )
    served.start()
    try:
        until(lambda: len(run.started) == 1, "the server never started its autosaver")
    finally:
        stdin.close()
        served.join(WATCHDOG_S)
        edge.close()

    assert not served.is_alive()
