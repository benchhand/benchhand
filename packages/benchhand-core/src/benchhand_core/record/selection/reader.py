# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The typed record the selection assessment reads (spec 013 FR-014).

The assessment reads the record through `record.store`, which checks every document against its contract before
it builds a typed model. A value of the wrong shape, such as a list where `recommendation.primary` is one
semantic id, is therefore a `record.schema` finding on its document and pointer, and no assessment code runs on
it, so it never crashes one (IR-080).
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

from benchhand_core.record import documents
from benchhand_core.record.errors import RecordMissingError
from benchhand_core.record.finding import Finding
from benchhand_core.record.model import Record
from benchhand_core.record.store import read_record


@dataclass(frozen=True)
class TypedRead:
    """The record, or the findings that keep it from being read: every error `read_record` met, never a raise."""

    record: Record | None
    findings: tuple[Finding, ...] = ()


def read_typed(root: Path) -> TypedRead:
    """The typed record of the project at `root`, or each finding on a document that doesn't read or breaks its
    contract. It takes no lock and writes nothing."""
    if not (root / documents.DESIGN).is_dir():
        missing = RecordMissingError(documents.DESIGN, "the project has no design/ directory")
        return TypedRead(None, tuple(missing.findings()))
    read = read_record(root)
    if read.errors:
        return TypedRead(None, tuple(finding for failure in read.errors for finding in failure.findings()))
    return TypedRead(read.record())
