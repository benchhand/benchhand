# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The named save, tag only, in one process (design-v8.7 §§4, 5 Named save; bead bhn-gp6tx.9, M2.8) [C-55, FI-9].

Each test saves a real project in a real repository through ``save_version``, and a git command that races the
save runs at a named fault point, so no test depends on timing."""

from __future__ import annotations

import errno
import json
import subprocess
from collections.abc import Callable
from contextlib import AbstractContextManager
from pathlib import Path

import pygit2
import pytest
from benchhand_contracts.models.store.manifest_schema import ManifestBumpLevel
from benchhand_contracts.models.store.pending_save_schema import SkipReason
from benchhand_core.machines.edit import plan_edit
from benchhand_core.machines.library import read_library, write_library
from benchhand_core.project import refs
from benchhand_core.project.drafts import take_draft
from benchhand_core.project.faults import fault_hook
from benchhand_core.project.named_save import SaveRequest, save_version
from benchhand_core.project.ulid import new_ulid
from git_support import plain_git, snapshot

from .save_support import (
    World,
    codes,
    locks,
    pending,
    run_git,
    saved,
    stopped,
    tags,
    tree_entry,
    world,
)

__all__ = ["plain_git"]


@pytest.fixture
def bracket(tmp_path: Path) -> World:
    return world(tmp_path)


def _at(point: str, action: Callable[[], object]) -> AbstractContextManager[None]:
    """Run ``action`` when the save crosses the fault point ``point``."""

    def hook(name: str) -> None:
        if name == point:
            action()

    return fault_hook(hook)


def _files(root: Path) -> dict[str, str]:
    """Every file under ``root`` but the git dir, by path."""
    return {path: digest for path, digest in snapshot(root).items() if not path.startswith(".git")}


def test_a_save_in_an_existing_repo_builds_on_h0_and_keeps_every_path_outside_the_project(
    tmp_path: Path,
) -> None:
    """C-55: C's parent is H0, and every entry outside the project is H0's."""
    bracket = world(tmp_path, subfolder="hw/bracket")
    (bracket.root / "notes.txt").write_text("unstaged work outside the project\n")
    h0 = bracket.git("rev-parse", "HEAD")
    version = saved(bracket.save("first"))
    repo = pygit2.Repository(str(bracket.root))
    commit = repo[version.version_commit].peel(pygit2.Commit)
    assert [str(parent) for parent in commit.parent_ids] == [h0]
    assert version.base == pygit2.Oid(hex=h0)
    outside = [
        path
        for path in bracket.git("ls-tree", "-r", "--name-only", h0).splitlines()
        if not path.startswith("hw/")
    ]
    assert outside == ["README.txt"]
    assert tree_entry(repo, str(commit.id), "README.txt") == tree_entry(repo, h0, "README.txt")
    assert tree_entry(repo, str(commit.id), "notes.txt") is None
    assert tree_entry(repo, str(commit.id), "hw/bracket/.benchhand/version/manifest.json") is not None
    assert tags(bracket.root) == ["v0.1.0"]
    assert commit.message == "benchhand: v0.1.0: first\n"


def test_a_save_adds_the_ignore_rules_to_the_version_and_leaves_the_files_on_disk(bracket: World) -> None:
    before = _files(bracket.root)
    version = saved(bracket.save())
    repo = pygit2.Repository(str(bracket.root))
    ignore = repo[repo[version.version_commit].peel(pygit2.Tree)[".gitignore"].id].peel(pygit2.Blob)
    assert ignore.data == b".benchhand/*\n!.benchhand/version/\nexports/\n"
    assert _files(bracket.root) == before


def test_a_retried_op_id_returns_the_same_version(bracket: World) -> None:
    op_id = new_ulid()
    first = saved(bracket.save(op_id=op_id))
    again = saved(bracket.save(op_id=op_id))
    assert again.retried
    assert (again.version, again.tag_object, again.version_commit, again.disposition) == (
        first.version,
        first.tag_object,
        first.version_commit,
        first.disposition,
    )
    assert tags(bracket.root) == ["v0.1.0"]


def test_a_foreign_tag_under_the_prefix_stops_the_save(bracket: World) -> None:
    bracket.git("tag", "v1.0.0")
    refused = stopped(bracket.save())
    assert (refused.finding.code, refused.finding.subject, refused.published) == (
        "git.tag_prefix_conflict",
        "v1.0.0",
        False,
    )
    assert tags(bracket.root) == ["v1.0.0"]


def test_a_save_with_a_bad_material_succeeds_and_records_the_failure(bracket: World) -> None:
    part = bracket.folder / "parts" / "P-0001" / "part.toml"
    part.write_text(part.read_text().replace('material = "petg"', 'material = "unobtainium"'))
    version = saved(bracket.save())
    assert {check.check: check.status.value for check in version.checks} == {
        "schema": "pass",
        "references": "fail",
        "assembly_lint": "pass",
    }
    repo = pygit2.Repository(str(bracket.root))
    stored = repo[repo[version.version_commit].peel(pygit2.Tree)[".benchhand/version/checks.json"].id]
    recorded = {check["check"]: check["status"] for check in json.loads(stored.peel(pygit2.Blob).data)}
    assert recorded["references"] == "fail"


def test_saving_again_after_only_a_machine_edit_gives_a_patch(bracket: World) -> None:
    saved(bracket.save())
    library = read_library(bracket.library)
    planned = plan_edit(library, "h2d", {"bed_max_c": 110})
    assert planned.goal is not None
    assert write_library(library, planned.goal).written
    second = saved(bracket.save())
    assert second.version == "0.1.1"
    assert second.suggestion is not None
    assert second.suggestion.bump == ManifestBumpLevel.patch
    assert [reason.code for reason in second.suggestion.reasons] == ["machine.changed"]


def test_a_detached_head_is_saved_as_a_tag_and_nothing_of_the_checkout_changes(bracket: World) -> None:
    bracket.git("checkout", "-q", "--detach")
    spec = bracket.folder / "spec.md"
    spec.write_text("A bracket, edited.\n")
    git_dir = bracket.root / ".git"
    head, index, files = (
        (git_dir / "HEAD").read_bytes(),
        (git_dir / "index").read_bytes(),
        _files(bracket.root),
    )
    version = saved(bracket.save())
    assert tags(bracket.root) == ["v0.1.0"]
    assert version.disposition is not None and version.disposition.reason == SkipReason.detached
    skipped = [finding for finding in version.findings if finding.code == "git.branch_skipped"]
    assert [finding.subject for finding in skipped] == ["detached"]
    assert (git_dir / "HEAD").read_bytes() == head
    assert (git_dir / "index").read_bytes() == index
    assert _files(bracket.root) == files


def test_a_git_commit_during_the_hold_fails_and_succeeds_when_rerun_after_the_reply(bracket: World) -> None:
    during: list[subprocess.CompletedProcess[str]] = []
    with _at(
        "checkout.checked",
        lambda: during.append(run_git(bracket.root, "commit", "--allow-empty", "-qm", "mid")),
    ):
        saved(bracket.save())
    [refused] = during
    assert refused.returncode != 0
    assert "cannot lock ref 'HEAD'" in refused.stderr
    assert run_git(bracket.root, "commit", "--allow-empty", "-qm", "after").returncode == 0


def test_a_read_tree_of_another_commit_during_capture_gives_checkout_changed(bracket: World) -> None:
    bracket.git("switch", "-q", "-c", "other")
    (bracket.folder / "spec.md").write_text("Another bracket.\n")
    bracket.git("commit", "-qam", "other")
    bracket.git("switch", "-q", "main")
    with _at("capture.started", lambda: bracket.git("read-tree", "-m", "-u", "other")):
        refused = stopped(bracket.save())
    assert (refused.finding.code, refused.published) == ("save.checkout_changed", False)
    assert refused.draft is not None
    assert tags(bracket.root) == []
    assert (locks(bracket.root), pending(bracket.root)) == ([], [])


def test_a_branch_moved_from_another_worktree_during_the_hold_leaves_the_version_on_h0(
    tmp_path: Path,
) -> None:
    """WB20, tag-only case (ii): with ``[git] branch = "never"`` the reply makes no branch claim."""
    bracket = world(tmp_path)
    config = bracket.folder / "benchhand.toml"
    config.write_text(config.read_text() + '\n[git]\nbranch = "never"\n')
    bracket.git("commit", "-qam", "never")
    h0 = bracket.git("rev-parse", "HEAD")
    linked = tmp_path / "linked"
    bracket.git("worktree", "add", "-q", "-b", "side", str(linked))
    run_git(linked, "commit", "--allow-empty", "-qm", "x")
    x = run_git(linked, "rev-parse", "HEAD").stdout.strip()
    with _at("capture.started", lambda: run_git(linked, "update-ref", "refs/heads/main", x)):
        version = saved(bracket.save())
    commit = pygit2.Repository(str(bracket.root))[version.version_commit].peel(pygit2.Commit)
    assert [str(parent) for parent in commit.parent_ids] == [h0]
    assert bracket.git("rev-parse", "refs/heads/main") == x
    assert "git.branch_skipped" not in codes(version)


def test_enospc_before_the_commit_point_publishes_nothing(bracket: World) -> None:
    def full() -> None:
        raise OSError(errno.ENOSPC, "No space left on device")

    with _at("step5.objects", full):
        refused = stopped(bracket.save())
    assert (refused.finding.code, refused.published) == ("save.write_failed", False)
    assert (tags(bracket.root), locks(bracket.root), pending(bracket.root)) == ([], [], [])


def test_eio_after_the_commit_point_publishes_the_version_and_the_next_mutator_settles_it(
    bracket: World,
) -> None:
    def failing() -> None:
        raise OSError(errno.EIO, "Input/output error")

    with _at("step8.recorded", failing):
        kept = stopped(bracket.save())
    assert (kept.finding.code, kept.published) == ("save.write_failed", True)
    assert (tags(bracket.root), locks(bracket.root), len(pending(bracket.root))) == (
        ["v0.1.0"],
        ["HEAD.lock"],
        1,
    )
    drafted = take_draft(bracket.open())
    assert not isinstance(drafted, type(kept.finding))
    assert (locks(bracket.root), pending(bracket.root)) == ([], [])


@pytest.mark.parametrize(("ref", "published"), [("pending-save", False), ("refs/tags/v0.1.0", True)])
def test_a_sync_failure_on_a_ref_reports_whether_the_version_is_published(
    bracket: World, monkeypatch: pytest.MonkeyPatch, ref: str, published: bool
) -> None:
    """A sync failure on the pending ref gives ``published: false``; on the tag, ``published: true``, with the
    record and the lock kept for the next mutator."""
    synced = refs.sync_file

    def sync_file(path: Path) -> None:
        if path.as_posix().endswith(ref):
            raise OSError(errno.EIO, "Input/output error")
        synced(path)

    monkeypatch.setattr(refs, "sync_file", sync_file)
    outcome = stopped(bracket.save())
    monkeypatch.setattr(refs, "sync_file", synced)
    assert (outcome.finding.code, outcome.published) == ("store.sync_failed", published)
    if published:
        assert (tags(bracket.root), locks(bracket.root), len(pending(bracket.root))) == (
            ["v0.1.0"],
            ["HEAD.lock"],
            1,
        )
        bracket.open()
    assert tags(bracket.root) == (["v0.1.0"] if published else [])
    assert (locks(bracket.root), pending(bracket.root)) == ([], [])


def _unparsable(bracket: World) -> None:
    (bracket.folder / "spec.md").write_text("A bracket.\n")
    (bracket.folder / "materials.toml").write_text("[petg\n")


def _input_outside(bracket: World) -> None:
    config = bracket.folder / "benchhand.toml"
    config.write_text(config.read_text() + '\n[build.inputs]\nfont = "../font.ttf"\n')


def _not_portable(bracket: World) -> None:
    (bracket.folder / "lib").mkdir()
    (bracket.folder / "lib" / "a:b.py").write_text("x = 1\n")


def _index_lock(bracket: World) -> None:
    (bracket.root / ".git" / "index.lock").write_bytes(b"")


def _head_lock(bracket: World) -> None:
    (bracket.root / ".git" / "HEAD.lock").write_bytes(b"")


def _no_change(bracket: World) -> None:
    saved(bracket.save())


def _changed(bracket: World) -> None:
    saved(bracket.save())
    (bracket.folder / "spec.md").write_text("A bracket, changed.\n")


def _foreign(bracket: World) -> None:
    bracket.git("tag", "v1.0.0")


_REFUSALS = [
    ("save.invalid", _unparsable, None),
    ("save.input_outside", _input_outside, None),
    ("save.path_not_portable", _not_portable, None),
    ("save.git_busy", _index_lock, None),
    ("save.git_busy", _head_lock, None),
    ("save.no_change", _no_change, None),
    ("save.version_order", _changed, "0.0.9"),
    ("git.tag_prefix_conflict", _foreign, None),
]


@pytest.mark.parametrize(
    ("code", "arrange", "version"), _REFUSALS, ids=[f"{c}-{a.__name__}" for c, a, _ in _REFUSALS]
)
def test_each_refusal_leaves_no_version_no_record_and_no_lock_of_its_own(
    bracket: World, code: str, arrange: object, version: str | None
) -> None:
    """WB25: no new tag, ``published: false``, no record, no benchhand token in a git lock; once git's own lock is
    gone, ``git commit`` and ``git add`` succeed at once."""
    opened = bracket.open()  # before the arrangement, which may leave a file an open refuses
    arrange(bracket)  # type: ignore[operator]
    before = tags(bracket.root)
    request = SaveRequest("a save", new_ulid(), version=version, library=bracket.library)
    refused = stopped(save_version(opened, request))
    assert (refused.finding.code, refused.published) == (code, False)
    assert tags(bracket.root) == before
    assert pending(bracket.root) == []
    for name in ("HEAD.lock", "index.lock"):
        lock = bracket.root / ".git" / name
        assert not lock.exists() or not lock.read_bytes().startswith(b"benchhand ")
        lock.unlink(missing_ok=True)
    assert run_git(bracket.root, "commit", "--allow-empty", "-qm", "probe").returncode == 0
    assert run_git(bracket.root, "add", "-A").returncode == 0
