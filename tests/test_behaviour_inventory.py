# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The M1.2 behaviour inventory (constitution VIII; design-v8.2 section 14, M1.2; bead bhn-yxm1r.2).

`docs/migration/behaviour-inventory/` gives every test module of the migration one of three dispositions. The check
derives the scope from the paths M1.2 names and from each module's imports (`behaviour_inventory_support`), and fails
when the table and the tree disagree. The scratch-tree tests show that each way of disagreeing is reported, by its code.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest
from behaviour_inventory_support import (
    REPO_ROOT,
    Problem,
    check_inventory,
    load_beads,
    load_table,
    make_resolver,
    path_scope,
    slice_rows,
)

# --- the real table ---------------------------------------------------------------------------------------------------


def test_the_checked_in_table_agrees_with_the_tree() -> None:
    """PR-justified: a test module added or changed without its row, a keep row that imports code M5.7 deletes or a
    port row naming a bead that doesn't exist must fail before the merge, because the M5.7 slices read their rows to
    know what to port or retire and a scratch tree can't see a source edit that leaves this table stale; the scan parses
    every test module outside the four folders once.
    """
    assert check_inventory(REPO_ROOT, load_table(), load_beads()) == []


# --- a scratch tree: each way of disagreeing is reported ---------------------------------------------------------------

FILES = {
    "packages/core/src/benchhand_core/__init__.py": "",
    "packages/core/src/benchhand_core/kept.py": "",
    "packages/core/src/benchhand_core/gone/__init__.py": "",
    "packages/core/src/benchhand_core/gone/old.py": "",
    "packages/core/tests/helper.py": "from benchhand_core.gone import old\n",
    "packages/core/tests/test_clean.py": "import benchhand_core.kept\n",
    "packages/core/tests/test_direct.py": "from benchhand_core.gone.old import thing\n",
    "packages/core/tests/test_via_helper.py": "import helper\n",
    "tests/test_by_path.py": "import benchhand_core.kept\n",
}
CLEAN, DIRECT, VIA_HELPER, BY_PATH = (
    "packages/core/tests/test_clean.py",
    "packages/core/tests/test_direct.py",
    "packages/core/tests/test_via_helper.py",
    "tests/test_by_path.py",
)
BEADS = {
    "bead": [
        {"id": "M3.7", "title": "jobs"},
        {"id": "M5.7e", "title": "flow"},
        {"id": "M5.7g", "title": "yaml"},
    ]
}


def _row(path: str, disposition: str, bead: str = "", **extra: Any) -> dict[str, Any]:
    row: dict[str, Any] = {"path": path, "disposition": disposition, "reason": "a reason", **extra}
    if bead:
        row["bead"] = bead
    return row


def _table(*rows: dict[str, Any], deleted: list[dict[str, Any]] | None = None) -> dict[str, Any]:
    gone = {"slice": "M5.7e", "source": "§13", "modules": ["benchhand_core.gone"]}
    return {"deleted": deleted or [gone], "module": list(rows)}


def _check(root: Path, table: dict[str, Any], beads: dict[str, Any] = BEADS) -> list[Problem]:
    return check_inventory(root, table, beads)


def _write(root: Path, files: dict[str, str]) -> Path:
    for relative, text in files.items():
        target = root / relative
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(text, encoding="utf-8")
    return root


GOOD = (_row(DIRECT, "port", "M5.7e"), _row(VIA_HELPER, "retire"), _row(BY_PATH, "keep"))


@pytest.fixture
def scratch(tmp_path: Path) -> Path:
    return _write(tmp_path, FILES)


def test_the_scope_is_the_paths_plus_the_modules_that_import_deleted_code(scratch: Path) -> None:
    """A module of the paths and a module that imports a deleted module, directly or through a helper, need a row;
    a module that imports only kept code does not."""
    assert _check(scratch, _table(*GOOD)) == []
    assert [p.code for p in _check(scratch, _table())] == ["row.missing"] * 3


def test_a_module_in_scope_without_a_row_is_reported_with_why_it_is_in_scope(scratch: Path) -> None:
    problems = _check(scratch, _table(GOOD[0], GOOD[1]))
    assert problems == [Problem("row.missing", BY_PATH, "path")]
    problems = _check(scratch, _table(GOOD[0], GOOD[2]))
    assert problems == [Problem("row.missing", VIA_HELPER, "imports")]


@pytest.mark.parametrize(
    ("path", "in_scope"),
    [
        ("packages/benchhand-core/tests/storage/test_a.py", True),
        ("packages/benchhand-core/tests/storage/deep/test_b.py", True),
        ("packages/benchhand-core/tests/record/test_c.py", True),
        ("packages/benchhand-core/tests/flow/test_d.py", True),
        ("packages/benchhand-core/tests/test_job_e.py", True),
        ("packages/benchhand-core/tests/test_supervisor_modes.py", True),
        ("packages/benchhand-core/tests/test_process_support.py", True),
        ("tests/fuzz/test_f.py", True),
        ("packages/benchhand-core/tests/jobs/test_nowhere.py", False),
        ("packages/benchhand-core/tests/test_other.py", False),
        ("packages/benchhand-core/tests/test_jobs_not_a_prefix.py", False),
        ("packages/benchhand-core/tests/storage_like/test_g.py", False),
    ],
)
def test_the_path_rules_of_m1_2_reach_each_folder_and_the_jobs_tests(
    tmp_path: Path, path: str, in_scope: bool
) -> None:
    """There is no `KT/jobs/`: the jobs tests are named by file, so a file in a folder of that name is out of scope."""
    _write(tmp_path, {path: "x = 1\n"} | {k: v for k, v in FILES.items() if "/src/" in k})
    assert (path in path_scope(tmp_path)) is in_scope
    expected = [Problem("row.missing", path, "path")] if in_scope else []
    assert _check(tmp_path, _table()) == expected
    row = _row(path, "retire")
    assert _check(tmp_path, _table(row)) == ([] if in_scope else [Problem("row.out_of_scope", path)])


def test_a_row_for_a_module_that_does_not_exist_is_reported(scratch: Path) -> None:
    problems = _check(scratch, _table(*GOOD, _row("tests/test_gone.py", "retire")))
    assert problems == [Problem("row.no_such_module", "tests/test_gone.py")]


def test_a_row_for_a_module_outside_the_scope_is_reported(scratch: Path) -> None:
    problems = _check(scratch, _table(*GOOD, _row(CLEAN, "keep")))
    assert problems == [Problem("row.out_of_scope", CLEAN)]


def test_a_module_with_two_rows_is_reported(scratch: Path) -> None:
    problems = _check(scratch, _table(*GOOD, _row(BY_PATH, "keep")))
    assert problems == [Problem("row.duplicate", BY_PATH)]


@pytest.mark.parametrize("disposition", ["delete", "Port", "", None])
def test_a_disposition_other_than_the_three_is_reported(scratch: Path, disposition: str | None) -> None:
    bad = _row(BY_PATH, "keep") | {"disposition": disposition}
    problems = _check(scratch, _table(GOOD[0], GOOD[1], bad))
    assert problems == [Problem("row.bad_disposition", BY_PATH, repr(disposition))]


def test_a_port_row_without_a_bead_is_reported(scratch: Path) -> None:
    problems = _check(scratch, _table(_row(DIRECT, "port"), GOOD[1], GOOD[2]))
    assert problems == [Problem("port.no_bead", DIRECT)]


def test_a_retire_row_that_names_a_bead_is_reported(scratch: Path) -> None:
    problems = _check(scratch, _table(GOOD[0], _row(VIA_HELPER, "retire", "M3.7"), GOOD[2]))
    assert problems == [Problem("retire.has_bead", VIA_HELPER, "M3.7")]


def test_a_keep_row_may_name_the_bead_that_consumes_its_code(scratch: Path) -> None:
    assert _check(scratch, _table(GOOD[0], GOOD[1], _row(BY_PATH, "keep", "M3.7"))) == []


@pytest.mark.parametrize("path", [DIRECT, VIA_HELPER])
def test_a_keep_row_that_imports_deleted_code_is_reported(scratch: Path, path: str) -> None:
    rows = {DIRECT: GOOD[0], VIA_HELPER: GOOD[1]} | {path: _row(path, "keep")}
    problems = _check(scratch, _table(*rows.values(), GOOD[2]))
    assert [(p.code, p.path) for p in problems] == [("keep.imports_deleted", path)]
    assert "benchhand_core.gone.old" in problems[0].detail


def test_a_deleted_entry_that_names_no_module_is_reported(scratch: Path) -> None:
    table = _table(*GOOD)
    table["deleted"][0]["modules"].append("benchhand_core.typo")
    assert _check(scratch, table) == [Problem("deleted.no_such_module", "benchhand_core.typo", "M5.7e")]


def test_a_field_the_table_does_not_define_is_reported(scratch: Path) -> None:
    """The o3 marker went when the owner kept the CEL flow graph: a row that still carries it is out of date."""
    stale = _row(VIA_HELPER, "retire") | {"o3": "flip-if-cel"}
    problems = _check(scratch, _table(GOOD[0], stale, GOOD[2]))
    assert problems == [Problem("row.unknown_key", VIA_HELPER, "o3")]


def test_a_reason_is_one_non_empty_line(scratch: Path) -> None:
    for reason in ("", "  ", "two\nlines"):
        bad = _row(BY_PATH, "keep") | {"reason": reason}
        assert _check(scratch, _table(GOOD[0], GOOD[1], bad)) == [
            Problem("row.bad_reason", BY_PATH, "a reason is one non-empty line")
        ]


def test_the_resolver_reads_a_symbol_a_package_re_exports_as_its_module(scratch: Path) -> None:
    (scratch / "packages/core/src/benchhand_core/gone/__init__.py").write_text("from .old import thing\n")
    (scratch / "packages/core/tests/test_reexport.py").write_text("from benchhand_core.gone import thing\n")
    resolver = make_resolver(scratch)
    assert resolver.origin("benchhand_core.gone.thing") == "benchhand_core.gone.old"


# --- the beads a row may name are listed apart from the table ---------------------------------------------------------


def test_a_port_row_whose_bead_is_not_in_the_bead_mapping_is_reported(scratch: Path) -> None:
    problems = _check(scratch, _table(_row(DIRECT, "port", "M9.9"), GOOD[1], GOOD[2]))
    assert problems == [Problem("bead.unknown", DIRECT, "M9.9")]


def test_a_bead_the_table_itself_declares_does_not_exist(scratch: Path) -> None:
    """The mapping is a separate file: a `[[bead]]` entry in the inventory table makes no bead exist."""
    table = _table(_row(DIRECT, "port", "M9.9"), GOOD[1], GOOD[2]) | {"bead": [{"id": "M9.9", "title": "x"}]}
    assert _check(scratch, table) == [Problem("bead.unknown", DIRECT, "M9.9")]


def test_a_placeholder_is_not_a_bead_even_when_the_mapping_lists_it(scratch: Path) -> None:
    placeholder = "M2 or M3 flow port (design-v8.3, number to follow)"
    beads = {"bead": [*BEADS["bead"], {"id": placeholder, "title": "to be numbered"}]}
    problems = _check(scratch, _table(_row(DIRECT, "port", placeholder), GOOD[1], GOOD[2]), beads)
    assert [p.code for p in problems] == ["bead.bad_id"]
    assert problems[0].path == placeholder


@pytest.mark.parametrize("bead", ["M2.7", "M5.7h", "bhn-yxm1r.8", "bhn-abc"])
def test_a_milestone_or_a_ledger_id_is_a_well_formed_bead(scratch: Path, bead: str) -> None:
    beads = {"bead": [*BEADS["bead"], {"id": bead, "title": "t", "ledger": "bhn-yxm1r.2"}]}
    assert _check(scratch, _table(*GOOD), beads) == []


def test_a_bad_ledger_id_and_a_duplicate_bead_are_reported(scratch: Path) -> None:
    beads = {
        "bead": [
            *BEADS["bead"],
            {"id": "M3.7", "title": "again"},
            {"id": "M2.7", "title": "t", "ledger": "x y"},
        ]
    }
    assert [p.code for p in _check(scratch, _table(*GOOD), beads)] == ["bead.bad_ledger", "bead.duplicate"]


# --- PyYAML, flags.yaml and the slice a row belongs to -----------------------------------------------------------------

YAML_DELETED = {
    "slice": "M5.7g",
    "source": "§13",
    "modules": ["yaml"],
    "import_roots": ["packages"],
    "assets": ["flags.yaml"],
}
YAML_FILES = {
    "pyproject.toml": '[tool.pytest.ini_options]\npythonpath = ["tools/gen"]\n',
    "tools/gen/yamltool.py": "import yaml\nFLAGS = 'flags.yaml'\n",
    "packages/core/src/benchhand_core/__init__.py": "",
    "packages/core/tests/test_yaml_import.py": "import yaml\n",
    "packages/core/tests/test_yaml_from.py": "from yaml import safe_load\n",
    "packages/core/tests/test_flags_asset.py": "PATH = 'flags.yaml'\n",
    "packages/core/tests/test_via_tool.py": "import yamltool\n",
    "tests/test_ci_workflow.py": "import yaml\n",
}
YAML_IMPORT, YAML_FROM, ASSET, VIA_TOOL, CI = (
    "packages/core/tests/test_yaml_import.py",
    "packages/core/tests/test_yaml_from.py",
    "packages/core/tests/test_flags_asset.py",
    "packages/core/tests/test_via_tool.py",
    "tests/test_ci_workflow.py",
)


@pytest.fixture
def yaml_tree(tmp_path: Path) -> Path:
    return _write(tmp_path, YAML_FILES)


def _yaml_table(*rows: dict[str, Any]) -> dict[str, Any]:
    return _table(*rows, deleted=[YAML_DELETED])


YAML_ROWS = (
    _row(YAML_IMPORT, "port", "M5.7g"),
    _row(YAML_FROM, "port", "M5.7g"),
    _row(ASSET, "port", "M5.7g"),
    _row(CI, "keep"),
)


def test_a_test_module_under_packages_that_imports_pyyaml_is_in_scope_and_cannot_be_kept(
    yaml_tree: Path,
) -> None:
    """M5.7g leaves `rg -n "import yaml" packages/` empty, so a package test that imports it needs a row."""
    assert [p.code for p in _check(yaml_tree, _yaml_table(YAML_ROWS[2], YAML_ROWS[3]))] == ["row.missing"] * 2
    kept = _yaml_table(_row(YAML_IMPORT, "keep"), YAML_ROWS[1], YAML_ROWS[2], YAML_ROWS[3])
    problems = _check(yaml_tree, kept)
    assert [(p.code, p.path) for p in problems] == [("keep.imports_deleted", YAML_IMPORT)]
    assert "yaml (under yaml)" in problems[0].detail


def test_dev_tooling_that_keeps_pyyaml_is_no_deleted_import(yaml_tree: Path) -> None:
    """A test under tests/ and a generator under tools/ parse CI and contract YAML, which v8 keeps."""
    assert _check(yaml_tree, _yaml_table(*YAML_ROWS)) == []
    assert VIA_TOOL not in {p.path for p in _check(yaml_tree, _yaml_table(*YAML_ROWS))}
    assert CI in path_scope(yaml_tree)


def test_a_test_module_that_names_a_changed_asset_is_in_scope_and_may_be_kept(yaml_tree: Path) -> None:
    """flags.yaml becomes flags.json in M5.7g: a module that names it is in scope, and keeping it is allowed,
    because the slice edits its path while the behaviour stays."""
    assert _check(yaml_tree, _yaml_table(YAML_ROWS[0], YAML_ROWS[1], YAML_ROWS[3])) == [
        Problem("row.missing", ASSET, "imports")
    ]
    assert _check(yaml_tree, _yaml_table(*YAML_ROWS[:2], _row(ASSET, "keep"), YAML_ROWS[3])) == []


def test_slice_rows_lists_the_rows_each_slice_must_port_or_retire_first(yaml_tree: Path) -> None:
    selected = slice_rows(yaml_tree, _yaml_table(*YAML_ROWS))
    assert selected == {"M5.7g": sorted([YAML_IMPORT, YAML_FROM, ASSET])}


def test_a_row_names_the_slice_of_a_dependence_no_scan_sees(scratch: Path) -> None:
    """A subprocess, a docs page: the row's own `slice` puts it in the slice's rows."""
    named = _row(BY_PATH, "retire", slice="M5.7e")
    table = _table(GOOD[0], GOOD[1], named)
    assert _check(scratch, table) == []
    assert slice_rows(scratch, table) == {"M5.7e": sorted([DIRECT, VIA_HELPER, BY_PATH])}
    listed = _table(GOOD[0], GOOD[1], _row(BY_PATH, "keep", slice=["M5.7e"]))
    assert slice_rows(scratch, listed)["M5.7e"] == sorted([DIRECT, VIA_HELPER, BY_PATH])


def test_a_row_that_names_a_slice_the_table_does_not_delete_is_reported(scratch: Path) -> None:
    table = _table(GOOD[0], GOOD[1], _row(BY_PATH, "retire", slice="M5.7z"))
    assert _check(scratch, table) == [Problem("row.bad_slice", BY_PATH, "M5.7z")]


# --- the table is a folder of files, one per area ----------------------------------------------------------------------


def test_a_table_folder_merges_the_deleted_entries_and_module_rows_of_all_its_files(tmp_path: Path) -> None:
    (tmp_path / "deleted.toml").write_text(
        '[[deleted]]\nslice = "M5.7a"\nmodules = ["pkg.old"]\n', encoding="utf-8"
    )
    (tmp_path / "area-a.toml").write_text(
        '[[module]]\npath = "a/tests/test_a.py"\ndisposition = "retire"\nreason = "gone"\n', encoding="utf-8"
    )
    (tmp_path / "area-b.toml").write_text(
        '[[module]]\npath = "b/tests/test_b.py"\ndisposition = "keep"\nreason = "stays"\n', encoding="utf-8"
    )
    (tmp_path / "notes.txt").write_text("not a table", encoding="utf-8")

    assert load_table(tmp_path) == {
        "deleted": [{"slice": "M5.7a", "modules": ["pkg.old"]}],
        "module": [
            {"path": "a/tests/test_a.py", "disposition": "retire", "reason": "gone"},
            {"path": "b/tests/test_b.py", "disposition": "keep", "reason": "stays"},
        ],
    }


def test_a_table_folder_file_with_another_top_level_key_is_refused(tmp_path: Path) -> None:
    (tmp_path / "area.toml").write_text('[[modules]]\npath = "a/tests/test_a.py"\n', encoding="utf-8")

    with pytest.raises(
        ValueError, match=r"area\.toml: `modules` is not a \[\[deleted\]\] or \[\[module\]\] table"
    ):
        load_table(tmp_path)


def test_an_empty_table_folder_is_an_empty_table(
    tmp_path: Path,
) -> None:
    assert load_table(tmp_path) == {"deleted": [], "module": []}
