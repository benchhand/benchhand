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

import shutil
import tempfile
from collections.abc import Callable
from pathlib import Path

from benchhand_core.record import documents
from benchhand_core.record.migrate import MigrationStatus, migrate
from benchhand_core.record.migrate.inventory import is_sealed


def _sealed_history(source_hw: Path) -> Callable[[str, list[str]], set[str]]:
    """A copytree ignore that leaves out the sealed history under hw/, which stays where it lies (FR-005)."""

    def ignore(folder: str, names: list[str]) -> set[str]:
        relative = Path(folder).relative_to(source_hw)
        return {name for name in names if is_sealed(f"{documents.LEGACY}/{(relative / name).as_posix()}")}

    return ignore


def convert(source_hw: Path, root: Path) -> Path:
    """Write the prototype record at `source_hw`, converted, to `root`/design; return that folder. Sealed
    history (versions/, checks/, releases/) is not copied."""
    design = root / documents.DESIGN
    with tempfile.TemporaryDirectory(prefix="benchhand-test-convert-") as scratch:
        proto = Path(scratch)
        shutil.copytree(source_hw, proto / documents.LEGACY)
        result = migrate(proto)
        assert result.status in (MigrationStatus.ready, MigrationStatus.current), result.refusals
        legacy = proto / documents.LEGACY
        shutil.copytree(legacy, design, ignore=_sealed_history(legacy))
    for change in result.changes:
        relative = Path(change.path).relative_to(documents.LEGACY)
        (design / relative).write_bytes(change.after.encode("utf-8"))
    return design
