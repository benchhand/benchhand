# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The BOM quantity rule (bom.quantity, FR-048) on a copy of a real record, not a synthetic one.

`real_record_fixtures/test-project/design/` is the bom.csv, assembly.yaml and 21 part.yaml of the test project,
copied from its `hw/` (see the README there for the two changes made). The synthetic cases of
`test_record_validate.py` judge the rule; these show it reads and holds on the shape a real project has (spec 006
review gate F8, bead bhn-xnvlh).
"""

from __future__ import annotations

import shutil
from pathlib import Path

import pytest
from benchhand_core.record.validate import validate

FIXTURE = Path(__file__).parent / "real_record_fixtures" / "test-project" / "design"
PROTOTYPE_COLUMNS = "specification_ref,specification_rev"  # the columns bom.csv had before record version 3
CURRENT_COLUMNS = "specification_reference,specification_revision"


@pytest.fixture
def project(tmp_path: Path) -> Path:
    root = tmp_path / "test-project"
    shutil.copytree(FIXTURE, root / "design")
    return root


def edit_bom(root: Path, old: str, new: str) -> None:
    path = root / "design/bom.csv"
    text = path.read_text(encoding="utf-8")
    assert old in text
    path.write_text(text.replace(old, new, 1), encoding="utf-8")


def bom_findings(root: Path) -> list[tuple[str, str | None, str | None]]:
    return [
        (finding.code, finding.pointer, finding.subject)
        for finding in validate(root)
        if finding.code.startswith("bom.")
    ]


def test_the_prototype_bom_columns_leave_the_bom_unreadable(project: Path) -> None:
    edit_bom(project, CURRENT_COLUMNS, PROTOTYPE_COLUMNS)
    unreadable = [
        finding
        for finding in validate(project)
        if (finding.code, finding.path) == ("record.unreadable", "design/bom.csv")
    ]
    assert [finding.message.startswith("expected CSV columns in order: ") for finding in unreadable] == [True]


def test_the_bom_row_check_runs_on_the_real_record(project: Path) -> None:
    messages = [finding.message for finding in validate(project) if finding.code == "record.check_skipped"]
    assert not [message for message in messages if message.startswith("BOM-row check skipped")]
    assert not [message for message in messages if message.startswith("unused-part-folder check skipped")]


def test_the_real_record_bom_quantities_match_its_assembly(project: Path) -> None:
    findings = validate(project)
    assert [f.code for f in findings if f.path == "design/bom.csv" and f.severity.value == "error"] == []
    assert bom_findings(project) == []


def test_a_real_record_bom_quantity_that_differs_from_its_occurrences_is_refused(project: Path) -> None:
    edit_bom(project, "1,GHA-0107,X1,4,", "1,GHA-0107,X1,3,")
    assert bom_findings(project) == [("bom.quantity", "/8/qty", "GHA-0107")]
