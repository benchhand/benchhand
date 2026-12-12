# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""How findings are worded (spec 008 B2; quickstart.md scenario 2): a finding about a measured quantity names its
subject, the measured value with its unit and the limit, in its message (FR-012) and in its ``measured`` and ``limit``
quantities (B8)."""

from __future__ import annotations

import pytest
from benchhand_contracts import ContractRefusal, violations
from benchhand_core.envelope.conventions import Bound, measurement_finding
from benchhand_core.record.finding import Finding, Severity

FINDING_ID = "https://benchhand.github.io/benchhand/contracts/common/finding.schema.json"
PART_FILE = "design/parts/LMP-0001/part.yaml"


def thin_wall() -> Finding:
    """The thin-wall fixture: a 0.8 mm wall in a part whose guideline asks for at least 1.2 mm."""
    return measurement_finding(
        code="manufacturing.wall_too_thin",
        severity=Severity.error,
        path=PART_FILE,
        subject="LMP-0001",
        what="wall thickness",
        value=0.8,
        limit=1.2,
        unit="mm",
        bound="minimum",
    )


def test_thin_wall_finding_names_the_part_the_thickness_and_the_limit() -> None:
    found = thin_wall()
    assert found.subject == "LMP-0001"
    assert found.path == PART_FILE
    assert found.severity == Severity.error
    assert found.message == "LMP-0001 wall thickness 0.8 mm is below the 1.2 mm minimum"


def test_thin_wall_finding_validates_against_the_finding_contract() -> None:
    document = thin_wall().model_dump(mode="json", exclude_none=True)
    assert violations(FINDING_ID, document) == []


def test_thin_wall_finding_carries_the_measured_and_limit_quantity_with_their_unit() -> None:
    document = thin_wall().model_dump(mode="json", exclude_none=True)
    assert document["measured"] == {"value": 0.8, "units": "mm"}
    assert document["limit"] == {"value": 1.2, "units": "mm"}
    assert violations(FINDING_ID, document) == []


def test_quantity_keeps_the_digits_that_tell_a_value_just_below_its_limit_from_the_limit() -> None:
    found = measurement_finding(
        code="check.wall_thin",
        severity=Severity.error,
        path="hw/checks/LMP-0001.json",
        subject="LMP-0001",
        what="wall thickness",
        value=1.1999999,
        limit=1.2,
        unit="mm",
        bound="minimum",
    )
    document = found.model_dump(mode="json", exclude_none=True)
    assert document["measured"]["value"] == 1.1999999
    assert document["limit"]["value"] == 1.2


def test_a_unit_outside_the_quantity_unit_list_is_refused_not_written() -> None:
    with pytest.raises(ContractRefusal, match="/measured/units"):
        measurement_finding(
            code="manufacturing.wall_too_thin",
            severity=Severity.error,
            path=PART_FILE,
            subject="LMP-0001",
            what="wall thickness",
            value=0.8,
            limit=1.2,
            unit="thou",
            bound="minimum",
        )


@pytest.mark.parametrize(
    ("value", "limit", "bound", "expected"),
    [
        (52.0, 45.0, "maximum", "LMP-0002 overhang 52 deg is above the 45 deg maximum"),
        (1200.0, 1000.5, "maximum", "LMP-0002 overhang 1200 deg is above the 1000.5 deg maximum"),
        (0.0, 0.25, "minimum", "LMP-0002 overhang 0 deg is below the 0.25 deg minimum"),
    ],
)
def test_message_writes_numbers_as_people_do_and_names_the_side_of_the_limit(
    value: float, limit: float, bound: Bound, expected: str
) -> None:
    found = measurement_finding(
        code="manufacturing.overhang",
        severity=Severity.warning,
        path="design/parts/LMP-0002/part.yaml",
        subject="LMP-0002",
        what="overhang",
        value=value,
        limit=limit,
        unit="deg",
        bound=bound,
    )
    assert found.message == expected
    assert found.severity == Severity.warning


def test_a_value_just_below_its_limit_never_reads_as_the_limit() -> None:
    """Review r1 of #275: rounding to six places wrote 1.1999999 as 1.2, so the finding said the limit was below
    itself. The measured value keeps the digits that tell it from the limit."""
    found = measurement_finding(
        code="check.wall_thin",
        severity=Severity.error,
        path="hw/checks/LMP-0001.json",
        subject="LMP-0001",
        what="wall thickness",
        value=1.1999999,
        limit=1.2,
        unit="mm",
        bound="minimum",
    )
    assert found.message == "LMP-0001 wall thickness 1.1999999 mm is below the 1.2 mm minimum"
