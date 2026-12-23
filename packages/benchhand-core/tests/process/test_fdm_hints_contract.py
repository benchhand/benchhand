# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The ``[hints.fdm]`` contract: a ``protect`` list and a ``note`` (design-v8.7 §6 Outputs; C-38), and ``infill_pct``
from 0 to 100, ported from the prototype. It needs only the generated contract models and the save checks, so it runs
on a tree without the FDM plugin."""

from __future__ import annotations

from pathlib import Path

import pytest
from benchhand_contracts.models.process.fdm_schema import FdmHints
from benchhand_contracts.models.project.part_schema import PartFile
from project.checks.support import edit, orderable_lamp, save_checks
from pydantic import ValidationError


def test_a_part_takes_a_protect_list_and_a_note_in_its_fdm_hints() -> None:
    fdm = {"protect": ["seat_bore"], "note": "Print the shade down"}
    document = {
        "title": "Head",
        "supply": "make",
        "material": "petg",
        "process": "fdm",
        "hints": {"fdm": fdm},
    }
    hints = PartFile.model_validate(document).hints
    assert hints is not None and hints.fdm is not None
    assert (hints.fdm.protect, hints.fdm.note) == (["seat_bore"], "Print the shade down")


@pytest.mark.parametrize("infill", [120, -1])
def test_an_infill_outside_0_to_100_gives_one_schema_finding_naming_infill_pct(
    tmp_path: Path, infill: int
) -> None:
    root = orderable_lamp(tmp_path)
    edit(
        root,
        "parts/LMP-0004/part.toml",
        'orientation = "as-modelled"',
        f'orientation = "as-modelled"\ninfill_pct = {infill}',
    )
    result = save_checks(root)["schema"]
    assert result.report is not None
    assert [(each["code"], each["pointer"]) for each in result.report["findings"]] == [
        ("record.schema", "/hints/fdm/infill_pct")
    ]
    with pytest.raises(ValidationError) as caught:
        FdmHints.model_validate({"infill_pct": infill})
    assert [error["loc"] for error in caught.value.errors()] == [("infill_pct",)]


@pytest.mark.parametrize("infill", [0, 100])
def test_an_infill_of_0_or_100_and_a_part_with_no_fdm_hints_give_no_schema_finding(
    tmp_path: Path, infill: int
) -> None:
    root = orderable_lamp(tmp_path)
    edit(
        root,
        "parts/LMP-0004/part.toml",
        'orientation = "as-modelled"',
        f'orientation = "as-modelled"\ninfill_pct = {infill}',
    )
    assert save_checks(root)["schema"].status.value == "pass"
    assert isinstance(FdmHints.model_validate({"infill_pct": infill}), FdmHints)
    bare = {"title": "Head", "supply": "make", "material": "petg", "process": "fdm"}
    assert PartFile.model_validate(bare).hints is None
