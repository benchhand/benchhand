# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The behaviour inventory keeps a test module with port work that a later M5.7 slice owes in its checked scope, with no
dependence on the YAML deletion a scan would otherwise find it by (M5.7 slice g took the 46 YAML readers out of scope;
four of them wait for M5.7a or M5.7h)."""

from __future__ import annotations

import copy
from pathlib import Path
from typing import Any

import pytest
from release_gate import inventory
from release_gate.inventory import (
    REPO_ROOT,
    TABLE_PATH,
    Problem,
    check_inventory,
    layout_problems,
    load_beads,
    load_shards,
    merge_shards,
    report,
    row_file,
)

WAITING = {
    "packages/benchhand-core/tests/middleware/test_dispatch.py": "M5.7a",
    "packages/benchhand-core/tests/topopt/test_tool.py": "M5.7a",
    "packages/benchhand-core/tests/api/test_guide_bound.py": "M5.7h",
    "packages/benchhand-core/tests/api/test_release_view_bound.py": "M5.7h",
}


def test_a_module_that_waits_for_a_later_slice_keeps_its_row_checked() -> None:
    rows = {row["path"]: row.get("bead") for row in merge_shards(load_shards(TABLE_PATH))["module"]}
    assert {path: rows.get(path) for path in WAITING} == WAITING


def test_a_module_a_later_slice_names_is_in_scope_without_a_scan_finding_it(tmp_path: Path) -> None:
    """A controlled tree, not the checked-out one: whether every module of the whole tree has its row is the
    release gate's check (`task inventory-check`, docs/testing.md), so a pull request that adds a test module
    doesn't fail here."""
    repo = _repo(tmp_path)
    waiting = "packages/p/tests/test_waits.py"
    (repo / waiting).parent.mkdir(parents=True)
    (repo / waiting).write_text("def test_w() -> None:\n    pass\n", encoding="utf-8")
    (repo / BEADS_FILE).write_text('[[bead]]\nid = "M1.2"\n\n[[bead]]\nid = "M5.7a"\n', encoding="utf-8")
    deleted = f'[[deleted]]\nslice = "M5.7a"\nmodules = ["yaml"]\ntests = ["{waiting}"]\n'
    row = f'[[module]]\npath = "{waiting}"\ndisposition = "port"\nbead = "M5.7a"\nreason = "r"\n'
    shard = repo / TABLE_FOLDER / "tests-root.toml"
    shard.write_text(f"{shard.read_text(encoding='utf-8')}\n{deleted}", encoding="utf-8")
    (repo / TABLE_FOLDER / "p-root.toml").write_text(row, encoding="utf-8")
    table, beads = merge_shards(load_shards(repo / TABLE_FOLDER)), load_beads(repo / BEADS_FILE)
    assert check_inventory(repo, table, beads) == []
    without = copy.deepcopy(table)
    without["module"] = [each for each in without["module"] if each["path"] != waiting]
    assert check_inventory(repo, without, beads) == [Problem("row.missing", waiting, "slice M5.7a")]


def test_an_entry_that_names_a_missing_test_module_fails() -> None:
    table = merge_shards(load_shards(TABLE_PATH))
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


BEADS_FILE = "docs/migration/v8-beads.toml"
TABLE_FOLDER = "docs/migration/behaviour-inventory"
MODULE = "tests/test_a.py"


def _repo(tmp_path: Path, *, file: str = "tests-root.toml") -> Path:
    """A repo with one test module in scope and a one-row table in `file`."""
    (tmp_path / "tests").mkdir()
    (tmp_path / MODULE).write_text("def test_a() -> None:\n    pass\n", encoding="utf-8")
    (tmp_path / "docs/migration").mkdir(parents=True)
    (tmp_path / BEADS_FILE).write_text('[[bead]]\nid = "M1.2"\n', encoding="utf-8")
    folder = tmp_path / TABLE_FOLDER
    folder.mkdir()
    row = f'[[module]]\npath = "{MODULE}"\ndisposition = "keep"\nreason = "r"\n'
    (folder / file).write_text(row, encoding="utf-8")
    return tmp_path


def test_the_committed_rows_are_each_in_the_file_of_their_subpackage() -> None:
    assert layout_problems(load_shards(TABLE_PATH)) == []


def test_a_table_in_its_file_passes(tmp_path: Path) -> None:
    code, text = report(_repo(tmp_path))
    assert (code, text) == (0, "inventory-check: pass: 1 rows cover 1 test modules in scope")


def test_a_table_that_is_one_file_is_incomplete_not_a_pass(tmp_path: Path) -> None:
    repo = _repo(tmp_path)
    folder = repo / TABLE_FOLDER
    table = (folder / "tests-root.toml").read_text(encoding="utf-8")
    (folder / "tests-root.toml").unlink()
    folder.rmdir()
    folder.write_text(table, encoding="utf-8")
    code, text = report(repo)
    assert code == 2
    assert "folder" in text


def test_the_only_row_in_the_wrong_file_fails_the_check_and_names_the_file_to_move_it_to(
    tmp_path: Path,
) -> None:
    code, text = report(_repo(tmp_path, file="wrong.toml"))
    assert code == 1
    assert f"FAIL row.wrong_file {MODULE} (in wrong.toml; move it to tests-root.toml)" in text.splitlines()


def test_a_shard_removed_after_it_is_read_cannot_hide_its_misplaced_row(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    repo = _repo(tmp_path, file="wrong.toml")
    shard = repo / TABLE_FOLDER / "wrong.toml"

    def read_then_remove(folder: Path) -> dict[str, dict[str, Any]]:
        shards = load_shards(folder)
        shard.unlink()
        return shards

    monkeypatch.setattr(inventory, "load_shards", read_then_remove)
    code, text = report(repo)
    assert code == 1
    assert f"row.wrong_file {MODULE}" in text


def test_a_row_with_no_tests_folder_and_a_stray_deleted_entry_fail_the_check(tmp_path: Path) -> None:
    repo = _repo(tmp_path)
    folder = repo / TABLE_FOLDER
    (folder / "tests-root.toml").write_text(
        f'[[module]]\npath = "{MODULE}"\ndisposition = "keep"\nreason = "r"\n\n'
        '[[module]]\npath = "tools/x/test_y.py"\ndisposition = "keep"\nreason = "r"\n',
        encoding="utf-8",
    )
    (folder / "tests-fuzz.toml").write_text('[[deleted]]\nslice = "M1.2"\nmodules = []\n', encoding="utf-8")
    code, text = report(repo)
    assert code == 1
    failing = text.splitlines()
    assert any(line.startswith("FAIL deleted.wrong_file tests-fuzz.toml") for line in failing)
    assert any(line.startswith("FAIL row.no_file tools/x/test_y.py") for line in failing)


def test_a_providers_host_tests_are_not_test_modules_of_the_inventory(tmp_path: Path) -> None:
    for folder in ("tests", "host_tests"):
        (tmp_path / "providers/p" / folder).mkdir(parents=True)
        (tmp_path / "providers/p" / folder / "test_x.py").write_text("", encoding="utf-8")
    assert inventory.test_modules_under(tmp_path, ["providers"]) == ["providers/p/tests/test_x.py"]
