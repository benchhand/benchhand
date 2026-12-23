# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""Save step 8 killed at each row of §12's kill table, then finished by a fresh open (design-v8.7 §12; §14 M2.9,
WB13 to WB18, WB13a run 2, WB20 (iii), WB21, WB22 and WB23) [V7-2, FI-5, FI-6, FI-7].

A kill stops a forked save with ``SIGKILL`` at a named pause point, the user's action runs, and a fresh open
settles what the save left. A retry with the save's ``op_id`` gives the reply the settlement stored."""

from __future__ import annotations

import subprocess
from pathlib import Path

import pygit2
import pytest
from benchhand_contracts import Finding
from benchhand_contracts.models.store.intent_schema import PlanPath
from benchhand_contracts.models.store.pending_save_schema import PendingSaveRecord
from benchhand_core.project import branch_update, pending_save, refs
from benchhand_core.project.faults import fault_hook
from benchhand_core.project.named_save import Saved, SaveStopped
from benchhand_core.project.open import Opened, Refused, open_project
from benchhand_core.project.pending_save import read_pending, update_pending
from benchhand_core.project.plan_records import PlanSite
from benchhand_core.project.recovered import Recovered, clear_slots, list_slots
from benchhand_core.project.ulid import new_ulid
from git_support import plain_git

from .save_support import (
    Child,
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
    worktree_files,
    world,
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
    assert not (bracket.root / ".git" / "refs" / "heads" / "main.lock").exists()
    assert run_git(bracket.root, "add", _SPEC).returncode == 0
    return c


@pytest.mark.parametrize(
    "point",
    [
        "§12.index_locked",
        "§12.branch",
        "installed(.gitignore)",
        "§12.branch_locked",
        "§12.index",
        "§12.marked",
        "§12.unlocked",
    ],
)
def test_a_kill_after_each_step_is_finished_on_open(bracket: World, tmp_path: Path, point: str) -> None:
    """WB13, WB16 and the rows of steps 1, 3 to 7: the open adopts both locks where they hold the token, and
    unlinks the branch's ref lock a kill in steps 5 and 6 left."""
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
    assert finding.action is not None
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


def _other_worktree_commit(bracket: World, tmp_path: Path) -> tuple[Path, str]:
    """A linked worktree on ``side`` and X, a commit there that changes spec.md, a managed path."""
    linked = tmp_path / "linked"
    bracket.git("worktree", "add", "-q", "-b", "side", str(linked))
    (linked / _SPEC).write_text("A bracket, from the other worktree.\n")
    run_git(linked, "commit", "-qam", "x")
    return linked, run_git(linked, "rev-parse", "HEAD").stdout.strip()


def _codes(opened: Opened) -> list[tuple[str, str | None]]:
    return [(finding.code, finding.subject) for finding in opened.findings]


def test_a_branch_moved_after_the_recovery_reads_it_at_c_gives_checkout_not_updated(
    bracket: World, tmp_path: Path
) -> None:
    """P1: the open finds B at C, runs the plan, and another worktree moves B to X before the index write."""
    op_id, _ = _killed(bracket, tmp_path, "§12.branch")
    linked, x = _other_worktree_commit(bracket, tmp_path)
    index = (bracket.root / ".git" / "index").read_bytes()

    def move(point: str) -> None:
        if point == "§12.files":
            run_git(linked, "update-ref", "refs/heads/main", x)

    with fault_hook(move):
        opened = bracket.open()
    assert ("save.checkout_not_updated", "branch_moved") in _codes(opened)
    assert bracket.git("rev-parse", "refs/heads/main") == x
    assert (bracket.root / ".git" / "index").read_bytes() == index
    again = saved(bracket.save(op_id=op_id))
    assert _outcome(again) == ("checkout_not_updated", "branch_moved")
    assert (locks(bracket.root), pending(bracket.root)) == ([], [])


def test_a_branch_checked_out_elsewhere_after_the_kill_keeps_the_recovered_save_tag_only(
    bracket: World, tmp_path: Path
) -> None:
    """P1: the recovery, with B still at H0, runs the same guard before it moves B."""
    op_id, h0 = _killed(bracket, tmp_path, "§12.index_locked")
    other = tmp_path / "other"
    bracket.git("worktree", "add", "-q", "--force", str(other), "main")
    opened = bracket.open()
    assert ("git.branch_skipped", "branch_checked_out") in _codes(opened)
    assert bracket.git("rev-parse", "refs/heads/main") == h0
    assert run_git(other, "status", "--porcelain").stdout == ""
    again = saved(bracket.save(op_id=op_id))
    assert _outcome(again) == ("skipped", "branch_checked_out")


def _record_order(monkeypatch: pytest.MonkeyPatch) -> list[tuple[str, str]]:
    """Each ref file B2 syncs, each worktree-plan path step 4 runs and each git lock unlinked, in order: a written
    ref's B2, and the B2 that :func:`~benchhand_core.project.refs.sync_ref` runs again on a ref it finds in place."""
    events: list[tuple[str, str]] = []
    sync_file, run, release = refs.sync_file, branch_update.run_path, pending_save.release_lock
    sync_found = refs._sync_ref_file

    def synced(path: Path) -> None:
        events.append(("sync", Path(path).as_posix()))
        sync_file(path)

    def synced_found(fd: int, path: Path) -> None:
        events.append(("sync", Path(path).as_posix()))
        sync_found(fd, path)

    def ran(site: PlanSite, owner: object, entry: PlanPath) -> object:
        events.append(("write", entry.path))
        return run(site, owner, entry)  # type: ignore[arg-type]

    def released(folder: Path, name: str, held: bytes) -> None:
        events.append(("release", name))
        release(folder, name, held)

    monkeypatch.setattr(refs, "sync_file", synced)
    monkeypatch.setattr(refs, "_sync_ref_file", synced_found)
    monkeypatch.setattr(branch_update, "run_path", ran)
    monkeypatch.setattr(branch_update, "release_lock", released)
    monkeypatch.setattr(pending_save, "release_lock", released)
    return events


def _first(events: list[tuple[str, str]], kind: str, end: str = "") -> int:
    return next(at for at, (found, what) in enumerate(events) if found == kind and what.endswith(end))


def test_a_recovery_syncs_the_branch_again_before_it_writes_a_file(
    bracket: World, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """P1: the kill may have come after libgit2 moved B and before its B2; the open finds B at C and runs B2 on it
    before step 4 writes a worktree file."""
    _killed(bracket, tmp_path, "§12.branch")
    events = _record_order(monkeypatch)
    bracket.open()
    assert _first(events, "sync", "/refs/heads/main") < _first(events, "write")


@pytest.mark.parametrize("point", ["§12.marked", "§12.skip.recorded"])
def test_a_recovery_syncs_a_recorded_disposition_again_before_it_unlinks_index_lock(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, point: str
) -> None:
    """P1: the kill may have come after the mark, or a skip, replaced ``<W>/pending-save`` and before its B2; the
    open runs B2 on it before it unlinks ``index.lock``."""
    bracket = branched(tmp_path)
    (bracket.folder / _SPEC).write_text(_REVISED)
    if point == "§12.skip.recorded":  # a staged entry: the save records index_differs
        bracket.git("add", _SPEC)
    _killed(bracket, tmp_path, point)
    events = _record_order(monkeypatch)
    bracket.open()
    assert _first(events, "sync", "/pending-save") < _first(events, "release", "index.lock")
    assert (locks(bracket.root), pending(bracket.root)) == ([], [])
    assert not (bracket.root / ".git" / "refs" / "heads" / "main.lock").exists()


def test_a_recovery_whose_precondition_fails_with_the_branch_at_c_writes_no_file(
    bracket: World, tmp_path: Path
) -> None:
    """P1: core.autocrlf turned on after the kill: nothing more is written, and the open says why."""
    op_id, _ = _killed(bracket, tmp_path, "§12.branch")
    bracket.git("config", "core.autocrlf", "true")
    files = worktree_files(bracket.root)
    index = (bracket.root / ".git" / "index").read_bytes()
    opened = bracket.open()
    assert ("save.checkout_not_updated", "filtered_path") in _codes(opened)
    assert worktree_files(bracket.root) == files
    assert (bracket.root / ".git" / "index").read_bytes() == index
    again = saved(bracket.save(op_id=op_id))
    assert _outcome(again) == ("checkout_not_updated", "filtered_path")
    assert (locks(bracket.root), pending(bracket.root)) == ([], [])


def test_a_lost_index_lock_with_an_edited_gitignore_reports_both_on_open_and_retry(
    bracket: World, tmp_path: Path
) -> None:
    """P1: the plan runs for the lost lock's row and keeps the editor's ``.gitignore``; the open and the retry
    name both the lost lock and the kept file, and the staged blob stays staged."""
    op_id, h0 = _killed(bracket, tmp_path, "§12.branch")
    (bracket.root / ".git" / "index.lock").unlink()
    original = _blob(bracket.root, h0, _SPEC)
    bracket.git("update-index", "--cacheinfo", f"100644,{original},{_SPEC}")
    ignore = bracket.folder / ".gitignore"
    ignore.write_bytes(b"the editor's\n")
    opened = bracket.open()
    expected = [("save.checkout_not_updated", "index_lock_lost"), ("save.worktree_conflict", None)]
    assert [entry for entry in _codes(opened) if entry in expected] == expected
    again = saved(bracket.save(op_id=op_id))
    assert _outcome(again) == ("checkout_not_updated", "index_lock_lost")
    assert again.disposition is not None and again.disposition.worktree_conflicts == [".gitignore"]
    assert [finding.path for finding in again.findings if finding.code == "save.worktree_conflict"] == [
        ".gitignore"
    ]
    assert ignore.read_bytes() == b"the editor's\n"
    assert index_entries(bracket.root)[_SPEC] == (original, 0o100644)


def test_a_folder_put_at_a_path_while_the_save_moved_it_is_named_and_kept_by_clear(tmp_path: Path) -> None:
    """P1: ``.gitignore`` becomes a folder with a note after its classification, and a new file takes the name
    before the put-back; the folder stays in its slot, the reply names that slot, and clear leaves the note."""
    bracket = branched(tmp_path)
    op_id = new_ulid()
    ignore = bracket.folder / ".gitignore"
    ignore.write_bytes(b"*.tmp\n")  # H0's, which the save adds its rules to
    bracket.git("add", ".gitignore")
    bracket.git("commit", "-qm", "an ignore file")
    child = Child(
        tmp_path, lambda: bracket.save(op_id=op_id), ["classified(.gitignore)", "displaced(.gitignore)"]
    )
    child.wait_for("classified(.gitignore)")
    ignore.unlink()
    ignore.mkdir()
    (ignore / "note.txt").write_bytes(b"an untracked note\n")
    child.release("classified(.gitignore)")
    child.wait_for("displaced(.gitignore)")
    ignore.write_bytes(b"a new file\n")
    child.release("displaced(.gitignore)")
    child.finish()
    again = saved(bracket.save(op_id=op_id))
    assert again.disposition is not None and again.disposition.worktree_conflicts == [".gitignore"]
    [slot] = again.disposition.recovered or []
    note = bracket.folder / slot.slot / "note.txt"
    assert (slot.path, note.read_bytes(), ignore.read_bytes()) == (
        ".gitignore",
        b"an untracked note\n",
        b"a new file\n",
    )
    assert ("write.recovered", slot.slot) in [(finding.code, finding.path) for finding in again.findings]
    site = bracket.site()
    listed = list_slots(site)
    assert isinstance(listed, Recovered)
    [report] = [report for report in listed.slots.slots if report.slot == slot.slot]
    assert report.only_copy
    cleared = clear_slots(site, None)
    assert isinstance(cleared, Recovered)
    assert [(finding.code, finding.path) for finding in cleared.skipped] == [
        ("recovered.slot_skipped", slot.slot)
    ]
    assert note.read_bytes() == b"an untracked note\n"


_CONTRADICTIONS = {
    "integrated with a reason": ({"outcome": "integrated", "reason": "index_differs"}, True),
    "a skip without a reason": ({"outcome": "skipped", "reason": None}, False),
    "a skip with worktree conflicts": (
        {"outcome": "skipped", "reason": "index_differs", "worktree_conflicts": [".gitignore"]},
        False,
    ),
    "checkout_not_updated with a skip's reason": (
        {"outcome": "checkout_not_updated", "reason": "index_busy"},
        False,
    ),
    "branch_checked_out naming no worktree": ({"outcome": "skipped", "reason": "branch_checked_out"}, False),
    "a worktree with another reason": (
        {"outcome": "skipped", "reason": "index_busy", "checked_out_in": "/elsewhere"},
        False,
    ),
    "the index installed with no disposition": (None, True),
    "integrated with the index not installed": ({"outcome": "integrated", "reason": None}, False),
}


@pytest.mark.parametrize("name", list(_CONTRADICTIONS))
def test_a_contradictory_disposition_is_refused_before_any_write(
    bracket: World, tmp_path: Path, name: str
) -> None:
    """P2: each shape step 8 never writes breaks the schema, so the record's writer refuses it and the ref keeps
    what it names."""
    site = bracket.site(bracket.open())  # opened before the kill, so no open settles the record
    _killed(bracket, tmp_path, "§12.index_locked")
    found = read_pending(site)
    assert isinstance(found, tuple)
    commit, record = found
    disposition, installed = _CONTRADICTIONS[name]
    document = record.model_dump(mode="json", by_alias=True, exclude_unset=True)
    document.update(disposition=disposition, index_installed=installed)
    bad = PendingSaveRecord.model_validate(document)
    with pytest.raises(ValueError, match="would break its shape"):
        update_pending(site, commit, bad)
    assert bracket.git("rev-parse", site.state.ref("pending-save")) == str(commit)


def test_the_restore_action_keeps_a_file_staged_under_a_path_the_version_deletes(tmp_path: Path) -> None:
    """P0: C deletes ``lib/retired.py``; after a kill at step 3 the user removes ``index.lock``, stages
    ``lib/retired.py/new.py`` and edits it again. The action the open offers gives each managed path C's entry and
    keeps the staged blob, which a pathspec naming ``lib/retired.py`` would have unstaged."""
    bracket = branched(tmp_path)
    retired = bracket.folder / "lib" / "retired.py"
    retired.parent.mkdir()
    retired.write_text("x = 1\n")
    bracket.git("add", "-A")
    bracket.git("commit", "-qm", "a module to retire")
    retired.unlink()
    (bracket.folder / _SPEC).write_text(_REVISED)
    _, h0 = _killed(bracket, tmp_path, "§12.branch")
    (bracket.root / ".git" / "index.lock").unlink()
    retired.mkdir()
    (retired / "new.py").write_text("staged by the user\n")
    bracket.git("add", "lib/retired.py/new.py")
    staged = index_entries(bracket.root)["lib/retired.py/new.py"]
    (retired / "new.py").write_text("edited again\n")
    opened = bracket.open()
    [finding] = [finding for finding in opened.findings if finding.code == "save.checkout_not_updated"]
    assert finding.subject == "index_lock_lost"
    assert finding.action is not None
    ran = subprocess.run(
        finding.action, shell=True, cwd=bracket.folder, capture_output=True, text=True, check=False
    )
    assert ran.returncode == 0, ran.stderr
    entries = index_entries(bracket.root)
    assert entries["lib/retired.py/new.py"] == staged
    c = bracket.git("rev-parse", "refs/heads/main")
    changed = changed_entries(bracket.root, h0, c)
    assert changed["lib/retired.py"] is None
    for path, entry in changed.items():
        assert entries.get(path) == entry, path


def test_a_branch_moved_while_a_lost_index_lock_runs_the_plan_gives_branch_moved(
    bracket: World, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """P0: after a kill at step 3 and a deleted ``index.lock``, a linked worktree moves B to X during the first
    path of the replayed plan. B keeps X, the index is as it was, and neither the open nor the retry says B holds
    C or offers a command to stage it."""
    op_id, _ = _killed(bracket, tmp_path, "§12.branch")
    (bracket.root / ".git" / "index.lock").unlink()
    linked, x = _other_worktree_commit(bracket, tmp_path)
    index = (bracket.root / ".git" / "index").read_bytes()
    run, ran = branch_update.run_path, []

    def moving(site: PlanSite, owner: object, entry: PlanPath) -> object:
        if not ran:
            run_git(linked, "update-ref", "refs/heads/main", x)
        ran.append(entry.path)
        return run(site, owner, entry)  # type: ignore[arg-type]

    monkeypatch.setattr(branch_update, "run_path", moving)
    opened = bracket.open()
    assert ran
    assert ("save.checkout_not_updated", "branch_moved") in _codes(opened)
    again = saved(bracket.save(op_id=op_id))
    assert _outcome(again) == ("checkout_not_updated", "branch_moved")
    for findings in (opened.findings, again.findings):
        [finding] = [finding for finding in findings if finding.code == "save.checkout_not_updated"]
        assert finding.action is None
        assert "the branch holds it" not in finding.message
    assert bracket.git("rev-parse", "refs/heads/main") == x
    assert (bracket.root / ".git" / "index").read_bytes() == index
    assert (locks(bracket.root), pending(bracket.root)) == ([], [])
    assert not (bracket.root / ".git" / "refs" / "heads" / "main.lock").exists()


def test_a_tag_only_save_killed_after_its_tag_settles_beside_a_foreign_index_lock(tmp_path: Path) -> None:
    """The M2.8 settlement of a tag-only save reads nothing of the checkout: another tool's ``index.lock`` neither
    blocks the open nor is touched by it."""
    bracket = world(tmp_path)
    (bracket.folder / _SPEC).write_text(_REVISED)
    op_id, h0 = _killed(bracket, tmp_path, "published")
    lock = bracket.root / ".git" / "index.lock"
    lock.write_bytes(b"another tool\n")
    opened = bracket.open()
    assert ("git.branch_skipped", "tag_only") in _codes(opened)
    assert (lock.read_bytes(), locks(bracket.root), pending(bracket.root)) == (
        b"another tool\n",
        ["index.lock"],
        [],
    )
    assert bracket.git("rev-parse", "refs/heads/main") == h0
    again = saved(bracket.save(op_id=op_id))
    assert (again.retried, _outcome(again)) == (True, ("skipped", "tag_only"))
