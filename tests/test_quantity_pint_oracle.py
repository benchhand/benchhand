# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""pint as an independent oracle for the unit table in common/quantity: every unit's dimension, factor and
offset to its dimension's canonical unit must agree with pint to 1e-12 relative. pint is a dev dependency
only; nothing under packages/ imports it."""

from __future__ import annotations

import json
import math
from pathlib import Path
from typing import Any

import pint
import pytest

QUANTITY_SCHEMA = (
    Path(__file__).resolve().parents[1]
    / "packages/benchhand-contracts/src/benchhand_contracts/schemas/common/quantity.schema.json"
)
X_UNITS: dict[str, Any] = json.loads(QUANTITY_SCHEMA.read_text())["$defs"]["units"]["x-units"]
UNITS: dict[str, dict[str, Any]] = X_UNITS["units"]
CANONICAL: dict[str, str] = X_UNITS["canonical"]
REL_TOL = 1e-12

PINT_EXPRESSIONS: dict[str, str] = {
    "mm": "mm",
    "um": "um",
    "m": "m",
    "mm2": "mm**2",
    "mm3": "mm**3",
    "deg": "degree",
    "rad": "radian",
    "N": "N",
    "kN": "kN",
    "N_mm": "N*mm",
    "N_m": "N*m",
    "MPa": "MPa",
    "GPa": "GPa",
    "bar": "bar",
    "g": "g",
    "kg": "kg",
    "kg_m3": "kg/m**3",
    "g_cm3": "g/cm**3",
    "deg_C": "degC",
    "K": "K",
    "s": "s",
    "min": "minute",
    "h": "hour",
    "d": "day",
    # pint's cycle is 2*pi rad; ours is a plain count, as is rpm's revolution
    "cycles": "count",
    "count": "count",
    "rpm": "1/minute",
    "Hz": "Hz",
    "mm_s": "mm/s",
    "m_s": "m/s",
    "percent": "percent",
    "dimensionless": "dimensionless",
    "J": "J",
    "J_m": "J/m",
    "kJ_m2": "kJ/m**2",
    "W": "W",
    "kW": "kW",
    "W_m_K": "W/m/K",
    "um_m_K": "um/m/K",
    "per_K": "1/K",
}
"""Our unit name to the pint expression that means the same thing; pint's own reading of a bare name is not trusted."""

REGISTRY = pint.UnitRegistry()


def _canonical_unit_of(unit: str) -> str:
    return CANONICAL[UNITS[unit]["dimension"]]


def _in_canonical(unit: str, value: float) -> float:
    """`value` of `unit`, converted to the unit's dimension's canonical unit by pint."""
    expression = PINT_EXPRESSIONS[unit]
    canonical = PINT_EXPRESSIONS[_canonical_unit_of(unit)]
    return float(REGISTRY.Quantity(value, expression).to(canonical).magnitude)


def _pint_factor_and_offset(unit: str) -> tuple[float, float]:
    at_zero = _in_canonical(unit, 0.0)
    return _in_canonical(unit, 1.0) - at_zero, at_zero


def test_every_unit_has_a_pint_expression_and_none_is_stale() -> None:
    assert sorted(PINT_EXPRESSIONS) == sorted(UNITS)


@pytest.mark.parametrize("unit", sorted(UNITS))
def test_the_unit_has_the_dimension_of_its_canonical_unit_in_pint(unit: str) -> None:
    ours = REGISTRY.Quantity(1, PINT_EXPRESSIONS[unit]).dimensionality
    canonical = REGISTRY.Quantity(1, PINT_EXPRESSIONS[_canonical_unit_of(unit)]).dimensionality
    assert ours == canonical, f"{unit}: {ours} is not {canonical}"


@pytest.mark.parametrize("unit", sorted(UNITS))
def test_the_unit_factor_matches_pint(unit: str) -> None:
    factor, _ = _pint_factor_and_offset(unit)
    assert math.isclose(UNITS[unit]["factor"], factor, rel_tol=REL_TOL), f"{unit}: pint gives {factor!r}"


@pytest.mark.parametrize("unit", sorted(UNITS))
def test_the_unit_offset_matches_pint(unit: str) -> None:
    _, offset = _pint_factor_and_offset(unit)
    ours = UNITS[unit].get("offset", 0)
    assert math.isclose(ours, offset, rel_tol=REL_TOL, abs_tol=REL_TOL), f"{unit}: pint gives {offset!r}"
