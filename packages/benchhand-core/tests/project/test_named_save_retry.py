# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""A named save's retry credits a version only on evidence (design-v8.7 §5 Named save step 1; bead bhn-jnnwd).

A tag that carries the call's ``op_id`` proves nothing by itself: a tag made again on another commit, with the same
message, carries the same ``op_id``. A retry says ``published: true`` only when the save's stored result, or a
pending record of it in any worktree, names the tag object that the tag's ref names now, read again after the
ref's sync. Each test saves a real project in a real repository through ``save_version``, then moves, deletes or
copies its tag as ordinary git would."""

from __future__ import annotations

import errno
from collections.abc import Callable
from pathlib import Path

import pygit2
import pytest
from benchhand_core.project import named_save, refs
from benchhand_core.project.named_save import Saved, SaveRequest, SaveStopped, save_version
from benchhand_core.project.open import Opened, open_project
from benchhand_core.project.ulid import new_ulid
from benchhand_core.project.versions import saved_versions
from git_support import git, plain_git

from .save_support import World, pending, saved, stopped, tags, world

__all__ = ["plain_git"]

_SIGNATURE = pygit2.Signature("benchhand", "benchhand@localhost")
_TAG = "refs/tags/v0.1.0"
_AT = pytest.mark.parametrize("refused_before", [False, True], ids=["step-1", "refused-before-step-1"])


@pytest.fixture
def bracket(tmp_path: Path) -> World:
    return world(tmp_path)


def _first(bracket: World, opened: Opened | None = None) -> tuple[str, Saved]:
    op_id = new_ulid()
    request = SaveRequest("a save", op_id, library=bracket.library)
    return op_id, saved(save_version(opened or bracket.open(), request))


def _retry(
    bracket: World, op_id: str, opened: Opened | None = None, *, refused_before: bool = False
) -> Saved | SaveStopped:
    """The retry of ``op_id``, through a handle opened before a sparse checkout that hides the project's parts when
    ``refused_before``, which step 0 refuses before step 1."""
    opened = opened or bracket.open()
    if refused_before:
        bracket.git("sparse-checkout", "set", "--no-cone", "/*", "!/parts/")
    return save_version(opened, SaveRequest("a save", op_id, library=bracket.library))


def _retagged(bracket: World, version: Saved, name: str = "v0.1.0", *, replace: bool = True) -> pygit2.Oid:
    """``name`` made on another commit with ``version``'s tree and tag message, as ``git tag -f -F`` makes it:
    the same manifest and the same ``op_id``, a new tag object, which it returns."""
    repo = pygit2.Repository(str(bracket.root))
    message = repo[version.tag_object].peel(pygit2.Tag).message
    tree = repo[version.version_commit].peel(pygit2.Commit).tree_id
    other = repo.create_commit(
        None, _SIGNATURE, _SIGNATURE, "another commit\n", tree, [version.version_commit]
    )
    if replace:
        repo.references.delete(f"refs/tags/{name}")
    made = repo.create_tag(name, other, pygit2.enums.ObjectType.COMMIT, _SIGNATURE, message)
    assert made != version.tag_object
    return made


def _results(bracket: World) -> list[str]:
    repo = pygit2.Repository(str(bracket.root))
    return [name for name in repo.references if "/results/" in name]


def _expired(bracket: World) -> None:
    """Every stored result gone, as its expiry leaves it."""
    repo = pygit2.Repository(str(bracket.root))
    for name in _results(bracket):
        repo.references.delete(name)


def _unreadable(bracket: World) -> None:
    """Every stored result pointed at a blob that is no result."""
    repo = pygit2.Repository(str(bracket.root))
    junk = repo.create_blob(b"not a result\n")
    for name in _results(bracket):
        repo.references.create(name, junk, force=True)


def _failing_tag_sync(monkeypatch: pytest.MonkeyPatch) -> None:
    synced = refs.sync_file

    def sync_file(path: Path) -> None:
        if path.as_posix().endswith("/refs/tags/v0.1.0"):
            raise OSError(errno.EIO, "Input/output error")
        synced(path)

    monkeypatch.setattr(refs, "sync_file", sync_file)


def _linked(bracket: World, tmp_path: Path) -> Opened:
    linked = tmp_path / "linked"
    bracket.git("worktree", "add", "-q", "-b", "side", str(linked))
    opened = open_project(linked)
    assert isinstance(opened, Opened)
    return opened


def _state(root: Path) -> str:
    return git(root, "for-each-ref", "--format=%(refname) %(objectname)", "refs/benchhand/")


@_AT
def test_an_honest_retry_of_a_published_save_gets_its_whole_reply(
    bracket: World, refused_before: bool
) -> None:
    """The tag untouched and its stored result in place: the retry gives the same version, findings, checks and
    suggestion, and a refusal before step 1 says ``published: true``."""
    op_id, first = _first(bracket)
    if refused_before:
        refused = stopped(_retry(bracket, op_id, refused_before=True))
        assert (refused.finding.code, refused.published) == ("git.sparse_checkout", True)
        return
    again = saved(_retry(bracket, op_id))
    assert again.retried
    assert again.published
    assert (
        again.version,
        again.tag,
        again.tag_object,
        again.version_commit,
        again.base,
        again.disposition,
        again.checks,
        again.suggestion,
        [finding.code for finding in again.findings],
    ) == (
        first.version,
        first.tag,
        first.tag_object,
        first.version_commit,
        first.base,
        first.disposition,
        first.checks,
        first.suggestion,
        [finding.code for finding in first.findings],
    )


@pytest.mark.parametrize(
    ("reply", "code"),
    [(_expired, "save.result_expired"), (_unreadable, "store.format_unknown")],
    ids=["expired", "invalid"],
)
@_AT
def test_retagged_own_save_without_a_readable_reply_is_unpublished(
    bracket: World, reply: Callable[[World], None], code: str, refused_before: bool
) -> None:
    """The tag made again on another commit with the same manifest and message, and its stored result gone or
    unreadable: nothing shows this ``op_id``'s save published the tag, so the retry credits no version."""
    op_id, first = _first(bracket)
    _retagged(bracket, first)
    reply(bracket)
    refused = stopped(_retry(bracket, op_id, refused_before=refused_before))
    assert (refused.finding.code, refused.published) == (
        "git.sparse_checkout" if refused_before else code,
        False,
    )
    assert tags(bracket.root) == ["v0.1.0"]


@_AT
def test_retry_does_not_credit_a_result_for_another_op_id(bracket: World, refused_before: bool) -> None:
    """Two genuine saves, both tags intact, and the first save's result ref repaired onto the second's valid result
    blob: the blob records another ``op_id``, so the first save's retry reads it as unreadable and credits no
    version, never the second save's reply."""
    op_id, first = _first(bracket)
    (bracket.folder / "spec.md").write_text("A bracket, edited.\n")
    _, second = _first(bracket)
    assert first.tag != second.tag
    repo = pygit2.Repository(str(bracket.root))
    mine = next(name for name in _results(bracket) if name.endswith(f"/{op_id}"))
    other = next(name for name in _results(bracket) if not name.endswith(f"/{op_id}"))
    repo.references.create(mine, repo.references[other].target, force=True)
    refused = stopped(_retry(bracket, op_id, refused_before=refused_before))
    assert (refused.finding.code, refused.published) == (
        "git.sparse_checkout" if refused_before else "write.record_invalid",
        False,
    )
    assert tags(bracket.root) == [first.tag, second.tag]


def test_an_expired_reply_of_an_untouched_tag_credits_no_version(bracket: World) -> None:
    """A tag made again is indistinguishable from the original by its message, so an expired reply never credits a
    version, even when the tag is untouched."""
    op_id, _ = _first(bracket)
    _expired(bracket)
    refused = stopped(_retry(bracket, op_id))
    assert (refused.finding.code, refused.finding.subject, refused.published) == (
        "save.result_expired",
        "v0.1.0",
        False,
    )


def test_retagged_own_save_is_stale_even_when_tag_sync_fails(
    bracket: World, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The stored result kept, the tag made again and its sync failing: the result names another tag object, so
    the retry is ``save.result_stale``, not a sync failure that says the version is published."""
    op_id, first = _first(bracket)
    _retagged(bracket, first)
    _failing_tag_sync(monkeypatch)
    refused = stopped(_retry(bracket, op_id))
    assert (refused.finding.code, refused.finding.subject, refused.published) == (
        "save.result_stale",
        "v0.1.0",
        False,
    )


def test_retagged_own_save_is_stale_while_origin_has_pending_save(
    bracket: World, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The origin's save published and left pending, as its result sync keeps failing; the tag made again; the
    retry from a linked worktree finds a record that names another tag object: ``save.result_stale``, and the
    origin's state is left as it was."""
    synced = refs.sync_file

    def sync_file(path: Path) -> None:
        if "/results/" in path.as_posix():
            raise OSError(errno.EIO, "Input/output error")
        synced(path)

    monkeypatch.setattr(refs, "sync_file", sync_file)
    linked = _linked(bracket, tmp_path)
    op_id = new_ulid()
    kept = stopped(bracket.save(op_id=op_id))
    assert kept.published
    repo = pygit2.Repository(str(bracket.root))
    tag_object = repo.references[_TAG].target
    tree = repo[tag_object].peel(pygit2.Commit).tree_id
    other = repo.create_commit(None, _SIGNATURE, _SIGNATURE, "another commit\n", tree, [])
    message = repo[tag_object].peel(pygit2.Tag).message
    repo.references.delete(_TAG)
    repo.create_tag("v0.1.0", other, pygit2.enums.ObjectType.COMMIT, _SIGNATURE, message)
    state = _state(bracket.root)
    refused = stopped(_retry(bracket, op_id, linked))
    assert (refused.finding.code, refused.finding.subject, refused.published) == (
        "save.result_stale",
        "v0.1.0",
        False,
    )
    assert (_state(bracket.root), len(pending(bracket.root))) == (state, 1)


def test_retry_rejects_tag_moved_between_scan_and_sync(
    bracket: World, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Ordinary git moves the tag to another commit, with the same manifest and message, after the scan and before
    the tag's sync: the ref read after the sync names another tag object, so the stored reply is never given."""
    op_id, first = _first(bracket)
    real = named_save.sync_ref
    moved: list[pygit2.Oid] = []

    def sync_ref(store: object, name: str, *, published: bool = False) -> None:
        if name == _TAG and not moved:
            moved.append(_retagged(bracket, first))
        real(store, name, published=published)  # type: ignore[arg-type]

    monkeypatch.setattr(named_save, "sync_ref", sync_ref)
    refused = stopped(_retry(bracket, op_id))
    assert moved, "the tag was never synced"
    assert (refused.finding.code, refused.finding.subject, refused.published) == (
        "save.result_stale",
        "v0.1.0",
        False,
    )


def test_retry_returns_original_reply_when_another_matching_op_id_is_scanned_first(bracket: World) -> None:
    """``v0.1.0`` intact, and ``a0.1.0``, a copy of its message and manifest on another commit, scanned first: the
    stored reply's own tag decides, so the retry gets the whole original reply."""
    op_id, first = _first(bracket)
    _retagged(bracket, first, "a0.1.0", replace=False)
    repo = pygit2.Repository(str(bracket.root))
    scanned = saved_versions(repo, bracket.open().project_id, ".").with_op_id(op_id)
    assert scanned is not None and scanned.name == "a0.1.0"
    again = saved(_retry(bracket, op_id))
    assert (again.retried, again.published, again.tag, again.tag_object, again.version_commit) == (
        True,
        True,
        "v0.1.0",
        first.tag_object,
        first.version_commit,
    )
    assert [finding.code for finding in again.findings] == [finding.code for finding in first.findings]


@_AT
def test_retry_does_not_return_reply_for_a_deleted_tag_via_same_object_alias(
    bracket: World, refused_before: bool
) -> None:
    """``copy-v0.1.0`` names the original tag object and ``v0.1.0`` is deleted: the reply would name a tag that is
    gone, so the retry is an unpublished refusal, at step 1 and in a refusal before it."""
    op_id, first = _first(bracket)
    repo = pygit2.Repository(str(bracket.root))
    repo.references.create("refs/tags/copy-v0.1.0", first.tag_object)
    repo.references.delete(_TAG)
    refused = stopped(_retry(bracket, op_id, refused_before=refused_before))
    expected = "git.sparse_checkout" if refused_before else "save.result_stale"
    assert (refused.finding.code, refused.published) == (expected, False)
    assert tags(bracket.root) == ["copy-v0.1.0"]
