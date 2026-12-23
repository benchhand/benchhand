# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""BRK-0001: a 2 mm DC01 bracket, the sheet fixture of M3.23 (design-v8.7 §14).

A U profile in x and z, extruded along y: a base of ``base_width`` between two flanges ``flange_height`` tall, each
joined to the base by a 90 degree bend of ``inner_radius`` inside and ``inner_radius + thickness`` outside. The
section draws each bend as two arcs about one centre, so no fillet has to tell an inner corner from an outer one. A
⌀``hole_diameter`` hole goes through the base. At each end of each bend a relief ``relief_width`` wide cuts the
flange and the bend back from the base's end and runs ``relief_width`` into the base past the bend's tangent line.
The kernel suite builds it (``providers/kernel/tests/kernel/test_sheet_bracket.py``); the sheet checks that measure
it are M3.24 and M3.25.
"""

import math

import cadquery as cq

KERNEL = "cadquery"
PARAMS = {
    "thickness": 2.0,
    "inner_radius": 2.0,
    "base_width": 40.0,
    "depth": 30.0,
    "flange_height": 20.0,
    "hole_diameter": 6.0,
    "relief_width": 1.5,
}
"""The defaults, which part.toml's [parameters] restates."""


def _section(t: float, r: float, width: float, rise: float) -> cq.Workplane:
    """The U section in the XZ plane: the outer face from the left flange's top round to the right one's, then the
    inner face back. Each bend is an outer arc of ``r + t`` and an inner arc of ``r`` about one centre."""
    big = r + t
    out, inn = big / math.sqrt(2), r / math.sqrt(2)
    return (
        cq.Workplane("XZ")
        .moveTo(0, rise)
        .lineTo(0, big)
        .threePointArc((big - out, big - out), (big, 0))
        .lineTo(width - big, 0)
        .threePointArc((width - big + out, big - out), (width, big))
        .lineTo(width, rise)
        .lineTo(width - t, rise)
        .lineTo(width - t, big)
        .threePointArc((width - big + inn, big - inn), (width - big, t))
        .lineTo(big, t)
        .threePointArc((big - inn, big - inn), (t, big))
        .lineTo(t, rise)
        .close()
    )


def build(params: dict) -> cq.Shape:
    t, r = params["thickness"], params["inner_radius"]
    width, depth, rise = params["base_width"], params["depth"], params["flange_height"]
    relief = params["relief_width"]
    bracket = _section(t, r, width, rise).extrude(-depth)
    zone = r + t + relief
    for y in (-1, depth - relief):
        for x in (-1, width - zone):
            cut = cq.Workplane("XY").box(zone + 1, relief + 1, rise + 2, centered=False).translate((x, y, -1))
            bracket = bracket.cut(cut)
    hole = cq.Workplane("XY").circle(params["hole_diameter"] / 2).extrude(t + 2).translate((width / 2, depth / 2, -1))
    return bracket.cut(hole).val()
