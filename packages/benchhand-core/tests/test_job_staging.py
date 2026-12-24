# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The job service's removal of stale build job directories at its start (design-v8.7 §§5 Open step 4, 9 Ownership,
13 `jobs/`; M3.7, bead bhn-ni4ib.8).

A job directory is `.benchhand/tmp/job-<ulid>/` with the `owner.json` that `project/job.py` publishes. Owners are
real processes: a sleeper that runs, or one that was killed, so its pid and start identity name no live process."""

from __future__ import annotations

import json
import os
import shutil
import socket
import subprocess
from contextlib import AbstractContextManager
from pathlib import Path

import pytest
from benchhand_core.jobs import JobService, StagingState, UnjudgedStaging, staging_state
from benchhand_core.jobs import staging as staging_module
from benchhand_core.jobs.database import LockHold
from benchhand_core.jobs.identity import process_identity
from benchhand_core.jobs.staging import STAGING_ACTION, UnjudgedReason
from benchhand_core.project.ulid import new_ulid
from benchhand_core.storage import lock as lock_module
from benchhand_core.storage.lock import hold_folder_lock
from conftest import Pids
from job_support import folder_lock


def job_dir(project: Path, owner: dict[str, object] | None, *, name: str | None = None) -> Path:
    """A job directory below `.benchhand/tmp/` with a half-written output and, unless `owner` is None, its
    `owner.json`."""
    folder = project / ".benchhand" / "tmp" / (name or f"job-{new_ulid()}")
    (folder / "source").mkdir(parents=True)
    (folder / "source" / "part.step").write_text("half a build")
    if owner is not None:
        (folder / "owner.json").write_text(json.dumps(owner))
    return folder


def owner_of(process: subprocess.Popen[bytes], *, host: str | None = None) -> dict[str, object]:
    identity = process_identity(process.pid)
    assert identity is not None
    return {
        "format": "benchhand.job-owner/1",
        "pid": process.pid,
        "start_time": identity,
        "host": host or socket.gethostname(),
    }


def gone_owner(pids: Pids) -> dict[str, object]:
    """The record of a process that ran and was killed: no live process has its pid and start identity."""
    sleeper = pids.sleeper()
    owner = owner_of(sleeper)
    sleeper.kill()
    sleeper.wait()
    return owner


def start(project: Path, project_lock: LockHold | None = None) -> tuple[UnjudgedStaging, ...]:
    with JobService(project, grace_seconds=0.2, project_lock=project_lock) as service:
        return service.start_report.unjudged_staging


def test_a_job_directory_whose_owner_is_gone_is_removed_under_the_project_lock(
    project: Path, pids: Pids
) -> None:
    folder = job_dir(project, gone_owner(pids))
    assert start(project, project_lock=folder_lock(project)) == ()
    assert not folder.exists()
    assert (project / ".benchhand" / "tmp").is_dir()


def test_a_job_directory_of_a_running_owner_stays_unreported(project: Path, pids: Pids) -> None:
    folder = job_dir(project, owner_of(pids.sleeper()))
    assert start(project, project_lock=folder_lock(project)) == ()
    assert (folder / "source" / "part.step").is_file()


def test_a_job_directory_with_no_owner_record_is_removed_once_the_lock_is_held(project: Path) -> None:
    """`project/job.py` creates the folder and publishes `owner.json` under the project lock, so under that lock a
    folder without one was left by a creator that died between the two."""
    folder = job_dir(project, None)
    assert staging_state(project, folder.name) is StagingState.unknown
    assert start(project, project_lock=folder_lock(project)) == ()
    assert not folder.exists()


def test_an_owner_record_published_during_the_lock_wait_keeps_the_folder(project: Path, pids: Pids) -> None:
    """The folder is judged again under the lock: a creator that published `owner.json` while the service waited
    for the lock still owns it."""
    folder = job_dir(project, None)
    owner = owner_of(pids.sleeper())

    def lock_published_meanwhile() -> AbstractContextManager[object]:
        (folder / "owner.json").write_text(json.dumps(owner))
        return hold_folder_lock(project)

    assert start(project, project_lock=lock_published_meanwhile) == ()
    assert (folder / "owner.json").is_file()


def test_each_job_directory_that_cannot_be_judged_stays_and_is_reported_with_its_action(
    project: Path, pids: Pids, tmp_path: Path
) -> None:
    elsewhere = job_dir(project, owner_of(pids.sleeper(), host="another-host"))
    misnamed = job_dir(project, gone_owner(pids), name="job-not-a-ulid")
    garbled = job_dir(project, None)
    (garbled / "owner.json").write_text("{not json")
    off_contract = job_dir(project, gone_owner(pids) | {"pid": True})
    linked = job_dir(project, None)
    target = tmp_path / "owner.json"
    target.write_text(json.dumps(gone_owner(pids)))
    (linked / "owner.json").symlink_to(target)
    kept = start(project, project_lock=folder_lock(project))
    assert sorted(kept, key=lambda each: each.name) == sorted(
        [
            UnjudgedStaging(elsewhere.name, UnjudgedReason.owner_unverifiable, STAGING_ACTION),
            UnjudgedStaging(misnamed.name, UnjudgedReason.not_a_job_dir, STAGING_ACTION),
            UnjudgedStaging(garbled.name, UnjudgedReason.owner_unreadable, STAGING_ACTION),
            UnjudgedStaging(off_contract.name, UnjudgedReason.owner_unreadable, STAGING_ACTION),
            UnjudgedStaging(linked.name, UnjudgedReason.owner_unreadable, STAGING_ACTION),
        ],
        key=lambda each: each.name,
    )
    assert all(folder.is_dir() for folder in (elsewhere, misnamed, garbled, off_contract, linked))
    assert target.is_file()


def test_with_no_project_lock_to_take_a_stale_job_directory_stays_and_is_reported(
    project: Path, pids: Pids
) -> None:
    folder = job_dir(project, gone_owner(pids))
    assert start(project) == (UnjudgedStaging(folder.name, UnjudgedReason.lock_unavailable, STAGING_ACTION),)
    assert folder.is_dir()


def test_a_project_lock_held_past_its_bound_keeps_the_folder_and_reports_storage_busy(
    project: Path, pids: Pids, monkeypatch: pytest.MonkeyPatch
) -> None:
    folder = job_dir(project, gone_owner(pids))
    monkeypatch.setattr(lock_module, "LOCK_WAIT_SECONDS", 0.2)
    with hold_folder_lock(project):
        kept = start(project, project_lock=folder_lock(project))
    assert kept == (UnjudgedStaging(folder.name, UnjudgedReason.storage_busy, STAGING_ACTION),)
    assert UnjudgedReason.storage_busy == "storage.busy"
    assert folder.is_dir()


def test_a_linked_tmp_folder_is_not_followed(project: Path, pids: Pids, tmp_path: Path) -> None:
    outside = tmp_path / "outside"
    stale = outside / f"job-{new_ulid()}"
    stale.mkdir(parents=True)
    (stale / "owner.json").write_text(json.dumps(gone_owner(pids)))
    (project / ".benchhand").mkdir()
    (project / ".benchhand" / "tmp").symlink_to(outside)
    assert start(project, project_lock=folder_lock(project)) == ()
    assert (stale / "owner.json").is_file()


def test_a_candidate_that_is_a_link_is_not_followed(project: Path, pids: Pids, tmp_path: Path) -> None:
    outside = tmp_path / "outside"
    outside.mkdir()
    (outside / "owner.json").write_text(json.dumps(gone_owner(pids)))
    (project / ".benchhand" / "tmp").mkdir(parents=True)
    (project / ".benchhand" / "tmp" / f"job-{new_ulid()}").symlink_to(outside)
    assert start(project, project_lock=folder_lock(project)) == ()
    assert (outside / "owner.json").is_file()


def test_an_error_while_removing_is_reported_and_the_start_goes_on(
    project: Path, pids: Pids, monkeypatch: pytest.MonkeyPatch
) -> None:
    refused, removed = job_dir(project, gone_owner(pids)), job_dir(project, gone_owner(pids))
    real_rmtree = shutil.rmtree

    def refuse_first(path: Path, *args: object, **kwargs: object) -> None:
        if Path(path).name == refused.name:
            raise PermissionError("denied")
        real_rmtree(path, *args, **kwargs)  # type: ignore[arg-type]

    monkeypatch.setattr(staging_module.shutil, "rmtree", refuse_first)
    kept = start(project, project_lock=folder_lock(project))
    assert kept == (UnjudgedStaging(refused.name, UnjudgedReason.remove_failed, STAGING_ACTION),)
    assert not removed.exists()


def test_a_start_with_nothing_stale_takes_no_project_lock(project: Path, pids: Pids) -> None:
    job_dir(project, owner_of(pids.sleeper()))

    def refuse() -> AbstractContextManager[object]:
        raise AssertionError("the project lock was taken")

    assert start(project, project_lock=refuse) == ()


def test_staging_state_names_each_state(project: Path, pids: Pids) -> None:
    running = job_dir(project, owner_of(pids.sleeper()))
    stale = job_dir(project, gone_owner(pids))
    unknown = job_dir(project, None)
    misnamed = job_dir(project, None, name="scratch")
    assert staging_state(project, running.name) is StagingState.running
    assert staging_state(project, stale.name) is StagingState.stale
    assert staging_state(project, unknown.name) is StagingState.unknown
    assert staging_state(project, misnamed.name) is StagingState.unverifiable
    assert os.path.isdir(stale)  # judging removes nothing
