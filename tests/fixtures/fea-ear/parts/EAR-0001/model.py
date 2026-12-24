# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""EAR-0001: a short ear, 8 x 8 x 4 mm, the strength-eligibility fixture of M3.17 (design-v8.7 §14, C-06).

The box runs along x from 0 to ``length``, centred on y and z. ``drawing_features`` names its two end faces:
``fixed_end`` at x = 0, which a load case holds, and ``load_end`` at x = ``length``, which it loads.
"""

import cadquery as cq

KERNEL = "cadquery"


def build(params: dict) -> cq.Shape:
    length, width, height = params["length"], params["width"], params["height"]
    return cq.Workplane("XY").box(length, width, height, centered=(False, True, True)).val()


def drawing_features(params: dict, shape: cq.Shape) -> dict:
    ends = {"fixed_end": cq.Vector(-1, 0, 0), "load_end": cq.Vector(1, 0, 0)}
    features: dict[str, dict] = {}
    for face in shape.Faces():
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
