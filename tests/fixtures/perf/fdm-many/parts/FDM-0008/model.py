# SPDX-FileCopyrightText: 2027 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""FDM-0008 of ``perf/fdm-many``: a mounting plate of ``length`` by ``width`` by ``thickness`` mm, centred on the origin
and standing on z 0, with a grid of ``columns`` by ``rows`` through holes of ``hole_d`` and its vertical edges
rounded by ``corner_r``. Synthetic, for the performance corpus (bead bhn-zgpoc)."""

import cadquery as cq

KERNEL = "cadquery"


def build(params: dict) -> cq.Shape:
    length, width, thickness = params["length"], params["width"], params["thickness"]
    pitch_x = length / (params["columns"] + 1)
    pitch_y = width / (params["rows"] + 1)
    plate = cq.Workplane("XY").box(length, width, thickness, centered=(True, True, False))
    plate = plate.edges("|Z").fillet(params["corner_r"])
    holes = (
        plate.faces(">Z")
        .workplane()
        .rarray(pitch_x, pitch_y, params["columns"], params["rows"])
        .hole(params["hole_d"])
    )
    return holes.val()
