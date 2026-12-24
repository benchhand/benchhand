# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The jobs journal's SQLite rules on `.benchhand/jobs.sqlite` (design-v8.7 §13 `jobs/`, §19 INV-8; M3.7, bead
bhn-ni4ib.8), ported from spec 003's state database cases in `tests/storage/test_state.py`.

Each test opens the real file through `JobsDatabaseFile` and the journal, or through the job service when the rule
is that jobs still run."""

from __future__ import annotations

import errno
import os
import sqlite3
import subprocess
import sys
import threading
from collections.abc import Iterator
from contextlib import closing
from functools import partial
from pathlib import Path
from typing import Any

import pytest
from benchhand_contracts import Finding
from benchhand_contracts.models.jobs.job_schema import JobSettings, JobStatus
from benchhand_core.jobs import JobService, JobSpec, JobStart
from benchhand_core.jobs import database as database_module
from benchhand_core.jobs import process as process_module
from benchhand_core.jobs import service as service_module
from benchhand_core.jobs.database import JOBS_STATEMENTS, JOURNAL_RESET, JobsDatabaseFile
from benchhand_core.jobs.finalise import FINISHED_STATUSES
from benchhand_core.jobs.identity import process_identity
from benchhand_core.jobs.journal import JobJournal, JournalBusy, JournalOffReason, JournalUnavailable
from benchhand_core.storage import lock as lock_module
from benchhand_core.storage.lock import hold_folder_lock
from job_support import EMPTY_RESULT, STARTUP_SECONDS, folder_lock, python, queued_entry, unkeyed, wait_until
from pydantic import JsonValue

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
    assert sorted(tables) == [("job_admissions",), ("jobs",)]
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


# PR #1137 review r1: the handoff from spec 003's state database, the open gate, and the reset's preservation rules.

KEY = "build:LMP-0003"


class _StateDatabaseJournal:
    """The journal's database as the build before M3.7 kept it: the `jobs` table of spec 003's
    `.benchhand/state.sqlite`, in WAL mode beside another table of that database. Each connection closes without a
    checkpoint, as a killed server's does, so what it commits stays in the WAL. (The real build's file, from a server
    killed after a keyed job, was handed over the same way in the PR's verification.)"""

    def __init__(self, project_root: Path, *, project_lock: object = None) -> None:
        self._path = project_root / ".benchhand" / "state.sqlite"

    def take_findings(self) -> tuple[Finding, ...]:
        return ()

    def connect(self, wait_ms: int) -> sqlite3.Connection:
        self._path.parent.mkdir(exist_ok=True)
        connection = sqlite3.connect(
            self._path, timeout=wait_ms / 1000, isolation_level=None, check_same_thread=False
        )
        connection.setconfig(sqlite3.SQLITE_DBCONFIG_NO_CKPT_ON_CLOSE, True)
        connection.execute("PRAGMA journal_mode=WAL")
        if not connection.execute("SELECT 1 FROM sqlite_schema WHERE name = 'jobs'").fetchone():
            for statement in (*JOBS_STATEMENTS, "CREATE TABLE object_uses (object TEXT, user TEXT)"):
                connection.execute(statement)
        connection.execute("PRAGMA synchronous=FULL")
        return connection


def _keyed() -> JobStart:
    call: dict[str, JsonValue] = {
        "kind": "kernel/build",
        "arguments": {"version": "LMP-0003"},
        "idempotency_key": KEY,
    }
    return JobStart("jobs.start", call, JobSpec("kernel/build", python("pass")), finaliser=EMPTY_RESULT)


def _finished(service: JobService, job_id: str) -> JobStatus:
    assert wait_until(lambda: service.status(job_id).status in FINISHED_STATUSES, STARTUP_SECONDS)
    return service.status(job_id).status


def _state_files(project: Path) -> dict[str, bytes]:
    """The state database and its WAL, byte for byte; its `-shm` is SQLite's index of the WAL, which every reader
    writes."""
    return {
        name: (project / ".benchhand" / name).read_bytes() for name in ("state.sqlite", "state.sqlite-wal")
    }


def _answers(project: Path) -> tuple[str, str, JsonValue, int]:
    """What a service of this build answers about the key: the job a keyed start replays, its status, its kept
    result, and how many workers it spawned."""
    spawned: list[object] = []
    real = process_module.SupervisedProcess

    def counted(*args: Any, **kwargs: Any) -> object:
        spawned.append(1)
        return real(*args, **kwargs)

    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(process_module, "SupervisedProcess", counted)
        with JobService(project, grace_seconds=0.2, project_lock=folder_lock(project)) as service:
            handle = service.start(_keyed())
            kept = service.kept_result(handle.job_id).result
    return handle.job_id, handle.status.value, kept, len(spawned)


def test_jobs_the_state_database_holds_in_its_wal_are_handed_over_once_and_a_keyed_retry_replays_them(
    project: Path, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """Review r1 P1: a keyed job finished by the build before M3.7, committed only to `state.sqlite`'s WAL, is
    still the job its key names once the journal is `jobs.sqlite`. Its original id returns the kept result, a retry
    of the key replays that id without launching, a second reopen answers the same, and `state.sqlite` and its WAL
    keep every byte."""
    with monkeypatch.context() as base:
        base.setattr(service_module, "JobsDatabaseFile", _StateDatabaseJournal)
        with JobService(project, grace_seconds=0.2) as old:
            first = old.start(_keyed())
            assert _finished(old, first.job_id) is JobStatus.succeeded
            kept = old.kept_result(first.job_id).result
    machine = project / ".benchhand"
    alone = tmp_path / "alone.sqlite"
    alone.write_bytes((machine / "state.sqlite").read_bytes())
    with closing(sqlite3.connect(alone)) as connection:
        assert connection.execute("SELECT count(*) FROM sqlite_schema WHERE name = 'jobs'").fetchone() == (0,)
    assert (machine / "state.sqlite-wal").stat().st_size > 0
    before = _state_files(project)

    assert _answers(project) == (first.job_id, "succeeded", kept, 0)
    assert _answers(project) == (first.job_id, "succeeded", kept, 0)
    with closing(sqlite3.connect(database(project))) as connection:
        assert connection.execute("SELECT job_id, claim_key FROM jobs").fetchall() == [(first.job_id, KEY)]
        tables = connection.execute("SELECT name FROM sqlite_schema WHERE type = 'table'").fetchall()
        assert sorted(tables) == [("job_admissions",), ("jobs",)]
        # A handed-off row has no admission order: it counts as admitted before every row that has one.
        assert connection.execute("SELECT count(*) FROM job_admissions").fetchone() == (0,)
        assert connection.execute("PRAGMA user_version").fetchone() == (2,)
    assert _state_files(project) == before


class _Killed(BaseException):
    """A kill, as the process sees it: nothing after it runs."""


def test_a_handoff_cut_short_before_its_commit_is_made_again(
    project: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A kill inside the handoff's transaction leaves neither the rows nor the mark: the next open hands off
    again."""
    with monkeypatch.context() as base:
        base.setattr(service_module, "JobsDatabaseFile", _StateDatabaseJournal)
        with JobService(project, grace_seconds=0.2) as old:
            first = old.start(_keyed())
            assert _finished(old, first.job_id) is JobStatus.succeeded
    from benchhand_core.jobs import handoff as handoff_module  # noqa: PLC0415 - the module M3.7's fix adds

    real = handoff_module.LegacyJobs.copy_into

    def killed(self: handoff_module.LegacyJobs, jobs: sqlite3.Connection, registered: list[str]) -> None:
        real(self, jobs, registered)
        raise _Killed  # the process stops before the COMMIT

    with monkeypatch.context() as cut:
        cut.setattr(handoff_module.LegacyJobs, "copy_into", killed)
        with pytest.raises(_Killed):
            JobsDatabaseFile(project, project_lock=folder_lock(project)).connect(1000)
    with closing(sqlite3.connect(database(project))) as connection:
        assert connection.execute("SELECT count(*) FROM sqlite_schema").fetchone() == (0,)
        assert connection.execute("PRAGMA user_version").fetchone() == (0,)
    with closing(opened(project)) as journal:
        assert journal.read(first.job_id) is not None
    assert job_ids(project) == [first.job_id]


def _opener_paused_after_its_checks(
    monkeypatch: pytest.MonkeyPatch, checked: threading.Event, resume: threading.Event
) -> None:
    real = database_module._present

    def present(folder: Path) -> dict[str, bool]:
        found = real(folder)
        if threading.current_thread().name == "opener" and not checked.is_set():
            checked.set()
            assert resume.wait(30)
        return found

    monkeypatch.setattr(database_module, "_present", present)


def _reset_paused_after_the_main_rename(
    monkeypatch: pytest.MonkeyPatch, renamed: threading.Event, resume: threading.Event
) -> None:
    real = database_module._rename_new

    def rename(source: Path, target: Path) -> None:
        real(source, target)
        if threading.current_thread().name == "reset" and Path(source).name == "jobs.sqlite":
            renamed.set()
            assert resume.wait(30)

    monkeypatch.setattr(database_module, "_rename_new", rename)


def test_an_opener_past_its_checks_keeps_a_reset_out_of_the_rename_window(
    project: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Review r1 P1: an opener that has checked the names and not yet opened the file holds the open gate, so a
    reset waits for it, then is busy, and no fresh `jobs.sqlite` is ever made beside the damaged file's WAL while a
    move is half done. The opener then resets the file itself, its WAL kept with it."""
    folder = project / ".benchhand"
    folder.mkdir()
    (folder / "jobs.sqlite").write_bytes(TORN)
    (folder / "jobs.sqlite-wal").write_bytes(b"the damaged file's WAL")
    monkeypatch.setattr(lock_module, "LOCK_WAIT_SECONDS", 0.5)
    checked, resume_opener = threading.Event(), threading.Event()
    renamed, resume_reset = threading.Event(), threading.Event()
    _opener_paused_after_its_checks(monkeypatch, checked, resume_opener)
    _reset_paused_after_the_main_rename(monkeypatch, renamed, resume_reset)
    outcomes: dict[str, object] = {}

    def connect(name: str, wait_ms: int) -> None:
        try:
            outcomes[name] = JobsDatabaseFile(project, project_lock=folder_lock(project)).connect(wait_ms)
        except Exception as error:  # noqa: BLE001 - every outcome is asserted below
            outcomes[name] = error

    opener = threading.Thread(target=connect, args=("opener", 5000), name="opener")
    reset = threading.Thread(target=connect, args=("reset", 300), name="reset")
    opener.start()
    assert checked.wait(30)
    reset.start()
    try:
        assert wait_until(lambda: renamed.is_set() or not reset.is_alive(), 30)
        resume_opener.set()
        opener.join(30)
        fresh_beside_the_wal = renamed.is_set() and reset.is_alive() and database(project).exists()
    finally:
        resume_opener.set()
        resume_reset.set()
        opener.join(30)
        reset.join(30)
    assert not fresh_beside_the_wal
    assert isinstance(outcomes["reset"], JournalBusy)
    connection = outcomes["opener"]
    assert isinstance(connection, sqlite3.Connection)
    connection.close()
    kept = kept_copies(project)[0]
    assert set(kept_copies(project)) - {f"{kept}-shm"} == {kept, f"{kept}-wal"}
    assert (folder / kept).read_bytes() == TORN
    assert (folder / f"{kept}-wal").read_bytes() == b"the damaged file's WAL"


def _rows_and_a_bad_freelist(project: Path, count: int = 40) -> None:
    """`jobs.sqlite` holding `count` jobs, with a header freelist count its pages don't match: `quick_check`
    reports rows rather than raising, while every job still reads."""
    with closing(opened(project)) as journal:
        for number in range(count):
            insert(journal, project, f"job{number:09d}")
    data = bytearray(database(project).read_bytes())
    data[36:40] = (5).to_bytes(4, "big")  # the header's total freelist pages
    database(project).write_bytes(bytes(data))
    with closing(sqlite3.connect(database(project))) as connection:
        assert connection.execute("PRAGMA quick_check").fetchall() != [("ok",)]


READER = """
import sqlite3, sys
connection = sqlite3.connect(sys.argv[1], isolation_level=None)
connection.execute("BEGIN")
print(connection.execute("SELECT count(*) FROM jobs").fetchone()[0], flush=True)
sys.stdin.readline()
"""


def test_a_reset_leaves_a_file_another_process_reads_until_the_reader_closes(project: Path) -> None:
    """Review r1 P1: `BEGIN EXCLUSIVE` shuts out WAL writers only. A damaged file that another process holds a read
    transaction on is left in place, its inode and sidecars with it, and the journal is busy; once the reader
    closes, the next open moves it aside."""
    _rows_and_a_bad_freelist(project)
    before = database(project).stat().st_ino
    reader = subprocess.Popen(
        [sys.executable, "-c", READER, str(database(project))],
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        text=True,
    )
    try:
        assert reader.stdout is not None and reader.stdout.readline().strip() == "40"
        with pytest.raises(JournalBusy):
            JobsDatabaseFile(project, project_lock=folder_lock(project)).connect(300)
        assert database(project).stat().st_ino == before
        assert Path(f"{database(project)}-wal").exists() and Path(f"{database(project)}-shm").exists()
        assert kept_copies(project) == []
    finally:
        reader.communicate("\n", timeout=30)
    assert len(job_ids(project)) == 40
    JobsDatabaseFile(project, project_lock=folder_lock(project)).connect(300).close()
    assert kept_copies(project)[0].startswith("jobs.sqlite.corrupt-")
    assert database(project).stat().st_ino != before


def test_a_failed_check_whose_file_does_not_read_back_is_kept_not_reset(
    project: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Review r1 P1, ported from `tests/storage/test_state.py` (a read failure behind a failed check): SQLite reports
    some read failures as diagnostic rows, so a failed `quick_check` is damage only once the file reads back whole.
    An I/O error on that read leaves the original file and its jobs, and nothing is moved."""
    _rows_and_a_bad_freelist(project)
    before = database(project).stat().st_ino

    def failing(fd: int, size: int) -> bytes:
        raise OSError(errno.EIO, "injected read failure")

    monkeypatch.setattr(database_module.os, "read", failing)
    with closing(opened(project)) as journal:
        assert journal.off_reason is JournalOffReason.cannot_open
        assert journal.take_findings() == ()
    monkeypatch.undo()
    assert database(project).stat().st_ino == before
    assert len(job_ids(project)) == 40
    assert kept_copies(project) == []


def test_a_taken_kept_name_for_one_sidecar_moves_nothing(
    project: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Review r1 P1, ported from `tests/storage/test_state.py` (a taken kept name moves nothing): an earlier reset
    in the same second left only its `-wal` under the stamp this one would take. Every destination is checked
    before the first rename, so neither live file moves, and the earlier copy keeps its bytes."""
    folder = project / ".benchhand"
    folder.mkdir()
    (folder / "jobs.sqlite").write_bytes(b"live database")
    (folder / "jobs.sqlite-wal").write_bytes(b"live wal")
    (folder / "jobs.sqlite.corrupt-20261206T000000Z-wal").write_bytes(b"earlier copy's wal")
    before = {entry.name: entry.read_bytes() for entry in folder.iterdir()}

    class _Fixed(database_module.datetime):
        @classmethod
        def now(cls, tz: object = None) -> database_module.datetime:  # type: ignore[override]
            return database_module.datetime(2026, 12, 6, tzinfo=database_module.UTC)

    monkeypatch.setattr(database_module, "datetime", _Fixed)
    with pytest.raises(JournalUnavailable):
        database_module._move_aside(folder)
    assert {entry.name: entry.read_bytes() for entry in folder.iterdir()} == before


def _keyed_job_in_the_wal_alone(project: Path, tmp_path: Path) -> None:
    """`jobs.sqlite` with a keyed job committed to its WAL alone: the connection closes without the checkpoint that
    would copy it into the file."""
    JobsDatabaseFile(project, project_lock=folder_lock(project)).connect(1000).close()
    connection = sqlite3.connect(database(project), isolation_level=None)
    connection.setconfig(sqlite3.SQLITE_DBCONFIG_NO_CKPT_ON_CLOSE, True)
    connection.execute("INSERT INTO jobs VALUES ('job000000001', ?, 'queued', NULL, '{}')", (KEY,))
    connection.close()
    alone = tmp_path / "alone.sqlite"
    alone.write_bytes(database(project).read_bytes())
    with closing(sqlite3.connect(alone)) as copy:
        assert copy.execute("SELECT count(*) FROM jobs").fetchone() == (0,)


@pytest.mark.parametrize("cut_after", [1, 2], ids=["after-the-file", "after-the-wal"])
def test_the_end_of_a_reset_cut_short_reports_the_claims_its_kept_copy_holds(
    project: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, cut_after: int
) -> None:
    """Review r1 P1, ported from `tests/storage/test_state.py` (the next open finishes a move-aside cut short): a
    kill during a reset's renames leaves sidecars without their database. The next start moves them after the
    kept file, so the kept copy, read with its WAL, still answers the key committed only there, and its start
    report names that copy in `jobs.journal_reset`, never opening an empty journal in silence."""
    _keyed_job_in_the_wal_alone(project, tmp_path)
    folder = project / ".benchhand"
    real = database_module._rename_new
    renamed: list[str] = []

    def cut_short(source: Path, target: Path) -> None:
        if len(renamed) == cut_after:
            raise OSError(errno.EIO, "the process stopped here")
        renamed.append(Path(source).name)
        real(source, target)

    with monkeypatch.context() as patch:
        patch.setattr(database_module, "_rename_new", cut_short)
        with pytest.raises(JournalUnavailable):
            database_module._move_aside(folder)
    assert renamed == ["jobs.sqlite", "jobs.sqlite-wal"][:cut_after]
    with JobService(project, grace_seconds=0.2, project_lock=folder_lock(project)) as service:
        findings = service.start_report.findings
    [kept] = [name for name in kept_copies(project) if name.endswith("Z")]
    assert kept_copies(project) == [kept, f"{kept}-shm", f"{kept}-wal"]
    assert [(finding.code, finding.path) for finding in findings] == [
        (JOURNAL_RESET, ".benchhand/jobs.sqlite")
    ]
    assert (
        findings[0].message
        == f".benchhand/jobs.sqlite held jobs; the job journal lost them, and {kept} keeps them."
    )
    with closing(sqlite3.connect(f"file:{folder / kept}?mode=ro", uri=True)) as copy:
        assert copy.execute("SELECT claim_key FROM jobs").fetchall() == [(KEY,)]


# PR #1137 review r2: the handoff's decision outlives a reset, and a reset's intent outlives a kill.


def _handed_off_and_pruned(project: Path) -> tuple[str, str]:
    """A keyed job the build before M3.7 finished, handed off to `jobs.sqlite`, then pruned there by the row cap,
    well within the retention, by a later job's final write: the key's job id, and the job left."""
    with pytest.MonkeyPatch.context() as base:
        base.setattr(service_module, "JobsDatabaseFile", _StateDatabaseJournal)
        with JobService(project, grace_seconds=0.2) as old:
            first = old.start(_keyed())
            assert _finished(old, first.job_id) is JobStatus.succeeded
    with pytest.MonkeyPatch.context() as capped:
        capped.setattr(
            service_module, "JobJournal", partial(JobJournal, settings=JobSettings(journal_max_rows=1))
        )
        with JobService(project, grace_seconds=0.2, project_lock=folder_lock(project)) as service:
            assert service.status(first.job_id).status is JobStatus.succeeded
            later = service.start(unkeyed(JobSpec("kernel/build", python("pass"))))
            assert _finished(service, later.job_id) is JobStatus.succeeded
            assert wait_until(lambda: job_ids(project) == [later.job_id], STARTUP_SECONDS)
    return first.job_id, later.job_id


def test_a_reset_after_the_handoff_never_takes_a_pruned_claim_over_again(project: Path) -> None:
    """Review r2 P0: the handoff's decision is the marker beside the journal, which a reset leaves. A keyed job
    handed off from `state.sqlite` and pruned by the row cap stays retired after the journal is damaged and reset:
    a retry of its key starts a new job, never replays the pruned id or its success, and `state.sqlite` is
    unchanged."""
    pruned, _ = _handed_off_and_pruned(project)
    before = _state_files(project)
    database(project).write_bytes(TORN)

    with JobService(project, grace_seconds=0.2, project_lock=folder_lock(project)) as service:
        retried = service.start(_keyed())
        assert retried.job_id != pruned
        assert _finished(service, retried.job_id) is JobStatus.succeeded
        assert [finding.code for finding in service.start_report.findings] == [JOURNAL_RESET]
    assert pruned not in job_ids(project)
    assert _state_files(project) == before
    state = (project / ".benchhand" / "state.sqlite").stat()
    marker = (project / ".benchhand" / "jobs.handoff").read_text().split()
    assert marker[:2] == [str(state.st_dev), str(state.st_ino)]


def test_a_handoff_marker_that_can_t_be_read_takes_no_claim_over_and_is_reported(project: Path) -> None:
    """Review r2 P0: a marker that is there but can't be read may stand for a handoff whose jobs the journal has
    retired since, so a fresh journal takes none of `state.sqlite`'s jobs over: a retry of the key starts a new job,
    and the start report names the marker with `jobs.journal_reset`. The marker is left as it was."""
    with pytest.MonkeyPatch.context() as base:
        base.setattr(service_module, "JobsDatabaseFile", _StateDatabaseJournal)
        with JobService(project, grace_seconds=0.2) as old:
            first = old.start(_keyed())
            assert _finished(old, first.job_id) is JobStatus.succeeded
    marker = project / ".benchhand" / "jobs.handoff"
    marker.write_bytes(b"not a marker\n")

    with JobService(project, grace_seconds=0.2, project_lock=folder_lock(project)) as service:
        findings = service.start_report.findings
        retried = service.start(_keyed())
        assert retried.job_id != first.job_id
        assert _finished(service, retried.job_id) is JobStatus.succeeded
    assert [(finding.code, finding.path) for finding in findings] == [
        (JOURNAL_RESET, ".benchhand/jobs.handoff")
    ]
    assert marker.read_bytes() == b"not a marker\n"
    assert first.job_id not in job_ids(project)


# A reset in a child process, killed straight after its last rename: the damage is a failed check of a file that
# reads back whole, so the real reset path moves the file and each sidecar aside.
KILLED_AFTER_THE_LAST_RENAME = """
import os, sys
from pathlib import Path
from benchhand_core.jobs import database
from benchhand_core.storage.lock import hold_folder_lock

project = Path(sys.argv[1])
folder = project / ".benchhand"
names = [s for s in ("", "-wal", "-shm", "-journal") if (folder / ("jobs.sqlite" + s)).exists()]
real = database._rename_new
done = []

def rename(source, target):
    real(source, target)
    done.append(Path(source).name)
    if len(done) == len(names):
        os._exit(9)

def failed_check(connection):
    raise database._CheckFailed

database._rename_new = rename
database._quick_check = failed_check
database.JobsDatabaseFile(project, project_lock=lambda: hold_folder_lock(project)).connect(1000)
"""


def test_a_reset_killed_after_its_last_rename_still_reports_the_claims_its_kept_copy_holds(
    project: Path, tmp_path: Path
) -> None:
    """Review r2 P0: a reset killed after its last rename leaves no live sidecar and no journal, only the kept copy.
    Its intent, written before the first rename, sends the next start down the reset path: the kept copy, read with
    its WAL, answers the key committed only there, the start report names it in `jobs.journal_reset`, and only then
    is the intent removed, so the start after that reports nothing."""
    _keyed_job_in_the_wal_alone(project, tmp_path)
    folder = project / ".benchhand"
    child = subprocess.run(
        [sys.executable, "-c", KILLED_AFTER_THE_LAST_RENAME, str(project)],
        capture_output=True,
        text=True,
        timeout=120,
        check=False,
    )
    assert child.returncode == 9, child.stderr[-2000:]
    [kept] = [name for name in kept_copies(project) if name.endswith("Z")]
    assert sorted(path.name for path in folder.iterdir() if path.name.startswith("jobs.sqlite")) == [
        kept,
        f"{kept}-shm",
        f"{kept}-wal",
    ]

    with JobService(project, grace_seconds=0.2, project_lock=folder_lock(project)) as service:
        findings = service.start_report.findings
    assert [(finding.code, finding.message) for finding in findings] == [
        (
            JOURNAL_RESET,
            f".benchhand/jobs.sqlite held jobs; the job journal lost them, and {kept} keeps them.",
        )
    ]
    with closing(sqlite3.connect(f"file:{folder / kept}?mode=ro", uri=True)) as copy:
        assert copy.execute("SELECT claim_key FROM jobs").fetchall() == [(KEY,)]
    assert not (folder / "jobs.reset").exists()
    with JobService(project, grace_seconds=0.2, project_lock=folder_lock(project)) as service:
        assert service.start_report.findings == ()
