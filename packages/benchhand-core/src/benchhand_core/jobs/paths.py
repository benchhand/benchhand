# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""Where the job service keeps its files below a project folder (design-v8.7 §§1, 9, 13 `jobs/`; M3.7).

These are the job service's own names, so `jobs/` reads no project layout of another module (§13: M3.7 moves the
journal off spec 003's layout and state database). All of it is local state under `.benchhand/`, which git ignores and
no capture takes (§1)."""

from __future__ import annotations

from pathlib import Path

STATE_FOLDER = ".benchhand"
"""The project's machine folder, below the project folder."""
DATABASE_NAME = "jobs.sqlite"
"""The jobs journal's SQLite file, in the machine folder."""
JOBS_DATABASE = f"{STATE_FOLDER}/{DATABASE_NAME}"
"""The jobs journal, relative to the project folder, as a finding names it."""
LEGACY_STATE_NAME = "state.sqlite"
"""Spec 003's state database, in the machine folder, whose `jobs` table the journal was before M3.7 (handoff.py)."""
LEGACY_STATE_DATABASE = f"{STATE_FOLDER}/{LEGACY_STATE_NAME}"
HANDOFF_NAME = "jobs.handoff"
"""The handoff's marker, in the machine folder beside the journal: the identity of the `state.sqlite` whose jobs were
handed off (handoff.py). It is outside `jobs.sqlite`, so a reset that moves the journal aside leaves it."""
JOBS_HANDOFF = f"{STATE_FOLDER}/{HANDOFF_NAME}"
RESET_NAME = "jobs.reset"
"""A reset's intent, in the machine folder beside the journal: the name of the kept copy a reset is moving the journal
to, written before its first rename and removed once a fresh journal is open (database.py)."""
JOBS_RESET = f"{STATE_FOLDER}/{RESET_NAME}"
JOB_LOGS = f"{STATE_FOLDER}/logs/jobs"
"""Each job's log, its default output and its kept result (spec 004 FR-006, FR-051)."""
LEGACY_RUNS = f"{STATE_FOLDER}/runs"
"""The prototype's per-job folder, never read or written (spec 004 FR-002)."""
JOB_DIRS = f"{STATE_FOLDER}/tmp"
"""The build job directories, ``tmp/job-<ulid>/`` (design-v8.7 §§5 Build, 9)."""
JOB_DIR_PREFIX = "job-"
OWNER_FILE = "owner.json"
"""A job directory's ``store/job-owner`` record: the process that owns it."""
RECEIPT_FILE = "receipt.json"
"""A build job's ``store/receipt``, published last: the job directory holds a whole build."""
RECEIPT_MAX_BYTES = 64 << 20
"""The most bytes of a receipt: 64 MiB. The writer publishes none past it and the reader reads none past it, so a
build never reports a receipt its own credit check can't read."""


def job_logs(root: Path) -> Path:
    """The job logs folder of the project folder ``root``."""
    return root / JOB_LOGS
