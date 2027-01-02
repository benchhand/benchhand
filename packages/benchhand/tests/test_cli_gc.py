# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""``benchhand gc`` through the chain (design-v8.7 §9 Ownership; M3.10, M5.2; bead bhn-4u4ii): the sweep names what it
removed, a live job's folder and pin survive it, a root it can't read stops it with nothing deleted, and a lock
another step holds is respected."""

from __future__ import annotations

import errno
import fcntl
import hashlib
import json
import os
import subprocess
import time
from pathlib import Path

import pytest
from benchhand.cli import main
from benchhand_core.jobs.identity import process_identity
from benchhand_core.jobs.paths import JOB_DIRS, OWNER_FILE
from benchhand_core.kernel import part_cache
from benchhand_core.kernel.attach import LARGE_QUARANTINE
from benchhand_core.project import gc as collecting
from benchhand_core.project.faults import fault_hook
from benchhand_core.project.open import Opened, open_project
from benchhand_core.project.pins import pin_large
from benchhand_core.project.store import Store, find_store, project_store_dir
from benchhand_core.project.ulid import new_ulid
from benchhand_core.storage import lock as lock_module
from benchhand_core.storage.lock import hold_store_lock, store_lock_path

_OLD = 2 * 24 * 3600
_ORPHAN = b"the bytes nothing names\n"
_ANOTHER = b"more bytes nothing names\n"
_FRESH = b"written an hour ago\n"
_PINNED = b"the bytes a live job will point to\n"


class Project:
    """A committed project folder, with its store and the id of its project."""

    def __init__(self, folder: Path, opened: Opened, store: Store) -> None:
        self.folder = folder
        self.project_id = opened.project_id
        self.store = store

    def large(self, data: bytes, age: float = _OLD) -> str:
        """``data`` as ``<C>/large/<sha256>``, last written ``age`` seconds ago, named by nothing."""
        folder = project_store_dir(self.store, self.project_id) / "large"
        folder.mkdir(parents=True, exist_ok=True)
        path = folder / hashlib.sha256(data).hexdigest()
        path.write_bytes(data)
        then = time.time() - age
        os.utime(path, (then, then))
        return path.name

    def held(self) -> list[str]:
        """The names under ``<C>/large/``, its quarantine folder left out."""
        folder = project_store_dir(self.store, self.project_id) / "large"
        names = (path.name for path in folder.iterdir()) if folder.exists() else ()
        return sorted(name for name in names if name != LARGE_QUARANTINE)

    def quarantined(self) -> list[str]:
        folder = project_store_dir(self.store, self.project_id) / "large" / LARGE_QUARANTINE
        return sorted(path.name for path in folder.iterdir()) if folder.exists() else []

    def stale_pin(self) -> Path:
        """A pin written by a child process that then ends, as a job killed before its unpin leaves it."""
        job_id = new_ulid()
        child = os.fork()
        if child == 0:  # pragma: no cover - the child
            code = 1
            try:
                pin_large(self.store, self.project_id, job_id, [])
                code = 0
            finally:
                os._exit(code)
        _, status = os.waitpid(child, 0)
        assert os.waitstatus_to_exitcode(status) == 0
        return project_store_dir(self.store, self.project_id) / "pins" / f"{job_id}.json"

    def left_cache_folder(self) -> Path:
        """A part-cache temporary folder that a killed store left, held by no process."""
        folder = (
            project_store_dir(self.store, self.project_id) / part_cache.CACHE_DIR / f".store-{new_ulid()}"
        )
        folder.mkdir(parents=True)
        return folder


def _git(folder: Path, *args: str) -> None:
    command = [
        "git",
        "-c",
        "user.name=Test",
        "-c",
        "user.email=test@example.invalid",
        "-C",
        str(folder),
        *args,
    ]
    subprocess.run(command, check=True, capture_output=True)


@pytest.fixture
def project(tmp_path: Path) -> Project:
    folder = tmp_path / "project"
    folder.mkdir()
    opened = open_project(folder, init=True)
    assert isinstance(opened, Opened)
    _git(folder, "add", "-A")
    _git(folder, "commit", "-q", "-m", "the project")
    store = find_store(opened.folder)
    assert isinstance(store, Store)
    return Project(opened.folder, opened, store)


def _run(args: list[str], capsys: pytest.CaptureFixture[str]) -> tuple[int, str]:
    code = 0
    try:
        main(args)
    except SystemExit as leave:
        code = leave.code if isinstance(leave.code, int) else 1
    return code, capsys.readouterr().out


def _gc(project: Project, capsys: pytest.CaptureFixture[str]) -> tuple[int, dict[str, object]]:
    code, out = _run(["gc", "--project", str(project.folder), "--json"], capsys)
    return code, json.loads(out)


def _codes(envelope: dict[str, object]) -> list[str]:
    findings = envelope.get("findings", [])
    assert isinstance(findings, list)
    return [finding["code"] for finding in findings]


def _counts(**counts: int) -> dict[str, int]:
    """The payload of a sweep: each area's count, 0 unless ``counts`` gives it."""
    areas = (
        "worktrees_cleared",
        "large_quarantined",
        "large_deleted",
        "large_restored",
        "pins_removed",
        "cache_evicted",
        "cache_swept",
        "cache_failed",
        "results_evicted",
        "results_swept",
        "results_failed",
    )
    return {area: counts.get(area, 0) for area in areas}


def _gone_worktree(project: Project) -> None:
    """A linked worktree that opened its own benchhand state and was then removed with git."""
    linked = project.folder.parent / "linked"
    _git(project.folder, "worktree", "add", "-q", "--detach", str(linked))
    assert isinstance(open_project(linked), Opened)
    _git(project.folder, "worktree", "remove", "--force", str(linked))


def test_gc_counts_what_it_removed_in_each_area_and_keeps_a_young_file(
    project: Project, capsys: pytest.CaptureFixture[str]
) -> None:
    orphans = {project.large(_ORPHAN), project.large(_ANOTHER)}
    fresh = project.large(_FRESH, age=3600)
    _gone_worktree(project)

    code, envelope = _gc(project, capsys)

    assert (code, envelope["status"]) == (0, "ok")
    assert envelope["payload"] == _counts(worktrees_cleared=1, large_quarantined=2)
    assert _codes(envelope) == ["worktree.gone_cleared"]
    assert project.held() == [fresh]
    assert project.quarantined() == sorted(orphans)


def test_gc_in_words_names_the_count(project: Project, capsys: pytest.CaptureFixture[str]) -> None:
    project.large(_ORPHAN)

    code, out = _run(["gc", "--project", str(project.folder)], capsys)

    assert code == 0
    assert "moved 1 large files to the quarantine, deleted 0, and removed 0 stale pins" in out
    assert "evicted 0 part-cache entries" in out
    assert "evicted 0 result-cache entries" in out


def test_gc_keeps_a_live_job_s_folder_and_the_file_its_pin_names(
    project: Project, capsys: pytest.CaptureFixture[str]
) -> None:
    pinned, orphan = project.large(_PINNED), project.large(_ORPHAN)
    job_id = new_ulid()
    pin_large(project.store, project.project_id, job_id, [pinned])
    job = project.folder / JOB_DIRS / f"job-{job_id}"
    job.mkdir(parents=True)
    pid = os.getpid()
    owner = {
        "format": "benchhand.job-owner/1",
        "pid": pid,
        "start_time": process_identity(pid) or "unknown",
        "host": os.uname().nodename,
    }
    (job / OWNER_FILE).write_text(json.dumps(owner) + "\n")
    (job / "staged.txt").write_text("a build in progress\n")

    code, envelope = _gc(project, capsys)

    assert (code, envelope["status"]) == (0, "ok")
    assert project.held() == [pinned]
    assert orphan not in project.held()
    assert sorted(path.name for path in job.iterdir()) == [OWNER_FILE, "staged.txt"]


def test_gc_with_an_unreadable_root_refuses_with_its_code_and_deletes_nothing(
    project: Project, capsys: pytest.CaptureFixture[str]
) -> None:
    orphan = project.large(_ORPHAN)
    (project.store.common_dir / "refs" / "tags" / "broken").write_text(f"{'0' * 39}1\n")
    _gone_worktree(project)
    refs_before = sorted(path for path in (project.store.common_dir / "refs").rglob("*") if path.is_file())

    code, envelope = _gc(project, capsys)

    assert (code, envelope["status"]) == (1, "error")
    assert _codes(envelope) == ["gc.root_unreadable"]
    assert "payload" not in envelope
    assert project.held() == [orphan]
    assert sorted(path for path in (project.store.common_dir / "refs").rglob("*") if path.is_file()) == (
        refs_before
    )


def test_gc_while_another_step_holds_the_project_lock_is_busy_and_deletes_nothing(
    project: Project, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    orphan = project.large(_ORPHAN)
    monkeypatch.setattr(lock_module, "LOCK_WAIT_SECONDS", 0.05)

    with hold_store_lock(project.store.common_dir, project.project_id):
        code, envelope = _gc(project, capsys)

    assert (code, envelope["status"]) == (1, "error")
    assert _codes(envelope) == ["storage.busy"]
    assert project.held() == [orphan]

    code, after = _gc(project, capsys)  # the control: once the lock is free the same sweep runs

    assert (code, after["status"]) == (0, "ok")
    assert project.held() == []


def test_gc_of_a_folder_that_is_no_project_refuses_and_touches_nothing(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    folder = tmp_path / "plain"
    folder.mkdir()

    code, out = _run(["gc", "--project", str(folder), "--json"], capsys)

    assert code == 1 and json.loads(out)["status"] == "error"
    assert list(folder.iterdir()) == []


def test_gc_holds_the_project_lock_from_its_first_read_to_its_last_removal_and_counts_every_area(
    project: Project, capsys: pytest.CaptureFixture[str]
) -> None:
    """GR r1 P1 #1: with an old orphan, a gone worktree, a stale pin and a folder a killed store left, a competing
    writer tries the project lock after every deletion but the part cache's, where gc once released it, and can't
    take it. The one reply accounts for every area."""
    orphan = project.large(_ORPHAN)
    _gone_worktree(project)
    pin = project.stale_pin()
    left = project.left_cache_folder()
    tried: list[bool] = []

    def compete(point: str) -> None:
        if point != "gc.evicting":
            return
        fd = os.open(store_lock_path(project.store.common_dir, project.project_id), os.O_RDWR | os.O_CLOEXEC)
        try:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            tried.append(False)
        else:
            tried.append(True)
        finally:
            os.close(fd)

    with fault_hook(compete):
        code, envelope = _gc(project, capsys)

    assert tried == [False]
    assert (code, envelope["status"]) == (0, "ok")
    assert envelope["payload"] == _counts(
        worktrees_cleared=1, large_quarantined=1, pins_removed=1, cache_swept=1
    )
    assert _codes(envelope) == ["worktree.gone_cleared"]
    assert (project.quarantined(), pin.exists(), left.exists()) == ([orphan], False, False)


def _eio() -> OSError:
    return OSError(errno.EIO, "Input/output error")


def _fail_the_second_move(monkeypatch: pytest.MonkeyPatch, second: str) -> None:
    rename = os.rename

    def failing(src: str, dst: str, **fds: int) -> None:
        if src == second and "dst_dir_fd" in fds:
            raise _eio()
        rename(src, dst, **fds)

    monkeypatch.setattr(os, "rename", failing)


def _fail_the_sync_after_the_moves(monkeypatch: pytest.MonkeyPatch, _: str) -> None:
    def failing(_fd: int) -> None:
        raise _eio()

    monkeypatch.setattr(collecting, "sync_fd", failing)


def _fail_the_stale_pin(monkeypatch: pytest.MonkeyPatch, _: str) -> None:
    unlink = os.unlink

    def failing(path: str, **fds: int) -> None:
        if str(path).endswith(".json"):
            raise OSError(errno.EACCES, "Permission denied")
        unlink(path, **fds)

    monkeypatch.setattr(os, "unlink", failing)


def _fail_the_cache_sync(monkeypatch: pytest.MonkeyPatch, _: str) -> None:
    def failing(_fd: int) -> None:
        raise _eio()

    monkeypatch.setattr(part_cache, "sync_fd", failing)


_FAILURES = {
    # a case: the failure, the areas done before it, and whether the second orphan is still under large/
    "eio on the second move": (_fail_the_second_move, {"large_quarantined": 1}, True),
    "eio on the sync after the moves": (_fail_the_sync_after_the_moves, {"large_quarantined": 2}, False),
    "eacces on a stale pin": (_fail_the_stale_pin, {"large_quarantined": 2}, False),
    "eio on the part cache's sync": (
        _fail_the_cache_sync,
        {"large_quarantined": 2, "pins_removed": 1, "cache_swept": 1},
        False,
    ),
}


@pytest.mark.parametrize("case", list(_FAILURES))
def test_a_failure_after_gc_began_to_delete_is_a_nonzero_partial_result_that_counts_what_was_done(
    project: Project, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch, case: str
) -> None:
    """GR r1 P1 #3: only a file already gone counts as gone. An EIO or EACCES once gc has begun to delete stops it
    with ``store.write_failed``, a nonzero exit and ``done`` counting what it did; the rest stays where it was,
    and the next gc finishes, but for a file whose move failed after gc stamped it, which it keeps a day."""
    first, second = sorted([project.large(_ORPHAN), project.large(_ANOTHER)])
    pin = project.stale_pin()
    project.left_cache_folder()
    fail, done, second_left = _FAILURES[case]

    with monkeypatch.context() as patched:
        fail(patched, second)
        code, envelope = _gc(project, capsys)

    assert (code, envelope["status"]) == (1, "error")
    assert envelope["payload"] == {"publication": "not_published", "done": _counts(**done)}
    assert _codes(envelope) == ["store.write_failed"]
    assert first not in project.held()
    assert (second in project.held()) is second_left
    assert pin.exists() is ("pins_removed" not in done)

    code, again = _gc(project, capsys)

    assert (code, again["status"]) == (0, "ok")
    moved = [first] if second_left else [first, second]  # a file whose move failed keeps its new stamp a day
    assert (project.held(), project.quarantined(), pin.exists()) == (
        sorted({first, second} - set(moved)),
        moved,
        False,
    )
