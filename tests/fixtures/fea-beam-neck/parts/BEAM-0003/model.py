# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""BEAM-0003: a beam held at its thick root, with a thin neck between two smooth tapers and a thick tip block that
carries a couple, the FEA fixture whose governing section lies in the part outside every zone (beads bhn-mvteh and
bhn-vagwp).

The profile runs along x from 0, centred on z, and is extruded ``width`` across y, centred on it. The root block is
``root_length`` long and ``height`` high; a taper ``taper_length`` long falls to the neck, ``neck_length`` long and
``neck_height`` high; a second taper rises back to ``height`` for the tip block, ``tip_length`` long. Each taper is a
spline whose tangent is level at both ends, so the tapers meet the blocks and the neck without a corner. The tip
block's top face holds a strip ``strip_length`` long from ``top_strip_x``, and its bottom face one from
``bottom_strip_x``, each a face of its own: ``drawing_features`` names them ``couple_down`` and ``couple_up``, and the
root's end face at x = 0 ``fixed_root``.
"""

import cadquery as cq

KERNEL = "cadquery"

LEVEL = (1, 0)
"""The tangent at each end of a taper: level, so the profile has no corner there."""


def _ends(params: dict) -> tuple[float, float, float, float, float]:
    """Where the first taper starts and ends, where the second starts and ends, and the beam's end, along x."""
    first = params["root_length"]
    neck = first + params["taper_length"]
    second = neck + params["neck_length"]
    block = second + params["taper_length"]
    return first, neck, second, block, block + params["tip_length"]


def build(params: dict) -> cq.Shape:
    first, neck, second, block, end = _ends(params)
    high, low = params["height"] / 2, params["neck_height"] / 2
    strip, top, bottom = params["strip_length"], params["top_strip_x"], params["bottom_strip_x"]
    back = (-LEVEL[0], -LEVEL[1])
    profile = (
        cq.Workplane("XZ")
        .moveTo(0, -high)
        .lineTo(first, -high)
        .spline([(neck, -low)], tangents=[LEVEL, LEVEL], includeCurrent=True)
        .lineTo(second, -low)
        .spline([(block, -high)], tangents=[LEVEL, LEVEL], includeCurrent=True)
        .lineTo(bottom, -high)
        .lineTo(bottom + strip, -high)
        .lineTo(end, -high)
        .lineTo(end, high)
        .lineTo(top + strip, high)
        .lineTo(top, high)
        .lineTo(block, high)
        .spline([(second, low)], tangents=[back, back], includeCurrent=True)
        .lineTo(neck, low)
        .spline([(first, high)], tangents=[back, back], includeCurrent=True)
        .lineTo(0, high)
        .close()
    )
    solid = profile.extrude(params["width"], clean=False).val().Solids()[0]
    box = solid.BoundingBox()
    return solid.translate(cq.Vector(0, -(box.ymin + box.ymax) / 2, 0))


def drawing_features(params: dict, shape: cq.Shape) -> dict:
    high, strip = params["height"] / 2, params["strip_length"]
    wanted = {
        "fixed_root": (cq.Vector(0, 0, 0), cq.Vector(-1, 0, 0)),
        "couple_down": (cq.Vector(params["top_strip_x"] + strip / 2, 0, high), cq.Vector(0, 0, 1)),
        "couple_up": (cq.Vector(params["bottom_strip_x"] + strip / 2, 0, -high), cq.Vector(0, 0, -1)),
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
