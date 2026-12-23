# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""An interrupted restore and the places a project can be opened from: another worktree, a copy of the folder and a
moved folder (design-v8.7 §1 Project location, §5 Restore; bead bhn-gp6tx.11, moved from M5.4) [E13, V7-15].

The intent is common worktree state under ``<P>/wt/<wtid>/``, so opening worktree B and running ``git gc
--prune=now`` there leaves A's restore to finish. A sibling copy of the folder in the same worktree is
``project.moved`` and leaves the intent alone; ``new_id`` makes it a project of its own, and ``relocate`` waits for
the pending work with ``project.pending_work``."""

from __future__ import annotations

import os
import shutil
from collections.abc import Iterator
from pathlib import Path

import pytest
from benchhand_core.project.open import Opened, Refused, open_project
from benchhand_core.project.plan import RESUME, Replayed, replay
from git_support import git, plain_git_env, refs, snapshot

from .plan_support import head, intent_exists, site_at
from .restore_support import TA, TB, A, B, Restorable, build, clone, files, killed_at, project, template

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
