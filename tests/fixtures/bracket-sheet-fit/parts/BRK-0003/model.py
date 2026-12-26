# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""BRK-0003, a bought 5 mm pin, 12 long, in BRK-0001's 6 mm hole (design-v8.7 §14, M4.12).

The pin stands on its base at z = 0 on its own axis, the z axis. ``drawing_features`` names its cylinder ``shank``,
the end the fit interface IF-001 names, by a point halfway up it.
"""

import build123d as bd

KERNEL = "build123d"


def build(params: dict) -> bd.Part:
    radius, length = params["diameter"] / 2, params["length"]
    align = (bd.Align.CENTER, bd.Align.CENTER, bd.Align.MIN)
    return bd.Part() + bd.Cylinder(radius, length, align=align)


def drawing_features(params: dict, shape: bd.Part) -> dict:
    radius, length = params["diameter"] / 2, params["length"]
    return {
        "shank": {
            "kind": "shaft",
            "frame": "assembly_zero",
            "patches": [
                {"support_type": "cylinder", "point_mm": [radius, 0.0, length / 2], "normal": [1.0, 0.0, 0.0]}
            ],
        },
    }
