# SPDX-FileCopyrightText: 2027 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""TOP-0001 of ``perf/topopt``: the design space of a wall bracket, a slab ``length`` along x from 0, ``depth``
along y from 0 and ``thickness`` along z from 0, held at x = 0 and loaded down at its far end. Synthetic, for the
performance corpus (bead bhn-zgpoc). ``drawing_features`` names the held face ``wall`` and the loaded one ``end``."""

import cadquery as cq

KERNEL = "cadquery"


def build(params: dict) -> cq.Shape:
    length, depth, thickness = params["length"], params["depth"], params["thickness"]
    return cq.Workplane("XY").box(length, depth, thickness, centered=False).val()


def drawing_features(params: dict, shape: cq.Shape) -> dict:
    length, depth, thickness = params["length"], params["depth"], params["thickness"]
    ends = {"wall": (0.0, -1.0), "end": (length, 1.0)}
    return {
        name: {
            "kind": "plane_face",
            "frame": "assembly_zero",
            "patches": [
                {
                    "support_type": "plane",
                    "point_mm": [x, depth / 2, thickness / 2],
                    "normal": [sign, 0.0, 0.0],
                }
            ],
        }
        for name, (x, sign) in ends.items()
    }
