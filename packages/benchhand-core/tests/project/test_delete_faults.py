# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""Fault injection for ``version.delete`` (design-v8.7 §3 What ``published`` means, §5 Delete; §14 M5.5; bead
bhn-dvcjf.5) [VI-RI5, VI-RI7].

An ENOSPC or EIO stops the real delete of the bracket's 0.1.0 at a named step: an injected ``OSError`` at a fault
point, or a failing ``fsync`` of the folder a ref's B1 or B2 syncs. D1, the tombstone, is the commit point, so a
failure before it is ``published: false`` and leaves the version whole for a rerun, and one after it is ``published:
true``, hides the version from every reader at once, and leaves the refs that the next open settles, as the delete's
kill table says: after D1 the tag and the build, after D2 the build, after D3 nothing. These port the cases of
``KT/storage/test_atomic.py:90-134`` (a failure before the commit point publishes nothing) and
``KT/storage/test_publication.py:358-389`` (a full disk after the commit point) to the delete."""

from __future__ import annotations

import contextlib
import errno
from collections.abc import Callable
from contextlib import AbstractContextManager
from pathlib import Path

import pygit2
import pytest
from benchhand_core.project import refs
from benchhand_core.project.delete import Deleted, delete_version
from benchhand_core.project.faults import fault_hook
from benchhand_core.project.open import Opened
from benchhand_core.project.versions import saved_versions
from benchhand_core.project.write_stop import WriteStopped
from git_support import git

from .save_support import World, world
from .test_delete import _build_ref, _object, _refs, _save

_ENOSPC = OSError(errno.ENOSPC, "No space left on device")
_EIO = OSError(errno.EIO, "Input/output error")
_Arm = Callable[[pytest.MonkeyPatch], AbstractContextManager[object]]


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

    def arm(_: pytest.MonkeyPatch) -> AbstractContextManager[object]:
        armed = [True]

        def hook(name: str) -> None:
            if name == point and armed:
                armed.pop()
                raise failure

        return fault_hook(hook)

    return arm


def _sync_of(folder: str) -> _Arm:
    """Fail, once, the ``fsync`` of a folder named ``folder``, as a ref's B1 (``objects``) or B2 syncs it."""

    def arm(monkeypatch: pytest.MonkeyPatch) -> AbstractContextManager[object]:
        synced, armed = refs.sync_folder, [True]

        def sync_folder(path: Path) -> None:
            if Path(path).name == folder and armed:
                armed.pop()
                raise _EIO
            synced(path)

        monkeypatch.setattr(refs, "sync_folder", sync_folder)
        return contextlib.nullcontext()

    return arm


def _stopped(opened: Opened, project: World, arm: _Arm) -> WriteStopped:
    tag_object = _object(project, "0.1.0")
    with pytest.MonkeyPatch.context() as monkeypatch, arm(monkeypatch):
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
