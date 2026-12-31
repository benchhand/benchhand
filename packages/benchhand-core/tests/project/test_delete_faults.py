# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""Fault injection for ``version.delete`` (design-v8.7 §3 What ``published`` means, §5 Delete; §14 M5.5; bead
bhn-dvcjf.5) [VI-RI5, VI-RI7].

An ENOSPC or EIO stops the real delete of the bracket's 0.1.0 at a named step: an injected ``OSError`` at a fault
point, a failing ``fsync`` of the folder a ref's B1 or B2 syncs, or libgit2's own write of the tombstone blob or the
tag's delete in a folder it can't write. D1, the tombstone, is the commit point, so a
failure before it is ``published: false`` and leaves the version whole for a rerun, and one after it is ``published:
true``, hides the version from every reader at once, and leaves the refs that the next open settles, as the delete's
kill table says: after D1 the tag and the build, after D2 the build, after D3 nothing. Another version's tombstone
under the key the call names is no commit point of this one. These port the cases of
``KT/storage/test_atomic.py:90-134`` (a failure before the commit point publishes nothing) and
``KT/storage/test_publication.py:358-389`` (a full disk after the commit point) to the delete."""

from __future__ import annotations

import contextlib
import errno
import os
import stat
from collections.abc import Callable, Iterator
from contextlib import AbstractContextManager
from pathlib import Path

import pygit2
import pytest
from benchhand_contracts.models.envelope.envelope_schema import EnvelopeStatus
from benchhand_contracts.models.version.delete_schema import (
    VersionDeleteArguments,
    VersionDeletePublication,
    VersionDeleteResult,
    VersionDeleteStopped,
)
from benchhand_core.middleware import CallContext, CallState, Surface
from benchhand_core.project import refs
from benchhand_core.project.delete import Deleted, delete_version
from benchhand_core.project.faults import fault_hook
from benchhand_core.project.open import Opened
from benchhand_core.project.tombstones import TombstoneRecord, tombstone_of
from benchhand_core.project.ulid import new_ulid
from benchhand_core.project.versions import saved_versions
from benchhand_core.project.write_stop import WriteStopped
from benchhand_core.tools.version_delete import version_delete_body
from git_support import git, headers_unreadable

from .save_support import World, world
from .test_delete import _build_ref, _object, _refs, _save

_ENOSPC = OSError(errno.ENOSPC, "No space left on device")
_EIO = OSError(errno.EIO, "Input/output error")
_Arm = Callable[[pytest.MonkeyPatch, World], AbstractContextManager[object]]


@pytest.fixture
def bracket(tmp_path: Path) -> tuple[World, str]:
    """The bracket with 0.1.0, which has a kept build, and 0.2.0, which this worktree's head names; the ref of
    0.1.0's build."""
    project = world(tmp_path)
    commit = _save(project, "0.1.0", "first")
    _save(project, "0.2.0", "second")
    return project, _build_ref(project, commit)


def _at(point: str, failure: OSError) -> _Arm:
    """Raise ``failure`` the first time the delete crosses the fault point ``point``."""

    def arm(_: pytest.MonkeyPatch, __: World) -> AbstractContextManager[object]:
        armed = [True]

        def hook(name: str) -> None:
            if name == point and armed:
                armed.pop()
                raise failure

        return fault_hook(hook)

    return arm


def _sync_of(folder: str) -> _Arm:
    """Fail, once, the ``fsync`` of a folder named ``folder``, as a ref's B1 (``objects``) or B2 syncs it."""

    def arm(monkeypatch: pytest.MonkeyPatch, _: World) -> AbstractContextManager[object]:
        synced, armed = refs.sync_folder, [True]

        def sync_folder(path: Path) -> None:
            if Path(path).name == folder and armed:
                armed.pop()
                raise _EIO
            synced(path)

        monkeypatch.setattr(refs, "sync_folder", sync_folder)
        return contextlib.nullcontext()

    return arm


def git_dir(project: World) -> Path:
    return Path(pygit2.Repository(str(project.root)).path)


@contextlib.contextmanager
def read_only(*folders: Path) -> Iterator[None]:
    """Make each of ``folders`` read-only for the block, so libgit2 itself fails a write there: it can make no file
    or folder in it, a lock file included, and pygit2 raises its ``GitError``."""
    modes = {folder: stat.S_IMODE(folder.stat().st_mode) for folder in folders}
    for folder in folders:
        folder.chmod(0o555)
    try:
        yield
    finally:
        for folder, mode in modes.items():
            folder.chmod(mode)


def objects_of(project: World) -> list[Path]:
    """``objects/`` and each folder in it, so libgit2 can write no object."""
    objects = git_dir(project) / "objects"
    return [objects, *(each for each in objects.iterdir() if each.is_dir())]


def libgit2_fails(folders: Callable[[World], list[Path]], point: str | None = None) -> _Arm:
    """Make ``folders`` read-only from the fault point ``point`` on, or from the start: libgit2's own write there
    fails, not a call before it."""

    def arm(_: pytest.MonkeyPatch, project: World) -> AbstractContextManager[object]:
        if os.geteuid() == 0:
            pytest.skip("root writes to a read-only folder")
        stack = contextlib.ExitStack()
        if point is None:
            stack.enter_context(read_only(*folders(project)))
            return stack
        armed = [True]

        def hook(name: str) -> None:
            if name == point and armed:
                armed.pop()
                stack.enter_context(read_only(*folders(project)))

        stack.enter_context(fault_hook(hook))
        return stack

    return arm


def packed_refs_garbled(point: str) -> _Arm:
    """From the fault point ``point`` until the block ends, a ``packed-refs`` libgit2 can't parse, so the next ref
    delete, which rewrites it, fails in libgit2 with its generic ``GitError``, not an ``OSError``."""

    def arm(_: pytest.MonkeyPatch, project: World) -> AbstractContextManager[object]:
        packed = git_dir(project) / "packed-refs"
        kept = packed.read_bytes() if packed.exists() else None
        stack, armed = contextlib.ExitStack(), [True]

        def restore() -> None:
            if kept is None:
                packed.unlink(missing_ok=True)
            else:
                packed.write_bytes(kept)

        def hook(name: str) -> None:
            if name == point and armed:
                armed.pop()
                stack.callback(restore)
                packed.write_bytes(b"not a packed-refs line\n")

        stack.enter_context(fault_hook(hook))
        return stack

    return arm


def _stopped(opened: Opened, project: World, arm: _Arm) -> WriteStopped:
    tag_object = _object(project, "0.1.0")
    with pytest.MonkeyPatch.context() as monkeypatch, arm(monkeypatch, project):
        found = delete_version(opened, "0.1.0", tag_object)
    assert isinstance(found, WriteStopped), found
    return found


def _state(project: World, opened: Opened, build: str) -> tuple[list[str], bool, int, list[str]]:
    """Read without an open, so nothing is settled: the version tags, whether 0.1.0's build is kept, the number of
    tombstones, and the versions every reader lists."""
    repo = pygit2.Repository(str(project.root))
    listed = saved_versions(repo, opened.project_id, opened.project_path).tags
    return (
        git(project.root, "tag", "--list").splitlines(),
        _refs(project, build) == [build],
        len(_refs(project, f"refs/benchhand/{opened.project_id}/deleted/")),
        sorted(tag.version for tag in listed),
    )


_BEFORE = [
    ("tombstone-blob-enospc", _at("delete.recording", _ENOSPC), "store.write_failed"),
    ("tombstone-b1-eio", _sync_of("objects"), "store.write_failed"),
    ("tombstone-blob-libgit2", libgit2_fails(objects_of), "store.write_failed"),
]


@pytest.mark.parametrize(("arm", "code"), [row[1:] for row in _BEFORE], ids=[row[0] for row in _BEFORE])
def test_enospc_and_eio_before_the_tombstone_are_unpublished_and_leave_the_version_for_a_rerun(
    bracket: tuple[World, str], arm: _Arm, code: str
) -> None:
    project, build = bracket
    opened = project.open()

    found = _stopped(opened, project, arm)

    assert (found.finding.code, found.published) == (code, False)
    assert _state(project, opened, build) == (["v0.1.0", "v0.2.0"], True, 0, ["0.1.0", "0.2.0"])
    assert isinstance(delete_version(project.open(), "0.1.0", _object(project, "0.1.0")), Deleted)
    assert _state(project, opened, build) == (["v0.2.0"], False, 1, ["0.2.0"])


_AFTER = [
    # the step, its failure and code, then the tags and whether the build is kept until the next open settles them
    ("tombstone-enospc", _at("ref.created", _ENOSPC), "store.write_failed", ["v0.1.0", "v0.2.0"], True),
    ("tombstone-b2-eio", _sync_of("deleted"), "store.sync_failed", ["v0.1.0", "v0.2.0"], True),
    ("untag-b2-eio", _sync_of("tags"), "store.sync_failed", ["v0.2.0"], True),
    (
        "untag-packed-refs-garbled",
        packed_refs_garbled("ref.created"),
        "store.write_failed",
        ["v0.1.0", "v0.2.0"],
        True,
    ),
    (
        "untag-libgit2",
        libgit2_fails(lambda p: [git_dir(p) / "refs/tags"], "ref.created"),
        "store.write_failed",
        ["v0.1.0", "v0.2.0"],
        True,
    ),
    ("unbuild-b2-eio", _sync_of("builds"), "store.sync_failed", ["v0.2.0"], False),
]


@pytest.mark.parametrize(
    ("arm", "code", "tags", "kept"), [row[1:] for row in _AFTER], ids=[row[0] for row in _AFTER]
)
def test_enospc_and_eio_after_the_tombstone_are_published_hide_the_version_and_the_open_settles_the_rest(
    bracket: tuple[World, str], arm: _Arm, code: str, tags: list[str], kept: bool
) -> None:
    project, build = bracket
    opened = project.open()

    found = _stopped(opened, project, arm)

    assert (found.finding.code, found.published) == (code, True)
    assert _state(project, opened, build) == (tags, kept, 1, ["0.2.0"])
    project.open()
    assert _state(project, opened, build) == (["v0.2.0"], False, 1, ["0.2.0"])


def test_a_failed_sweep_with_another_versions_tombstoned_object_is_unpublished_and_deletes_nothing(
    bracket: tuple[World, str],
) -> None:
    project, build = bracket
    first = _object(project, "0.1.0")
    assert isinstance(delete_version(project.open(), "0.1.0", first), Deleted)
    opened = project.open()
    gone = f"refs/benchhand/{opened.project_id}/wt/{new_ulid()}/head"
    git(project.root, "update-ref", gone, "HEAD")  # a gone worktree's state, so the sweep has a ref to delete

    with pytest.MonkeyPatch.context() as monkeypatch, _at("sweep.clearing", _EIO)(monkeypatch, project):
        found = delete_version(opened, "0.2.0", first)  # live 0.2.0, with 0.1.0's tombstoned tag object

    assert isinstance(found, WriteStopped), found
    assert (found.finding.code, found.published) == ("store.write_failed", False)
    assert "0.2.0 isn't deleted" in found.finding.message
    assert _state(project, opened, build) == (["v0.2.0"], False, 1, ["0.2.0"])
    assert _refs(project, gone) == [gone]


@pytest.mark.parametrize(
    ("arm", "published"),
    [(_at("delete.recording", _ENOSPC), False), (_at("ref.created", _ENOSPC), True)],
    ids=["before-the-tombstone", "after-the-tombstone"],
)
def test_the_tool_gives_published_on_the_error_whose_finding_alone_doesnt_say(
    bracket: tuple[World, str], arm: _Arm, published: bool
) -> None:
    project, build = bracket
    opened = project.open()
    where = CallContext(
        project_root=project.folder,
        session_id="s",
        call_id=f"c-{new_ulid()}",
        benchhand_version="0.3.0",
        surface=Surface.mcp,
    )
    call = CallState(descriptor=None, context=where)
    call.input = VersionDeleteArguments(version="0.1.0", tag_object=_object(project, "0.1.0"))

    with pytest.MonkeyPatch.context() as monkeypatch, arm(monkeypatch, project):
        found = version_delete_body()(call)

    assert (found.status, [each.code for each in found.findings]) == (
        EnvelopeStatus.error,
        ["store.write_failed"],
    )
    assert VersionDeleteResult.model_validate(found.payload).root == VersionDeleteStopped(
        publication=VersionDeletePublication("published" if published else "not_published")
    )
    assert _state(project, opened, build)[2:] == ((1, ["0.2.0"]) if published else (0, ["0.1.0", "0.2.0"]))


def _tombstone_lookup_fails(monkeypatch: pytest.MonkeyPatch, failing: Callable[[], bool], name: str) -> None:
    """While ``failing()`` holds, the lookup of the tombstone ref ``name`` inside ``tombstones._read`` raises
    :class:`pygit2.GitError`: the ``get`` of ``tombstone_of`` before it finds the ref, and the one after fails. Both
    reach libgit2 through ``Repository.lookup_reference``."""
    lookup = pygit2.Repository.lookup_reference
    seen: list[str] = []

    def flaky(repo: pygit2.Repository, key: str) -> pygit2.Reference:
        if failing() and key == name:
            seen.append(key)
            if len(seen) % 2 == 0:
                raise pygit2.GitError(f"{key} can't be read")
        return lookup(repo, key)

    monkeypatch.setattr(pygit2.Repository, "lookup_reference", flaky)


_UNREADABLE = {
    "header": lambda monkeypatch, failing, _name: headers_unreadable(monkeypatch, failing),
    "lookup": _tombstone_lookup_fails,
}


@pytest.mark.parametrize(
    ("point", "unreadable", "publication"),
    [
        ("delete.recording", "header", "not_published"),
        ("ref.created", "header", "unknown"),
        ("ref.created", "lookup", "unknown"),
    ],
    ids=["header-before-the-tombstone", "header-after-the-tombstone", "lookup-after-the-tombstone"],
)
def test_a_tombstone_that_cant_be_read_is_publication_unknown_and_a_rerun_settles_it(
    bracket: tuple[World, str], point: str, unreadable: str, publication: str
) -> None:
    """libgit2 can't read the tombstone ref, or its blob's header, once the disk fails: the tombstone the write
    created at ref.created is unknown, never not_published, and an absent ref is proof enough before it. With reads
    back, the rerun finds the original tombstone."""
    project, build = bracket
    opened = project.open()
    where = CallContext(
        project_root=project.folder,
        session_id="s",
        call_id=f"c-{new_ulid()}",
        benchhand_version="0.3.0",
        surface=Surface.mcp,
    )
    call = CallState(descriptor=None, context=where)
    tag_object = _object(project, "0.1.0")
    call.input = VersionDeleteArguments(version="0.1.0", tag_object=tag_object)
    failing: list[bool] = []

    def failed_disk(name: str) -> None:
        if name == point and not failing:
            failing.append(True)
            raise _EIO

    with pytest.MonkeyPatch.context() as monkeypatch, fault_hook(failed_disk):
        _UNREADABLE[unreadable](
            monkeypatch, lambda: bool(failing), refs.tombstone_ref(opened.project_id, tag_object)
        )
        found = version_delete_body()(call)

    assert (found.status, [each.code for each in found.findings]) == (
        EnvelopeStatus.error,
        ["store.write_failed"],
    )
    assert VersionDeleteResult.model_validate(found.payload).root == VersionDeleteStopped(
        publication=VersionDeletePublication(publication)
    )
    deleted = publication == "unknown"
    assert ("couldn't be read" in found.findings[0].message) is deleted
    assert _state(project, opened, build)[2:] == ((1, ["0.2.0"]) if deleted else (0, ["0.1.0", "0.2.0"]))
    tombstone = tombstone_of(pygit2.Repository(str(project.root)), opened.project_id, tag_object)
    assert isinstance(tombstone, TombstoneRecord) is deleted, tombstone
    assert isinstance(delete_version(project.open(), "0.1.0", tag_object), Deleted)
    assert _state(project, opened, build)[2:] == (1, ["0.2.0"])
