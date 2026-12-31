# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""BRK-0001 of ``bracket-sheet-incline``, a block with a 30 degree ramp and a pocket sunk square to it, in build123d
(M6.4c, bead bhn-bn3w.9.13).

The block runs from x = 0 to its width, and its profile lies in YZ: the bottom face at z = 0, the front face at
y = 0, a flat top at z = height as far as y = flat, then a ramp down toward +y at ``ramp_deg`` to the back face at
y = length. The ramp's outward normal is (0, sin, cos) of the angle, so the ramp is inclined to the plan and the
front view and seen edge-on only along x. A rectangular pocket is sunk into the ramp's middle, square to it, to
``pocket_depth``: its floor is parallel to the ramp. ``drawing_features`` names the faces the part's ``[drawing]``
table dimensions, each by a witness point on the face, the ramp's and the floor's clear of the pocket's walls.
``floor_tilt_deg``, 0 unless a test passes another, turns the pocket about x by that much more than the ramp,
so its floor is no longer parallel to the ramp but both stay edge-on along x. An optional ``twin_offset``, 0 unless a
test passes another, sinks a second pocket like the first, that far from it along x; ``twin_floor`` names its floor.
"""

import math

import build123d as bd

KERNEL = "build123d"


def _ramp(params: dict) -> tuple[tuple[float, float, float], tuple[float, float, float], float]:
    """The ramp's middle, its outward unit normal and its length along the slope."""
    angle = math.radians(params["ramp_deg"])
    run = params["length"] - params["flat"]
    middle_y = params["flat"] + run / 2
    middle_z = params["height"] - (run / 2) * math.tan(angle)
    normal = (0.0, math.sin(angle), math.cos(angle))
    return (params["width"] / 2, middle_y, middle_z), normal, run / math.cos(angle)


def _floor_normal(params: dict) -> tuple[float, float, float]:
    """The pocket's axis and its floor's outward normal: the ramp's, turned about x by ``floor_tilt_deg``."""
    angle = math.radians(params["ramp_deg"] + params["floor_tilt_deg"])
    return (0.0, math.sin(angle), math.cos(angle))


def _pocket_xs(params: dict) -> list[float]:
    """The x of each pocket's middle: the block's middle, and with a ``twin_offset`` the twin's beside it."""
    middle = params["width"] / 2
    return [middle] if params["twin_offset"] == 0 else [middle, middle + params["twin_offset"]]


def build(params: dict) -> bd.Part:
    width, length, height, flat = params["width"], params["length"], params["height"], params["flat"]
    drop = (length - flat) * math.tan(math.radians(params["ramp_deg"]))
    middle, _, _ = _ramp(params)
    with bd.BuildPart() as part:
        with bd.BuildSketch(bd.Plane.YZ):
            with bd.BuildLine():
                bd.Polyline(
                    (0, 0), (length, 0), (length, height - drop), (flat, height), (0, height), close=True
                )
            bd.make_face()
        bd.extrude(amount=width)
        for x in _pocket_xs(params):
            slope = bd.Plane(origin=(x, *middle[1:]), x_dir=(1, 0, 0), z_dir=_floor_normal(params))
            with bd.BuildSketch(slope):
                bd.Rectangle(params["pocket_width"], params["pocket_length"])
            bd.extrude(amount=-params["pocket_depth"], mode=bd.Mode.SUBTRACT)
    return part.part


def _plane(point: tuple, normal: tuple) -> dict:
    return {
        "kind": "plane_face",
        "frame": "assembly_zero",
        "patches": [{"support_type": "plane", "point_mm": list(point), "normal": list(normal)}],
    }


def drawing_features(params: dict, shape: bd.Part) -> dict:
    """The block's faces by the ids its ``[drawing]`` table names: the ramp's witness beside the pocket, at x 2, and
    the floor's at the pocket's middle, and the twin's floor at its middle when there is one."""
    width, length, height, flat = params["width"], params["length"], params["height"], params["flat"]
    (_, my, mz), normal, _ = _ramp(params)
    depth, sunk = params["pocket_depth"], _floor_normal(params)
    floor = (width / 2, my - depth * sunk[1], mz - depth * sunk[2])
    xs = _pocket_xs(params)
    twin = {"twin_floor": _plane((xs[1], floor[1], floor[2]), sunk)} if len(xs) > 1 else {}
    return twin | {
        "bottom_face": _plane((width / 2, length / 2, 0.0), (0.0, 0.0, -1.0)),
        "top_face": _plane((width / 2, flat / 2, height), (0.0, 0.0, 1.0)),
        "front_face": _plane((width / 2, 0.0, height / 2), (0.0, -1.0, 0.0)),
        "back_face": _plane((width / 2, length, 1.0), (0.0, 1.0, 0.0)),
        "left_face": _plane((0.0, length / 2, 1.0), (-1.0, 0.0, 0.0)),
        "right_face": _plane((width, length / 2, 1.0), (1.0, 0.0, 0.0)),
        "ramp_face": _plane((2.0, my, mz), normal),
        "pocket_floor": _plane(floor, sunk),
    }
