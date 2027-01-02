# SPDX-FileCopyrightText: 2027 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""DRW-0002 of ``perf/drawings``: a block ``length`` along x from 0, ``width`` centred on y and ``height`` up from z 0,
with a vertical through hole of ``hole_radius`` at each x of ``holes``. Synthetic, for the performance corpus (bead
bhn-zgpoc). ``drawing_features`` names its six faces and its holes, ``hole_1`` first, for the sheets its
``[drawing]`` table draws."""

import build123d as bd

KERNEL = "build123d"


def build(params: dict) -> bd.Part:
    length, width, height = params["length"], params["width"], params["height"]
    low = (bd.Align.MIN, bd.Align.CENTER, bd.Align.MIN)
    block = bd.Box(length, width, height, align=low)
    for x in params["holes"]:
        block -= bd.Pos(x, 0, 0) * bd.Cylinder(
            params["hole_radius"], height, align=(bd.Align.CENTER, bd.Align.CENTER, bd.Align.MIN)
        )
    return block.solids()[0]


def _plane(point: tuple, normal: tuple) -> dict:
    return {
        "kind": "plane_face",
        "frame": "assembly_zero",
        "patches": [{"support_type": "plane", "point_mm": list(point), "normal": list(normal)}],
    }


def drawing_features(params: dict, shape: bd.Part) -> dict:
    """Each face by a point clear of the holes, and each hole by a point on its wall."""
    length, width, height, r = params["length"], params["width"], params["height"], params["hole_radius"]
    clear = params["clear_x"]
    features = {
        "bottom_face": _plane((clear, width / 4, 0.0), (0.0, 0.0, -1.0)),
        "top_face": _plane((clear, width / 4, height), (0.0, 0.0, 1.0)),
        "left_face": _plane((0.0, 0.0, height / 2), (-1.0, 0.0, 0.0)),
        "right_face": _plane((length, 0.0, height / 2), (1.0, 0.0, 0.0)),
        "front_face": _plane((clear, -width / 2, height / 2), (0.0, -1.0, 0.0)),
        "back_face": _plane((clear, width / 2, height / 2), (0.0, 1.0, 0.0)),
    }
    for index, x in enumerate(params["holes"]):
        features[f"hole_{index + 1}"] = {
            "kind": "bore",
            "frame": "assembly_zero",
            "patches": [
                {"support_type": "cylinder", "point_mm": [x + r, 0.0, height / 2], "normal": [-1.0, 0.0, 0.0]}
            ],
            "anchors": {"entry": {"point_mm": [x, 0.0, height], "direction": [0.0, 0.0, -1.0]}},
        }
    return features
