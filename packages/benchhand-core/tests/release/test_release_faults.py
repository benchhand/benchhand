# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""Fault injection for ``release.compose`` (design-v8.7 §3 What ``published`` means, §5 Release and its kill table;
§14 M5.5; bead bhn-dvcjf.5) [VI-RI5].

An ENOSPC or EIO stops the real compose of the lamp's approved release at a named step: an injected ``OSError`` at a
fault point or in the zip's write, a failing ``fsync`` of the folder a ref's B1 or B2 syncs, or a pending ref's delete
that fails. The release tag is the commit point. A failure before it is ``published: false``: no tag, the approval
stays pending, the open reports ``release.interrupted``, and a rerun composes and tags the release, as the kill
table's rows for the pending ref and the zip link say. A failure after it is ``published: true``: the tag stands, and
the open leaves no release pending, as its last row says. These port ``KT/storage/test_atomic.py:90-134`` (nothing
published before the commit point, no temporary file left) and ``KT/storage/test_publication.py:358-389`` (a full disk
after the commit point) to the release."""

from __future__ import annotations

import contextlib
import errno
from collections.abc import Callable
from contextlib import AbstractContextManager
from pathlib import Path

import pytest
from benchhand_core.project import refs
from benchhand_core.project.faults import fault_hook
from benchhand_core.project.write_stop import WriteStopped
from benchhand_core.release import archive
from benchhand_core.release import compose as composing
from benchhand_core.release.compose import Composed, compose
from project.save_support import World

from release.test_release import _code
from release.test_release_compose import approved, exports, repo_of
from release.test_release_compose import lamp as lamp
from release.test_release_compose import no_signing_key as no_signing_key
from release.test_release_tag import _codes, _release_tags

_ENOSPC = OSError(errno.ENOSPC, "No space left on device")
_EIO = OSError(errno.EIO, "Input/output error")
_Arm = Callable[[pytest.MonkeyPatch], AbstractContextManager[object]]


def _at(point: str) -> _Arm:
    """ENOSPC the first time the compose crosses the fault point ``point``."""

    def arm(_: pytest.MonkeyPatch) -> AbstractContextManager[object]:
        armed = [True]

        def hook(name: str) -> None:
            if name == point and armed:
                armed.pop()
                raise _ENOSPC

        return fault_hook(hook)

    return arm


def _full_zip(monkeypatch: pytest.MonkeyPatch) -> AbstractContextManager[object]:
    """ENOSPC partway through the zip's temporary file."""

    def write_zip(out: object, entries: object) -> None:
        out.write(b"PK\x03\x04 the first bytes")  # type: ignore[attr-defined]
        raise _ENOSPC

    monkeypatch.setattr(archive, "write_zip", write_zip)
    return contextlib.nullcontext()


def _sync_of(folder: str) -> _Arm:
    """EIO, once, from the ``fsync`` of a folder named ``folder``, as a ref's B1 (``objects``) or B2 syncs it."""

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


def _full_pending_delete(monkeypatch: pytest.MonkeyPatch) -> AbstractContextManager[object]:
    """ENOSPC from the pending ref's delete, as a ``packed-refs`` rewrite on a full disk gives it: the ref stays."""

    def delete_ref(*_: object) -> None:
        raise _ENOSPC

    monkeypatch.setattr(composing, "delete_ref", delete_ref)
    return contextlib.nullcontext()


def _stopped(project: World, version: str, arm: _Arm) -> WriteStopped:
    opened = project.open()
    with pytest.MonkeyPatch.context() as monkeypatch, arm(monkeypatch):
        found = compose(opened, version)
    assert isinstance(found, WriteStopped), found
    return found


_BEFORE = [
    # the step, its failure, the code, and the zips left in exports/
    ("zip-enospc", _full_zip, "release.exports_unusable", 0),
    ("tag-object-enospc", _at("release.tagging"), "store.write_failed", 1),
    ("tag-b1-eio", _sync_of("objects"), "store.write_failed", 1),
]


@pytest.mark.parametrize(
    ("arm", "code", "zips"), [row[1:] for row in _BEFORE], ids=[row[0] for row in _BEFORE]
)
def test_enospc_and_eio_before_the_release_tag_are_unpublished_and_a_rerun_tags_the_release(
    lamp: tuple[World, str], arm: _Arm, code: str, zips: int
) -> None:
    project, version = lamp
    stored = approved(project, version)

    found = _stopped(project, version, arm)

    assert (found.finding.code, found.published) == (code, False)
    assert (_release_tags(project), len(exports(project))) == ([], zips)
    assert repo_of(project).references.get(stored.ref) is not None
    assert _codes(project) == ["release.interrupted"]
    issued = compose(project.open(), version)
    assert isinstance(issued, Composed), issued
    assert (_release_tags(project), list(exports(project))) == ([issued.release_tag], [Path(issued.zip).name])
    assert repo_of(project).references.get(stored.ref) is None


_AFTER = [
    # the step, its failure, the code, and whether the pending ref is left for the open
    ("tag-enospc", _at("ref.created"), "store.write_failed", True),
    ("pending-delete-enospc", _full_pending_delete, "store.write_failed", True),
    ("pending-delete-b2-eio", _sync_of("release-pending"), "store.sync_failed", False),
]


@pytest.mark.parametrize(("arm", "code", "left"), [row[1:] for row in _AFTER], ids=[row[0] for row in _AFTER])
def test_enospc_and_eio_after_the_release_tag_are_published_and_the_open_leaves_nothing_pending(
    lamp: tuple[World, str], arm: _Arm, code: str, left: bool
) -> None:
    project, version = lamp
    stored = approved(project, version)

    found = _stopped(project, version, arm)

    assert (found.finding.code, found.published) == (code, True)
    tag = f"refs/tags/release/v{version}"
    assert (_release_tags(project), len(exports(project))) == ([tag], 1)
    assert (repo_of(project).references.get(stored.ref) is not None) is left
    assert _codes(project) == []
    assert repo_of(project).references.get(stored.ref) is None
    assert _code(compose(project.open(), version)) == "release.released"
    assert _release_tags(project) == [tag]
