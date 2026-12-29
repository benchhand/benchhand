# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""BRK-0001 of ``bracket-sheet-fillets``, ``bracket-sheet``'s L-bracket with fillets in build123d (M6.4a, bead
bhn-bn3w.9.11).

t 2, inner bend radius 3, outer 40 x 30, width 20 and one 6 mm hole through the base at x 25. The profile lies in
XZ, with the upright's outer face at x = 0 and the base's bottom face at z = 0, and the part runs from y = -10 to
y = 10. A notch 8 deep and 8 wide is cut into the base's end, its two inner corners filleted, each with its own
radius, so a count over them can be made unequal. A groove runs across the base's top along y: an arc whose centre
lies above the base, where no tangent face fixes it. ``drawing_features`` names the faces the part's ``[drawing]``
table dimensions, each by a witness point on the face, each round by a point halfway round its arc, and the hole by
a point on its bore with its entry anchor.
"""

import build123d as bd

KERNEL = "build123d"
HALF = 0.5**0.5


def _notch(part: bd.BuildPart, params: dict) -> None:
    """The notch through the base's end, and a fillet in each of its inner corners."""
    t, length = params["thickness"], params["length"]
    depth, half = params["notch_depth"], params["notch_width"] / 2
    with bd.Locations((length - depth / 2 + 1, 0, t / 2)):
        bd.Box(depth + 2, 2 * half, t + 2, mode=bd.Mode.SUBTRACT)
    for side, radius in ((-1, params["notch_front_radius"]), (1, params["notch_back_radius"])):
        corner = (
            part.edges()
            .filter_by(bd.Axis.Z)
            .filter_by_position(bd.Axis.X, length - depth - 0.1, length - depth + 0.1)
            .filter_by_position(bd.Axis.Y, side * half - 0.1, side * half + 0.1)
        )
        bd.fillet(corner, radius)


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
        _notch(part, params)
        with bd.Locations(bd.Location((params["groove_x"], 0, t + params["groove_rise"]), (90, 0, 0))):
            bd.Cylinder(params["groove_radius"], w + 2, mode=bd.Mode.SUBTRACT)
        with bd.Locations((params["hole_x"], 0, t)):
            bd.Hole(params["hole_radius"])
    return part.part


def _plane(point: tuple, normal: tuple) -> dict:
    return {
        "kind": "plane_face",
        "frame": "assembly_zero",
        "patches": [{"support_type": "plane", "point_mm": list(point), "normal": list(normal)}],
    }


def _round(kind: str, point: tuple, normal: tuple) -> dict:
    return {
        "kind": kind,
        "frame": "assembly_zero",
        "patches": [{"support_type": "cylinder", "point_mm": list(point), "normal": list(normal)}],
    }


def _bend(params: dict, radius: float, outward: tuple) -> dict:
    """A bend's round, by a witness halfway round its arc: the bends share their axis at x = z = t + r."""
    centre = params["thickness"] + params["bend_radius"]
    point = (centre - radius * HALF, 0.0, centre - radius * HALF)
    return _round("round", point, (outward[0] * HALF, outward[1], outward[2] * HALF))


def _notch_fillet(params: dict, side: int, radius: float) -> dict:
    """A notch corner's fillet, by a witness halfway round its arc; its face looks into the notch, at its centre."""
    x = params["length"] - params["notch_depth"] + radius
    y = side * (params["notch_width"] / 2 - radius)
    point = (x - radius * HALF, y + side * radius * HALF, params["thickness"] / 2)
    return _round("fillet", point, (HALF, -side * HALF, 0.0))


def drawing_features(params: dict, shape: bd.Part) -> dict:
    """The bracket's faces, rounds and hole by the ids its ``[drawing]`` table names, each face's witness clear of
    the bends, the notch, the groove and the hole."""
    t, w, length, height = params["thickness"], params["width"], params["length"], params["height"]
    x, r = params["hole_x"], params["hole_radius"]
    bend = params["bend_radius"]
    flat = (x + length) / 2  # between the hole and the base's end
    side = (params["notch_width"] / 2 + w / 2) / 2  # between the notch and the base's side
    groove = (params["groove_x"], 0.0, t + params["groove_rise"] - params["groove_radius"])
    return {
        "base_bottom_face": _plane((flat, side, 0.0), (0.0, 0.0, -1.0)),
        "base_top_face": _plane((flat, side, t), (0.0, 0.0, 1.0)),
        "base_end_face": _plane(
            (length, -side, t / 2), (1.0, 0.0, 0.0)
        ),  # the front half, which the front view sees
        "upright_outer_face": _plane((0.0, 0.0, height / 2 + t), (-1.0, 0.0, 0.0)),
        "upright_inner_face": _plane((t, 0.0, height / 2 + t), (1.0, 0.0, 0.0)),
        "upright_top_face": _plane((t / 2, 0.0, height), (0.0, 0.0, 1.0)),
        "front_face": _plane((flat, -w / 2, t / 2), (0.0, -1.0, 0.0)),
        "back_face": _plane((flat, w / 2, t / 2), (0.0, 1.0, 0.0)),
        "bend_inner": _bend(params, bend, (1.0, 0.0, 1.0)),
        "bend_outer": _bend(params, t + bend, (-1.0, 0.0, -1.0)),
        "notch_front_fillet": _notch_fillet(params, -1, params["notch_front_radius"]),
        "notch_back_fillet": _notch_fillet(params, 1, params["notch_back_radius"]),
        "groove": _round("groove", groove, (0.0, 0.0, 1.0)),
        "hole": {
            "kind": "bore",
            "frame": "assembly_zero",
            "patches": [
                {"support_type": "cylinder", "point_mm": [x + r, 0.0, t / 2], "normal": [-1.0, 0.0, 0.0]}
            ],
            "anchors": {"entry": {"point_mm": [x, 0.0, t], "direction": [0.0, 0.0, -1.0]}},
        },
    }
