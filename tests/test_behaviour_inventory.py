# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The behaviour inventory keeps a test module with port work that a later M5.7 slice owes in its checked scope, with no
dependence on the YAML deletion a scan would otherwise find it by (M5.7 slice g took the 46 YAML readers out of scope;
four of them wait for M5.7a or M5.7h)."""

from __future__ import annotations

import copy

from release_gate.inventory import REPO_ROOT, Problem, check_inventory, load_beads, load_table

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
