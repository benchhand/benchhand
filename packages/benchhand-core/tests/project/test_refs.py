# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The version store's ref helpers, B1 and B2, the tag-object writer and the ``<W>`` resolver (design-v8.7 §3;
bead bhn-gp6tx.1): a create never replaces a ref, a matching update or delete never overwrites another writer's
move, and an fsync recorder shows each barrier in its place."""

from __future__ import annotations

import errno
import os
from pathlib import Path

import pygit2
import pytest
from benchhand_core.project import refs
from benchhand_core.project.refs import (
    RefMovedError,
    RefSyncError,
    WorktreeState,
    create_ref,
    delete_ref,
    update_ref,
    write_tag,
)
from benchhand_core.project.store import Store, create_store, find_store, new_ulid, project_store_dir
from benchhand_core.storage import atomic
from git_support import git, plain_git, repository

pytestmark = pytest.mark.usefixtures(plain_git.__name__)

_TAGGER = pygit2.Signature("Ada Maker", "ada@example.invalid", 1767225600, 60)

# One sync as the recorder saw it: the (device, inode) synced, and what the watched ref named at that moment.
Event = tuple[str, tuple[int, int] | None, object]


def _store(folder: Path) -> Store:
    found = find_store(repository(folder))
    assert isinstance(found, Store)
    return found


def _identity(path: Path) -> tuple[int, int]:
    status = path.stat()
    return status.st_dev, status.st_ino


def _recorder(monkeypatch: pytest.MonkeyPatch, store: Store, name: str) -> list[Event]:
    """The fsync recorder: every sync benchhand makes from now on, in order, with the target the ref ``name`` had
    when it ran, so B1 shows as syncs before the ref names anything new and B2 as syncs after."""
    events: list[Event] = []
    real = atomic._sync

    def sync(fd: int) -> None:
        reference = store.repo.references.get(name)
        events.append(("sync", _fd_identity(fd), None if reference is None else reference.target))
        real(fd)

    monkeypatch.setattr(atomic, "_sync", sync)
    return events


def _fd_identity(fd: int) -> tuple[int, int]:
    status = os.fstat(fd)
    return status.st_dev, status.st_ino


def _commit(store: Store, message: str, parents: list[pygit2.Oid]) -> pygit2.Oid:
    tree = store.repo.TreeBuilder().write()
    return store.repo.create_commit(None, _TAGGER, _TAGGER, message, tree, parents)


def _state() -> WorktreeState:
    return WorktreeState(new_ulid(), new_ulid())


def _tip(store: Store, name: str = "refs/heads/main") -> pygit2.Oid:
    target = store.repo.references[name].target
    assert isinstance(target, pygit2.Oid)
    return target


def test_creating_an_existing_ref_raises_already_exists_error_and_keeps_its_target(tmp_path: Path) -> None:
    store = _store(tmp_path / "repo")
    name = _state().ref("head")
    first, second = store.repo.create_blob(b"first\n"), store.repo.create_blob(b"second\n")
    create_ref(store, name, first)

    with pytest.raises(pygit2.AlreadyExistsError):
        create_ref(store, name, second)

    assert store.repo.references[name].target == first


def test_a_matching_update_after_an_external_git_commit_is_refused_and_the_branch_keeps_that_commit(
    tmp_path: Path,
) -> None:
    store = _store(tmp_path / "repo")
    old = _tip(store)
    ours = _commit(store, "benchhand: v1", [old])
    git(store.workdir, "commit", "-q", "--allow-empty", "-m", "the user's commit")
    theirs = _tip(store)

    with pytest.raises(RefMovedError):
        update_ref(store, "refs/heads/main", old, ours)

    assert git(store.workdir, "rev-parse", "main") == str(theirs)


def test_a_commit_between_the_helper_s_read_and_its_move_is_refused_by_libgit2(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """libgit2 compares the ref again under its lock, so a commit that lands after the helper read the ref keeps
    its commit too."""
    store = _store(tmp_path / "repo")
    old = _tip(store)
    ours = _commit(store, "benchhand: v1", [old])
    real = refs.sync_objects

    def commit_first(*args: object, **kwargs: object) -> None:
        git(store.workdir, "commit", "-q", "--allow-empty", "-m", "the user's commit")
        real(*args, **kwargs)  # type: ignore[arg-type]

    monkeypatch.setattr(refs, "sync_objects", commit_first)
    with pytest.raises(RefMovedError):
        update_ref(store, "refs/heads/main", old, ours)

    assert git(store.workdir, "log", "-1", "--format=%s", "main") == "the user's commit"


def test_a_matching_delete_after_an_external_move_is_refused_and_the_ref_keeps_its_target(
    tmp_path: Path,
) -> None:
    store = _store(tmp_path / "repo")
    name = _state().ref("intent")
    first, moved = _commit(store, "plan", []), _commit(store, "another plan", [])
    create_ref(store, name, first)
    git(store.workdir, "update-ref", str(name), str(moved))

    with pytest.raises(RefMovedError):
        delete_ref(store, name, first)

    assert git(store.workdir, "rev-parse", str(name)) == str(moved)


def test_a_move_between_the_helper_s_read_and_its_delete_is_refused_by_libgit2(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """libgit2 compares the ref again under its lock when it deletes, so a move that lands after the helper read
    the ref keeps its target."""
    store = _store(tmp_path / "repo")
    name = _state().ref("intent")
    first, moved = _commit(store, "plan", []), _commit(store, "another plan", [])
    create_ref(store, name, first)
    real = refs._matching

    def move_after_the_read(*args: object) -> pygit2.Reference:
        reference = real(*args)  # type: ignore[arg-type]
        git(store.workdir, "update-ref", str(name), str(moved))
        return reference

    monkeypatch.setattr(refs, "_matching", move_after_the_read)
    with pytest.raises(RefMovedError) as caught:
        delete_ref(store, name, first)

    assert caught.value.found == moved
    assert git(store.workdir, "rev-parse", str(name)) == str(moved)


def test_the_fsync_recorder_shows_b1_before_a_create_and_b2_before_its_reply(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """In a repository with no ``refs/benchhand/`` yet, B2 syncs the ref file and each folder libgit2 made for
    it, up to ``refs/``, which was there."""
    store = _store(tmp_path / "repo")
    state = _state()
    name = state.ref("head")
    draft = _commit(store, "draft", [])
    events = _recorder(monkeypatch, store, name)

    create_ref(store, name, draft)
    events.append(("reply", None, store.repo.references[name].target))

    objects = store.common_dir / "objects"
    loose = store.common_dir / name
    made = [
        loose.parent,
        loose.parent.parent,
        loose.parent.parent.parent,
        store.common_dir / "refs" / "benchhand",
    ]
    assert events == [
        ("sync", _identity(objects / str(draft)[:2]), None),
        ("sync", _identity(objects), None),
        ("sync", _identity(loose), draft),
        *[("sync", _identity(folder), draft) for folder in made],
        ("sync", _identity(store.common_dir / "refs"), draft),
        ("reply", None, draft),
    ]


def test_the_fsync_recorder_shows_b1_before_a_matching_update_and_b2_before_its_reply(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    store = _store(tmp_path / "repo")
    old = _tip(store)
    version = _commit(store, "benchhand: v1", [old])
    events = _recorder(monkeypatch, store, "refs/heads/main")

    update_ref(store, "refs/heads/main", old, version)
    events.append(("reply", None, _tip(store)))

    objects = store.common_dir / "objects"
    loose = store.common_dir / "refs" / "heads" / "main"
    assert events == [
        ("sync", _identity(objects / str(version)[:2]), old),
        ("sync", _identity(objects), old),
        ("sync", _identity(loose), version),
        ("sync", _identity(loose.parent), version),
        ("reply", None, version),
    ]


def test_a_delete_of_a_packed_ref_syncs_packed_refs_and_the_common_dir(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    store = _store(tmp_path / "repo")
    name = _state().ref("pending-save")
    record = _commit(store, "pending save", [])
    create_ref(store, name, record)
    git(store.workdir, "pack-refs", "--all")
    loose = store.common_dir / name
    assert not loose.exists()
    events = _recorder(monkeypatch, store, name)

    delete_ref(store, name, record)
    events.append(("reply", None, None))

    nearest = loose.parent
    while not nearest.is_dir():
        nearest = nearest.parent
    packed = store.common_dir / "packed-refs"
    assert events == [
        ("sync", _identity(nearest), None),
        ("sync", _identity(packed), None),
        ("sync", _identity(store.common_dir), None),
        ("reply", None, None),
    ]
    assert str(name) not in packed.read_text()
    assert git(store.workdir, "for-each-ref", str(name)) == ""


def test_a_failed_b2_after_a_publishing_create_is_published_with_the_ref_in_place(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    store = _store(tmp_path / "repo")
    commit = _tip(store)
    tag = write_tag(store, name="v1.0.0", target=commit, tagger=_TAGGER, message="{}")
    real = refs.sync_folder

    def failing(folder: Path) -> None:
        if folder.name == "tags":
            raise OSError(errno.EIO, "I/O error")
        real(folder)

    monkeypatch.setattr(refs, "sync_folder", failing)
    with pytest.raises(RefSyncError) as caught:
        create_ref(store, "refs/tags/v1.0.0", tag, publishes=True)

    assert caught.value.published is True
    assert caught.value.errno == errno.EIO
    assert store.repo.references["refs/tags/v1.0.0"].target == tag


@pytest.mark.parametrize("helper", ["create", "update", "delete"])
def test_a_worktree_state_name_not_made_by_the_resolver_is_refused_and_nothing_is_written(
    tmp_path: Path, helper: str
) -> None:
    store = _store(tmp_path / "repo")
    state = _state()
    blob = store.repo.create_blob(b"head\n")
    made = state.ref("head")
    create_ref(store, made, blob)
    by_hand = f"refs/benchhand/{state.project_id}/wt/{state.worktree_id}/head"
    assert by_hand == made

    with pytest.raises(ValueError, match="only its resolver"):
        if helper == "create":
            create_ref(store, by_hand.replace("/head", "/intent"), blob)
        elif helper == "update":
            update_ref(store, by_hand, blob, store.repo.create_blob(b"other\n"))
        else:
            delete_ref(store, by_hand, blob)

    assert git(store.workdir, "for-each-ref", "--format=%(refname) %(objectname)", "refs/benchhand/") == (
        f"{made} {blob}"
    )


def test_the_resolver_names_each_state_ref_of_one_worktree_and_refuses_any_other(tmp_path: Path) -> None:
    project_id, worktree_id = new_ulid(), new_ulid()
    state = WorktreeState(project_id, worktree_id)

    assert [state.ref(kind) for kind in ("location", "head", "intent", "pending-save")] == [
        f"refs/benchhand/{project_id}/wt/{worktree_id}/{kind}"
        for kind in ("location", "head", "intent", "pending-save")
    ]
    assert WorktreeState.of(state.ref("intent"), project_id) == (state, "intent")
    assert WorktreeState.of(state.ref("intent"), new_ulid()) is None
    with pytest.raises(ValueError):
        state.ref("drafts")
    with pytest.raises(ValueError):
        WorktreeState(project_id, "main")
    with pytest.raises(ValueError):
        WorktreeState("..", worktree_id)


@pytest.mark.parametrize("first", ["8", "9", "Z"])
def test_the_resolvers_take_every_project_id_the_contract_takes_and_a_worktree_id_only_as_benchhand_makes_it(
    tmp_path: Path, first: str
) -> None:
    """config/benchhand takes any 26 Crockford characters as a project id, so a project whose id starts above 7
    keeps its <W> refs and its <C> folder; a worktree id is benchhand's own ULID, which starts at most at 7."""
    store = _store(tmp_path / "repo")
    project_id, worktree_id = first + new_ulid()[1:], new_ulid()
    state = WorktreeState(project_id, worktree_id)

    assert WorktreeState.of(state.ref("head"), project_id) == (state, "head")
    assert project_store_dir(store, project_id) == store.common_dir / "benchhand" / project_id
    with pytest.raises(ValueError):
        WorktreeState(project_id, first + worktree_id[1:])
    with pytest.raises(ValueError):
        project_store_dir(store, project_id[:-1] + "U")  # no Crockford character


def test_the_tag_object_writer_writes_the_object_and_no_ref_and_a_create_publishes_it(tmp_path: Path) -> None:
    store = _store(tmp_path / "repo")
    commit = _tip(store)
    message = '{"op_id":"01KCTESTOPERATION000000000","author":"agent"}'

    tag = write_tag(store, name="lamp-v1.0.0", target=commit, tagger=_TAGGER, message=message)

    assert git(store.workdir, "for-each-ref", "refs/tags/") == ""
    assert git(store.workdir, "cat-file", "-t", str(tag)) == "tag"
    create_ref(store, "refs/tags/lamp-v1.0.0", tag, publishes=True)
    assert git(store.workdir, "cat-file", "-p", str(tag)).splitlines() == [
        f"object {commit}",
        "type commit",
        "tag lamp-v1.0.0",
        "tagger Ada Maker <ada@example.invalid> 1767225600 +0100",
        "",
        message,
    ]
    assert git(store.workdir, "rev-parse", "lamp-v1.0.0^{commit}") == str(commit)
    git(store.workdir, "fsck", "--full", "--strict")


def test_the_tag_object_writer_refuses_a_bad_name_and_a_tagger_that_breaks_the_header(tmp_path: Path) -> None:
    store = create_store(tmp_path / "repo")
    blob = store.repo.create_blob(b"x\n")
    with pytest.raises(ValueError):
        write_tag(store, name="v1..0", target=blob, tagger=_TAGGER, message="m")
    with pytest.raises(ValueError):
        write_tag(store, name="v1", target=blob, tagger=pygit2.Signature("A <b>", "a@b"), message="m")
