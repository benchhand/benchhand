# SPDX-FileCopyrightText: 2027 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""ART-0001 of ``perf/articulated``, the base: a plate on the -y side of the hinge axis, X through the origin, as wide as the bushing, and a
bushing tube on that axis from x -``half`` to +``half``, whose bore is 0.01 mm under the pin's radius, so the
pressed pin overlaps it in a thin tube inside IF-001's region. Synthetic, for the performance corpus (bead bhn-zgpoc)."""

import build123d as bd

KERNEL = "build123d"


def _box(low: tuple, high: tuple) -> bd.Part:
    size = [b - a for a, b in zip(low, high, strict=True)]
    return bd.Pos(*[(a + b) / 2 for a, b in zip(low, high, strict=True)]) * bd.Box(*size)


def build(params: dict) -> bd.Part:
    half = params["half"]
    tube = bd.Rot(0, 90, 0) * (
        bd.Cylinder(params["outer_r"], 2 * half) - bd.Cylinder(params["bore_r"], 2 * half)
    )
    plate = _box((-half, -45, -3), (half, -4, 0))
    return (tube + plate).solids()[0]


def drawing_features(params: dict, shape: bd.Part) -> dict:
    """The bushing's +x end face, where the pin's end sits flush once pressed."""
    half, outer, bore = params["half"], params["outer_r"], params["bore_r"]
    return {
        "bushing_face": {
            "kind": "plane_face",
            "frame": "assembly_zero",
            "patches": [
                {
                    "support_type": "plane",
                    "point_mm": [half, 0.0, (outer + bore) / 2],
                    "normal": [1.0, 0.0, 0.0],
                }
            ],
        }
    }
