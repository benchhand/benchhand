# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""TRUSS-0001: the cantilever truss, modelled by hand from the density field of M3.21's ``topopt-cantilever``
(design-v8.7 §14, M3.22).

The profile lies in the x-y plane of the 120 x 40 mm design space and is extruded ``thickness`` along z. It is the
trapezoid from the held face, x = 0, 40 mm tall, to the loaded face, x = 120, 10 mm tall, with two triangular
openings: one by the held face, behind an 8 mm web, and one along the top chord. What stays is a 6 mm bottom chord, a
6 mm top chord and the diagonal between the openings. ``drawing_features`` names the two end faces: ``fixed_end`` at
x = 0, which the load case holds, and ``load_strip`` at x = 120, which it loads.
"""

import cadquery as cq

KERNEL = "cadquery"

OUTLINE = [(0.0, 0.0), (120.0, 0.0), (120.0, 10.0), (0.0, 40.0)]
OPENINGS = [
    [(8.0, 6.0), (54.0, 6.0), (8.0, 32.0)],
    [(66.0, 6.0), (112.0, 6.0), (20.0, 29.0)],
]


def _prism(points: list[tuple[float, float]], thickness: float) -> cq.Workplane:
    return cq.Workplane("XY").polyline(points).close().extrude(thickness)


def build(params: dict) -> cq.Shape:
    thickness = params["thickness"]
    truss = _prism(OUTLINE, thickness)
    for opening in OPENINGS:
        truss = truss.cut(_prism(opening, thickness))
    return truss.val()


def drawing_features(params: dict, shape: cq.Shape) -> dict:
    """Each end face by its normal and its x: the first opening's wall at x = 8 faces +x too, so the normal alone
    doesn't name the loaded face."""
    box = shape.BoundingBox()
    ends = {"fixed_end": (cq.Vector(-1, 0, 0), box.xmin), "load_strip": (cq.Vector(1, 0, 0), box.xmax)}
    features: dict[str, dict] = {}
    for face in shape.Faces():
        for name, (normal, x) in ends.items():
            point = face.Center()
            if face.normalAt(point).dot(normal) > 0.99 and abs(point.x - x) < 1e-6:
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
