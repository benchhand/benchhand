# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The design-parameter checks of a part (spec 005, FR-064 to FR-067; data-model.md, Design-parameter spec).

Each spec is checked by itself, so a bad spec never hides another's findings, and no check spans two parameters.
The comparison is made in the canonical unit through `units.compare`. Per spec, an error at its pointer:

- `record.unit_dimension_mismatch` when `default`, `min` and `max` share no one dimension. The range check is then
  UNKNOWN: it gives neither a range finding nor a pass;
- `part.parameter_range_reversed` when `min` is above `max`. No default lies in a reversed range, so the
  out-of-range finding is not added to it;
- `part.parameter_out_of_range` when the default lies below `min` or above `max`;
- `part.parameter_not_integer` when `integer` is set and a value is not whole in its stated unit. It reads the
  stated numbers only, so it doesn't wait on the range.

A comparison that is UNKNOWN (a conversion past the float range) gives that finding's own code, never a pass. A
finding names the part by its part number and the parameter by its name, and quotes numbers and units only.
"""

from __future__ import annotations

from collections.abc import Mapping

from benchhand_contracts.models.common.quantity_schema import Quantity, Quantity4
from benchhand_contracts.models.record.part_schema import ParameterSpec

from benchhand_core.record import documents, units
from benchhand_core.record.finding import Finding, error, pointer
from benchhand_core.record.model import Part
from benchhand_core.record.units import Ordering, Unknown

OUT_OF_RANGE = "part.parameter_out_of_range"
RANGE_REVERSED = "part.parameter_range_reversed"
NOT_INTEGER = "part.parameter_not_integer"


def check(parts: Mapping[str, Part]) -> list[Finding]:
    """The findings on the design-parameter specs of every part of `parts`."""
    return [
        finding
        for pn, part in sorted(parts.items())
        for name, spec in (part.parameters or {}).items()
        for finding in _spec(pn, name, spec)
    ]


def _stated(spec: ParameterSpec) -> dict[str, Quantity | Quantity4]:
    """The spec's default, min and max as stated, by field."""
    return {"default": spec.default.root, "min": spec.min.root, "max": spec.max.root}


def _text(quantity: Quantity | Quantity4) -> str:
    if isinstance(quantity, Quantity4):
        return f"{quantity.lower:.12g} to {quantity.upper:.12g} {quantity.units.value}"
    return f"{quantity.value:.12g} {quantity.units.value}"


def _states(spec: ParameterSpec) -> str:
    return ", ".join(f"{field} {_text(quantity)}" for field, quantity in _stated(spec).items())


def _finding(code: str, pn: str, name: str, message: str) -> Finding:
    at = pointer("parameters", name)
    return error(code, documents.part(pn).path, f"{pn}: parameter {name}: {message}", pointer=at, subject=pn)


def _spec(pn: str, name: str, spec: ParameterSpec) -> list[Finding]:
    return [*_range(pn, name, spec), *_integer(pn, name, spec)]


def _range(pn: str, name: str, spec: ParameterSpec) -> list[Finding]:
    quantities = _stated(spec)
    dimensions = {field: units.dimension_of(quantity) for field, quantity in quantities.items()}
    if len(set(dimensions.values())) > 1:
        stated = ", ".join(
            f"{field} in {quantities[field].units.value} is {dimension}"
            for field, dimension in dimensions.items()
        )
        message = f"default, min and max share no dimension ({stated}), so the range check is UNKNOWN"
        return [_finding(units.UNIT_DIMENSION_MISMATCH, pn, name, message)]
    order = units.compare(quantities["min"], quantities["max"])
    if isinstance(order, Unknown):
        return [_finding(order.code, pn, name, f"the range check is UNKNOWN: {order.message}")]
    if order is Ordering.greater:
        return [_finding(RANGE_REVERSED, pn, name, f"min is above max ({_states(spec)})")]
    return _default_in_range(pn, name, spec)


def _default_in_range(pn: str, name: str, spec: ParameterSpec) -> list[Finding]:
    quantities = _stated(spec)
    default = quantities["default"]
    below = units.compare(default, quantities["min"])
    above = units.compare(default, quantities["max"])
    for order in (below, above):
        if isinstance(order, Unknown):
            return [_finding(order.code, pn, name, f"the range check is UNKNOWN: {order.message}")]
    if below is Ordering.less or above is Ordering.greater:
        return [_finding(OUT_OF_RANGE, pn, name, f"the default lies outside min to max ({_states(spec)})")]
    return []


def _not_whole(quantity: Quantity | Quantity4) -> bool:
    values = (quantity.lower, quantity.upper) if isinstance(quantity, Quantity4) else (quantity.value,)
    return any(not float(value).is_integer() for value in values)


def _integer(pn: str, name: str, spec: ParameterSpec) -> list[Finding]:
    if not spec.integer:
        return []
    fractional = [field for field, quantity in _stated(spec).items() if _not_whole(quantity)]
    if not fractional:
        return []
    message = f"{', '.join(fractional)} is not a whole number in its stated unit ({_states(spec)})"
    return [_finding(NOT_INTEGER, pn, name, message)]
