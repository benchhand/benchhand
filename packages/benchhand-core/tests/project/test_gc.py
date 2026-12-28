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
import time
from pathlib import Path

import pytest
from benchhand_contracts import Finding
from benchhand_core.kernel import attach as attaching
from benchhand_core.kernel.attach import AttachedBuild, attached_build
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
    folder = _large(store, project_id)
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
    same age, are removed."""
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

    assert sorted(found.large) == sorted([orphan, temporary.name])
    assert _held(store, project_id) == sorted([fresh, linked])


def _broken_ref(store: Store, project_id: str) -> None:
    (store.common_dir / "refs" / "tags" / "broken").write_text(f"{'0' * 39}1\n")


def _broken_pin(store: Store, project_id: str) -> None:
    folder = project_store_dir(store, project_id) / "pins"
    folder.mkdir(parents=True, exist_ok=True)
    (folder / f"{new_ulid()}.json").write_bytes(b"{}")


def _linked_large(store: Store, project_id: str) -> None:
    folder = _large(store, project_id)
    elsewhere = folder.parent / "elsewhere"
    folder.rename(elsewhere)
    folder.symlink_to(elsewhere)


@pytest.mark.parametrize(
    "unreadable",
    [_broken_ref, _broken_pin, _linked_large],
    ids=["a ref naming an object the store lacks", "a pin that breaks its contract", "large/ is a link"],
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
    unreadable(store, project_id)

    found = collect(store, project_id)

    assert isinstance(found, Finding) and found.code == "gc.root_unreadable", found
    assert (_large(store, project_id) / orphan).exists()
    assert (project_store_dir(store, project_id) / "pins" / f"{job_id}.json").exists()
    assert [name for name in sorted(store.repo.references) if name != "refs/tags/broken"] == refs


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
