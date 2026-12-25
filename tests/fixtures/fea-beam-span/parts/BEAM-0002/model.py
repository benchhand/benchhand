# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""BEAM-0002: a beam built in at both ends with a short load strip at mid-span, the FEA fixture whose retained peak
lies away from every held and loaded face while its built-in ends carry more inside their zones (beads bhn-mvteh and
bhn-vagwp).

The box runs along x from 0 to ``length``, centred on y and z. Its top face is cut at mid-span into three faces, so a
strip ``load_length`` long, across the whole width, is a face of its own: ``drawing_features`` names that strip
``load_strip``, and the two end faces ``fixed_left`` at x = 0 and ``fixed_right`` at x = ``length``, which a load case
holds. The three pieces are fused without merging their coplanar faces, so the STEP keeps the strip's edges.
"""

import cadquery as cq

KERNEL = "cadquery"


def build(params: dict) -> cq.Shape:
    length, width, height, strip = params["length"], params["width"], params["height"], params["load_length"]
    edges = [0.0, (length - strip) / 2, (length + strip) / 2, length]
    pieces = [
        cq.Workplane("XY").box(high - low, width, height, centered=(False, True, True)).translate((low, 0, 0))
        for low, high in zip(edges, edges[1:], strict=False)
    ]
    beam = pieces[0]
    for piece in pieces[1:]:
        beam = beam.union(piece, clean=False)
    return beam.val().Solids()[0]


def drawing_features(params: dict, shape: cq.Shape) -> dict:
    strip_x = params["length"] / 2
    wanted = {
        "fixed_left": (cq.Vector(0, 0, 0), cq.Vector(-1, 0, 0)),
        "fixed_right": (cq.Vector(params["length"], 0, 0), cq.Vector(1, 0, 0)),
        "load_strip": (cq.Vector(strip_x, 0, params["height"] / 2), cq.Vector(0, 0, 1)),
    }
    features: dict[str, dict] = {}
    for face in shape.Faces():
        point = face.Center()
        for name, (centre, normal) in wanted.items():
            if (point - centre).Length < 1e-6 and face.normalAt(point).dot(normal) > 0.99:
                features[name] = {
                    "kind": "plane_face",
                    "frame": "assembly_zero",
                    "patches": [
                        {
                            "support_type": "plane",
                            "point_mm": list(point.toTuple()),
                            "normal": list(normal.toTuple()),
                        }
                    ],
                }
    return features
