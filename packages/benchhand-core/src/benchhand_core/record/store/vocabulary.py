# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The store's names: the decision-file patterns, the record transaction's paths, finding codes, journal formats and entry types and errors."""

from __future__ import annotations

import re
from dataclasses import dataclass
from pathlib import Path

from benchhand_core.record.errors import RecordError, WorkLimit
from benchhand_core.storage.layout import ProjectLayout

DECISION_FILE = re.compile(r"(?P<id>DR-[0-9]{3})-(?P<slug>[a-z0-9]+(?:-[a-z0-9]+)*)\.md")
DECISION_ID = re.compile(r"DR-[0-9]{3}(?=-)")  # the id a decision file name starts with, whatever its slug


# The module docstring states the design: the lock, what the next store open is, and what a reader reports.

TXN_FOLDER = f"{ProjectLayout(Path('/')).machine.relative_to('/').as_posix()}/record-txn"
TXN_GENERATION = f"{TXN_FOLDER}/generation"
TXN_JOURNAL = f"{TXN_FOLDER}/journal"
TXN_FOLDER_MODE = 0o700  # recovery state of this user only

BUSY = "record.busy"
TRANSACTION_OPEN = "record.transaction_open"
TRANSACTION_RECOVERED = "record.transaction_recovered"
TRANSACTION_UNRECOVERABLE = "record.transaction_unrecoverable"
COMMIT_UNCONFIRMED = "record.commit_unconfirmed"
RECOVERY_CONFLICT = "record.recovery_conflict"
TRANSACTION_TOO_LARGE = "record.transaction_too_large"
READ_INCONSISTENT = "record.read_inconsistent"

# The fixed read cap of a journal: a save whose journal would pass it is refused before any target is touched, so
# every journal written can be read back.
MAX_JOURNAL_BYTES = 64 * 1024 * 1024
_GENERATION_LIMIT = WorkLimit("record.txn_generation_bytes", 32, "bytes")  # the counter's own format
READ_PASSES = 2  # a read, and the one more FR-081 allows when a transaction starts or commits during it

_GENERATION_NAME = "generation"
_JOURNAL_NAME = "journal"
_MANIFEST_NAME = "manifest.json"  # the entry list of a /1 journal, a folder
# a journal being written: `write_atomic`'s temporary file, or a /1 journal's staging folder
_STAGING_PREFIX = ".journal"
_DISCARD_PREFIX = ".discard-"  # a retired journal, renamed away in one step, then removed
_JOURNAL_FORMAT = "benchhand.record-txn.journal/2"
_JOURNAL_FORMAT_1 = "benchhand.record-txn.journal/1"  # the previous release's, read for recovery only
_LENGTH_DIFFERS = "an earlier copy in the journal is missing or has another length than the journal records"
_UNMATCHED = object()  # a target past the text cap or not a regular file: no state a journal records
_GENERATION_TEXT = re.compile(rb"[0-9]{1,20}\n")
_SHA256_HEX = re.compile(r"[0-9a-f]{64}")
_DECISION_ONLY = re.compile(r"DR-[0-9]{3}")
_LAST_DECISION = 999

# A /1 manifest entry: its path, whether that path is a resolved destination, and its earlier bytes' size (None:
# absent).
ManifestEntry = tuple[str, bool, int | None]


@dataclass(frozen=True)
class Journalled:
    """One target of a journal: its path, whether that path is a resolved destination (`destination`, as every
    `/2` entry and a `/1` entry of a later build hold) rather than a record path (`path`, as an early `/1` build
    wrote), its bytes before the transaction (None: absent), and the sha256 of the bytes the transaction leaves
    (None: absent, or unknown, for a `/1` entry)."""

    path: str
    resolved: bool
    earlier: bytes | None
    after_sha256: str | None = None


class RecordTargetExistsError(RecordError):
    """A file a record transaction creates (`RecordTransaction.create`) is there already, or landed at its name
    before the link: the transaction writes nothing, and the file stays as it is."""

    def __init__(self, path: str) -> None:
        super().__init__(
            path,
            "a file is at this new record file's name, so nothing is written over it",
            code="record.path_refused",
        )


class RecordChangedError(RecordError):
    """A file a record transaction replaces (`RecordTransaction.write` with `expect`) no longer holds the bytes its
    new text was built from, as when an editor saved it after the caller read it: the transaction writes nothing,
    and the file stays as it is."""

    def __init__(self, path: str) -> None:
        super().__init__(
            path,
            "the file changed on disk after it was read, so nothing is written over it; read it again and retry",
            code="record.changed_on_disk",
        )
