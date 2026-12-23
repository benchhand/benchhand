# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""Save step 8 killed at each row of §12's kill table, then finished by a fresh open (design-v8.7 §12; §14 M2.9,
WB13 to WB18, WB13a run 2, WB20 (iii), WB21, WB22 and WB23) [V7-2, FI-5, FI-6, FI-7].

A kill stops a forked save with ``SIGKILL`` at a named pause point, the user's action runs, and a fresh open
settles what the save left. A retry with the save's ``op_id`` gives the reply the settlement stored."""

from __future__ import annotations

from pathlib import Path

import pygit2
import pytest
from benchhand_contracts import Finding
from benchhand_core.project.faults import fault_hook
from benchhand_core.project.named_save import Saved, SaveStopped
from benchhand_core.project.open import Refused, open_project
from benchhand_core.project.ulid import new_ulid
from git_support import plain_git

from .save_support import (
    World,
    branched,
    changed_entries,
    index_entries,
    killed_at,
    locks,
    pending,
    run_git,
    saved,
    tags,
)

__all__ = ["plain_git"]

_SPEC = "spec.md"
_REVISED = "A bracket, revised.\n"


@pytest.fixture
def bracket(tmp_path: Path) -> World:
    """A branch-enabled bracket whose spec.md the save changes, and README.txt staged by the user, outside every
    path the save manages."""
    found = branched(tmp_path)
    (found.folder / _SPEC).write_text(_REVISED)
    (found.root / "README.txt").write_text("staged by the user\n")
    found.git("add", "README.txt")
    return found


def _outcome(version: Saved) -> tuple[str, str | None]:
    assert version.disposition is not None
    reason = version.disposition.reason
    return version.disposition.outcome.value, None if reason is None else reason.value


def _blob(root: Path, commit: str, path: str) -> str:
    return run_git(root, "rev-parse", f"{commit}:{path}").stdout.strip()


def _killed(bracket: World, tmp_path: Path, point: str) -> tuple[str, str]:
    """Kill the save at ``point``; its ``op_id`` and H0."""
    op_id = new_ulid()
    h0 = bracket.git("rev-parse", "HEAD")
    killed_at(tmp_path, lambda: bracket.save(op_id=op_id), point)
    return op_id, h0


def _finished(bracket: World, h0: str, staged: tuple[str, int]) -> str:
    """The open finished §12: branch at C, every managed entry C's, the user's staged file kept, no lock or record
    left, and a following git add succeeds. C."""
    [tag] = tags(bracket.root)
    c = bracket.git("rev-parse", f"refs/tags/{tag}^{{commit}}")
    assert bracket.git("rev-parse", "refs/heads/main") == c
    entries = index_entries(bracket.root)
    for path, entry in changed_entries(bracket.root, h0, c).items():
        assert entries.get(path) == entry, path
    assert entries["README.txt"] == staged
    assert (locks(bracket.root), pending(bracket.root)) == ([], [])
    assert run_git(bracket.root, "add", _SPEC).returncode == 0
    return c


@pytest.mark.parametrize(
    "point",
    ["§12.index_locked", "§12.branch", "installed(.gitignore)", "§12.index", "§12.marked", "§12.unlocked"],
)
def test_a_kill_after_each_step_is_finished_on_open(bracket: World, tmp_path: Path, point: str) -> None:
    """WB13, WB16 and the rows of steps 1, 3 to 7: the open adopts both locks where they hold the token."""
    staged = index_entries(bracket.root)["README.txt"]
    op_id, h0 = _killed(bracket, tmp_path, point)
    if point == "§12.index_locked":  # WB13: git add fails while the token is left
        assert run_git(bracket.root, "add", _SPEC).returncode != 0
    bracket.open()
    _finished(bracket, h0, staged)
    again = saved(bracket.save(op_id=op_id))
    assert (again.retried, _outcome(again)) == (True, ("integrated", None))


def test_a_kill_with_both_locks_lost_before_the_branch_moved_runs_step_8_afresh(
    bracket: World, tmp_path: Path
) -> None:
    """The row with B at H0 and index.lock not ours: nothing was written, so the open takes fresh locks."""
    staged = index_entries(bracket.root)["README.txt"]
    _, h0 = _killed(bracket, tmp_path, "§12.index_locked")
    for name in ("index.lock", "HEAD.lock"):
        (bracket.root / ".git" / name).unlink()
    bracket.open()
    _finished(bracket, h0, staged)


def test_a_kill_in_step_4_keeps_an_editors_save_on_the_other_path(bracket: World, tmp_path: Path) -> None:
    """WB15: one of two worktree-plan paths written; an editor's bytes on the other are kept as a conflict."""
    staged = index_entries(bracket.root)["README.txt"]
    op_id, h0 = _killed(bracket, tmp_path, "installed(.gitignore)")
    manifest = bracket.folder / ".benchhand" / "version" / "manifest.json"
    manifest.parent.mkdir(parents=True, exist_ok=True)
    manifest.write_bytes(b"the editor's\n")
    bracket.open()
    _finished(bracket, h0, staged)
    assert manifest.read_bytes() == b"the editor's\n"
    again = saved(bracket.save(op_id=op_id))
    assert again.disposition is not None
    assert again.disposition.worktree_conflicts == [".benchhand/version/manifest.json"]
    assert "save.worktree_conflict" in [finding.code for finding in again.findings]


def test_a_kill_after_the_mark_leaves_the_index_bytes_as_they_are(bracket: World, tmp_path: Path) -> None:
    """WB17: no further index write once ``index_installed`` is recorded."""
    _killed(bracket, tmp_path, "§12.marked")
    index = (bracket.root / ".git" / "index").read_bytes()
    bracket.open()
    assert (bracket.root / ".git" / "index").read_bytes() == index
    assert (locks(bracket.root), pending(bracket.root)) == ([], [])


def test_a_revert_staged_after_the_index_unlock_stays_staged(bracket: World, tmp_path: Path) -> None:
    """WB18 [V7-2]: kill after step 7, stage H0's blob of a managed path, reopen: the index still holds it."""
    _, h0 = _killed(bracket, tmp_path, "§12.unlocked")
    original = _blob(bracket.root, h0, _SPEC)
    bracket.git("update-index", "--cacheinfo", f"100644,{original},{_SPEC}")
    bracket.open()
    assert index_entries(bracket.root)[_SPEC] == (original, 0o100644)
    assert (locks(bracket.root), pending(bracket.root)) == ([], [])


def test_a_lost_index_lock_after_the_branch_moved_gives_checkout_not_updated(
    bracket: World, tmp_path: Path
) -> None:
    """WB14 [V7-2]: kill after step 3, delete index.lock by hand, stage H0's blob, reopen: no index write."""
    op_id, h0 = _killed(bracket, tmp_path, "§12.branch")
    (bracket.root / ".git" / "index.lock").unlink()
    original = _blob(bracket.root, h0, _SPEC)
    bracket.git("update-index", "--cacheinfo", f"100644,{original},{_SPEC}")
    bracket.open()
    again = saved(bracket.save(op_id=op_id))
    assert _outcome(again) == ("checkout_not_updated", "index_lock_lost")
    [finding] = [finding for finding in again.findings if finding.code == "save.checkout_not_updated"]
    assert "git restore --staged --" in finding.message and _SPEC in finding.message
    assert index_entries(bracket.root)[_SPEC] == (original, 0o100644)
    assert bracket.git("rev-parse", "refs/heads/main") == str(again.version_commit)
    assert tags(bracket.root) == ["v0.1.0"]
    assert (locks(bracket.root), pending(bracket.root)) == ([], [])


def test_a_foreign_index_lock_after_the_kill_gives_git_busy_and_the_next_open_finishes(
    bracket: World, tmp_path: Path
) -> None:
    """The row of a lock held by another tool: the record stays, benchhand's own locks go, the foreign lock is
    left; once it is gone the open finishes by the rows above."""
    op_id, _ = _killed(bracket, tmp_path, "§12.branch")
    lock = bracket.root / ".git" / "index.lock"
    lock.write_bytes(b"another tool\n")
    refused = open_project(bracket.folder)
    assert isinstance(refused, Refused) and isinstance(refused.finding, Finding)
    assert (refused.finding.code, refused.finding.subject) == ("git.busy", "index.lock")
    assert (lock.read_bytes(), locks(bracket.root), len(pending(bracket.root))) == (
        b"another tool\n",
        ["index.lock"],
        1,
    )
    lock.unlink()
    bracket.open()
    again = saved(bracket.save(op_id=op_id))
    assert _outcome(again) == ("checkout_not_updated", "index_lock_lost")


def test_a_kill_whose_head_lock_was_lost_and_head_switched_gives_head_moved(
    bracket: World, tmp_path: Path
) -> None:
    """The row of HEAD.lock not ours: taken anew, HEAD names another branch, so nothing more is written to git."""
    bracket.git("branch", "other")
    op_id, h0 = _killed(bracket, tmp_path, "§12.index_locked")
    for name in ("index.lock", "HEAD.lock"):
        (bracket.root / ".git" / name).unlink()
    bracket.git("symbolic-ref", "HEAD", "refs/heads/other")
    index = (bracket.root / ".git" / "index").read_bytes()
    bracket.open()
    again = saved(bracket.save(op_id=op_id))
    assert _outcome(again) == ("checkout_not_updated", "head_moved")
    assert bracket.git("rev-parse", "refs/heads/main") == h0
    assert (bracket.root / ".git" / "index").read_bytes() == index
    assert (locks(bracket.root), pending(bracket.root)) == ([], [])


def test_a_kill_after_the_index_lock_with_cs_blob_staged_still_skips(tmp_path: Path) -> None:
    """WB13a, run 2: the branch is at H0, so the open runs the H0-only test, and it skips as uninterrupted."""
    bracket = branched(tmp_path)
    (bracket.folder / _SPEC).write_text(_REVISED)
    bracket.git("add", _SPEC)
    index = (bracket.root / ".git" / "index").read_bytes()
    op_id, h0 = _killed(bracket, tmp_path, "§12.index_locked")
    bracket.open()
    assert bracket.git("rev-parse", "refs/heads/main") == h0
    assert (bracket.root / ".git" / "index").read_bytes() == index
    assert (tags(bracket.root), locks(bracket.root), pending(bracket.root)) == (["v0.1.0"], [], [])
    again = saved(bracket.save(op_id=op_id))
    assert _outcome(again) == ("skipped", "index_differs")


def test_a_branch_moved_from_another_worktree_and_a_kill_after_the_tag_gives_checkout_not_updated(
    tmp_path: Path,
) -> None:
    """WB20 (iii): the open finds B at neither H0 nor C, and B keeps X."""
    bracket = branched(tmp_path)
    h0 = bracket.git("rev-parse", "HEAD")
    linked = tmp_path / "linked"
    bracket.git("worktree", "add", "-q", "-b", "side", str(linked))
    x = bracket.git("commit-tree", "-p", h0, "-m", "x", f"{h0}^{{tree}}")
    op_id = new_ulid()

    def save() -> Saved | SaveStopped:
        def move(point: str) -> None:
            if point == "capture.started":
                run_git(linked, "update-ref", "refs/heads/main", x)

        with fault_hook(move):
            return bracket.save(op_id=op_id)

    killed_at(tmp_path, save, "published")
    bracket.open()
    again = saved(bracket.save(op_id=op_id))
    assert _outcome(again) == ("checkout_not_updated", "branch_moved")
    assert bracket.git("rev-parse", "refs/heads/main") == x


def test_a_kill_after_a_skip_is_recorded_and_unlocked_keeps_the_skip(tmp_path: Path) -> None:
    """WB21 [FI-7]: the user's restore after the kill makes the index H0's, and the recorded skip stands."""
    bracket = branched(tmp_path)
    (bracket.folder / _SPEC).write_text(_REVISED)
    bracket.git("add", _SPEC)
    (bracket.folder / _SPEC).write_text("A bracket, revised again.\n")
    op_id, h0 = _killed(bracket, tmp_path, "§12.skip.unlocked")
    bracket.git("restore", "--staged", _SPEC)
    index = (bracket.root / ".git" / "index").read_bytes()
    stats = {
        path: (path.stat().st_ino, path.stat().st_mtime_ns)
        for path in bracket.folder.rglob("*")
        if path.is_file() and ".git" not in path.parts
    }
    bracket.open()
    assert bracket.git("rev-parse", "refs/heads/main") == h0
    assert (bracket.root / ".git" / "index").read_bytes() == index
    assert {path: (path.stat().st_ino, path.stat().st_mtime_ns) for path in stats} == stats
    again = saved(bracket.save(op_id=op_id))
    assert _outcome(again) == ("skipped", "index_differs")


@pytest.mark.parametrize("point", ["step9.result", "step9.head", "step9.record_deleted"])
def test_a_kill_in_step_9_after_a_kept_gitignore_edit_keeps_the_disposition(
    tmp_path: Path, point: str
) -> None:
    """WB22 and WB23: the result holds ``integrated`` with the ``.gitignore`` conflict; the settlement writes
    neither the index nor a managed file."""
    bracket = branched(tmp_path)
    op_id = new_ulid()

    def save() -> Saved | SaveStopped:
        def edit(name: str) -> None:
            if name == "§12.branch":
                (bracket.folder / ".gitignore").write_bytes(b"the editor's\n")

        with fault_hook(edit):
            return bracket.save(op_id=op_id)

    killed_at(tmp_path, save, point)
    index = (bracket.root / ".git" / "index").read_bytes()
    inodes = {
        path: path.stat().st_ino
        for path in bracket.folder.rglob("*")
        if path.is_file() and ".git" not in path.parts
    }
    bracket.open()
    assert (bracket.root / ".git" / "index").read_bytes() == index
    assert {path: path.stat().st_ino for path in inodes} == inodes
    assert (locks(bracket.root), pending(bracket.root)) == ([], [])
    again = saved(bracket.save(op_id=op_id))
    assert again.disposition is not None
    assert (again.disposition.outcome.value, again.disposition.worktree_conflicts) == (
        "integrated",
        [".gitignore"],
    )
    assert (bracket.root / ".gitignore").read_bytes() == b"the editor's\n"
    assert pygit2.Repository(str(bracket.root)).head.target == again.version_commit
