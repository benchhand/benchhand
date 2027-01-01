# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The job journal over spec 003's state database (spec 004 FR-003 to FR-010, FR-016, FR-018, FR-023,
FR-050; research R2, R3, R14, R15; critique C1, C5).

Each test opens the real SQLite file under the project's `.benchhand/`; a second connection plays another
server, or someone who changed the file by hand.
"""

from __future__ import annotations

import json
import os
import sqlite3
import time
from collections.abc import Iterator
from contextlib import closing
from datetime import UTC, datetime, timedelta
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from benchhand_contracts import Finding
from benchhand_contracts.models.jobs.job_schema import (
    JobJournalEntry,
    JobSettings,
    JobStatus,
    ProcessIdentity,
)
from benchhand_core.jobs import journal as journal_module
from benchhand_core.jobs.database import JobsDatabaseFile
from benchhand_core.jobs.journal import (
    JobJournal,
    JournalBusy,
    JournalOffReason,
    JournalUnavailable,
    JournalWrite,
    Pruning,
    RefusedWrite,
    RowRefused,
    RowRule,
    StartUndetermined,
    UnverifiableEntry,
)
from job_support import CONTRACT, folder_lock

KEY = "sweep:LMP-0003:7f1c"
OTHER_SERVER = ProcessIdentity(pid=1, identity="another server")


def queued(job_id: str = "job000000001", key: str | None = KEY, **changes: Any) -> JobJournalEntry:
    """The contract's first JobJournalEntry example as a queued start, with `changes` (wire names)."""
    example = json.loads(CONTRACT.read_text())["$defs"]["JobJournalEntry"]["examples"][0]
    fields = {
        **example,
        "jobId": job_id,
        "idempotencyKey": key,
        "status": "queued",
        "process": None,
        "resultPath": None,
        "resultSha256": None,
        "exitCode": None,
        "startedAt": None,
        "finishedAt": None,
        **changes,
    }
    return JobJournalEntry.model_validate(fields)


def ended(entry: JobJournalEntry, status: JobStatus, finished_at: str | None = None) -> JobJournalEntry:
    finished_at = finished_at or ago(timedelta(0))
    return entry.model_copy(update={"status": status, "finished_at": finished_at, "exit_code": 0})


def ago(age: timedelta) -> str:
    return (datetime.now(UTC) - age).strftime("%Y-%m-%dT%H:%M:%SZ")


def open_journal(project: Path, **settings: Any) -> JobJournal:
    journal = JobJournal(
        JobsDatabaseFile(project, project_lock=folder_lock(project)), JobSettings(**settings)
    )
    journal.open()
    return journal


@pytest.fixture
def journal(project: Path) -> Iterator[JobJournal]:
    opened = open_journal(project)
    yield opened
    opened.close()


def started(
    journal: JobJournal, entry: JobJournalEntry, move_claim_from: str | None = None
) -> JobJournalEntry:
    with journal.start() as start:
        start.insert_queued(entry, move_claim_from=move_claim_from)
    return journal.confirm_queued(entry.job_id, entry.owner)


def raw(project: Path) -> sqlite3.Connection:
    """Another connection to the file: another server, or a hand edit."""
    return sqlite3.connect(project / ".benchhand" / "jobs.sqlite", isolation_level=None)


def has_row(project: Path, job_id: str) -> bool:
    with closing(raw(project)) as connection:
        return connection.execute("SELECT 1 FROM jobs WHERE job_id = ?", (job_id,)).fetchone() is not None


def row(project: Path, job_id: str) -> tuple[Any, ...]:
    """The row's claim_key, status, finished_at and entry columns, as written."""
    with closing(raw(project)) as connection:
        found = connection.execute(
            "SELECT claim_key, status, finished_at, entry FROM jobs WHERE job_id = ?", (job_id,)
        ).fetchone()
    assert found is not None, f"no row of {job_id}"
    return found


def row_bytes(project: Path, job_id: str) -> tuple[Any, ...]:
    """Every column of the row as its bytes, which read even where they aren't UTF-8."""
    with closing(raw(project)) as connection:
        found = connection.execute(
            "SELECT CAST(job_id AS BLOB), CAST(claim_key AS BLOB), CAST(status AS BLOB),"
            " CAST(finished_at AS BLOB), CAST(entry AS BLOB) FROM jobs WHERE job_id = ?",
            (job_id,),
        ).fetchone()
    assert found is not None, f"no row of {job_id}"
    return found


class ConnectionOf:
    """A `JobsDatabase` over the prepared state file that opens its own connection, such as a shared-cache
    one, so a test can drive SQLite into an error the state database's connection never meets. `opened` holds the
    journal's connections."""

    def __init__(self, project: Path, *, query: str = "") -> None:
        self.project = project
        self.query = query
        self.opened: list[sqlite3.Connection] = []

    def take_findings(self) -> tuple[Finding, ...]:
        return ()

    def connect(self, wait_ms: int) -> sqlite3.Connection:
        JobsDatabaseFile(self.project).connect(wait_ms).close()
        path = self.project / ".benchhand" / "jobs.sqlite"
        connection = sqlite3.connect(
            f"file:{path}{self.query}", uri=True, timeout=wait_ms / 1000, isolation_level=None
        )
        self.opened.append(connection)
        return connection


def tamper(project: Path, job_id: str, column: str, value: Any) -> None:
    statements = {
        "entry": "UPDATE jobs SET entry = ? WHERE job_id = ?",
        "entry_text": "UPDATE jobs SET entry = CAST(? AS TEXT) WHERE job_id = ?",  # bytes kept as TEXT
        "status": "UPDATE jobs SET status = ? WHERE job_id = ?",
        "claim_key": "UPDATE jobs SET claim_key = ? WHERE job_id = ?",
    }
    with closing(raw(project)) as connection:
        connection.execute(statements[column], (value, job_id))


def test_a_committed_start_is_read_back_by_another_server(project: Path, journal: JobJournal) -> None:
    entry = queued()
    confirmed = started(journal, entry)
    assert confirmed == entry
    with closing(open_journal(project)) as other:
        assert other.read(entry.job_id) == entry
    assert row(project, entry.job_id)[:3] == (KEY, "queued", None)


def test_an_entry_that_fails_the_contract_is_refused_on_write(project: Path, journal: JobJournal) -> None:
    unbuilt = queued().model_copy(update={"host": ""})  # host is non-empty in the contract
    with pytest.raises(RowRefused) as refused, journal.start() as start:
        start.insert_queued(unbuilt)
    assert refused.value.rule is RowRule.valid_entry
    assert not has_row(project, unbuilt.job_id)
    entry = started(journal, queued())
    with pytest.raises(RowRefused) as refused:
        journal.write(entry.model_copy(update={"exit_code": 999}))  # exitCode is -255 to 255
    assert refused.value.rule is RowRule.valid_entry
    assert journal.read(entry.job_id) == entry


@pytest.mark.parametrize(
    ("column", "value", "rule"),
    [
        ("entry", '{"jobId": "job000000001"}', RowRule.valid_entry),
        ("entry", "not json", RowRule.valid_entry),
        ("status", "failed", RowRule.columns_agree),
        ("claim_key", "another-key", RowRule.columns_agree),
        ("entry_text", b'{"jobId": "\xff\xfe"}', RowRule.valid_entry),  # TEXT that isn't UTF-8
        ("entry", "[" * 100_000 + "]" * 100_000, RowRule.valid_entry),  # deeper than the parser recurses
    ],
)
def test_a_row_that_fails_a_read_rule_is_unverifiable_and_stays_as_written(
    project: Path, journal: JobJournal, column: str, value: str, rule: RowRule
) -> None:
    entry = started(journal, queued())
    tamper(project, entry.job_id, column, value)
    written = row_bytes(project, entry.job_id)
    assert journal.read(entry.job_id) == UnverifiableEntry(entry.job_id, rule)
    with pytest.raises(RowRefused) as refused:
        journal.write(entry.model_copy(update={"status": JobStatus.running}))
    assert refused.value.rule is RowRule.row_unverifiable
    assert row_bytes(project, entry.job_id) == written


def test_a_refusal_quotes_no_record_value_or_host_path(project: Path, journal: JobJournal) -> None:
    entry = started(journal, queued())
    tamper(project, entry.job_id, "entry", json.dumps({"logPath": str(project), "host": "secret-host"}))
    with pytest.raises(RowRefused) as refused:
        journal.write(entry)
    message = str(refused.value)
    assert str(project) not in message
    assert "secret-host" not in message


def test_a_write_whose_key_differs_from_the_rows_claim_is_refused(project: Path, journal: JobJournal) -> None:
    entry = started(journal, queued())
    with pytest.raises(RowRefused) as refused:
        journal.write(
            entry.model_copy(update={"status": JobStatus.running, "idempotency_key": "another-key"})
        )
    assert refused.value.rule is RowRule.columns_agree
    assert row(project, entry.job_id)[:2] == (KEY, "queued")


def test_a_second_claim_of_one_key_is_refused_by_the_unique_column(
    project: Path, journal: JobJournal
) -> None:
    first = started(journal, queued("job000000001"))
    with pytest.raises(RowRefused) as refused, journal.start() as start:
        start.insert_queued(queued("job000000002"))
    assert refused.value.rule is RowRule.one_live_claim
    assert not has_row(project, "job000000002")
    with journal.start() as start:
        assert start.claim_holder(KEY) == first


def test_after_a_claim_moves_the_old_row_keeps_its_final_status_and_its_key(
    project: Path, journal: JobJournal
) -> None:
    old = started(journal, queued("job000000001"))
    failed = ended(old, JobStatus.failed)
    assert journal.write(failed) is JournalWrite.written
    fresh = started(journal, queued("job000000002"), move_claim_from=old.job_id)
    old_back = journal.read(old.job_id)
    assert old_back == failed
    assert isinstance(old_back, JobJournalEntry)
    assert old_back.idempotency_key == KEY
    assert row(project, old.job_id)[0] is None
    assert row(project, fresh.job_id)[0] == KEY
    with journal.start() as start:
        assert start.claim_holder(KEY) == fresh


def test_a_start_that_fails_before_its_commit_leaves_no_row_and_the_claim_where_it_was(
    project: Path, journal: JobJournal
) -> None:
    old = started(journal, queued("job000000001"))
    journal.write(ended(old, JobStatus.interrupted))
    with pytest.raises(RuntimeError, match="spawn"), journal.start() as start:
        start.insert_queued(queued("job000000002"), move_claim_from=old.job_id)
        raise RuntimeError("no spawn happens inside the transaction")
    assert not has_row(project, "job000000002")
    assert row(project, old.job_id)[:2] == (KEY, "interrupted")


@pytest.mark.parametrize("status", [None, JobStatus.running, JobStatus.succeeded])
def test_the_claim_moves_only_off_a_row_that_ended_failed_cancelled_or_interrupted(
    project: Path, journal: JobJournal, status: JobStatus | None
) -> None:
    old = started(journal, queued("job000000001"))
    if status is JobStatus.running:
        journal.write(old.model_copy(update={"status": status}))
    elif status is not None:
        journal.write(ended(old, status))
    with pytest.raises(RowRefused) as refused, journal.start() as start:
        start.insert_queued(queued("job000000002"), move_claim_from=old.job_id)
    assert refused.value.rule is RowRule.claim_not_movable
    assert row(project, old.job_id)[0] == KEY
    assert not has_row(project, "job000000002")


@pytest.mark.parametrize("final", [JobStatus.succeeded, JobStatus.cancelled, JobStatus.interrupted])
def test_a_final_status_cannot_be_updated_to_another(
    project: Path, journal: JobJournal, final: JobStatus
) -> None:
    entry = ended(started(journal, queued()), final)
    journal.write(entry)
    for status in (JobStatus.running, JobStatus.failed):
        with pytest.raises(RowRefused) as refused:
            journal.write(entry.model_copy(update={"status": status}))
        assert refused.value.rule is RowRule.final_stays_final
    assert row(project, entry.job_id)[1] == final.value


@pytest.mark.parametrize("final", [JobStatus.succeeded, JobStatus.cancelled])
def test_a_succeeded_or_cancelled_row_can_be_written_again_with_its_status(
    project: Path, journal: JobJournal, final: JobStatus
) -> None:
    entry = ended(started(journal, queued()), final)
    journal.write(entry)
    assert journal.write(entry.model_copy(update={"error": "written again"})) is JournalWrite.written
    assert row(project, entry.job_id)[1:3] == (final.value, entry.finished_at)


def test_an_interrupted_row_keeps_its_first_judgement(project: Path, journal: JobJournal) -> None:
    """FR-018: a second `interrupted`, from another service that judged the same row, is refused, so the first
    `finishedAt` stays and every answer agrees."""
    first = ended(started(journal, queued()), JobStatus.interrupted, "2026-01-01T00:00:00Z")
    journal.write(first)
    with pytest.raises(RowRefused) as refused:
        journal.write(first.model_copy(update={"finished_at": "2026-01-01T00:00:09Z"}))
    assert refused.value.rule is RowRule.final_stays_final
    assert row(project, first.job_id)[1:3] == ("interrupted", "2026-01-01T00:00:00Z")
    assert journal.read(first.job_id) == first


def test_a_writer_locked_past_writer_wait_ms_keeps_the_journal_on_and_queues_the_write(project: Path) -> None:
    journal = open_journal(project, writer_wait_ms=50)
    entry = started(journal, queued())
    final = ended(entry, JobStatus.succeeded)
    with closing(raw(project)) as other:
        other.execute("BEGIN IMMEDIATE")
        assert journal.write(final) is JournalWrite.queued
        assert journal.available
        assert journal.queued_writes == (entry.job_id,)
        assert journal.read(entry.job_id) == final  # the outcome the service holds (FR-008)
        assert row(project, entry.job_id)[1] == "queued"
        other.execute("COMMIT")
    assert journal.read(entry.job_id) == final
    assert journal.queued_writes == ()
    assert row(project, entry.job_id)[1] == "succeeded"
    journal.close()


def test_a_queued_write_that_a_row_rule_refuses_is_dropped_and_reported(project: Path) -> None:
    journal = open_journal(project, writer_wait_ms=50)
    entry = started(journal, queued())
    with closing(raw(project)) as other:
        other.execute("BEGIN IMMEDIATE")
        assert journal.write(ended(entry, JobStatus.succeeded)) is JournalWrite.queued
        other.execute("UPDATE jobs SET status = 'failed' WHERE job_id = ?", (entry.job_id,))
        other.execute("COMMIT")
    assert journal.read(entry.job_id) == UnverifiableEntry(entry.job_id, RowRule.columns_agree)
    assert journal.queued_writes == ()
    assert journal.refused_writes == (RefusedWrite(entry.job_id, RowRule.row_unverifiable),)
    journal.close()


def test_a_start_inserts_only_a_new_queued_row(project: Path, journal: JobJournal) -> None:
    entry = started(journal, queued(key=None))
    with pytest.raises(RowRefused) as refused, journal.start() as start:
        start.insert_queued(queued(key=None))
    assert refused.value.rule is RowRule.duplicate_job
    with pytest.raises(RowRefused) as refused, journal.start() as start:
        start.insert_queued(queued("job000000002", status="running"))
    assert refused.value.rule is RowRule.not_queued
    with pytest.raises(RowRefused) as refused:
        journal.write(queued("job000000003"))
    assert refused.value.rule is RowRule.no_row
    assert journal.read(entry.job_id) == entry
    assert not has_row(project, "job000000002")


def test_a_start_with_the_writer_locked_is_busy_and_writes_nothing(project: Path) -> None:
    journal = open_journal(project, writer_wait_ms=50)
    with closing(raw(project)) as other:
        other.execute("BEGIN IMMEDIATE")
        with pytest.raises(JournalBusy), journal.start() as start:
            start.insert_queued(queued())
        other.execute("COMMIT")
    assert journal.available
    assert not has_row(project, "job000000001")
    journal.close()


def test_a_start_that_holds_the_writer_past_writer_hold_ms_rolls_back(project: Path) -> None:
    journal = open_journal(project, writer_hold_ms=50)
    with pytest.raises(JournalBusy), journal.start() as start:
        start.insert_queued(queued())
        time.sleep(0.2)  # a deliberate hold past writer_hold_ms
    assert journal.available
    assert not has_row(project, "job000000001")
    with pytest.raises(StartUndetermined):
        journal.confirm_queued("job000000001", queued().owner)
    journal.close()


def test_the_reread_confirms_only_a_queued_row_of_this_owner(journal: JobJournal) -> None:
    entry = started(journal, queued())
    with pytest.raises(StartUndetermined):
        journal.confirm_queued(entry.job_id, OTHER_SERVER)
    journal.write(entry.model_copy(update={"status": JobStatus.running}))
    with pytest.raises(StartUndetermined):
        journal.confirm_queued(entry.job_id, entry.owner)


def test_the_reread_reads_the_file_never_the_queue_or_an_open_transaction(project: Path) -> None:
    journal = open_journal(project, writer_wait_ms=50)
    entry = queued()
    with closing(raw(project)) as other:
        other.execute("BEGIN IMMEDIATE")
        assert journal.write(entry) is JournalWrite.queued  # a queued entry of a job with no row
        with pytest.raises(StartUndetermined):
            journal.confirm_queued(entry.job_id, entry.owner)
        other.execute("ROLLBACK")
    with journal.start() as start:
        start.insert_queued(queued("job000000002"))
        with pytest.raises(StartUndetermined):  # the insert isn't committed yet
            journal.confirm_queued("job000000002", entry.owner)
    assert journal.confirm_queued("job000000002", entry.owner) == queued("job000000002")
    journal.close()


def test_a_refusal_caught_inside_the_start_rolls_the_whole_start_back(
    project: Path, journal: JobJournal
) -> None:
    old = started(journal, queued("job000000001"))
    journal.write(ended(old, JobStatus.failed))
    started(journal, queued("job000000002", key=None))
    with pytest.raises(RowRefused) as refused, journal.start() as start:
        with pytest.raises(RowRefused):  # job000000002 has a row, so the insert fails after the claim's clear
            start.insert_queued(queued("job000000002"), move_claim_from=old.job_id)
        with pytest.raises(RowRefused):
            start.claim_holder(KEY)  # every later step of the spoiled start fails too
    assert refused.value.rule is RowRule.duplicate_job
    assert row(project, old.job_id)[:2] == (KEY, "failed")
    assert row(project, "job000000002")[0] is None


def test_a_claim_moves_only_to_the_same_tool_and_inputs_digest(project: Path, journal: JobJournal) -> None:
    old = started(journal, queued("job000000001"))
    journal.write(ended(old, JobStatus.cancelled))
    other_digest = queued("job000000002", inputsDigest="0" * 64)
    with pytest.raises(RowRefused) as refused, journal.start() as start:
        start.insert_queued(other_digest, move_claim_from=old.job_id)
    assert refused.value.rule is RowRule.claim_not_movable
    assert row(project, old.job_id)[0] == KEY


def test_a_request_key_never_changes_whoever_holds_the_claim(project: Path, journal: JobJournal) -> None:
    old = started(journal, queued("job000000001"))
    failed = ended(old, JobStatus.failed)
    journal.write(failed)
    started(journal, queued("job000000002"), move_claim_from=old.job_id)
    for key in ("another-key", None):
        with pytest.raises(RowRefused) as refused:
            journal.write(failed.model_copy(update={"idempotency_key": key}))
        assert refused.value.rule is RowRule.request_key_fixed
    unkeyed = started(journal, queued("job000000003", key=None))
    with pytest.raises(RowRefused) as refused:
        journal.write(unkeyed.model_copy(update={"status": JobStatus.running, "idempotency_key": "late-key"}))
    assert refused.value.rule is RowRule.request_key_fixed
    assert journal.read(old.job_id) == failed


def test_the_queue_keeps_its_order_and_never_lets_a_stale_write_replace_a_final_one(project: Path) -> None:
    journal = open_journal(project, writer_wait_ms=50)
    first = started(journal, queued("job000000001", key=None))
    second = started(journal, queued("job000000002", key=None))
    running = first.model_copy(update={"status": JobStatus.running})
    succeeded = ended(running, JobStatus.succeeded)
    with closing(raw(project)) as other:
        other.execute("BEGIN IMMEDIATE")
        assert journal.write(running) is JournalWrite.queued
        assert journal.write(ended(second, JobStatus.failed)) is JournalWrite.queued
        assert journal.write(succeeded) is JournalWrite.queued
        assert journal.write(succeeded) is JournalWrite.queued  # an identical repeat adds nothing
        with pytest.raises(RowRefused) as refused:
            journal.write(running)  # stale: the queue already holds the final status
        assert refused.value.rule is RowRule.final_stays_final
        with pytest.raises(RowRefused) as refused:
            journal.write(succeeded.model_copy(update={"idempotency_key": "late-key"}))
        assert refused.value.rule is RowRule.request_key_fixed
        assert journal.queued_writes == (first.job_id, second.job_id, first.job_id)
        assert journal.read(first.job_id) == succeeded
        other.execute("COMMIT")
    assert journal.read(first.job_id) == succeeded
    assert journal.queued_writes == ()
    assert row(project, first.job_id)[1] == "succeeded"
    assert row(project, second.job_id)[1] == "failed"
    journal.close()


def test_a_start_or_a_prune_never_overtakes_a_queued_write(project: Path) -> None:
    journal = open_journal(project, writer_wait_ms=50)
    entry = started(journal, queued(key=None))
    final = ended(entry, JobStatus.failed, ago(timedelta(days=90)))
    with closing(raw(project)) as other:
        other.execute("BEGIN IMMEDIATE")
        journal.write(final)
        other.execute("COMMIT")
        other.execute("BEGIN IMMEDIATE")  # the lock is back before the next call can flush
        with pytest.raises(JournalBusy), journal.start():
            pass
        with pytest.raises(JournalBusy):
            journal.prune()
        assert journal.open() == Pruning(skipped=True)
        assert journal.available
        assert journal.queued_writes == (entry.job_id,)
        other.execute("COMMIT")
    assert journal.prune() == Pruning((entry.job_id,))  # the final write first, then the prune it allows
    assert not has_row(project, entry.job_id)
    journal.close()


def test_a_table_locked_in_a_shared_cache_is_contention_and_queues_the_write(project: Path) -> None:
    database = ConnectionOf(project, query="?cache=shared")
    journal = JobJournal(database, JobSettings(writer_wait_ms=50))
    journal.open()
    entry = started(journal, queued())
    final = ended(entry, JobStatus.succeeded)
    with closing(ConnectionOf(project, query="?cache=shared").connect(50)) as other:
        other.execute("BEGIN IMMEDIATE")
        other.execute("UPDATE jobs SET finished_at = finished_at")
        assert journal.write(final) is JournalWrite.queued  # SQLITE_LOCKED_SHAREDCACHE
        assert journal.available
        other.execute("COMMIT")
    assert journal.read(entry.job_id) == final
    assert row(project, entry.job_id)[1] == "succeeded"
    journal.close()


def test_one_failed_write_that_is_not_contention_keeps_the_journal_on(project: Path) -> None:
    database = ConnectionOf(project)
    journal = JobJournal(database)
    journal.open()
    entry = started(journal, queued())
    (connection,) = database.opened
    connection.execute("PRAGMA max_page_count = 1")  # no page beyond those the file has
    large = ended(entry, JobStatus.succeeded).model_copy(update={"arguments": {"sample": "x" * 200_000}})
    assert journal.write(large) is JournalWrite.queued  # SQLITE_FULL
    assert journal.available
    with pytest.raises(JournalBusy), journal.start():  # the writer is free, but the queue goes first
        pass
    with pytest.raises(JournalBusy):
        journal.prune()
    connection.execute("PRAGMA max_page_count = 1000000")
    assert journal.read(entry.job_id) == large
    assert journal.queued_writes == ()
    assert json.loads(row(project, entry.job_id)[3])["arguments"] == {"sample": "x" * 200_000}
    journal.close()


def test_a_commit_interrupted_at_the_hold_limit_rolls_back_as_busy(
    project: Path, journal: JobJournal, monkeypatch: pytest.MonkeyPatch
) -> None:
    looks: list[int] = []

    def passed(_hold: object) -> int:
        looks.append(1)
        return int(len(looks) > 1)  # in time for the look before COMMIT, past it inside COMMIT

    with pytest.raises(JournalBusy), journal.start() as start:
        start.insert_queued(queued())
        monkeypatch.setattr(journal_module._Hold, "passed", passed)
    assert len(looks) > 2  # SQLite itself looked at the deadline during the COMMIT
    monkeypatch.undo()
    assert not has_row(project, "job000000001")
    assert journal.available
    assert_writer_free(project)


class LateLookConnection(sqlite3.Connection):
    """A connection on a fully fake clock that makes SQLite's one look after a COMMIT ended its transaction
    land past the hold's deadline, and records that it did. The progress handler the journal registers for
    the COMMIT is wrapped, so the real handler answers; the clock moves only when the transaction has ended."""

    now = 0.0
    looks: list[bool]  # `in_transaction` at each look the COMMIT's handler got

    def set_progress_handler(self, progress_handler: Any, n: int) -> None:
        if progress_handler is None or n != 1:  # the hold's earlier, coarser handler and its removal
            super().set_progress_handler(progress_handler, n)
            return

        def looked() -> int:
            in_transaction = self.in_transaction
            self.looks.append(in_transaction)
            if not in_transaction:
                LateLookConnection.now += 3600.0  # past every deadline, as a paused runner's clock would be
            return int(progress_handler())

        super().set_progress_handler(looked, n)


def test_a_commit_that_reached_the_file_as_the_hold_limit_passed_commits_and_the_reread_confirms_it(
    project: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """bhn-ewm0h: SQLite looks at the progress handler once more after a COMMIT ended its transaction, and on
    a loaded machine the hold limit can pass by then. The clock here is fake and moves only at that late look,
    so no pause of the runner changes the outcome. The commit that reached the file isn't reported as
    interrupted: the start commits and its reread confirms it."""
    LateLookConnection.now = 0.0
    LateLookConnection.looks = []
    monkeypatch.setattr(journal_module, "time", SimpleNamespace(monotonic=lambda: LateLookConnection.now))

    class Database(ConnectionOf):
        def connect(self, wait_ms: int) -> sqlite3.Connection:
            JobsDatabaseFile(self.project).connect(wait_ms).close()
            path = self.project / ".benchhand" / "jobs.sqlite"
            connection = sqlite3.connect(
                path, timeout=wait_ms / 1000, isolation_level=None, factory=LateLookConnection
            )
            self.opened.append(connection)
            return connection

    journal = JobJournal(Database(project))
    journal.open()
    entry = queued()
    with journal.start() as start:
        start.insert_queued(entry)
    looks = LateLookConnection.looks
    assert True in looks  # the COMMIT was looked at while it still held its transaction
    # SQLite called the handler after the COMMIT ended the transaction: the trigger fired
    assert looks[-1] is False, looks
    assert LateLookConnection.now >= 3600.0
    assert journal.confirm_queued(entry.job_id, entry.owner) == entry
    assert journal.available
    journal.close()


def assert_writer_free(project: Path) -> None:
    """Another connection takes the writer with no wait at all: nothing still holds it."""
    path = project / ".benchhand" / "jobs.sqlite"
    with closing(sqlite3.connect(path, timeout=0, isolation_level=None)) as other:
        other.execute("BEGIN IMMEDIATE")
        other.execute("ROLLBACK")


def test_a_commit_the_authorizer_denies_is_undetermined_and_the_journal_goes_off(project: Path) -> None:
    database = ConnectionOf(project)
    journal = JobJournal(database)
    journal.open()
    (connection,) = database.opened

    def deny_commit(action: int, argument: str | None, *_: object) -> int:
        commit = action == sqlite3.SQLITE_TRANSACTION and argument == "COMMIT"
        return sqlite3.SQLITE_DENY if commit else sqlite3.SQLITE_OK

    connection.set_authorizer(deny_commit)
    with pytest.raises(StartUndetermined), journal.start() as start:
        start.insert_queued(queued())
    assert (
        journal.off_reason is JournalOffReason.read_only
    )  # SQLITE_AUTH is durable, so the connection closed
    assert not has_row(project, "job000000001")
    assert_writer_free(project)


def test_a_commit_that_raised_otherwise_is_undetermined_and_the_reread_decides(project: Path) -> None:
    database = ConnectionOf(project)
    journal = JobJournal(database)
    journal.open()
    (connection,) = database.opened
    connection.execute("PRAGMA foreign_keys = ON")
    with closing(raw(project)) as other:  # after the open, so the schema check has passed
        other.execute("CREATE TABLE parent (id TEXT PRIMARY KEY)")
        other.execute("CREATE TABLE child (id TEXT REFERENCES parent (id) DEFERRABLE INITIALLY DEFERRED)")
        other.execute(
            "CREATE TRIGGER orphan AFTER INSERT ON jobs BEGIN INSERT INTO child VALUES ('none'); END"
        )
    with pytest.raises(StartUndetermined), journal.start() as start:
        start.insert_queued(queued())  # the deferred foreign key fails only at COMMIT
    assert journal.available
    with pytest.raises(StartUndetermined):
        journal.confirm_queued("job000000001", queued().owner)
    assert not has_row(project, "job000000001")
    journal.close()


def test_the_queue_is_bounded_and_never_drops_a_queued_write(project: Path) -> None:
    journal = JobJournal(JobsDatabaseFile(project), JobSettings(writer_wait_ms=1), queue_max=3)
    journal.open()
    entries = [started(journal, queued(f"job00000000{index}", key=None)) for index in range(1, 5)]
    finals = [ended(entry, JobStatus.failed) for entry in entries]
    with closing(raw(project)) as other:
        other.execute("BEGIN IMMEDIATE")
        for final in finals[:3]:
            assert journal.write(final) is JournalWrite.queued
        assert journal.write(finals[2]) is JournalWrite.queued  # a repeat at the bound adds nothing
        with pytest.raises(JournalBusy):
            journal.write(finals[3])
        assert journal.available
        assert journal.queued_writes == tuple(entry.job_id for entry in entries[:3])
        other.execute("COMMIT")
    assert journal.write(finals[3]) is JournalWrite.written
    for final in finals:
        assert row(project, final.job_id)[1] == "failed"
    journal.close()


def test_the_strict_table_refuses_a_blob_claim_that_would_pass_for_the_key(
    project: Path, journal: JobJournal
) -> None:
    first = started(journal, queued("job000000001"))
    journal.write(ended(first, JobStatus.failed))
    with closing(raw(project)) as connection:
        connection.execute("UPDATE jobs SET claim_key = NULL WHERE job_id = ?", (first.job_id,))
        with pytest.raises(sqlite3.IntegrityError, match="BLOB"):  # the key's own bytes, as a BLOB
            connection.execute("UPDATE jobs SET claim_key = ? WHERE job_id = ?", (KEY.encode(), first.job_id))
        with pytest.raises(sqlite3.IntegrityError, match="BLOB"):
            connection.execute(
                "INSERT INTO jobs VALUES ('job000000009', ?, 'failed', NULL, '{}')", (KEY.encode(),)
            )
    second = started(journal, queued("job000000002"))
    with pytest.raises(RowRefused) as refused, journal.start() as start:
        start.insert_queued(queued("job000000003"))
    assert refused.value.rule is RowRule.one_live_claim
    with journal.start() as start:
        assert start.claim_holder(KEY) == second


def test_a_sqlite_without_strict_tables_turns_the_journal_off(
    project: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(sqlite3, "sqlite_version_info", (3, 36, 0))
    assert_off(open_journal(project), JournalOffReason.sqlite_too_old)


def assert_off(journal: JobJournal, reason: JournalOffReason) -> None:
    assert not journal.available
    assert journal.off_reason is reason
    with pytest.raises(JournalUnavailable) as off:
        journal.read("job000000001")
    assert off.value.reason is reason
    assert journal.write(queued()) is JournalWrite.unavailable
    with pytest.raises(JournalUnavailable), journal.start():
        pass


@pytest.mark.skipif(os.geteuid() == 0, reason="root writes a read-only file")
def test_a_read_only_file_turns_the_journal_off_with_its_reason(project: Path) -> None:
    open_journal(project).close()
    (project / ".benchhand" / "jobs.sqlite").chmod(0o400)
    assert_off(open_journal(project), JournalOffReason.read_only)


def test_a_folder_that_cannot_be_created_turns_the_journal_off_with_its_reason(project: Path) -> None:
    (project / ".benchhand").write_text("a file where the folder goes")
    assert_off(open_journal(project), JournalOffReason.cannot_open)


def test_a_torn_file_is_moved_aside_and_the_journal_starts_on_a_fresh_one(project: Path) -> None:
    """Spec 003 FR-041: a file that isn't a database is moved aside, kept, and replaced, so the journal stays on."""
    (project / ".benchhand").mkdir()
    torn = b"not a database, " * 512
    (project / ".benchhand" / "jobs.sqlite").write_bytes(torn)
    with closing(open_journal(project)) as journal:
        assert journal.available
        started(journal, queued())
        assert has_row(project, "job000000001")
    kept = list((project / ".benchhand").glob("jobs.sqlite.corrupt-*"))
    assert [path.read_bytes() for path in kept] == [torn]


def test_another_jobs_table_turns_the_journal_off_as_a_schema_mismatch(project: Path) -> None:
    (project / ".benchhand").mkdir()
    with closing(raw(project)) as connection:
        connection.execute("CREATE TABLE jobs (job_id TEXT PRIMARY KEY, record TEXT)")
    assert_off(open_journal(project), JournalOffReason.schema_mismatch)


def finished_rows(journal: JobJournal) -> dict[str, JobJournalEntry]:
    """Jobs that ended 31 days and 29 days ago, and unfinished ones that started 40 days ago."""
    long_ago = ago(timedelta(days=40))
    entries = {
        "old": ended(queued("job000000001", key=None), JobStatus.succeeded, ago(timedelta(days=31))),
        "recent": ended(queued("job000000002", key=None), JobStatus.failed, ago(timedelta(days=29))),
        "running": queued("job000000003", key=None, status="running", createdAt=long_ago, startedAt=long_ago),
        # a queued row with an old finishedAt: the status, not the timestamp, keeps an unfinished row
        "queued": queued("job000000004", key=None, createdAt=long_ago, finishedAt=long_ago),
    }
    for name, entry in entries.items():
        if name == "queued":
            started(journal, entry)
        else:
            started(journal, queued(entry.job_id, key=None))
            journal.write(entry)
    return entries


def test_rows_finished_longer_ago_than_the_retention_are_pruned_and_unfinished_rows_never(
    project: Path, journal: JobJournal
) -> None:
    entries = finished_rows(journal)
    with closing(JobJournal(JobsDatabaseFile(project))) as restarted:
        assert restarted.open() == Pruning((entries["old"].job_id,))
        assert restarted.read(entries["old"].job_id) is None
        for kept in ("recent", "running", "queued"):
            assert restarted.read(entries[kept].job_id) == entries[kept], kept


def test_a_retention_setting_changes_what_is_pruned(project: Path, journal: JobJournal) -> None:
    entries = finished_rows(journal)
    settings = JobSettings(journal_retention_days=1)
    with closing(JobJournal(JobsDatabaseFile(project), settings)) as restarted:
        assert set(restarted.open().pruned) == {entries["old"].job_id, entries["recent"].job_id}
        assert restarted.read(entries["running"].job_id) == entries["running"]
        assert restarted.read(entries["queued"].job_id) == entries["queued"]


def test_an_unverifiable_final_row_is_never_pruned(project: Path, journal: JobJournal) -> None:
    entry = started(journal, queued(key=None))
    journal.write(ended(entry, JobStatus.failed, ago(timedelta(days=90))))
    tamper(project, entry.job_id, "claim_key", "another-key")
    with closing(JobJournal(JobsDatabaseFile(project))) as restarted:
        assert restarted.open() == Pruning(
            kept_unverifiable=(UnverifiableEntry(entry.job_id, RowRule.columns_agree),)
        )
    assert has_row(project, entry.job_id)


class TracedStateDatabase(JobsDatabaseFile):
    """The state database, recording each statement its connections run, as SQLite's trace callback reports it."""

    def __init__(self, project_root: Path, statements: list[str], **options: Any) -> None:
        super().__init__(project_root, **options)
        self._statements = statements

    def connect(self, wait_ms: int) -> sqlite3.Connection:
        connection = super().connect(wait_ms)
        connection.set_trace_callback(self._statements.append)
        return connection


def entry_reads(statements: list[str]) -> list[str]:
    return [sql for sql in statements if "CAST(entry AS BLOB)" in sql]


def test_the_prune_reads_the_entry_of_only_the_rows_it_prunes(project: Path, journal: JobJournal) -> None:
    """FR-055: the prune reads no entry of a row it keeps, so a large table of large entries costs only the
    rows it deletes, each read alone by its rowid."""
    job_ids = [f"job00000000{n}" for n in range(1, 7)]
    for days, job_id in zip((6, 5, 4, 3, 2, 1), job_ids, strict=True):
        journal.write(
            ended(started(journal, queued(job_id, key=None)), JobStatus.succeeded, ago(timedelta(days)))
        )
    statements: list[str] = []
    with closing(JobJournal(TracedStateDatabase(project, statements))) as restarted:
        assert restarted.open() == Pruning()
    assert entry_reads(statements) == []  # nothing aged and the table under the cap: no entry read
    statements.clear()
    settings = JobSettings(journal_max_rows=4)
    with closing(JobJournal(TracedStateDatabase(project, statements), settings)) as capped:
        assert capped.open() == Pruning(tuple(job_ids[:2]))
    reads = entry_reads(statements)
    assert len(reads) == 2 and all("WHERE rowid = " in sql for sql in reads)


def test_the_row_cap_prunes_the_earlier_of_two_rows_finished_in_the_same_second(
    project: Path, journal: JobJournal
) -> None:
    """A timestamp's text doesn't order whole and fractional seconds: `41Z` is before `41.500Z` but sorts
    after it."""
    second = ago(timedelta(days=1)).removesuffix("Z")
    for job_id, finished_at in (("job000000001", f"{second}Z"), ("job000000002", f"{second}.500Z")):
        journal.write(ended(started(journal, queued(job_id, key=None)), JobStatus.succeeded, finished_at))
    with closing(JobJournal(JobsDatabaseFile(project), JobSettings(journal_max_rows=1))) as capped:
        assert capped.open() == Pruning(("job000000001",))
    assert has_row(project, "job000000002")


def test_corrupt_final_rows_past_the_retention_are_kept_and_reported_without_their_payload(
    project: Path, journal: JobJournal
) -> None:
    long_ago = ago(timedelta(days=90))
    for job_id in ("job000000001", "job000000002"):
        journal.write(ended(started(journal, queued(job_id, key=None)), JobStatus.failed, long_ago))
    tamper(project, "job000000001", "entry", "{" * 50_000)
    tamper(project, "job000000002", "entry_text", b"\xff secret-value")
    with closing(raw(project)) as connection:  # a job id that isn't UTF-8
        connection.execute(
            "INSERT INTO jobs VALUES (CAST(? AS TEXT), NULL, 'failed', ?, '{}')", (b"\xffjob", long_ago)
        )
    with closing(JobJournal(JobsDatabaseFile(project))) as restarted:
        pruning = restarted.open()
    assert pruning.pruned == ()
    assert set(pruning.kept_unverifiable) == {
        UnverifiableEntry("job000000001", RowRule.valid_entry),
        UnverifiableEntry("job000000002", RowRule.valid_entry),
        UnverifiableEntry(None, RowRule.valid_entry),
    }
    assert "secret-value" not in repr(pruning)
    assert has_row(project, "job000000001")
    assert has_row(project, "job000000002")


def test_an_entry_nested_deeper_than_the_bound_is_refused_on_write(
    project: Path, journal: JobJournal
) -> None:
    nested: dict[str, Any] = {}
    for _ in range(200):
        nested = {"inner": nested}
    with pytest.raises(RowRefused) as refused, journal.start() as start:
        start.insert_queued(queued(arguments=nested))
    assert refused.value.rule is RowRule.valid_entry
    assert not has_row(project, "job000000001")


def test_a_linked_database_file_turns_the_journal_off_as_unsafe(project: Path, tmp_path: Path) -> None:
    (project / ".benchhand").mkdir()
    elsewhere = tmp_path / "elsewhere.sqlite"
    elsewhere.write_bytes(b"")
    (project / ".benchhand" / "jobs.sqlite").symlink_to(elsewhere)
    assert_off(open_journal(project), JournalOffReason.unsafe_file)


def test_a_fifo_sidecar_turns_the_journal_off_before_sqlite_opens_it(project: Path) -> None:
    """Spec 003 FR-063: a sidecar that isn't a regular file is never handed to SQLite, which would block on it."""
    (project / ".benchhand").mkdir()
    os.mkfifo(project / ".benchhand" / "jobs.sqlite-wal")
    assert_off(open_journal(project), JournalOffReason.cannot_open)
    assert not (project / ".benchhand" / "jobs.sqlite").exists()


def _build_of(job_id: str) -> JobJournalEntry:
    return queued(job_id, key=None, kind="model/build", tool="model.build", arguments={"version": "0.1.0"})


def test_the_prune_never_deletes_a_version_s_newest_admitted_build_while_an_older_one_stays(
    project: Path,
) -> None:
    """bhn-ni4ib.9 fix2 (fix1 review P0 1): build A is admitted first and finishes last, so the cap of one final row,
    which prunes by finish time, would leave A as its version's newest row. The prune keeps the newer B, and deletes
    both once a newer C of the version has finished."""
    settings = JobSettings(journal_max_rows=1)
    database = JobsDatabaseFile(project, project_lock=folder_lock(project))
    with closing(JobJournal(database, settings, ordered=(("model/build", "version"),))) as journal:
        older = started(journal, _build_of("job000000001"))
        newer = started(journal, _build_of("job000000002"))
        journal.write(ended(newer, JobStatus.failed, ago(timedelta(hours=2))))
        journal.write(ended(older, JobStatus.succeeded, ago(timedelta(hours=1))))

        assert journal.prune() == Pruning()
        newest = journal.newest_committed("model/build", ("version", "0.1.0"), 2)
        entries = [each.entry for each in newest if isinstance(each.entry, JobJournalEntry)]
        assert [(entry.job_id, entry.status) for entry in entries] == [
            (newer.job_id, JobStatus.failed),
            (older.job_id, JobStatus.succeeded),
        ]

        journal.write(ended(started(journal, _build_of("job000000003")), JobStatus.succeeded))
        assert journal.prune() == Pruning((newer.job_id, older.job_id))
    with closing(raw(project)) as connection:
        assert connection.execute("SELECT job_id FROM job_admissions").fetchall() == [("job000000003",)]
