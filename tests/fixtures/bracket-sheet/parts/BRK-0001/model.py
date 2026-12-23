# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""BRK-0001, the drawing spike's study L-bracket in build123d (design-v8.7 §14, M4.11;
``research/drawing-layer/drawing_layer/bracket.py``).

t 2, inner bend radius 2, outer 40 x 30, width 20 and one 6 mm hole through the base at x 25; its volume is
2611.9469 mm3. The profile lies in XZ, with the upright's outer face at x = 0 and the base's bottom face at z = 0,
and the part runs from y = -10 to y = 10. ``drawing_features`` names the faces the part's ``[drawing]`` table
dimensions, each by a witness point on the face, the bends' rounds by a point halfway round each arc, and the hole by
a point on its bore with its entry anchor.
"""

import build123d as bd

KERNEL = "build123d"

PARAMS = {
    "thickness": 2.0,
    "bend_radius": 2.0,
    "width": 20.0,
    "length": 40.0,
    "height": 30.0,
    "hole_x": 25.0,
    "hole_radius": 3.0,
}


def build(params: dict) -> bd.Part:
    t, r, w = params["thickness"], params["bend_radius"], params["width"]
    length, height = params["length"], params["height"]
    with bd.BuildPart() as part:
        with bd.BuildSketch(bd.Plane.XZ):
            with bd.BuildLine():
                bd.Polyline((0, 0), (length, 0), (length, t), (t, t), (t, height), (0, height), close=True)
            bd.make_face()
        bd.extrude(amount=w / 2, both=True)
        bend = part.edges().filter_by(bd.Axis.Y)
        outer = bend.filter_by_position(bd.Axis.X, -0.1, 0.1).filter_by_position(bd.Axis.Z, -0.1, 0.1)
        bd.fillet(outer, t + r)
        bend = part.edges().filter_by(bd.Axis.Y)
        inner = bend.filter_by_position(bd.Axis.X, t - 0.1, t + 0.1).filter_by_position(
            bd.Axis.Z, t - 0.1, t + 0.1
        )
        bd.fillet(inner, r)
        with bd.Locations((params["hole_x"], 0, t)):
            bd.Hole(params["hole_radius"])
    return part.part


def _plane(point: tuple, normal: tuple) -> dict:
    return {
        "kind": "plane_face",
        "frame": "assembly_zero",
        "patches": [{"support_type": "plane", "point_mm": list(point), "normal": list(normal)}],
    }


def _bend(params: dict, radius: float, outward: tuple) -> dict:
    """A bend's round, by a witness halfway round its arc: the bends share their axis at x = z = t + r."""
    t, r = params["thickness"], params["bend_radius"]
    half = 0.5**0.5
    centre = t + r
    return {
        "kind": "round",
        "frame": "assembly_zero",
        "patches": [
            {
                "support_type": "cylinder",
                "point_mm": [centre - radius * half, 0.0, centre - radius * half],
                "normal": [outward[0] * half, outward[1], outward[2] * half],
            }
        ],
    }


def drawing_features(params: dict, shape: bd.Part) -> dict:
    """The bracket's faces, bend rounds and hole by the ids its ``[drawing]`` table names, each face's witness clear
    of the bends and the hole."""
    t, w, length, height = params["thickness"], params["width"], params["length"], params["height"]
    x, r = params["hole_x"], params["hole_radius"]
    bend = params["bend_radius"]
    flat = (x + length) / 2  # between the hole and the base's end
    return {
        "base_bottom_face": _plane((flat, w / 4, 0.0), (0.0, 0.0, -1.0)),
        "base_top_face": _plane((flat, w / 4, t), (0.0, 0.0, 1.0)),
        "base_end_face": _plane((length, 0.0, t / 2), (1.0, 0.0, 0.0)),
        "upright_outer_face": _plane((0.0, 0.0, height / 2 + t), (-1.0, 0.0, 0.0)),
        "upright_inner_face": _plane((t, 0.0, height / 2 + t), (1.0, 0.0, 0.0)),
        "upright_top_face": _plane((t / 2, 0.0, height), (0.0, 0.0, 1.0)),
        "front_face": _plane((flat, -w / 2, t / 2), (0.0, -1.0, 0.0)),
        "back_face": _plane((flat, w / 2, t / 2), (0.0, 1.0, 0.0)),
        "bend_inner": _bend(params, bend, (1.0, 0.0, 1.0)),
        "bend_outer": _bend(params, t + bend, (-1.0, 0.0, -1.0)),
        "hole": {
            "kind": "bore",
            "frame": "assembly_zero",
            "patches": [
                {"support_type": "cylinder", "point_mm": [x + r, 0.0, t / 2], "normal": [-1.0, 0.0, 0.0]}
            ],
            "anchors": {"entry": {"point_mm": [x, 0.0, t], "direction": [0.0, 0.0, -1.0]}},
        },
    }
