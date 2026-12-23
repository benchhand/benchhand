# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""What a guided ``machine.new`` says about each field a machine must have (design-v8.7 §7; design-v4 §7, Tooling;
bead bhn-gp6tx.6).

A required field is one the FDM machine schema lists as required, other than ``process``, which the call names. A
call that leaves one out gets its entry here, with the type, the unit, what the field means and an example, so the
agent can ask the user or read a spec sheet, and call again."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

__all__ = ["REQUIRED_FDM", "MissingField", "missing_fields"]


@dataclass(frozen=True)
class MissingField:
    """One required field a call left out."""

    field: str
    type: str
    help: str
    example: Any
    unit: str | None = None


REQUIRED_FDM = (
    MissingField(
        "build_volume_mm",
        "list of 3 numbers",
        "The build volume, [x, y, z], from the vendor's spec sheet",
        [325, 320, 325],
        "mm",
    ),
    MissingField(
        "nozzle_mm",
        "list of numbers",
        "The nozzle diameters the machine takes, each from 0.1 to 2.0, from the vendor's spec sheet",
        [0.4],
        "mm",
    ),
    MissingField(
        "hotend_max_c",
        "number",
        "The hotend's highest temperature, from the vendor's spec sheet",
        350,
        "degC",
    ),
)


def missing_fields(machine: dict[str, Any]) -> list[MissingField]:
    """The required fields of an FDM machine that ``machine``, its values so far, doesn't hold."""
    return [each for each in REQUIRED_FDM if each.field not in machine]
