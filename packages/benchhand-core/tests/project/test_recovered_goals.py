# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The goal names a link install keeps, in ``recovered list`` and ``clear`` (design-v8.7 §5 Write plans, Completion;
bead bhn-gp6tx.2) [FI-1, FI-2].

On a file system with no no-replace rename each install keeps its goal's other name as ``kept-<ulid>/<path>``.
``list`` reads only the one expected name in each goal folder and skips anything else with
``recovered.goal_skipped``, which ``clear`` leaves; it tells a goal the path holds from one a kill stopped before
its link; and it takes a legacy ``goal-<ulid>/<base name>`` one's path from its plan's records. ``clear`` deletes
through the plan folder's descriptor, so a plan folder swapped for a link after it was listed sends no deletion
there."""

from __future__ import annotations

import os
import shutil
import signal
from pathlib import Path

import pytest
from benchhand_core.project.faults import fault_hook
from benchhand_core.project.onepath import OnePathWrite, sha256_of, write_one_path
from benchhand_core.project.open import Opened, open_project
from benchhand_core.project.plan import Replayed, begin_plan
from benchhand_core.project.recovered import Recovered, clear_slots, list_slots
from benchhand_core.project.slots import GOAL_DEPTH
from benchhand_core.project.store import new_ulid
from benchhand_core.storage import atomic
from benchhand_core.storage.lock import hold_store_lock
from git_support import plain_git, snapshot

from .plan_support import EA, A, B, site_at, two_paths

pytestmark = [
    pytest.mark.usefixtures(plain_git.__name__),
    # The child of a fork runs only code the test process has already imported, and xdist's threads hold no lock
    # it takes, so the fork warning of a multi-threaded process doesn't apply.
    pytest.mark.filterwarnings("ignore:This process .* is multi-threaded:DeprecationWarning"),
]

NEW = b'name = "new"\n'


@pytest.fixture
def linked(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> tuple[Path, str]:
    """The two-path project whose plan ran with no no-replace rename: both paths in slots, each goal kept beside
    them. Returns the folder and the plan's id."""
    fixture = two_paths(tmp_path)
    monkeypatch.setattr(atomic, "_load_rename_new", lambda: None)
    done = begin_plan(site_at(fixture.folder), fixture.plan)
    assert isinstance(done, Replayed) and done.finished, done
    (plan_dir,) = (fixture.folder / ".benchhand/recovered").iterdir()
    return fixture.folder, plan_dir.name


def _listed(folder: Path) -> Recovered:
    found = list_slots(site_at(folder))
    assert isinstance(found, Recovered), found
    return found


def _damage(goal: Path, how: str, outside: Path) -> None:
    """Fill the new goal folder ``goal`` with something other than one kept file."""
    if how == "link":
        (goal / "parts").mkdir(parents=True)
        (goal / "parts/a.toml").symlink_to(outside)
    elif how == "two names":
        (goal / "parts").mkdir(parents=True)
        (goal / "parts/a.toml").write_bytes(b"one\n")
        (goal / "parts/other.toml").write_bytes(b"two\n")
    elif how == "too deep":
        deep = goal.joinpath(*(["d"] * GOAL_DEPTH))
        deep.mkdir(parents=True)
        (deep / "a.toml").write_bytes(b"deep\n")
    else:  # a legacy goal folder holds its one file, not a folder
        (goal / "parts").mkdir(parents=True)
        (goal / "parts/a.toml").write_bytes(b"legacy\n")


@pytest.mark.parametrize("how", ["link", "two names", "too deep", "legacy folder"])
def test_a_goal_folder_holding_anything_but_its_one_file_is_skipped_by_list_and_left_by_clear(
    linked: tuple[Path, str], tmp_path: Path, how: str
) -> None:
    folder, plan_id = linked
    outside = tmp_path / "outside.toml"
    outside.write_bytes(b"not benchhand's\n")
    prefix = "goal-" if how == "legacy folder" else "kept-"
    goal = folder / ".benchhand/recovered" / plan_id / f"{prefix}{new_ulid()}"
    _damage(goal, how, outside)
    shown = goal.relative_to(folder).as_posix()
    before = snapshot(goal)

    listed = _listed(folder)
    cleared = clear_slots(site_at(folder), plan_id)

    assert [(finding.code, finding.path) for finding in listed.skipped] == [("recovered.goal_skipped", shown)]
    assert sorted(report.path or "" for report in listed.slots.goals_kept) == sorted([A, B])
    assert isinstance(cleared, Recovered)
    assert [(finding.code, finding.path) for finding in cleared.skipped] == [
        ("recovered.goal_skipped", shown)
    ]
    assert cleared.slots.goals_kept == listed.slots.goals_kept
    assert len(cleared.slots.slots) == 2
    assert sorted(path.name for path in goal.parent.iterdir()) == [goal.name]
    assert snapshot(goal) == before
    assert outside.read_bytes() == b"not benchhand's\n"


def _killed_before_the_link(folder: Path, path: str, start: bytes) -> None:
    """A one-path write of NEW over ``start`` at ``path`` with no no-replace rename, in a forked child that stops
    itself with SIGKILL as it links the kept goal to ``path``."""
    site = site_at(folder)
    pid = os.fork()
    if pid == 0:
        real = os.link

        def link(source: object, target: object, *args: object, **kwargs: object) -> None:
            if "dst_dir_fd" in kwargs and str(target) == Path(path).name:  # the install, by its folder's fd
                os.kill(os.getpid(), signal.SIGKILL)
            real(source, target, *args, **kwargs)  # type: ignore[arg-type]

        try:
            os.link = link  # type: ignore[assignment]
            with hold_store_lock(site.store.common_dir, site.project_id):
                write_one_path(folder, OnePathWrite(path, sha256_of(start), NEW))
        finally:
            os._exit(1)
    _, status = os.waitpid(pid, 0)
    assert os.WIFSIGNALED(status) and os.WTERMSIG(status) == signal.SIGKILL, status


def test_a_goal_a_kill_stopped_before_its_link_is_staged_and_one_its_path_holds_is_installed(
    linked: tuple[Path, str],
) -> None:
    folder, _ = linked
    _killed_before_the_link(folder, A, (folder / A).read_bytes())

    pending = _listed(folder).slots.goals_kept
    assert isinstance(open_project(folder), Opened)  # the open rolls the killed write back
    reopened = _listed(folder).slots.goals_kept

    # While the write is pending its path is empty, so the first plan's goal of it isn't there either.
    assert sorted((goal.path, goal.state.value) for goal in pending) == sorted(
        [(A, "staged"), (A, "staged"), (B, "installed")]
    )
    assert sorted((goal.path, goal.state.value) for goal in reopened) == sorted(
        [(A, "installed"), (A, "staged"), (B, "installed")]
    )
    (staged,) = [goal for goal in reopened if goal.state.value == "staged"]
    assert ((folder / staged.file).read_bytes(), staged.size) == (NEW, len(NEW))


def test_a_legacy_goal_takes_its_path_from_its_plan_s_slot_records_and_is_unknown_without_them(
    linked: tuple[Path, str],
) -> None:
    """A one-path write before bead bhn-gp6tx.2 kept ``goal-<ulid>/<base name>``: the slot record of its plan names
    the path, and a plan with no record leaves it unknown."""
    folder, plan_id = linked
    recovered = folder / ".benchhand/recovered"
    (kept,) = [goal for goal in _listed(folder).slots.goals_kept if goal.path == A]
    legacy = recovered / plan_id / f"goal-{new_ulid()}"
    legacy.mkdir()
    os.rename(folder / kept.file, legacy / "a.toml")
    shutil.rmtree((folder / kept.file).parents[1])
    alone = recovered / new_ulid() / f"goal-{new_ulid()}"
    alone.mkdir(parents=True)
    (alone / "c.toml").write_bytes(EA)

    goals = _listed(folder).slots.goals_kept

    assert sorted(((goal.path or ""), goal.file, goal.state.value) for goal in goals) == sorted(
        [
            (A, (legacy / "a.toml").relative_to(folder).as_posix(), "installed"),
            (B, next(goal.file for goal in goals if goal.path == B), "installed"),
            ("", (alone / "c.toml").relative_to(folder).as_posix(), "staged"),
        ]
    )


def test_a_plan_folder_swapped_for_a_link_after_clear_listed_it_sends_no_deletion_there(
    linked: tuple[Path, str], tmp_path: Path
) -> None:
    """The plan's folder moves away and a link to a copy of it takes its name once clear has listed it: clear
    deletes through the folder it opened, and the copy the link names is untouched."""
    folder, plan_id = linked
    plan_dir = folder / ".benchhand/recovered" / plan_id
    other = tmp_path / "other"
    shutil.copytree(plan_dir, other, symlinks=True)
    before = snapshot(other)
    moved = folder / ".benchhand/moved"

    def swap(point: str) -> None:
        if point == "slots.listed" and not plan_dir.is_symlink():
            os.rename(plan_dir, moved)
            plan_dir.symlink_to(other, target_is_directory=True)

    with fault_hook(swap):
        cleared = clear_slots(site_at(folder), plan_id)

    assert plan_dir.is_symlink()
    assert snapshot(other) == before
    assert isinstance(cleared, Recovered) and (len(cleared.slots.slots), len(cleared.slots.goals_kept)) == (
        2,
        2,
    )
    assert list(moved.iterdir()) == []
