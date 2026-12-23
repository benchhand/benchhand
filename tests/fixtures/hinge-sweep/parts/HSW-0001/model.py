# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""HSW-0001, the fixed hinge plate: a plate and its bushing knuckle on the hinge axis, X through the origin.

The bore is 0.01 mm under the pin, so the pin and the bushing overlap in a thin intended tube, inside the fit
region of IF-001. With ``stop``, the plate also carries a column, a beam and a drop to a thin stop sheet at 30.5 deg
about the axis, which the moving plate's lug crosses only between the samples at 30 and 31 deg (M3.11, C-03).
"""

from build123d import Box, Cylinder, Location, Part, Pos, Rot

KERNEL = "build123d"

PARAMS = {"bore_r": 1.99, "bushing_r": 4.0, "half_width": 10.0, "stop": False, "stop_deg": 30.5}


def _box(low: tuple, high: tuple) -> Part:
    size = [b - a for a, b in zip(low, high, strict=True)]
    return Pos(*[(a + b) / 2 for a, b in zip(low, high, strict=True)]) * Box(*size)


def _stop(p: dict) -> Part:
    """The column at y -6 to -4.5, the beam over the sweep at z 48 to 50, the drop at y 36 to 38 and the stop sheet,
    0.05 mm thick, radial from 40.5 to 46.5 mm at ``stop_deg``."""
    column = _box((-10, -6, -1), (-8.5, -4.5, 50))
    beam = _box((-10, -6, 48), (-8.5, 38, 50))
    drop = _box((-10, 36, 21), (-8.5, 38, 49))
    sheet = Location((0, 0, 0), (p["stop_deg"], 0, 0)) * _box((-10, 40.5, -0.025), (-6, 46.5, 0.025))
    return column + beam + drop + sheet


def build(params: dict) -> Part:
    p = params
    w = p["half_width"]
    tube = Rot(0, 90, 0) * (Cylinder(p["bushing_r"], 2 * w) - Cylinder(p["bore_r"], 2 * w))
    plate = _box((-w, -40, -3), (w, -3.5, 0))
    part = tube + plate
    if p["stop"]:
        part = part + _stop(p)
    return part.solids()[0]
