# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""GC ownership (design-v8.7 §9 Ownership, Roots; §14 M5.2; bead bhn-dvcjf.2) [C-07, RI-8]: ``benchhand gc``'s
collection of ``<C>/large/`` and ``<C>/pins/``, the job directory of a live job on a second open, and what no sweep
touches. The ported cases of ``KT/storage/test_collect.py:181,215,435`` are the second link and the young file, the
unreadable root, and the interleaved publisher and collector.

The light tests run on the bracket project of ``project/save_support.py``; the build tree cases build and attach
the lamp with the large-file threshold lowered, as ``kernel/test_attach.py`` does."""

from __future__ import annotations

import hashlib
import json
import os
import threading
import time
from concurrent.futures import ThreadPoolExecutor, wait
from dataclasses import dataclass
from pathlib import Path

import pygit2
import pytest
from benchhand_contracts import Finding
from benchhand_core.kernel import attach as attaching
from benchhand_core.kernel.attach import LARGE_QUARANTINE, AttachedBuild, attached_build, attached_output
from benchhand_core.project import gc as collecting
from benchhand_core.project import pins as pinning
from benchhand_core.project.faults import fault_hook
from benchhand_core.project.gc import LARGE_GRACE_SECONDS, Collected, collect
from benchhand_core.project.job import Job, open_job
from benchhand_core.project.open import Opened, open_project
from benchhand_core.project.pins import pin_large, unpin_large
from benchhand_core.project.recovered import Recovered, list_slots
from benchhand_core.project.retention import prune_drafts
from benchhand_core.project.store import Store, find_store, project_store_dir
from benchhand_core.project.ulid import new_ulid
from benchhand_core.release.pending import pending_ref
from git_support import git, snapshot
from kernel.test_attach import _attached, _build
from release.test_release_compose import approved, built, composed

from project.plan_support import site_at, two_paths
from project.save_support import World, saved, world
from project.test_recovered import _finished

_OLD = 2 * 24 * 3600
_KEPT = b"the bytes a live job will point to\n"
_ORPHAN = b"the bytes nothing names\n"


def _sha(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _store(folder: Path) -> Store:
    store = find_store(folder)
    assert isinstance(store, Store), store
    return store


def _large(store: Store, project_id: str) -> Path:
    return project_store_dir(store, project_id) / "large"


def _put(store: Store, project_id: str, data: bytes, age: float = _OLD) -> str:
    """``data`` as ``<C>/large/<sha256>``, last written ``age`` seconds ago, named by nothing: what an attach killed
    after it installed the file and before its build ref leaves."""
    folder = _large(store, project_id)
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / _sha(data)
    path.write_bytes(data)
    _age(path, age)
    return path.name


def _age(path: Path, age: float) -> None:
    then = time.time() - age
    os.utime(path, (then, then))


def _held(store: Store, project_id: str) -> list[str]:
    """The names under ``<C>/large/``, its quarantine folder left out."""
    folder = _large(store, project_id)
    names = (path.name for path in folder.iterdir()) if folder.exists() else ()
    return sorted(name for name in names if name != LARGE_QUARANTINE)


def _quarantined(store: Store, project_id: str) -> list[str]:
    folder = _large(store, project_id) / LARGE_QUARANTINE
    return sorted(path.name for path in folder.iterdir()) if folder.exists() else []


def _collected(store: Store, project_id: str) -> Collected:
    found = collect(store, project_id)
    assert isinstance(found, Collected), found
    return found


def _pinned_by_a_gone_process(store: Store, project_id: str, job_id: str, large: list[str]) -> None:
    """The pin of ``job_id`` written by a child process that then ends, as a job killed before its unpin leaves it."""
    child = os.fork()
    if child == 0:  # pragma: no cover - the child
        code = 1
        try:
            pin_large(store, project_id, job_id, large)
            code = 0
        finally:
            os._exit(code)
    _, status = os.waitpid(child, 0)
    assert os.waitstatus_to_exitcode(status) == 0


def _linked(project: World, name: str) -> Path:
    folder = project.root.parent / name
    git(project.root, "worktree", "add", "-q", "--detach", str(folder))
    return folder


@pytest.fixture
def project(tmp_path: Path) -> World:
    return world(tmp_path)


def test_a_gc_from_a_linked_worktree_keeps_an_old_large_file_a_live_job_pin_from_another_worktree_names(
    project: World,
) -> None:
    """[C-07] The main worktree's job, run by this process, pins a file under ``<C>/large/`` last written two days
    ago. ``benchhand gc`` from a linked worktree keeps it and removes an old file nothing names; once the job
    unpins, the next gc removes it too."""
    project_id = project.open().project_id
    main = _store(project.folder)
    kept, orphan = _put(main, project_id, _KEPT), _put(main, project_id, _ORPHAN)
    job_id = new_ulid()
    pin_large(main, project_id, job_id, [kept])
    linked = _store(_linked(project, "linked"))

    first = _collected(linked, project_id)
    unpin_large(main, project_id, job_id)
    second = _collected(linked, project_id)

    assert (first.large, first.pins, second.large) == ((orphan,), (), (kept,))
    assert _held(main, project_id) == []


def test_a_pin_whose_owner_is_gone_is_removed_and_keeps_nothing(project: World) -> None:
    """A pin that a job killed before its unpin left names an owner process that no longer runs: gc removes the
    pin and the old file it named."""
    project_id = project.open().project_id
    store = _store(project.folder)
    kept = _put(store, project_id, _KEPT)
    job_id = new_ulid()
    _pinned_by_a_gone_process(store, project_id, job_id, [kept])

    found = _collected(store, project_id)

    assert (found.large, found.pins) == ((kept,), (f"{job_id}.json",))
    assert not list((project_store_dir(store, project_id) / "pins").iterdir())


def test_a_large_file_under_a_day_old_or_with_a_second_link_is_kept(project: World, tmp_path: Path) -> None:
    """Ported from ``KT/storage/test_collect.py:181``: a fresh file under ``<C>/large/`` survives gc, and so does an
    old one with a second link; an old one with one link that nothing names, and an attach's temporary file of the
    same age, are removed: the old file to the quarantine, the temporary file for good."""
    project_id = project.open().project_id
    store = _store(project.folder)
    fresh = _put(store, project_id, b"written an hour ago\n", age=3600)
    linked = _put(store, project_id, b"linked elsewhere too\n")
    os.link(_large(store, project_id) / linked, tmp_path / "second name")
    orphan = _put(store, project_id, _ORPHAN, age=LARGE_GRACE_SECONDS + 60)
    temporary = _large(store, project_id) / f".attach-{new_ulid()}"
    temporary.write_bytes(b"a killed attach's copy\n")
    _age(temporary, _OLD)

    found = _collected(store, project_id)

    assert (found.large, found.purged) == ((orphan,), (temporary.name,))
    assert _held(store, project_id) == sorted([fresh, linked])
    assert _quarantined(store, project_id) == [orphan]


def _broken_ref(project: World, store: Store, project_id: str) -> None:
    (store.common_dir / "refs" / "tags" / "broken").write_text(f"{'0' * 39}1\n")


def _broken_pin(project: World, store: Store, project_id: str) -> None:
    folder = project_store_dir(store, project_id) / "pins"
    folder.mkdir(parents=True, exist_ok=True)
    (folder / f"{new_ulid()}.json").write_bytes(b"{}")


def _linked_large(project: World, store: Store, project_id: str) -> None:
    folder = _large(store, project_id)
    elsewhere = folder.parent / "elsewhere"
    folder.rename(elsewhere)
    folder.symlink_to(elsewhere)


def _looped_symbolic_ref(project: World, store: Store, project_id: str) -> None:
    """Two symbolic refs that name each other: resolving either fails, which is no ref that is simply gone."""
    heads = store.common_dir / "refs" / "heads"
    (heads / "loop-a").write_text("ref: refs/heads/loop-b\n")
    (heads / "loop-b").write_text("ref: refs/heads/loop-a\n")


def _shallow_missing_parent(project: World, store: Store, project_id: str) -> None:
    """A shallow clone whose one boundary is the main branch's tip, and a pending release's ref to a commit whose
    parent, its build, the store lacks, though that commit is no boundary."""
    repo = store.repo
    tip = repo[repo.head.target].peel(pygit2.Commit)
    (store.common_dir / "shallow").write_text(f"{tip.id}\n")
    raw = (
        f"tree {tip.tree_id}\nparent {'1' * 40}\n"
        "author a <a@b> 0 +0000\ncommitter a <a@b> 0 +0000\n\nthe release of a build the clone lacks\n"
    )
    held = repo.odb.write(pygit2.enums.ObjectType.COMMIT, raw.encode())
    repo.references.create(pending_ref(project_id, "9.9.9"), held)


def _unreadable_worktree_head(project: World, store: Store, project_id: str) -> None:
    """A live linked worktree whose ``HEAD`` holds neither a ref nor an object id."""
    _linked(project, "broken-head")
    (store.common_dir / "worktrees" / "broken-head" / "HEAD").write_text("not a head\n")


@pytest.mark.parametrize(
    "unreadable",
    [
        _broken_ref,
        _broken_pin,
        _linked_large,
        _looped_symbolic_ref,
        _shallow_missing_parent,
        _unreadable_worktree_head,
    ],
    ids=[
        "a ref naming an object the store lacks",
        "a pin that breaks its contract",
        "large/ is a link",
        "a symbolic ref that can't be resolved",
        "a shallow clone lacking a parent below no boundary",
        "a linked worktree's HEAD",
    ],
)
def test_an_unreadable_root_stops_gc_and_deletes_nothing(project: World, unreadable: object) -> None:
    """Ported from ``KT/storage/test_collect.py:215``: with a root that can't be read, gc gives
    ``gc.root_unreadable``: the old file nothing names stays, a gone worktree's state stays, and a gone owner's pin
    stays. The same store without that root is collected."""
    project_id = project.open().project_id
    store = _store(project.folder)
    orphan = _put(store, project_id, _ORPHAN)
    job_id = new_ulid()
    _pinned_by_a_gone_process(store, project_id, job_id, [])
    gone = _linked(project, "gone")
    assert isinstance(open_project(gone), Opened)
    git(project.root, "worktree", "remove", "--force", str(gone))
    refs = sorted(store.repo.references)
    assert callable(unreadable)
    unreadable(project, store, project_id)

    found = collect(store, project_id)

    assert isinstance(found, Finding) and found.code == "gc.root_unreadable", found
    assert (_large(store, project_id) / orphan).exists()
    assert (project_store_dir(store, project_id) / "pins" / f"{job_id}.json").exists()
    assert set(refs) <= set(store.repo.references)


def test_with_every_root_readable_gc_clears_a_gone_worktree_and_an_old_unnamed_file(project: World) -> None:
    """The control of the unreadable root: the same store, every root readable, is collected."""
    project_id = project.open().project_id
    store = _store(project.folder)
    orphan = _put(store, project_id, _ORPHAN)
    gone = _linked(project, "gone")
    assert isinstance(open_project(gone), Opened)
    git(project.root, "worktree", "remove", "--force", str(gone))

    found = _collected(store, project_id)

    assert found.large == (orphan,)
    assert [entry.code for entry in found.findings] == ["worktree.gone_cleared"]


def test_a_second_open_leaves_a_live_job_s_directory_alone(project: World) -> None:
    """Open step 4 on a second server's open: the job directory of a build that this process still runs stays,
    with its owner record and its staged source."""
    version = saved(project.save("the bracket")).version
    job = open_job(project.open(), version)
    assert isinstance(job, Job), job
    before = snapshot(job.folder)

    again = open_project(project.folder)

    assert isinstance(again, Opened), again
    assert snapshot(job.folder) == before


def test_recovered_slots_survive_an_open_gc_and_draft_retention(tmp_path: Path) -> None:
    """``.benchhand/recovered/`` is the user's: an open, gc and draft retention leave every slot and record of a
    finished plan as it was."""
    fixture = two_paths(tmp_path)
    _finished(fixture)
    recovered = fixture.folder / ".benchhand" / "recovered"
    before = snapshot(recovered)
    site = site_at(fixture.folder)
    listed = list_slots(site)
    assert isinstance(listed, Recovered) and len(listed.slots.slots) == 2

    opened = open_project(fixture.folder)
    assert isinstance(opened, Opened), opened
    _collected(site.store, opened.project_id)
    prune_drafts(site.store, opened.project_id, opened.worktree_id)

    assert snapshot(recovered) == before
    assert list_slots(site_at(fixture.folder)) == listed


def test_a_pending_release_and_its_build_s_large_files_survive_every_sweep(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """With the large-file threshold lowered and every large file of the approved build two days old: an open, gc
    and draft retention leave the pending release's ref and every file its build points to, gc removes an old
    file nothing names, and the release then composes."""
    monkeypatch.setattr(attaching, "LARGE_BYTES", 4096)
    project, version = built(tmp_path)
    stored = approved(project, version)
    opened = project.open()
    store = _store(project.folder)
    named = _held(store, opened.project_id)
    assert named
    for name in named:
        _age(_large(store, opened.project_id) / name, _OLD)
    orphan = _put(store, opened.project_id, _ORPHAN)
    pending = pending_ref(opened.project_id, version)

    project.open()
    found = _collected(store, opened.project_id)
    prune_drafts(store, opened.project_id, opened.worktree_id)

    assert found.large == (orphan,)
    assert _held(store, opened.project_id) == named
    assert store.repo.references[pending].target == stored.commit
    assert composed(project, version).zip.startswith("exports/")


def test_no_interleaving_of_an_attach_and_gc_loses_a_large_file(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Ported from ``KT/storage/test_collect.py:435``. The build's large outputs are already under ``<C>/large/``,
    old and named by nothing: gc before the attach removes them, as any old unnamed file. Put back, old again,
    the attach keeps them and its build tree points to them, so gc after it, and gc after they age once more,
    remove nothing, and the attached build stays whole."""
    monkeypatch.setattr(attaching, "LARGE_BYTES", 4096)
    project = world(tmp_path, lamp=True)
    version = saved(project.save("the lamp")).version
    done = _build(project, version)
    opened = project.open()
    store = _store(project.folder)
    receipt = json.loads((done.job.folder / "receipt.json").read_bytes())
    large = sorted(
        (row["sha256"], (done.job.folder / row["role"]).read_bytes())
        for row in receipt["outputs"]
        if row["size"] >= 4096
    )
    names = sorted({name for name, _ in large})
    assert names

    for _, data in large:
        _put(store, opened.project_id, data)
    before = _collected(store, opened.project_id)
    for _, data in large:
        _put(store, opened.project_id, data)
    _attached(project, done)
    after = _collected(store, opened.project_id)
    for name in _held(store, opened.project_id):
        _age(_large(store, opened.project_id) / name, _OLD)
    aged = _collected(store, opened.project_id)

    assert sorted(before.large) == names
    assert (after.large, aged.large) == ((), ())
    assert isinstance(attached_build(store, opened.project_id, done.job.version_commit), AttachedBuild)
    assert _held(store, opened.project_id) == names


@dataclass(frozen=True)
class _Lamp:
    """The lamp, built and attached with the large-file threshold lowered, each large file of its build two days
    old, and its build ref deleted, so nothing but what a test adds holds ``build``, the build commit; ``named``
    are the build's files under ``<C>/large/`` and ``orphan`` an old file nothing ever named."""

    project: World
    store: Store
    project_id: str
    build: pygit2.Oid
    named: list[str]
    orphan: str
    ref: str
    version_commit: pygit2.Oid


def _lamp(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> _Lamp:
    monkeypatch.setattr(attaching, "LARGE_BYTES", 4096)
    project = world(tmp_path, lamp=True)
    version = saved(project.save("the lamp")).version
    done = _build(project, version)
    attached = _attached(project, done)
    project_id = project.open().project_id
    store = _store(project.folder)
    named = _held(store, project_id)
    assert named
    for name in named:
        _age(_large(store, project_id) / name, _OLD)
    git(project.root, "update-ref", "-d", attached.ref)
    orphan = _put(store, project_id, _ORPHAN)
    return _Lamp(
        project, store, project_id, attached.commit, named, orphan, attached.ref, done.job.version_commit
    )


def test_with_its_build_ref_gone_and_nothing_else_holding_it_a_build_s_large_files_go(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The control of the roots below: once the build ref is deleted and nothing else reaches the build, gc
    removes its old large files with the orphan."""
    lamp = _lamp(tmp_path, monkeypatch)

    found = _collected(lamp.store, lamp.project_id)

    assert sorted(found.large) == sorted([*lamp.named, lamp.orphan])


def _detached_head(lamp: _Lamp, linked: Path) -> None:
    git(linked, "update-ref", "--no-deref", "HEAD", str(lamp.build))


def _worktree_ref(lamp: _Lamp, linked: Path) -> None:
    git(linked, "update-ref", "refs/worktree/keep", str(lamp.build))


@pytest.mark.parametrize(
    "hold", [_detached_head, _worktree_ref], ids=["its detached HEAD", "a ref of its own"]
)
def test_a_build_another_worktree_holds_keeps_its_large_files(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, hold: object
) -> None:
    """[C-07] A linked worktree alone holds the build, by its detached ``HEAD`` or by a ref only it sees
    (``refs/worktree/``): gc from the main worktree keeps every large file of the build and removes the orphan."""
    lamp = _lamp(tmp_path, monkeypatch)
    linked = _linked(lamp.project, "holder")
    assert callable(hold)
    hold(lamp, linked)

    found = _collected(lamp.store, lamp.project_id)

    assert found.large == (lamp.orphan,)
    assert _held(lamp.store, lamp.project_id) == lamp.named


def test_a_build_deep_in_a_branch_s_history_keeps_its_large_files(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Two commits that are no build trees sit on the build, and only a branch at the top holds it: gc follows
    the whole history, keeps every large file of the build and removes the orphan."""
    lamp = _lamp(tmp_path, monkeypatch)
    repo = lamp.store.repo
    empty = repo.TreeBuilder().write()
    who = pygit2.Signature("a", "a@b", 0, 0)
    tip = lamp.build
    for message in ("one on the build", "two on the build"):
        tip = repo.create_commit(None, who, who, message, empty, [tip])
    repo.references.create("refs/heads/keep", tip)

    found = _collected(lamp.store, lamp.project_id)

    assert found.large == (lamp.orphan,)
    assert _held(lamp.store, lamp.project_id) == lamp.named


def test_a_pin_written_while_gc_runs_finds_the_file_gc_quarantined_and_the_next_gc_puts_it_back(
    project: World, monkeypatch: pytest.MonkeyPatch
) -> None:
    """GC has read the pins and decided to move an old file nothing names when a job in another worktree pins it.
    The pin waits for gc's lock, then finds the file in the quarantine and is written, so no live pin names a file
    that isn't there; the next gc, which reads that pin as a root, puts the file back."""
    project_id = project.open().project_id
    main = _store(project.folder)
    orphan = _put(main, project_id, _ORPHAN)
    linked = _store(_linked(project, "publisher"))
    scanned, resume = threading.Event(), threading.Event()
    read_pins = collecting.read_pins

    def paused(store: Store, project_id: str) -> pinning.Pins:
        pins = read_pins(store, project_id)
        scanned.set()
        assert resume.wait(30)
        return pins

    monkeypatch.setattr(collecting, "read_pins", paused)
    job_id = new_ulid()
    pin = project_store_dir(main, project_id) / "pins" / f"{job_id}.json"
    with ThreadPoolExecutor(2) as pool:
        collector = pool.submit(collect, main, project_id)
        assert scanned.wait(30)
        publisher = pool.submit(pin_large, linked, project_id, job_id, [orphan])
        wait([publisher], timeout=0.5)
        resume.set()
        found = collector.result(30)
        publisher.result(30)
    monkeypatch.setattr(collecting, "read_pins", read_pins)

    assert isinstance(found, Collected) and found.large == (orphan,), found
    assert pin.exists() and _quarantined(main, project_id) == [orphan]
    again = _collected(main, project_id)
    assert (again.restored, _held(main, project_id), _quarantined(main, project_id)) == (
        (orphan,),
        [orphan],
        [],
    )


def test_a_ref_git_makes_while_gc_runs_keeps_its_build_readable_and_the_next_gc_puts_its_files_back(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """GR r1 P1 #2: the project lock binds benchhand, not Git. GC has read every root and chosen the lamp's old
    large files, which nothing names, when Git restores the build's ref. The files go to the quarantine, not away:
    the build reads each of them back whole, and the next gc, a day later, puts them back and deletes the orphan."""
    lamp = _lamp(tmp_path, monkeypatch)

    def restore_ref(point: str) -> None:
        if point == "gc.selected":
            git(lamp.project.root, "update-ref", lamp.ref, str(lamp.build))

    now = time.time()
    with fault_hook(restore_ref):
        found = collect(lamp.store, lamp.project_id, now=now)

    assert isinstance(found, Collected), found
    assert sorted(found.large) == sorted([*lamp.named, lamp.orphan])
    build = attached_build(lamp.store, lamp.project_id, lamp.version_commit)
    assert isinstance(build, AttachedBuild), build
    large = [row for row in build.receipt["outputs"] if row["sha256"] in lamp.named]
    assert large
    for row in large:
        data = attached_output(lamp.store, lamp.project_id, build, row["role"], row["size"])
        assert isinstance(data, bytes) and _sha(data) == row["sha256"], data

    later = _collected_at(lamp.store, lamp.project_id, now + LARGE_GRACE_SECONDS + 60)

    assert (sorted(later.restored), later.purged, later.large) == (
        sorted(set(lamp.named)),
        (lamp.orphan,),
        (),
    )
    assert (_held(lamp.store, lamp.project_id), _quarantined(lamp.store, lamp.project_id)) == (
        sorted(set(lamp.named)),
        [],
    )


def test_a_quarantined_file_no_root_names_is_deleted_only_a_day_after_it_went_there(project: World) -> None:
    """A file gc moved to the quarantine stays there under a day after the move, whatever its own age, and the
    gc after that deletes it."""
    project_id = project.open().project_id
    store = _store(project.folder)
    orphan = _put(store, project_id, _ORPHAN)
    now = time.time()

    moved = _collected_at(store, project_id, now)
    kept = _collected_at(store, project_id, now + LARGE_GRACE_SECONDS - 60)
    gone = _collected_at(store, project_id, now + LARGE_GRACE_SECONDS + 60)

    assert (moved.large, kept.purged, gone.purged) == ((orphan,), (), (orphan,))
    assert (_held(store, project_id), _quarantined(store, project_id)) == ([], [])


def _collected_at(store: Store, project_id: str, now: float) -> Collected:
    found = collect(store, project_id, now=now)
    assert isinstance(found, Collected), found
    return found
