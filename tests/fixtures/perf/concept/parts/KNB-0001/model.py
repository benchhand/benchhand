# SPDX-FileCopyrightText: 2027 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""KNB-0001 of ``perf/concept``: a knob of ``radius`` and ``height`` on z 0 with ``grips`` flutes round its rim and
a D bore of ``bore_r``, the chosen concept's part. Synthetic, for the performance corpus (bead bhn-zgpoc)."""

import build123d as bd

KERNEL = "build123d"


def build(params: dict) -> bd.Part:
    low = (bd.Align.CENTER, bd.Align.CENTER, bd.Align.MIN)
    radius, height = params["radius"], params["height"]
    knob = bd.Cylinder(radius, height, align=low)
    for index in range(params["grips"]):
        angle = 360 / params["grips"] * index
        knob -= bd.Rot(0, 0, angle) * bd.Pos(radius, 0, 0) * bd.Cylinder(params["flute_r"], height, align=low)
    bore = bd.Cylinder(params["bore_r"], height, align=low) - bd.Pos(params["bore_r"] * 1.6, 0, 0) * bd.Box(
        params["bore_r"] * 2, params["bore_r"] * 2, height, align=low
    )
    return (knob - bore).solids()[0]
