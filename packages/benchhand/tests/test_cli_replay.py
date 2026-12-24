# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""``benchhand replay --resume|--abort`` through the chain (design-v8.7 §5 Write plans, §14 M2.2a; bead bhn-y0fx9):
a write plan killed at a named point is finished by the command, in either direction, and the core's
``write.interrupted`` names that command.

Each test forks a child that runs a restore's plan over ``part.toml`` and stops it with ``SIGKILL`` at a pause point,
so the folder is what a real kill leaves; the command then runs in this process."""

from __future__ import annotations

import json
import os
import signal
import time
from dataclasses import dataclass
from pathlib import Path

import pygit2
import pytest
from benchhand.cli import main
from benchhand_contracts.models.store.intent_schema import PlanKind
from benchhand_core.project.open import Opened, open_project
from benchhand_core.project.pause import PAUSE_AT, PAUSE_DIR, signal_file
from benchhand_core.project.plan import Plan, PlanStep, begin_plan, interrupted
from benchhand_core.project.plan_records import PlanSite
from benchhand_core.project.refs import WorktreeState, create_ref
from benchhand_core.project.store import Store, find_store, new_ulid

OLD, NEW = b"old = 1\n", b"new = 2\n"
PART = "part.toml"
# The child of a fork runs only code the test process has already imported.
pytestmark = pytest.mark.filterwarnings("ignore:This process .* is multi-threaded:DeprecationWarning")


@dataclass(frozen=True)
class Planned:
    """A project whose restore plan from ``start`` to ``goal`` has not run yet."""

    site: PlanSite
    plan: Plan
    start: str
    goal: str

    @property
    def folder(self) -> Path:
        return self.site.folder

    def head(self) -> str | None:
        reference = self.site.store.repo.references.get(self.site.state.ref("head"))
        return None if reference is None else str(reference.target)

    def intent_exists(self) -> bool:
        return self.site.store.repo.references.get(self.site.state.ref("intent")) is not None


def _commit(repo: pygit2.Repository, data: bytes) -> pygit2.Oid:
    index = pygit2.Index()
    index.add(pygit2.IndexEntry(PART, repo.create_blob(data), pygit2.enums.FileMode.BLOB))
    signature = pygit2.Signature("Test", "test@example.invalid", 1767225600, 0)
    return repo.create_commit(None, signature, signature, "draft", index.write_tree(repo), [])


@pytest.fixture
def planned(tmp_path: Path) -> Planned:
    folder = tmp_path / "project"
    folder.mkdir()
    opened = open_project(folder, init=True)
    assert isinstance(opened, Opened)
    store = find_store(opened.folder)
    assert isinstance(store, Store)
    site = PlanSite(
        store, WorktreeState(opened.project_id, opened.worktree_id), opened.folder, opened.project_path
    )
    (opened.folder / PART).write_bytes(OLD)
    start, goal = _commit(store.repo, OLD), _commit(store.repo, NEW)
    create_ref(store, site.state.ref("head"), start)
    step = PlanStep(PART, pygit2.hash(OLD), pygit2.hash(NEW), 0o644, 0o644)
    plan = Plan(PlanKind.restore, new_ulid(), start, goal, [step])
    return Planned(site, plan, str(start), str(goal))


def _killed_at(planned: Planned, point: str) -> None:
    """Run the plan in a forked child, stop the child with SIGKILL when it reaches the pause point ``point``."""
    pauses = planned.folder.parent / "pauses"
    pauses.mkdir()
    pid = os.fork()
    if pid == 0:
        try:
            os.environ[PAUSE_DIR], os.environ[PAUSE_AT] = str(pauses), point
            begin_plan(planned.site, planned.plan)
        finally:
            os._exit(1)
    ready = signal_file(pauses, point, "ready")
    for _ in range(2000):
        if ready.exists():
            break
        time.sleep(0.005)
    os.kill(pid, signal.SIGKILL)
    _, status = os.waitpid(pid, 0)
    assert ready.exists() and os.WIFSIGNALED(status) and os.WTERMSIG(status) == signal.SIGKILL, status


def _run(args: list[str], capsys: pytest.CaptureFixture[str]) -> tuple[int, dict[str, object]]:
    code = 0
    try:
        main(args)
    except SystemExit as leave:
        code = leave.code if isinstance(leave.code, int) else 1
    return code, json.loads(capsys.readouterr().out)


def _codes(envelope: dict[str, object]) -> list[str]:
    findings = envelope["findings"]
    assert isinstance(findings, list)
    return [finding["code"] for finding in findings]


def test_resume_finishes_a_restore_killed_at_result_created_with_the_head_at_the_goal_and_no_intent(
    planned: Planned, capsys: pytest.CaptureFixture[str]
) -> None:
    _killed_at(planned, "result.created")
    assert (planned.head(), planned.intent_exists()) == (planned.start, True)

    code, replayed = _run(["replay", "--resume", "--project", str(planned.folder), "--json"], capsys)

    assert (code, replayed["status"]) == (0, "ok")
    assert replayed["payload"] == {"direction": "resume", "finished": True, "to": planned.goal}
    assert (planned.head(), planned.intent_exists()) == (planned.goal, False)
    assert (planned.folder / PART).read_bytes() == NEW


def test_abort_is_refused_after_the_restore_stored_its_result_and_changes_nothing(
    planned: Planned, capsys: pytest.CaptureFixture[str]
) -> None:
    """C-18: the stored reply says "to T", so an abort would make it untrue; resume still finishes."""
    _killed_at(planned, "result.created")

    code, refused = _run(["replay", "--abort", "--project", str(planned.folder), "--json"], capsys)

    assert (code, refused["status"], _codes(refused)) == (1, "error", ["write.result_recorded"])
    assert (planned.head(), planned.intent_exists()) == (planned.start, True)
    code, resumed = _run(["replay", "--resume", "--project", str(planned.folder), "--json"], capsys)
    assert (code, resumed["status"]) == (0, "ok")
    assert (planned.head(), planned.intent_exists()) == (planned.goal, False)


def test_abort_goes_back_on_a_restore_killed_after_its_first_path_with_the_head_at_the_start_and_no_intent(
    planned: Planned, capsys: pytest.CaptureFixture[str]
) -> None:
    _killed_at(planned, f"displaced({PART})")
    assert not (planned.folder / PART).exists()

    code, replayed = _run(["replay", "--abort", "--project", str(planned.folder), "--json"], capsys)

    assert (code, replayed["status"]) == (0, "ok")
    assert replayed["payload"] == {"direction": "abort", "finished": True, "to": planned.start}
    assert (planned.head(), planned.intent_exists()) == (planned.start, False)
    assert (planned.folder / PART).read_bytes() == OLD


def test_write_interrupted_names_the_replay_command_that_finishes_it(planned: Planned) -> None:
    _killed_at(planned, f"displaced({PART})")

    finding = interrupted(planned.site)

    assert finding is not None and finding.code == "write.interrupted"
    assert "`benchhand replay --resume`" in finding.message
    assert "`benchhand replay --abort`" in finding.message


def test_replay_with_no_interrupted_plan_is_refused(
    planned: Planned, capsys: pytest.CaptureFixture[str]
) -> None:
    code, refused = _run(["replay", "--resume", "--project", str(planned.folder), "--json"], capsys)

    assert (code, refused["status"], _codes(refused)) == (1, "error", ["write.not_interrupted"])


def test_resume_stopped_by_an_editors_file_keeps_the_intent_and_is_an_error_that_names_the_conflict(
    planned: Planned, capsys: pytest.CaptureFixture[str]
) -> None:
    """An editor wrote ``part.toml`` after the kill took it away: the replay keeps those bytes and the plan stays
    interrupted, so the call is not ok and says the plan did not finish."""
    _killed_at(planned, f"displaced({PART})")
    (planned.folder / PART).write_bytes(b"editor = 3\n")

    code, stopped = _run(["replay", "--resume", "--project", str(planned.folder), "--json"], capsys)

    assert (code, stopped["status"], "write.conflict" in _codes(stopped)) == (1, "error", True)
    assert stopped["payload"] == {"direction": "resume", "finished": False, "to": None}
    assert (planned.head(), planned.intent_exists()) == (planned.start, True)
    assert (planned.folder / PART).read_bytes() == b"editor = 3\n"
