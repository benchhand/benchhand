# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""``benchhand replay --resume|--abort`` through the chain (design-v8.7 §5 Write plans, §14 M2.2a; bead bhn-y0fx9):
a write plan killed at a named point is finished by the command, in either direction, and the core's
``write.interrupted`` names that command.

Each test forks a child that runs a restore's plan over ``part.toml`` and stops it with ``SIGKILL`` at a pause point,
so the folder is what a real kill leaves; the command then runs in this process."""

from __future__ import annotations

import contextlib
import errno
import json
import os
import signal
import subprocess
import time
from collections.abc import Callable, Iterator
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import pygit2
import pytest
from benchhand.cli import main
from benchhand_contracts import violations
from benchhand_contracts.models.store.intent_schema import PlanKind
from benchhand_core.project import plan, refs
from benchhand_core.project.open import Opened, open_project
from benchhand_core.project.pause import PAUSE_AT, PAUSE_DIR, signal_file
from benchhand_core.project.plan import Plan, PlanStep, begin_plan, interrupted
from benchhand_core.project.plan_records import PlanSite, result_ref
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
    return _planned_at(folder)


def _planned_at(folder: Path) -> Planned:
    """Open ``folder`` as a new project, put ``part.toml`` there with OLD and plan its restore to NEW."""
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
    _killed_in(planned.folder.parent / "pauses", point, lambda: begin_plan(planned.site, planned.plan))


def _killed_in(pauses: Path, point: str, run: Callable[[], object]) -> None:
    """Call ``run`` in a forked child, stop the child with SIGKILL when it reaches the pause point ``point``."""
    pauses.mkdir()
    pid = os.fork()
    if pid == 0:
        try:
            os.environ[PAUSE_DIR], os.environ[PAUSE_AT] = str(pauses), point
            run()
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


def _git(folder: Path, *args: str) -> str:
    """Run git in ``folder`` with no user or system configuration; a failure raises."""
    env = {key: value for key, value in os.environ.items() if not key.startswith("GIT_")}
    env.update(GIT_CONFIG_GLOBAL=os.devnull, GIT_CONFIG_NOSYSTEM="1")
    identity = ("-c", "user.name=Test", "-c", "user.email=test@example.invalid", "-c", "commit.gpgsign=false")
    done = subprocess.run(
        ["git", "-C", str(folder), *identity, *args], capture_output=True, text=True, check=True, env=env
    )
    return done.stdout.strip()


def _tree(folder: Path) -> dict[str, bytes]:
    """Every file below ``folder`` but git's own, by its relative path, with its bytes."""
    return {
        path.relative_to(folder).as_posix(): path.read_bytes()
        for path in sorted(folder.rglob("*"))
        if path.is_file() and ".git" not in path.relative_to(folder).parts
    }


def test_replay_refuses_a_worktree_replaced_while_waiting_for_the_lock(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    """A restore interrupted in linked worktree A; while the replay waits for the project lock, A is moved away and
    a new worktree B, whose part.toml holds the plan's start bytes, is added at A's old path. Under the lock the
    replay finds the folder in another worktree: ``project.stale_open``, with neither B's files nor A's files, head
    and intent changed."""
    root = tmp_path / "repo"
    root.mkdir()
    _git(root, "init", "-q")
    (root / "README").write_bytes(b"repo\n")
    _git(root, "add", "README")
    _git(root, "commit", "-q", "-m", "init")
    linked, moved = tmp_path / "a", tmp_path / "a-moved"
    _git(root, "worktree", "add", "-q", "--detach", str(linked))
    planned = _planned_at(linked)
    _killed_at(planned, f"displaced({PART})")
    assert not (linked / PART).exists() and planned.intent_exists()
    seen: dict[str, object] = {}
    locked = plan.hold_store_lock

    @contextlib.contextmanager
    def replaced_then_locked(common_dir: Path, project_id: str) -> Iterator[None]:
        _git(root, "worktree", "move", str(linked), str(moved))
        _git(root, "worktree", "add", "-q", "--detach", str(linked))
        (linked / PART).write_bytes(OLD)
        seen.update(b=_tree(linked), a=_tree(moved))
        with locked(common_dir, project_id):
            yield

    monkeypatch.setattr(plan, "hold_store_lock", replaced_then_locked)

    code, refused = _run(["replay", "--resume", "--project", str(linked), "--json"], capsys)

    assert (code, refused["status"], _codes(refused)) == (1, "error", ["project.stale_open"])
    assert (_tree(linked), _tree(moved)) == (seen["b"], seen["a"])
    assert (linked / PART).read_bytes() == OLD and not (moved / PART).exists()
    assert (planned.head(), planned.intent_exists()) == (planned.start, True)


def test_resume_does_not_touch_paths_until_the_intent_b2_succeeds(
    planned: Planned, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    """The intent's B2 fails after its ref was created, so the restore stops with the intent visible and no path
    run. A resume syncs the intent before it moves any path (design-v8.7 §5: the intent, its B2, then the paths):
    while that sync fails it is ``store.sync_failed`` and nothing moves; once it holds, the sync comes before the
    first displacement and the plan reaches its target."""
    store = planned.site.store
    intent = planned.site.state.ref("intent")
    loose = store.common_dir.joinpath(*intent.split("/"))
    real_sync_file, real_sync_found, real_displace = refs.sync_file, refs._sync_ref_file, plan.displace_record

    def injected() -> OSError:
        return OSError(errno.EIO, "Input/output error")

    def sync_file_fails(path: Path) -> None:
        if path == loose:
            raise injected()
        real_sync_file(path)

    def sync_found_fails(fd: int, path: Path) -> None:
        if path == loose:
            raise injected()
        real_sync_found(fd, path)

    with monkeypatch.context() as patched:
        patched.setattr(refs, "sync_file", sync_file_fails)
        with pytest.raises(refs.RefSyncError):
            begin_plan(planned.site, planned.plan)
    assert planned.intent_exists() and (planned.folder / PART).read_bytes() == OLD

    with monkeypatch.context() as patched:
        patched.setattr(refs, "_sync_ref_file", sync_found_fails)
        code, failed = _run(["replay", "--resume", "--project", str(planned.folder), "--json"], capsys)

    assert (code, failed["status"], _codes(failed)) == (1, "error", ["store.sync_failed"])
    assert (planned.folder / PART).read_bytes() == OLD
    assert (planned.head(), planned.intent_exists()) == (planned.start, True)
    assert store.repo.references.get(result_ref(planned.site, planned.plan.op_id)) is None
    recovered = planned.folder / ".benchhand" / "recovered"
    assert not recovered.exists() or not any(recovered.iterdir())

    events: list[str] = []

    def recording(fd: int, path: Path) -> None:
        real_sync_found(fd, path)
        events.append("intent synced" if path == loose else "synced")

    def displacing(*args: Any) -> Any:
        events.append("displaced")
        return real_displace(*args)

    monkeypatch.setattr(refs, "_sync_ref_file", recording)
    monkeypatch.setattr(plan, "displace_record", displacing)
    code, resumed = _run(["replay", "--resume", "--project", str(planned.folder), "--json"], capsys)

    assert (code, resumed["payload"]) == (0, {"direction": "resume", "finished": True, "to": planned.goal})
    assert "intent synced" in events and events.index("intent synced") < events.index("displaced")
    assert (planned.folder / PART).read_bytes() == NEW
    assert (planned.head(), planned.intent_exists()) == (planned.goal, False)


@pytest.mark.parametrize("switched", [False, True], ids=["same-checkout", "checkout-changed"])
def test_abort_killed_after_recording_its_result_can_be_finished_only_as_abort(
    planned: Planned, capsys: pytest.CaptureFixture[str], switched: bool
) -> None:
    """A restore killed after its install, then a ``benchhand replay --abort`` killed at its own
    ``result.created``: the stored reply says "back to D". ``--resume`` is ``write.result_recorded`` and changes
    nothing, never a success that reached T, and a second ``--abort`` finishes back at D. With git switched to
    another branch before the first abort, the same holds, since abort always runs."""
    _killed_at(planned, f"installed({PART})")
    assert (planned.folder / PART).read_bytes() == NEW
    if switched:
        _git(planned.folder, "symbolic-ref", "HEAD", "refs/heads/elsewhere")
    folder = str(planned.folder)
    _killed_in(
        planned.folder.parent / "abort-pauses",
        "result.created",
        lambda: main(["replay", "--abort", "--project", folder]),
    )
    assert (planned.folder / PART).read_bytes() == OLD
    assert (planned.head(), planned.intent_exists()) == (planned.start, True)

    code, refused = _run(["replay", "--resume", "--project", folder, "--json"], capsys)

    assert (code, refused["status"], _codes(refused)) == (1, "error", ["write.result_recorded"])
    assert (planned.folder / PART).read_bytes() == OLD
    assert (planned.head(), planned.intent_exists()) == (planned.start, True)
    code, aborted = _run(["replay", "--abort", "--project", folder, "--json"], capsys)
    assert (code, aborted["status"]) == (0, "ok")
    assert aborted["payload"] == {"direction": "abort", "finished": True, "to": planned.start}
    assert (planned.head(), planned.intent_exists()) == (planned.start, False)
    assert (planned.folder / PART).read_bytes() == OLD


@pytest.mark.parametrize(
    ("payload", "valid"),
    [
        ({"direction": "resume", "finished": True, "to": "2" * 40}, True),
        ({"direction": "abort", "finished": False, "to": None}, True),
        ({"direction": "resume", "finished": True, "to": None}, False),
        ({"direction": "abort", "finished": False, "to": "2" * 40}, False),
    ],
    ids=["finished", "stopped", "finished-with-no-commit", "stopped-with-a-commit"],
)
def test_the_replay_payload_names_a_commit_exactly_when_the_plan_finished(
    payload: dict[str, object], valid: bool
) -> None:
    assert (not violations("https://benchhand.dev/contracts/store/replay.schema.json", payload)) is valid
