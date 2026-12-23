# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""HSW-0002, the moving hinge plate: a plate on two arms from its pin, on the hinge axis, X through the origin.

At the hinge's nominal 0 deg the plate lies in z -3 to 0 for y 5 to 40, and a positive angle about +X lifts it.
With ``lug``, a lug 0.05 mm thick runs on from the plate's end at x -8 to -6 (M3.11, C-03).
"""

from build123d import Box, Cylinder, Part, Pos, Rot

KERNEL = "build123d"

PARAMS = {"pin_r": 2.0, "pin_half_length": 15.0, "lug": False}


def _box(low: tuple, high: tuple) -> Part:
    size = [b - a for a, b in zip(low, high, strict=True)]
    return Pos(*[(a + b) / 2 for a, b in zip(low, high, strict=True)]) * Box(*size)


def build(params: dict) -> Part:
    p = params
    h = p["pin_half_length"]
    pin = Rot(0, 90, 0) * Cylinder(p["pin_r"], 2 * h)
    plate = _box((-h, 5, -3), (h, 40, 0))
    arms = _box((11, 0, -2), (h, 5.5, 0)) + _box((-h, 0, -2), (-11, 5.5, 0))
    part = pin + plate + arms
    if p["lug"]:
        part = part + _box((-8, 39, -0.05), (-6, 46, 0))
    return part.solids()[0]
