# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The sheet plugin's built-in materials: flatmat's typical figures (design-v8.7 §6 Material).

A part whose ``materials.toml`` has no ``[<id>.sheet]`` table gets the built-in one of its material id, when there is
one. They are typical values, not any maker's data, so their source is the ``standard`` kind and a check that reads one
has basis ``generic``."""

from __future__ import annotations

from benchhand_contracts.models.process.sheet_schema import SheetMaterial

__all__ = ["BUILTIN_MATERIALS"]

_SOURCE = {
    "kind": "standard",
    "ref": "flatmat 0.2.1 typical values, not a maker's data",
    "date": "2026-12-24",
}
# Tensile strength in MPa, the smallest r/t across and along the grain, and whether a hem is allowed.
_FIGURES = {
    "steel": (400.0, 0.5, 1.0, True),
    "galvanised": (400.0, 0.5, 1.0, True),
    "stainless": (600.0, 1.0, 1.5, True),
    "aluminium_5052": (230.0, 1.0, 1.5, True),
    "aluminium_6061_t6": (310.0, 3.0, 4.0, False),
}

BUILTIN_MATERIALS: dict[str, SheetMaterial] = {
    name: SheetMaterial.model_validate(
        {
            "rm_mpa": rm,
            "min_r_over_t": across,
            "min_r_over_t_along_grain": along,
            "hem_allowed": hem,
            "source": _SOURCE,
        }
    )
    for name, (rm, across, along, hem) in _FIGURES.items()
}
