# SPDX-FileCopyrightText: 2027 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""REL-0002 of ``perf/release``: a cover plate of ``side`` square and ``thickness`` on z 0, centred on the origin,
with a centre hole of ``hole_d`` and chamfered top edges. Synthetic, for the performance corpus (bead bhn-zgpoc)."""

import cadquery as cq

KERNEL = "cadquery"


def build(params: dict) -> cq.Shape:
    side, thickness = params["side"], params["thickness"]
    plate = cq.Workplane("XY").box(side, side, thickness, centered=(True, True, False))
    plate = plate.faces(">Z").edges().chamfer(params["chamfer"])
    return plate.faces(">Z").workplane().hole(params["hole_d"]).val()
