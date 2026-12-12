# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""benchhand_core.record.units converts a quantity to its dimension's canonical unit and compares two quantities
there (spec 005, FR-055, FR-056, SC-011; data-model.md, Conversion and comparison).

Ported oracle cases (research R6), on synthetic quantities:

- `reference/skills/cad-record/tests/test_manufacturing_intent.py:1085`, a value read in the units of its band, and
  `:1137`, a layer height and its nozzle compared in one unit, with the `:1132` edge; both below.
- `reference/skills/cad-design/tests/test_process_checks.py:1259`, a join distortion limit in um; below.
- `test_manufacturing_intent.py:966` (the unit `bogus`), `:1227` (a unit that is not a string) and
  `reference/skills/cad-record/tests/test_schema_manufacturing.py:126` (the unit `inch`): not ported here. This
  module takes the generated quantity models, whose `Units` enum can't hold an unlisted unit, so the case can't reach
  it. The finding `record.unit_unknown` for a record's unlisted unit is the validator's (FR-054, bead bhn-gi0j).
"""

from __future__ import annotations

import json
from importlib.resources import files

import pytest
from benchhand_contracts.models.common.quantity_schema import Quantity, Quantity4, Units
from benchhand_contracts.quantity import unit_entry
from benchhand_core.record.units import (
    REVERSED_INTERVAL,
    UNIT_INCOMPARABLE,
    UNIT_OVERFLOW,
    Ordering,
    Unknown,
    compare,
    reversed_interval,
    to_canonical,
)

LISTED_UNITS: list[str] = json.loads(
    (files("benchhand_contracts") / "schemas" / "common" / "quantity.schema.json").read_text(encoding="utf-8")
)["$defs"]["units"]["enum"]

ROUND_TRIP_VECTOR = (0.0, 1.0, -1.0, 1e-9, 1e6)


def value(number: float, units: str) -> Quantity:
    return Quantity(value=number, units=Units(units))


def interval(lower: float, upper: float, units: str) -> Quantity4:
    return Quantity4(lower=lower, upper=upper, units=Units(units))


def test_a_celsius_value_converts_to_kelvin_and_the_input_is_unchanged() -> None:
    celsius = value(20, "deg_C")
    before = celsius.model_dump()

    converted = to_canonical(celsius)

    assert isinstance(converted, Quantity)
    assert converted.units is Units.k
    assert converted.value == pytest.approx(293.15, rel=0, abs=1e-12)
    assert celsius.model_dump() == before


def test_an_interval_in_um_converts_both_ends_to_mm_in_order_and_the_input_is_unchanged() -> None:
    micrometres = interval(250, 1500, "um")
    before = micrometres.model_dump()

    converted = to_canonical(micrometres)

    assert isinstance(converted, Quantity4)
    assert converted.units is Units.mm
    assert (converted.lower, converted.upper) == pytest.approx((0.25, 1.5), rel=1e-15)
    assert micrometres.model_dump() == before


@pytest.mark.parametrize(
    ("a", "b", "expected"),
    [
        (value(1, "m"), value(999, "mm"), Ordering.greater),
        (value(999, "mm"), value(1, "m"), Ordering.less),
        (value(1, "m"), value(1000, "mm"), Ordering.equal),
        (value(0.1 + 0.2, "mm"), value(0.3, "mm"), Ordering.equal),  # within 1e-12 + 1e-12 * 0.3
        (value(1, "mm"), value(1 + 1e-9, "mm"), Ordering.less),  # beyond it
        (value(0, "mm"), value(1e-13, "mm"), Ordering.equal),  # within the absolute term near zero
        (value(0, "mm"), value(1e-11, "mm"), Ordering.less),
        (value(1e6, "mm"), value(1e6 + 1e-7, "mm"), Ordering.equal),  # within the relative term only
        (value(1e6, "mm"), value(1e6 + 1e-5, "mm"), Ordering.less),  # beyond the relative term
        (value(20, "deg_C"), value(293.15, "K"), Ordering.equal),
        (value(1, "h"), value(59, "min"), Ordering.greater),
    ],
)
def test_two_values_compare_in_the_canonical_unit_within_the_combined_tolerance(
    a: Quantity, b: Quantity, expected: Ordering
) -> None:
    assert compare(a, b) is expected


@pytest.mark.parametrize(
    ("a", "b", "expected"),
    [
        (interval(1, 2, "mm"), interval(2, 3, "mm"), Ordering.overlap),  # touching
        (interval(2, 3, "mm"), interval(1, 2, "mm"), Ordering.overlap),
        (
            interval(1, 2, "mm"),
            interval(2000, 3000, "um"),
            Ordering.overlap,
        ),  # touching exactly after conversion
        (interval(1, 3, "mm"), interval(2, 4, "mm"), Ordering.overlap),
        (value(1.5, "mm"), interval(1, 2, "mm"), Ordering.overlap),  # a value inside
        (interval(1, 2, "mm"), value(2, "mm"), Ordering.overlap),  # a value on an end
        # a value inside an interval narrower than the tolerance overlaps and is never equal
        (value(0, "mm"), interval(-5e-13, 5e-13, "mm"), Ordering.overlap),
        (interval(-5e-13, 5e-13, "mm"), value(0, "mm"), Ordering.overlap),
        # a gap smaller than the tolerance, but real, separates the bounds
        (interval(0, 1e12, "mm"), interval(1e12 + 0.5, 2e12, "mm"), Ordering.less),
        (interval(1e12 + 0.5, 2e12, "mm"), interval(0, 1e12, "mm"), Ordering.greater),
        (interval(0, 0.3, "mm"), interval(0.1 + 0.2, 1, "mm"), Ordering.less),
        (interval(0.1 + 0.2, 1, "mm"), value(0.3, "mm"), Ordering.greater),
        (interval(1, 2, "mm"), interval(3, 4, "mm"), Ordering.less),
        (interval(3, 4, "mm"), interval(1, 2, "mm"), Ordering.greater),
        (value(5, "mm"), interval(1, 2, "mm"), Ordering.greater),
        (interval(1, 2, "mm"), interval(1000, 2000, "um"), Ordering.equal),
        # equal ends within the tolerance
        (interval(0.1 + 0.2, 1, "mm"), interval(0.3, 1, "mm"), Ordering.equal),
        (interval(123.4, 200, "um"), interval(0.1234, 0.2, "mm"), Ordering.equal),  # 0.12340000000000001 mm
        (
            interval(0.1, 0.1234, "mm"),
            interval(100, 123.4, "um"),
            Ordering.equal,
        ),  # the noise on the upper end
        (interval(1, 2, "mm"), interval(1, 3, "mm"), Ordering.overlap),  # one shared end is not equal
    ],
)
def test_an_interval_is_less_or_greater_only_when_the_two_share_no_value(
    a: Quantity | Quantity4, b: Quantity | Quantity4, expected: Ordering
) -> None:
    assert compare(a, b) is expected


@pytest.mark.parametrize(
    ("a", "b"),
    [
        (value(1, "mm"), value(1, "N")),
        (interval(1, 2, "mm"), value(1, "N")),
        (value(1, "mm2"), value(1, "mm")),
    ],
)
def test_quantities_of_different_dimensions_are_unknown_with_unit_incomparable(
    a: Quantity | Quantity4, b: Quantity | Quantity4
) -> None:
    result = compare(a, b)

    assert isinstance(result, Unknown)
    assert result.code == UNIT_INCOMPARABLE


@pytest.mark.parametrize(
    "quantity",
    [
        value(1e306, "m"),
        interval(0, 1e306, "m"),
        value(float("inf"), "mm"),
        value(float("nan"), "mm"),
    ],
)
def test_a_conversion_that_is_not_finite_is_unknown_with_unit_overflow_and_no_exception(
    quantity: Quantity | Quantity4,
) -> None:
    for result in (
        to_canonical(quantity),
        compare(quantity, value(1, "mm")),
        compare(value(1, "mm"), quantity),
    ):
        assert isinstance(result, Unknown)
        assert result.code == UNIT_OVERFLOW


def test_an_unknown_message_quotes_no_record_value() -> None:
    overflow = compare(value(1e306, "m"), value(1, "mm"))
    incomparable = compare(value(123.456, "mm"), value(789.25, "N"))

    assert isinstance(overflow, Unknown)
    assert isinstance(incomparable, Unknown)
    assert "1e+306" not in overflow.message
    assert "123.456" not in incomparable.message
    assert "789.25" not in incomparable.message


@pytest.mark.parametrize("units", LISTED_UNITS)
def test_every_listed_unit_round_trips_its_fixed_vector_within_the_combined_tolerance(units: str) -> None:
    entry = unit_entry(units)
    assert entry is not None
    vector = (*ROUND_TRIP_VECTOR, 1e-9) if units == "deg_C" else ROUND_TRIP_VECTOR
    for number in vector:
        converted = to_canonical(value(number, units))
        assert isinstance(converted, Quantity)
        back = (converted.value - entry.offset) / entry.factor
        assert abs(back - number) <= 1e-12 + 1e-12 * abs(number), (units, number)


# test_manufacturing_intent.py:1085: min_hole's band is 0.5 to 10 mm. The check reads a value in its own units.
@pytest.mark.parametrize(
    ("quantity", "expected"),
    [
        (value(15000, "um"), Ordering.greater),  # 15 mm, outside
        (value(10000, "um"), Ordering.overlap),  # 10 mm, on the edge
        (value(0.015, "m"), Ordering.greater),  # 15 mm
        (value(0.002, "m"), Ordering.overlap),  # 2 mm, inside
    ],
)
def test_a_value_is_read_in_its_own_units_against_a_band_in_mm(
    quantity: Quantity, expected: Ordering
) -> None:
    assert compare(quantity, interval(0.5, 10, "mm")) is expected


# test_manufacturing_intent.py:1137 and :1132: a layer height above 0.8 of its nozzle warns. The limit takes the
# nozzle's units and the layer keeps its own.
@pytest.mark.parametrize(
    ("layer", "nozzle", "expected"),
    [
        (value(300, "um"), value(0.4, "mm"), Ordering.less),
        (value(500, "um"), value(0.4, "mm"), Ordering.greater),
        (value(0.0003, "m"), value(0.4, "mm"), Ordering.less),
        (value(0.2, "mm"), value(400, "um"), Ordering.less),
        (value(0.32, "mm"), value(0.4, "mm"), Ordering.equal),  # the edge: 0.8 * 0.4 is 0.32000000000000006
    ],
)
def test_a_layer_height_and_its_nozzle_limit_are_compared_in_one_unit(
    layer: Quantity, nozzle: Quantity, expected: Ordering
) -> None:
    limit = value(0.8 * nozzle.value, nozzle.units.value)

    assert compare(layer, limit) is expected


# test_process_checks.py:1259: a calibrated join distortion of 0 to 0.2 mm against a `<=` limit stated in um.
@pytest.mark.parametrize(
    ("limit_um", "expected"),
    [(100, Ordering.overlap), (300, Ordering.less)],
)
def test_a_join_distortion_in_mm_is_compared_with_a_limit_in_um(limit_um: float, expected: Ordering) -> None:
    assert compare(interval(0.0, 0.2, "mm"), value(limit_um, "um")) is expected


REVERSED = "{} must not be a reversed interval: its lower bound is above its upper"


def test_the_shared_check_refuses_a_reversed_interval_and_quotes_no_bound() -> None:
    refused = reversed_interval("the nozzle", 7.25, 3.5)

    assert refused == Unknown(REVERSED_INTERVAL, REVERSED.format("the nozzle"))
    assert refused is not None
    assert REVERSED_INTERVAL == "intent.schema"
    assert not any(digit in refused.message for digit in "0123456789")


@pytest.mark.parametrize(("lower", "upper"), [(1.0, 2.0), (2.0, 2.0), (-3.0, -3.0), (-2.0, 5.0)])
def test_the_shared_check_accepts_ordered_and_equal_bounds(lower: float, upper: float) -> None:
    assert reversed_interval("x", lower, upper) is None


def test_a_reversed_interval_is_never_converted() -> None:
    refused = to_canonical(interval(1500, 250, "um"))

    assert refused == Unknown(REVERSED_INTERVAL, REVERSED.format("the interval"))
    assert to_canonical(interval(1500, 250, "um"), where="the pitch") == Unknown(
        REVERSED_INTERVAL, REVERSED.format("the pitch")
    )


def test_ordered_and_equal_intervals_convert_as_before() -> None:
    ordered = to_canonical(interval(250, 1500, "um"))
    equal = to_canonical(interval(500, 500, "um"))

    assert isinstance(ordered, Quantity4)
    assert (ordered.lower, ordered.upper) == pytest.approx((0.25, 1.5))
    assert isinstance(equal, Quantity4)
    assert (equal.lower, equal.upper) == pytest.approx((0.5, 0.5))


@pytest.mark.parametrize(
    ("a", "b", "operand"),
    [
        (interval(2, 1, "mm"), interval(1, 2, "mm"), "the first quantity"),
        (interval(1, 2, "mm"), interval(2, 1, "mm"), "the second quantity"),
        (interval(2, 1, "mm"), interval(9, 8, "mm"), "the first quantity"),
        (value(1, "mm"), interval(2, 1, "um"), "the second quantity"),
        (interval(2, 1, "mm"), value(1, "N"), "the first quantity"),
    ],
)
def test_comparing_a_reversed_interval_gives_unknown_naming_the_operand(
    a: Quantity | Quantity4, b: Quantity | Quantity4, operand: str
) -> None:
    assert compare(a, b) == Unknown(REVERSED_INTERVAL, REVERSED.format(operand))


def test_comparing_equal_bound_intervals_still_orders() -> None:
    assert compare(interval(1, 1, "mm"), interval(1, 1, "mm")) is Ordering.equal
    assert compare(interval(1, 2, "mm"), interval(3, 4, "mm")) is Ordering.less
