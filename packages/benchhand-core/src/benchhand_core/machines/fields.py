# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""What a guided ``machine.new`` says about each field a machine must have (design-v8.7 §7; design-v4 §7, Tooling;
beads bhn-gp6tx.6 and bhn-ni4ib.24).

A required field is one the process's machine schema lists as required, other than ``process``, which the call names:
an FDM machine's volume, nozzles and hotend, a press brake's punches and dies. A call that leaves one out gets its
entry here, with the type, the unit, what the field means and an example, so the agent can ask the user or read a
spec sheet, and call again."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

__all__ = [
    "RECOMMENDED",
    "REQUIRED",
    "REQUIRED_FDM",
    "REQUIRED_SHEET",
    "MissingField",
    "calibrated",
    "missing_fields",
    "unset_fields",
]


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


REQUIRED_SHEET = (
    MissingField(
        "punches",
        "list of tables",
        "The punches of the press brake, each with name, height_mm, tip_angle_deg and tip_radius_mm in "
        "millimetres and degrees, from the tool maker's catalogue",
        [{"name": "straight-88", "height_mm": 100, "tip_angle_deg": 88, "tip_radius_mm": 0.8}],
    ),
    MissingField(
        "dies",
        "list of tables",
        "The dies of the press brake, each with name, v_mm, angle_deg and shoulder_radius_mm in millimetres "
        "and degrees, from the tool maker's catalogue",
        [{"name": "v12", "v_mm": 12, "angle_deg": 88, "shoulder_radius_mm": 1.5}],
    ),
)
REQUIRED = {"fdm": REQUIRED_FDM, "sheet": REQUIRED_SHEET}
"""The required fields of each process's machine."""

RECOMMENDED_FDM = (
    MissingField(
        "bed_max_c",
        "number",
        "The bed's highest temperature, from the vendor's spec sheet; without it fdm.temperatures reads unknown",
        120,
        "degC",
    ),
    MissingField(
        "materials",
        "list of material ids",
        "The materials the machine prints, as materials.toml names them; without it fdm.material_supported warns",
        ["petg", "pla"],
    ),
)
RECOMMENDED = {"fdm": RECOMMENDED_FDM, "sheet": ()}
"""The optional fields of each process's machine that a check reads, so a machine without one leaves that check
unknown or warning (bead bhn-cx23l: the rc.11 walkthrough's h2d, made from the required fields' examples alone)."""


def unset_fields(process: str, machine: dict[str, Any]) -> list[MissingField]:
    """The recommended fields of a ``process`` machine that ``machine``, its values so far, doesn't hold."""
    return [each for each in RECOMMENDED.get(process, ()) if each.field not in machine]


def missing_fields(process: str, machine: dict[str, Any]) -> list[MissingField]:
    """The required fields of a ``process`` machine that ``machine``, its values so far, doesn't hold."""
    return [each for each in REQUIRED[process] if each.field not in machine]


def calibrated(entry: dict[str, Any]) -> bool:
    """Whether a library entry holds measured values: an FDM machine's ``calibrated`` table, or a press brake's
    bend row taken from coupons, which gives a result the basis ``calibrated``. It reads the entry as it is, so a
    caller asks it only of an entry that is a usable machine
    (:func:`~benchhand_core.machines.resolve.entry_findings` empty): a coupon row of a broken entry is no evidence."""
    if entry.get("process") == "sheet":
        return any(row["source"]["kind"] == "coupon" for row in entry.get("bends") or ())
    return bool(entry.get("calibrated"))
