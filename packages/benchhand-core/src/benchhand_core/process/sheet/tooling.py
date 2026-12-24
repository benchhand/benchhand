# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The press brake's tools as flatmat's catalogue names them (design-v8.7 §6 Selection; ``cad-app/unfold`` takes tools
by those names).

A ``cad-app/unfold`` request names a punch and a die of flatmat's built-in catalogue, not their geometry, so the bend
order is searched against the machine's tools only when they are those tools. :func:`flatmat_names` finds the
catalogue tool whose figures equal the machine's, whatever the machine calls it, and gives no name for a tool that
matches none: a plan made against other tools than the machine's would be no evidence about it, so
``bend.tooling_missing`` follows. The figures are flatmat 0.2.1's own (``flatmat.tooling.PUNCHES`` and ``DIES``);
``providers/sheet-flatmat/tests/test_plugin_recordings.py`` holds them equal to the installed catalogue. A tool's
width and clamp, which the machine's fields don't state, are the catalogue's."""

from __future__ import annotations

from benchhand_contracts.models.process.sheet_schema import SheetDie, SheetPunch

__all__ = ["DIES", "PUNCHES", "flatmat_names", "mismatches"]

Punch = tuple[float, float, float, float, float, float | None]
Die = tuple[float, float, float]

PUNCHES: dict[str, Punch] = {
    # height, tip angle, tip radius, throat depth, throat bottom, throat top
    "straight_88": (100.0, 88.0, 0.8, 0.0, 0.0, None),
    "gooseneck_88": (110.0, 88.0, 0.8, 40.0, 20.0, 100.0),
    "acute_30": (100.0, 30.0, 0.6, 0.0, 0.0, None),
    "bendfm": (300.0, 90.0, 1.0, 0.0, 0.0, None),
}
DIES: dict[str, Die] = {
    # V, angle, shoulder radius; flatmat also takes "V<opening>" for an 88 degree die of its typical shoulder
    "V16_30": (16.0, 30.0, 1.6),
    "bendfm": (40.0, 90.0, 2.0),
}
_V_ANGLE = 88.0


def _shoulder(v: float) -> float:
    """flatmat's typical shoulder radius for a V opening: about 0.1 V, at least 0.5 mm."""
    return round(max(0.5, 0.1 * v), 1)


def _punch_name(punch: SheetPunch) -> str | None:
    figures: Punch = (
        punch.height_mm,
        punch.tip_angle_deg,
        punch.tip_radius_mm,
        punch.throat_depth_mm or 0.0,
        punch.throat_bottom_mm or 0.0,
        punch.throat_top_mm,
    )
    return next((name for name, found in PUNCHES.items() if found == figures), None)


def _die_name(die: SheetDie) -> str | None:
    figures: Die = (die.v_mm, die.angle_deg, die.shoulder_radius_mm)
    named = next((name for name, found in DIES.items() if found == figures), None)
    if named is not None:
        return named
    if die.angle_deg == _V_ANGLE and die.shoulder_radius_mm == _shoulder(die.v_mm):
        return f"V{die.v_mm:g}"
    return None


def flatmat_names(punch: SheetPunch, die: SheetDie) -> tuple[str, str] | None:
    """The catalogue names of the machine's ``punch`` and ``die``, or None when either isn't a catalogue tool."""
    names = (_punch_name(punch), _die_name(die))
    return None if names[0] is None or names[1] is None else (names[0], names[1])


def mismatches(punch: SheetPunch, die: SheetDie) -> list[str]:
    """Each of ``punch`` and ``die`` that matches no catalogue tool, with the figures that were compared."""
    found = []
    if _punch_name(punch) is None:
        found.append(
            f"the punch {punch.name} ({punch.height_mm:g} mm high, {punch.tip_angle_deg:g}°, tip radius "
            f"{punch.tip_radius_mm:g} mm) is no tool of flatmat's catalogue"
        )
    if _die_name(die) is None:
        found.append(
            f"the die {die.name} (V {die.v_mm:g} mm, {die.angle_deg:g}°, shoulder radius {die.shoulder_radius_mm:g} "
            "mm) is no tool of flatmat's catalogue"
        )
    return found
