# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""Conversion of a quantity to its dimension's canonical unit, and the comparison of two quantities in it (spec 005,
FR-055, FR-056; data-model.md, Conversion and comparison).

The unit table is the contract's `x-units`, read by `benchhand_contracts.quantity`. The arithmetic is float, as
research R6 decides: the tolerance below holds for every factor in the table, and `rad` and `rpm` have no exact
decimal factor. Nothing here writes a converted value back: the record keeps the unit its author stated.
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from enum import Enum

from benchhand_contracts.models.common.quantity_schema import Quantity, Quantity4, Units
from benchhand_contracts.quantity import UnitEntry, canonical_unit, unit_entry

__all__ = [
    "ABSOLUTE_TOLERANCE",
    "RELATIVE_TOLERANCE",
    "REVERSED_INTERVAL",
    "UNIT_DIMENSION_MISMATCH",
    "UNIT_INCOMPARABLE",
    "UNIT_OVERFLOW",
    "Ordering",
    "Unknown",
    "compare",
    "dimension_of",
    "equal",
    "reversed_interval",
    "to_canonical",
]

# The code of a unit whose dimension is not the one its field expects (FR-053).
UNIT_DIMENSION_MISMATCH = "record.unit_dimension_mismatch"
UNIT_INCOMPARABLE = "record.unit_incomparable"
UNIT_OVERFLOW = "record.unit_overflow"
# The code of a reversed interval: the one `record.rules.assembly_steps` gives a hold interval (spec 005 FR-049).
REVERSED_INTERVAL = "intent.schema"
# The equality tolerance of FR-056 and SC-011: |a - b| <= ABSOLUTE_TOLERANCE + RELATIVE_TOLERANCE * max(|a|, |b|).
# It decides equality only: between two values, and between the matching ends of two intervals.
ABSOLUTE_TOLERANCE = 1e-12
RELATIVE_TOLERANCE = 1e-12


class Ordering(Enum):
    """How the first quantity of `compare` stands to the second. A check that reads `overlap` never passes on it
    alone (FR-056)."""

    less = "less"
    equal = "equal"
    greater = "greater"
    overlap = "overlap"


@dataclass(frozen=True, slots=True)
class Unknown:
    """No conversion or no ordering: the finding code that names why, and a message that quotes no record value."""

    code: str
    message: str


def reversed_interval(where: str, lower: float, upper: float) -> Unknown | None:
    """UNKNOWN with `intent.schema` when `lower` is above `upper`, else None. The schema states `lower <= upper` but
    doesn't enforce it, so every reader of an interval asks here before it reads the bounds as a fact. Equal bounds
    are an interval. The message names `where` and quotes no bound or unit."""
    if lower > upper:
        return Unknown(
            REVERSED_INTERVAL, f"{where} must not be a reversed interval: its lower bound is above its upper"
        )
    return None


def _reversed(quantity: Quantity | Quantity4, where: str) -> Unknown | None:
    if isinstance(quantity, Quantity4):
        return reversed_interval(where, quantity.lower, quantity.upper)
    return None


def to_canonical(
    quantity: Quantity | Quantity4, *, where: str = "the interval"
) -> Quantity | Quantity4 | Unknown:
    """`quantity` in the canonical unit of its dimension, as a new quantity of the same form: `value * factor +
    offset`, or both ends of an interval, in order. A reversed interval gives UNKNOWN with `intent.schema`, naming
    `where`, before anything is converted. A result that is not a finite number gives UNKNOWN with
    `record.unit_overflow`. The function never changes `quantity`."""
    if (refused := _reversed(quantity, where)) is not None:
        return refused
    entry = _entry(quantity)
    units = Units(canonical_unit(entry.dimension))
    if isinstance(quantity, Quantity4):
        lower = quantity.lower * entry.factor + entry.offset
        upper = quantity.upper * entry.factor + entry.offset
        if math.isfinite(lower) and math.isfinite(upper):
            return Quantity4(lower=lower, upper=upper, units=units)
    else:
        value = quantity.value * entry.factor + entry.offset
        if math.isfinite(value):
            return Quantity(value=value, units=units)
    message = f"the conversion to the canonical unit of {entry.dimension} is not a finite number"
    return Unknown(UNIT_OVERFLOW, message)


def compare(a: Quantity | Quantity4, b: Quantity | Quantity4) -> Ordering | Unknown:
    """How `a` stands to `b`, both converted to the canonical unit first (FR-056).

    Two single values are less, equal or greater, equal within the tolerance above. Two intervals are equal when both
    ends are equal within that tolerance. Otherwise an interval is less or greater only when the canonical bounds are
    strictly disjoint: touching (bounds exactly equal) or overlapping intervals, and a value inside an interval or on
    one of its ends, overlap. A value and an interval are never equal. Different dimensions give UNKNOWN with
    `record.unit_incomparable`, and a conversion that is not finite gives UNKNOWN with `record.unit_overflow`. A
    reversed interval gives UNKNOWN with `intent.schema`, naming the operand (the first quantity, else the second):
    it is never ordered.
    """
    for quantity, where in ((a, "the first quantity"), (b, "the second quantity")):
        if (refused := _reversed(quantity, where)) is not None:
            return refused
    dimension_a = _entry(a).dimension
    dimension_b = _entry(b).dimension
    if dimension_a != dimension_b:
        return Unknown(
            UNIT_INCOMPARABLE,
            f"a quantity of dimension {dimension_a} can't be compared with one of dimension {dimension_b}",
        )
    canonical_a = to_canonical(a)
    if isinstance(canonical_a, Unknown):
        return canonical_a
    canonical_b = to_canonical(b)
    if isinstance(canonical_b, Unknown):
        return canonical_b
    return _order(canonical_a, canonical_b)


def _entry(quantity: Quantity | Quantity4) -> UnitEntry:
    entry = unit_entry(quantity.units.value)
    # The generated Units enum and the packaged table come from one schema, so no listed unit lacks an entry.
    if entry is None:
        raise LookupError(f"unit {quantity.units.value} has no entry in the packaged x-units table")
    return entry


def dimension_of(quantity: Quantity | Quantity4) -> str:
    """The dimension of `quantity`'s unit, as the contract's `x-units` table names it."""
    return _entry(quantity).dimension


def _bounds(quantity: Quantity | Quantity4) -> tuple[float, float]:
    if isinstance(quantity, Quantity4):
        return quantity.lower, quantity.upper
    return quantity.value, quantity.value


def equal(a: float, b: float) -> bool:
    """Whether two canonical numbers are equal within the tolerance above."""
    return abs(a - b) <= ABSOLUTE_TOLERANCE + RELATIVE_TOLERANCE * max(abs(a), abs(b))


def _order(a: Quantity | Quantity4, b: Quantity | Quantity4) -> Ordering:
    if isinstance(a, Quantity) and isinstance(b, Quantity):
        if equal(a.value, b.value):
            return Ordering.equal
        return Ordering.less if a.value < b.value else Ordering.greater
    (lower_a, upper_a), (lower_b, upper_b) = _bounds(a), _bounds(b)
    if (
        isinstance(a, Quantity4)
        and isinstance(b, Quantity4)
        and equal(lower_a, lower_b)
        and equal(upper_a, upper_b)
    ):
        return Ordering.equal
    if upper_a < lower_b:
        return Ordering.less
    if lower_a > upper_b:
        return Ordering.greater
    return Ordering.overlap
