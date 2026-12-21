# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The BOM quantity rule (bom.quantity, FR-048) on a copy of a real record, not a synthetic one.

`real_record_fixtures/test-project/design/` is the bom.csv, assembly.yaml and 21 part.yaml of the test project,
copied from its `hw/` (see the README there for the two changes made). The synthetic cases of
`test_record_validate.py` judge the rule; this one shows it reads and runs on the shape a real project has: the
real BOM must read, or the quantity rule never runs (spec 006 review gate F8, bead bhn-xnvlh)."""

from __future__ import annotations

import shutil
from pathlib import Path

from benchhand_core.record.validate import validate

FIXTURE = Path(__file__).parent / "real_record_fixtures" / "test-project" / "design"


def test_a_real_record_bom_quantity_that_differs_from_its_occurrences_is_refused(tmp_path: Path) -> None:
    root = tmp_path / "test-project"
    shutil.copytree(FIXTURE, root / "design")
    path = root / "design/bom.csv"
    text = path.read_text(encoding="utf-8")
    assert "1,GHA-0107,X1,4," in text
    path.write_text(text.replace("1,GHA-0107,X1,4,", "1,GHA-0107,X1,3,", 1), encoding="utf-8")

    validated = validate(root)

    assert [
        (finding.code, finding.pointer, finding.subject)
        for finding in validated
        if finding.code.startswith("bom.")
    ] == [("bom.quantity", "/8/qty", "GHA-0107")]
    # the rule counts the four placements of the original quantity, not five
    [quantity] = [finding for finding in validated if finding.code == "bom.quantity"]
    assert "assembly.yaml places it 4 times" in quantity.message
    # both completeness checks ran: a refused role resolution would skip them while the quantity rule still counts
    skipped = [finding.message for finding in validated if finding.code == "record.check_skipped"]
    assert not [message for message in skipped if message.startswith("BOM-row check skipped")]
    assert not [message for message in skipped if message.startswith("unused-part-folder check skipped")]
