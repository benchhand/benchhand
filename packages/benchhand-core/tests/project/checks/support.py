# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""Helpers of the save-check tests: a copy of the lamp-fdm fixture to edit, and the findings of a check as plain
tuples."""

from __future__ import annotations

import shutil
from pathlib import Path

from benchhand_contracts.models.process.check_result_schema import CheckResult
from benchhand_core.project.checks.run import check_project
from repo_support import CHECKOUT

LAMP = CHECKOUT / "tests" / "fixtures" / "lamp-fdm"
LMP_0010 = "parts/LMP-0010/part.toml"
SOURCED = 'finish = "Cleaned"\nmanufacturer = "Acme Inserts"\nmpn = "HS-M10-12"\n'


def lamp(tmp_path: Path) -> Path:
    """A copy of the lamp-fdm fixture. LMP-0010 is left as the fixture has it: its sourcing is unresolved."""
    root = tmp_path / "lamp"
    shutil.copytree(LAMP, root)
    return root


def unsourced_lamp(tmp_path: Path) -> Path:
    """The lamp with the ``sourcing`` line of LMP-0010 removed: a bought part that states nothing of its gap."""
    root = lamp(tmp_path)
    file = root / LMP_0010
    lines = file.read_text(encoding="utf-8").splitlines(keepends=True)
    stated = [line for line in lines if line.startswith("sourcing = ")]
    assert len(stated) == 1, stated
    file.write_text("".join(line for line in lines if line not in stated), encoding="utf-8")
    return root


def orderable_lamp(tmp_path: Path) -> Path:
    """The unsourced lamp with LMP-0010 given a manufacturer and an mpn, so no save check has a finding."""
    root = unsourced_lamp(tmp_path)
    edit(root, LMP_0010, 'finish = "Cleaned"\n', SOURCED)
    return root


def edit(root: Path, relative: str, old: str, new: str) -> None:
    """Replace the one place ``old`` stands in the file."""
    file = root / relative
    text = file.read_text(encoding="utf-8")
    assert text.count(old) == 1, f"{old!r} stands {text.count(old)} times in {relative}"
    file.write_text(text.replace(old, new), encoding="utf-8")


def append(root: Path, relative: str, text: str) -> None:
    file = root / relative
    file.write_text(file.read_text(encoding="utf-8") + text, encoding="utf-8")


def save_checks(root: Path) -> dict[str, CheckResult]:
    """The three save results of the project at ``root``, by check."""
    return {each.check: each for each in check_project(root)}


def findings(result: CheckResult) -> list[tuple[str, str, str | None]]:
    """The findings of a result as (status, code, subject), in order."""
    return [
        (each["status"], each["code"], each.get("subject"))
        for each in (result.report or {}).get("findings", [])
    ]
