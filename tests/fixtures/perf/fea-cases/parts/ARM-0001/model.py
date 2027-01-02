# SPDX-FileCopyrightText: 2027 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""ARM-0001 of ``perf/fea-cases``: a hollow square arm, ``length`` along x from 0, ``side`` square with a ``wall``
thick, centred on y and z. Synthetic, for the performance corpus (bead bhn-zgpoc).

``drawing_features`` names its two end faces: ``root`` at x = 0, which every load case holds, and ``tip`` at x =
``length``, which each loads in its own direction."""

import cadquery as cq

KERNEL = "cadquery"


def build(params: dict) -> cq.Shape:
    length, side, wall = params["length"], params["side"], params["wall"]
    outer = cq.Workplane("YZ").rect(side, side).extrude(length)
    inner = cq.Workplane("YZ").rect(side - 2 * wall, side - 2 * wall).extrude(length)
    return outer.cut(inner).val()


def drawing_features(params: dict, shape: cq.Shape) -> dict:
    """Each end face by a point in the middle of its top wall, since the centre of the square is the tube's bore."""
    length, side, wall = params["length"], params["side"], params["wall"]
    z = side / 2 - wall / 2
    ends = {"root": (0.0, -1.0), "tip": (length, 1.0)}
    return {
        name: {
            "kind": "plane_face",
            "frame": "assembly_zero",
            "patches": [{"support_type": "plane", "point_mm": [x, 0.0, z], "normal": [sign, 0.0, 0.0]}],
        }
        for name, (x, sign) in ends.items()
    }
