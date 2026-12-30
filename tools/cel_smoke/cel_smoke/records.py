# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The copies the smoke works on: the record under `project/design/`, and each evaluated record, copied and read.

The record's original is only read. Its copy leaves out the sealed history and the CAD cache (`EXCLUDED`). The
smoke no longer migrates a record: record migrate went in M5.7 slice (d). An evaluated record is read as it is, so
a prototype record at record_version 2 doesn't read, which is a finding. The default example is the reference
lamp-arm record with its frozen conversion laid over it (`packages/benchhand-core/tests/record_support.py`)."""

from __future__ import annotations

import hashlib
import importlib.util
import shutil
import sys
from collections import Counter
from dataclasses import dataclass
from pathlib import Path

from benchhand_core.flow.records import read_evaluation_record
from benchhand_core.record import documents
from benchhand_core.record.model import Record

EXCLUDED = ("versions", "checks", "releases", ".cad")
"""The top-level folders of a record that the copy leaves out: sealed history and the CAD cache."""
CHECKOUT = Path(__file__).resolve().parents[3]
EXAMPLE_HW = CHECKOUT / "reference" / "examples" / "lamp-arm" / "hw"
CORE_TESTS = CHECKOUT / "packages" / "benchhand-core" / "tests"
"""The core tests, whose `record_support.convert` lays the frozen conversion (M5.7 slice (d)) and checks its digest."""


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


def converted_example(root: Path) -> Path:
    """Write the reference lamp-arm record at record_version 3 to `root`/design and return that folder, through the
    core tests' `record_support.convert`, the one place that lays the frozen conversion and checks its digest."""
    sys.path.insert(0, str(CORE_TESTS))  # record_support imports repo_support, which sits beside it
    try:
        spec = importlib.util.spec_from_file_location(
            "cel_smoke_record_support", CORE_TESTS / "record_support.py"
        )
        assert spec is not None and spec.loader is not None
        support = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(support)
    finally:
        sys.path.remove(str(CORE_TESTS))
    return support.convert(EXAMPLE_HW, root)


@dataclass(frozen=True)
class ReadRecord:
    """The record copied and read: the reader's findings by code, and the record when it read."""

    findings: Counter[str]
    record: Record | None


def read_record(source: Path, work: Path) -> ReadRecord:
    """Copy the record at `source` to `work/project/design`, without `EXCLUDED`, and read it with the validating
    reader."""
    root = work / "project"
    copy_record(source, root / documents.DESIGN)
    read = read_evaluation_record(root)
    return ReadRecord(Counter(finding.code for finding in read.findings), read.record)
