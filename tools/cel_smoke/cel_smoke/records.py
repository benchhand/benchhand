# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The copies the smoke works on: the record under `project/design/`, and the record migrated and read.

The record's original is only read. Its copy leaves out the sealed history and the CAD cache (`EXCLUDED`). The
migrated copy follows the future migrate apply's copy rule (`packages/benchhand-core/tests/record_support.py`):
migrate's dry run of a throwaway `hw/` copy, its changes written over a copy of the files it left alone. A refused
dry run still lists its changes, so the migrated copy is written whatever the status, and its refusals are
reported as a finding."""

from __future__ import annotations

import hashlib
import shutil
from collections import Counter
from dataclasses import dataclass
from pathlib import Path

from benchhand_core.flow.records import read_evaluation_record
from benchhand_core.record import documents
from benchhand_core.record.migrate import migrate
from benchhand_core.record.model import Record

EXCLUDED = ("versions", "checks", "releases", ".cad")
"""The top-level folders of a record that the copy leaves out: sealed history and the CAD cache."""
MIGRATION_EXCLUDED = (*EXCLUDED, "motion")
"""The migration's input also leaves out `motion/`, which on the real record is past the validation copy's
512 MiB bound (`record/migrate/inventory.py`, `MAX_COPY_BYTES`)."""


def copy_record(source: Path, destination: Path, excluded: tuple[str, ...] = EXCLUDED) -> int:
    """Copy the record at `source` to `destination`, without the top-level folders in `excluded`; the number of
    files copied."""
    shutil.copytree(
        source,
        destination,
        ignore=lambda folder, names: set(excluded) & set(names) if Path(folder) == source else set(),
    )
    return sum(1 for path in destination.rglob("*") if path.is_file())


def tree_digest(folder: Path) -> str:
    """One SHA-256 over every file under `folder`: its relative path and its bytes, in path order."""
    digest = hashlib.sha256()
    for path in sorted(folder.rglob("*")):
        if path.is_file() and not path.is_symlink():
            digest.update(path.relative_to(folder).as_posix().encode("utf-8") + b"\0")
            with path.open("rb") as stream:
                for chunk in iter(lambda: stream.read(1 << 20), b""):
                    digest.update(chunk)
            digest.update(b"\0")
    return digest.hexdigest()


@dataclass(frozen=True)
class MigratedRecord:
    """The record migrated and read: the migration's status and its refusals by code, the reader's findings by
    code, and the record when it read."""

    status: str
    changes: int
    refusals: Counter[str]
    findings: Counter[str]
    record: Record | None


def migrated_record(source_hw: Path, work: Path) -> MigratedRecord:
    """Migrate the prototype record at `source_hw` under `work`, write the migrated copy to `work/migrated/design`
    and read it with the validating reader."""
    legacy = work / "legacy"
    copy_record(source_hw, legacy / documents.LEGACY, MIGRATION_EXCLUDED)
    migration = migrate(legacy)
    root = work / "migrated"
    design = root / documents.DESIGN
    shutil.copytree(legacy / documents.LEGACY, design)
    for change in migration.changes:
        relative = Path(change.path).relative_to(documents.LEGACY)
        (design / relative).write_bytes(change.after.encode("utf-8"))
    shutil.rmtree(legacy)
    read = read_evaluation_record(root)
    return MigratedRecord(
        migration.status.value,
        len(migration.changes),
        Counter(finding.code for finding in migration.refusals),
        Counter(finding.code for finding in read.findings),
        read.record,
    )
