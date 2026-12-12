# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The record as the flow engine reads it for an evaluation (spec 001, FR-007; ledger 002-M4).

Every record file is validated against its contract through the record store's read (`record/store.py`,
`read_record`) before the engine builds an activation from it. A malformed record gives its findings and no
record, never an exception. Each finding names its file by its project-relative path, with a fixed message: no
value of the file, no parser text and no operating-system text reaches it (FR-064).
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

from benchhand_contracts import Finding, violations

from benchhand_core.flow.findings import UNVALIDATED
from benchhand_core.record import documents
from benchhand_core.record.contracts import shown_location
from benchhand_core.record.errors import (
    RecordColumnError,
    RecordError,
    RecordMissingError,
    RecordReadError,
    RecordRowWidthError,
    RecordSchemaError,
    RecordVersionError,
)
from benchhand_core.record.finding import error
from benchhand_core.record.model import Record
from benchhand_core.record.store import RECORD_VERSION, read_record

_MESSAGES: dict[type[RecordError], str] = {
    RecordMissingError: "this required record file is missing",
    RecordReadError: "this record file can't be read as its format",
    RecordVersionError: f"this record_version isn't one this release reads; it reads record_version {RECORD_VERSION}",
    RecordColumnError: "this CSV file's header doesn't match its contract",
    RecordRowWidthError: "this CSV row has another number of fields than the header",
}


@dataclass(frozen=True)
class EvaluationRecord:
    """The validated record, or None with the findings of every file that didn't read or meet its contract."""

    record: Record | None
    findings: tuple[Finding, ...]


_PROJECT_PATH = (
    "https://benchhand.github.io/benchhand/contracts/common/finding.schema.json#/$defs/ProjectPath"
)


def safe_path(path: str) -> str:
    """`path`, or its nearest folder that is a valid project path when `path` isn't one, such as a file name with
    a backslash: a finding never carries a name it can't hold, and never the raw name."""
    while path and violations(_PROJECT_PATH, path):
        path = path.rsplit("/", 1)[0] if "/" in path else ""
    return path or documents.DESIGN


def error_findings(record_error: RecordError) -> list[Finding]:
    """The findings of `record_error`, each naming its file by a safe project path, with a fixed message."""
    path = safe_path(record_error.path)
    if isinstance(record_error, RecordSchemaError):
        return [
            error(
                record_error.code,
                path,
                f"this value breaks {shown_location(violation.schema_path) or 'its contract'}",
                pointer=violation.pointer,
            )
            for violation in record_error.violations
        ]
    message = _MESSAGES.get(type(record_error), "this record file doesn't meet its contract")
    pointer = "/record_version" if isinstance(record_error, RecordVersionError) else None
    line = record_error.line if isinstance(record_error, RecordRowWidthError) else None
    return [error(record_error.code, path, message, pointer=pointer, line=line)]


def read_evaluation_record(root: Path) -> EvaluationRecord:
    """The record of the project at `root`, validated before any evaluation reads it. Every file is checked, an
    unsupported record version included, and each error gives its findings."""
    try:
        read = read_record(root)
        findings = tuple(finding for found in read.errors for finding in error_findings(found))
        record = None if findings else read.record()
    except (ValueError, RecursionError):
        # A value no validator can judge, or a finding the contract refuses: neither names a file safely.
        message = "the record can't be validated, so no evaluation reads it"
        return EvaluationRecord(None, (error(UNVALIDATED, documents.DESIGN, message),))
    return EvaluationRecord(record, findings)
