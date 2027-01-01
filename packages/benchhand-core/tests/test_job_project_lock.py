# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""What serialises the jobs journal, and what the project lock covers (design-v8.7 §13 `jobs/`, §19 INV-11; M3.7,
bead bhn-ni4ib.8).

SQLite's own write lock serialises journal writes, so a status update never waits behind a save. The project lock,
the store lock of `storage.lock`, covers only the steps that move files: a damaged `jobs.sqlite` moved aside, and a
stale `tmp/job-<ulid>/` removed. Open step 4 passes down the lock it holds."""

from __future__ import annotations

import json
import os
import socket
import subprocess
import sys
from functools import partial
from pathlib import Path

import pygit2
import pytest
from benchhand_core.jobs import JobService, UnjudgedStaging
from benchhand_core.jobs import staging as staging_module
from benchhand_core.jobs.identity import process_identity
from benchhand_core.jobs.staging import STAGING_ACTION, UnjudgedReason
from benchhand_core.project import open as open_module
from benchhand_core.project.open import Opened, open_project
from benchhand_core.project.ulid import new_ulid
from benchhand_core.storage import lock as lock_module
from benchhand_core.storage.lock import hold_store_lock
from conftest import Pids
from job_support import PYTEST_ENV, rows

WRITER = """
import json, os, sys
from contextlib import closing
from pathlib import Path
sys.path[:0] = [sys.argv[1], sys.argv[6]]
from benchhand_core.jobs.database import JobsDatabaseFile
from benchhand_core.jobs.identity import process_identity
from benchhand_core.jobs.journal import JobJournal
from benchhand_core.storage import lock as lock_module
from benchhand_core.storage.lock import hold_store_lock
from job_support import queued_entry

project, common, project_id, prefix = sys.argv[2:6]
lock_module.LOCK_WAIT_SECONDS = 0.5  # a writer that waited on the project lock would fail fast
taken = []

def project_lock():
    taken.append(1)
    return hold_store_lock(common, project_id)

owner = {"pid": os.getpid(), "identity": process_identity(os.getpid())}
with closing(JobJournal(JobsDatabaseFile(project, project_lock=project_lock))) as journal:
    journal.open()
    for number in range(50):
        with journal.start() as start:
            start.insert_queued(queued_entry(Path(project), f"{prefix}{number:08d}", owner))
print(json.dumps({"lock_taken": len(taken)}))
"""


@pytest.fixture
def opened(tmp_path: Path) -> Opened:
    folder = tmp_path / "project"
    folder.mkdir()
    found = open_project(folder, init=True)
    assert isinstance(found, Opened)
    return found


def common_dir(opened: Opened) -> Path:
    return Path(pygit2.Repository(str(opened.folder)).path)


def test_two_processes_write_the_journal_under_sqlite_s_lock_alone(opened: Opened) -> None:
    """Two writer processes each start 50 jobs in the journal while this process holds the project lock. Every row
    lands, and neither writer takes the project lock: one that waited on it would fail at its shortened bound.

    About a second: two interpreters start and write at once. It runs on PRs because it is INV-11's guard that a
    journal write never waits behind a save."""
    common = common_dir(opened)
    tests = Path(__file__).parent
    with hold_store_lock(common, opened.project_id):
        writers = [
            subprocess.Popen(
                [
                    sys.executable,
                    "-c",
                    WRITER,
                    str(tests),
                    str(opened.folder),
                    str(common),
                    opened.project_id,
                    prefix,
                    str(PYTEST_ENV),
                ],
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
            )
            for prefix in ("a", "b")
        ]
        outputs = [writer.communicate(timeout=60) for writer in writers]
    assert [writer.returncode for writer in writers] == [0, 0], [err.decode()[-2000:] for _, err in outputs]
    assert [json.loads(out) for out, _ in outputs] == [{"lock_taken": 0}, {"lock_taken": 0}]
    written = rows(opened.folder)
    assert len(written) == 100
    assert sorted(written) == sorted(f"{prefix}{number:08d}" for prefix in "ab" for number in range(50))


def test_a_stale_job_directory_waits_for_the_project_lock(
    opened: Opened, pids: Pids, monkeypatch: pytest.MonkeyPatch
) -> None:
    """With the project lock held past its bound, the job service leaves a stale `tmp/job-<ulid>/` in place and
    reports `storage.busy`; Open step 4 then removes it under the lock it holds."""
    sleeper = pids.sleeper()
    owner = {
        "format": "benchhand.job-owner/1",
        "pid": sleeper.pid,
        "start_time": process_identity(sleeper.pid),
        "host": socket.gethostname(),
    }
    sleeper.kill()
    sleeper.wait()
    stale = opened.folder / ".benchhand" / "tmp" / f"job-{new_ulid()}"
    stale.mkdir(parents=True)
    (stale / "owner.json").write_text(json.dumps(owner))
    common = common_dir(opened)
    project_lock = partial(hold_store_lock, common, opened.project_id)
    monkeypatch.setattr(lock_module, "LOCK_WAIT_SECONDS", 0.2)  # the bound, shortened from 10 s
    with (
        hold_store_lock(common, opened.project_id),
        JobService(opened.folder, project_lock=project_lock) as service,
    ):
        kept = service.start_report.unjudged_staging
    assert kept == (UnjudgedStaging(stale.name, UnjudgedReason.storage_busy, STAGING_ACTION),)
    assert (stale / "owner.json").is_file()
    reopened = open_project(opened.folder)
    assert isinstance(reopened, Opened)
    assert not stale.exists()
    assert os.path.isdir(opened.folder / ".benchhand" / "tmp")


def _owner_record(pid: int) -> dict[str, object]:
    return {
        "format": "benchhand.job-owner/1",
        "pid": pid,
        "start_time": process_identity(pid),
        "host": socket.gethostname(),
    }


def test_open_removes_a_stale_job_directory_through_the_tmp_it_judged_not_a_link_swapped_in_after(
    opened: Opened, pids: Pids, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """PR #1137 review r1: after Open has judged a job directory stale under its lock, `tmp` is swapped for a link to
    another worktree's, which holds a live job of the same name. The removal is made in the `tmp` it judged, so the
    other job and its output are left as they were."""
    sleeper = pids.sleeper()
    gone = pids.sleeper()
    gone_owner = _owner_record(gone.pid)
    gone.kill()
    gone.wait()
    name = f"job-{new_ulid()}"
    stale = opened.folder / ".benchhand" / "tmp" / name
    stale.mkdir(parents=True)
    (stale / "owner.json").write_text(json.dumps(gone_owner))
    (tmp_path / "other").mkdir()
    other = open_project(tmp_path / "other", init=True)
    assert isinstance(other, Opened)
    live = other.folder / ".benchhand" / "tmp" / name
    (live / "output").mkdir(parents=True)
    (live / "owner.json").write_text(json.dumps(_owner_record(sleeper.pid)))
    (live / "output" / "part.step").write_bytes(b"a build in progress")
    real = staging_module.process_runs
    judged: list[int] = []

    def swapped_after_the_locked_judgement(pid: int, start: str) -> bool:
        runs = real(pid, start)
        judged.append(pid)
        if judged.count(gone.pid) == 2:
            tmp = opened.folder / ".benchhand" / "tmp"
            tmp.rename(tmp.with_name("tmp-away"))
            tmp.symlink_to(other.folder / ".benchhand" / "tmp")
        return runs

    monkeypatch.setattr(staging_module, "process_runs", swapped_after_the_locked_judgement)
    reopened = open_project(opened.folder)
    assert isinstance(reopened, Opened)
    assert judged.count(gone.pid) == 2
    assert (live / "output" / "part.step").read_bytes() == b"a build in progress"
    assert json.loads((live / "owner.json").read_text())["pid"] == sleeper.pid
    assert not (opened.folder / ".benchhand" / "tmp-away" / name).exists()


def test_open_removes_stale_job_directories_only_in_the_folder_it_checked_not_one_moved_in_after(
    opened: Opened, pids: Pids, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """PR #1137 review r2: straight after Open's site check passes, the project folder is moved away and another
    valid project moved in at its path, with a job directory whose owner is gone and an output in it. Open step 4
    is bound to the folder it pinned before that check, so the other project's job and its output are left as they
    were."""
    gone = pids.sleeper()
    gone_owner = _owner_record(gone.pid)
    gone.kill()
    gone.wait()
    (tmp_path / "other").mkdir()
    other = open_project(tmp_path / "other", init=True)
    assert isinstance(other, Opened)
    job = other.folder / ".benchhand" / "tmp" / f"job-{new_ulid()}"
    (job / "output").mkdir(parents=True)
    (job / "owner.json").write_text(json.dumps(gone_owner))
    (job / "output" / "sentinel").write_bytes(b"the other project's output")
    real = open_module._site_changed
    swapped: list[Path] = []

    def swapped_after_the_check(*args: object) -> object:
        changed = real(*args)  # type: ignore[arg-type]
        if changed is None and not swapped:
            opened.folder.rename(tmp_path / "project-away")
            other.folder.rename(opened.folder)
            swapped.append(opened.folder)
        return changed

    monkeypatch.setattr(open_module, "_site_changed", swapped_after_the_check)
    open_project(opened.folder)
    assert swapped == [opened.folder]
    moved_in = opened.folder / ".benchhand" / "tmp" / job.name
    assert (moved_in / "output" / "sentinel").read_bytes() == b"the other project's output"
    assert json.loads((moved_in / "owner.json").read_text())["pid"] == gone.pid


# Open on a thread with a small stack, as a server's worker thread may have: 256 KiB, below macOS's 512 KiB default
# for a secondary thread. It prints whether Open opened the project, or the error it raised.
SMALL_STACK_OPEN = """
import sys, threading
from benchhand_core.project import open as open_module
from benchhand_core.project.open import Opened, open_project
outcome = []
def run():
    try:
        outcome.append(isinstance(open_project(sys.argv[1]), Opened))
    except BaseException as error:
        outcome.append(type(error).__name__)
threading.stack_size(256 * 1024)
thread = threading.Thread(target=run)
thread.start()
thread.join()
print(outcome[0])
"""


def test_an_owner_record_nested_past_the_decoder_s_depth_is_unreadable_and_open_still_opens(
    opened: Opened,
) -> None:
    """PR-justified: design-v8.7 §5 Open step 4 must never be stopped by a damaged job directory, and a crash there
    stops every open of the project; about a second, for the child interpreter. PR #1137 review r1 P2: an
    `owner.json` under the byte cap whose arrays nest 2,047 deep is an unreadable owner, kept and reported, never a
    decoder that recurses until it raises `RecursionError` (Python 3.14) or overflows a small thread stack (3.12,
    3.13). Open runs in a child process, so a crash is an exit code here."""
    folder = opened.folder / ".benchhand" / "tmp" / f"job-{new_ulid()}"
    folder.mkdir(parents=True)
    nested = "[" * 2047 + "]" * 2047
    assert len(nested) < 4096
    (folder / "owner.json").write_text(nested)
    child = subprocess.run(
        [sys.executable, "-c", SMALL_STACK_OPEN, str(opened.folder)],
        capture_output=True,
        text=True,
        timeout=120,
        check=False,
    )
    assert (child.returncode, child.stdout.strip()) == (0, "True"), child.stderr[-2000:]
    assert (folder / "owner.json").read_text() == nested
    with JobService(opened.folder) as service:
        kept = service.start_report.unjudged_staging
    assert kept == (UnjudgedStaging(folder.name, UnjudgedReason.owner_unreadable, STAGING_ACTION),)
