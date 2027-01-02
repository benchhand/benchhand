# SPDX-FileCopyrightText: 2027 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""ART-0003 of ``perf/articulated``, the hinge pin: a rod of ``radius`` on the X axis from -``half`` to
+``half``. Synthetic, for the performance corpus (bead bhn-zgpoc)."""

import build123d as bd

KERNEL = "build123d"


def build(params: dict) -> bd.Part:
    return (bd.Rot(0, 90, 0) * bd.Cylinder(params["radius"], 2 * params["half"])).solids()[0]


def drawing_features(params: dict, shape: bd.Part) -> dict:
    """The pin's +x end face, which the press drives in."""
    half, radius = params["half"], params["radius"]
    return {
        "pin_end": {
            "kind": "plane_face",
            "frame": "assembly_zero",
            "patches": [
                {"support_type": "plane", "point_mm": [half, 0.0, radius / 2], "normal": [1.0, 0.0, 0.0]}
            ],
        }
    }
