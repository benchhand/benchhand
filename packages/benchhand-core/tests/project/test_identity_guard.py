# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""An ``init`` never gives a new project id to a folder whose history holds another project's versions (bead
bhn-9us1z).

The M5 run deleted the ``[project] id`` line from ``benchhand.toml`` and ran ``init``, which minted a new identity
in the same folder and left the old project's tag orphaned. The open now refuses with ``project.identity_conflict``,
before anything is written, and names the id to keep; ``allow_new_identity`` is the user's confirmation that goes on
anyway. The evidence is a version tag saved in the folder, or a location ref of any worktree that records it, and
nothing at another folder."""

from __future__ import annotations

import re
import shutil
from collections.abc import Callable
from pathlib import Path

import pytest
from benchhand_core.project.open import ENCLOSING_REPO, IDENTITY_CONFLICT, Opened, Refused, open_project
from git_support import plain_git, snapshot

from .save_support import World, saved, tags, world

__all__ = ["plain_git"]  # the autouse fixture, imported so pytest finds it


def _drop_id(folder: Path) -> str:
    """Delete the ``[project] id`` line of the folder's ``benchhand.toml``, as the M5 run did; the id it held."""
    path = folder / "benchhand.toml"
    text = path.read_text()
    found = re.search(r'^id = "([^"]+)"\n', text, re.MULTILINE)
    assert found is not None
    path.write_text(text.replace(found.group(0), ""))
    return found.group(1)


def _versioned(tmp_path: Path) -> tuple[World, str]:
    """A project with a saved version, ``v0.1.0``, whose id was then deleted from ``benchhand.toml``."""
    found = world(tmp_path)
    assert saved(found.save("first")).tag == "v0.1.0"
    return found, _drop_id(found.folder)


def test_a_reinit_of_a_versioned_folder_is_refused_before_anything_is_written(tmp_path: Path) -> None:
    found, old = _versioned(tmp_path)
    before = snapshot(found.root)

    refused = open_project(found.folder, init=True)

    assert isinstance(refused, Refused), refused
    assert refused.finding.code == IDENTITY_CONFLICT
    assert old in refused.finding.message and "v0.1.0" in refused.finding.message
    assert refused.next_arguments == {"folder": str(found.folder), "init": True, "allow_new_identity": True}
    assert snapshot(found.root) == before


def test_a_reinit_with_the_confirmation_gives_a_new_id_and_leaves_the_old_tag(tmp_path: Path) -> None:
    found, old = _versioned(tmp_path)

    opened = open_project(found.folder, init=True, allow_new_identity=True)

    assert isinstance(opened, Opened), opened
    assert opened.initialised and opened.project_id != old
    assert tags(found.root) == ["v0.1.0"]


def test_the_confirmation_changes_nothing_for_a_folder_with_no_history(tmp_path: Path) -> None:
    folder = tmp_path / "lamp"
    folder.mkdir()

    opened = open_project(folder, init=True, allow_new_identity=True)

    assert isinstance(opened, Opened) and opened.initialised


def test_a_reinit_of_an_opened_folder_that_was_never_saved_is_refused_by_its_location_ref(
    tmp_path: Path,
) -> None:
    found = world(tmp_path)
    old = _drop_id(found.folder)

    refused = open_project(found.folder, init=True)

    assert isinstance(refused, Refused), refused
    assert refused.finding.code == IDENTITY_CONFLICT
    assert old in refused.finding.message


def test_an_init_beside_another_projects_versions_is_no_conflict(tmp_path: Path) -> None:
    found = world(tmp_path, subfolder="hw/a")
    assert saved(found.save("first")).tag == "v0.1.0"
    other = found.root / "hw" / "b"
    other.mkdir(parents=True)

    opened = open_project(other, init=True, adopt_repository=True)

    assert isinstance(opened, Opened) and opened.initialised


def test_a_folder_that_keeps_its_id_opens_as_it_did(tmp_path: Path) -> None:
    found = world(tmp_path)
    old = found.open().project_id
    assert saved(found.save("first")).tag == "v0.1.0"

    opened = open_project(found.folder, init=True)

    assert isinstance(opened, Opened) and (opened.project_id, opened.initialised) == (old, False)


def _moved_back_unstaged(found: World) -> Path:
    """``git mv hw/a hw/b``, then the folder back at ``hw/a`` without restaging: the index still has A's config at
    ``hw/b``, where nothing lives. The folder to init."""
    found.git("mv", "hw/a", "hw/b")
    shutil.move(found.root / "hw" / "b", found.folder)
    return found.folder


def _staged_move(found: World) -> Path:
    """``git mv hw/a hw/b``, staged and not committed: A's config is in the index at ``hw/b``, where the folder is
    now, and A's tag and location ref name ``hw/a``. The folder to init."""
    found.git("mv", "hw/a", "hw/b")
    return found.root / "hw" / "b"


@pytest.mark.parametrize(
    "move", [_moved_back_unstaged, _staged_move], ids=["stale-index-entry", "staged-move"]
)
def test_a_reinit_after_a_staged_move_is_refused_whatever_the_index_says(
    tmp_path: Path, move: Callable[[World], Path]
) -> None:
    """A stale index entry of the folder's own project at another path isn't a live project there, and the staged
    config at the folder's own path is evidence of the project, with the history the repository holds for it."""
    found = world(tmp_path, subfolder="hw/a")
    assert saved(found.save("first")).tag == "v0.1.0"
    folder = move(found)
    old = _drop_id(folder)
    before = snapshot(found.root)

    refused = open_project(folder, init=True, adopt_repository=True)

    assert isinstance(refused, Refused), refused
    assert refused.finding.code == IDENTITY_CONFLICT
    assert old in refused.finding.message
    assert snapshot(found.root) == before


def test_a_project_that_lives_on_at_another_folder_is_not_orphaned_by_an_init_here(tmp_path: Path) -> None:
    """A copy of the folder with its id removed, staged beside the original: the original's config is live at its
    own folder, so the new project here takes nothing from it."""
    found = world(tmp_path, subfolder="hw/a")
    assert saved(found.save("first")).tag == "v0.1.0"
    shutil.copytree(found.folder, found.root / "hw" / "b")
    found.git("add", "hw/b")
    _drop_id(found.root / "hw" / "b")

    opened = open_project(found.root / "hw" / "b", init=True, adopt_repository=True)

    assert isinstance(opened, Opened) and opened.initialised


def test_each_refusal_of_a_nested_reinit_keeps_the_confirmation_already_given(tmp_path: Path) -> None:
    """A folder below the repository's root that lost its id needs both confirmations: the next action of each
    refusal holds the one given, so the two refusals don't alternate."""
    found = world(tmp_path, subfolder="hw/a")
    _drop_id(found.folder)
    call = {"folder": str(found.folder), "init": True}

    asked = open_project(found.folder, init=True, allow_new_identity=True)
    assert isinstance(asked, Refused) and asked.finding.code == ENCLOSING_REPO
    assert asked.next_arguments == {**call, "adopt_repository": True, "allow_new_identity": True}

    asked = open_project(found.folder, init=True, adopt_repository=True)
    assert isinstance(asked, Refused) and asked.finding.code == IDENTITY_CONFLICT
    assert asked.next_arguments == {**call, "adopt_repository": True, "allow_new_identity": True}
