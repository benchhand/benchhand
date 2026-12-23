# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""HSW-0003, the stop block. Its edge at y 10, z 20 sin 60 deg is the one point of the block at 60 deg about the
hinge axis, and every other point lies further round, so the moving plate's top face meets it at 60.0 deg."""

import math

from build123d import Box, Part, Pos

KERNEL = "build123d"

PARAMS = {"reach": 20.0, "meet_deg": 60.0}


def build(params: dict) -> Part:
    p = params
    y1 = p["reach"] * math.cos(math.radians(p["meet_deg"]))
    z0 = p["reach"] * math.sin(math.radians(p["meet_deg"]))
    low, high = (-10.0, 2.0, z0), (10.0, y1, z0 + 10.0)
    size = [b - a for a, b in zip(low, high, strict=True)]
    return Pos(*[(a + b) / 2 for a, b in zip(low, high, strict=True)]) * Box(*size)
