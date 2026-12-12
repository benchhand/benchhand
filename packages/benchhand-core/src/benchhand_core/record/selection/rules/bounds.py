# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""A measured value against a criterion's bound (spec 013 FR-016; IR-074). The bound follows the operator: the
limit itself fails a strict bound (`>`, `<`) and meets a non-strict one (`>=`, `<=`), and an interval that reaches
across the limit is unknown, never a pass. Values and limits are compared in the canonical unit of their dimension
through `record.units`, so a ratio passes as a number (`dimensionless`) or as a percent. A criterion that states
no units is read as dimensionless only when the measured value is a ratio."""

from __future__ import annotations

from collections.abc import Callable

from benchhand_contracts.models.common import quantity_schema
from benchhand_contracts.models.record import common_schema
from benchhand_contracts.quantity import unit_entry

from benchhand_core.record import units
from benchhand_core.record.selection.rules.identity import Quantity, criterion_text, numbers, show
from benchhand_core.record.selection.rules.results import Outcome

RATIO = "ratio"
Limits = list[float]
# Each operator's test over the canonical bounds [lower, upper] of the measured value: whether every value meets it,
# and whether none does. Anything in between straddles the limit.
_Test = Callable[[float, float, Limits], tuple[bool, bool]]


def _lt(a: float, b: float) -> bool:
    return a < b and not units.equal(a, b)


def _gt(a: float, b: float) -> bool:
    return a > b and not units.equal(a, b)


def _le(a: float, b: float) -> bool:
    return a < b or units.equal(a, b)


def _ge(a: float, b: float) -> bool:
    return a > b or units.equal(a, b)


def _between(lower: float, upper: float, limits: Limits) -> tuple[bool, bool]:
    low, high = limits
    return _ge(lower, low) and _le(upper, high), _lt(upper, low) or _gt(lower, high)


def _equals(lower: float, upper: float, limits: Limits) -> tuple[bool, bool]:
    exact = units.equal(lower, upper) and any(units.equal(lower, limit) for limit in limits)
    possible = any(_le(lower, limit) and _ge(upper, limit) for limit in limits)
    return exact, not possible


_TESTS: dict[str, tuple[int | None, _Test]] = {
    ">=": (1, lambda lo, hi, x: (_ge(lo, x[0]), _lt(hi, x[0]))),
    ">": (1, lambda lo, hi, x: (_gt(lo, x[0]), _le(hi, x[0]))),
    "<=": (1, lambda lo, hi, x: (_le(hi, x[0]), _gt(lo, x[0]))),
    "<": (1, lambda lo, hi, x: (_lt(hi, x[0]), _ge(lo, x[0]))),
    "between": (2, _between),
    "equals": (None, _equals),
    "one_of": (None, _equals),
}


def _limit_units(measured: Quantity, criterion: common_schema.Criterion) -> quantity_schema.Units | None:
    if criterion.units is not None:
        return criterion.units.root
    entry = unit_entry(measured.units.value)
    return quantity_schema.Units.dimensionless if entry is not None and entry.dimension == RATIO else None


def _canonical_span(quantity: Quantity) -> tuple[float, float] | None:
    canonical = units.to_canonical(quantity)
    if isinstance(canonical, units.Unknown):
        return None
    if isinstance(canonical, quantity_schema.Quantity4):
        return canonical.lower, canonical.upper
    return canonical.value, canonical.value


def _canonical_limits(numbers_: list[float], unit: quantity_schema.Units) -> Limits | None:
    spans = [_canonical_span(quantity_schema.Quantity(value=number, units=unit)) for number in numbers_]
    return None if any(span is None for span in spans) else [span[0] for span in spans if span is not None]


def verdict(measured: Quantity, criterion: common_schema.Criterion) -> tuple[Outcome, str]:
    """Whether `measured`, a value or an interval, meets `criterion`, and why. It is unknown when the criterion is
    not a numeric bound in units of the measured dimension, and when an interval straddles the limit."""
    shown = f"{show(measured)} against {criterion_text(criterion)}"
    test = _TESTS.get(criterion.operator.value)
    limits, unit = numbers(criterion.value), _limit_units(measured, criterion)
    if test is None or limits is None or unit is None or (test[0] is not None and len(limits) != test[0]):
        return Outcome.unknown, f"{shown}: the criterion is not a numeric bound with units"
    ordering = units.compare(measured, quantity_schema.Quantity(value=limits[0], units=unit))
    span, canonical = _canonical_span(measured), _canonical_limits(limits, unit)
    if isinstance(ordering, units.Unknown) or span is None or canonical is None:
        return (
            Outcome.unknown,
            f"{shown}: {ordering.message if isinstance(ordering, units.Unknown) else 'not comparable'}",
        )
    meets, never = test[1](span[0], span[1], canonical)
    if meets:
        return Outcome.pass_, shown
    if never:
        return Outcome.fail, shown
    return Outcome.unknown, f"{shown}: the interval straddles the limit"
