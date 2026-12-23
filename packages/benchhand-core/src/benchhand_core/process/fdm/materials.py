# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The FDM plugin's built-in materials (design-v8.7 §6 FDM; design-v4 §6 FDM).

A part whose project has no ``[<id>.fdm]`` sub-table for its ``material`` gets the built-in one of that id. The
ranges are vendors' typical figures, so they are estimates: ``asa`` and ``abs`` are ``required`` to be enclosed, as
vendors advise."""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

from benchhand_contracts.models.process.fdm_schema import FdmMaterial
from pydantic import BaseModel

__all__ = ["BUILTIN_MATERIALS"]

_RANGES: Mapping[str, Mapping[str, Any]] = {
    "pla": {"nozzle_c": [190, 220], "bed_c": [50, 60], "enclosure": "none"},
    "petg": {"nozzle_c": [230, 250], "bed_c": [70, 90], "enclosure": "none"},
    "asa": {"nozzle_c": [240, 260], "bed_c": [90, 110], "enclosure": "required"},
    "abs": {"nozzle_c": [230, 260], "bed_c": [90, 110], "enclosure": "required"},
    "tpu": {"nozzle_c": [210, 230], "bed_c": [30, 60], "enclosure": "none"},
}

BUILTIN_MATERIALS: Mapping[str, BaseModel] = {
    name: FdmMaterial.model_validate(fields) for name, fields in _RANGES.items()
}
