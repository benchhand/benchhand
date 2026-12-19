# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""Design-parameter checks in validate() and `parameters(part)` (spec 005, FR-062 to FR-068, SC-015). Each case
adds `parameters` to the lamp arm's base plate, LMP-0001, and runs validate() or reads the part back."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import yaml
from benchhand_contracts.models.common.quantity_schema import Quantity
from benchhand_core.record.finding import Finding, Severity
from benchhand_core.record.parameters import Parameter, parameters
from benchhand_core.record.store import read_record
from benchhand_core.record.validate import validate

PLATE = "design/parts/LMP-0001/part.yaml"
CODES = (
    "part.parameter_out_of_range",
    "part.parameter_range_reversed",
    "part.parameter_not_integer",
    "record.unit_dimension_mismatch",
    "record.unit_overflow",
    "record.schema",
)


def spec(default: Any, low: Any, high: Any, **more: Any) -> dict[str, Any]:
    """A parameter spec; each value is `[number, unit]`."""
    quantity = {"value": 0, "units": "mm"}
    return {
        "description": "what it sets",
        "default": quantity | {"value": default[0], "units": default[1]},
        "min": quantity | {"value": low[0], "units": low[1]},
        "max": quantity | {"value": high[0], "units": high[1]},
        "role": "editable",
    } | more


def with_parameters(root: Path, specs: dict[str, Any]) -> None:
    file = root / PLATE
    document = yaml.safe_load(file.read_text(encoding="utf-8"))
    document["parameters"] = specs
    file.write_text(yaml.safe_dump(document, sort_keys=False), encoding="utf-8")


def found(root: Path) -> list[Finding]:
    return [item for item in validate(root) if item.code in CODES]


def plate(root: Path) -> Any:
    return read_record(root).parts["LMP-0001"]


GOOD = {
    "arm_length": spec((0.2, "m"), (100, "mm"), (300, "mm")),
    "hole_count": spec((4, "count"), (1, "count"), (8, "count"), integer=True),
    "wall": spec((2, "mm"), (1, "mm"), (5, "mm"), role="derived"),
}


def test_three_specs_validate_and_come_back_in_record_order_with_canonical_values(lamp_arm: Path) -> None:
    with_parameters(lamp_arm, GOOD)
    assert found(lamp_arm) == []
    listed = parameters(plate(lamp_arm))
    assert [item.name for item in listed] == ["arm_length", "hole_count", "wall"]
    length = listed[0]
    assert isinstance(length.default, Quantity)
    assert (length.default.value, length.default.units.value) == (200.0, "mm")
    assert (length.min.value, length.max.value) == (100.0, 300.0)  # type: ignore[union-attr]
    assert length.spec.default.root.units.value == "m"  # the stated unit is kept


def test_a_default_one_unit_above_its_max_gives_one_finding_that_names_the_spec(lamp_arm: Path) -> None:
    with_parameters(lamp_arm, {"arm_length": spec((301, "mm"), (100, "mm"), (300, "mm"))})
    [finding] = found(lamp_arm)
    assert (finding.code, finding.severity, finding.path, finding.pointer, finding.subject) == (
        "part.parameter_out_of_range",
        Severity.error,
        PLATE,
        "/parameters/arm_length",
        "LMP-0001",
    )
    for named in ("LMP-0001", "arm_length", "301 mm", "100 mm", "300 mm"):
        assert named in finding.message


def test_a_default_one_unit_below_its_min_gives_one_finding(lamp_arm: Path) -> None:
    with_parameters(lamp_arm, {"arm_length": spec((99, "mm"), (100, "mm"), (300, "mm"))})
    assert [item.code for item in found(lamp_arm)] == ["part.parameter_out_of_range"]


def test_a_default_on_either_end_of_its_range_is_in_range(lamp_arm: Path) -> None:
    with_parameters(
        lamp_arm,
        {
            "low_end": spec((100, "mm"), (100, "mm"), (300, "mm")),
            "high_end": spec((300, "mm"), (100, "mm"), (300, "mm")),
        },
    )
    assert found(lamp_arm) == []


def test_a_reversed_range_gives_one_finding_and_no_out_of_range(lamp_arm: Path) -> None:
    with_parameters(lamp_arm, {"arm_length": spec((200, "mm"), (300, "mm"), (100, "mm"))})
    [finding] = found(lamp_arm)
    assert (finding.code, finding.pointer) == ("part.parameter_range_reversed", "/parameters/arm_length")
    for named in ("LMP-0001", "arm_length", "200 mm", "300 mm", "100 mm"):
        assert named in finding.message


def test_a_fractional_default_of_an_integer_parameter_gives_one_finding(lamp_arm: Path) -> None:
    with_parameters(lamp_arm, {"hole_count": spec((2.5, "count"), (1, "count"), (8, "count"), integer=True)})
    [finding] = found(lamp_arm)
    assert (finding.code, finding.pointer) == ("part.parameter_not_integer", "/parameters/hole_count")
    assert "default" in finding.message
    assert "2.5" in finding.message


def test_a_fractional_default_of_a_real_parameter_is_valid(lamp_arm: Path) -> None:
    with_parameters(lamp_arm, {"hole_count": spec((2.5, "count"), (1, "count"), (8, "count"))})
    assert found(lamp_arm) == []


def test_a_default_in_metres_against_a_range_in_millimetres_is_compared_in_millimetres(
    lamp_arm: Path,
) -> None:
    inside = {"arm_length": spec((0.2, "m"), (100, "mm"), (300, "mm"))}
    with_parameters(lamp_arm, inside)
    assert found(lamp_arm) == []
    outside = {"arm_length": spec((0.4, "m"), (100, "mm"), (300, "mm"))}
    with_parameters(lamp_arm, outside)
    assert [item.code for item in found(lamp_arm)] == ["part.parameter_out_of_range"]


def test_a_default_in_newtons_against_a_range_in_millimetres_is_unknown_not_a_pass(lamp_arm: Path) -> None:
    with_parameters(lamp_arm, {"arm_length": spec((200, "N"), (100, "mm"), (300, "mm"))})
    [finding] = found(lamp_arm)
    assert (finding.code, finding.severity, finding.pointer) == (
        "record.unit_dimension_mismatch",
        Severity.error,
        "/parameters/arm_length",
    )
    for named in ("arm_length", "default", "force", "length"):
        assert named in finding.message


def test_a_bad_spec_does_not_hide_the_findings_of_another(lamp_arm: Path) -> None:
    with_parameters(
        lamp_arm,
        {
            "bad": spec((200, "mm"), (300, "mm"), (100, "mm")),
            "good": spec((2, "mm"), (1, "mm"), (5, "mm")),
            "later": spec((9, "mm"), (1, "mm"), (5, "mm")),
        },
    )
    assert [(item.code, item.pointer) for item in found(lamp_arm)] == [
        ("part.parameter_range_reversed", "/parameters/bad"),
        ("part.parameter_out_of_range", "/parameters/later"),
    ]


def test_a_part_without_parameters_gives_no_finding_and_no_parameters(lamp_arm: Path) -> None:
    assert found(lamp_arm) == []
    assert parameters(plate(lamp_arm)) == []


def test_a_default_past_the_float_range_is_unknown_and_gives_a_finding(lamp_arm: Path) -> None:
    with_parameters(lamp_arm, {"huge": spec((1e306, "m"), (1, "mm"), (5, "mm"))})
    [finding] = found(lamp_arm)
    assert (finding.code, finding.pointer) == ("record.unit_overflow", "/parameters/huge")
    [huge] = parameters(plate(lamp_arm))
    assert isinstance(huge, Parameter)
    assert not isinstance(huge.default, Quantity)
