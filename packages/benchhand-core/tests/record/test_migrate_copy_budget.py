# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The dry run's validation copy is bounded (spec 006 verify review, bhn-mol-592.10; CWE-400): it holds at most
`MAX_COPY_BYTES` in all, and a copy that would pass it, or a read or write that fails, refuses the migration with a
finding instead of filling the temporary volume or aborting with none."""

from __future__ import annotations

import errno
import shutil
import tempfile
from pathlib import Path

import pytest
from benchhand_core.record.migrate import MigrationStatus, inventory, migrate

from .conftest import LAMP_ARM_HW

BUDGET = 64 * 1024


def _project(tmp_path: Path) -> Path:
    root = tmp_path / "project"
    shutil.copytree(LAMP_ARM_HW, root / "hw")
    return root


@pytest.fixture
def temp(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """The temporary folder the dry run makes its copy in."""
    folder = tmp_path / "temp"
    folder.mkdir()
    monkeypatch.setattr(tempfile, "tempdir", str(folder))
    return folder


def test_a_copy_past_its_byte_budget_refuses_the_migration(
    tmp_path: Path, temp: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    root = _project(tmp_path)
    assert migrate(root).status == MigrationStatus.ready
    monkeypatch.setattr(inventory, "MAX_COPY_BYTES", BUDGET)
    (root / "hw" / "docs").mkdir(exist_ok=True)
    (root / "hw" / "docs" / "scan.bin").write_bytes(b"\0" * (BUDGET + 1))
    result = migrate(root)
    assert result.status == MigrationStatus.refused
    [refusal] = result.refusals
    assert (refusal.code, refusal.path) == ("migrate.copy_too_large", "hw/docs/scan.bin")
    assert refusal.message == (
        "the validation copy would pass 65,536 bytes with this file; the dry run copies the record to validate it"
    )
    assert list(temp.iterdir()) == []


def test_the_budget_counts_every_file_of_the_copy(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """No one file is past the budget, but the record's files together are."""
    root = _project(tmp_path)
    total = sum(path.stat().st_size for path in (root / "hw").rglob("*") if path.is_file())
    monkeypatch.setattr(inventory, "MAX_COPY_BYTES", total // 2)
    result = migrate(root)
    assert result.status == MigrationStatus.refused
    assert [refusal.code for refusal in result.refusals] == ["migrate.copy_too_large"]


def test_a_failed_write_of_the_copy_refuses_the_migration_with_a_finding(
    tmp_path: Path, temp: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    root = _project(tmp_path)

    def full(*_args: object) -> int:
        raise OSError(errno.ENOSPC, "No space left on device", str(temp / "secret-host-path"))

    monkeypatch.setattr(inventory, "_stream", full)
    result = migrate(root)
    assert result.status == MigrationStatus.refused
    [refusal] = result.refusals
    assert (refusal.code, refusal.path) == ("migrate.copy_failed", "hw")
    assert (
        refusal.message
        == "the validation copy of the record could not be made: the system refused it (ENOSPC)"
    )
    assert list(temp.iterdir()) == []
