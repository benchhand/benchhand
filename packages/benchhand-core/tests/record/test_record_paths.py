# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The record reader resolves each record path inside the project before it lists or opens it (spec 006 verify
review, bhn-mol-592.9; CWE-59): a linked assembly.yaml, part.yaml or part folder whose target lies outside the
project is refused with `record.path_refused`, its target never read, and a link whose target stays inside reads.
Migrate's read and its validation copy resolve through the same check, so a link that appears after its scan is
refused too."""

from __future__ import annotations

import shutil
from pathlib import Path

import pytest
from benchhand_core.record import store
from benchhand_core.record.migrate import MigrationStatus, inventory, migrate
from benchhand_core.record.store import read_record

from .conftest import LAMP_ARM_HW


def _relink(path: Path, moved: Path) -> None:
    """Move `path` to `moved`, outside the project or inside it, and leave a symbolic link to it in its place."""
    shutil.move(path, moved)
    path.symlink_to(moved)


def _refusals(root: Path) -> list[tuple[str, str]]:
    return [
        (error.code, error.path) for error in read_record(root).errors if error.code == "record.path_refused"
    ]


@pytest.fixture
def opened(monkeypatch: pytest.MonkeyPatch) -> list[Path]:
    """Every file the record reader opens, by the path it passes to `read_regular`."""
    seen: list[Path] = []
    real = store.read_regular

    def spy(path: Path, cap: int) -> bytes:
        seen.append(path)
        return real(path, cap)

    monkeypatch.setattr(store, "read_regular", spy)
    return seen


def test_a_linked_assembly_yaml_outside_the_project_is_refused_unread(
    lamp_arm: Path, tmp_path: Path, opened: list[Path]
) -> None:
    outside = tmp_path / "elsewhere.yaml"
    _relink(lamp_arm / "design" / "assembly.yaml", outside)
    read = read_record(lamp_arm)
    assert _refusals(lamp_arm) == [("record.path_refused", "design/assembly.yaml")]
    assert read.assembly is None
    assert outside.resolve() not in [path.resolve() for path in opened]


def test_a_linked_part_yaml_outside_the_project_is_refused_unread(
    lamp_arm: Path, tmp_path: Path, opened: list[Path]
) -> None:
    outside = tmp_path / "part.yaml"
    _relink(lamp_arm / "design" / "parts" / "LMP-0004" / "part.yaml", outside)
    read = read_record(lamp_arm)
    assert _refusals(lamp_arm) == [("record.path_refused", "design/parts/LMP-0004/part.yaml")]
    assert "LMP-0004" not in read.parts
    assert outside.resolve() not in [path.resolve() for path in opened]


def test_a_linked_part_folder_outside_the_project_is_refused_before_it_is_listed(
    lamp_arm: Path, tmp_path: Path, opened: list[Path]
) -> None:
    outside = tmp_path / "LMP-0004"
    _relink(lamp_arm / "design" / "parts" / "LMP-0004", outside)
    read = read_record(lamp_arm)
    assert _refusals(lamp_arm) == [("record.path_refused", "design/parts/LMP-0004")]
    assert "LMP-0004" not in read.parts
    assert not [path for path in opened if path.resolve().is_relative_to(outside.resolve())]


def test_links_whose_targets_stay_inside_the_project_still_read(lamp_arm: Path) -> None:
    before = read_record(lamp_arm)
    kept = lamp_arm / "kept"
    kept.mkdir()
    _relink(lamp_arm / "design" / "assembly.yaml", kept / "assembly.yaml")
    _relink(lamp_arm / "design" / "parts" / "LMP-0004", kept / "LMP-0004")
    after = read_record(lamp_arm)
    assert _refusals(lamp_arm) == []
    assert after.assembly == before.assembly
    assert after.parts == before.parts


def _scan_missing_links(monkeypatch: pytest.MonkeyPatch) -> None:
    """The scan finds no link out of the project: one made after the walk, which the scan never meets."""
    monkeypatch.setattr(inventory, "_outside", lambda root, link, relative: None)


def test_migrates_read_of_a_rule_file_resolves_it_inside_the_project(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    root = tmp_path / "project"
    shutil.copytree(LAMP_ARM_HW, root / "hw")
    _relink(root / "hw" / "bom.csv", tmp_path / "bom.csv")
    _scan_missing_links(monkeypatch)
    result = migrate(root)
    assert result.status == MigrationStatus.refused
    assert [(f.code, f.path) for f in result.refusals] == [("record.path_refused", "hw/bom.csv")]


def test_migrates_validation_copy_resolves_each_file_inside_the_project(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    root = tmp_path / "project"
    shutil.copytree(LAMP_ARM_HW, root / "hw")
    (tmp_path / "notes.md").write_text("outside\n", encoding="utf-8")
    (root / "hw" / "notes.md").symlink_to(tmp_path / "notes.md")
    _scan_missing_links(monkeypatch)
    result = migrate(root)
    assert result.status == MigrationStatus.refused
    assert [(f.code, f.path) for f in result.refusals] == [("record.path_refused", "hw/notes.md")]


def test_migrates_validation_copy_copies_a_link_inside_the_project_as_its_file(tmp_path: Path) -> None:
    root = tmp_path / "project"
    shutil.copytree(LAMP_ARM_HW, root / "hw")
    (root / "README.md").write_text("inside\n", encoding="utf-8")
    (root / "hw" / "inside.md").symlink_to("../README.md")
    assert migrate(root).status == MigrationStatus.ready
