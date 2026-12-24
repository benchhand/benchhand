# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The jobs journal's SQLite rules on `.benchhand/jobs.sqlite` (design-v8.7 §13 `jobs/`, §19 INV-8; M3.7, bead
bhn-ni4ib.8), ported from spec 003's state database cases in `tests/storage/test_state.py`.

Each test opens the real file through `JobsDatabaseFile` and the journal, or through the job service when the rule
is that jobs still run."""

from __future__ import annotations

import os
import sqlite3
from collections.abc import Iterator
from contextlib import closing
from pathlib import Path

import pytest
from benchhand_contracts.models.jobs.job_schema import JobStatus
from benchhand_core.jobs import JobService, JobSpec
from benchhand_core.jobs.database import JOURNAL_RESET, JobsDatabaseFile
from benchhand_core.jobs.identity import process_identity
from benchhand_core.jobs.journal import JobJournal, JournalBusy, JournalOffReason
from benchhand_core.storage import lock as lock_module
from benchhand_core.storage.lock import hold_folder_lock
from job_support import STARTUP_SECONDS, folder_lock, python, queued_entry, unkeyed, wait_until

TORN = b"not a database, torn mid-write " * 64


def database(project: Path) -> Path:
    return project / ".benchhand" / "jobs.sqlite"


def opened(project: Path, *, locked: bool = True) -> JobJournal:
    journal = JobJournal(JobsDatabaseFile(project, project_lock=folder_lock(project) if locked else None))
    journal.open()
    return journal


def insert(journal: JobJournal, project: Path, job_id: str) -> None:
    owner = {"pid": os.getpid(), "identity": process_identity(os.getpid())}
    with journal.start() as start:
        start.insert_queued(queued_entry(project, job_id, owner))


def job_ids(project: Path, name: str = "jobs.sqlite") -> list[str]:
    with closing(sqlite3.connect(project / ".benchhand" / name)) as connection:
        return [job_id for (job_id,) in connection.execute("SELECT job_id FROM jobs ORDER BY job_id")]


def kept_copies(project: Path) -> list[str]:
    return sorted(path.name for path in (project / ".benchhand").iterdir() if ".corrupt-" in path.name)


@pytest.fixture
def journal(project: Path) -> Iterator[JobJournal]:
    with closing(opened(project)) as journal:
        yield journal


def test_jobs_sqlite_opens_in_wal_mode_with_the_jobs_table(journal: JobJournal, project: Path) -> None:
    insert(journal, project, "job000000001")
    with closing(sqlite3.connect(database(project))) as connection:
        assert connection.execute("PRAGMA journal_mode").fetchone() == ("wal",)
        tables = connection.execute("SELECT name FROM sqlite_schema WHERE type = 'table'").fetchall()
    assert tables == [("jobs",)]
    assert job_ids(project) == ["job000000001"]
    assert not (project / ".benchhand" / "state.sqlite").exists()


def test_a_schema_change_keeps_the_jobs_table_and_its_rows(project: Path) -> None:
    """A `jobs` table defined otherwise is never dropped or altered: the journal is off with `schema_mismatch`, and
    the file holds the same statements and rows as before."""
    database(project).parent.mkdir()
    with closing(sqlite3.connect(database(project))) as connection, connection:
        connection.execute("CREATE TABLE jobs (job_id TEXT PRIMARY KEY, record TEXT)")
        connection.execute("INSERT INTO jobs VALUES ('job000000001', 'an older journal')")
    with closing(opened(project)) as journal:
        assert journal.off_reason is JournalOffReason.schema_mismatch
    with closing(sqlite3.connect(database(project))) as connection:
        assert connection.execute("SELECT sql FROM sqlite_schema WHERE name = 'jobs'").fetchone() == (
            "CREATE TABLE jobs (job_id TEXT PRIMARY KEY, record TEXT)",
        )
        assert connection.execute("SELECT * FROM jobs").fetchall() == [("job000000001", "an older journal")]
    assert kept_copies(project) == []


def test_a_torn_file_is_moved_aside_under_the_project_lock_and_a_fresh_journal_starts(
    project: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """While another step holds the project lock past its bound the torn file stays where it is and the journal is
    busy, not off; once the lock is free it is moved aside, kept byte for byte, and a fresh journal takes rows."""
    database(project).parent.mkdir()
    database(project).write_bytes(TORN)
    monkeypatch.setattr(lock_module, "LOCK_WAIT_SECONDS", 0.2)
    with hold_folder_lock(project), pytest.raises(JournalBusy):
        JobsDatabaseFile(project, project_lock=folder_lock(project)).connect(100)
    assert database(project).read_bytes() == TORN
    with closing(opened(project)) as journal:
        assert journal.available
        insert(journal, project, "job000000001")
        [finding] = journal.take_findings()
    [kept] = kept_copies(project)
    assert (project / ".benchhand" / kept).read_bytes() == TORN
    assert (finding.code, finding.path) == (JOURNAL_RESET, ".benchhand/jobs.sqlite")
    assert job_ids(project) == ["job000000001"]


def test_a_corrupt_file_is_moved_aside_with_its_sidecars_and_its_lost_jobs_are_reported(
    project: Path,
) -> None:
    """A file SQLite reads as a database but whose pages are damaged fails its `quick_check`: it is moved aside
    with its WAL and shared-memory files under one kept name, `jobs.journal_reset` names the copy that keeps whatever
    jobs it held, and the fresh journal starts empty."""
    with closing(opened(project)) as journal:
        for number in range(40):
            insert(journal, project, f"job{number:09d}")
    with closing(sqlite3.connect(database(project))) as connection:
        connection.execute("PRAGMA wal_checkpoint(TRUNCATE)")
    fd = os.open(database(project), os.O_RDWR)
    try:
        os.pwrite(fd, b"\xff" * 8192, 4096)  # the second page onwards: the table's pages, not the header
    finally:
        os.close(fd)
    (project / ".benchhand" / "jobs.sqlite-wal").write_bytes(b"")
    with closing(opened(project)) as journal:
        assert journal.available
        [finding] = journal.take_findings()
        assert journal.read("job000000001") is None
    kept = kept_copies(project)
    assert kept[0].startswith("jobs.sqlite.corrupt-")
    assert kept == [kept[0], f"{kept[0]}-shm", f"{kept[0]}-wal"]
    assert finding.code == JOURNAL_RESET
    assert (
        finding.message
        == f"The jobs in .benchhand/jobs.sqlite couldn't be checked; {kept[0]} keeps whatever it held."
    )
    assert job_ids(project) == []


def test_sidecars_a_cut_short_move_left_behind_join_their_kept_copy(project: Path) -> None:
    """A kill between the database's rename and its WAL's leaves the WAL without its database: the next open moves
    it after the kept copy that lacks it, so that copy is whole again, and starts a fresh journal."""
    folder = project / ".benchhand"
    folder.mkdir()
    (folder / "jobs.sqlite.corrupt-20261201T000000Z").write_bytes(TORN)
    (folder / "jobs.sqlite-wal").write_bytes(b"the kept copy's WAL")
    with closing(opened(project)) as journal:
        assert journal.available
        insert(journal, project, "job000000001")
    assert (folder / "jobs.sqlite.corrupt-20261201T000000Z-wal").read_bytes() == b"the kept copy's WAL"
    assert kept_copies(project) == [
        "jobs.sqlite.corrupt-20261201T000000Z",
        "jobs.sqlite.corrupt-20261201T000000Z-wal",
    ]
    assert job_ids(project) == ["job000000001"]


def test_with_no_project_lock_to_take_a_torn_file_turns_the_journal_off_and_stays(project: Path) -> None:
    database(project).parent.mkdir()
    database(project).write_bytes(TORN)
    with closing(opened(project, locked=False)) as journal:
        assert journal.off_reason is JournalOffReason.torn
    assert database(project).read_bytes() == TORN
    assert kept_copies(project) == []


def _read_only(project: Path, tmp_path: Path) -> None:
    with closing(opened(project)):
        pass
    database(project).chmod(0o444)


def _unsafe(project: Path, tmp_path: Path) -> None:
    database(project).parent.mkdir()
    (tmp_path / "elsewhere.sqlite").write_bytes(b"")
    database(project).symlink_to(tmp_path / "elsewhere.sqlite")


def _schema_mismatch(project: Path, tmp_path: Path) -> None:
    database(project).parent.mkdir()
    with closing(sqlite3.connect(database(project))) as connection:
        connection.execute("CREATE TABLE jobs (job_id TEXT PRIMARY KEY)")


@pytest.mark.skipif(os.geteuid() == 0, reason="root writes a read-only file")
@pytest.mark.parametrize(
    ("make", "reason"),
    [
        (_read_only, JournalOffReason.read_only),
        (_unsafe, JournalOffReason.unsafe_file),
        (_schema_mismatch, JournalOffReason.schema_mismatch),
    ],
    ids=["read-only", "unsafe", "schema-mismatch"],
)
def test_a_journal_turned_off_for_the_session_keeps_its_reason_and_jobs_still_run(
    project: Path, tmp_path: Path, make: object, reason: JournalOffReason
) -> None:
    make(project, tmp_path)  # type: ignore[operator]
    with JobService(project, grace_seconds=0.2, project_lock=folder_lock(project)) as service:
        assert service.start_report.journal_off_reason is reason
        handle = service.start(unkeyed(JobSpec("kernel/build", python("pass"))))
        assert wait_until(
            lambda: service.status(handle.job_id).status is JobStatus.succeeded, STARTUP_SECONDS
        )
        assert service.journal_off_reason is reason


@pytest.mark.parametrize("suffix", ["", "-wal", "-shm", "-journal"])
def test_a_database_entry_that_links_out_of_the_machine_folder_is_refused(
    project: Path, tmp_path: Path, suffix: str
) -> None:
    """`jobs.sqlite` and each sidecar must be a regular file inside `.benchhand/`: a link to a file elsewhere turns
    the journal off as `unsafe_file` before SQLite opens anything, and the file it leads to is left as it was."""
    database(project).parent.mkdir()
    outside = tmp_path / f"outside{suffix}"
    outside.write_bytes(b"someone else's file")
    Path(f"{database(project)}{suffix}").symlink_to(outside)
    with closing(opened(project)) as journal:
        assert journal.off_reason is JournalOffReason.unsafe_file
    assert outside.read_bytes() == b"someone else's file"


def test_a_linked_machine_folder_is_refused(project: Path, tmp_path: Path) -> None:
    outside = tmp_path / "outside"
    outside.mkdir()
    (project / ".benchhand").symlink_to(outside)
    with closing(opened(project)) as journal:
        assert journal.off_reason is JournalOffReason.unsafe_file
    assert list(outside.iterdir()) == []
