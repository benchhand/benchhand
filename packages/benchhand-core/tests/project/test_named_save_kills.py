# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The named save killed at its boundaries, and raced by git commands held in their hooks (design-v8.7 §§5 Named
save, Recovering a pending save; §14 M2.8, WB10 to WB12, WB22 and WB25) [FI-6, FI-7, FI-9, C-40].

A kill stops a forked save with ``SIGKILL`` at a named pause point, and a fresh open settles what it left. A git
command is held in its own hook (``post-index-change`` or ``reference-transaction``) while the save runs, so no
test depends on timing. Every row checks after the reopen that no benchhand token is left in ``HEAD.lock``."""

from __future__ import annotations

import errno
import json
import os
import signal
import tomllib
from collections.abc import Callable
from pathlib import Path

import pygit2
import pytest
from benchhand_contracts import Finding
from benchhand_core.project import pending_save, refs
from benchhand_core.project.drafts import Drafted, take_draft
from benchhand_core.project.faults import fault_hook
from benchhand_core.project.named_save import Saved, SaveStopped
from benchhand_core.project.onepath import OnePathWrite, sha256_of, write_one_path
from benchhand_core.project.open import Opened, Refused, open_project
from benchhand_core.project.pending_save import settle_pending
from benchhand_core.project.plan_records import PlanSite
from benchhand_core.project.recovered import Recovered, clear_slots
from benchhand_core.project.store import Store, find_store
from benchhand_core.project.ulid import new_ulid
from benchhand_core.storage.lock import hold_store_lock
from git_support import plain_git, snapshot

from .plan_support import A, two_paths
from .plan_support import killed_at as killed_plan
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
    two_projects,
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


@pytest.mark.parametrize("point", ["step9.result", "step9.head", "step9.record_deleted"])
def test_a_kill_in_step_9_is_finished_on_open_with_the_recorded_skip(
    bracket: World, tmp_path: Path, point: str
) -> None:
    """WB22, tag only: the result holds the skip, the index and every file are untouched by the settlement, and
    the record and HEAD.lock are gone. After step 9 (c) only the stray token is left to unlink."""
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
    assert [finding.code for finding in drafted.findings] == ["save.settled", "git.branch_skipped"]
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


# --- review fixes of #1033 ---------------------------------------------------------------------------------------


def _is_tag(path: str) -> bool:
    return path.endswith("/refs/tags/v0.1.0")


def _is_result(path: str) -> bool:
    return "/results/" in path


def _is_head(path: str) -> bool:
    return path.endswith("/head") and "/refs/benchhand/" in path


@pytest.mark.parametrize("failing", [_is_tag, _is_result, _is_head], ids=["tag", "result", "head"])
def test_a_ref_whose_sync_failed_is_synced_again_before_the_settlement_counts_it(
    bracket: World, monkeypatch: pytest.MonkeyPatch, failing: Callable[[str], bool]
) -> None:
    """Design §3, B2: while the sync keeps failing, no open settles the save or deletes its record; once it
    succeeds, the failed barrier runs before the record's delete, and a retry returns the same tag."""
    events: list[tuple[str, str]] = []
    fault = {"on": True}
    synced, synced_found, deleted = refs.sync_file, refs._sync_ref_file, pending_save.delete_ref

    def sync_file(path: Path) -> None:
        events.append(("sync", path.as_posix()))
        if fault["on"] and failing(path.as_posix()):
            raise OSError(errno.EIO, "Input/output error")
        synced(path)

    def sync_found(fd: int, path: Path) -> None:  # sync_ref's B2 again on a ref it finds in place
        events.append(("sync", path.as_posix()))
        if fault["on"] and failing(path.as_posix()):
            raise OSError(errno.EIO, "Input/output error")
        synced_found(fd, path)

    def delete_ref(store: object, name: str, old: pygit2.Oid) -> None:
        events.append(("delete", name))
        deleted(store, name, old)  # type: ignore[arg-type]

    monkeypatch.setattr(refs, "sync_file", sync_file)
    monkeypatch.setattr(refs, "_sync_ref_file", sync_found)
    monkeypatch.setattr(pending_save, "delete_ref", delete_ref)
    op_id = new_ulid()
    kept = stopped(bracket.save(op_id=op_id))
    assert (kept.finding.code, kept.published) == ("store.sync_failed", True)
    tag = bracket.git("rev-parse", "refs/tags/v0.1.0")
    refused = open_project(bracket.folder)
    assert isinstance(refused, Refused) and refused.finding.code == "store.sync_failed"
    assert (len(pending(bracket.root)), locks(bracket.root), tags(bracket.root)) == (
        1,
        ["HEAD.lock"],
        ["v0.1.0"],
    )
    fault["on"] = False
    events.clear()
    reopened = bracket.open()
    assert [finding.code for finding in reopened.findings] == ["save.settled", "git.branch_skipped"]
    barrier = next(index for index, (kind, path) in enumerate(events) if kind == "sync" and failing(path))
    removed = next(
        index
        for index, (kind, name) in enumerate(events)
        if kind == "delete" and name.endswith("/pending-save")
    )
    assert barrier < removed
    assert (pending(bracket.root), locks(bracket.root)) == ([], [])
    again = saved(bracket.save(op_id=op_id))
    assert (again.retried, str(again.tag_object), tags(bracket.root)) == (True, tag, ["v0.1.0"])


def _killed_config_write(scratch: Path, folder: Path) -> None:
    """A one-path write of ``benchhand.toml`` killed once it displaced the file, as an edit tool leaves it."""
    original = (folder / "benchhand.toml").read_bytes()
    project_id = tomllib.loads(original.decode())["project"]["id"]
    store = find_store(folder)
    assert isinstance(store, Store)

    def write() -> Saved | SaveStopped:
        with hold_store_lock(store.common_dir, project_id):
            write_one_path(
                folder, OnePathWrite("benchhand.toml", sha256_of(original), original + b"\n# edited\n")
            )
        raise AssertionError("the write was to be killed")

    def kill(point: str) -> None:
        if point == "displaced":
            os.kill(os.getpid(), signal.SIGKILL)

    pid = os.fork()
    if pid == 0:
        try:
            with fault_hook(kill):
                write()
        finally:
            os._exit(1)
    _, status = os.waitpid(pid, 0)
    assert os.WIFSIGNALED(status), status
    del scratch


def test_a_pending_save_of_a_newer_format_refuses_the_open_with_the_config_displaced_and_changes_nothing(
    bracket: World, tmp_path: Path
) -> None:
    """C-40 with ``benchhand.toml`` missing: the open finds the project by its location ref, and refuses before the
    one-path recovery replays anything."""
    killed_at(tmp_path, lambda: bracket.save(), "step6.recorded")
    [ref] = pending(bracket.root)
    repo = pygit2.Repository(str(bracket.root))
    blob = repo.create_blob(json.dumps({"format": "benchhand.pending-save/2"}).encode())
    builder = repo.TreeBuilder()
    builder.insert("save.json", blob, pygit2.enums.FileMode.BLOB)
    signature = pygit2.Signature("test", "test@example.invalid")
    newer = repo.create_commit(None, signature, signature, "newer\n", builder.write(), [])
    bracket.git("update-ref", ref, str(newer))
    _killed_config_write(tmp_path, bracket.folder)
    assert not (bracket.folder / "benchhand.toml").exists()
    before = snapshot(bracket.root)
    refused = open_project(bracket.folder)
    assert isinstance(refused, Refused)
    assert refused.finding.code == "store.format_unknown"
    assert snapshot(bracket.root) == before


def test_a_draft_is_refused_while_a_write_plan_is_interrupted(tmp_path: Path) -> None:
    fixture = two_paths(tmp_path)
    killed_plan(fixture, f"installed({A})")
    opened = open_project(fixture.folder)
    assert isinstance(opened, Opened)
    before = snapshot(fixture.folder)
    refused = take_draft(opened)
    assert isinstance(refused, Finding) and (refused.code, refused.severity.value) == (
        "write.interrupted",
        "error",
    )
    assert snapshot(fixture.folder) == before


def test_a_recovered_clear_settles_a_killed_save_first(bracket: World, tmp_path: Path) -> None:
    earlier = bracket.open()
    killed_at(tmp_path, lambda: bracket.save(), "step9.head")
    cleared = clear_slots(bracket.site(earlier), None)
    assert isinstance(cleared, Recovered)
    assert (pending(bracket.root), locks(bracket.root), len(_results(bracket.root))) == ([], [], 1)


def test_a_pending_save_of_another_project_folder_is_left_alone(bracket: World, tmp_path: Path) -> None:
    """Design §1: a record is settled only in the folder it names; any other site's settlement changes nothing."""
    opened = bracket.open()
    killed_at(tmp_path, lambda: bracket.save(), "step6.recorded")
    site = bracket.site(opened)
    elsewhere = PlanSite(site.store, site.state, site.folder, "elsewhere")
    before = snapshot(bracket.root)
    refused = settle_pending(elsewhere)
    assert isinstance(refused, Finding) and refused.code == "project.moved"
    assert snapshot(bracket.root) == before


# --- review fixes of #1049, round 2 ------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("prefix", "version", "tag"),
    [("v", "0.2.0", "v0.2.0"), ("v1", None, "v10.1.0")],
    ids=["same", "overlapping"],
)
def test_two_projects_racing_for_one_tag_line_publish_only_the_first(
    tmp_path: Path, prefix: str, version: str | None, tag: str
) -> None:
    """Design §4: tags are one namespace. B, in a linked worktree, passes its prefix check and waits at step 6
    while A publishes ``v0.1.0``; under the tag publication lock B finds A's tag under a prefix its own tag shares,
    and publishes nothing."""
    a, b = two_projects(tmp_path, prefix)
    child = Child(tmp_path, lambda: b.save(version=version), ["step6.recorded"])
    child.wait_for("step6.recorded")
    assert saved(a.save()).tag == "v0.1.0"
    child.release("step6.recorded")
    outcome = child.finish()
    assert outcome["codes"][0] == "git.tag_prefix_conflict"  # type: ignore[index]
    assert tag not in tags(a.root)
    assert tags(a.root) == ["v0.1.0"]
    linked = a.root / ".git" / "worktrees" / "linked"
    assert (pending(a.root), locks(a.root)) == ([], [])
    assert [name for name in ("HEAD.lock", "index.lock") if (linked / name).exists()] == []


def _wt_folder(path: Path) -> bool:
    """A ``<W>`` folder of refs: ``refs/benchhand/<P>/wt/<wtid>``."""
    return path.parent.name == "wt" and "/refs/benchhand/" in path.as_posix()


def test_a_record_delete_whose_barrier_failed_is_synced_again_before_its_token_is_dropped(
    bracket: World, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Step 9 (c): the record's delete is visible and its B2 fails. No open drops the stray token while the barrier
    keeps failing; once it succeeds, the open runs it and only then unlinks HEAD.lock."""
    fault = {"on": True}
    synced = refs.sync_folder
    events: list[str] = []

    def sync_folder(path: Path) -> None:
        gone = _wt_folder(path) and not (path / "pending-save").exists()
        if gone:
            events.append("barrier")
        if fault["on"] and gone:
            raise OSError(errno.EIO, "Input/output error")
        synced(path)

    monkeypatch.setattr(refs, "sync_folder", sync_folder)
    kept = stopped(bracket.save())
    assert (kept.finding.code, kept.published) == ("store.sync_failed", True)
    assert (pending(bracket.root), locks(bracket.root), tags(bracket.root)) == ([], ["HEAD.lock"], ["v0.1.0"])
    refused = open_project(bracket.folder)
    assert isinstance(refused, Refused) and refused.finding.code == "store.sync_failed"
    assert locks(bracket.root) == ["HEAD.lock"]
    fault["on"] = False
    events.clear()
    bracket.open()
    assert (events, locks(bracket.root)) == (["barrier"], [])
