# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The unit findings of a record (spec 005, FR-052 to FR-054, FR-060; research R5): a unit outside its field's
dimension is `record.unit_dimension_mismatch`, an unlisted unit is `record.unit_unknown`, and each replaces the
generic `record.schema` finding at its pointer."""

from __future__ import annotations

import copy
import json
from importlib.resources import files
from pathlib import Path
from typing import Any

import pytest
from benchhand_contracts import violations
from benchhand_core.record.errors import RecordSchemaError
from benchhand_core.record.finding import Finding
from benchhand_core.record.validate import validate

from .test_record_validate import edit, ring_purchase

PURCHASE = "/intent/route/0/purchase"
PART = "design/parts/LMP-0011/part.yaml"
CAPABILITIES_ID = (
    "https://benchhand.github.io/benchhand/contracts/record/manufacturing-capabilities.schema.json"
)


def thickness(root: Path, value: Any) -> None:
    """Give the purchase of LMP-0011 a known thickness of `value`, a quantity or anything else."""

    def change(part: dict[str, Any]) -> None:
        purchase = ring_purchase(part)
        fact = copy.deepcopy(purchase["specification"])
        fact["value"] = value
        purchase["thickness"] = fact

    edit(root, "parts/LMP-0011/part.yaml", change)


def part_findings(root: Path) -> list[Finding]:
    """The findings on LMP-0011's file. A part file that breaks its contract is also an unknown part to the
    rules that read the assembly and the bill of materials, which these tests don't judge."""
    return [finding for finding in validate(root) if finding.path == PART]


def test_a_thickness_in_mm_gives_no_finding(lamp_arm: Path) -> None:
    thickness(lamp_arm, {"value": 2, "units": "mm"})
    assert validate(lamp_arm) == []


def test_a_thickness_in_newtons_is_one_dimension_mismatch_that_names_the_pointer_the_unit_and_length(
    lamp_arm: Path,
) -> None:
    thickness(lamp_arm, {"value": 2, "units": "N"})
    [finding] = part_findings(lamp_arm)
    assert (finding.code, finding.path, finding.pointer) == (
        "record.unit_dimension_mismatch",
        PART,
        f"{PURCHASE}/thickness",
    )
    assert finding.message == f"{PURCHASE}/thickness: unit 'N' is a force unit, and the field takes length"


def test_a_thickness_in_inches_is_one_unknown_unit_that_names_the_pointer_and_the_unit(
    lamp_arm: Path,
) -> None:
    thickness(lamp_arm, {"value": 1, "units": "inch"})
    [finding] = part_findings(lamp_arm)
    assert (finding.code, finding.path, finding.pointer) == (
        "record.unit_unknown",
        PART,
        f"{PURCHASE}/thickness/value/units",
    )
    assert finding.message == f'{PURCHASE}/thickness/value/units: the unit "inch" is not on the unit list'


@pytest.mark.parametrize("quantity", [2, {"value": 2}], ids=["bare-number", "no-units"])
def test_a_bare_number_and_a_quantity_without_units_are_one_schema_finding_and_no_unit_finding(
    lamp_arm: Path, quantity: Any
) -> None:
    thickness(lamp_arm, quantity)
    findings = part_findings(lamp_arm)
    assert [(finding.code, finding.pointer) for finding in findings] == [
        ("record.schema", f"{PURCHASE}/thickness")
    ]


def _layer_height_error(units: str) -> RecordSchemaError:
    path = files("benchhand_contracts") / "examples" / "record" / "manufacturing-capabilities.examples.json"
    record = json.loads(path.read_text(encoding="utf-8"))["cases"][0]["valid"][0]
    source = {
        "kind": "datasheet",
        "reference": "Beneri DIN 471 datasheet",
        "revision": "undated, retrieved 2026-10-27",
        "url": "https://www.beneri.com/files/schedetecniche/7f91c971879a15a58dd911afa79f2fba.pdf",
        "accessed": "2026-10-27",
    }
    value = {
        "status": "known",
        "value": {"value": 0.2, "units": units},
        "sources": [source],
        "basis": "standard",
    }
    record["profiles"][0]["parameters"]["layer_height"] = value
    return RecordSchemaError("manufacturing/capabilities.yaml", violations(CAPABILITIES_ID, record))


def test_a_listed_unit_that_a_field_level_units_list_rejects_is_one_dimension_mismatch() -> None:
    [finding] = _layer_height_error("N").findings()
    assert (finding.code, finding.pointer) == (
        "record.unit_dimension_mismatch",
        "/profiles/0/parameters/layer_height",
    )
    assert finding.message == (
        "/profiles/0/parameters/layer_height: unit 'N' is a force unit, and the field takes length"
    )


def test_an_unlisted_unit_that_a_field_level_units_list_rejects_is_one_unknown_unit() -> None:
    [finding] = _layer_height_error("inch").findings()
    assert (finding.code, finding.pointer) == (
        "record.unit_unknown",
        "/profiles/0/parameters/layer_height/value/units",
    )


def test_the_text_of_a_refusal_is_the_text_of_its_first_finding() -> None:
    error = _layer_height_error("N")
    assert str(error) == (
        "manufacturing/capabilities.yaml: /profiles/0/parameters/layer_height: "
        "unit 'N' is a force unit, and the field takes length"
    )
