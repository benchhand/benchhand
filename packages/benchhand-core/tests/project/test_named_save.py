# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The named save, tag only, in one process (design-v8.7 §§4, 5 Named save; bead bhn-gp6tx.9, M2.8) [C-55, FI-9].

Each test saves a real project in a real repository through ``save_version``, and a git command that races the
save runs at a named fault point, so no test depends on timing."""

from __future__ import annotations

import errno
import hashlib
import json
import os
import shutil
import subprocess
import tempfile
from collections.abc import Callable
from contextlib import AbstractContextManager
from pathlib import Path

import pygit2
import pytest
from benchhand_contracts.models.common.quantity_schema import Units
from benchhand_contracts.models.process.check_result_schema import (
    CheckResult,
    CheckResultComparison,
    CheckResultLimit,
    CheckResultMeasured,
    CheckResultMilestone,
    CheckResultStatus,
)
from benchhand_contracts.models.store.manifest_schema import ManifestBumpLevel
from benchhand_contracts.models.store.pending_save_schema import SkipReason
from benchhand_core.machines.edit import plan_edit
from benchhand_core.machines.library import read_library, write_library
from benchhand_core.project import capture, entities, git_locks, named_save, pending_save, refs, source_read
from benchhand_core.project.drafts import Drafted, take_draft
from benchhand_core.project.faults import fault_hook
from benchhand_core.project.job import Job, open_job
from benchhand_core.project.named_save import (
    Checked,
    Saved,
    SaveRequest,
    SaveStopped,
    check_version,
    save_version,
)
from benchhand_core.project.open import Opened, Refused, open_project
from benchhand_core.project.plan import Replayed
from benchhand_core.project.plan_records import result_ref
from benchhand_core.project.restore import restore_version
from benchhand_core.project.settings import load_project_settings
from benchhand_core.project.ulid import new_ulid
from benchhand_core.project.version_tree import gitignore_bytes
from git_support import LAMP_FDM, git, plain_git, snapshot

from .save_support import (
    World,
    codes,
    drop_from_version,
    killed_at,
    locks,
    pending,
    run_git,
    saved,
    stopped,
    tags,
    tokens,
    tree_entry,
    two_projects,
    usable,
    worktree_files,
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
    """Every entry under ``root`` but the git dir, ``.gitignore`` included, by path."""
    return worktree_files(root)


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


def test_a_save_with_a_bad_material_is_refused_with_the_failure_and_keeps_a_draft(bracket: World) -> None:
    """Bead bhn-v9chz: a save whose own ``references`` check fails makes no tag. The refusal names the failed check,
    the check's error finding follows it, and the capture is kept as a draft."""
    part = bracket.folder / "parts" / "P-0001" / "part.toml"
    part.write_text(part.read_text().replace('material = "petg"', 'material = "unobtainium"'))
    refused = stopped(bracket.save())
    assert (refused.finding.code, refused.published) == ("save.checks_failed", False)
    assert "references" in refused.finding.message
    assert refused.draft is not None
    errors = [each for each in refused.findings if each.severity.value == "error"]
    assert errors and all(each.path == "parts/P-0001/part.toml" for each in errors), refused.findings
    assert tags(bracket.root) == []


def test_a_save_after_a_refused_check_fixed_makes_the_version(bracket: World) -> None:
    part = bracket.folder / "parts" / "P-0001" / "part.toml"
    text = part.read_text()
    part.write_text(text.replace('material = "petg"', 'material = "unobtainium"'))
    assert stopped(bracket.save()).finding.code == "save.checks_failed"
    part.write_text(text)
    assert saved(bracket.save()).version == "0.1.0"
    assert tags(bracket.root) == ["v0.1.0"]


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


def _other_commit(bracket: World) -> None:
    """A branch ``other`` whose spec.md differs, with ``main`` checked out again."""
    bracket.git("switch", "-q", "-c", "other")
    (bracket.folder / "spec.md").write_text("Another bracket.\n")
    bracket.git("commit", "-qam", "other")
    bracket.git("switch", "-q", "main")


def _dry(bracket: World) -> Checked | SaveStopped:
    return check_version(bracket.open(), SaveRequest("a check", new_ulid(), library=bracket.library))


def test_a_dry_run_whose_checkout_changes_during_each_capture_is_checkout_changed_and_judges_nothing(
    bracket: World,
) -> None:
    """PR #1818 r1: the dry run took no ``HEAD.lock`` and didn't check its pin after the capture, so a git command
    during it could give a mix of two checkouts to judge. It captures again once, then declines."""
    _other_commit(bracket)
    branches = iter(("other", "main"))
    with _at("capture.started", lambda: bracket.git("read-tree", "-m", "-u", next(branches))):
        refused = _dry(bracket)
    assert isinstance(refused, SaveStopped), refused
    assert (refused.finding.code, refused.published, refused.draft) == ("save.checkout_changed", False, None)
    assert tags(bracket.root) == []


def test_a_dry_run_whose_checkout_changes_during_the_first_capture_judges_the_second(bracket: World) -> None:
    _other_commit(bracket)
    changes = [lambda: bracket.git("read-tree", "-m", "-u", "other")]
    with _at("capture.started", lambda: changes.pop()() if changes else None):
        checked = _dry(bracket)
    assert isinstance(checked, Checked), checked
    assert tags(bracket.root) == []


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

    opened = bracket.open()
    with _at("step8.recorded", failing):
        kept = stopped(save_version(opened, SaveRequest("a save", new_ulid(), library=bracket.library)))
    assert (kept.finding.code, kept.published) == ("save.write_failed", True)
    assert (tags(bracket.root), locks(bracket.root), len(pending(bracket.root))) == (
        ["v0.1.0"],
        ["HEAD.lock"],
        1,
    )
    drafted = take_draft(opened)  # the handle opened before the save: no open settles it first
    assert isinstance(drafted, Drafted)
    assert [finding.code for finding in drafted.findings] == ["save.settled", "git.branch_skipped"]
    assert (locks(bracket.root), pending(bracket.root)) == ([], [])


def test_a_retry_whose_tag_was_deleted_is_result_stale_and_makes_no_tag_again(bracket: World) -> None:
    """A tag deleted with ordinary git leaves its save's stored result: a retry of that save is step 1's, which
    credits no version, and nothing is published again under the op_id."""
    saved(bracket.save("the first bracket"))
    (bracket.folder / "spec.md").write_text("A wider bracket.\n")
    op_id = new_ulid()
    second = saved(bracket.save("a wider bracket", op_id=op_id))
    bracket.git("tag", "-d", second.tag)
    before = bracket.git("for-each-ref", "refs/benchhand/")

    retried = stopped(bracket.save("a wider bracket", op_id=op_id))

    assert (retried.finding.code, retried.published) == ("save.result_stale", False)
    assert tags(bracket.root) == ["v0.1.0"]
    assert bracket.git("for-each-ref", "refs/benchhand/") == before  # <W>/head and the result ref included
    assert (locks(bracket.root), pending(bracket.root)) == ([], [])


def test_a_save_under_a_restores_op_id_is_refused_before_any_tag(bracket: World) -> None:
    """A restore's stored result holds the op_id: a save under it would leave that reply for its retry, so it is
    refused before the commit point, and the result and the tags stay."""
    saved(bracket.save("the first bracket"))
    (bracket.folder / "spec.md").write_text("A wider bracket.\n")
    op_id = new_ulid()
    restored = restore_version(bracket.open(), "0.1.0", op_id)
    assert isinstance(restored, Replayed) and restored.finished, restored
    (bracket.folder / "spec.md").write_text("A taller bracket.\n")
    before = bracket.git("for-each-ref", "refs/benchhand/")

    refused = stopped(bracket.save("a taller bracket", op_id=op_id))

    assert (refused.finding.code, refused.published) == ("write.record_invalid", False)
    assert refused.finding.subject == result_ref(bracket.site(), op_id)
    assert tags(bracket.root) == ["v0.1.0"]
    assert bracket.git("for-each-ref", "refs/benchhand/") == before
    assert (locks(bracket.root), pending(bracket.root)) == ([], [])


def test_a_save_after_a_version_that_lost_an_entity_document_is_previous_damaged(bracket: World) -> None:
    """The previous version's entity documents must give its manifest's entities_sha256: one dropped from its tree
    since is a damaged version, never an entity the next save reads as added, and no version is made."""
    saved(bracket.save("the first bracket"))
    drop_from_version(bracket.root, "v0.1.0", ".benchhand/version/entities/parameter/P-0001/width.json")
    (bracket.folder / "spec.md").write_text("A wider bracket.\n")

    refused = stopped(bracket.save("a wider bracket"))

    assert (refused.finding.code, refused.published) == ("save.previous_damaged", False)
    assert tags(bracket.root) == ["v0.1.0"]


def test_a_settlement_never_credits_another_reply_under_the_op_id(bracket: World) -> None:
    """A published save whose settlement waits finds another save's reply under its op_id: the settlement is
    refused, and the record, the lock and that result stay, so no retry is given the other save's reply."""
    first = new_ulid()
    saved(bracket.save("the first bracket", op_id=first))
    (bracket.folder / "spec.md").write_text("A wider bracket.\n")

    def failing() -> None:
        raise OSError(errno.EIO, "Input/output error")

    op_id = new_ulid()
    with _at("step8.recorded", failing):
        kept = stopped(bracket.save("a wider bracket", op_id=op_id))
    assert (kept.finding.code, kept.published) == ("save.write_failed", True)
    names = bracket.git("for-each-ref", "--format=%(refname)", "refs/benchhand/").splitlines()
    first_result = next(name for name in names if "/results/" in name and name.endswith(f"/{first}"))
    foreign = first_result.removesuffix(first) + op_id  # no open runs before it, which would settle the save
    bracket.git("update-ref", foreign, bracket.git("rev-parse", first_result))

    refused = open_project(bracket.folder)

    assert isinstance(refused, Refused) and refused.finding.code == "save.write_failed", refused
    assert (tags(bracket.root), locks(bracket.root), len(pending(bracket.root))) == (
        ["v0.1.0", "v0.1.1"],
        ["HEAD.lock"],
        1,
    )
    assert bracket.git("rev-parse", foreign) == bracket.git("rev-parse", first_result)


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


# --- review fixes of #1033 ---------------------------------------------------------------------------------------


def _b1_before_the_record(monkeypatch: pytest.MonkeyPatch) -> list[list[pygit2.Oid]]:
    """Record each B1 object list, in order, as the ref helpers pass it."""
    calls: list[list[pygit2.Oid]] = []
    synced = refs.sync_objects

    def sync_objects(store: object, oids: object) -> None:
        listed = list(oids)  # type: ignore[call-overload]
        calls.append(listed)
        synced(store, listed)  # type: ignore[arg-type]

    monkeypatch.setattr(refs, "sync_objects", sync_objects)
    return calls


def _synced_before_record(calls: list[list[pygit2.Oid]], commit: pygit2.Oid) -> set[pygit2.Oid]:
    """Every object B1 covered up to the create of ``<W>/pending-save``, the first B1 that names C."""
    covered: set[pygit2.Oid] = set()
    for listed in calls:
        covered.update(listed)
        if commit in listed:
            return covered
    raise AssertionError("no B1 named the version commit")


def _new_font(bracket: World) -> list[str]:
    (bracket.folder / "assets" / "fonts").mkdir(parents=True)
    (bracket.folder / "assets" / "fonts" / "font.ttf").write_bytes(b"\x00\x01font")
    return ["assets", "assets/fonts"]


def _deleted_module(bracket: World) -> list[str]:
    (bracket.folder / "lib" / "a").mkdir(parents=True)
    (bracket.folder / "lib" / "a" / "one.py").write_text("x = 1\n")
    (bracket.folder / "lib" / "a" / "two.py").write_text("y = 2\n")
    bracket.git("add", "-A")
    bracket.git("commit", "-qm", "lib")
    (bracket.folder / "lib" / "a" / "two.py").unlink()
    return ["lib", "lib/a"]


@pytest.mark.parametrize("arrange", [_new_font, _deleted_module], ids=["added", "deleted"])
def test_b1_covers_every_tree_a_changed_source_path_writes_before_the_record(
    bracket: World, monkeypatch: pytest.MonkeyPatch, arrange: Callable[[World], list[str]]
) -> None:
    """Design §3, B1: a new subtree under ``assets/``, and a ``lib/`` subtree a deletion rewrites, are synced
    before ``<W>/pending-save`` names C."""
    folders = arrange(bracket)
    calls = _b1_before_the_record(monkeypatch)
    version = saved(bracket.save())
    repo = pygit2.Repository(str(bracket.root))
    tree = repo[version.version_commit].peel(pygit2.Tree)
    covered = _synced_before_record(calls, version.version_commit)
    assert {folder: tree[folder].id in covered for folder in folders} == dict.fromkeys(folders, True)


def test_a_source_file_of_h0_deleted_before_the_first_save_leaves_c_and_its_manifest(tmp_path: Path) -> None:
    """C-55: with no ``<W>/head`` yet, H0's source still joins the path set; a sibling folder keeps its H0 entry."""
    bracket = world(tmp_path, subfolder="hw/bracket")
    (bracket.root / "hw" / "sibling").mkdir()
    (bracket.root / "hw" / "sibling" / "notes.txt").write_text("another project's notes\n")
    bracket.git("add", "-A")
    bracket.git("commit", "-qm", "sibling")
    h0 = bracket.git("rev-parse", "HEAD")
    (bracket.folder / "spec.md").unlink()  # tracked in H0, not staged
    version = saved(bracket.save("first"))
    repo = pygit2.Repository(str(bracket.root))
    commit = repo[version.version_commit].peel(pygit2.Commit)
    assert [str(parent) for parent in commit.parent_ids] == [h0]
    assert tree_entry(repo, str(commit.id), "hw/bracket/spec.md") is None
    manifest = json.loads(
        repo[commit.tree["hw/bracket/.benchhand/version/manifest.json"].id].peel(pygit2.Blob).data
    )
    assert "spec.md" not in manifest["source"]
    assert tree_entry(repo, str(commit.id), "hw/sibling/notes.txt") == tree_entry(
        repo, h0, "hw/sibling/notes.txt"
    )


def test_a_handle_whose_config_names_another_project_now_publishes_nothing(bracket: World) -> None:
    opened = bracket.open()
    config = bracket.folder / "benchhand.toml"
    config.write_text(config.read_text().replace(opened.project_id, new_ulid()))
    refused = stopped(save_version(opened, SaveRequest("a save", new_ulid(), library=bracket.library)))
    assert (refused.finding.code, refused.published) == ("project.changed", False)
    assert (tags(bracket.root), pending(bracket.root), tokens(bracket.root)) == ([], [], [])


def test_a_handle_saved_after_sparse_checkout_hid_a_part_gives_sparse_checkout(bracket: World) -> None:
    opened = bracket.open()
    first = saved(save_version(opened, SaveRequest("first", new_ulid(), library=bracket.library)))
    head = bracket.git("for-each-ref", "--format=%(objectname)", "refs/benchhand/*/wt/*/head")
    bracket.git("sparse-checkout", "set", "--no-cone", "/*", "!/parts/")
    assert not (bracket.folder / "parts").exists() and (bracket.folder / "benchhand.toml").exists()
    refused = stopped(save_version(opened, SaveRequest("second", new_ulid(), library=bracket.library)))
    assert (refused.finding.code, refused.published) == ("git.sparse_checkout", False)
    assert tags(bracket.root) == [first.tag]
    assert bracket.git("for-each-ref", "--format=%(objectname)", "refs/benchhand/*/wt/*/head") == head
    assert (pending(bracket.root), tokens(bracket.root)) == ([], [])


def _prefix(bracket: World, prefix: str) -> None:
    config = bracket.folder / "benchhand.toml"
    config.write_text(config.read_text() + f'\n[git]\ntag_prefix = "{prefix}"\n')


def test_a_retried_op_id_after_a_prefix_edit_returns_the_same_version(bracket: World) -> None:
    op_id = new_ulid()
    first = saved(bracket.save(op_id=op_id))
    _prefix(bracket, "r")
    again = saved(bracket.save(op_id=op_id))
    assert (again.retried, again.tag, again.tag_object, again.version_commit) == (
        True,
        "v0.1.0",
        first.tag_object,
        first.version_commit,
    )
    assert tags(bracket.root) == ["v0.1.0"]


def test_a_new_save_after_a_prefix_edit_is_refused(bracket: World) -> None:
    saved(bracket.save())
    _prefix(bracket, "r")
    (bracket.folder / "spec.md").write_text("A bracket, changed.\n")
    refused = stopped(bracket.save())
    assert (refused.finding.code, refused.finding.subject, refused.published) == (
        "git.tag_prefix_changed",
        "r",
        False,
    )
    assert (tags(bracket.root), pending(bracket.root), tokens(bracket.root)) == (["v0.1.0"], [], [])


def test_a_prefix_saved_into_the_config_during_capture_names_the_tag(bracket: World) -> None:
    config = bracket.folder / "benchhand.toml"
    edited = bracket.folder / ".benchhand.toml.editor"

    def rename_save() -> None:
        edited.write_text(config.read_text() + '\n[git]\ntag_prefix = "r"\n')
        edited.rename(config)

    with _at("capture.started", rename_save):
        version = saved(bracket.save())
    repo = pygit2.Repository(str(bracket.root))
    captured = (
        repo[repo[version.version_commit].peel(pygit2.Tree)["benchhand.toml"].id].peel(pygit2.Blob).data
    )
    assert b'tag_prefix = "r"' in captured
    assert (version.tag, tags(bracket.root)) == ("r0.1.0", ["r0.1.0"])


def _font_input(bracket: World) -> Path:
    config = bracket.folder / "benchhand.toml"
    config.write_text(config.read_text() + '\n[build.inputs]\nfont = "assets/font.ttf"\n')
    (bracket.folder / "assets").mkdir()
    return bracket.folder / "assets" / "font.ttf"


def test_a_build_input_that_is_a_link_out_of_the_project_is_refused(bracket: World, tmp_path: Path) -> None:
    target = tmp_path / "outside" / "font.ttf"
    target.parent.mkdir()
    target.write_bytes(b"\x00\x01the real font")
    link = _font_input(bracket)
    link.symlink_to(target)
    opened = bracket.open()
    refused = stopped(save_version(opened, SaveRequest("a save", new_ulid(), library=bracket.library)))
    assert (refused.finding.code, refused.finding.subject, refused.published) == (
        "save.input_outside",
        "font",
        False,
    )
    assert (tags(bracket.root), pending(bracket.root), tokens(bracket.root)) == ([], [], [])
    assert (os.readlink(link), target.read_bytes()) == (str(target), b"\x00\x01the real font")


def test_a_build_input_that_is_a_file_is_hashed_from_its_bytes(bracket: World) -> None:
    font = _font_input(bracket)
    font.write_bytes(b"\x00\x01the real font")
    version = saved(bracket.save())
    repo = pygit2.Repository(str(bracket.root))
    tree = repo[version.version_commit].peel(pygit2.Tree)
    manifest = json.loads(repo[tree[".benchhand/version/manifest.json"].id].peel(pygit2.Blob).data)
    assert manifest["inputs"]["font"] == {
        "path": "assets/font.ttf",
        "sha256": hashlib.sha256(b"\x00\x01the real font").hexdigest(),
    }


def test_a_message_past_its_cap_is_refused_before_any_lock(bracket: World) -> None:
    refused = stopped(bracket.save("m" * (16 * 1024 * 1024 + 1)))
    assert (refused.finding.code, refused.finding.subject, refused.published) == (
        "save.too_large",
        "message",
        False,
    )
    assert (tags(bracket.root), pending(bracket.root), tokens(bracket.root)) == ([], [], [])
    assert usable(bracket.root)


def test_a_record_past_its_readers_cap_is_refused_before_the_commit_point(
    bracket: World, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The writer and the reader share the cap: lowered, the small record of this save is past it."""
    monkeypatch.setattr(pending_save, "RECORD_CAP", 512)
    refused = stopped(bracket.save())
    assert (refused.finding.code, refused.finding.subject, refused.published) == (
        "save.too_large",
        "pending-save record",
        False,
    )
    assert (tags(bracket.root), pending(bracket.root), tokens(bracket.root)) == ([], [], [])
    assert usable(bracket.root)


def _result(**changes: object) -> CheckResult:
    """A valid save-milestone ``mass_target`` result, with ``changes`` made to it."""
    made = CheckResult(
        milestone=CheckResultMilestone.save,
        check="mass_target",
        subject="LMP-0004",
        status=CheckResultStatus.pass_,
        message="the mass is within its band",
        measured=CheckResultMeasured(quantity="mass", value=10.0, unit=Units.g),
        limit=CheckResultLimit(
            quantity="mass", comparison=CheckResultComparison.within, lower=9.0, upper=11.0, unit=Units.g
        ),
    )
    return made.model_copy(update=changes)


_BROKEN_RESULTS = [
    pytest.param(
        {"measured": None}, "/1", "dependentRequired isn't met", id="a limit with no measured value"
    ),
    pytest.param(
        {"measured": CheckResultMeasured(quantity="mass", value=float("nan"), unit=Units.g)},
        "/1/measured/value",
        "NaN and Infinity are not JSON numbers",
        id="a measured value that isn't a number",
    ),
]


@pytest.mark.parametrize(("changes", "pointer", "reason"), _BROKEN_RESULTS)
def test_a_save_check_that_breaks_the_check_result_contract_is_refused_before_the_commit_point(
    bracket: World, monkeypatch: pytest.MonkeyPatch, changes: dict[str, object], pointer: str, reason: str
) -> None:
    """Bead bhn-po3d4: the save writes each result into ``checks.json`` as it is, so a result its readers refuse,
    which the generated model lets through, makes no version: no tag, no record, no lock."""
    monkeypatch.setattr(named_save, "run_save_checks", lambda project: (_result(), _result(**changes)))

    refused = stopped(bracket.save())

    assert (refused.finding.code, refused.finding.path, refused.finding.pointer, refused.published) == (
        "save.checks_invalid",
        ".benchhand/version/checks.json",
        pointer,
        False,
    )
    assert refused.finding.message == (
        f"the save's checks break their contract at {pointer}: {reason}, so no version was made"
    )
    assert (tags(bracket.root), pending(bracket.root), tokens(bracket.root)) == ([], [], [])
    assert usable(bracket.root)


def test_a_save_whose_checks_keep_the_check_result_contract_writes_them_as_they_are(
    bracket: World, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(named_save, "run_save_checks", lambda project: (_result(),))

    version = saved(bracket.save())

    repo = pygit2.Repository(str(bracket.root))
    stored = repo[repo[version.version_commit].peel(pygit2.Tree)[".benchhand/version/checks.json"].id].peel(
        pygit2.Blob
    )
    [written] = json.loads(stored.data)
    assert (written["check"], written["measured"]["value"], written["limit"]["upper"]) == (
        "mass_target",
        10.0,
        11.0,
    )


def _failing_blob(monkeypatch: pytest.MonkeyPatch, failure: OSError) -> Callable[[], None]:
    """A ``create_blob`` that fails with ``failure`` once armed."""
    armed = {"on": False}
    create = pygit2.Repository.create_blob

    def create_blob(self: pygit2.Repository, data: bytes) -> pygit2.Oid:
        if armed["on"]:
            raise failure
        return create(self, data)

    monkeypatch.setattr(pygit2.Repository, "create_blob", create_blob)
    return lambda: armed.update(on=True)


def _failing_view(monkeypatch: pytest.MonkeyPatch, failure: OSError) -> Callable[[], None]:
    """A private project folder that can't be created once armed."""
    armed = {"on": False}
    folder = tempfile.TemporaryDirectory

    def temporary(*args: object, **kwargs: object) -> object:
        if armed["on"]:
            raise failure
        return folder(*args, **kwargs)  # type: ignore[call-overload]

    monkeypatch.setattr(entities.tempfile, "TemporaryDirectory", temporary)
    return lambda: armed.update(on=True)


def _failing_lock_sync(monkeypatch: pytest.MonkeyPatch, failure: OSError) -> Callable[[], None]:
    """A sync of the git dir, right after the lock's ``link()``, that fails."""
    synced = git_locks.sync_folder
    seen = {"calls": 0}

    def sync_folder(path: Path) -> None:
        seen["calls"] += 1
        if seen["calls"] == 1:
            raise failure
        synced(path)

    monkeypatch.setattr(git_locks, "sync_folder", sync_folder)
    return lambda: None


def _failing_lock_temporary(monkeypatch: pytest.MonkeyPatch, failure: OSError) -> Callable[[], None]:
    """A removal of the lock's temporary name, right after its ``link()``, that fails."""
    unlink = Path.unlink

    def failing(self: Path, missing_ok: bool = False) -> None:
        if self.parent.name == "benchhand" and self.name.startswith("HEAD.lock-") and self.suffix == ".tmp":
            raise failure
        unlink(self, missing_ok=missing_ok)

    monkeypatch.setattr(Path, "unlink", failing)
    return lambda: None


_ENOSPC = OSError(errno.ENOSPC, "No space left on device")
_EIO = OSError(errno.EIO, "Input/output error")
_BEFORE = [
    ("lock-sync-eio", _failing_lock_sync, _EIO, None),
    ("lock-temporary-eio", _failing_lock_temporary, _EIO, None),
    ("source-blob-enospc", _failing_blob, _ENOSPC, "capture.started"),
    ("project-view-enospc", _failing_view, _ENOSPC, "checkout.checked"),
]


@pytest.mark.parametrize(
    ("arm", "failure", "point"), [row[1:] for row in _BEFORE], ids=[row[0] for row in _BEFORE]
)
def test_a_write_error_before_the_commit_point_leaves_no_version_and_no_lock(
    bracket: World,
    monkeypatch: pytest.MonkeyPatch,
    arm: Callable[[pytest.MonkeyPatch, OSError], Callable[[], None]],
    failure: OSError,
    point: str | None,
) -> None:
    """FI-9: an ENOSPC or EIO from the lock's take to the commit point is ``save.write_failed``, and the exit runs."""
    armed = arm(monkeypatch, failure)
    with _at(point or "-", armed):
        refused = stopped(bracket.save())
    monkeypatch.undo()
    assert (refused.finding.code, refused.published) == ("save.write_failed", False)
    assert (tags(bracket.root), pending(bracket.root), locks(bracket.root)) == ([], [], [])
    assert usable(bracket.root)


def test_enospc_writing_the_result_after_the_commit_point_keeps_the_version_for_the_next_open(
    bracket: World, monkeypatch: pytest.MonkeyPatch
) -> None:
    armed = _failing_blob(monkeypatch, _ENOSPC)
    with _at("step8.recorded", armed):
        kept = stopped(bracket.save())
    monkeypatch.undo()
    assert (kept.finding.code, kept.published) == ("save.write_failed", True)
    assert (tags(bracket.root), locks(bracket.root), len(pending(bracket.root))) == (
        ["v0.1.0"],
        ["HEAD.lock"],
        1,
    )
    bracket.open()
    assert (tags(bracket.root), locks(bracket.root), pending(bracket.root)) == (["v0.1.0"], [], [])


@pytest.mark.parametrize(
    ("prefix", "tag"),
    [(".test", ".test0.1.0"), ("a..v", "a..v0.1.0")],
    ids=["leading-dot", "double-dot"],
)
def test_a_prefix_git_refuses_in_a_tag_name_is_refused_before_anything_is_written(
    bracket: World, prefix: str, tag: str
) -> None:
    _prefix(bracket, prefix)
    refused = stopped(bracket.save())
    assert (refused.finding.code, refused.finding.subject, refused.published) == (
        "git.tag_prefix_invalid",
        tag,
        False,
    )
    assert (tags(bracket.root), pending(bracket.root), locks(bracket.root)) == ([], [], [])


def _version_of(length: int) -> str:
    """A valid semver of ``length`` characters, which follows no version."""
    return "2.0." + "9" * (length - len("2.0."))


@pytest.mark.parametrize(("length", "code"), [(32, None), (33, "save.version_order")], ids=["32", "33"])
def test_a_version_of_32_characters_is_published_and_one_of_33_moves_no_ref(
    bracket: World, length: int, code: str | None
) -> None:
    """No version is published past the limit: no ref of the repository moves, though the capture may have left
    blobs in the object store."""
    version = _version_of(length)
    before = bracket.git("for-each-ref")

    outcome = bracket.save(version=version)

    if code is None:
        done = saved(outcome)
        assert (done.version, done.tag, tags(bracket.root)) == (version, f"v{version}", [f"v{version}"])
        return
    refused = stopped(outcome)
    assert (refused.finding.code, refused.published) == (code, False)
    assert "33 characters, past the 32" in refused.finding.message
    assert bracket.git("for-each-ref") == before
    assert (pending(bracket.root), locks(bracket.root)) == ([], [])


@pytest.mark.parametrize(
    ("room", "code"), [(245, None), (246, "git.tag_prefix_invalid")], ids=["250-bytes", "251-bytes"]
)
def test_a_first_tag_of_250_bytes_is_published_and_one_of_251_moves_no_ref(
    bracket: World, room: int, code: str | None
) -> None:
    """The prefix and ``0.1.0`` together: git writes ``refs/tags/<tag>.lock`` in a file name of 255 bytes."""
    _prefix(bracket, "p" * room)
    before = bracket.git("for-each-ref")

    outcome = bracket.save()

    if code is None:
        done = saved(outcome)
        assert (len(done.tag.encode()), tags(bracket.root)) == (250, [f"{'p' * room}0.1.0"])
        return
    refused = stopped(outcome)
    assert (refused.finding.code, refused.published) == (code, False)
    assert "251 bytes, past the 250" in refused.finding.message
    assert bracket.git("for-each-ref") == before
    assert (pending(bracket.root), locks(bracket.root)) == ([], [])


def test_a_project_whose_prefix_was_valid_before_still_opens_builds_restores_and_saves(
    bracket: World,
) -> None:
    """A prefix of 219 characters and ``0.1.0`` made a tag of 224 bytes that git wrote, before any limit on a prefix.
    Reading stays tolerant: the project opens, a build's job reads its configuration, a restore of the version
    reinstalls it after the prefix was shortened and the project opens again, and the next tag is published while
    the tag fits 250 bytes and refused past them."""
    long = "p" * 219
    _prefix(bracket, long)
    first = saved(bracket.save())
    assert first.tag == f"{long}0.1.0"

    opened = bracket.open()  # a project of 219 characters opens
    job = open_job(opened, "0.1.0")
    assert isinstance(job, Job), job
    staged = load_project_settings(job.source).model
    assert staged is not None and staged.git is not None and staged.git.tag_prefix == long

    config = bracket.folder / "benchhand.toml"
    config.write_text(config.read_text().replace(long, "p" * 10))
    restored = restore_version(bracket.open(), "0.1.0", new_ulid())
    assert isinstance(restored, Replayed) and restored.finished, restored
    assert config.read_text().count(long) == 1
    reopened = bracket.open()  # the restored, long prefix opens again

    (bracket.folder / "spec.md").write_text("A wider bracket.\n")
    before = bracket.git("for-each-ref")
    refused = stopped(
        save_version(
            reopened, SaveRequest("too long", new_ulid(), version=_version_of(32), library=bracket.library)
        )
    )
    assert (refused.finding.code, refused.published) == ("git.tag_prefix_invalid", False)
    assert "251 bytes, past the 250" in refused.finding.message
    assert bracket.git("for-each-ref") == before
    fitting = saved(bracket.save(version=_version_of(31)))
    assert (len(fitting.tag.encode()), fitting.tag) == (250, f"{long}{_version_of(31)}")


def test_a_retry_returns_the_stored_checks_suggestion_and_findings_whatever_the_config_says_now(
    bracket: World,
) -> None:
    op_id = new_ulid()
    first = saved(bracket.save(op_id=op_id))
    config = bracket.folder / "benchhand.toml"
    config.write_text(config.read_text() + '\n[git]\nbranch = "never"\n')
    again = saved(bracket.save(op_id=op_id))
    assert again.retried
    assert codes(again) == codes(first) == ["git.branch_skipped"]
    assert again.checks == first.checks and len(first.checks) == 3
    assert again.suggestion == first.suggestion


def test_a_tombstone_of_a_deleted_version_takes_its_name(bracket: World) -> None:
    opened = bracket.open()
    repo = pygit2.Repository(str(bracket.root))
    tombstone = {
        "format": "benchhand.tombstone/1",
        "version": "0.1.0",
        "tag_name": "v0.1.0",
        "tag_object": "1" * 40,
        "version_commit": "2" * 40,
        "build_commit": None,
        "deleted_at": "2026-12-23T10:00:00Z",
        "previous": None,
        "merged": None,
    }
    blob = repo.create_blob(json.dumps(tombstone).encode())
    repo.references.create(f"refs/benchhand/{opened.project_id}/deleted/{'1' * 40}", blob)
    refused = stopped(save_version(opened, SaveRequest("a save", new_ulid(), library=bracket.library)))
    assert (refused.finding.code, refused.finding.subject, refused.published) == (
        "save.version_taken",
        "v0.1.0",
        False,
    )
    assert (tags(bracket.root), pending(bracket.root), tokens(bracket.root)) == ([], [], [])


def test_a_lock_that_is_a_fifo_reads_as_gits_own_and_blocks_no_save(bracket: World) -> None:
    os.mkfifo(bracket.root / ".git" / "HEAD.lock")
    refused = stopped(bracket.save())
    assert (refused.finding.code, refused.finding.subject, refused.published) == (
        "save.git_busy",
        "HEAD.lock",
        False,
    )
    assert tags(bracket.root) == []


def test_files_that_change_on_every_capture_give_files_changing_and_a_usable_checkout(
    bracket: World, monkeypatch: pytest.MonkeyPatch
) -> None:
    """WB25: an already-open handle, and the reply itself, with no reopen: no tag, record or token."""
    opened = bracket.open()
    _rewritten_on_read(monkeypatch, "spec.md", times=1 + capture.RESTAGES)
    refused = stopped(save_version(opened, SaveRequest("a save", new_ulid(), library=bracket.library)))
    assert (refused.finding.code, refused.published) == ("save.files_changing", False)
    assert (tags(bracket.root), pending(bracket.root), tokens(bracket.root)) == ([], [], [])
    assert usable(bracket.root)


def test_an_editor_save_between_source_reads_gives_a_version_whose_tree_and_manifest_agree(
    bracket: World, monkeypatch: pytest.MonkeyPatch
) -> None:
    _rewritten_on_read(monkeypatch, "spec.md", times=1)
    version = saved(bracket.save())
    repo = pygit2.Repository(str(bracket.root))
    tree = repo[version.version_commit].peel(pygit2.Tree)
    spec = repo[tree["spec.md"].id].peel(pygit2.Blob).data
    manifest = json.loads(repo[tree[".benchhand/version/manifest.json"].id].peel(pygit2.Blob).data)
    assert spec == (bracket.folder / "spec.md").read_bytes()
    assert manifest["source"]["spec.md"] == hashlib.sha256(spec).hexdigest()


def _rewritten_on_read(monkeypatch: pytest.MonkeyPatch, path: str, times: int) -> None:
    """Append a byte to the project file ``path`` after each of its first ``times`` reads, as a program still
    writing it would (``test_capture``'s rewrite)."""
    read = capture._read_source  # noqa: SLF001 - the read of each staged path
    seen = {"reads": 0}

    def rewriting(root: int, relative: str) -> source_read.Entry | None:
        entry = read(root, relative)
        if relative == path and seen["reads"] < times:
            seen["reads"] += 1
            with open(path, "ab", opener=lambda name, flags: os.open(name, flags, dir_fd=root)) as file:
                file.write(b"#")
        return entry

    monkeypatch.setattr(capture, "_read_source", rewriting)


def _plan_of(bracket: World) -> Callable[[], None]:
    """At step 6, the pending record's worktree plan by path."""
    site = bracket.site()
    found: dict[str, dict[str, object]] = {}

    def read() -> None:
        pending_record = pending_save.read_pending(site)
        assert isinstance(pending_record, tuple)
        found.update((step.path, step.model_dump(mode="json")) for step in pending_record[1].worktree_plan)

    read.found = found  # type: ignore[attr-defined]
    return read


def test_the_worktree_plan_keeps_each_modes_it_finds(bracket: World) -> None:
    """Design §5 Write plans: ``.gitignore`` keeps its captured permission bits, and an H0 entry its mode."""
    ignore = bracket.folder / ".gitignore"
    ignore.write_text("build/\n")
    ignore.chmod(0o600)
    checks = bracket.folder / ".benchhand" / "version" / "checks.json"
    checks.parent.mkdir(parents=True, exist_ok=True)
    checks.write_text("[]\n")
    checks.chmod(0o755)
    bracket.git("add", "-f", ".gitignore", ".benchhand/version/checks.json")
    bracket.git("commit", "-qm", "modes")
    read = _plan_of(bracket)
    with _at("step6.recorded", read):
        saved(bracket.save())
    plan = read.found  # type: ignore[attr-defined]
    assert (plan[".gitignore"]["expect_mode"], plan[".gitignore"]["target_mode"]) == (0o600, 0o600)
    assert (
        plan[".benchhand/version/checks.json"]["expect_mode"],
        plan[".benchhand/version/checks.json"]["target_mode"],
    ) == (
        0o755,
        0o644,
    )


def test_a_rule_with_a_leading_space_is_another_rule() -> None:
    assert gitignore_bytes(b" exports/\n").endswith(b"\nexports/\n")
    assert gitignore_bytes(b".benchhand/*  \n!.benchhand/version/\nexports/\n") == (
        b".benchhand/*  \n!.benchhand/version/\nexports/\n"
    )


def test_the_machine_library_is_read_before_the_project_lock(
    bracket: World, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Design §7: the library's read can take the library lock and recover a write, so it runs before the project
    lock and the git lock."""
    events: list[str] = []
    library, held = named_save.open_library, named_save.hold_store_lock

    def open_library(folder: Path) -> object:
        events.append("library")
        return library(folder)

    def hold_store_lock(*args: object) -> object:
        events.append("project lock")
        return held(*args)  # type: ignore[arg-type]

    monkeypatch.setattr(named_save, "open_library", open_library)
    monkeypatch.setattr(named_save, "hold_store_lock", hold_store_lock)
    saved(bracket.save())
    assert events == ["library", "project lock"]


# --- review fixes of #1049, round 2 ------------------------------------------------------------------------------


def _state(root: Path) -> str:
    """Every benchhand ref of the repository and the object it names."""
    return git(root, "for-each-ref", "--format=%(refname) %(objectname)", "refs/benchhand/")


def test_a_sparse_checkout_that_finishes_between_the_site_check_and_the_pin_publishes_nothing(
    bracket: World, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The pin's own sparse check: a ``git sparse-checkout`` that ends after step 0 and before ``HEAD.lock`` is in
    the index the pin records, so the capture never reads the hidden part as deleted."""
    opened = bracket.open()
    first = saved(save_version(opened, SaveRequest("first", new_ulid(), library=bracket.library)))
    state = _state(bracket.root)
    take = named_save.take_lock

    def sparse_then_take(git_dir: Path, name: str, held: bytes) -> bool:
        bracket.git("sparse-checkout", "set", "--no-cone", "/*", "!/parts/")
        return take(git_dir, name, held)

    monkeypatch.setattr(named_save, "take_lock", sparse_then_take)
    refused = stopped(save_version(opened, SaveRequest("second", new_ulid(), library=bracket.library)))
    assert not (bracket.folder / "parts").exists()
    assert (refused.finding.code, refused.published) == ("git.sparse_checkout", False)
    assert (tags(bracket.root), _state(bracket.root)) == ([first.tag], state)
    assert (pending(bracket.root), tokens(bracket.root)) == ([], [])


def test_a_handle_of_a_worktree_moved_away_gives_stale_open_and_writes_no_worktrees_state(
    tmp_path: Path,
) -> None:
    """A handle outlives ``git worktree move``: with a new worktree at the old path, the handle's folder is that
    worktree's, whose id isn't the handle's, so the save writes neither worktree's state."""
    bracket = world(tmp_path)
    linked = tmp_path / "linked"
    bracket.git("worktree", "add", "-q", "-b", "side", str(linked))
    handle = open_project(linked)
    assert isinstance(handle, Opened)
    first = saved(save_version(handle, SaveRequest("first", new_ulid(), library=bracket.library)))
    bracket.git("worktree", "move", str(linked), str(tmp_path / "moved"))
    bracket.git("worktree", "add", "-q", "-b", "other", str(linked))
    assert isinstance(open_project(linked), Opened)
    (linked / "spec.md").write_text("A bracket, edited in the new worktree.\n")
    state = _state(bracket.root)
    refused = stopped(save_version(handle, SaveRequest("second", new_ulid(), library=bracket.library)))
    assert (refused.finding.code, refused.published) == ("project.stale_open", False)
    assert (tags(bracket.root), _state(bracket.root)) == ([first.tag], state)
    git_dirs = sorted((bracket.root / ".git" / "worktrees").iterdir())
    assert [
        name for folder in git_dirs for name in ("HEAD.lock", "index.lock") if (folder / name).exists()
    ] == []


def test_a_refusal_takes_no_draft_of_a_capture_that_names_another_project(bracket: World) -> None:
    """A captured ``benchhand.toml`` that parses and names another project id is ``project.changed`` before the
    refusal of an invalid file would draft that project's bytes into this one's state."""
    opened = bracket.open()
    config = bracket.folder / "benchhand.toml"
    config.write_text(config.read_text().replace(opened.project_id, new_ulid()))
    (bracket.folder / "materials.toml").write_text("[petg\n")
    state = _state(bracket.root)
    refused = stopped(save_version(opened, SaveRequest("a save", new_ulid(), library=bracket.library)))
    assert (refused.finding.code, refused.draft, refused.published) == ("project.changed", None, False)
    assert _state(bracket.root) == state
    assert (tags(bracket.root), pending(bracket.root), tokens(bracket.root)) == ([], [], [])


def test_a_record_that_passes_its_cap_until_step_8_adds_its_disposition_is_refused_before_the_tag(
    bracket: World, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The writer checks the record step 8 rewrites as well as the one step 6 writes: with the cap between their
    sizes, no tag is published that no settlement could finish."""
    site = bracket.site()
    sizes: dict[str, int] = {}

    def measure() -> None:
        found = pending_save.read_pending(site)
        assert isinstance(found, tuple)
        record = found[1]
        updated = record.model_copy(
            update={"disposition": pending_save.widest(record), "index_installed": True}
        )
        sizes.update(initial=len(pending_save._dump(record)), updated=len(pending_save._dump(updated)))  # noqa: SLF001
        raise OSError(errno.ENOSPC, "No space left on device")

    op_id = new_ulid()
    with _at("step6.recorded", measure):
        assert stopped(bracket.save(op_id=op_id)).published is False
    assert sizes["initial"] < sizes["updated"]
    monkeypatch.setattr(pending_save, "RECORD_CAP", (sizes["initial"] + sizes["updated"]) // 2)
    refused = stopped(bracket.save(op_id=op_id))
    assert (refused.finding.code, refused.finding.subject, refused.published) == (
        "save.too_large",
        "pending-save record",
        False,
    )
    assert (tags(bracket.root), pending(bracket.root), tokens(bracket.root)) == ([], [], [])


def test_a_tag_object_past_its_readers_cap_with_its_tagger_line_is_refused_before_the_tag(
    bracket: World,
) -> None:
    """A long configured identity makes a tag object the tag reader ignores; the writer refuses it. The repository
    names an email too: libgit2 reads an identity only when it holds both, and otherwise the save signs as
    ``benchhand``, so a test that set only the name passed on a host whose global config held an email."""
    bracket.git("config", "user.name", "n" * (70 * 1024))
    bracket.git("config", "user.email", "long@example.invalid")
    refused = stopped(bracket.save())
    assert (refused.finding.code, refused.finding.subject, refused.published) == (
        "save.too_large",
        "tag object",
        False,
    )
    assert (tags(bracket.root), pending(bracket.root), tokens(bracket.root)) == ([], [], [])
    assert usable(bracket.root)


def _signed_by(repo: pygit2.Repository, version: Saved) -> tuple[list[str], list[str]]:
    """The author and committer of the version commit, and the tagger of its tag, each as ``name <email>``."""
    commit = repo[version.version_commit].peel(pygit2.Commit)
    tag = repo[version.tag_object]
    assert isinstance(tag, pygit2.Tag)
    return [f"{who.name} <{who.email}>" for who in (commit.author, commit.committer)], [
        f"{tag.tagger.name} <{tag.tagger.email}>"
    ]


def test_a_repository_with_neither_user_name_nor_email_signs_as_benchhand(bracket: World) -> None:
    """The fixture isolates libgit2's search path, so a host identity can't leak into this repository."""
    version = saved(bracket.save())
    repo = pygit2.Repository(str(bracket.root))
    assert _signed_by(repo, version) == (
        ["benchhand <benchhand@localhost>", "benchhand <benchhand@localhost>"],
        ["benchhand <benchhand@localhost>"],
    )


def test_a_repository_with_both_user_name_and_email_signs_as_them(bracket: World) -> None:
    bracket.git("config", "user.name", "Ada Maker")
    bracket.git("config", "user.email", "ada@example.invalid")
    version = saved(bracket.save())
    repo = pygit2.Repository(str(bracket.root))
    assert _signed_by(repo, version) == (
        ["Ada Maker <ada@example.invalid>", "Ada Maker <ada@example.invalid>"],
        ["Ada Maker <ada@example.invalid>"],
    )


def _refused_save(world_: World, opened: Opened | None = None) -> SaveStopped:
    """A save through a handle opened before the refusal's snapshot, so the open's own writes are not in it."""
    opened = opened or world_.open()
    before = snapshot(world_.root / ".git")
    refused = stopped(save_version(opened, SaveRequest("a save", new_ulid(), library=world_.library)))
    assert snapshot(world_.root / ".git") == before, "a refused save wrote under .git"
    return refused


@pytest.mark.parametrize(
    ("config", "missing"),
    [
        ({"user.name": "Ada Maker"}, "user.email"),
        ({"user.email": "ada@example.invalid"}, "user.name"),
        ({"user.name": "Ada Maker", "user.email": ""}, "user.email"),
        ({"user.name": "  ", "user.email": "ada@example.invalid"}, "user.name"),
        ({"user.name": "Ada <Maker>", "user.email": "ada@example.invalid"}, "user.name"),
        ({"user.name": "Ada Maker", "user.email": "ada>@example.invalid"}, "user.email"),
    ],
    ids=["name-only", "email-only", "blank-email", "blank-name", "bracket-name", "bracket-email"],
)
def test_a_repository_with_half_an_identity_refuses_the_save_and_names_the_missing_key(
    bracket: World, config: dict[str, str], missing: str
) -> None:
    """git would guess an email from the user and host, which puts the host name into a tag that is pushed; the
    save refuses, writes nothing, and names the key."""
    for key, value in config.items():
        bracket.git("config", key, value)
    refused = _refused_save(bracket)
    assert (refused.finding.code, refused.finding.subject, refused.published) == (
        "save.identity_incomplete",
        missing,
        False,
    )
    assert f"git config {missing} " in refused.finding.message
    assert (tags(bracket.root), pending(bracket.root), tokens(bracket.root)) == ([], [], [])
    assert usable(bracket.root)


def test_incomplete_identity_refuses_without_writing_source_blobs(bracket: World) -> None:
    """The refusal comes before the capture: an edit of the user's is no blob in the object database, and no ref,
    lock or object under .git changed."""
    bracket.git("config", "user.name", "Ada Maker")
    (bracket.folder / "spec.md").write_bytes(b"A bracket nobody has saved, unique bytes 9f3a\n")
    oid = run_git(bracket.folder, "hash-object", "spec.md").stdout.strip()
    assert run_git(bracket.root, "cat-file", "-e", oid).returncode != 0
    refused = _refused_save(bracket)
    assert (refused.finding.code, refused.published) == ("save.identity_incomplete", False)
    assert run_git(bracket.root, "cat-file", "-e", oid).returncode != 0


def test_a_refusal_for_an_incomplete_identity_leaves_an_earlier_pending_save_for_the_next_open(
    bracket: World, tmp_path: Path
) -> None:
    """Settling an earlier save writes, so a new op_id's refusal comes before it."""
    killed_opened = bracket.open()
    early = SaveRequest("early", new_ulid(), library=bracket.library)
    killed_at(tmp_path, lambda: save_version(killed_opened, early), "step6.recorded")
    bracket.git("config", "user.name", "Ada Maker")
    refused = _refused_save(bracket, killed_opened)
    assert refused.finding.code == "save.identity_incomplete"
    assert (len(pending(bracket.root)), locks(bracket.root)) == (1, ["HEAD.lock"])


def test_a_retry_of_a_published_save_needs_no_identity(bracket: World) -> None:
    op_id = new_ulid()
    first = saved(bracket.save(op_id=op_id))
    bracket.git("config", "user.name", "Ada Maker")
    again = saved(bracket.save(op_id=op_id))
    assert (again.retried, again.version_commit) == (True, first.version_commit)


def test_a_retry_of_a_recorded_save_settles_it_and_then_refuses_before_head_lock(
    bracket: World, tmp_path: Path
) -> None:
    """The recovery of the retry's own earlier run is the one write a refusal may follow; the new version needs
    the identity, so the retry stops before ``HEAD.lock`` and the capture."""
    op_id = new_ulid()
    opened = bracket.open()
    request = SaveRequest("early", op_id, library=bracket.library)
    killed_at(tmp_path, lambda: save_version(opened, request), "step6.recorded")
    bracket.git("config", "user.name", "Ada Maker")
    refused = stopped(save_version(opened, request))
    assert refused.finding.code == "save.identity_incomplete"
    assert (tags(bracket.root), locks(bracket.root), pending(bracket.root)) == ([], [], [])


_AUTHOR = {"GIT_AUTHOR_NAME": "Au Thor", "GIT_AUTHOR_EMAIL": "author@example.invalid"}
_COMMITTER = {"GIT_COMMITTER_NAME": "Com Mitter", "GIT_COMMITTER_EMAIL": "committer@example.invalid"}


def test_named_save_honors_explicit_git_identity_environment(
    bracket: World, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Each role takes its own environment pair over the half config, as git does, and nothing is guessed."""
    bracket.git("config", "user.name", "Ada Maker")
    for name, value in {**_AUTHOR, **_COMMITTER}.items():
        monkeypatch.setenv(name, value)
    version = saved(bracket.save())
    repo = pygit2.Repository(str(bracket.root))
    assert _signed_by(repo, version) == (
        ["Au Thor <author@example.invalid>", "Com Mitter <committer@example.invalid>"],
        ["Com Mitter <committer@example.invalid>"],
    )


def test_a_role_takes_the_role_config_before_the_user_config(bracket: World) -> None:
    bracket.git("config", "user.name", "Ada Maker")
    bracket.git("config", "user.email", "ada@example.invalid")
    bracket.git("config", "committer.name", "Com Mitter")
    version = saved(bracket.save())
    repo = pygit2.Repository(str(bracket.root))
    assert _signed_by(repo, version)[0] == [
        "Ada Maker <ada@example.invalid>",
        "Com Mitter <ada@example.invalid>",
    ]


@pytest.mark.parametrize(
    ("env", "missing"),
    [
        ({"GIT_AUTHOR_NAME": "Au Thor"}, "user.email"),
        ({"GIT_COMMITTER_EMAIL": "committer@example.invalid"}, "user.name"),
        ({**_AUTHOR, "GIT_AUTHOR_EMAIL": " "}, "GIT_AUTHOR_EMAIL"),
    ],
    ids=["author-name-only", "committer-email-only", "blank-author-email"],
)
def test_a_half_environment_identity_refuses_without_writing(
    bracket: World, monkeypatch: pytest.MonkeyPatch, env: dict[str, str], missing: str
) -> None:
    for name, value in env.items():
        monkeypatch.setenv(name, value)
    refused = _refused_save(bracket)
    assert (refused.finding.code, refused.finding.subject, refused.published) == (
        "save.identity_incomplete",
        missing,
        False,
    )


def _is_tag(path: str) -> bool:
    return path.endswith("/refs/tags/v0.1.0")


def _is_result(path: str) -> bool:
    return "/results/" in path


def _is_head(path: str) -> bool:
    return path.endswith("/head") and "/refs/benchhand/" in path


def _failing_sync(monkeypatch: pytest.MonkeyPatch, failing: Callable[[str], bool]) -> dict[str, bool]:
    """A ref sync that fails on each path ``failing`` names while the returned switch is on: a written ref's B2, and
    the B2 that :func:`~benchhand_core.project.refs.sync_ref` runs again on a ref it finds in place."""
    fault = {"on": True}
    synced, synced_found = refs.sync_file, refs._sync_ref_file

    def sync_file(path: Path) -> None:
        if fault["on"] and failing(path.as_posix()):
            raise OSError(errno.EIO, "Input/output error")
        synced(path)

    def sync_found(fd: int, path: Path) -> None:
        if fault["on"] and failing(path.as_posix()):
            raise OSError(errno.EIO, "Input/output error")
        synced_found(fd, path)

    monkeypatch.setattr(refs, "sync_file", sync_file)
    monkeypatch.setattr(refs, "_sync_ref_file", sync_found)
    return fault


@pytest.mark.parametrize("failing", [_is_tag, _is_result, _is_head], ids=["tag", "result", "head"])
def test_a_retry_while_the_settlement_keeps_failing_says_the_version_is_published(
    bracket: World, monkeypatch: pytest.MonkeyPatch, failing: Callable[[str], bool]
) -> None:
    _failing_sync(monkeypatch, failing)
    opened = bracket.open()
    op_id = new_ulid()
    kept = stopped(save_version(opened, SaveRequest("a save", op_id, library=bracket.library)))
    again = stopped(save_version(opened, SaveRequest("a save", op_id, library=bracket.library)))
    assert (kept.published, again.finding.code, again.published) == (True, "store.sync_failed", True)
    assert tags(bracket.root) == ["v0.1.0"]


def _linked(bracket: World, tmp_path: Path) -> Opened:
    """The project opened in a linked worktree of its repository."""
    linked = tmp_path / "linked"
    bracket.git("worktree", "add", "-q", "-b", "side", str(linked))
    opened = open_project(linked)
    assert isinstance(opened, Opened)
    return opened


def test_a_retry_in_another_worktree_while_the_origin_settles_says_the_version_is_published(
    bracket: World, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The origin's result sync keeps failing; the linked worktree's retry neither credits the tag as done nor
    settles the origin's record."""
    _failing_sync(monkeypatch, _is_result)
    linked = _linked(bracket, tmp_path)
    op_id = new_ulid()
    assert stopped(bracket.save(op_id=op_id)).published
    state = _state(bracket.root)
    again = stopped(save_version(linked, SaveRequest("a save", op_id, library=bracket.library)))
    assert (again.finding.code, again.finding.subject, again.published) == (
        "save.pending_elsewhere",
        "v0.1.0",
        True,
    )
    assert (_state(bracket.root), len(pending(bracket.root)), locks(bracket.root)) == (
        state,
        1,
        ["HEAD.lock"],
    )


def test_a_retry_in_another_worktree_after_the_origin_settled_gives_the_origins_stored_reply(
    bracket: World, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    fault = _failing_sync(monkeypatch, _is_result)
    linked = _linked(bracket, tmp_path)
    op_id = new_ulid()
    assert stopped(bracket.save(op_id=op_id)).published
    fault["on"] = False
    bracket.open()  # the origin settles its save
    again = saved(save_version(linked, SaveRequest("a save", op_id, library=bracket.library)))
    assert (again.retried, again.tag, codes(again)) == (True, "v0.1.0", ["git.branch_skipped"])


def test_a_save_in_another_worktree_after_a_tag_whose_sync_failed_is_refused(
    bracket: World, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The version a save follows is synced again first, so a fresh save never builds on a tag that may not be on
    disk."""
    _failing_sync(monkeypatch, _is_tag)
    linked = _linked(bracket, tmp_path)
    assert stopped(bracket.save()).published
    (Path(linked.folder) / "spec.md").write_text("A bracket, changed.\n")
    refused = stopped(save_version(linked, SaveRequest("next", new_ulid(), library=bracket.library)))
    assert (refused.finding.code, refused.published) == ("store.sync_failed", False)
    assert tags(bracket.root) == ["v0.1.0"]


def test_a_first_save_under_a_prefix_that_overlaps_another_projects_tags_is_refused(tmp_path: Path) -> None:
    """``v10.1.0`` under ``v1`` is ``10.1.0`` under ``v``, so B's first tag would join A's version line."""
    a, b = two_projects(tmp_path, "v1")
    saved(a.save())
    refused = stopped(b.save())
    assert (refused.finding.code, refused.finding.subject, refused.published) == (
        "git.tag_prefix_conflict",
        "v0.1.0",
        False,
    )
    assert tags(a.root) == ["v0.1.0"]
    (a.folder / "spec.md").write_text("A bracket, changed.\n")
    assert saved(a.save()).tag == "v0.1.1"


def test_a_tracked_submodule_under_a_source_glob_keeps_its_h0_entry(bracket: World) -> None:
    """The walk never enters a nested repository, so H0's git link is neither captured nor recorded absent."""
    vendor = bracket.folder / "assets" / "vendor"
    vendor.mkdir(parents=True)
    git(vendor, "init", "-q", "-b", "main")
    (vendor / "lib.txt").write_text("vendored\n")
    git(vendor, "add", "-A")
    git(vendor, "commit", "-qm", "vendor")
    (bracket.folder / "assets" / "logo.txt").write_text("a logo\n")
    bracket.git("add", "-A")
    bracket.git("commit", "-qm", "vendor")
    repo = pygit2.Repository(str(bracket.root))
    h0 = bracket.git("rev-parse", "HEAD")
    link = tree_entry(repo, h0, "assets/vendor")
    assert link is not None and link[1] == pygit2.enums.FileMode.COMMIT
    version = saved(bracket.save())
    assert tree_entry(repo, str(version.version_commit), "assets/vendor") == link
    assert tree_entry(repo, str(version.version_commit), "assets/logo.txt") is not None


def test_a_retry_of_a_later_save_gives_the_suggestion_the_save_gave(bracket: World) -> None:
    """A save after a source edit records reasons that aren't ambiguous, so the retry's suggestion and findings
    are the save's."""
    saved(bracket.save())
    (bracket.folder / "spec.md").write_text("A bracket, changed.\n")
    op_id = new_ulid()
    second = saved(bracket.save(op_id=op_id))
    again = saved(bracket.save(op_id=op_id))
    assert (second.version, again.retried) == ("0.1.1", True)
    assert again.suggestion == second.suggestion
    assert "semver.capability_not_assessed" not in codes(
        second
    )  # bead bhn-cx23l: a note that asked for nothing
    assert codes(again) == codes(second)


def test_a_tombstone_reserves_only_its_own_version(bracket: World) -> None:
    opened = bracket.open()
    repo = pygit2.Repository(str(bracket.root))
    tombstone = {
        "format": "benchhand.tombstone/1",
        "version": "0.1.0",
        "tag_name": "v0.1.0",
        "tag_object": "1" * 40,
        "version_commit": "2" * 40,
        "build_commit": None,
        "deleted_at": "2026-12-23T10:00:00Z",
        "previous": None,
        "merged": None,
    }
    blob = repo.create_blob(json.dumps(tombstone).encode())
    repo.references.create(f"refs/benchhand/{opened.project_id}/deleted/{'1' * 40}", blob)
    version = saved(save_version(opened, SaveRequest("a save", new_ulid(), "0.2.0", library=bracket.library)))
    assert (version.tag, tags(bracket.root)) == ("v0.2.0", ["v0.2.0"])


def test_project_files_past_their_aggregate_cap_are_refused_before_any_is_parsed(
    bracket: World, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(named_save, "PROJECT_FILES_CAP", 64)
    refused = stopped(bracket.save())
    assert (refused.finding.code, refused.finding.subject, refused.published) == (
        "save.too_large",
        "project files",
        False,
    )
    assert (tags(bracket.root), pending(bracket.root), tokens(bracket.root)) == ([], [], [])


def test_a_git_table_that_breaks_its_contract_is_save_invalid_naming_its_first_message_and_nothing_is_written(
    bracket: World,
) -> None:
    config = bracket.folder / "benchhand.toml"
    edited = bracket.folder / ".benchhand.toml.editor"

    def break_the_table() -> None:  # after the open, which refuses such a file itself
        edited.write_text(config.read_text() + '\n[git]\nbranch = "sometimes"\n')
        edited.rename(config)

    with _at("capture.started", break_the_table):
        refused = stopped(bracket.save())

    assert (refused.finding.code, refused.finding.path, refused.finding.subject, refused.published) == (
        "save.invalid",
        "benchhand.toml",
        "git",
        False,
    )
    assert "Input should be" in refused.finding.message
    assert (tags(bracket.root), pending(bracket.root), locks(bracket.root)) == ([], [], [])


def test_a_lock_the_exit_of_a_refusal_cannot_remove_is_a_warning_beside_the_refusal(
    bracket: World, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The refusal stands, as ``save.too_large`` with no version; each lock whose removal fails is ``save.lock_left``,
    named by the lock (the save holds ``HEAD.lock`` here)."""
    monkeypatch.setattr(pending_save, "RECORD_CAP", 512)
    synced = git_locks.sync_folder
    armed = {"on": False}

    def sync_folder(path: Path) -> None:
        if armed["on"]:
            raise _EIO
        synced(path)

    monkeypatch.setattr(git_locks, "sync_folder", sync_folder)

    with _at("capture.started", lambda: armed.update(on=True)):
        refused = stopped(bracket.save())

    assert (refused.finding.code, refused.published) == ("save.too_large", False)
    left = [
        (each.code, each.severity.value, each.subject)
        for each in refused.findings
        if each.code == "save.lock_left"
    ]
    assert left == [("save.lock_left", "warning", "HEAD.lock")]


SHEET_PROJECT = LAMP_FDM.parent / "bracket-sheet"


@pytest.mark.parametrize(("length", "code"), [(17, None), (18, "drawing.cell_unfit")])
def test_a_drawn_project_s_version_fits_the_rev_cell_at_1_8_mm_or_is_refused(
    tmp_path: Path, length: int, code: str | None
) -> None:
    """The title block's Rev. cell holds the version's semver: 8 characters at 3.5 mm, and 17 shrunk to 1.8 mm, the
    smallest size (bead bhn-h3q4z). A project with a part sheet takes a version of 17; one of 18 is refused before
    anything is published, naming the cell and the length. Its dry run gives the same outcome first, and names no
    version the save refuses."""
    drawn = world(tmp_path, source=SHEET_PROJECT)
    version = _version_of(length)
    dry = check_version(
        drawn.open(), SaveRequest("a check", new_ulid(), version=version, library=drawn.library)
    )

    outcome = drawn.save(version=version)

    if code is None:
        assert isinstance(dry, Checked) and dry.version == version, dry
        assert (saved(outcome).version, tags(drawn.root)) == (version, [f"v{version}"])
        return
    assert isinstance(dry, SaveStopped) and (dry.finding.code, dry.published) == (code, False), dry
    refused = stopped(outcome)
    assert (refused.finding.code, refused.finding.subject, refused.published) == (code, "revision", False)
    assert "18 characters" in refused.finding.message
    assert "Rev. cell" in refused.finding.message
    assert (tags(drawn.root), pending(drawn.root), locks(drawn.root)) == ([], [], [])


def _bought(folder: Path) -> None:
    """Each part of the bracket bought, with the ``[drawing]`` table it keeps: a build draws no sheet of it."""
    for part in sorted((folder / "parts").glob("*/part.toml")):
        text = part.read_text(encoding="utf-8")
        lines = text.splitlines()
        first_table = next(index for index, line in enumerate(lines) if line.startswith("["))
        lines = [  # the part's own keys: `[drawing.surface_texture]` keeps its `process`
            line
            for index, line in enumerate(lines)
            if index > first_table or not line.startswith(("process = ", "kernel = ", "model = "))
        ]
        text = "\n".join(lines).replace(
            'supply = "make"', 'supply = "buy"\nmanufacturer = "Acme"\nmpn = "BRK"'
        )
        part.write_text(text + "\n", encoding="utf-8")


def _no_defaults(folder: Path) -> None:
    config = folder / "benchhand.toml"
    text = config.read_text(encoding="utf-8")
    config.write_text(text[: text.index("# The part-sheet defaults")], encoding="utf-8")


@pytest.mark.parametrize("change", [_bought, _no_defaults], ids=["bought", "no_defaults"])
def test_a_project_whose_build_draws_no_sheet_takes_a_version_the_rev_cell_doesn_t_hold(
    tmp_path: Path, change: Callable[[Path], None]
) -> None:
    """The Rev. cell binds only a version whose build draws a sheet: a made part with a ``[drawing]`` table in a
    project with the ``[drawing]`` defaults (``cellfit.draws_sheet``, review of PR #1797 r1, P2)."""
    source = tmp_path / "source"
    shutil.copytree(SHEET_PROJECT, source, ignore=shutil.ignore_patterns("__pycache__"))
    change(source)
    drawn = world(tmp_path, source=source)
    version = _version_of(18)

    outcome = drawn.save(version=version)

    assert saved(outcome).version == version
