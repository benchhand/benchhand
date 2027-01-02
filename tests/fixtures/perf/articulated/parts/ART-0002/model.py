# SPDX-FileCopyrightText: 2027 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""ART-0002 of ``perf/articulated``, the arm: two knuckles on the hinge axis, outside the base's bushing, each with
a bore 0.1 mm over the pin's radius, joined by a plate on the +y side that starts ``plate_from`` mm off the axis, so
it clears the bushing at every angle. Synthetic, for the performance corpus (bead bhn-zgpoc)."""

import build123d as bd

KERNEL = "build123d"


def _box(low: tuple, high: tuple) -> bd.Part:
    size = [b - a for a, b in zip(low, high, strict=True)]
    return bd.Pos(*[(a + b) / 2 for a, b in zip(low, high, strict=True)]) * bd.Box(*size)


def build(params: dict) -> bd.Part:
    inner, outer, start = params["knuckle_from"], params["knuckle_to"], params["plate_from"]
    length = outer - inner
    arm = _box((-outer, start, -3), (outer, 50, 0))
    for sign in (1, -1):
        centre = sign * (inner + outer) / 2
        knuckle = (
            bd.Pos(centre, 0, 0)
            * bd.Rot(0, 90, 0)
            * (bd.Cylinder(params["outer_r"], length) - bd.Cylinder(params["bore_r"], length))
        )
        low, high = sorted((sign * inner, sign * outer))
        arm += knuckle + _box((low, params["outer_r"] - 1, -3), (high, start + 1, 0))
    return arm.solids()[0]


def drawing_features(params: dict, shape: bd.Part) -> dict:
    """The +x knuckle's inner face, which faces the base's bushing across the clearance."""
    inner, outer, bore = params["knuckle_from"], params["outer_r"], params["bore_r"]
    return {
        "knuckle_face": {
            "kind": "plane_face",
            "frame": "assembly_zero",
            "patches": [
                {
                    "support_type": "plane",
                    "point_mm": [inner, 0.0, (outer + bore) / 2],
                    "normal": [-1.0, 0.0, 0.0],
                }
            ],
        }
    }
