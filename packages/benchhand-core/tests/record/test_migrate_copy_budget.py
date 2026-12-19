# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The dry run's validation copy is bounded (spec 006 verify review, bhn-mol-592.10; CWE-400): it holds at most
`MAX_COPY_BYTES` in all, the rewritten bytes included, and a copy that would pass it, a file that isn't a regular
file, or a read, write or temporary folder that fails, refuses the migration with a finding instead of filling the
temporary volume, blocking on a named pipe or aborting with none."""

from __future__ import annotations

import errno
import os
import shutil
import tempfile
import threading
from pathlib import Path

import pytest
from benchhand_core.record.migrate import Migration, MigrationStatus, inventory, migrate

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
        "the validation copy would pass 65,536 bytes with this file; the dry run copies every record document, "
        "every file a record document names and every file under 1 MiB, outside sealed history"
    )
    assert list(temp.iterdir()) == []


LARGE = 2 * 1024 * 1024  # above the size under which a file is always copied whole


def test_a_large_file_no_record_document_names_does_not_count_against_the_budget(
    tmp_path: Path, temp: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """px53.3: the real record's hw/motion/ holds 1 GB of captures that nothing cites."""
    root = _project(tmp_path)
    monkeypatch.setattr(inventory, "MAX_COPY_BYTES", _copied_total(root) + BUDGET)
    (root / "hw" / "motion").mkdir()
    (root / "hw" / "motion" / "run-01.bin").write_bytes(b"\0" * LARGE)
    result = migrate(root)
    assert result.status == MigrationStatus.ready
    assert [refusal.code for refusal in result.refusals] == []
    assert list(temp.iterdir()) == []


def test_a_large_file_a_record_document_names_is_copied_whole_and_counts(
    tmp_path: Path, temp: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    root = _project(tmp_path)
    monkeypatch.setattr(inventory, "MAX_COPY_BYTES", _copied_total(root) + BUDGET)
    (root / "hw" / "motion").mkdir()
    (root / "hw" / "motion" / "run-01.bin").write_bytes(b"\0" * LARGE)
    with (root / "hw" / "verification.csv").open("a", encoding="utf-8") as table:
        table.write("# evidence: hw/motion/run-01.bin\n")
    result = migrate(root)
    assert result.status == MigrationStatus.refused
    assert [(refusal.code, refusal.path) for refusal in result.refusals] == [
        ("migrate.copy_too_large", "hw/motion/run-01.bin")
    ]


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


def _copied_total(root: Path) -> int:
    """The bytes of the files the dry run copies, as they are on disk."""
    found, _ = inventory.scan(root)
    return sum((root / path).stat().st_size for path in found.readable())


def test_the_budget_counts_the_rewritten_bytes_not_the_bytes_read(
    tmp_path: Path, temp: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A migration rule that grows a file takes a copy that was exactly at budget past it."""
    root = _project(tmp_path)
    changes = migrate(root).changes
    grown = sum(len(change.after.encode("utf-8")) - (root / change.path).stat().st_size for change in changes)
    assert grown > 0
    held = _copied_total(root) + grown
    monkeypatch.setattr(inventory, "MAX_COPY_BYTES", held)
    assert migrate(root).status == MigrationStatus.ready
    monkeypatch.setattr(inventory, "MAX_COPY_BYTES", held - 1)
    result = migrate(root)
    assert result.status == MigrationStatus.refused
    assert [refusal.code for refusal in result.refusals] == ["migrate.copy_too_large"]
    assert list(temp.iterdir()) == []


def test_a_temporary_folder_that_cannot_be_made_refuses_the_migration_with_a_finding(
    tmp_path: Path, temp: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    root = _project(tmp_path)

    def full(**_kwargs: object) -> str:
        raise OSError(errno.ENOSPC, "No space left on device", str(temp / "secret-host-path"))

    monkeypatch.setattr(tempfile, "mkdtemp", full)
    result = migrate(root)
    assert result.status == MigrationStatus.refused
    [refusal] = result.refusals
    assert (refusal.code, refusal.path) == ("migrate.copy_failed", "hw")
    assert "secret-host-path" not in refusal.message
    assert refusal.message.endswith("(ENOSPC)")
    assert list(temp.iterdir()) == []


def _migrate_unblocked(root: Path, pipe: Path) -> Migration:
    """`migrate(root)`, which must return on its own: a run still going after 10 s opened `pipe`, which is then given
    a writer and closed so the stuck thread ends, and the test fails."""
    found: list[Migration] = []
    thread = threading.Thread(target=lambda: found.append(migrate(root)), daemon=True)
    thread.start()
    thread.join(10)
    if thread.is_alive():
        os.close(os.open(pipe, os.O_WRONLY))
        thread.join(10)
        pytest.fail("the dry run blocked opening a named pipe")
    return found[0]


@pytest.mark.parametrize("name", ["hw/docs/pipe.bin", "hw/docs/pipe.yaml"])
def test_a_named_pipe_under_hw_is_refused_without_being_opened(tmp_path: Path, temp: Path, name: str) -> None:
    root = _project(tmp_path)
    (root / "hw" / "docs").mkdir(exist_ok=True)
    os.mkfifo(root / name)
    result = _migrate_unblocked(root, root / name)
    assert result.status == MigrationStatus.refused
    [refusal] = result.refusals
    assert (refusal.code, refusal.path) == ("migrate.copy_failed", name)
    assert "not a regular file" in refusal.message
    assert list(temp.iterdir()) == []


def test_a_link_to_a_named_pipe_in_the_project_is_refused_without_being_opened(
    tmp_path: Path, temp: Path
) -> None:
    root = _project(tmp_path)
    (root / "hw" / "docs").mkdir(exist_ok=True)
    os.mkfifo(root / "hw" / "docs" / "pipe.bin")
    (root / "hw" / "docs" / "link.bin").symlink_to("pipe.bin")
    result = _migrate_unblocked(root, root / "hw" / "docs" / "pipe.bin")
    assert result.status == MigrationStatus.refused
    assert {refusal.code for refusal in result.refusals} == {"migrate.copy_failed"}
    assert list(temp.iterdir()) == []


def test_sealed_history_does_not_count_against_the_budget(
    tmp_path: Path, temp: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Only the files the dry run copies are counted: sealed history is not copied."""
    root = _project(tmp_path)
    monkeypatch.setattr(inventory, "MAX_COPY_BYTES", _copied_total(root) + BUDGET)
    (root / "hw" / "versions").mkdir(exist_ok=True)
    (root / "hw" / "versions" / "big.bin").write_bytes(b"\0" * (4 * BUDGET))
    assert migrate(root).status == MigrationStatus.ready
