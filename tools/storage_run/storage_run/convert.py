# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""A prototype record, converted: the future migrate apply's copy rule (docs/contract/record-migration.md).

Migrate is deprecated, and its apply writes nothing (spec 003, FR-002). `convert_prototype` takes the dry run's
changes of a throwaway copy of a prototype `hw/` record and writes them, with the files the rules left alone, to
`design/` of a project. The tests' `record_support.convert` and the storage run both call it.
"""

from __future__ import annotations

import shutil
import tempfile
from collections.abc import Callable
from pathlib import Path

from benchhand_core.record import documents
from benchhand_core.record.migrate import Migration, MigrationStatus, migrate
from benchhand_core.record.migrate.inventory import is_sealed


def _sealed_history(source_hw: Path) -> Callable[[str, list[str]], set[str]]:
    """A copytree ignore that leaves out the sealed history under hw/, which stays where it lies (FR-005)."""

    def ignore(folder: str, names: list[str]) -> set[str]:
        relative = Path(folder).relative_to(source_hw)
        return {name for name in names if is_sealed(f"{documents.LEGACY}/{(relative / name).as_posix()}")}

    return ignore


def convert_prototype(
    source_hw: Path, root: Path, *, write_refused: bool = False, scratch: Path | None = None
) -> Migration:
    """Write the prototype record at `source_hw`, with the changes of migrate's dry run, to `root`/design, and return
    the dry run. A dry run that refuses writes nothing, unless `write_refused` asks for its changes anyway. Sealed
    history (versions/, checks/, releases/) is not copied. The throwaway copy lies in a fresh folder under `scratch`
    (the system temp folder when None) and is gone on return."""
    design = root / documents.DESIGN
    with tempfile.TemporaryDirectory(prefix="benchhand-convert-", dir=scratch) as folder:
        proto = Path(folder)
        shutil.copytree(source_hw, proto / documents.LEGACY)
        result = migrate(proto)
        if result.status is MigrationStatus.refused and not write_refused:
            return result
        legacy = proto / documents.LEGACY
        shutil.copytree(legacy, design, ignore=_sealed_history(legacy))
    for change in result.changes:
        relative = Path(change.path).relative_to(documents.LEGACY)
        (design / relative).write_bytes(change.after.encode("utf-8"))
    return result
