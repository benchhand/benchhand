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
from benchhand_core.jobs.identity import process_identity
from benchhand_core.jobs.staging import STAGING_ACTION, UnjudgedReason
from benchhand_core.project.open import Opened, open_project
from benchhand_core.project.ulid import new_ulid
from benchhand_core.storage import lock as lock_module
from benchhand_core.storage.lock import hold_store_lock
from conftest import Pids
from job_support import rows

WRITER = """
import json, os, sys
from contextlib import closing
from pathlib import Path
sys.path.insert(0, sys.argv[1])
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
