# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The M1.2 behaviour inventory (constitution VIII; design-v8.2 section 14, M1.2; bead bhn-yxm1r.2).

`docs/migration/behaviour-inventory.toml` gives every test module of the migration one of three dispositions. The check
derives the scope from the paths M1.2 names and from each module's imports (`behaviour_inventory_support`), and fails
when the table and the tree disagree. The scratch-tree tests show that each way of disagreeing is reported, by its code.
"""

from __future__ import annotations

from collections import Counter
from pathlib import Path
from typing import Any

import pytest
from behaviour_inventory_support import (
    CORE_TESTS,
    REPO_ROOT,
    Problem,
    check_inventory,
    load_table,
    make_resolver,
    path_scope,
)

# --- the real table ---------------------------------------------------------------------------------------------------


def test_the_checked_in_table_agrees_with_the_tree() -> None:
    """PR-justified: a test module added or changed without its row, or a keep row that imports code M5.7 deletes,
    must fail before the merge, because the M5.7 slices read their rows to know what to port or retire; the scan parses
    every test module outside the four folders once, about 3 s.
    """
    assert check_inventory(REPO_ROOT, load_table()) == []


def test_the_table_uses_each_of_the_three_dispositions() -> None:
    counts = Counter(row["disposition"] for row in load_table()["module"])
    assert set(counts) == {"port", "retire", "keep"}


def test_the_paths_of_m1_2_reach_each_folder_and_the_jobs_tests() -> None:
    scope = path_scope(REPO_ROOT)
    groups = {
        "storage": f"{CORE_TESTS}/storage/",
        "record": f"{CORE_TESTS}/record/",
        "flow": f"{CORE_TESTS}/flow/",
        "tests": "tests/",
        "jobs": f"{CORE_TESTS}/test_job_",
    }
    found = {name: sum(path.startswith(prefix) for path in scope) for name, prefix in groups.items()}
    assert all(found.values()), found
    assert f"{CORE_TESTS}/test_supervisor_modes.py" in scope
    assert f"{CORE_TESTS}/test_process_support.py" in scope
    assert not any(path.startswith(f"{CORE_TESTS}/jobs/") for path in scope)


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


def _row(path: str, disposition: str, bead: str = "", **extra: str) -> dict[str, Any]:
    row: dict[str, Any] = {"path": path, "disposition": disposition, "reason": "a reason", **extra}
    if bead:
        row["bead"] = bead
    return row


def _table(*rows: dict[str, Any]) -> dict[str, Any]:
    return {
        "deleted": [{"slice": "M5.7e", "source": "§13", "modules": ["benchhand_core.gone"]}],
        "bead": [{"id": "M3.7", "title": "jobs"}, {"id": "M5.7e", "title": "flow"}],
        "module": list(rows),
    }


GOOD = (_row(DIRECT, "port", "M5.7e"), _row(VIA_HELPER, "retire"), _row(BY_PATH, "keep"))


@pytest.fixture
def scratch(tmp_path: Path) -> Path:
    for relative, text in FILES.items():
        target = tmp_path / relative
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(text, encoding="utf-8")
    return tmp_path


def test_the_scope_is_the_paths_plus_the_modules_that_import_deleted_code(scratch: Path) -> None:
    """A module of the paths and a module that imports a deleted module, directly or through a helper, need a row;
    a module that imports only kept code does not."""
    assert check_inventory(scratch, _table(*GOOD)) == []
    assert [p.code for p in check_inventory(scratch, _table())] == ["row.missing"] * 3


def test_a_module_in_scope_without_a_row_is_reported_with_why_it_is_in_scope(scratch: Path) -> None:
    problems = check_inventory(scratch, _table(GOOD[0], GOOD[1]))
    assert problems == [Problem("row.missing", BY_PATH, "path")]
    problems = check_inventory(scratch, _table(GOOD[0], GOOD[2]))
    assert problems == [Problem("row.missing", VIA_HELPER, "imports")]


def test_a_row_for_a_module_that_does_not_exist_is_reported(scratch: Path) -> None:
    problems = check_inventory(scratch, _table(*GOOD, _row("tests/test_gone.py", "retire")))
    assert problems == [Problem("row.no_such_module", "tests/test_gone.py")]


def test_a_row_for_a_module_outside_the_scope_is_reported(scratch: Path) -> None:
    problems = check_inventory(scratch, _table(*GOOD, _row(CLEAN, "keep")))
    assert problems == [Problem("row.out_of_scope", CLEAN)]


def test_a_module_with_two_rows_is_reported(scratch: Path) -> None:
    problems = check_inventory(scratch, _table(*GOOD, _row(BY_PATH, "keep")))
    assert problems == [Problem("row.duplicate", BY_PATH)]


@pytest.mark.parametrize("disposition", ["delete", "Port", "", None])
def test_a_disposition_other_than_the_three_is_reported(scratch: Path, disposition: str | None) -> None:
    bad = _row(BY_PATH, "keep") | {"disposition": disposition}
    problems = check_inventory(scratch, _table(GOOD[0], GOOD[1], bad))
    assert problems == [Problem("row.bad_disposition", BY_PATH, repr(disposition))]


def test_a_port_row_whose_bead_does_not_exist_is_reported(scratch: Path) -> None:
    problems = check_inventory(scratch, _table(_row(DIRECT, "port", "M9.9"), GOOD[1], GOOD[2]))
    assert problems == [Problem("bead.unknown", DIRECT, "M9.9")]


def test_a_port_row_without_a_bead_is_reported(scratch: Path) -> None:
    problems = check_inventory(scratch, _table(_row(DIRECT, "port"), GOOD[1], GOOD[2]))
    assert problems == [Problem("port.no_bead", DIRECT)]


def test_a_retire_row_that_names_a_bead_is_reported(scratch: Path) -> None:
    problems = check_inventory(scratch, _table(GOOD[0], _row(VIA_HELPER, "retire", "M3.7"), GOOD[2]))
    assert problems == [Problem("retire.has_bead", VIA_HELPER, "M3.7")]


def test_a_keep_row_may_name_the_bead_that_consumes_its_code(scratch: Path) -> None:
    assert check_inventory(scratch, _table(GOOD[0], GOOD[1], _row(BY_PATH, "keep", "M3.7"))) == []


@pytest.mark.parametrize("path", [DIRECT, VIA_HELPER])
def test_a_keep_row_that_imports_deleted_code_is_reported(scratch: Path, path: str) -> None:
    rows = {DIRECT: GOOD[0], VIA_HELPER: GOOD[1]} | {path: _row(path, "keep")}
    problems = check_inventory(scratch, _table(*rows.values(), GOOD[2]))
    assert [(p.code, p.path) for p in problems] == [("keep.imports_deleted", path)]
    assert "benchhand_core.gone.old" in problems[0].detail


def test_a_deleted_entry_that_names_no_module_is_reported(scratch: Path) -> None:
    table = _table(*GOOD)
    table["deleted"][0]["modules"].append("benchhand_core.typo")
    assert check_inventory(scratch, table) == [
        Problem("deleted.no_such_module", "benchhand_core.typo", "M5.7e")
    ]


def test_a_field_the_table_does_not_define_is_reported(scratch: Path) -> None:
    """The o3 marker went when the owner kept the CEL flow graph: a row that still carries it is out of date."""
    stale = _row(VIA_HELPER, "retire") | {"o3": "flip-if-cel"}
    problems = check_inventory(scratch, _table(GOOD[0], stale, GOOD[2]))
    assert problems == [Problem("row.unknown_key", VIA_HELPER, "o3")]


def test_a_reason_is_one_non_empty_line(scratch: Path) -> None:
    for reason in ("", "  ", "two\nlines"):
        bad = _row(BY_PATH, "keep") | {"reason": reason}
        assert check_inventory(scratch, _table(GOOD[0], GOOD[1], bad)) == [
            Problem("row.bad_reason", BY_PATH, "a reason is one non-empty line")
        ]


def test_the_resolver_reads_a_symbol_a_package_re_exports_as_its_module(scratch: Path) -> None:
    (scratch / "packages/core/src/benchhand_core/gone/__init__.py").write_text("from .old import thing\n")
    (scratch / "packages/core/tests/test_reexport.py").write_text("from benchhand_core.gone import thing\n")
    resolver = make_resolver(scratch)
    assert resolver.origin("benchhand_core.gone.thing") == "benchhand_core.gone.old"
