# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""A named save follows a renamed project folder (design-v8.7 §1 Project id, §5 Named save step 1; bead
bhn-gp6tx.18).

Each version's tag message records the folder the save ran in, so a save finds the version it follows wherever its
manifest lives, and a folder renamed on a branch keeps its version line. Each test saves a real project in a real
repository through ``save_version``; the rename is ``git mv`` on a branch checked out in a linked worktree, whose
first open records the new folder."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any, cast

import pygit2
import pytest
from benchhand_contracts.models.store.tag_message_schema import VersionTagMessage
from benchhand_core.guide.service import FlowState
from benchhand_core.middleware.registry import ServedTools, v8_tool_names
from benchhand_core.project import named_save
from benchhand_core.project.drafts import Drafted, take_draft
from benchhand_core.project.job import Job, open_job
from benchhand_core.project.named_save import Saved, SaveRequest, save_version
from benchhand_core.project.open import Opened, open_project
from benchhand_core.project.ulid import new_ulid
from benchhand_core.tools.flow_guide import OpenProjectSource
from benchhand_core.tools.ports import ProjectBinding, ProjectSession
from git_support import git, plain_git

from .save_support import BRACKET, World, branched, saved, saving_failed_checks, stopped, tags, world

__all__ = ["plain_git"]


@pytest.fixture
def bracket(tmp_path: Path) -> World:
    return world(tmp_path, subfolder="hw/a")


def _renamed(bracket: World, spec: bytes | None = b"A bracket, renamed.\n") -> Opened:
    """The project opened in a linked worktree on the branch ``renamed``, where a commit moved it from ``hw/a`` to
    ``hw/b``, with ``spec`` written to its ``spec.md`` after the commit (none for None)."""
    linked = bracket.root.parent / "linked"
    bracket.git("worktree", "add", "-q", "-b", "renamed", str(linked))
    git(linked, "mv", "hw/a", "hw/b")
    git(linked, "commit", "-qm", "rename the project folder")
    if spec is not None:
        (linked / "hw" / "b" / "spec.md").write_bytes(spec)
    moved = open_project(linked / "hw" / "b", adopt_repository=True)
    assert isinstance(moved, Opened), moved
    return moved


def _save(opened: Opened, bracket: World, op_id: str | None = None) -> Saved:
    return saved(save_version(opened, SaveRequest("a save", op_id or new_ulid(), library=bracket.library)))


def _blob(repo: pygit2.Repository, commit: pygit2.Oid, path: str) -> bytes:
    return repo[commit].peel(pygit2.Tree)[path].peel(pygit2.Blob).data


def _manifest(bracket: World, version: Saved, folder: str) -> dict[str, Any]:
    repo = pygit2.Repository(str(bracket.root))
    document: dict[str, Any] = json.loads(
        _blob(repo, version.version_commit, f"{folder}/.benchhand/version/manifest.json")
    )
    return document


def _tag_message(bracket: World, tag: str) -> dict[str, Any]:
    repo = pygit2.Repository(str(bracket.root))
    found = repo.references[f"refs/tags/{tag}"].peel(pygit2.Tag)
    document: dict[str, Any] = json.loads(found.raw_message)
    return document


def test_a_folder_renamed_on_a_branch_keeps_its_version_line(bracket: World) -> None:
    """The save in the renamed folder follows the version saved in the old one: a rename alone changes nothing, and
    after an edit its manifest's previous edge names that version, its parts keep their revisions, and each tag
    records the folder its save ran in."""
    first = _save(bracket.open(), bracket)
    moved = _renamed(bracket, spec=None)
    unchanged = stopped(save_version(moved, SaveRequest("a save", new_ulid(), library=bracket.library)))
    assert (unchanged.finding.code, unchanged.published) == ("save.no_change", False)
    (moved.folder / "spec.md").write_text("A bracket, renamed.\n")
    second = _save(moved, bracket)
    manifest = _manifest(bracket, second, "hw/b")
    assert (second.tag, tags(bracket.root)) == ("v0.1.1", ["v0.1.0", "v0.1.1"])
    assert manifest["previous"] == {"version": "0.1.0", "version_commit": str(first.version_commit)}
    assert (manifest["project"], manifest["parts"]) == ("hw/b", _manifest(bracket, first, "hw/a")["parts"])
    assert second.suggestion is not None and second.suggestion.previous == "0.1.0"
    assert (
        _tag_message(bracket, "v0.1.0")["project_path"],
        _tag_message(bracket, "v0.1.1")["project_path"],
    ) == (
        "hw/a",
        "hw/b",
    )


def test_a_draft_in_flight_across_the_rename_is_saved_on_the_renamed_line(bracket: World) -> None:
    """A draft taken in the old folder before a branch renamed it: the next save there follows the version the
    renamed folder saved, and holds the drafted source."""
    _save(bracket.open(), bracket)
    drafted_text = b"A bracket, drafted before the rename.\n"
    (bracket.folder / "spec.md").write_bytes(drafted_text)
    drafted = take_draft(bracket.open())
    assert isinstance(drafted, Drafted) and drafted.draft is not None
    renamed = _save(_renamed(bracket), bracket)
    back = _save(bracket.open(), bracket)
    repo = pygit2.Repository(str(bracket.root))
    assert (renamed.tag, back.tag) == ("v0.1.1", "v0.1.2")
    assert _manifest(bracket, back, "hw/a")["previous"] == {
        "version": "0.1.1",
        "version_commit": str(renamed.version_commit),
    }
    assert _blob(repo, back.version_commit, "hw/a/spec.md") == drafted_text


def test_a_renamed_folder_keeps_the_tag_prefix_and_the_retry_of_its_old_save(bracket: World) -> None:
    """The old folder's versions fix the prefix in the new one too, and a retry of the old folder's save gets its
    stored reply there."""
    op_id = new_ulid()
    first = _save(bracket.open(), bracket, op_id)
    moved = _renamed(bracket)
    config = moved.folder / "benchhand.toml"
    config.write_text(config.read_text() + '\n[git]\ntag_prefix = "r"\n')
    refused = stopped(save_version(moved, SaveRequest("a save", new_ulid(), library=bracket.library)))
    assert (refused.finding.code, refused.finding.subject, refused.published) == (
        "git.tag_prefix_changed",
        "r",
        False,
    )
    again = _save(moved, bracket, op_id)
    assert (again.retried, again.tag_object, tags(bracket.root)) == (True, first.tag_object, ["v0.1.0"])


@pytest.mark.parametrize("recorded", [None, "hw/c"], ids=["no-folder", "folder-without-manifest"])
def test_a_tag_whose_recorded_folder_holds_no_manifest_starts_no_new_line(
    bracket: World, recorded: str | None
) -> None:
    """A tag of this project that records no folder (a 0.1.0 message), or one whose version holds no manifest in
    the folder it records, gives ``save.saved_elsewhere`` in a folder where its version holds none either."""
    first = _save(bracket.open(), bracket)
    repo = pygit2.Repository(str(bracket.root))
    message = _tag_message(bracket, "v0.1.0")
    message.pop("project_path", None)
    if recorded is not None:
        message["project_path"] = recorded
    repo.references.delete("refs/tags/v0.1.0")
    repo.create_tag(
        "v0.1.0",
        first.version_commit,
        pygit2.enums.ObjectType.COMMIT,
        pygit2.Signature("benchhand", "benchhand@localhost"),
        json.dumps(message),
    )
    refused = stopped(
        save_version(_renamed(bracket), SaveRequest("a save", new_ulid(), library=bracket.library))
    )
    assert (refused.finding.code, refused.finding.subject, refused.published) == (
        "save.saved_elsewhere",
        "v0.1.0",
        False,
    )
    assert tags(bracket.root) == ["v0.1.0"]


# --- review fixes of #1089 ---------------------------------------------------------------------------------------

_SIGNATURE = pygit2.Signature("benchhand", "benchhand@localhost")


def _recreated(bracket: World, folder: str = "hw/a") -> tuple[Opened, Opened, Saved]:
    """A's folder moved from ``hw/a`` to ``hw/b`` on the branch ``renamed`` in a linked worktree, and a distinct
    project B made at ``folder`` there (A's old folder by default) with ``[git] tag_prefix = "q"`` and saved: A
    opened at ``hw/b`` with its ``spec.md`` edited, B as opened, and B's version."""
    linked = bracket.root.parent / "linked"
    bracket.git("worktree", "add", "-q", "-b", "renamed", str(linked))
    git(linked, "mv", "hw/a", "hw/b")
    for path, text in BRACKET.items():
        (linked / folder / path).parent.mkdir(parents=True, exist_ok=True)
        (linked / folder / path).write_text(text)
    assert isinstance(open_project(linked / folder, init=True, adopt_repository=True), Opened)
    config = linked / folder / "benchhand.toml"
    config.write_text(config.read_text() + '\n[git]\ntag_prefix = "q"\n')
    git(linked, "add", "-A")
    git(linked, "commit", "-qm", "rename A and make B beside it")
    other = open_project(linked / folder, adopt_repository=True)
    assert isinstance(other, Opened), other
    version = _save(other, bracket)
    moved = open_project(linked / "hw" / "b", adopt_repository=True)
    assert isinstance(moved, Opened), moved
    assert moved.project_id != other.project_id
    (moved.folder / "spec.md").write_text("A bracket, renamed.\n")
    return moved, other, version


def _raw_message(bracket: World, tag: str) -> str:
    repo = pygit2.Repository(str(bracket.root))
    return repo.references[f"refs/tags/{tag}"].peel(pygit2.Tag).message


def _retagged(bracket: World, tag: str, commit: pygit2.Oid, message: str | None = None) -> None:
    """``tag`` made again on ``commit``, a new tag object with its message as it was, or ``message``."""
    repo = pygit2.Repository(str(bracket.root))
    text = _raw_message(bracket, tag) if message is None else message
    repo.references.delete(f"refs/tags/{tag}")
    repo.create_tag(tag, commit, pygit2.enums.ObjectType.COMMIT, _SIGNATURE, text)


def test_a_tag_whose_message_names_another_project_is_no_version_of_this_one(bracket: World) -> None:
    """A tag carrying B's message, on a commit that inherits A's manifest in the folder the message records, is
    never A's baseline: under A's prefix it is ``git.tag_prefix_conflict``, naming both projects."""
    first = _save(bracket.open(), bracket)
    repo = pygit2.Repository(str(bracket.root))
    tree = repo[first.version_commit].peel(pygit2.Commit).tree_id
    ordinary = repo.create_commit(
        None, _SIGNATURE, _SIGNATURE, "an ordinary commit\n", tree, [first.version_commit]
    )
    moved, other, version = _recreated(bracket)
    message = _raw_message(bracket, version.tag)
    repo.create_tag("v0.2.0", ordinary, pygit2.enums.ObjectType.COMMIT, _SIGNATURE, message)
    request = SaveRequest("a save", new_ulid(), version="0.3.0", library=bracket.library)
    refused = stopped(save_version(moved, request))
    assert (refused.finding.code, refused.finding.subject, refused.published) == (
        "git.tag_prefix_conflict",
        "v0.2.0",
        False,
    )
    assert (moved.project_id in refused.finding.message, other.project_id in refused.finding.message) == (
        True,
        True,
    )
    assert tags(bracket.root) == ["q0.1.0", "v0.1.0", "v0.2.0"]


def test_a_tag_of_this_project_on_another_projects_version_starts_no_new_line(bracket: World) -> None:
    """A's tag, its message intact, moved onto B's version, which holds B's manifest in the folder the message
    records: an edit of A's prefix doesn't let the save start a new line beside it; it is ``save.saved_elsewhere``,
    naming both projects."""
    _save(bracket.open(), bracket)
    moved, other, version = _recreated(bracket)
    repo = pygit2.Repository(str(bracket.root))
    message = _raw_message(bracket, "v0.1.0")
    repo.references.delete("refs/tags/v0.1.0")
    repo.create_tag("v0.1.0", version.version_commit, pygit2.enums.ObjectType.COMMIT, _SIGNATURE, message)
    config = moved.folder / "benchhand.toml"
    config.write_text(config.read_text() + '\n[git]\ntag_prefix = "r"\n')
    refused = stopped(save_version(moved, SaveRequest("a save", new_ulid(), library=bracket.library)))
    assert (refused.finding.code, refused.finding.subject, refused.published) == (
        "save.saved_elsewhere",
        "v0.1.0",
        False,
    )
    assert (moved.project_id in refused.finding.message, other.project_id in refused.finding.message) == (
        True,
        True,
    )
    assert tags(bracket.root) == ["q0.1.0", "v0.1.0"]


def test_a_staged_case_only_rename_of_the_folder_makes_no_version(bracket: World) -> None:
    """``hw/a`` renamed to ``hw/A`` in the index but not committed: the version tree keeps the commit's ``hw/a``
    beside the captured ``hw/A``, which a case-insensitive volume can't hold, so the save is
    ``save.path_not_portable`` and publishes nothing."""
    _save(bracket.open(), bracket)
    linked = bracket.root.parent / "linked"
    bracket.git("worktree", "add", "-q", "-b", "cased", str(linked))
    git(linked, "mv", "hw/a", "hw/temp")
    git(linked, "mv", "hw/temp", "hw/A")
    (linked / "hw" / "A" / "spec.md").write_text("A bracket, cased.\n")
    opened = open_project(linked / "hw" / "A", adopt_repository=True)
    assert isinstance(opened, Opened), opened
    refused = stopped(save_version(opened, SaveRequest("a save", new_ulid(), library=bracket.library)))
    assert (refused.finding.code, refused.finding.subject, refused.published) == (
        "save.path_not_portable",
        "hw/A",
        False,
    )
    assert tags(bracket.root) == ["v0.1.0"]


def test_another_name_of_a_version_under_the_prefix_is_never_followed(bracket: World) -> None:
    """``git tag v0.2.0 v0.1.0`` names the version 0.1.0 under a higher version's name: the save never takes it as
    the 0.2.0 it follows, so it is ``save.previous_damaged``."""
    _save(bracket.open(), bracket)
    bracket.git("tag", "v0.2.0", "v0.1.0")
    (bracket.folder / "spec.md").write_text("A bracket, changed.\n")
    refused = stopped(bracket.save())
    assert (refused.finding.code, refused.finding.subject, refused.published) == (
        "save.previous_damaged",
        "v0.2.0",
        False,
    )
    assert tags(bracket.root) == ["v0.1.0", "v0.2.0"]


def test_two_captured_folders_that_differ_only_in_case_make_no_version(bracket: World) -> None:
    """``lib/A/one.py`` and ``lib/a/two.py`` differ in their folder's case, not as whole paths: the save is
    ``save.path_not_portable`` all the same."""
    probe = bracket.folder / "Case-Probe"
    probe.mkdir()
    if (bracket.folder / "case-probe").exists():
        pytest.skip("this volume folds case, so it can't hold both folders")
    probe.rmdir()
    for folder, name in (("A", "one.py"), ("a", "two.py")):
        (bracket.folder / "lib" / folder).mkdir(parents=True)
        (bracket.folder / "lib" / folder / name).write_text("x = 1\n")
    refused = stopped(bracket.save())
    assert (refused.finding.code, refused.finding.path, refused.published) == (
        "save.path_not_portable",
        "lib/A",
        False,
    )
    assert tags(bracket.root) == []


_B_FOLDERS = pytest.mark.parametrize("folder", ["hw/a", "hw/c"], ids=["b-in-a-s-old-folder", "b-beside-it"])


@_B_FOLDERS
def test_a_retry_of_a_tag_moved_onto_another_projects_version_credits_no_version(
    bracket: World, folder: str
) -> None:
    """A's tag, its message intact, moved onto B's version: in the folder A's message records, B's version holds
    B's manifest, or none at all. The retry of A's save is ``save.saved_elsewhere`` with ``published: false``: the
    tag is no evidence of A's version, and the stored reply, of another tag object, isn't given."""
    op_id = new_ulid()
    _save(bracket.open(), bracket, op_id)
    moved, _, version = _recreated(bracket, folder)
    _retagged(bracket, "v0.1.0", version.version_commit)
    refused = stopped(save_version(moved, SaveRequest("a save", op_id, library=bracket.library)))
    assert (refused.finding.code, refused.finding.subject, refused.published) == (
        "save.saved_elsewhere",
        "v0.1.0",
        False,
    )
    assert tags(bracket.root) == ["q0.1.0", "v0.1.0"]


@_B_FOLDERS
def test_a_refusal_before_step_1_never_reads_a_moved_tag_as_published(bracket: World, folder: str) -> None:
    """The same moved tag, and a retry of A's save that a sparse checkout stops at step 0: the refusal says
    ``published: false``, since the tag is no evidence of A's version."""
    op_id = new_ulid()
    _save(bracket.open(), bracket, op_id)
    moved, _, version = _recreated(bracket, folder)
    _retagged(bracket, "v0.1.0", version.version_commit)
    git(moved.folder.parent.parent, "sparse-checkout", "set", "--no-cone", "/*", "!/hw/b/parts/")
    refused = stopped(save_version(moved, SaveRequest("a save", op_id, library=bracket.library)))
    assert (refused.finding.code, refused.published) == ("git.sparse_checkout", False)
    assert tags(bracket.root) == ["q0.1.0", "v0.1.0"]


class _LegacyMessage(VersionTagMessage):
    """The tag message a 0.1.0 writer wrote: no ``project_path``."""

    def model_dump(self, **options: Any) -> dict[str, Any]:
        document = super().model_dump(**options)
        document.pop("project_path", None)
        return document


def test_a_retry_of_a_tag_that_records_no_folder_gets_its_reply_only_from_its_own_tag_object(
    bracket: World, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A save that writes a 0.1.0 message, which records no folder: after the rename the retry finds the tag's
    version saved elsewhere and gives its stored reply. Once the tag is made again on another commit, with the same
    message, that reply names a tag object the ref no longer does: the retry is ``save.saved_elsewhere`` with
    ``published: false``."""

    with monkeypatch.context() as patched:
        patched.setattr(named_save, "VersionTagMessage", _LegacyMessage)
        op_id = new_ulid()
        first = _save(bracket.open(), bracket, op_id)
    assert "project_path" not in _tag_message(bracket, "v0.1.0")
    moved = _renamed(bracket)
    again = _save(moved, bracket, op_id)
    assert (again.retried, again.tag_object) == (True, first.tag_object)
    repo = pygit2.Repository(str(bracket.root))
    tree = repo[first.version_commit].peel(pygit2.Commit).tree_id
    other = repo.create_commit(None, _SIGNATURE, _SIGNATURE, "another commit\n", tree, [first.version_commit])
    _retagged(bracket, "v0.1.0", other)
    assert repo.references["refs/tags/v0.1.0"].target != first.tag_object
    refused = stopped(save_version(moved, SaveRequest("a save", op_id, library=bracket.library)))
    assert (refused.finding.code, refused.finding.subject, refused.published) == (
        "save.saved_elsewhere",
        "v0.1.0",
        False,
    )
    assert tags(bracket.root) == ["v0.1.0"]


def test_another_name_of_a_version_outside_the_version_names_is_passed_over(bracket: World) -> None:
    """``git tag stable v0.1.0`` names no version: the next save follows 0.1.0 all the same."""
    first = _save(bracket.open(), bracket)
    bracket.git("tag", "stable", "v0.1.0")
    (bracket.folder / "spec.md").write_text("A bracket, changed.\n")
    second = _save(bracket.open(), bracket)
    assert (second.tag, tags(bracket.root)) == ("v0.1.1", ["stable", "v0.1.0", "v0.1.1"])
    assert _manifest(bracket, second, "hw/a")["previous"] == {
        "version": "0.1.0",
        "version_commit": str(first.version_commit),
    }


# --- the retry paths left from #1089 (bead bhn-jnnwd) ------------------------------------------------------------


def _expired(bracket: World) -> None:
    """Every stored result of the repository gone, as their expiry leaves them."""
    repo = pygit2.Repository(str(bracket.root))
    for name in [name for name in repo.references if "/results/" in name]:
        repo.references.delete(name)


def _retried(opened: Opened, bracket: World, op_id: str, *, sparse: str | None) -> tuple[str, bool]:
    """The retry of ``op_id`` in ``opened``, stopped at step 0 by a sparse checkout that hides ``sparse`` when one
    is named: its finding's code and ``published``."""
    if sparse is not None:
        git(opened.folder.parent.parent, "sparse-checkout", "set", "--no-cone", "/*", f"!/{sparse}/")
    refused = stopped(save_version(opened, SaveRequest("a save", op_id, library=bracket.library)))
    return refused.finding.code, refused.published


_AT = pytest.mark.parametrize("refused_before", [False, True], ids=["step-1", "refused-before-step-1"])


@_AT
def test_a_retry_of_a_tag_that_records_no_folder_and_whose_reply_expired_credits_no_version(
    bracket: World, monkeypatch: pytest.MonkeyPatch, refused_before: bool
) -> None:
    """A 0.1.0 tag, which records no folder, whose stored reply has expired: after the rename nothing ties it to
    this ``op_id``'s save, so the retry is ``save.saved_elsewhere`` with ``published: false``, at step 1 and in a
    refusal before it."""
    with monkeypatch.context() as patched:
        patched.setattr(named_save, "VersionTagMessage", _LegacyMessage)
        op_id = new_ulid()
        _save(bracket.open(), bracket, op_id)
    moved = _renamed(bracket)
    _expired(bracket)
    sparse = "hw/b/parts" if refused_before else None
    expected = "git.sparse_checkout" if refused_before else "save.saved_elsewhere"
    assert _retried(moved, bracket, op_id, sparse=sparse) == (expected, False)
    assert tags(bracket.root) == ["v0.1.0"]


@_AT
def test_a_retry_of_this_projects_tag_made_again_on_another_commit_credits_no_version(
    bracket: World, refused_before: bool
) -> None:
    """This project's own tag made again on another commit, with the same message and manifest: its stored reply
    names the old tag object, so the retry is ``save.result_stale`` with ``published: false``, at step 1 and in a
    refusal before it, and never the stale reply."""
    op_id = new_ulid()
    first = _save(bracket.open(), bracket, op_id)
    repo = pygit2.Repository(str(bracket.root))
    tree = repo[first.version_commit].peel(pygit2.Commit).tree_id
    other = repo.create_commit(None, _SIGNATURE, _SIGNATURE, "another commit\n", tree, [first.version_commit])
    _retagged(bracket, "v0.1.0", other)
    assert repo.references["refs/tags/v0.1.0"].target != first.tag_object
    sparse = "hw/a/parts" if refused_before else None
    expected = "git.sparse_checkout" if refused_before else "save.result_stale"
    assert _retried(bracket.open(), bracket, op_id, sparse=sparse) == (expected, False)
    assert tags(bracket.root) == ["v0.1.0"]


# ---- a build of an old version after a rename (PR #1151 review r1, P1: a moved project) --------------------------


def _job_of(opened: Opened, version: str) -> Job:
    job = open_job(opened, version)
    assert isinstance(job, Job), job
    return job


def test_an_old_version_builds_from_the_folder_its_tag_records_after_a_rename(bracket: World) -> None:
    """The version saved in ``hw/a`` is built after a branch renamed the folder to ``hw/b``, which held nothing at
    that version: the job materialises the version's source from the folder its tag records."""
    first = _save(bracket.open(), bracket)
    moved = _renamed(bracket, spec=None)

    job = _job_of(moved, first.version)

    assert (job.source / "spec.md").read_bytes() == b"A bracket.\n"
    assert (job.source / "parts" / "P-0001" / "model.py").read_bytes() == b"# the bracket's model\n"
    assert job.project_id == moved.project_id


def test_an_old_version_never_builds_the_source_of_another_project_at_the_path_it_holds_now(
    tmp_path: Path,
) -> None:
    """Project B is saved at ``hw/b``, then project A at ``hw/a`` on the same branch, so A's commit holds both
    manifests: each save moves the branch. A linked worktree moves B away and A to ``hw/b``. A's old version is built from ``hw/a``, A's own
    folder at that version: its staged source is A's, never B's, though the path ``hw/b`` held B's then."""
    other: World = branched(tmp_path, subfolder="hw/b")
    _save(other.open(), other)
    folder = other.root / "hw" / "a"
    for path, text in BRACKET.items():
        (folder / path).parent.mkdir(parents=True, exist_ok=True)
        (folder / path).write_text(text)
    (folder / "spec.md").write_text("A second bracket.\n")
    (folder / "benchhand.toml").write_text(
        BRACKET["benchhand.toml"] + '\n[git]\ntag_prefix = "a"\nbranch = "always"\n'
    )
    part = folder / "parts" / "P-0001" / "part.toml"
    part.write_text(part.read_text().replace("width = 20.0", "width = 30.0"))
    own = open_project(folder, init=True, adopt_repository=True)
    assert isinstance(own, Opened), own
    other.git("add", "-A")
    other.git("commit", "-qm", "a second project")
    version = _save(own, other)
    held = _manifest(other, version, "hw/b")
    assert held["project_id"] != own.project_id  # A's commit holds B's manifest at hw/b
    linked = other.root.parent / "linked"
    other.git("worktree", "add", "-q", "-b", "moved", str(linked))
    git(linked, "mv", "hw/b", "hw/c")
    git(linked, "mv", "hw/a", "hw/b")
    git(linked, "commit", "-qm", "move the projects")
    moved = open_project(linked / "hw" / "b", adopt_repository=True)
    assert isinstance(moved, Opened) and moved.project_id == own.project_id, moved

    job = _job_of(moved, version.version)

    assert (job.source / "spec.md").read_bytes() == b"A second bracket.\n"
    assert b"width = 30.0" in (job.source / "parts" / "P-0001" / "part.toml").read_bytes()
    manifest = json.loads((job.source / ".benchhand" / "version" / "manifest.json").read_bytes())
    assert (manifest["project_id"], manifest["project"]) == (own.project_id, "hw/a")
    assert job.project_id == own.project_id


# ---- the save checks the flow engine reads after a rename (PR #1180 review r1, P1 #1) ----------------------------


class _Bound:
    """A session bound to one folder: ``flow.guide`` reads only its binding."""

    def __init__(self, root: Path) -> None:
        self._binding = ProjectBinding(root, "option")

    def binding(self) -> ProjectBinding:
        return self._binding


def test_the_guide_reads_a_versions_save_checks_where_its_tag_found_it_never_another_projects(
    tmp_path: Path,
) -> None:
    """Project B is saved at ``hw/b`` with every save check passing, then project A at ``hw/a`` with a part that
    names no material, so its ``references`` check fails. A linked worktree moves B away and A to ``hw/b``. At
    ``layout``, ``flow.guide``'s condition on the newest version's save checks reads A's, from ``hw/a`` where A's tag
    found its manifest, so it fails: never B's, which pass at the path A holds now."""
    other: World = branched(tmp_path, subfolder="hw/b")
    b_version = _save(other.open(), other)
    assert {check["status"] for check in _checks(other, b_version, "hw/b")} == {"pass"}
    folder = other.root / "hw" / "a"
    for path, text in BRACKET.items():
        (folder / path).parent.mkdir(parents=True, exist_ok=True)
        (folder / path).write_text(text)
    (folder / "benchhand.toml").write_text(
        BRACKET["benchhand.toml"] + '\n[git]\ntag_prefix = "a"\nbranch = "always"\n'
    )
    part = folder / "parts" / "P-0001" / "part.toml"
    part.write_text(part.read_text().replace('material = "petg"', 'material = "no-such-material"'))
    own = open_project(folder, init=True, adopt_repository=True)
    assert isinstance(own, Opened), own
    other.git("add", "-A")
    other.git("commit", "-qm", "a second project")
    with saving_failed_checks():  # as an older benchhand saved it, over its failed checks
        version = _save(own, other)
    assert ("references", "fail") in {
        (check["check"], check["status"]) for check in _checks(other, version, "hw/a")
    }
    linked = other.root.parent / "linked"
    other.git("worktree", "add", "-q", "-b", "moved", str(linked))
    git(linked, "mv", "hw/b", "hw/c")
    git(linked, "mv", "hw/a", "hw/b")
    config = linked / "hw" / "b" / "benchhand.toml"
    config.write_text(config.read_text() + '\n[flow]\nstage = "layout"\n')
    git(linked, "commit", "-qam", "move the projects")
    moved = open_project(linked / "hw" / "b", adopt_repository=True)
    assert isinstance(moved, Opened) and moved.project_id == own.project_id, moved

    state = OpenProjectSource(
        cast(ProjectSession, _Bound(moved.folder)), None, ServedTools(v8_tool_names(), {})
    ).read()

    assert isinstance(state, FlowState), state
    [saved_checks] = [each for each in state.conditions or () if each.cel.startswith("version.save_checks")]
    assert (saved_checks.to, saved_checks.result.value) == ("parts", "fail")


def _checks(bracket: World, version: Saved, folder: str) -> list[dict[str, Any]]:
    """The save checks of ``version``'s commit at ``folder``."""
    repo = pygit2.Repository(str(bracket.root))
    listed = json.loads(_blob(repo, version.version_commit, f"{folder}/.benchhand/version/checks.json"))
    assert isinstance(listed, list)
    return listed
