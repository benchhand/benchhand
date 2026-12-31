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

import errno
from pathlib import Path

import pygit2
import pytest
from benchhand_contracts import Finding
from benchhand_contracts.models.store.tombstone_schema import TombstoneRecord
from benchhand_core.project import tombstones
from benchhand_core.project.delete import Deleted, delete_version
from benchhand_core.project.faults import fault_hook
from benchhand_core.project.named_save import SaveRequest, save_version
from benchhand_core.project.open import Opened, open_project
from benchhand_core.project.pause import pause
from benchhand_core.project.refs import RefSyncError
from benchhand_core.project.tombstones import read_tombstones
from benchhand_core.project.ulid import new_ulid
from benchhand_core.project.versions import read_manifest, saved_versions
from benchhand_core.release.verify import Verified, verify_version
from benchhand_core.release.view import prepare
from git_support import git

from .save_support import BRACKET, Child, World, branched, pending, saved, stopped, tags, world

_SPEC = "spec.md"


def _edit(project: World, text: str) -> None:
    (project.folder / _SPEC).write_text(f"{BRACKET[_SPEC]}{text}\n")


def _save(project: World, version: str, text: str) -> str:
    """Save ``version`` after an edit of spec.md; its version commit."""
    _edit(project, text)
    return str(saved(project.save(version=version)).version_commit)


def _object(project: World, version: str) -> str:
    """The tag object ``refs/tags/v<version>`` names now: what ``version.list`` gives a caller to delete it by."""
    return git(project.root, "rev-parse", f"refs/tags/v{version}")


def _deleted(project: World, version: str, tag_object: str | None = None) -> Deleted:
    found = delete_version(project.open(), version, tag_object or _object(project, version))
    assert isinstance(found, Deleted), found
    return found


def _refused(project: World, version: str, tag_object: str | None = None) -> Finding:
    found = delete_version(project.open(), version, tag_object or _object(project, version))
    assert isinstance(found, Finding), found
    return found


def _refs(project: World, prefix: str) -> list[str]:
    return git(project.root, "for-each-ref", "--format=%(refname)", prefix).splitlines()


def _visible(project: World) -> list[str]:
    """The versions every reader lists: :func:`saved_versions` of a fresh open."""
    opened = project.open()
    repo = pygit2.Repository(str(project.root))
    return sorted(tag.version for tag in saved_versions(repo, opened.project_id, opened.project_path).tags)


def _code(found: object) -> str:
    assert isinstance(found, Finding), found
    return found.code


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
    """Kill a delete of ``version`` at the pause point or fault point ``point``, such as ``ref.created``."""
    opened = project.open()
    tag_object = _object(project, version)

    def delete() -> object:
        with fault_hook(pause):
            return delete_version(opened, version, tag_object)

    child = Child(tmp_path, delete, [point])  # type: ignore[arg-type]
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
    again = _deleted(bracket, "0.1.0", tag_object)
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


@pytest.mark.parametrize("killed", [True, False], ids=["tag left by a kill after D1", "delete finished"])
def test_version_verify_of_a_deleted_version_is_version_unknown_as_deleted_never_damaged(
    bracket: World, tmp_path: Path, killed: bool
) -> None:
    """``version.verify`` of a deleted version, named by its version or its tag, is ``verify.version_unknown``
    saying it is deleted, even while a kill after D1 left its tag; it is never read as a damaged version. With no
    version named, the latest version left is verified."""
    if killed:
        _kill_delete_at(bracket, tmp_path, "0.1.0", "delete.tombstoned")
    else:
        _deleted(bracket, "0.1.0")

    for name in ("0.1.0", "v0.1.0"):
        found = verify_version(bracket.open(), name)
        assert isinstance(found, Finding), found
        assert (found.code, found.subject) == ("verify.version_unknown", name)
        assert "0.1.0 is deleted" in found.message
    latest = verify_version(bracket.open(), None)
    assert isinstance(latest, Verified), latest
    assert latest.version == "0.2.0"


def test_version_verify_reaches_a_tag_of_the_same_name_another_clone_made_after_the_delete(
    tmp_path: Path,
) -> None:
    """A tombstone hides the tag object it holds, not every tag of its version: once this clone deleted its 0.1.0
    and fetched another clone's, ``version.verify`` of 0.1.0 verifies the other clone's version."""
    project = world(tmp_path)
    other = _clone(project, tmp_path, "other")
    _save(project, "0.1.0", "first")
    _save(project, "0.2.0", "second")
    theirs = _save(other, "0.1.0", "the other clone's first")
    _deleted(project, "0.1.0")
    git(project.root, "fetch", "-q", str(other.root), "refs/tags/v0.1.0:refs/tags/v0.1.0")

    found = verify_version(project.open(), "0.1.0")

    assert isinstance(found, Verified), found
    assert (found.version, found.version_commit) == ("0.1.0", theirs)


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


def _another_tag_object(project: World, version: str, who: str) -> str:
    """A tag object of ``v<version>`` other than the one there, with the same message and target, made by ``who``:
    what another clone gets for the same version commit."""
    name = f"refs/tags/v{version}"
    message = git(project.root, "for-each-ref", "--format=%(contents)", name)
    commit = git(project.root, "rev-parse", f"{name}^{{commit}}")
    scratch = project.root.parent / f"message-{who}"
    scratch.write_text(message)
    git(project.root, "-c", f"user.name={who}", "tag", "-f", "-a", "-F", str(scratch), f"v{version}", commit)
    scratch.unlink()
    return _object(project, version)


def test_a_delete_retried_after_a_lost_reply_deletes_nothing_a_fetch_brought_since(tmp_path: Path) -> None:
    """The review's P0: 0.1.0 is deleted and the reply lost; a fetch brings another clone's own 0.1.0, with a kept
    build. The retry of the original request, bound to the first tag object, replies with the first tombstone, and
    the other clone's tag and build stay."""
    project = world(tmp_path)
    other = _clone(project, tmp_path, "other")
    _save(project, "0.1.0", "first")
    _save(project, "0.2.0", "second")
    theirs_commit = _save(other, "0.1.0", "the other clone's first")
    first = _object(project, "0.1.0")
    deleted = _deleted(project, "0.1.0", first)  # the reply is lost
    git(project.root, "fetch", "-q", str(other.root), "refs/tags/v0.1.0:refs/tags/v0.1.0")
    theirs = _object(project, "0.1.0")
    theirs_build = _build_ref(project, theirs_commit)
    build_target = git(project.root, "rev-parse", theirs_build)

    again = _deleted(project, "0.1.0", first)

    assert (again.tombstone, again.record) == (deleted.tombstone, deleted.record)
    assert _object(project, "0.1.0") == theirs
    assert git(project.root, "rev-parse", theirs_build) == build_target
    assert _visible(project) == ["0.1.0", "0.2.0"]
    assert [record.tag_object for record in _tombstones(project)] == [first]


def test_a_delete_bound_to_one_tag_object_refuses_the_tag_another_clone_made_under_its_name(
    tmp_path: Path,
) -> None:
    """A caller that read 0.1.0's tag object before a fetch replaced it is ``delete.tag_moved``: nothing is
    written, and the tag the fetch brought stays."""
    project = world(tmp_path)
    other = _clone(project, tmp_path, "other")
    _save(project, "0.1.0", "first")
    _save(project, "0.2.0", "second")
    _save(other, "0.1.0", "the other clone's first")
    read = _object(project, "0.1.0")
    git(project.root, "fetch", "-q", "-f", str(other.root), "refs/tags/v0.1.0:refs/tags/v0.1.0")
    theirs = _object(project, "0.1.0")

    refused = _refused(project, "0.1.0", read)

    assert (refused.code, _object(project, "0.1.0"), _tombstones(project)) == ("delete.tag_moved", theirs, [])


def test_the_open_keeps_a_build_that_another_live_tag_object_of_the_same_commit_still_needs(
    bracket: World, tmp_path: Path
) -> None:
    """The review's P0: another clone holds another valid tag object of 0.1.0, of the same version commit. Once
    0.1.0 is deleted here and that tag and the build ref are fetched back, the open keeps both: the tag is a live
    version, and its build is still needed."""
    commit = git(bracket.root, "rev-parse", "refs/tags/v0.1.0^{commit}")
    build = _build_ref(bracket, commit)
    build_target = git(bracket.root, "rev-parse", build)
    other = _clone(bracket, tmp_path, "other")
    theirs = _another_tag_object(other, "0.1.0", "another clone")
    _deleted(bracket, "0.1.0")
    assert _refs(bracket, build) == []

    git(bracket.root, "fetch", "-q", str(other.root), "refs/tags/v0.1.0:refs/tags/v0.1.0", f"{build}:{build}")
    _visible(bracket)  # an open settles the tombstone

    assert _object(bracket, "0.1.0") == theirs
    assert git(bracket.root, "rev-parse", build) == build_target
    assert _visible(bracket) == ["0.1.0", "0.2.0"]


def test_the_open_syncs_the_tombstone_again_before_it_removes_the_refs_it_protects(
    bracket: World, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The review's P0: a delete killed after D1's ref is written and before its B2. An open whose sync of D1
    fails warns and leaves the tag and the build ref; the next open, whose sync works, deletes both."""
    commit = git(bracket.root, "rev-parse", "refs/tags/v0.1.0^{commit}")
    build = _build_ref(bracket, commit)
    _kill_delete_at(bracket, tmp_path, "0.1.0", "ref.created")
    [name] = [ref for ref in _refs(bracket, "refs/benchhand/") if "/deleted/" in ref]

    def unsynced(store: object, ref: str, *, published: bool = False) -> None:
        raise RefSyncError(ref, published, OSError(errno.EIO, "injected"))

    with monkeypatch.context() as patched:
        patched.setattr(tombstones, "sync_ref", unsynced, raising=False)
        opened = open_project(bracket.folder)
        assert isinstance(opened, Opened), opened
        warned = [finding for finding in opened.findings if finding.code == "store.sync_failed"]
        assert [finding.subject for finding in warned] == ["0.1.0"]
        assert ("refs/tags/v0.1.0" in _refs(bracket, "refs/tags/"), _refs(bracket, build)) == (True, [build])

    assert _tombstones(bracket)[0].tag_name == "v0.1.0"  # this open syncs D1 and settles
    assert (tags(bracket.root), _refs(bracket, build), _refs(bracket, name)) == (["v0.2.0"], [], [name])


def _failing_sync_of(ref_name: str) -> object:
    """The B2 of :func:`~benchhand_core.project.refs.sync_ref`, failing only for the ref ``ref_name``."""
    real = tombstones.sync_ref

    def sync(store: object, ref: str, *, published: bool = False) -> None:
        if ref == ref_name:
            raise RefSyncError(ref, published, OSError(errno.EIO, "injected"))
        real(store, ref, published=published)  # type: ignore[arg-type]

    return sync


@pytest.mark.parametrize(("point", "tag_left"), [("ref.created", True), ("delete.untagged", False)])
def test_a_tombstone_whose_d1_sync_fails_keeps_its_build_from_every_other_tombstone_of_the_open(
    bracket: World, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, point: str, tag_left: bool
) -> None:
    """The review's P0: 0.1.0's tag object A is deleted with its build. Another tag object B of the same commit is
    fetched back with the build, and B's delete is killed after its tombstone is written. An open whose sync of B's
    D1 alone fails settles A's tombstone and keeps B's raw tag, when the kill left it, and the build ref: B's
    tombstone may be lost in a crash. The next open, whose syncs work, deletes both."""
    commit = git(bracket.root, "rev-parse", "refs/tags/v0.1.0^{commit}")
    build = _build_ref(bracket, commit)
    build_target = git(bracket.root, "rev-parse", build)
    other = _clone(bracket, tmp_path, "other")
    theirs = _another_tag_object(other, "0.1.0", "another clone")
    _deleted(bracket, "0.1.0")
    git(bracket.root, "fetch", "-q", str(other.root), "refs/tags/v0.1.0:refs/tags/v0.1.0", f"{build}:{build}")
    project_id = bracket.open().project_id
    _kill_delete_at(bracket, tmp_path, "0.1.0", point)
    b_tombstone = f"refs/benchhand/{project_id}/deleted/{theirs}"
    assert b_tombstone in _refs(bracket, b_tombstone)

    with monkeypatch.context() as patched:
        patched.setattr(tombstones, "sync_ref", _failing_sync_of(b_tombstone), raising=False)
        opened = open_project(bracket.folder)
        assert isinstance(opened, Opened), opened
        assert [finding.code for finding in opened.findings if finding.code == "store.sync_failed"] == [
            "store.sync_failed"
        ]
        assert ("refs/tags/v0.1.0" in _refs(bracket, "refs/tags/"), _refs(bracket, build)) == (
            tag_left,
            [build],
        )
        assert git(bracket.root, "rev-parse", build) == build_target

    open_project(bracket.folder)
    assert (tags(bracket.root), _refs(bracket, build)) == (["v0.2.0"], [])


def test_the_open_keeps_the_build_of_a_same_commit_tag_that_replaced_the_deleted_one_during_its_d1_sync(
    bracket: World, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The review's P0: a delete of 0.1.0's tag object A is killed after D1. While the open syncs D1 again, after
    any scan of the live tags, a fetch replaces the tag with another tag object B of the same commit. D2 leaves B,
    and the build ref B needs stays exactly as it was."""
    commit = git(bracket.root, "rev-parse", "refs/tags/v0.1.0^{commit}")
    build = _build_ref(bracket, commit)
    build_target = git(bracket.root, "rev-parse", build)
    first = _object(bracket, "0.1.0")
    theirs = _another_tag_object(bracket, "0.1.0", "another clone")
    git(bracket.root, "update-ref", "refs/tags/v0.1.0", first)
    _kill_delete_at(bracket, tmp_path, "0.1.0", "delete.tombstoned")
    real = tombstones.sync_ref
    fetched: list[str] = []

    def fetched_during(store: object, ref: str, *, published: bool = False) -> None:
        if "/deleted/" in ref and not fetched:
            git(bracket.root, "update-ref", "refs/tags/v0.1.0", theirs)
            fetched.append(ref)
        real(store, ref, published=published)  # type: ignore[arg-type]

    with monkeypatch.context() as patched:
        patched.setattr(tombstones, "sync_ref", fetched_during, raising=False)
        opened = open_project(bracket.folder)
        assert isinstance(opened, Opened), opened

    assert fetched, "the open never synced D1 again"
    assert _object(bracket, "0.1.0") == theirs
    assert _refs(bracket, build) == [build]
    assert git(bracket.root, "rev-parse", build) == build_target
    assert _visible(bracket) == ["0.1.0", "0.2.0"]


def test_a_tombstone_moved_below_the_canonical_ref_deletes_nothing_and_is_record_invalid(
    bracket: World, tmp_path: Path
) -> None:
    """The review's P0: a delete of 0.1.0 killed after D1, and its tombstone moved to ``<P>/deleted/archive/<A>``,
    which no reader consults. Each of two opens is ``write.record_invalid``, and 0.1.0's tag stays visible with its
    build ref."""
    commit = git(bracket.root, "rev-parse", "refs/tags/v0.1.0^{commit}")
    build = _build_ref(bracket, commit)
    build_target = git(bracket.root, "rev-parse", build)
    tag_object = _object(bracket, "0.1.0")
    project_id = bracket.open().project_id
    _kill_delete_at(bracket, tmp_path, "0.1.0", "delete.tombstoned")
    canonical = f"refs/benchhand/{project_id}/deleted/{tag_object}"
    blob = git(bracket.root, "rev-parse", canonical)
    git(bracket.root, "update-ref", f"refs/benchhand/{project_id}/deleted/archive/{tag_object}", blob)
    git(bracket.root, "update-ref", "-d", canonical)

    for _ in range(2):
        opened = open_project(bracket.folder)
        assert isinstance(opened, Opened), opened
        assert "write.record_invalid" in [finding.code for finding in opened.findings]
        assert (_object(bracket, "0.1.0"), _refs(bracket, build)) == (tag_object, [build])

    assert _visible(bracket) == ["0.1.0", "0.2.0"]
    assert git(bracket.root, "rev-parse", build) == build_target


def test_the_open_runs_the_delete_barrier_again_for_a_tag_a_killed_delete_removed(
    bracket: World, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The review's P0: a delete killed after D2 may have died before D2's barrier. The open runs the barrier again
    for the tag the tombstone names, though the ref is gone."""
    _kill_delete_at(bracket, tmp_path, "0.1.0", "delete.untagged")
    synced: list[str] = []
    monkeypatch.setattr(tombstones, "sync_deleted", lambda _store, ref: synced.append(ref), raising=False)

    opened = open_project(bracket.folder)

    assert isinstance(opened, Opened), opened
    assert "refs/tags/v0.1.0" in synced


def test_a_save_retried_after_its_version_was_deleted_is_result_stale_and_not_published(
    tmp_path: Path,
) -> None:
    """The review's P0: 0.1.0 saved with a fixed op_id, 0.2.0 after it, and a delete of 0.1.0 killed after D1, so
    its tag is still there. The save retried on the handle it was opened with is ``save.result_stale`` with
    ``published: false``: every reader hides that version."""
    project = world(tmp_path)
    op_id = new_ulid()
    handle = project.open()
    _edit(project, "first")
    saved(save_version(handle, SaveRequest("a save", op_id, "0.1.0", library=project.library)))
    _save(project, "0.2.0", "second")
    _kill_delete_at(project, tmp_path, "0.1.0", "delete.tombstoned")

    retried = stopped(save_version(handle, SaveRequest("a save", op_id, "0.1.0", library=project.library)))

    assert (retried.finding.code, retried.published) == ("save.result_stale", False)
    assert "refs/tags/v0.1.0" in _refs(project, "refs/tags/")


def test_a_deleted_version_is_matched_by_its_exact_names_only_after_its_tag_object_is_pruned(
    tmp_path: Path,
) -> None:
    """The review's P0: once ``git gc --prune=now`` dropped the deleted tag object, a prefixed name the project never
    had is ``delete.version_unknown`` and ``release.version_unknown``, and the exact former tag name ``r20.1.0``, whose
    prefix ends in a digit, and the exact semver both find the tombstone."""
    project = world(tmp_path)
    config = project.folder / "benchhand.toml"
    config.write_text(config.read_text() + '\n[git]\ntag_prefix = "r2"\n')
    project.git("commit", "-qam", "the prefix r2")
    _save(project, "0.1.0", "first")
    _save(project, "0.2.0", "second")
    first = git(project.root, "rev-parse", "refs/tags/r20.1.0")
    found = delete_version(project.open(), "r20.1.0", first)
    assert isinstance(found, Deleted), found
    git(project.root, "gc", "--quiet", "--prune=now")
    assert pygit2.Oid(hex=first) not in pygit2.Repository(str(project.root))

    typo = delete_version(project.open(), "typo-0.1.0", first)
    exact = delete_version(project.open(), "r20.1.0", first)
    semver = delete_version(project.open(), "0.1.0", first)

    assert isinstance(typo, Finding) and typo.code == "delete.version_unknown"
    assert isinstance(exact, Deleted) and isinstance(semver, Deleted)
    assert exact.record == semver.record == found.record
    assert [_code(prepare(project.open(), name)) for name in ("typo-0.1.0", "r20.1.0")] == [
        "release.version_unknown",
        "release.version_deleted",
    ]


def test_a_tombstone_under_another_tag_object_s_key_hides_and_deletes_nothing(bracket: World) -> None:
    """The review's P0: ``<P>/deleted/<0.2.0's tag object>`` names 0.1.0's valid tombstone, as a bad ref copy leaves
    it. The open reports the record invalid, and 0.2.0's tag stays visible with its build."""
    other_commit = git(bracket.root, "rev-parse", "refs/tags/v0.2.0^{commit}")
    build = _build_ref(bracket, other_commit)
    deleted = _deleted(bracket, "0.1.0")
    live = _object(bracket, "0.2.0")
    blob = git(bracket.root, "rev-parse", deleted.tombstone)
    project_id = bracket.open().project_id
    git(bracket.root, "update-ref", f"refs/benchhand/{project_id}/deleted/{live}", blob)

    opened = open_project(bracket.folder)

    assert isinstance(opened, Opened), opened
    assert "write.record_invalid" in [finding.code for finding in opened.findings]
    assert _visible(bracket) == ["0.2.0"]
    assert (_object(bracket, "0.2.0"), _refs(bracket, build)) == (live, [build])
