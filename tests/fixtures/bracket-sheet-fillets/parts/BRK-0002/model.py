# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""BRK-0002 of ``bracket-sheet-fillets``, BRK-0001's filleted L-bracket modelled in CadQuery (M6.4a, bead
bhn-bn3w.9.11): the same solid, so the part sheet that build123d draws from this part's AP242 equals BRK-0001's.

t 2, inner bend radius 3, outer 40 x 30, width 20, one 6 mm hole through the base at x 25, a notch in the base's
end with its two inner corners filleted, and a groove across the base's top along y. ``drawing_features`` names the
same faces at the same witness points as BRK-0001's hook.
"""

import cadquery as cq

KERNEL = "cadquery"
HALF = 0.5**0.5


def build(params: dict) -> cq.Shape:
    t, r, w = params["thickness"], params["bend_radius"], params["width"]
    length, height = params["length"], params["height"]
    depth, half = params["notch_depth"], params["notch_width"] / 2
    profile = [(0, 0), (length, 0), (length, t), (t, t), (t, height), (0, height)]
    body = cq.Workplane("XZ").polyline(profile).close().extrude(w / 2, both=True)
    body = body.edges("|Y").edges(cq.selectors.NearestToPointSelector((0, 0, 0))).fillet(t + r)
    body = body.edges("|Y").edges(cq.selectors.NearestToPointSelector((t, 0, t))).fillet(r)
    body = body.cut(cq.Solid.makeBox(depth + 2, 2 * half, t + 2, cq.Vector(length - depth, -half, -1)))
    for side, radius in ((-1, params["notch_front_radius"]), (1, params["notch_back_radius"])):
        corner = cq.selectors.NearestToPointSelector((length - depth, side * half, t / 2))
        body = body.edges("|Z").edges(corner).fillet(radius)
    groove = cq.Solid.makeCylinder(
        params["groove_radius"],
        w + 2,
        cq.Vector(params["groove_x"], -w / 2 - 1, t + params["groove_rise"]),
        cq.Vector(0, 1, 0),
    )
    bore = cq.Solid.makeCylinder(params["hole_radius"], t + 2, cq.Vector(params["hole_x"], 0, -1))
    return body.val().cut(groove).cut(bore)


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


def drawing_features(params: dict, shape: cq.Shape) -> dict:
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
