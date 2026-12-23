# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""Two projects in one repository, each under its own tag prefix, both save (design-v8.7 §§3, 4; bead
bhn-dvcjf.4, M5.4) [RC-5, RI-2].

A at ``hw/a`` saves under ``v`` and B at ``hw/b`` under ``b``: from two worktrees, and from one. Each save names
its own project in its manifest, and each second save follows that project's own first version, so neither line
sees the other's tags."""

from __future__ import annotations

import json
from pathlib import Path

import pygit2
import pytest
from benchhand_core.project.named_save import Saved
from benchhand_core.project.open import Opened, open_project
from git_support import plain_git

from .save_support import World, locks, pending, saved, tags, two_projects

pytestmark = pytest.mark.usefixtures(plain_git.__name__)


def _manifest(world: World, version: Saved) -> dict[str, object]:
    repo = pygit2.Repository(str(world.root))
    tree = repo[version.version_commit].peel(pygit2.Tree)
    project = world.folder.relative_to(world.root).as_posix()
    entry = tree[f"{project}/.benchhand/version/manifest.json"]
    return json.loads(repo[entry.id].peel(pygit2.Blob).data)


def _entry(world: World, version: Saved) -> tuple[str, str, str | None]:
    """A version's tag, the project its manifest names, and the version its ``previous`` names."""
    manifest = _manifest(world, version)
    previous = manifest.get("previous")
    named = None if previous is None else previous["version"]  # type: ignore[index]
    return version.tag, str(manifest["project_id"]), named


def _both_save(a: World, b: World) -> None:
    """A, B, A, B: each saves twice, its spec changed between, with the other project's tags already there."""
    a_id, b_id = a.open().project_id, b.open().project_id
    assert a_id != b_id
    lines: dict[str, list[tuple[str, str, str | None]]] = {"a": [], "b": []}
    for message in ("first", "second"):
        for name, world in (("a", a), ("b", b)):
            if message == "second":
                (world.folder / "spec.md").write_text(f"A bracket at {name}, changed.\n")
            lines[name].append(_entry(world, saved(world.save(message))))

    assert lines == {
        "a": [("v0.1.0", a_id, None), ("v0.1.1", a_id, "0.1.0")],
        "b": [("b0.1.0", b_id, None), ("b0.1.1", b_id, "0.1.0")],
    }
    assert tags(a.root) == ["b0.1.0", "b0.1.1", "v0.1.0", "v0.1.1"]
    assert (pending(a.root), locks(a.root)) == ([], [])


def test_two_projects_with_distinct_prefixes_in_two_worktrees_both_save(tmp_path: Path) -> None:
    """A saves from the main worktree and B from a linked one."""
    a, b = two_projects(tmp_path, "b")
    _both_save(a, b)


def test_two_projects_with_distinct_prefixes_in_one_worktree_both_save(tmp_path: Path) -> None:
    """Both save from the main worktree, which they share: its id is one, and their refs differ by project."""
    a, _ = two_projects(tmp_path, "b")
    b = World(a.root, a.root / "hw" / "b", a.library)
    assert isinstance(open_project(b.folder), Opened)
    assert a.open().worktree_id == b.open().worktree_id
    _both_save(a, b)
