# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""BRK-0001: a 2 mm DC01 bracket, the sheet fixture of M3.23 (design-v8.7 §14).

A U profile in x and z, extruded along y: a base of ``base_width`` between two flanges ``flange_height`` tall, each
joined to the base by a 90 degree bend of ``inner_radius`` (so ``inner_radius + thickness`` outside). A ⌀6 hole goes
through the base, and a relief of ``relief_width`` cuts the flange off the base at each end of each bend, deeper than
the bend zone. Nothing builds it before M3.24 and M3.25, so it is unrun here: the kernel's cadquery is outside the
workspace.
"""

import cadquery as cq

KERNEL = "cadquery"


def build(params: dict) -> cq.Shape:
    t, r = params["thickness"], params["inner_radius"]
    width, depth, rise = params["base_width"], params["depth"], params["flange_height"]
    relief = params["relief_width"]
    outer = (
        cq.Workplane("XZ")
        .polyline(
            [(0, 0), (width, 0), (width, rise), (width - t, rise), (width - t, t), (t, t), (t, rise), (0, rise)]
        )
        .close()
        .extrude(-depth)
    )
    bent = outer.edges("|Y").edges(cq.selectors.BoxSelector((-1, -1, -1), (width + 1, depth + 1, t + 1))).fillet(r + t)
    inner = bent.edges("|Y").edges(cq.selectors.BoxSelector((t - 1, -1, t - 1), (width - t + 1, depth + 1, t + 1)))
    bracket = inner.fillet(r)
    zone = r + t + relief
    for y in (0, depth - relief):
        for x in (0, width - zone):
            bracket = bracket.cut(cq.Workplane("XY").box(zone, relief, rise, centered=False).translate((x, y, t)))
    hole = cq.Workplane("XY").circle(params["hole_diameter"] / 2).extrude(t).translate((width / 2, depth / 2, 0))
    return bracket.cut(hole).val()

