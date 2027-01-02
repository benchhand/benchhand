# SPDX-FileCopyrightText: 2027 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The read-only lookup of a job's kept result that ``benchhand jobs timing`` runs (bead bhn-b6npy; PR #1859 review
r1): it creates nothing, and it reads no more of a row's entry than ``ENTRY_MAX_BYTES``."""

from __future__ import annotations

import sqlite3
from contextlib import closing
from pathlib import Path

import pytest
from benchhand_core.jobs.database import JOBS_STATEMENTS
from benchhand_core.jobs.errors import JobUnverifiable, UnknownJob
from benchhand_core.jobs.journal import ENTRY_MAX_BYTES
from benchhand_core.jobs.lookup import JournalLookup

JOB_ID = "01MB5YRPYTR9BBVJJGK5MQNTR3"


def test_a_project_with_no_journal_knows_no_job_and_the_lookup_creates_nothing(tmp_path: Path) -> None:
    with pytest.raises(UnknownJob):
        JournalLookup(tmp_path).kept_result(JOB_ID)

    assert list(tmp_path.iterdir()) == []


def test_an_entry_over_the_bound_is_never_handed_over_and_its_row_is_unverifiable(tmp_path: Path) -> None:
    """Review r1 (P2): SQLite hands Python no entry over ``ENTRY_MAX_BYTES``; the row reads as failing its rule (at
    464d0d6c the whole entry was fetched before any check)."""
    (tmp_path / ".benchhand").mkdir()
    with closing(sqlite3.connect(tmp_path / ".benchhand" / "jobs.sqlite")) as connection:
        for statement in JOBS_STATEMENTS:
            connection.execute(statement)
        connection.execute(
            "INSERT INTO jobs VALUES (?, NULL, 'failed', '2027-01-02T10:00:00Z', ?)",
            (JOB_ID, "x" * (ENTRY_MAX_BYTES + 1)),
        )
        connection.commit()

    with pytest.raises(JobUnverifiable, match="valid_entry"):
        JournalLookup(tmp_path).kept_result(JOB_ID)
