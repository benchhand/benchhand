# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""KRS-0001: a plate with a central hole, the curved stress raiser of the static analysis (M3.18, bead bhn-ni4ib.19).

The plate runs along x from 0 to ``length``, centred on y and z, ``width`` wide and ``thickness`` thick, with a
through hole of diameter ``hole`` along z at its centre. ``drawing_features`` names its two end faces: ``fixed_end``
at x = 0, which a load case holds, and ``load_end`` at x = ``length``, which it pulls.
"""

import cadquery as cq

KERNEL = "cadquery"


def build(params: dict) -> cq.Shape:
    length, width, thickness = params["length"], params["width"], params["thickness"]
    plate = cq.Workplane("XY").box(length, width, thickness, centered=(False, True, True))
    return plate.faces(">Z").workplane().center(length / 2, 0).hole(params["hole"]).val()


def drawing_features(params: dict, shape: cq.Shape) -> dict:
    ends = {"fixed_end": cq.Vector(-1, 0, 0), "load_end": cq.Vector(1, 0, 0)}
    features: dict[str, dict] = {}
    for face in shape.Faces():
        if face.geomType() != "PLANE":
            continue
        for name, normal in ends.items():
            point = face.Center()
            if face.normalAt(point).dot(normal) > 0.99:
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
