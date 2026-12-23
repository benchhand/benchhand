# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""Two projects in one repository, each under its own tag prefix, both save, and neither project's nor
worktree's state is the other's (design-v8.7 §§3, 4, 5; bead bhn-dvcjf.4, M5.4) [RC-5, RI-2].

A at ``hw/a`` saves under ``v`` and B at ``hw/b`` under ``b``: from two worktrees, and from one. Each save names
its own project in its manifest, each second save follows that project's own first version, by its commit, and
each tag names the commit its save made, so neither line sees the other's tags. A write plan interrupted for A in
the main worktree is A's there alone: a plan for A in the linked worktree and a save of B in the main one each
finish without touching it, and its abort changes only A's files and refs there."""

from __future__ import annotations

import json
import os
import stat
from pathlib import Path

import pygit2
import pytest
from benchhand_contracts.models.store.intent_schema import PlanKind
from benchhand_core.project.named_save import Saved
from benchhand_core.project.open import Opened, open_project
from benchhand_core.project.plan import ABORT, Plan, PlanStep, Replayed, begin_plan, replay
from benchhand_core.project.plan_records import PlanSite, result_ref
from benchhand_core.project.refs import create_ref
from benchhand_core.project.ulid import new_ulid
from git_support import plain_git, snapshot

from .plan_support import Child
from .save_support import World, locks, pending, saved, tags, two_projects

pytestmark = pytest.mark.usefixtures(plain_git.__name__)

_PLANNED = ("spec.md", "materials.toml")


def _manifest(world: World, version: Saved) -> dict[str, object]:
    repo = pygit2.Repository(str(world.root))
    tree = repo[version.version_commit].peel(pygit2.Tree)
    project = world.folder.relative_to(world.root).as_posix()
    entry = tree[f"{project}/.benchhand/version/manifest.json"]
    return json.loads(repo[entry.id].peel(pygit2.Blob).data)


def _entry(world: World, version: Saved) -> tuple[str, str, str | None, str | None]:
    """A version's tag, the project its manifest names, and the version and commit its ``previous`` names. The tag
    names the save's tag object, which peels to the save's version commit."""
    repo = pygit2.Repository(str(world.root))
    tag = repo.references[f"refs/tags/{version.tag}"]
    assert (tag.target, tag.peel(pygit2.Commit).id) == (version.tag_object, version.version_commit)
    manifest = _manifest(world, version)
    previous = manifest.get("previous")
    if previous is None:
        return version.tag, str(manifest["project_id"]), None, None
    assert isinstance(previous, dict)
    return version.tag, str(manifest["project_id"]), previous["version"], previous["version_commit"]


def _both_save(a: World, b: World) -> None:
    """A, B, A, B: each saves twice, its spec changed between, with the other project's tags already there. B's
    first version is 0.3.0, so an edge to A's line names another version, and each edge names its own line's first
    commit."""
    a_id, b_id = a.open().project_id, b.open().project_id
    assert a_id != b_id
    lines: dict[str, list[tuple[str, str, str | None, str | None]]] = {"a": [], "b": []}
    first: dict[str, str] = {}
    for message in ("first", "second"):
        for name, world in (("a", a), ("b", b)):
            if message == "second":
                (world.folder / "spec.md").write_text(f"A bracket at {name}, changed.\n")
            version = "0.3.0" if (name, message) == ("b", "first") else None
            made = saved(world.save(message, version=version))
            first.setdefault(name, str(made.version_commit))
            lines[name].append(_entry(world, made))

    assert first["a"] != first["b"]
    assert lines == {
        "a": [("v0.1.0", a_id, None, None), ("v0.1.1", a_id, "0.1.0", first["a"])],
        "b": [("b0.3.0", b_id, None, None), ("b0.3.1", b_id, "0.3.0", first["b"])],
    }
    assert tags(a.root) == ["b0.3.0", "b0.3.1", "v0.1.0", "v0.1.1"]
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


def _plan(world: World, label: str) -> tuple[PlanSite, Plan]:
    """A plan for ``world``'s project in its worktree, from the commit its checkout is at to one where each of
    :data:`_PLANNED` holds ``label``'s bytes; ``<W>/head`` is made to name the start."""
    site = world.site()
    repo = site.store.repo
    start = repo.revparse_single("HEAD").peel(pygit2.Commit)
    create_ref(site.store, site.state.ref("head"), start.id)
    index = pygit2.Index()
    index.read_tree(start.tree)
    steps: list[PlanStep] = []
    for path in _PLANNED:
        before = (world.folder / path).read_bytes()
        after = f"{path} of {label}\n".encode()
        mode = stat.S_IMODE(os.stat(world.folder / path).st_mode)
        target = repo.create_blob(after)
        steps.append(PlanStep(path, repo.create_blob(before), target, mode, mode))
        index.add(pygit2.IndexEntry(f"{site.project_path}/{path}", target, pygit2.enums.FileMode.BLOB))
    signature = pygit2.Signature("Test", "test@example.invalid", 1767225600, 0)
    goal = repo.create_commit(None, signature, signature, label, index.write_tree(repo), [])
    return site, Plan(PlanKind.restore, new_ulid(), start.id, goal, steps)


def _refs(root: Path) -> dict[str, str]:
    repo = pygit2.Repository(str(root))
    return {name: str(repo.references[name].target) for name in repo.references}


def _read(world: World) -> dict[str, bytes]:
    return {path: (world.folder / path).read_bytes() for path in _PLANNED}


def test_an_interrupted_plan_is_private_to_its_project_and_worktree(tmp_path: Path) -> None:
    """A plan for A in the main worktree is killed after its first install. A plan for A in the linked worktree
    then finishes, and B saves from the main worktree: neither is refused by A's intent, and neither changes A's
    intent, its head or a file of A's main folder. A's ``--abort`` then changes A's main files and A's own refs
    there, and nothing of the linked worktree or of B."""
    a, linked_b = two_projects(tmp_path, "b")
    linked_a = World(linked_b.root, linked_b.root / "hw" / "a", a.library)
    b = World(a.root, a.root / "hw" / "b", a.library)
    for world in (linked_a, b):
        assert isinstance(open_project(world.folder, adopt_repository=True), Opened)
    original = _read(a)
    site, interrupted = _plan(a, "main")
    child = Child(a.folder, lambda each: begin_plan(each, interrupted), [f"installed({_PLANNED[0]})"])
    child.wait_for(f"installed({_PLANNED[0]})")
    child.kill()
    names = {kind: site.state.ref(kind) for kind in ("intent", "head")}
    kept = _refs(a.root)
    assert names["intent"] in kept and kept[names["head"]] == str(interrupted.start)
    left = snapshot(a.folder)

    linked_site, elsewhere = _plan(linked_a, "linked")
    assert linked_site.state.project_id == site.state.project_id
    assert linked_site.state.worktree_id != site.state.worktree_id
    finished = begin_plan(linked_site, elsewhere)
    assert isinstance(finished, Replayed) and finished.finished, finished
    assert saved(b.save("first")).tag == "b0.1.0"
    assert b.site().state.worktree_id == site.state.worktree_id

    now = _refs(a.root)
    assert {name: now.get(name) for name in names.values()} == {name: kept[name] for name in names.values()}
    assert snapshot(a.folder) == left
    assert _read(linked_a) == {path: f"{path} of linked\n".encode() for path in _PLANNED}
    others = (snapshot(linked_b.root), snapshot(b.folder))

    aborted = replay(site, ABORT)

    assert isinstance(aborted, Replayed) and aborted.finished, aborted
    assert _read(a) == original
    after = _refs(a.root)
    changed = {name for name in now.keys() | after.keys() if now.get(name) != after.get(name)}
    assert changed == {names["intent"], result_ref(site, interrupted.op_id)}
    assert after[names["head"]] == str(interrupted.start)
    assert (snapshot(linked_b.root), snapshot(b.folder)) == others
