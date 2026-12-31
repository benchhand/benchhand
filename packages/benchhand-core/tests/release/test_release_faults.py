# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""Fault injection for ``release.compose`` (design-v8.7 §3 What ``published`` means, §5 Release and its kill table;
§14 M5.5; bead bhn-dvcjf.5) [VI-RI5].

An ENOSPC or EIO stops the real compose of the lamp's approved release at a named step: an injected ``OSError`` at a
fault point or in the zip's write, a failing ``fsync`` of the folder a ref's B1 or B2 syncs, or libgit2's own write
of the tag object, the tag or the pending ref's delete in a folder it can't write. The release tag is the commit
point. A failure before it is ``published: false``: no tag, the approval stays pending, the open reports
``release.interrupted``, and a rerun composes and tags the release, as the kill table's rows for the pending ref and
the zip link say. A failure after it is ``published: true``: the tag stands, and the open leaves no release pending,
as its last row says. A tag of the release's name that holds another approval is no commit point of this one. These
port ``KT/storage/test_atomic.py:90-134`` (nothing published before the commit point, no temporary file left) and
``KT/storage/test_publication.py:358-389`` (a full disk after the commit point) to the release."""

from __future__ import annotations

import contextlib
import errno
from collections.abc import Callable
from contextlib import AbstractContextManager
from pathlib import Path

import pytest
from benchhand_contracts.models.envelope.envelope_schema import EnvelopeStatus
from benchhand_contracts.models.release.compose_schema import (
    ReleaseComposeArguments,
    ReleaseComposePublication,
    ReleaseComposeResult,
    ReleaseComposeStopped,
)
from benchhand_core.middleware import CallState
from benchhand_core.project import refs
from benchhand_core.project.faults import fault_hook
from benchhand_core.project.write_stop import WriteStopped
from benchhand_core.release import archive
from benchhand_core.release.compose import Composed, compose
from benchhand_core.tools.release_tools import release_compose_body
from git_support import git, headers_unreadable
from kernel.test_built_version import context
from project.save_support import World
from project.test_delete_faults import git_dir, libgit2_fails, objects_of, packed_refs_garbled

from release.test_release import _code
from release.test_release_compose import approved, exports, repo_of
from release.test_release_compose import lamp as lamp
from release.test_release_compose import no_signing_key as no_signing_key
from release.test_release_tag import _codes, _release_tags

_ENOSPC = OSError(errno.ENOSPC, "No space left on device")
_EIO = OSError(errno.EIO, "Input/output error")
_Arm = Callable[[pytest.MonkeyPatch, World], AbstractContextManager[object]]


def _at(point: str) -> _Arm:
    """ENOSPC the first time the compose crosses the fault point ``point``."""

    def arm(_: pytest.MonkeyPatch, __: World) -> AbstractContextManager[object]:
        armed = [True]

        def hook(name: str) -> None:
            if name == point and armed:
                armed.pop()
                raise _ENOSPC

        return fault_hook(hook)

    return arm


def _full_zip(monkeypatch: pytest.MonkeyPatch, _: World) -> AbstractContextManager[object]:
    """ENOSPC partway through the zip's temporary file."""

    def write_zip(out: object, entries: object) -> None:
        out.write(b"PK\x03\x04 the first bytes")  # type: ignore[attr-defined]
        raise _ENOSPC

    monkeypatch.setattr(archive, "write_zip", write_zip)
    return contextlib.nullcontext()


def _sync_of(folder: str) -> _Arm:
    """EIO, once, from the ``fsync`` of a folder named ``folder``, as a ref's B1 (``objects``) or B2 syncs it."""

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


def _pending_folder(project: World) -> list[Path]:
    """The folder of the pending ref, where libgit2 makes the lock file of its delete."""
    return list(git_dir(project).glob("refs/benchhand/*/release-pending"))


def _stopped(project: World, version: str, arm: _Arm) -> WriteStopped:
    opened = project.open()
    with pytest.MonkeyPatch.context() as monkeypatch, arm(monkeypatch, project):
        found = compose(opened, version)
    assert isinstance(found, WriteStopped), found
    return found


_BEFORE = [
    # the step, its failure, the code, and the zips left in exports/
    ("zip-enospc", _full_zip, "release.exports_unusable", 0),
    ("tag-object-enospc", _at("release.tagging"), "store.write_failed", 1),
    ("tag-b1-eio", _sync_of("objects"), "store.write_failed", 1),
    ("tag-object-libgit2", libgit2_fails(objects_of), "store.write_failed", 1),
    (
        "tag-ref-libgit2",
        libgit2_fails(lambda project: [git_dir(project) / "refs/tags"]),
        "store.write_failed",
        1,
    ),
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
    ("pending-delete-libgit2", libgit2_fails(_pending_folder, "ref.created"), "store.write_failed", True),
    ("pending-delete-packed-refs-garbled", packed_refs_garbled("ref.created"), "store.write_failed", True),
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


def test_a_foreign_tag_of_the_release_name_at_a_failed_tagging_is_unpublished_and_stays(
    lamp: tuple[World, str],
) -> None:
    project, version = lamp
    stored = approved(project, version)
    tag = f"refs/tags/release/v{version}"
    imported: list[str] = []

    def fetched_then_full(name: str) -> None:
        if (
            name == "release.tagging"
        ):  # a fetch brings a tag of that name from another approval, then the disk fills
            git(project.root, "tag", "-a", "-m", "another approval", f"release/v{version}", "HEAD")
            imported.append(git(project.root, "rev-parse", tag))
            raise _ENOSPC

    opened = project.open()
    with fault_hook(fetched_then_full):
        found = compose(opened, version)

    assert isinstance(found, WriteStopped), found
    assert (found.finding.code, found.published) == ("store.write_failed", False)
    assert "isn't issued yet" in found.finding.message
    assert repo_of(project).references.get(stored.ref) is not None
    assert ([git(project.root, "rev-parse", tag)], _release_tags(project)) == (imported, [tag])


@pytest.mark.parametrize(
    ("arm", "published"),
    [(_at("release.tagging"), False), (_at("ref.created"), True)],
    ids=["before-the-tag", "after-the-tag"],
)
def test_the_tool_gives_published_on_the_error_whose_finding_alone_doesnt_say(
    lamp: tuple[World, str], arm: _Arm, published: bool
) -> None:
    project, version = lamp
    approved(project, version)
    call = CallState(descriptor=None, context=context(project.folder))
    call.input = ReleaseComposeArguments(version=version)

    with pytest.MonkeyPatch.context() as monkeypatch, arm(monkeypatch, project):
        found = release_compose_body()(call)

    assert (found.status, [each.code for each in found.findings]) == (
        EnvelopeStatus.error,
        ["store.write_failed"],
    )
    assert ReleaseComposeResult.model_validate(found.payload).root == ReleaseComposeStopped(
        publication=ReleaseComposePublication("published" if published else "not_published")
    )
    assert _release_tags(project) == ([f"refs/tags/release/v{version}"] if published else [])


@pytest.mark.parametrize(
    ("point", "publication"),
    [("release.tagging", "not_published"), ("ref.created", "unknown")],
    ids=["before-the-tag", "after-the-tag"],
)
def test_a_release_tag_whose_object_cant_be_read_is_publication_unknown_and_a_rerun_settles_it(
    lamp: tuple[World, str], point: str, publication: str
) -> None:
    """libgit2 can't read an object's header once the disk fails: the release tag the write created at ref.created is
    unknown, never not_published, and an absent ref is proof enough before it. With reads back, the rerun finds it."""
    project, version = lamp
    stored = approved(project, version)
    call = CallState(descriptor=None, context=context(project.folder))
    call.input = ReleaseComposeArguments(version=version)
    failing: list[bool] = []

    def failed_disk(name: str) -> None:
        if name == point and not failing:
            failing.append(True)
            raise _EIO

    with pytest.MonkeyPatch.context() as monkeypatch, fault_hook(failed_disk):
        headers_unreadable(monkeypatch, lambda: bool(failing))
        found = release_compose_body()(call)

    assert (found.status, [each.code for each in found.findings]) == (
        EnvelopeStatus.error,
        ["store.write_failed"],
    )
    assert ReleaseComposeResult.model_validate(found.payload).root == ReleaseComposeStopped(
        publication=ReleaseComposePublication(publication)
    )
    tagged = publication == "unknown"
    assert ("couldn't be read" in found.findings[0].message) is tagged
    assert _release_tags(project) == ([f"refs/tags/release/v{version}"] if tagged else [])
    settled = compose(project.open(), version)
    assert isinstance(settled, Composed) is (not tagged), settled
    assert _release_tags(project) == [f"refs/tags/release/v{version}"]
    assert repo_of(project).references.get(stored.ref) is None
