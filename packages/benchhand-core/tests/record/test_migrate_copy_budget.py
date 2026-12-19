# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The dry run's validation copy is bounded (spec 006 verify review, bhn-mol-592.10; CWE-400): it holds at most
`MAX_COPY_BYTES` in all, the rewritten bytes included, and a copy that would pass it, a file that isn't a regular
file, or a read, write or temporary folder that fails, refuses the migration with a finding instead of filling the
temporary volume, blocking on a named pipe or aborting with none."""

from __future__ import annotations

import errno
import hashlib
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
        "the validation copy would pass 65,536 bytes with this file; the dry run copies every file under hw/ outside "
        "sealed history whole, except a file over 1 MiB in a folder no validation rule reads (motion/)"
    )
    assert list(temp.iterdir()) == []


LARGE = 2 * 1024 * 1024  # above the size under which every file is copied whole


def _cite(root: Path, cell: str) -> None:
    """Make REQ-002's row a valid `pass` row whose evidence cell is `cell`."""
    table = root / "hw" / "verification.csv"
    row = 'verify both endpoints.",planned,'
    text = table.read_text(encoding="utf-8")
    assert text.count(row) == 1
    table.write_text(text.replace(row, f'verify both endpoints.",pass,{cell}'), encoding="utf-8")


def test_a_large_file_no_record_document_names_does_not_count_against_the_budget(
    tmp_path: Path, temp: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """px53.3: the real record's hw/motion/ holds 1 GB of captures; motion/ is on the allow-list of folders no
    validation rule reads."""
    root = _project(tmp_path)
    monkeypatch.setattr(inventory, "MAX_COPY_BYTES", _copied_total(root) + BUDGET)
    (root / "hw" / "motion").mkdir()
    (root / "hw" / "motion" / "run-01.bin").write_bytes(b"\0" * LARGE)
    result = migrate(root)
    assert result.status == MigrationStatus.ready
    assert [refusal.code for refusal in result.refusals] == []
    assert list(temp.iterdir()) == []


def test_a_large_motion_file_an_evidence_row_cites_is_held_empty_and_the_row_still_validates(
    tmp_path: Path, temp: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """An evidence cell judges only that it names a regular file it can open, so the empty file it is held as gives
    the cell the verdict the file itself would."""
    root = _project(tmp_path)
    monkeypatch.setattr(inventory, "MAX_COPY_BYTES", _copied_total(root) + BUDGET)
    (root / "hw" / "motion").mkdir()
    (root / "hw" / "motion" / "run-01.bin").write_bytes(b"\0" * LARGE)
    _cite(root, "design/motion/run-01.bin")
    result = migrate(root)
    assert result.status == MigrationStatus.ready
    assert [refusal.code for refusal in result.refusals] == []


def test_a_large_motion_file_whose_read_fails_refuses_the_copy_rather_than_standing_in(
    tmp_path: Path, temp: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A stand-in is made only after the file reads as the evidence probe would read it, so a file that opens but
    whose read fails refuses the dry run, as validation of the file itself would."""
    root = _project(tmp_path)
    monkeypatch.setattr(inventory, "MAX_COPY_BYTES", _copied_total(root) + BUDGET)
    (root / "hw" / "motion").mkdir()
    bad = root / "hw" / "motion" / "run-01.bin"
    bad.write_bytes(b"\0" * LARGE)
    _cite(root, "design/motion/run-01.bin")
    real = os.read

    def failing(fd: int, size: int) -> bytes:
        if os.fstat(fd).st_ino == bad.stat().st_ino:
            raise OSError(errno.EIO, "input/output error")
        return real(fd, size)

    monkeypatch.setattr(os, "read", failing)
    result = migrate(root)
    assert result.status != MigrationStatus.ready
    assert list(temp.iterdir()) == []


@pytest.mark.parametrize("cited", [False, True], ids=["uncited", "cited by an evidence row"])
def test_a_large_file_outside_the_unread_folders_is_copied_whole_and_counts(
    tmp_path: Path, temp: Path, monkeypatch: pytest.MonkeyPatch, cited: bool
) -> None:
    """Only a folder on the allow-list holds a large file empty: a file anywhere else may be read by a rule."""
    root = _project(tmp_path)
    monkeypatch.setattr(inventory, "MAX_COPY_BYTES", _copied_total(root) + BUDGET)
    (root / "hw" / "docs").mkdir(exist_ok=True)
    (root / "hw" / "docs" / "scan.bin").write_bytes(b"\0" * LARGE)
    if cited:
        _cite(root, "design/docs/scan.bin")
    result = migrate(root)
    assert result.status == MigrationStatus.refused
    assert [(refusal.code, refusal.path) for refusal in result.refusals] == [
        ("migrate.copy_too_large", "hw/docs/scan.bin")
    ]
    assert list(temp.iterdir()) == []


def test_a_large_source_artifact_whose_recorded_hash_is_stale_is_intent_source_artifact(
    tmp_path: Path,
) -> None:
    """r1 P1: a capture job replaced an empty placeholder with a large file and left its recorded hash. The fact
    names it by a spelling the contract accepts and the validator resolves, with an empty part, so no raw text of
    a record document holds the path on disk. The copy holds its bytes, and the hash check fails as on the record."""
    root = _project(tmp_path)
    part = root / "hw" / "parts" / "LMP-0002" / "part.yaml"
    cited = 'sources: [{kind: decision, reference: "DR-001", decision: DR-001}]}'
    stale = hashlib.sha256(b"").hexdigest()
    capture = (
        '{kind: datasheet, reference: "Capture", artifact: "parts/LMP-0002/sources//capture.bin", sha256: '
    )
    text = part.read_text(encoding="utf-8")
    assert text.count(cited) == 1
    part.write_text(text.replace(cited, f"{cited[:-2]}, {capture}{stale}}}]}}"), encoding="utf-8")
    (root / "hw" / "parts" / "LMP-0002" / "sources").mkdir()
    artifact = root / "hw" / "parts" / "LMP-0002" / "sources" / "capture.bin"
    artifact.write_bytes(b"")
    assert migrate(root).status == MigrationStatus.ready
    artifact.write_bytes(b"\1" * LARGE)
    result = migrate(root)
    assert result.status == MigrationStatus.refused
    assert [(refusal.code, refusal.path, refusal.pointer) for refusal in result.refusals] == [
        (
            "intent.source_artifact",
            "design/parts/LMP-0002/part.yaml",
            "/intent/route/0/setup/stock/grade/sources/1/artifact",
        )
    ]


def test_a_markdown_decision_over_1_mib_is_copied_whole(tmp_path: Path) -> None:
    """r1 P2: the validator reads each decisions/DR-*.md. One the rules leave as it is, past 1 MiB, is copied whole:
    held empty, it would have no front matter."""
    root = _project(tmp_path)
    name = "hw/decisions/DR-003-press-fit-pivot-pins.md"
    [change] = [change for change in migrate(root).changes if change.path == name]
    (root / name).write_text(
        change.after + "\n" + "A measured detail of the press fit.\n" * 40_000, encoding="utf-8"
    )
    assert (root / name).stat().st_size > LARGE // 2
    result = migrate(root)
    assert name not in [change.path for change in result.changes]
    assert result.status == MigrationStatus.ready
    assert [refusal.code for refusal in result.refusals] == []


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
    # the scan refuses a link to anything but a file before the copy is made, so the pipe is never reached
    assert {refusal.code for refusal in result.refusals} == {"migrate.unsupported_layout"}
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
