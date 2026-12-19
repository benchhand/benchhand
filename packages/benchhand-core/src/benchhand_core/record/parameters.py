# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""A part's design-parameter specs, for the release's parameters file (spec 36), the standalone script (spec 29)
and spec 002's scope over parameters (spec 005, FR-068; lead decision 002-Q2).

`parameters(part)` returns one `Parameter` per spec, in the order the record states them. Each holds the spec as
stated, and its `default`, `min` and `max` also in the canonical unit of their dimension. A value whose conversion
is not finite is UNKNOWN (`units.Unknown`), never a number. The record keeps the unit its author stated, and
nothing here writes a converted value back.
"""

from __future__ import annotations

from dataclasses import dataclass

from benchhand_contracts.models.common.quantity_schema import Quantity, Quantity4
from benchhand_contracts.models.record.part_schema import ParameterSpec

from benchhand_core.record import units
from benchhand_core.record.model import Part
from benchhand_core.record.units import Unknown

__all__ = ["Parameter", "parameters"]


@dataclass(frozen=True, slots=True)
class Parameter:
    """One design parameter: its name, its spec as the record states it, and the spec's three quantities in the
    canonical unit of their dimension (each UNKNOWN when its conversion is not finite)."""

    name: str
    spec: ParameterSpec
    default: Quantity | Quantity4 | Unknown
    min: Quantity | Quantity4 | Unknown
    max: Quantity | Quantity4 | Unknown


def parameters(part: Part) -> list[Parameter]:
    """The design-parameter specs of `part`, in record order; empty for a part that states none (FR-066)."""
    return [
        Parameter(
            name=name,
            spec=spec,
            default=units.to_canonical(spec.default.root, where="default"),
            min=units.to_canonical(spec.min.root, where="min"),
            max=units.to_canonical(spec.max.root, where="max"),
        )
        for name, spec in (part.parameters or {}).items()
    ]
