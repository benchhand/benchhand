# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The unit table of common/quantity.schema.json: the `x-units` extension on `$defs/units`, read from the
packaged schema (spec 005, research R3; FR-059). Python holds no copy of the table.

A quantity converts to its dimension's canonical unit as `value * factor + offset`.
"""

from __future__ import annotations

import functools
import json
from dataclasses import dataclass
from importlib.resources import files
from types import MappingProxyType
from typing import Any


@dataclass(frozen=True, slots=True)
class UnitEntry:
    """One unit's `x-units` entry: its dimension, and its factor and offset to the dimension's canonical unit."""

    dimension: str
    factor: float
    offset: float = 0.0


@dataclass(frozen=True, slots=True)
class _UnitTable:
    units: MappingProxyType[str, UnitEntry]
    canonical: MappingProxyType[str, str]


def unit_entry(unit: str) -> UnitEntry | None:
    """The table entry of `unit`, or None when the contract doesn't list it."""
    return _table().units.get(unit)


ANY_DIMENSION = "any"
"""The `x-dimension` value for a property whose contract can't fix the dimension (research R4)."""


def dimension_mismatch(instance: Any, expected: Any) -> str | None:
    """Why the unit of `instance` is outside the dimensions `expected` that an `x-dimension` keyword names, or
    None when it is inside them (spec 005, FR-053, FR-054).

    `instance` is a quantity (it holds `units`) or a fact that holds one (`value` holds `units`). Anything else,
    such as an unknown fact, has no unit to judge. An unlisted unit is left to the `enum` of `units`, which gives
    the finding for it (FR-054). `expected` is one dimension name, or a list of them; a keyword value of any
    other shape is refused, so a mistyped contract never lets a unit through.
    """
    names = [expected] if isinstance(expected, str) else expected
    if not isinstance(names, list) or not names or not all(isinstance(name, str) for name in names):
        return "x-dimension must be a dimension name or a list of them"
    unit = _unit_of(instance)
    entry = unit_entry(unit) if isinstance(unit, str) else None
    if entry is None or ANY_DIMENSION in names or entry.dimension in names:
        return None
    return f"unit {unit!r} is a {entry.dimension} unit, and the field takes {' or '.join(names)}"


def _unit_of(instance: Any) -> Any:
    if not isinstance(instance, dict):
        return None
    if "units" in instance:
        return instance["units"]
    inner = instance.get("value")
    return inner.get("units") if isinstance(inner, dict) else None


def canonical_unit(dimension: str) -> str | None:
    """The canonical unit of `dimension`, or None when the contract doesn't list the dimension."""
    return _table().canonical.get(dimension)


@functools.cache
def _table() -> _UnitTable:
    path = files("benchhand_contracts") / "schemas" / "common" / "quantity.schema.json"
    x_units: dict[str, Any] = json.loads(path.read_text(encoding="utf-8"))["$defs"]["units"]["x-units"]
    units = {
        unit: UnitEntry(
            dimension=entry["dimension"],
            factor=float(entry["factor"]),
            offset=float(entry.get("offset", 0)),
        )
        for unit, entry in x_units["units"].items()
    }
    return _UnitTable(units=MappingProxyType(units), canonical=MappingProxyType(dict(x_units["canonical"])))
