# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The start's removal of stale staging folders, and `staging_state` (spec 004 FR-033 to FR-038, FR-052, research R8).

The folders are synthetic: a build is a folder named by job id under `.benchhand/staging/`, complete once it holds
`build.json`. Owners are rows that `journal_row` commits, with owners that ended, that run or that sit on another
host. The end-to-end test kills a real service child mid-build.
"""

from __future__ import annotations

import hashlib
import os
import shutil
import subprocess
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
from benchhand_contracts.models.jobs.job_schema import JobJournalEntry
from benchhand_core.jobs import JobService, JobSpec, StagingState, UnjudgedStaging, staging_state
from benchhand_core.jobs import identity as identity_module
from benchhand_core.jobs import staging as staging_module
from benchhand_core.jobs.identity import process_identity
from benchhand_core.jobs.journal import JobJournal, JobsStateDatabase, JournalOffReason
from benchhand_core.jobs.staging import STAGING_ACTION, UnjudgedReason, judge_staging
from benchhand_core.storage import lock as lock_module
from benchhand_core.storage.layout import ProjectLayout
from benchhand_core.storage.lock import ProjectLock
from conftest import Pids
from job_support import (
    journal_row,
    python,
    rows,
    service_child,
    unkeyed,
)
from wait_support import wait_until

GONE = "stale0000001"
LIVE = "live00000001"


def build(project: Path, name: str, *, complete: bool = False) -> Path:
    folder = project / ".benchhand" / "staging" / name
    folder.mkdir(parents=True)
    (folder / "results").mkdir()
    (folder / "results" / "part.txt").write_text("half a build")
    if complete:
        (folder / "build.json").write_text("{}")
    return folder


def ended_row(project: Path, pids: Pids, job_id: str, *, days_ago: int = 0) -> None:
    """A row whose job ended `failed` `days_ago` days ago, its owner gone."""
    entry = JobJournalEntry.model_validate(journal_row(project, pids, job_id))
    done = entry.model_dump(by_alias=True) | {
        "status": "failed",
        "finishedAt": (datetime.now(UTC) - timedelta(days=days_ago)).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "exitCode": 1,
    }
    with the_journal(project) as journal:
        journal.write(JobJournalEntry.model_validate(done))


def live_owner(pids: Pids) -> dict[str, object]:
    sleeper = pids.sleeper()
    return {"pid": sleeper.pid, "identity": process_identity(sleeper.pid)}


def tree_digests(root: Path) -> dict[str, str]:
    return {
        str(path.relative_to(root)): hashlib.sha256(path.read_bytes()).hexdigest()
        for path in sorted(root.rglob("*"))
        if path.is_file()
    }


@contextmanager
def the_journal(project: Path) -> Iterator[JobJournal]:
    journal = JobJournal(JobsStateDatabase(project))
    journal.open()
    try:
        yield journal
    finally:
        journal.close()


def test_a_folder_whose_owner_is_gone_is_removed(project: Path, pids: Pids) -> None:
    journal_row(project, pids, GONE)
    folder = build(project, GONE)
    service = JobService(project)
    assert not folder.exists()
    assert service.start_report.unjudged_staging == ()
    assert (project / ".benchhand" / "staging").is_dir()


def test_a_folder_of_a_job_that_ended_without_a_mark_is_removed(project: Path, pids: Pids) -> None:
    ended_row(project, pids, GONE)
    folder = build(project, GONE)
    JobService(project)
    assert not folder.exists()


def test_a_folder_with_a_mark_stays_whether_or_not_its_job_ended(project: Path, pids: Pids) -> None:
    journal_row(project, pids, GONE)
    marked = build(project, GONE, complete=True)
    ended_row(project, pids, "ended0000001")
    ended = build(project, "ended0000001", complete=True)
    service = JobService(project)
    assert (marked / "build.json").is_file() and (ended / "build.json").is_file()
    assert service.start_report.unjudged_staging == ()


def test_a_folder_of_a_running_owner_stays_unreported(project: Path, pids: Pids) -> None:
    journal_row(project, pids, LIVE, owner=live_owner(pids))
    folder = build(project, LIVE)
    service = JobService(project)
    assert (folder / "results" / "part.txt").is_file()
    assert service.start_report.unjudged_staging == ()


def test_a_folder_of_a_queued_row_with_no_recorded_supervisor_stays_and_is_reported(
    project: Path, pids: Pids
) -> None:
    """The owner died after it committed the row and before it recorded the supervisor, which may still run the
    job: the start can't tell that no worker writes into the folder."""
    journal_row(project, pids, GONE, status="queued")
    folder = build(project, GONE)
    service = JobService(project)
    assert (folder / "results" / "part.txt").is_file()
    assert service.start_report.unjudged_staging == (
        UnjudgedStaging(GONE, UnjudgedReason.supervisor_unrecorded, STAGING_ACTION),
    )
    assert (rows(project)[GONE]["status"], rows(project)[GONE].get("process")) == ("interrupted", None)
    later = JobService(project)  # review #298 r2: the row recovery wrote interrupted still keeps its folder
    assert (folder / "results" / "part.txt").is_file()
    assert later.start_report.unjudged_staging == (
        UnjudgedStaging(GONE, UnjudgedReason.supervisor_unrecorded, STAGING_ACTION),
    )


def test_a_folder_whose_row_expired_with_its_owner_gone_is_removed_at_the_start(
    project: Path, pids: Pids
) -> None:
    ended_row(project, pids, GONE, days_ago=400)
    folder = build(project, GONE)
    service = JobService(project)
    assert service.start_report.pruned == (GONE,)
    assert not folder.exists()
    assert service.start_report.unjudged_staging == ()


def test_a_folder_of_an_orphaned_job_stays(project: Path, pids: Pids) -> None:
    journal_row(project, pids, LIVE, process=live_owner(pids))
    folder = build(project, LIVE)
    JobService(project)
    assert folder.is_dir()


def test_each_folder_that_cannot_be_judged_stays_and_is_reported_with_its_action(
    project: Path, pids: Pids
) -> None:
    journal_row(project, pids, "elsewhere0001", host="another-host")
    build(project, "elsewhere0001")
    build(project, "noentry00001")
    build(project, "NOT A JOB ID")
    build(project, ".seal-12-abc")
    service = JobService(project)
    assert service.start_report.unjudged_staging == (
        UnjudgedStaging(".seal-12-abc", UnjudgedReason.not_a_job_id, STAGING_ACTION),
        UnjudgedStaging("NOT A JOB ID", UnjudgedReason.not_a_job_id, STAGING_ACTION),
        UnjudgedStaging("elsewhere0001", UnjudgedReason.owner_unverifiable, STAGING_ACTION),
        UnjudgedStaging("noentry00001", UnjudgedReason.no_journal_entry, STAGING_ACTION),
    )
    assert "by hand" in STAGING_ACTION
    for name in (".seal-12-abc", "elsewhere0001", "noentry00001", "NOT A JOB ID"):
        assert (project / ".benchhand" / "staging" / name / "results" / "part.txt").is_file()


@pytest.mark.skipif(os.geteuid() == 0, reason="root writes a read-only file")
def test_with_the_journal_off_a_folder_stays_and_is_reported(project: Path, pids: Pids) -> None:
    journal_row(project, pids, GONE)
    folder = build(project, GONE)
    (project / ".benchhand" / "state.sqlite").chmod(0o444)
    service = JobService(project)
    assert not service.start_report.journal_available
    assert folder.is_dir()
    assert service.start_report.unjudged_staging == (
        UnjudgedStaging(GONE, UnjudgedReason.journal_unavailable, STAGING_ACTION),
    )


def test_the_report_names_a_journal_that_the_staging_reads_turned_off(
    project: Path, pids: Pids, monkeypatch: pytest.MonkeyPatch
) -> None:
    journal_row(project, pids, GONE)
    build(project, GONE)
    real_read = JobJournal.read

    def read_then_fail(self: JobJournal, job_id: str) -> object:
        entry = real_read(self, job_id)
        self._turn_off(JournalOffReason.cannot_open)
        return entry

    monkeypatch.setattr(JobJournal, "read", read_then_fail)
    service = JobService(project)
    assert service.start_report.journal_off_reason is JournalOffReason.cannot_open


def test_a_ps_that_does_not_answer_makes_the_owner_unverifiable(
    project: Path, pids: Pids, monkeypatch: pytest.MonkeyPatch
) -> None:
    journal_row(project, pids, GONE)
    build(project, GONE)

    def hang(command: list[str], **kwargs: object) -> object:
        assert kwargs["timeout"] == identity_module.PS_TIMEOUT_SECONDS == 5
        raise subprocess.TimeoutExpired(command, 5)

    monkeypatch.setattr(identity_module, "_snapshot", identity_module._ps_snapshot)
    monkeypatch.setattr(identity_module.subprocess, "run", hang)
    layout = ProjectLayout(project)
    with the_journal(project) as journal:
        judgement = judge_staging(layout, GONE, journal)
    assert judgement.state is StagingState.unverifiable
    assert judgement.reason is UnjudgedReason.owner_unverifiable


def test_a_folder_a_service_holds_in_memory_stays(project: Path, pids: Pids) -> None:
    journal_row(project, pids, GONE)
    layout = ProjectLayout(project)
    folder = build(project, GONE)
    with the_journal(project) as journal:
        assert staging_state(layout, GONE, journal) is StagingState.stale
        assert staging_state(layout, GONE, journal, in_memory={GONE}) is StagingState.running
    assert folder.is_dir()


def test_staging_state_names_each_state(project: Path, pids: Pids) -> None:
    journal_row(project, pids, GONE)
    journal_row(project, pids, LIVE, owner=live_owner(pids))
    build(project, GONE)
    build(project, LIVE)
    build(project, "marked000001", complete=True)
    layout = ProjectLayout(project)
    with the_journal(project) as journal:
        assert staging_state(layout, GONE, journal) is StagingState.stale
        assert staging_state(layout, LIVE, journal) is StagingState.running
        assert staging_state(layout, "marked000001", journal) is StagingState.complete
        assert staging_state(layout, "noentry00001", journal) is StagingState.unverifiable
        assert staging_state(layout, "not a job id", journal) is StagingState.unverifiable


def test_a_symlinked_staging_folder_is_not_followed(project: Path, pids: Pids, tmp_path: Path) -> None:
    journal_row(project, pids, GONE)
    outside = tmp_path / "outside"
    stale = outside / GONE
    stale.mkdir(parents=True)
    (stale / "keep.txt").write_text("not staging")
    (project / ".benchhand").mkdir(exist_ok=True)
    (project / ".benchhand" / "staging").symlink_to(outside, target_is_directory=True)
    service = JobService(project)
    assert (stale / "keep.txt").read_text() == "not staging"
    assert service.start_report.unjudged_staging == ()


def test_a_candidate_that_is_a_symlink_is_not_followed(project: Path, pids: Pids, tmp_path: Path) -> None:
    journal_row(project, pids, GONE)
    protected = tmp_path / "protected"
    protected.mkdir()
    (protected / "keep.txt").write_text("outside")
    staging = project / ".benchhand" / "staging"
    staging.mkdir(parents=True)
    (staging / GONE).symlink_to(protected, target_is_directory=True)
    JobService(project)
    assert (staging / GONE).is_symlink()
    assert (protected / "keep.txt").read_text() == "outside"


def test_a_candidate_replaced_by_a_symlink_after_judgement_is_not_followed(
    project: Path, pids: Pids, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    journal_row(project, pids, GONE)
    folder = build(project, GONE)
    protected = tmp_path / "protected"
    protected.mkdir()
    (protected / "keep.txt").write_text("outside")
    real_hold = ProjectLock.hold

    @contextmanager
    def swap_then_hold(root: Path) -> Iterator[ProjectLock]:
        shutil.rmtree(folder)
        folder.symlink_to(protected, target_is_directory=True)
        with real_hold(root) as held:
            yield held

    monkeypatch.setattr(staging_module.ProjectLock, "hold", swap_then_hold)
    JobService(project)
    assert folder.is_symlink()
    assert (protected / "keep.txt").read_text() == "outside"


def test_the_removal_leaves_sealed_and_flow_files_unchanged(project: Path, pids: Pids) -> None:
    journal_row(project, pids, GONE)
    build(project, GONE)
    machine = project / ".benchhand"
    (machine / "sealed" / "versions" / "v1").mkdir(parents=True)
    (machine / "sealed" / "versions" / "v1" / "bundle.json").write_text("sealed bytes")
    (machine / "flow" / "commits" / "DR-001").mkdir(parents=True)
    (machine / "flow" / "commits" / "DR-001" / "commit.json").write_text("flow bytes")
    (machine / "flow" / ".lock").write_text("")
    before = {zone: tree_digests(machine / zone) for zone in ("sealed", "flow")}
    stats = {path: path.stat() for path in (machine / "flow").rglob("*") if path.is_file()}
    JobService(project)
    assert {zone: tree_digests(machine / zone) for zone in ("sealed", "flow")} == before
    for path, stat in stats.items():
        assert (path.stat().st_mode, path.stat().st_mtime_ns) == (stat.st_mode, stat.st_mtime_ns)


def test_a_folder_that_turns_complete_under_the_lock_is_kept(
    project: Path, pids: Pids, monkeypatch: pytest.MonkeyPatch
) -> None:
    journal_row(project, pids, GONE)
    folder = build(project, GONE)
    real_hold = ProjectLock.hold

    @contextmanager
    def writer_finishes_first(root: Path) -> Iterator[ProjectLock]:
        with real_hold(root) as held:
            (folder / "build.json").write_text("{}")
            yield held

    monkeypatch.setattr(staging_module.ProjectLock, "hold", writer_finishes_first)
    service = JobService(project)
    assert (folder / "build.json").is_file()
    assert (folder / "results" / "part.txt").is_file()
    assert service.start_report.unjudged_staging == ()


def test_a_project_lock_held_by_another_step_keeps_the_folder_and_reports_storage_busy(
    project: Path, pids: Pids, monkeypatch: pytest.MonkeyPatch
) -> None:
    journal_row(project, pids, GONE)
    folder = build(project, GONE)
    monkeypatch.setattr(lock_module, "LOCK_WAIT_SECONDS", 0.2)
    with ProjectLock.hold(project):
        service = JobService(project)
    assert folder.is_dir()
    assert service.start_report.unjudged_staging == (
        UnjudgedStaging(GONE, UnjudgedReason.storage_busy, STAGING_ACTION),
    )
    assert UnjudgedReason.storage_busy == "storage.busy"


def test_an_error_while_removing_is_reported_and_the_start_goes_on(
    project: Path, pids: Pids, monkeypatch: pytest.MonkeyPatch
) -> None:
    journal_row(project, pids, GONE)
    journal_row(project, pids, "stale0000002")
    build(project, GONE)
    build(project, "stale0000002")
    real_rmtree = shutil.rmtree

    def refuse_first(path: Path, *args: object, **kwargs: object) -> None:
        if Path(path).name == GONE:
            raise PermissionError("denied")
        real_rmtree(path)

    monkeypatch.setattr(staging_module.shutil, "rmtree", refuse_first)
    service = JobService(project)
    assert service.start_report.unjudged_staging == (
        UnjudgedStaging(GONE, UnjudgedReason.remove_failed, STAGING_ACTION),
    )
    assert not (project / ".benchhand" / "staging" / "stale0000002").exists()


def test_a_start_with_nothing_stale_takes_no_project_lock(
    project: Path, pids: Pids, monkeypatch: pytest.MonkeyPatch
) -> None:
    journal_row(project, pids, LIVE, owner=live_owner(pids))
    build(project, LIVE)

    def refuse(root: Path) -> None:
        raise AssertionError("the project lock was taken")

    monkeypatch.setattr(staging_module.ProjectLock, "hold", refuse)
    JobService(project)


def test_after_a_service_is_killed_mid_build_the_next_start_removes_only_its_stale_folder(
    project: Path, pids: Pids
) -> None:
    """SC-006, IR-202: the job creates its staging folder, the service is killed with SIGKILL, and a new service
    starts. The folder of the killed job goes; a running job's folder, a marked folder and the unjudgeable stay."""
    marker = project / "pids"
    code = (
        "import os, pathlib, sys, time\n"
        "folder = pathlib.Path(sys.argv[2]) / os.environ['BENCHHAND_JOB_ID']\n"
        "(folder / 'results').mkdir(parents=True)\n"
        "(folder / 'results' / 'part.txt').write_text('half a build')\n"
        "open(sys.argv[1], 'w').write('ready')\n"
        "time.sleep(600)\n"
    )
    staging = project / ".benchhand" / "staging"
    owner = service_child(
        project, [("jobs.start", {}, "kernel/build", python(code, str(marker), str(staging)))]
    )
    try:
        [killed] = owner.job_ids
        pids.known += [owner.process.pid, rows(project)[killed]["process"]["pid"]]
        wait_until(marker.exists, 30, what="marker.exists")
    finally:
        owner.kill()
    pids.assert_gone(rows(project)[killed]["process"]["pid"])
    sealed = project / ".benchhand" / "sealed" / "versions" / "v1"
    sealed.mkdir(parents=True)
    (sealed / "bundle.json").write_text("sealed bytes")
    before = tree_digests(sealed)
    with JobService(project, grace_seconds=0.2) as live:
        running = live.start(
            unkeyed(JobSpec("kernel/build", python(code, str(project / "pids2"), str(staging))))
        )
        wait_until((project / "pids2").exists, 30, what="(project / 'pids2').exists")
        marked = build(project, "marked000001", complete=True)
        unknown = build(project, "noentry00001")
        with JobService(project) as later:
            assert not (staging / killed).exists()
            assert (staging / running.job_id / "results" / "part.txt").is_file()
            assert (marked / "build.json").is_file() and (unknown / "results").is_dir()
            assert [kept.name for kept in later.start_report.unjudged_staging] == ["noentry00001"]
    assert tree_digests(sealed) == before
