# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The behaviour inventory keeps a test module with port work that a later M5.7 slice owes in its checked scope, with no
dependence on the YAML deletion a scan would otherwise find it by (M5.7 slice g took the 46 YAML readers out of scope;
four of them wait for M5.7a or M5.7h)."""

from __future__ import annotations

import copy
from pathlib import Path

import pytest
from release_gate.inventory import (
    REPO_ROOT,
    TABLE_PATH,
    Problem,
    check_inventory,
    layout_problems,
    load_beads,
    load_table,
    row_file,
)

WAITING = {
    "packages/benchhand-core/tests/middleware/test_dispatch.py": "M5.7a",
    "packages/benchhand-core/tests/topopt/test_tool.py": "M5.7a",
    "packages/benchhand-core/tests/api/test_guide_bound.py": "M5.7h",
    "packages/benchhand-core/tests/api/test_release_view_bound.py": "M5.7h",
}


def test_a_module_that_waits_for_a_later_slice_keeps_its_row_checked() -> None:
    table, beads = load_table(), load_beads()
    assert check_inventory(REPO_ROOT, table, beads) == []
    rows = {row["path"]: row.get("bead") for row in table["module"]}
    assert {path: rows[path] for path in WAITING} == WAITING
    without = copy.deepcopy(table)
    without["module"] = [row for row in without["module"] if row["path"] not in WAITING]
    assert check_inventory(REPO_ROOT, without, beads) == sorted(
        Problem("row.missing", path, f"slice {slice_}") for path, slice_ in WAITING.items()
    )


def test_an_entry_that_names_a_missing_test_module_fails() -> None:
    table = load_table()
    table["deleted"][0]["tests"] = [*table["deleted"][0].get("tests", []), "packages/none/tests/test_gone.py"]
    assert Problem(
        "deleted.no_such_test", "packages/none/tests/test_gone.py", table["deleted"][0]["slice"]
    ) in (check_inventory(REPO_ROOT, table, load_beads()))


@pytest.mark.parametrize(
    ("path", "file"),
    [
        ("packages/benchhand-core/tests/release/test_gate.py", "benchhand-core-release.toml"),
        ("packages/benchhand-core/tests/preview/deep/test_x.py", "benchhand-core-preview.toml"),
        ("packages/benchhand-core/tests/test_job_keys.py", "benchhand-core-root.toml"),
        ("packages/benchhand/tests/api/test_provider_cli.py", "benchhand-api.toml"),
        ("providers/freecad/tests/test_runtime_stamp.py", "providers-freecad-root.toml"),
        ("tests/test_registry_merge.py", "tests-root.toml"),
        ("tests/benchmarks/walltime/test_a.py", "tests-benchmarks.toml"),
        ("tools/release/test_x.py", None),
    ],
)
def test_a_row_belongs_in_the_file_of_its_test_subpackage(path: str, file: str | None) -> None:
    assert row_file(path) == file


def _write_table(folder: Path, name: str, *paths: str) -> None:
    rows = "".join(f'[[module]]\npath = "{p}"\ndisposition = "keep"\nreason = "r"\n\n' for p in paths)
    (folder / name).write_text(rows, encoding="utf-8")


def test_the_committed_rows_are_each_in_the_file_of_their_subpackage() -> None:
    assert layout_problems(TABLE_PATH) == []


def test_a_row_in_the_wrong_file_is_refused_and_names_the_file_to_move_it_to(tmp_path: Path) -> None:
    release = "packages/benchhand-core/tests/release/test_gate.py"
    _write_table(tmp_path, "benchhand-core-release.toml", release)
    assert layout_problems(tmp_path) == []
    _write_table(tmp_path, "benchhand-core-kernel.toml", release)
    assert layout_problems(tmp_path) == [
        Problem(
            "row.wrong_file", release, "in benchhand-core-kernel.toml; move it to benchhand-core-release.toml"
        )
    ]


def test_a_row_with_no_tests_folder_and_a_stray_deleted_entry_are_refused(tmp_path: Path) -> None:
    _write_table(tmp_path, "tests-root.toml", "tools/x/test_y.py")
    (tmp_path / "deleted.toml").write_text('[[deleted]]\nslice = "M5.7a"\nmodules = []\n', encoding="utf-8")
    (tmp_path / "tests-fuzz.toml").write_text(
        '[[deleted]]\nslice = "M5.7a"\nmodules = []\n', encoding="utf-8"
    )
    assert [p.code for p in layout_problems(tmp_path)] == ["deleted.wrong_file", "row.no_file"]
