# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The named save killed at its boundaries, and raced by git commands held in their hooks (design-v8.7 §§5 Named
save, Recovering a pending save; §14 M2.8, WB10 to WB12, WB22 and WB25) [FI-6, FI-7, FI-9, C-40].

A kill stops a forked save with ``SIGKILL`` at a named pause point, and a fresh open settles what it left. A git
command is held in its own hook (``post-index-change`` or ``reference-transaction``) while the save runs, so no
test depends on timing. Every row checks after the reopen that no benchhand token is left in ``HEAD.lock``."""

from __future__ import annotations

import json
import os
from pathlib import Path

import pygit2
import pytest
from benchhand_contracts import Finding
from benchhand_core.project.drafts import Drafted, take_draft
from benchhand_core.project.faults import fault_hook
from benchhand_core.project.open import Refused, open_project
from benchhand_core.project.ulid import new_ulid
from git_support import plain_git, snapshot

from .save_support import (
    Child,
    HeldGit,
    World,
    killed_at,
    locks,
    pending,
    run_git,
    saved,
    stopped,
    tags,
    world,
)

__all__ = ["plain_git"]


@pytest.fixture
def bracket(tmp_path: Path) -> World:
    return world(tmp_path)


def _results(root: Path) -> list[str]:
    refs = run_git(root, "for-each-ref", "--format=%(refname)", "refs/benchhand/").stdout.splitlines()
    return [ref for ref in refs if "/results/" in ref]


def _other_branch(bracket: World) -> None:
    """A branch ``other`` whose spec.md differs from main's."""
    bracket.git("switch", "-q", "-c", "other")
    (bracket.folder / "spec.md").write_text("Another bracket.\n")
    bracket.git("commit", "-qam", "other")
    bracket.git("switch", "-q", "main")


def test_a_kill_after_the_record_leaves_no_version_after_open(bracket: World, tmp_path: Path) -> None:
    """WB11: the record is gone, no lock is left, and a retry makes one version."""
    op_id = new_ulid()
    killed_at(tmp_path, lambda: bracket.save(op_id=op_id), "step6.recorded")
    assert (locks(bracket.root), len(pending(bracket.root))) == (["HEAD.lock"], 1)
    bracket.open()
    assert (tags(bracket.root), locks(bracket.root), pending(bracket.root)) == ([], [], [])
    saved(bracket.save(op_id=op_id))
    assert tags(bracket.root) == ["v0.1.0"]


def test_a_kill_after_the_tag_leaves_the_version_after_open_and_keeps_an_editors_bytes(
    bracket: World, tmp_path: Path
) -> None:
    """WB12, tag only: exactly one tag, the in-place write to .gitignore kept, and a retry returns the version."""
    ignore = bracket.folder / ".gitignore"
    ignore.write_bytes(b"build/\n")
    bracket.git("add", ".gitignore")
    bracket.git("commit", "-qm", "ignore")
    op_id = new_ulid()
    editor = os.open(ignore, os.O_WRONLY)
    try:
        killed_at(tmp_path, lambda: bracket.save(op_id=op_id), "published")
        os.write(editor, b"dist/\n")
        os.ftruncate(editor, len(b"dist/\n"))
    finally:
        os.close(editor)
    assert locks(bracket.root) == ["HEAD.lock"]
    bracket.open()
    assert (tags(bracket.root), locks(bracket.root), pending(bracket.root)) == (["v0.1.0"], [], [])
    assert ignore.read_bytes() == b"dist/\n"
    again = saved(bracket.save(op_id=op_id))
    assert (again.retried, again.version) == (True, "0.1.0")


def test_a_kill_after_the_objects_leaves_a_stale_lock_that_open_removes(
    bracket: World, tmp_path: Path
) -> None:
    """WB10: git commit fails while the token is left, open removes it, and a retry makes exactly one version."""
    op_id = new_ulid()
    killed_at(tmp_path, lambda: bracket.save(op_id=op_id), "step5.written")
    blocked = run_git(bracket.root, "commit", "--allow-empty", "-qm", "blocked")
    assert blocked.returncode != 0 and "cannot lock ref 'HEAD'" in blocked.stderr
    bracket.open()
    assert (tags(bracket.root), locks(bracket.root)) == ([], [])
    assert run_git(bracket.root, "commit", "--allow-empty", "-qm", "rerun").returncode == 0
    saved(bracket.save(op_id=op_id))
    saved(bracket.save(op_id=op_id))
    assert tags(bracket.root) == ["v0.1.0"]


def _take_the_name(tmp_path: Path, bracket: World) -> None:
    linked = tmp_path / "linked"
    bracket.git("worktree", "add", "-q", "--detach", str(linked))
    run_git(linked, "tag", "v0.1.0")


def test_another_worktree_taking_the_name_before_the_commit_point_gives_version_taken(
    bracket: World, tmp_path: Path
) -> None:
    child = Child(tmp_path, lambda: bracket.save(), ["step6.recorded"])
    child.wait_for("step6.recorded")
    _take_the_name(tmp_path, bracket)
    child.release("step6.recorded")
    outcome = child.finish()
    assert outcome["codes"] == ["save.version_taken"]
    assert (locks(bracket.root), pending(bracket.root), _results(bracket.root)) == ([], [], [])


def test_the_losers_open_deletes_its_record_and_leaves_its_checkout_alone(
    bracket: World, tmp_path: Path
) -> None:
    killed_at(tmp_path, lambda: bracket.save(), "step6.recorded")
    _take_the_name(tmp_path, bracket)
    taken = bracket.git("rev-parse", "refs/tags/v0.1.0")
    index = (bracket.root / ".git" / "index").read_bytes()
    files = {path: digest for path, digest in snapshot(bracket.root).items() if not path.startswith(".git")}
    bracket.open()
    assert (pending(bracket.root), locks(bracket.root)) == ([], [])
    assert bracket.git("rev-parse", "refs/tags/v0.1.0") == taken
    assert (bracket.root / ".git" / "index").read_bytes() == index
    assert {
        path: digest for path, digest in snapshot(bracket.root).items() if not path.startswith(".git")
    } == files


def test_a_switch_held_after_its_index_write_fails_to_move_head_and_the_version_records_the_files(
    bracket: World,
) -> None:
    """E7, case 1: a switch held in ``post-index-change`` before the pin has written the files and the index; it
    fails at its HEAD move under the save's lock. The version's parent is H0, its source is what is on disk, and
    HEAD still names main."""
    _other_branch(bracket)
    h0 = bracket.git("rev-parse", "main")
    switch = HeldGit(bracket.root, "post-index-change", "switch", "-q", "other")
    switch.wait_held()
    ended: list[tuple[int, str]] = []

    def release(point: str) -> None:
        if point == "capture.started":
            ended.append(switch.release())

    with fault_hook(release):
        version = saved(bracket.save())
    [(status, err)] = ended
    assert status != 0 and "cannot lock ref 'HEAD'" in err
    repo = pygit2.Repository(str(bracket.root))
    commit = repo[version.version_commit].peel(pygit2.Commit)
    assert [str(parent) for parent in commit.parent_ids] == [h0]
    assert repo[commit.tree["spec.md"].id].peel(pygit2.Blob).data == (bracket.folder / "spec.md").read_bytes()
    assert (bracket.folder / "spec.md").read_bytes() == b"Another bracket.\n"
    assert bracket.git("symbolic-ref", "HEAD") == "refs/heads/main"


def test_a_switch_held_while_it_moves_head_gives_git_busy_and_no_version(bracket: World) -> None:
    """E7, case 2: a switch held in its ``reference-transaction`` hook holds HEAD.lock, so the save writes
    nothing."""
    _other_branch(bracket)
    switch = HeldGit(bracket.root, "reference-transaction", "switch", "-q", "other")
    switch.wait_held()
    try:
        refused = stopped(bracket.save())
    finally:
        status, _ = switch.release()
    assert (refused.finding.code, refused.finding.subject, refused.published) == (
        "save.git_busy",
        "HEAD.lock",
        False,
    )
    assert status == 0
    assert (tags(bracket.root), pending(bracket.root)) == ([], [])


@pytest.mark.parametrize("point", ["step9.result", "step9.head"])
def test_a_kill_in_step_9_is_finished_on_open_with_the_recorded_skip(
    bracket: World, tmp_path: Path, point: str
) -> None:
    """WB22, tag only: the result holds the skip, the index and every file are untouched by the settlement, and
    the record and HEAD.lock are gone."""
    op_id = new_ulid()
    killed_at(tmp_path, lambda: bracket.save(op_id=op_id), point)
    git_dir = bracket.root / ".git"
    index = (git_dir / "index").read_bytes()
    inodes = {path.name: path.stat().st_ino for path in bracket.folder.rglob("*") if ".git" not in path.parts}
    bracket.open()
    assert (git_dir / "index").read_bytes() == index
    assert {
        path.name: path.stat().st_ino for path in bracket.folder.rglob("*") if ".git" not in path.parts
    } == inodes
    assert (pending(bracket.root), locks(bracket.root), len(_results(bracket.root))) == ([], [], 1)
    again = saved(bracket.save(op_id=op_id))
    assert again.disposition is not None
    assert (again.disposition.outcome.value, again.disposition.reason.value) == ("skipped", "tag_only")  # type: ignore[union-attr]


def test_a_server_already_open_settles_a_killed_save_before_its_own_write(
    bracket: World, tmp_path: Path
) -> None:
    """WB22's variant: a second process opened before the kill; its next write, a draft, settles the save first."""
    earlier = bracket.open()
    killed_at(tmp_path, lambda: bracket.save(), "step9.head")
    (bracket.folder / "spec.md").write_text("A bracket, drafted.\n")
    drafted = take_draft(earlier)
    assert isinstance(drafted, Drafted) and drafted.draft is not None
    assert [finding.code for finding in drafted.findings] == ["save.settled"]
    assert (pending(bracket.root), locks(bracket.root), len(_results(bracket.root))) == ([], [], 1)


def test_a_pending_save_of_a_newer_format_refuses_the_open_and_changes_nothing(
    bracket: World, tmp_path: Path
) -> None:
    """C-40: ``store.format_unknown``, and no file, ref or lock changes."""
    killed_at(tmp_path, lambda: bracket.save(), "step6.recorded")
    [ref] = pending(bracket.root)
    repo = pygit2.Repository(str(bracket.root))
    blob = repo.create_blob(json.dumps({"format": "benchhand.pending-save/2"}).encode())
    builder = repo.TreeBuilder()
    builder.insert("save.json", blob, pygit2.enums.FileMode.BLOB)
    signature = pygit2.Signature("test", "test@example.invalid")
    newer = repo.create_commit(None, signature, signature, "newer\n", builder.write(), [])
    bracket.git("update-ref", ref, str(newer))
    before = snapshot(bracket.root)
    refused = open_project(bracket.folder)
    assert isinstance(refused, Refused)
    assert isinstance(refused.finding, Finding) and refused.finding.code == "store.format_unknown"
    assert snapshot(bracket.root) == before
