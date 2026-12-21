# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""A link whose target stays inside the project reads, in the record reader and in migrate's validation copy (spec 006
verify review, bhn-mol-592.9)."""

from __future__ import annotations

import shutil
from pathlib import Path

from benchhand_core.record.migrate import MigrationStatus, migrate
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


def test_migrates_validation_copy_copies_a_link_inside_the_project_as_its_file(tmp_path: Path) -> None:
    root = tmp_path / "project"
    shutil.copytree(LAMP_ARM_HW, root / "hw")
    (root / "README.md").write_text("inside\n", encoding="utf-8")
    (root / "hw" / "inside.md").symlink_to("../README.md")
    assert migrate(root).status == MigrationStatus.ready
