# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""``version.delete`` and its tombstones on the bracket (design-v8.7 §5 Delete; §14 M5.3) [RI-7, VI-RI7, V7-11,
V7-12].

Each case saves the bracket with the real named save, deletes a version with the real
:func:`~benchhand_core.project.delete.delete_version`, and reads the refs back with git. A kill stops a forked delete
with ``SIGKILL`` at a named pause point, and a fresh open settles what it left. On main,
``benchhand_core.project.delete`` doesn't exist."""

from __future__ import annotations

from pathlib import Path

import pygit2
import pytest
from benchhand_contracts import Finding
from benchhand_contracts.models.store.tombstone_schema import TombstoneRecord
from benchhand_core.project.delete import Deleted, delete_version
from benchhand_core.project.open import Opened, open_project
from benchhand_core.project.tombstones import read_tombstones
from benchhand_core.project.versions import read_manifest, saved_versions
from git_support import git

from .save_support import BRACKET, Child, World, branched, pending, saved, tags, world

_SPEC = "spec.md"


def _edit(project: World, text: str) -> None:
    (project.folder / _SPEC).write_text(f"{BRACKET[_SPEC]}{text}\n")


def _save(project: World, version: str, text: str) -> str:
    """Save ``version`` after an edit of spec.md; its version commit."""
    _edit(project, text)
    return str(saved(project.save(version=version)).version_commit)


def _deleted(project: World, version: str) -> Deleted:
    found = delete_version(project.open(), version)
    assert isinstance(found, Deleted), found
    return found


def _refused(project: World, version: str) -> Finding:
    found = delete_version(project.open(), version)
    assert isinstance(found, Finding), found
    return found


def _refs(project: World, prefix: str) -> list[str]:
    return git(project.root, "for-each-ref", "--format=%(refname)", prefix).splitlines()


def _visible(project: World) -> list[str]:
    """The versions every reader lists: :func:`saved_versions` of a fresh open."""
    opened = project.open()
    repo = pygit2.Repository(str(project.root))
    return sorted(tag.version for tag in saved_versions(repo, opened.project_id, opened.project_path).tags)


def _tombstones(project: World) -> list[TombstoneRecord]:
    opened = open_project(project.folder)
    assert isinstance(opened, Opened), opened
    found = read_tombstones(pygit2.Repository(str(project.root)), opened.project_id)
    assert not isinstance(found, Finding), found
    return [record for _, record in found]


def _build_ref(project: World, commit: str) -> str:
    """A kept build of the version commit ``commit``: ``<P>/builds/<V>`` naming a commit of its own."""
    project_id = project.open().project_id
    tree = git(project.root, "rev-parse", f"{commit}^{{tree}}")
    build = git(project.root, "commit-tree", tree, "-p", commit, "-m", "a build")
    ref = f"refs/benchhand/{project_id}/builds/{commit}"
    git(project.root, "update-ref", ref, build)
    return ref


@pytest.fixture
def bracket(tmp_path: Path) -> World:
    """The bracket with 0.1.0 and 0.2.0 saved tag only; this worktree's head names 0.2.0."""
    project = world(tmp_path)
    _save(project, "0.1.0", "first")
    _save(project, "0.2.0", "second")
    return project


def _kill_delete_at(project: World, tmp_path: Path, version: str, point: str) -> None:
    opened = project.open()
    child = Child(tmp_path, lambda: delete_version(opened, version), [point])  # type: ignore[arg-type, return-value]
    child.wait_for(point)
    child.kill()


@pytest.mark.parametrize(
    ("point", "left"),
    [("delete.tombstoned", ["build", "tag"]), ("delete.untagged", ["build"])],
)
def test_a_kill_after_d1_and_one_after_d2_are_each_settled_on_open_ref_by_ref(
    bracket: World, tmp_path: Path, point: str, left: list[str]
) -> None:
    """A kill after D1 leaves the tombstone with the tag and the build ref, and one after D2 with the build ref. The
    tag is hidden from then on, and the next open deletes each ref that still holds its recorded object. A rerun of
    the delete gives the tombstone again."""
    commit = git(bracket.root, "rev-parse", "refs/tags/v0.1.0^{commit}")
    tag_object = git(bracket.root, "rev-parse", "refs/tags/v0.1.0")
    build = _build_ref(bracket, commit)

    _kill_delete_at(bracket, tmp_path, "0.1.0", point)

    present = {
        "tag": "refs/tags/v0.1.0" in _refs(bracket, "refs/tags/"),
        "build": build in _refs(bracket, build),
    }
    assert sorted(kind for kind, there in present.items() if there) == left
    [record] = _tombstones(bracket)  # the open in _tombstones settled it
    assert (record.version, record.tag_object, record.version_commit) == ("0.1.0", tag_object, commit)
    assert tags(bracket.root) == ["v0.2.0"]
    assert _refs(bracket, build) == []
    assert _visible(bracket) == ["0.2.0"]
    again = _deleted(bracket, "0.1.0")
    assert (again.version, again.record) == ("0.1.0", record)


def test_before_the_open_settles_it_a_tombstoned_tag_is_hidden_from_every_reader(
    bracket: World, tmp_path: Path
) -> None:
    """Readers hide a tag whose object has a tombstone, even while the tag is still there after a kill after D1."""
    project_id = bracket.open().project_id
    _kill_delete_at(bracket, tmp_path, "0.1.0", "delete.tombstoned")
    repo = pygit2.Repository(str(bracket.root))
    assert "refs/tags/v0.1.0" in _refs(bracket, "refs/tags/")

    hidden = saved_versions(repo, project_id, ".")

    assert [tag.version for tag in hidden.tags] == ["0.2.0"]


def _clone(project: World, tmp_path: Path, name: str) -> World:
    """A clone of the repository with its tags and benchhand's refs, opened once."""
    root = tmp_path / name
    git(tmp_path, "clone", "-q", "--no-local", str(project.root), str(root))
    git(root, "fetch", "-q", "origin", "+refs/benchhand/*:refs/benchhand/*", "+refs/tags/*:refs/tags/*")
    opened = open_project(root, adopt_repository=True)
    assert isinstance(opened, Opened), opened
    return World(root, root, project.library)


def test_a_re_fetched_copy_of_the_deleted_tag_object_stays_hidden(bracket: World, tmp_path: Path) -> None:
    """A clone made before the delete still holds 0.1.0's tag object. Fetched back, the tag is hidden from every
    reader, and the next open deletes it again by its tombstone."""
    other = _clone(bracket, tmp_path, "other")
    tag_object = git(bracket.root, "rev-parse", "refs/tags/v0.1.0")
    project_id = bracket.open().project_id
    _deleted(bracket, "0.1.0")

    git(bracket.root, "fetch", "-q", str(other.root), "refs/tags/*:refs/tags/*")
    back = git(bracket.root, "rev-parse", "refs/tags/v0.1.0")
    repo = pygit2.Repository(str(bracket.root))
    hidden = [tag.version for tag in saved_versions(repo, project_id, ".").tags]

    assert (back, hidden) == (tag_object, ["0.2.0"])
    assert _visible(bracket) == ["0.2.0"]
    assert tags(bracket.root) == ["v0.2.0"]


def test_a_tag_of_the_same_name_made_by_another_clone_is_visible_after_fetch(tmp_path: Path) -> None:
    """A clone made before 0.1.0 saves its own 0.1.0, another tag object. Once this clone deleted its 0.1.0 and
    fetched the other's, the other's is a version every reader lists, and no open deletes it."""
    project = world(tmp_path)
    other = _clone(project, tmp_path, "other")
    _save(project, "0.1.0", "first")
    _save(project, "0.2.0", "second")
    _save(other, "0.1.0", "the other clone's first")
    theirs = git(other.root, "rev-parse", "refs/tags/v0.1.0")
    _deleted(project, "0.1.0")

    git(project.root, "fetch", "-q", str(other.root), "refs/tags/v0.1.0:refs/tags/v0.1.0")

    assert _visible(project) == ["0.1.0", "0.2.0"]
    assert git(project.root, "rev-parse", "refs/tags/v0.1.0") == theirs
    [record] = _tombstones(project)
    assert record.tag_object != theirs
    assert tags(project.root) == ["v0.1.0", "v0.2.0"]


def test_the_version_a_worktree_s_head_names_is_delete_pending_naming_that_worktree(bracket: World) -> None:
    """The head of this worktree names 0.2.0, the version its last save made, so 0.2.0 isn't deleted."""
    worktree = bracket.open().worktree_id

    refused = _refused(bracket, "0.2.0")

    assert (refused.code, refused.subject) == ("delete.pending", worktree)
    assert tags(bracket.root) == ["v0.1.0", "v0.2.0"]
    assert _tombstones(bracket) == []


def test_a_save_killed_after_step_1_in_worktree_a_is_delete_pending_from_b_and_a_s_reopen_finishes_it(
    tmp_path: Path,
) -> None:
    """V7-11: worktree A's save is killed after §12 step 1, with its tag published and its pending save left. A
    delete of that version from linked worktree B gives ``delete.pending`` naming A and deletes nothing; A's reopen
    then finishes the save."""
    a = branched(tmp_path)
    worktree_a = a.open().worktree_id
    linked = tmp_path / "worktree b"
    a.git("worktree", "add", "-q", "--detach", str(linked))
    b = World(linked, linked, a.library)
    opened_b = open_project(b.folder)
    assert isinstance(opened_b, Opened), opened_b
    _edit(a, "revised")
    child = Child(tmp_path, lambda: a.save(version="0.1.0"), ["§12.index_locked"])
    child.wait_for("§12.index_locked")
    child.kill()
    assert (tags(a.root), len(pending(a.root))) == (["v0.1.0"], 1)

    refused = _refused(b, "0.1.0")

    assert (refused.code, refused.subject) == ("delete.pending", worktree_a)
    assert tags(a.root) == ["v0.1.0"]
    a.open()
    assert pending(a.root) == []
    assert a.git("rev-parse", "refs/heads/main") == a.git("rev-parse", "refs/tags/v0.1.0^{commit}")


def test_a_deleted_version_s_tombstone_still_links_its_line_after_git_gc_prune_now(tmp_path: Path) -> None:
    """V7-12: 1.0.0, 1.1.0 and 1.2.0 saved tag only, 1.1.0 deleted and ``git gc --prune=now`` run: 1.2.0's manifest
    names 1.1.0's commit as its previous, and 1.1.0's tombstone, read after the gc, names 1.0.0 as its own."""
    project = world(tmp_path)
    first = _save(project, "1.0.0", "first")
    middle = _save(project, "1.1.0", "middle")
    last = _save(project, "1.2.0", "last")
    _deleted(project, "1.1.0")

    git(project.root, "gc", "--quiet", "--prune=now")

    [record] = _tombstones(project)
    repo = pygit2.Repository(str(project.root))
    manifest = read_manifest(repo, pygit2.Oid(hex=last), ".")
    assert manifest is not None and manifest.previous is not None
    assert (manifest.previous.version, manifest.previous.version_commit) == ("1.1.0", middle)
    assert (record.version, record.version_commit) == ("1.1.0", middle)
    assert record.previous is not None
    assert (record.previous.version, record.previous.version_commit) == ("1.0.0", first)
    assert _visible(project) == ["1.0.0", "1.2.0"]
    assert pygit2.Oid(hex=middle) not in repo, "gc kept 1.1.0's commit, so the tombstone was never needed"
