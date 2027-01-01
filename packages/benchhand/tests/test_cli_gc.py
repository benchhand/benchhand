# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""``benchhand gc`` through the chain (design-v8.7 §9 Ownership; M3.10, M5.2; bead bhn-4u4ii): the sweep names what it
removed, a live job's folder and pin survive it, a root it can't read stops it with nothing deleted, and a lock
another step holds is respected."""

from __future__ import annotations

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
from benchhand_core.project.open import Opened, open_project
from benchhand_core.project.pins import pin_large
from benchhand_core.project.store import Store, find_store, project_store_dir
from benchhand_core.project.ulid import new_ulid
from benchhand_core.storage import lock as lock_module
from benchhand_core.storage.lock import hold_store_lock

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
        folder = project_store_dir(self.store, self.project_id) / "large"
        return sorted(path.name for path in folder.iterdir()) if folder.exists() else []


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
    assert envelope["payload"] == {
        "worktrees_cleared": 1,
        "large_removed": 2,
        "pins_removed": 0,
        "cache_evicted": 0,
        "cache_swept": 0,
        "cache_failed": 0,
    }
    assert _codes(envelope) == ["worktree.gone_cleared"]
    assert project.held() == [fresh]
    assert not orphans & set(project.held())


def test_gc_in_words_names_the_count(project: Project, capsys: pytest.CaptureFixture[str]) -> None:
    project.large(_ORPHAN)

    code, out = _run(["gc", "--project", str(project.folder)], capsys)

    assert code == 0
    assert "removed 1 large files and 0 stale pins" in out
    assert "evicted 0 part-cache entries" in out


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
