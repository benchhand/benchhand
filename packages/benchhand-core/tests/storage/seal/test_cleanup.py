# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The cleanup and collection a seal runs under its lock, and what they report (spec 003, FR-062; research R6)."""

from __future__ import annotations

import errno
import fcntl
import json
import os
import sqlite3
import sys
from collections.abc import Iterator
from datetime import UTC, datetime
from pathlib import Path
from typing import Any
from unittest import mock

import pytest
from benchhand_contracts import Finding
from benchhand_contracts.models.jobs.job_schema import JobJournalEntry
from benchhand_contracts.models.record.bundle_manifest_schema import BundleKind
from benchhand_core.jobs.database import JobsDatabaseFile
from benchhand_core.jobs.identity import process_identity
from benchhand_core.jobs.journal import JobJournal, JournalOffReason, JournalUnavailable
from benchhand_core.jobs.process import SupervisedProcess
from benchhand_core.jobs.recovery import INTERRUPTED_ERROR
from benchhand_core.jobs.service import LAUNCH_FAILED
from benchhand_core.storage import cleanup, recovery, seal, staging
from benchhand_core.storage import lock as lock_module
from benchhand_core.storage.layout import ProjectLayout
from benchhand_core.storage.lock import LOCK_PATH, ProjectLock
from benchhand_core.storage.objects import FilesystemObjectStore
from benchhand_core.storage.seal import SealOutcome
from benchhand_core.storage.staging import BuildWriter
from benchhand_core.storage.verify import verify_bundle
from job_support import Pids, journal_row

from .support import REPORT, STATE_FILES, STL_SHA, _build, _check, _refused, _sealed


def _outcome_codes(outcome: SealOutcome) -> list[str]:
    return [finding.code for finding in outcome.findings]


def _seal_with_a_build_completing_after_the_claim(layout: ProjectLayout) -> SealOutcome:
    """Seal under one project lock, with a build `job-3` that completes right after the claim is written: the one
    way a build sorts after the sealed one, since the seal chooses the latest build and the lock keeps others out."""
    claim = seal.write_label_claim
    with ProjectLock.hold(layout.root) as lock:

        def claim_then_build(*arguments: Any) -> Path:
            path = claim(*arguments)
            _build(layout, "job-3", minute=9, lock=lock)
            return path

        with mock.patch.object(seal, "write_label_claim", claim_then_build):
            return _sealed(seal.seal(layout, lock=lock))


def test_cleanup_removes_the_sealed_and_earlier_builds_and_keeps_a_later_build(
    layout: ProjectLayout,
) -> None:
    """SC-012, FR-058, FR-064."""
    _build(layout, "job-0", minute=0)
    _build(layout, "job-1", minute=1)

    outcome = _seal_with_a_build_completing_after_the_claim(layout)

    assert outcome.staging_removed == ("job-0", "job-1")
    assert sorted(path.name for path in layout.staging.iterdir()) == ["job-3"]
    assert "storage.cleanup_failed" not in _outcome_codes(outcome)


def test_cleanup_keeps_a_running_job_folder(layout: ProjectLayout) -> None:
    """FR-058: a folder without `build.json` is a running job's, and the cleanup keeps it."""
    BuildWriter.start(layout, "job-0")
    _build(layout, "job-1", minute=1)

    outcome = _sealed(seal.seal(layout))

    assert outcome.staging_removed == ("job-1",)
    assert sorted(path.name for path in layout.staging.iterdir()) == ["job-0"]


def _lock_is_free(layout: ProjectLayout) -> bool:
    """Whether a new open of the lock file can take the project lock at once; an `flock` on a second open file is
    refused while the seal holds the first, in this process too."""
    fd = os.open(layout.root / LOCK_PATH, os.O_RDWR)
    try:
        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except BlockingIOError:
        return False
    else:
        fcntl.flock(fd, fcntl.LOCK_UN)
        return True
    finally:
        os.close(fd)


def test_cleanup_and_collection_run_under_the_seal_lock_which_is_released_after_them(
    layout: ProjectLayout,
) -> None:
    """FR-060, FR-068, FR-069: the seal holds the project lock through its staging cleanup and its collection."""
    _build(layout, "job-1")
    free: list[tuple[str, bool]] = []
    real_remove, real_collect = cleanup.remove_staged_build, cleanup.collect

    def remove(*arguments: Any, **options: Any) -> None:
        free.append(("remove", _lock_is_free(layout)))
        real_remove(*arguments, **options)

    def collect(*arguments: Any) -> Any:
        free.append(("collect", _lock_is_free(layout)))
        return real_collect(*arguments)

    with (
        mock.patch.object(cleanup, "remove_staged_build", remove),
        mock.patch.object(cleanup, "collect", collect),
    ):
        _sealed(seal.seal(layout))

    assert free == [("remove", False), ("collect", False)]
    assert _lock_is_free(layout)


def test_cleanup_reports_a_state_database_the_seal_found_unavailable_once(layout: ProjectLayout) -> None:
    """FR-068: the carry judgement and then the collection open the state database; an unavailable database is
    reported once, as the judgement found it."""
    digest = _build(layout, "job-1", result=False)
    _check(layout, digest, "LMP-0001")
    for name in STATE_FILES:
        (layout.machine / name).unlink(missing_ok=True)
    layout.state_database.mkdir()

    outcome = _sealed(seal.seal(layout))

    assert [(f.code, f.severity.value, f.path) for f in outcome.findings if f.code.startswith("state.")] == [
        ("state.unavailable", "info", ".benchhand/state.sqlite")
    ]


def test_cleanup_reports_the_output_bytes_that_the_build_left_in_staging_records(
    layout: ProjectLayout,
) -> None:
    """FR-064: the seal reports the bytes staging still holds from the sizes that each build left there records in
    its `build.json`: the later build's 23-byte STL and 14-byte report."""
    _build(layout, "job-1", minute=1)

    outcome = _seal_with_a_build_completing_after_the_claim(layout)

    assert outcome.staging_retained_bytes == 37
    assert [path.name for path in layout.staging.iterdir()] == ["job-3"]


def test_cleanup_reports_no_bytes_retained_once_staging_is_empty(layout: ProjectLayout) -> None:
    """FR-064: with every build removed, staging holds nothing, which the seal knows."""
    _build(layout, "job-1")

    outcome = _sealed(seal.seal(layout))

    assert (outcome.staging_removed, outcome.staging_retained_bytes) == (("job-1",), 0)


def test_cleanup_leaves_out_the_bytes_retained_while_a_folder_left_in_staging_records_no_size(
    layout: ProjectLayout,
) -> None:
    """FR-064: a folder without `build.json` records no size, and the seal never walks it to count, so the bytes
    staging holds are not known and the field is left out, never a partial sum."""
    BuildWriter.start(layout, "job-0").write_output("metrics/report.json", REPORT)
    _build(layout, "job-1", minute=1)

    outcome = _seal_with_a_build_completing_after_the_claim(layout)

    assert outcome.staging_retained_bytes is None
    assert sorted(path.name for path in layout.staging.iterdir()) == ["job-0", "job-3"]


def test_cleanup_keeps_an_interrupted_earlier_seal_build_with_its_intent_and_taken_results(
    layout: ProjectLayout,
) -> None:
    """FR-060: a seal interrupted after its claim and before its carried check is published leaves its build for
    recovery; a cleanup that finds it keeps it, and names it. Step 1 is left out here, so that step 13 meets it."""
    first = _build(layout, "job-1", minute=1, result=False)
    _check(layout, first, "LMP-0001")
    with mock.patch.object(seal.carry, "publish_carried", side_effect=OSError(errno.EIO, "I/O error")):
        interrupted = _refused(seal.seal(layout))
    assert [f.code for f in interrupted.findings] == ["version.seal_incomplete"]
    intent = layout.seal_intent("job-1").read_bytes()
    second = _build(layout, "job-2", minute=2, result=False)
    _check(layout, second, "LMP-0001", job_id="job-2")

    with mock.patch.object(seal, "recover", return_value=recovery.Recovery(())):
        outcome = _sealed(seal.seal(layout))

    assert (outcome.version, outcome.staging_removed) == ("v2", ("job-2",))
    assert layout.seal_intent("job-1").read_bytes() == intent
    assert sorted(path.name for path in layout.taken_results("job-1").rglob("*")) == [
        "LMP-0001",
        "checks",
        "manifest.json",
        "result.json",
    ]
    assert [
        (f.code, f.severity.value, f.message) for f in outcome.findings if f.code == "storage.build_kept"
    ] == [
        (
            "storage.build_kept",
            "info",
            "Kept for the recovery of an interrupted seal, with its intent or taken results: job-1.",
        )
    ]


def test_cleanup_removes_a_later_build_that_a_label_claim_names(layout: ProjectLayout) -> None:
    """FR-060: a build a claim names is sealed already, whatever its place in the order."""
    _build(layout, "job-1", minute=1)
    _sealed(seal.seal(layout))
    digest = _build(layout, "job-2", minute=2)
    claim = layout.label_claim("v9", "0" * 12)
    claim.parent.mkdir(parents=True, exist_ok=True)
    claim.write_bytes(b"{}")
    sealed = next(build for build in staging.completed_builds(layout) if build.digest == digest)

    with mock.patch.object(cleanup, "claimed_build_digests", return_value=frozenset({digest})):
        result = cleanup.clean_staging(layout, sealed.job_id, claim, [])

    assert result.removed == ("job-2",)
    assert not layout.staged_build("job-2").exists()


def test_cleanup_keeps_the_intent_of_the_sealed_build_until_the_claim_and_bundles_are_synced(
    layout: ProjectLayout,
) -> None:
    """FR-060: the claim, each carried bundle and their folders are synced before the intent goes, and the intent
    goes before the build's results and folder."""
    digest = _build(layout, "job-1", minute=1, result=False)
    _check(layout, digest, "LMP-0001")
    intent = layout.seal_intent("job-1")  # step 8 writes it
    events: list[str] = []
    real_sync_file, real_sync_folder, real_rename = cleanup.sync_file, cleanup.sync_folder, cleanup.os.rename

    def note(kind: str, path: Path, real: Any) -> None:
        events.append(f"{kind} {path.relative_to(layout.root).as_posix()} intent={intent.exists()}")
        real(path)

    def renamed(source: Path, target: Path) -> None:
        if Path(source).parent == layout.staging:
            events.append(f"rename {Path(source).name} intent={intent.exists()}")
        real_rename(source, target)

    with (
        mock.patch.object(cleanup, "sync_file", lambda path: note("file", path, real_sync_file)),
        mock.patch.object(cleanup, "sync_folder", lambda path: note("folder", path, real_sync_folder)),
        mock.patch.object(cleanup.os, "rename", renamed),
    ):
        outcome = _sealed(seal.seal(layout))

    claim = (
        next(layout.sealed(BundleKind.versions).glob("v1.*.claim.json")).relative_to(layout.root).as_posix()
    )
    bundle = outcome.carried[0].sealed_path
    assert events == [
        f"file {claim} intent=True",
        "folder .benchhand/sealed/versions intent=True",
        f"file {bundle}/manifest.json intent=True",
        f"folder {bundle} intent=True",
        f"folder {Path(bundle).parent.as_posix()} intent=True",
        "folder .benchhand/staging/job-1 intent=False",
        "rename job-1 intent=False",
        "folder .benchhand/staging intent=False",
    ]
    assert not layout.staged_build("job-1").exists()


def _warnings(outcome: SealOutcome) -> list[tuple[str, str]]:
    return [(finding.code, "warning") for finding in outcome.findings if finding.severity.value == "warning"]


def _objects_index(layout: ProjectLayout) -> list[str]:
    connection = sqlite3.connect(layout.state_database)
    try:
        return [row[0] for row in connection.execute("SELECT sha256 FROM objects_index ORDER BY sha256")]
    finally:
        connection.close()


def test_cleanup_runs_the_collection_which_removes_an_old_orphan_and_keeps_what_the_version_names(
    layout: ProjectLayout,
) -> None:
    """FR-068, FR-035: the seal collects; every object the new version cites stays, and `objects_index` is refreshed."""
    orphan = layout.root.parent / "orphan.bin"
    orphan.write_bytes(b"orphan")
    orphan_sha = FilesystemObjectStore(layout).put(orphan)
    two_days_ago = datetime.now(UTC).timestamp() - 2 * 24 * 60 * 60
    os.utime(layout.object_file(orphan_sha), (two_days_ago, two_days_ago))
    _build(layout, "job-1")

    outcome = _sealed(seal.seal(layout))

    assert not layout.object_file(orphan_sha).exists()
    assert layout.object_file(STL_SHA).is_file()
    assert verify_bundle(layout, outcome.path) == ()
    assert _objects_index(layout) == [STL_SHA]


def _old_orphan(layout: ProjectLayout) -> str:
    """An object that no manifest names, two days old: one the collection removes."""
    orphan = layout.root.parent / "orphan.bin"
    orphan.write_bytes(b"orphan")
    orphan_sha = FilesystemObjectStore(layout).put(orphan)
    two_days_ago = datetime.now(UTC).timestamp() - 2 * 24 * 60 * 60
    os.utime(layout.object_file(orphan_sha), (two_days_ago, two_days_ago))
    return orphan_sha


def test_cleanup_defers_the_collection_while_a_running_build_holds_a_copy_of_an_old_orphan(
    layout: ProjectLayout,
) -> None:
    """FR-068: a running build that copied an object, where the file system can't link, names it in no manifest
    yet; the seal doesn't collect, so the object stays for the build's own seal."""
    orphan_sha = _old_orphan(layout)
    running = BuildWriter.start(layout, "job-0")
    with mock.patch.object(staging.os, "link", side_effect=OSError(errno.EXDEV, "Cross-device link")):
        running.link_binary(orphan_sha, "parts/LMP-0001.stl")
    two_days_ago = datetime.now(UTC).timestamp() - 2 * 24 * 60 * 60
    os.utime(layout.object_file(orphan_sha), (two_days_ago, two_days_ago))
    assert os.lstat(layout.object_file(orphan_sha)).st_nlink == 1
    _build(layout, "job-1", minute=1)

    outcome = _sealed(seal.seal(layout))

    assert layout.object_file(orphan_sha).is_file()
    assert [
        (f.code, f.severity.value, f.message) for f in outcome.findings if f.code.startswith("objects.")
    ] == [
        (
            "objects.collection_deferred",
            "info",
            "Garbage collection deferred: a job is running (job-0).",
        )
    ]


def _journal_row(layout: ProjectLayout, pids: Pids, job_id: str, status: str, *, owner_runs: bool) -> None:
    """Commit a journal row for `job_id` with `status`, through the job service's own journal: its owner a live
    process when `owner_runs`, else one that ended, with a supervisor that ended too."""
    owner: dict[str, Any] = {}
    if owner_runs:
        sleeper = pids.sleeper()
        owner = {"owner": {"pid": sleeper.pid, "identity": process_identity(sleeper.pid)}}
    entry = journal_row(layout.root, pids, job_id, **owner)
    if status == "running":
        return
    ended = entry | {"status": status, "finishedAt": entry["startedAt"], "exitCode": 1}
    journal = JobJournal(JobsDatabaseFile(layout.root))
    try:
        journal.write(JobJournalEntry.model_validate(ended))
    finally:
        journal.close()


def _abandoned_build_with_a_copy_of_an_old_orphan(layout: ProjectLayout, job_id: str) -> str:
    """A build `job_id` that copied an old orphan, where the file system can't link, and stopped without
    `build.json`: its folder stays in staging. Returns the orphan's sha256."""
    orphan_sha = _old_orphan(layout)
    writer = BuildWriter.start(layout, job_id)
    with mock.patch.object(staging.os, "link", side_effect=OSError(errno.EXDEV, "Cross-device link")):
        writer.link_binary(orphan_sha, "parts/LMP-0001.stl")
    two_days_ago = datetime.now(UTC).timestamp() - 2 * 24 * 60 * 60
    os.utime(layout.object_file(orphan_sha), (two_days_ago, two_days_ago))
    return orphan_sha


def _collection_codes(outcome: SealOutcome) -> list[str]:
    return [finding.code for finding in outcome.findings if finding.code.startswith("objects.")]


def test_cleanup_collects_despite_a_staging_folder_whose_job_the_journal_shows_failed(
    layout: ProjectLayout, pids: Pids
) -> None:
    """FR-022, FR-068: the seal asks the job service's journal, not the folder: a job that ended `failed` without
    `build.json` runs no more, even while its service still runs, so its leftover folder doesn't defer the
    collection, which removes the old orphan and refreshes `objects_index`."""
    orphan_sha = _abandoned_build_with_a_copy_of_an_old_orphan(layout, "job-0")
    _journal_row(layout, pids, "job-0", "failed", owner_runs=True)
    _build(layout, "job-1", minute=1)

    outcome = _sealed(seal.seal(layout))

    assert _collection_codes(outcome) == []
    assert not layout.object_file(orphan_sha).exists()
    assert _objects_index(layout) == [STL_SHA]
    assert sorted(path.name for path in layout.staging.iterdir()) == ["job-0"]


def test_cleanup_collects_despite_a_staging_folder_whose_job_owner_and_supervisor_are_gone(
    layout: ProjectLayout, pids: Pids
) -> None:
    """FR-022, FR-068: a job the journal still shows `running`, whose owner and recorded supervisor both ended, has
    ended: its folder doesn't defer the collection."""
    orphan_sha = _abandoned_build_with_a_copy_of_an_old_orphan(layout, "job-0")
    _journal_row(layout, pids, "job-0", "running", owner_runs=False)
    _build(layout, "job-1", minute=1)

    outcome = _sealed(seal.seal(layout))

    assert _collection_codes(outcome) == []
    assert not layout.object_file(orphan_sha).exists()


def test_cleanup_defers_the_collection_while_the_journal_shows_the_job_of_a_staging_folder_running(
    layout: ProjectLayout, pids: Pids
) -> None:
    """FR-068: a job whose journal row is `running` with an owner that runs is live, so the seal doesn't collect
    and the object it copied stays."""
    orphan_sha = _abandoned_build_with_a_copy_of_an_old_orphan(layout, "job-0")
    _journal_row(layout, pids, "job-0", "running", owner_runs=True)
    _build(layout, "job-1", minute=1)

    outcome = _sealed(seal.seal(layout))

    assert _collection_codes(outcome) == ["objects.collection_deferred"]
    assert layout.object_file(orphan_sha).is_file()


@pytest.fixture
def live_supervisor(tmp_path: Path) -> Iterator[dict[str, Any]]:
    """A real job supervisor that still runs its command: the `process` a row records, as the job service starts
    one. Stopped at the end whatever the test did."""
    supervisor = SupervisedProcess(
        [sys.executable, "-c", "import time; time.sleep(600)"],
        cwd=tmp_path,
        env=os.environ,
        output=None,
        grace_seconds=1,
    )
    try:
        yield {"pid": supervisor.identity.pid, "identity": supervisor.identity.identity}
    finally:
        supervisor.terminate()


def _final_row(
    layout: ProjectLayout, pids: Pids, job_id: str, process: dict[str, Any] | None = None, **changes: Any
) -> None:
    """Commit a `running` row for `job_id` whose owner ended, its supervisor `process` (one that ended when None),
    then the final row `changes` make of it, through the job service's own journal: a row recovery or a failed
    launch left."""
    recorded = {} if process is None else {"process": process}
    running = journal_row(layout.root, pids, job_id, **recorded)
    journal = JobJournal(JobsDatabaseFile(layout.root))
    try:
        journal.write(
            JobJournalEntry.model_validate(running | {"finishedAt": running["startedAt"], **changes})
        )
    finally:
        journal.close()


@pytest.mark.parametrize(
    "ended",
    [
        {"status": "interrupted", "error": INTERRUPTED_ERROR},
        {"status": "failed", "error": LAUNCH_FAILED},
    ],
    ids=["interrupted", "launch_failed"],
)
def test_cleanup_defers_the_collection_while_the_supervisor_of_a_final_row_still_runs(
    layout: ProjectLayout, pids: Pids, live_supervisor: dict[str, Any], ended: dict[str, str]
) -> None:
    """Review r1 of #608, P2: recovery writes `interrupted` once the owner is gone, while its supervisor may still
    run and end the job's group, and a failed launch may not have stopped its work. Either final row, whose recorded
    supervisor still runs, is no proof that the build stopped, so the seal doesn't collect the old object it copied
    and has not yet named in `build.json`."""
    orphan_sha = _abandoned_build_with_a_copy_of_an_old_orphan(layout, "job-0")
    _final_row(layout, pids, "job-0", process=live_supervisor, **ended)
    _build(layout, "job-1", minute=1)

    outcome = _sealed(seal.seal(layout))

    assert _collection_codes(outcome) == ["objects.collection_deferred"]
    assert layout.object_file(orphan_sha).is_file()


@pytest.mark.parametrize("supervisor", ["unrecorded", "of_another_host"])
def test_cleanup_defers_the_collection_for_an_interrupted_row_whose_supervisor_cant_be_confirmed_gone(
    layout: ProjectLayout, pids: Pids, supervisor: str
) -> None:
    """An `interrupted` row whose owner died before it recorded the supervisor, or whose supervisor runs on another
    host and can't be checked from here, may still have a build running: the seal defers the collection."""
    orphan_sha = _abandoned_build_with_a_copy_of_an_old_orphan(layout, "job-0")
    if supervisor == "unrecorded":
        row = journal_row(layout.root, pids, "job-0", status="queued")
        row |= {"finishedAt": row["createdAt"]}
    else:
        row = journal_row(layout.root, pids, "job-0", host="another-host.invalid")
        row |= {"finishedAt": row["startedAt"]}
    journal = JobJournal(JobsDatabaseFile(layout.root))
    try:
        journal.write(
            JobJournalEntry.model_validate(row | {"status": "interrupted", "error": INTERRUPTED_ERROR})
        )
    finally:
        journal.close()
    _build(layout, "job-1", minute=1)

    outcome = _sealed(seal.seal(layout))

    assert _collection_codes(outcome) == ["objects.collection_deferred"]
    assert layout.object_file(orphan_sha).is_file()


def test_cleanup_collects_despite_an_interrupted_row_whose_supervisor_is_gone(
    layout: ProjectLayout, pids: Pids
) -> None:
    """FR-022, FR-068: an `interrupted` row whose recorded supervisor ended is a job that runs no more."""
    orphan_sha = _abandoned_build_with_a_copy_of_an_old_orphan(layout, "job-0")
    _final_row(layout, pids, "job-0", status="interrupted", error=INTERRUPTED_ERROR)
    _build(layout, "job-1", minute=1)

    outcome = _sealed(seal.seal(layout))

    assert _collection_codes(outcome) == []
    assert not layout.object_file(orphan_sha).exists()


def test_cleanup_resets_a_damaged_journal_under_the_seals_own_lock(
    layout: ProjectLayout, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Review r1 of #608, P2: the journal is opened under the seal's project lock, so a confirmed reset of a damaged
    database runs under that lock rather than waiting on it until it times out. The fresh journal has no row of the
    folder's job, so the collection is still deferred."""
    orphan_sha = _abandoned_build_with_a_copy_of_an_old_orphan(layout, "job-0")
    _build(layout, "job-1", minute=1)
    monkeypatch.setattr(lock_module, "LOCK_WAIT_SECONDS", 0.2)
    incomplete = cleanup._incomplete_jobs

    def torn_then_listed(layout: ProjectLayout) -> list[str]:
        (layout.machine / "jobs.sqlite").write_bytes(b"not a database, torn mid-write " * 64)
        return incomplete(layout)

    with mock.patch.object(cleanup, "_incomplete_jobs", torn_then_listed):
        outcome = _sealed(seal.seal(layout))

    assert _collection_codes(outcome) == ["objects.collection_deferred"]
    assert layout.object_file(orphan_sha).is_file()
    assert [
        entry.name for entry in layout.machine.iterdir() if entry.name.startswith("jobs.sqlite.corrupt-")
    ]


def test_cleanup_defers_the_collection_when_the_journal_is_unavailable(layout: ProjectLayout) -> None:
    """FR-068, fail closed: with no journal to ask, a staging folder without `build.json` counts as running."""
    orphan_sha = _abandoned_build_with_a_copy_of_an_old_orphan(layout, "job-0")
    _build(layout, "job-1", minute=1)

    with mock.patch.object(
        cleanup.JobsDatabaseFile, "connect", side_effect=JournalUnavailable(JournalOffReason.cannot_open)
    ):
        outcome = _sealed(seal.seal(layout))

    assert [
        (f.code, f.severity.value, f.message) for f in outcome.findings if f.code.startswith("objects.")
    ] == [("objects.collection_deferred", "info", "Garbage collection deferred: a job is running (job-0).")]
    assert layout.object_file(orphan_sha).is_file()


def test_cleanup_reports_an_index_refresh_failure_as_a_collection_warning_and_the_seal_succeeds(
    layout: ProjectLayout,
) -> None:
    """FR-068: the collection removed an object and then couldn't rewrite `objects_index`; that is a warning."""
    orphan_sha = _old_orphan(layout)
    _build(layout, "job-1")

    with mock.patch(
        "benchhand_core.storage.collection._write_index",
        side_effect=sqlite3.OperationalError("disk I/O error"),
    ):
        outcome = _sealed(seal.seal(layout))

    assert not layout.object_file(orphan_sha).exists()
    assert [
        (f.code, f.severity.value, f.message) for f in outcome.findings if f.code.startswith("objects.")
    ] == [
        (
            "objects.collection_failed",
            "warning",
            "Garbage collection couldn't refresh objects_index (OperationalError); it lists what it listed before.",
        )
    ]
    assert outcome.staging_removed == ("job-1",)


def test_seal_findings_keep_two_of_one_code_and_path_whose_messages_differ() -> None:
    """Only an exact repeat is dropped: the same code, subject and path with another message is another failure."""
    locked, timed_out, again = (
        Finding.model_validate(
            {
                "code": "state.unavailable",
                "severity": "info",
                "path": ".benchhand/state.sqlite",
                "message": message,
            }
        )
        for message in ("the database is locked", "the integrity check timed out", "the database is locked")
    )

    assert seal._once((locked, timed_out, again)) == (locked, timed_out)


def test_cleanup_reports_a_collection_failure_as_a_warning_and_the_seal_succeeds(
    layout: ProjectLayout,
) -> None:
    """FR-068: a failed collection is reported, not raised."""
    _build(layout, "job-1")

    with mock.patch.object(cleanup, "collect", side_effect=OSError(errno.EIO, "I/O error")):
        outcome = _sealed(seal.seal(layout))

    assert _warnings(outcome) == [("objects.collection_failed", "warning")]
    assert outcome.staging_removed == ("job-1",)
    assert not layout.staged_build("job-1").exists()


def test_cleanup_reports_a_staging_failure_as_its_own_warning_apart_from_a_collection_failure(
    layout: ProjectLayout,
) -> None:
    """FR-060: `storage.cleanup_failed` and the collection's warning are two findings, and the seal succeeds."""
    _build(layout, "job-1")
    real_rename = os.rename

    def broken_rename(source: Path, target: Path) -> None:
        if Path(source) == layout.staged_build("job-1"):
            raise OSError(errno.EIO, "I/O error")
        real_rename(source, target)

    with (
        mock.patch.object(cleanup.os, "rename", broken_rename),
        mock.patch.object(cleanup, "collect", side_effect=OSError(errno.EIO, "I/O error")),
    ):
        outcome = _sealed(seal.seal(layout))

    assert _warnings(outcome) == [
        ("storage.cleanup_failed", "warning"),
        ("objects.collection_failed", "warning"),
    ]
    assert outcome.staging_removed == ()
    assert layout.staged_build("job-1").is_dir()
    assert [path.name for path in layout.sealed_version("v1").iterdir() if path.name == "manifest.json"] == [
        "manifest.json"
    ]


def test_cleanup_failure_leaves_the_intent_when_the_claim_cannot_be_synced(layout: ProjectLayout) -> None:
    """FR-060: with the claim not durable, the intent stays, and so does every build."""
    _build(layout, "job-1")
    intent = layout.seal_intent("job-1")  # step 8 writes it

    with mock.patch.object(cleanup, "sync_file", side_effect=OSError(errno.EIO, "I/O error")):
        outcome = _sealed(seal.seal(layout))

    assert _warnings(outcome) == [("storage.cleanup_failed", "warning")]
    assert json.loads(intent.read_bytes())["version"] == "v1"
    assert outcome.staging_removed == ()
