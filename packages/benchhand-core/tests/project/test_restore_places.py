# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""An interrupted restore and the places a project can be opened from: another worktree, a copy of the folder and a
moved folder (design-v8.7 §1 Project location, §5 Restore; bead bhn-gp6tx.11, moved from M5.4) [E13, V7-15].

The intent is common worktree state under ``<P>/wt/<wtid>/``, so opening worktree B and running ``git gc
--prune=now`` there leaves A's restore to finish. A sibling copy of the folder in the same worktree is
``project.moved`` and leaves the intent alone; ``new_id`` makes it a project of its own, and ``relocate`` waits for
the pending work with ``project.pending_work``. A restore whose worktree another one replaced while it waited for the
lock writes nothing, and a replay in another folder than the intent names moves nothing. ``new_id`` is only for a
copy, under the original's lock too, with a symlink at the recorded path taken for the folder it points to, and
``relocate`` moves the location only once the folder it was called on is checked again just before the move, and
never while the recorded folder may still hold the project."""

from __future__ import annotations

import contextlib
import os
import shutil
from collections.abc import Iterator
from pathlib import Path

import pytest
from benchhand_contracts import Finding
from benchhand_core.project import open as opening
from benchhand_core.project import restore
from benchhand_core.project.faults import fault_hook
from benchhand_core.project.open import Opened, Refused, open_project
from benchhand_core.project.plan import ABORT, RESUME, Replayed, replay
from benchhand_core.project.plan_records import PlanSite
from benchhand_core.project.restore import restore_version
from benchhand_core.project.ulid import new_ulid
from git_support import git, plain_git_env, refs, snapshot

from .plan_support import head, intent_exists, site_at
from .restore_support import (
    TA,
    TB,
    A,
    B,
    Restorable,
    build,
    clone,
    files,
    inodes,
    killed_at,
    project,
    template,
)

__all__ = ["project", "template"]  # the fixtures

_TARGET = {A: TA, B: TB}


@pytest.fixture(scope="module")
def nested(tmp_path_factory: pytest.TempPathFactory) -> Iterator[Restorable]:
    with pytest.MonkeyPatch.context() as patch:
        plain_git_env(patch)
        yield build(tmp_path_factory.mktemp("nested"), subfolder="hw/bracket")


@pytest.fixture
def subfolder(nested: Restorable, tmp_path: Path) -> Restorable:
    """The project at ``hw/bracket`` in its repository, interrupted after its first path."""
    project = clone(nested, tmp_path / "project")
    killed_at(project, f"displaced({A})")
    return project


def _refused(outcome: Opened | Refused, code: str) -> None:
    assert isinstance(outcome, Refused) and outcome.finding.code == code, outcome


def _resumed(project: Restorable) -> None:
    outcome = replay(site_at(project.folder), RESUME)
    assert isinstance(outcome, Replayed) and outcome.finished, outcome
    assert (files(project.folder), head(project.folder), intent_exists(project.folder)) == (
        _TARGET,
        project.t,
        False,
    )


def _source(folder: Path) -> dict[str, str]:
    return {path: digest for path, digest in snapshot(folder).items() if not path.startswith(".git")}


def test_e13_an_interrupted_restore_survives_opening_worktree_b_and_its_gc_and_then_resumes(
    project: Restorable,
) -> None:
    killed_at(project, f"displaced({A})")
    root = project.world.root
    worktree_b = root.parent / "b"
    git(root, "worktree", "add", "-q", "-b", "b", str(worktree_b))
    intent = [line for line in refs(root) if "/intent " in line]
    assert len(intent) == 1
    before = _source(project.folder)

    assert isinstance(open_project(worktree_b), Opened)
    assert ([line for line in refs(root) if "/intent " in line], _source(project.folder)) == (intent, before)
    git(worktree_b, "gc", "-q", "--prune=now")

    _resumed(project)


def test_a_sibling_copy_of_an_interrupted_project_is_project_moved_and_leaves_the_intent(
    subfolder: Restorable,
) -> None:
    copy = shutil.copytree(subfolder.folder, subfolder.folder.parent / "copy", symlinks=True)
    before = refs(subfolder.world.root)

    _refused(open_project(copy), "project.moved")

    assert refs(subfolder.world.root) == before
    assert intent_exists(subfolder.folder)


def test_after_new_id_on_the_copy_the_originals_resume_completes(subfolder: Restorable) -> None:
    copy = shutil.copytree(subfolder.folder, subfolder.folder.parent / "copy", symlinks=True)

    renamed = open_project(copy, new_id=True, adopt_repository=True)

    assert isinstance(renamed, Opened) and renamed.project_id != subfolder.open().project_id
    _resumed(subfolder)


def test_relocate_while_the_intent_exists_is_pending_work_and_changes_no_ref(subfolder: Restorable) -> None:
    copy = shutil.copytree(subfolder.folder, subfolder.folder.parent / "copy", symlinks=True)
    before = refs(subfolder.world.root)

    _refused(open_project(copy, relocate=True), "project.pending_work")

    assert refs(subfolder.world.root) == before


def test_new_id_in_the_folder_whose_restore_is_pending_is_pending_work(subfolder: Restorable) -> None:
    before = snapshot(subfolder.world.root)

    _refused(open_project(subfolder.folder, new_id=True), "project.pending_work")

    assert snapshot(subfolder.world.root) == before


def test_relocate_of_a_moved_folder_records_it_and_a_copy_left_behind_is_still_project_moved(
    nested: Restorable, tmp_path: Path
) -> None:
    project = clone(nested, tmp_path / "project")
    moved = project.folder.parent / "moved"
    os.rename(project.folder, moved)
    _refused(open_project(moved), "project.moved")

    relocated = open_project(moved, relocate=True)

    assert isinstance(relocated, Opened) and relocated.project_path == "hw/moved"
    assert isinstance(open_project(moved), Opened)
    copy = shutil.copytree(moved, project.folder, symlinks=True)
    _refused(open_project(copy, relocate=True), "project.moved")


def _locations(root: Path) -> list[str]:
    return [line for line in refs(root) if line.split()[0].endswith("/location")]


def test_restore_refuses_a_worktree_replaced_while_waiting_for_lock(
    project: Restorable, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    root = project.world.root
    linked = tmp_path / "a"
    git(root, "worktree", "add", "-q", "--detach", str(linked))
    opened = open_project(linked)
    assert isinstance(opened, Opened), opened
    seen: dict[str, object] = {}
    locked = restore.hold_store_lock

    @contextlib.contextmanager
    def replaced_then_locked(common_dir: Path, project_id: str) -> Iterator[None]:
        git(root, "worktree", "move", str(linked), str(tmp_path / "a-moved"))
        git(root, "worktree", "add", "-q", "--detach", str(linked))
        assert isinstance(open_project(linked), Opened)
        (linked / B).write_bytes(b"B's own spec\n")
        seen.update(refs=refs(root), files=files(linked), inodes=inodes(linked))
        with locked(common_dir, project_id):
            yield

    monkeypatch.setattr(restore, "hold_store_lock", replaced_then_locked)

    outcome = restore_version(opened, project.version, new_ulid())

    assert isinstance(outcome, Finding) and outcome.code == "project.stale_open", outcome
    assert (refs(root), files(linked), inodes(linked)) == (seen["refs"], seen["files"], seen["inodes"])


def test_replay_refuses_a_folder_other_than_the_intents_folder(subfolder: Restorable) -> None:
    root = subfolder.world.root
    copy = shutil.copytree(subfolder.folder, subfolder.folder.parent / "copy", symlinks=True)
    site = site_at(subfolder.folder)
    elsewhere = PlanSite(site.store, site.state, copy, "hw/copy")
    before = (refs(root), _source(subfolder.folder), _source(copy))

    for direction in (RESUME, ABORT):
        outcome = replay(elsewhere, direction)
        assert isinstance(outcome, Finding) and outcome.code == "project.moved", outcome

    assert (refs(root), _source(subfolder.folder), _source(copy)) == before
    _resumed(subfolder)


def test_new_id_cannot_strand_a_restore_started_after_its_precheck(project: Restorable) -> None:
    root = project.world.root
    config = (project.folder / "benchhand.toml").read_bytes()
    locations = _locations(root)
    started: list[str] = []

    def restore_meanwhile(point: str) -> None:
        if point == "open.locking" and not started:
            started.append(point)
            killed_at(project, f"displaced({A})")

    with fault_hook(restore_meanwhile):
        outcome = open_project(project.folder, new_id=True)

    assert started  # the check before the lock let it through
    _refused(outcome, "project.pending_work")
    assert ((project.folder / "benchhand.toml").read_bytes(), _locations(root)) == (config, locations)
    _resumed(project)


@pytest.mark.parametrize("alias", [False, True], ids=["moved", "moved with a symlink left at the old path"])
def test_new_id_on_a_moved_folder_while_its_restore_is_pending_is_pending_work(
    subfolder: Restorable, alias: bool
) -> None:
    """The recorded folder is gone, or a symlink to the folder new_id is called on, so that folder is the project
    moved, not a copy: the interrupted restore would lose its project."""
    moved = subfolder.folder.parent / "moved"
    os.rename(subfolder.folder, moved)
    if alias:
        subfolder.folder.symlink_to(moved, target_is_directory=True)
    config = (moved / "benchhand.toml").read_bytes()
    before = (snapshot(subfolder.world.root), refs(subfolder.world.root))

    _refused(open_project(moved, new_id=True, adopt_repository=True), "project.pending_work")

    assert (snapshot(subfolder.world.root), refs(subfolder.world.root)) == before
    assert (moved / "benchhand.toml").read_bytes() == config
    if alias:
        subfolder.folder.unlink()
    os.rename(moved, subfolder.folder)
    _resumed(subfolder)


def test_new_id_on_the_recorded_original_does_not_create_a_second_owner(project: Restorable) -> None:
    project.open()
    before = snapshot(project.world.root)

    _refused(open_project(project.folder, new_id=True), "project.not_a_copy")

    assert snapshot(project.world.root) == before
    assert len(_locations(project.world.root)) == 1


def test_new_id_refuses_another_projects_config_read_at_write_time(
    nested: Restorable, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    project = clone(nested, tmp_path / "project")
    copy = shutil.copytree(project.folder, project.folder.parent / "copy", symlinks=True)
    other = f'[project]\nid = "{new_ulid()}"\ntitle = "Another"\nunits = "mm"\n'.encode()
    settle = opening.settle_pending

    def replaced_then_settled(site: PlanSite) -> object:
        (copy / "benchhand.toml").write_bytes(other)
        return settle(site)

    monkeypatch.setattr(opening, "settle_pending", replaced_then_settled)

    _refused(open_project(copy, new_id=True, adopt_repository=True), "project.changed")

    assert (copy / "benchhand.toml").read_bytes() == other


def test_relocate_does_not_take_over_when_the_original_config_is_invalid(
    nested: Restorable, tmp_path: Path
) -> None:
    project = clone(nested, tmp_path / "project")
    project.open()
    copy = shutil.copytree(project.folder, project.folder.parent / "copy", symlinks=True)
    config = project.folder / "benchhand.toml"
    config.write_text(config.read_text() + "\n[source]\nextra = 5\n")
    before = refs(project.world.root)

    _refused(open_project(copy, relocate=True), "project.moved")

    assert refs(project.world.root) == before


def test_relocate_refusal_leaves_location_at_original(nested: Restorable, tmp_path: Path) -> None:
    project = clone(nested, tmp_path / "project")
    moved = project.folder.parent / "moved"
    os.rename(project.folder, moved)
    before = refs(project.world.root)
    other = f'[project]\nid = "{new_ulid()}"\ntitle = "Another"\nunits = "mm"\n'

    def replace_config(point: str) -> None:
        if point == "open.locking":
            (moved / "benchhand.toml").write_text(other)

    with fault_hook(replace_config):
        outcome = open_project(moved, relocate=True)

    _refused(outcome, "project.changed")
    assert refs(project.world.root) == before


def test_relocate_refuses_another_projects_config_written_before_it_publishes(
    nested: Restorable, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """An editor replaces the moved folder's benchhand.toml with another project's while the open settles a pending
    save, after the folder was checked: the location isn't moved to a folder that holds another project, and Open
    step 4 leaves that project's job directory, which has no owner record yet, where it is (PR #1137 review r1)."""
    project = clone(nested, tmp_path / "project")
    root = project.world.root
    moved = project.folder.parent / "moved"
    os.rename(project.folder, moved)
    locations = _locations(root)
    other = f'[project]\nid = "{new_ulid()}"\ntitle = "Another"\nunits = "mm"\n'.encode()
    settle = opening.settle_pending
    sentinel = moved / ".benchhand" / "tmp" / f"job-{new_ulid()}" / "sentinel"

    def replaced_then_settled(site: PlanSite) -> object:
        (moved / "benchhand.toml").write_bytes(other)
        sentinel.parent.mkdir(parents=True)
        sentinel.write_bytes(b"the other project's job")
        return settle(site)

    monkeypatch.setattr(opening, "settle_pending", replaced_then_settled)

    _refused(open_project(moved, relocate=True), "project.changed")

    assert ((moved / "benchhand.toml").read_bytes(), _locations(root)) == (other, locations)
    assert sentinel.read_bytes() == b"the other project's job"
