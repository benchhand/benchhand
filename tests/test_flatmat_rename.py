# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The sheet provider's package is benchhand-flatmat, in providers/flatmat, imported as benchhand_flatmat (bhn-1u5li)."""

from __future__ import annotations

import subprocess
import tomllib
from pathlib import Path

import yaml
from release_gate import pypi

ROOT = Path(__file__).resolve().parents[1]
OLD_NAMES = r"benchhand-sheet-flatmat|benchhand_sheet_flatmat|providers/sheet-flatmat|provider-sheet-flatmat"
HISTORY = (
    ":!CHANGELOG.md",
    ":!docs/phases",
    ":!docs/migration",
    ":!specs",
    ":!tests/test_flatmat_rename.py",
)
"""Dated history notes and the generated changelog keep the names they were written with. The specs are amended on
branches of their own, so a rename there would conflict with them."""


def test_no_file_outside_the_history_notes_names_the_old_package_folder_import_or_task() -> None:
    found = subprocess.run(
        ["git", "grep", "-l", "-E", OLD_NAMES, "--", ".", *HISTORY],
        cwd=ROOT,
        capture_output=True,
        text=True,
        check=False,
    )
    assert (found.returncode, found.stdout) == (1, "")


def test_the_release_inventory_builds_benchhand_flatmat_from_providers_flatmat() -> None:
    source = next(source for source in pypi.inventory(ROOT) if source.project == "benchhand-flatmat")
    assert (source.kind, source.folder, source.version) == (pypi.OWN, Path("providers/flatmat"), "1.1.0")
    project = tomllib.loads((ROOT / "providers/flatmat/pyproject.toml").read_text(encoding="utf-8"))
    assert project["tool"]["hatch"]["build"]["targets"]["wheel"]["packages"] == ["src/benchhand_flatmat"]
    assert (ROOT / "providers/flatmat/src/benchhand_flatmat/__main__.py").is_file()


def test_the_taskfile_runs_the_providers_tests_as_provider_flatmat() -> None:
    tasks = yaml.safe_load((ROOT / "Taskfile.yml").read_text(encoding="utf-8"))["tasks"]
    assert tasks["provider-flatmat"]["cmds"] == [
        "uv run --project providers/flatmat --locked pytest providers/flatmat/tests -n 4 --dist loadgroup"
    ]
    assert "provider-sheet-flatmat" not in tasks
