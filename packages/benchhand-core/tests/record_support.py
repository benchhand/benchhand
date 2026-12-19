# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""A prototype record, converted for a test: the future migrate apply's copy rule, done by the test.

Migrate is deprecated, and its apply writes nothing (spec 003, FR-002). A test that needs a record at the
current record version takes the dry run's changes of a throwaway copy of a prototype `hw/` record and writes
them, with the files the rules left alone, to `design/` of the test project. That is the rule a future apply
follows: copy `hw/` to `design/` and leave `hw/` untouched (docs/contract/record-migration.md).
"""

from __future__ import annotations

from pathlib import Path

from benchhand_core.record import documents
from benchhand_core.record.migrate import MigrationStatus
from storage_run.convert import convert_prototype


def convert(source_hw: Path, root: Path) -> Path:
    """Write the prototype record at `source_hw`, converted, to `root`/design; return that folder. Sealed
    history (versions/, checks/, releases/) is not copied. A record whose dry run refuses fails the test before anything is written."""
    result = convert_prototype(source_hw, root)
    assert result.status in (MigrationStatus.ready, MigrationStatus.current), result.refusals
    return root / documents.DESIGN
