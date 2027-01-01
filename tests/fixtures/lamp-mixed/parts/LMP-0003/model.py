# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""LMP-0003 Upper link: a 2 mm DC01 channel of the mixed lamp, sheet-bracket's BRK-0001 model unchanged (the parameters
in part.toml make it a long, narrow channel). The assembly turns it 90 degrees about z and places it on the arm.

BRK-0001's docstring follows.

A U profile in x and z, extruded along y: a base of ``base_width`` between two flanges ``flange_height`` tall, each
joined to the base by a 90 degree bend of ``inner_radius`` inside and ``inner_radius + thickness`` outside. The
section draws each bend as two arcs about one centre, so no fillet has to tell an inner corner from an outer one. A
⌀``hole_diameter`` hole goes through the base. At each end of each bend a relief ``relief_width`` wide cuts the
flange and the bend back from the base's end and runs ``relief_width`` into the base past the bend's tangent line.
``hole_x`` is the hole's centre along the base, and ``relief_into_base = false`` keeps the base whole, cutting only
the flange and the bend back: the variants that the sheet checks of M3.25 fail.
The kernel suite builds it (``providers/kernel/tests/kernel/test_sheet_bracket.py``); the sheet checks that measure
it are M3.24 and M3.25.
"""

import math

import cadquery as cq

KERNEL = "cadquery"


def _section(t: float, r: float, width: float, rise: float) -> cq.Workplane:
    """The U section in the XZ plane: the outer face from the left flange's top round to the right one's, then the
    inner face back. Each bend is an outer arc of ``r + t`` and an inner arc of ``r`` about one centre. A flange
    that rises only to the bend's outer radius has no straight part, and its edge is drawn once."""
    big = r + t
    out, inn = big / math.sqrt(2), r / math.sqrt(2)
    sketch = cq.Workplane("XZ").moveTo(0, rise)
    at = (0.0, rise)

    def line(x: float, z: float) -> None:
        nonlocal sketch, at
        if (x, z) != at:
            sketch = sketch.lineTo(x, z)
            at = (x, z)

    def arc(middle: tuple[float, float], end: tuple[float, float]) -> None:
        nonlocal sketch, at
        sketch = sketch.threePointArc(middle, end)
        at = end

    line(0, big)
    arc((big - out, big - out), (big, 0))
    line(width - big, 0)
    arc((width - big + out, big - out), (width, big))
    line(width, rise)
    line(width - t, rise)
    line(width - t, big)
    arc((width - big + inn, big - inn), (width - big, t))
    line(big, t)
    arc((big - inn, big - inn), (t, big))
    line(t, rise)
    return sketch.close()


def build(params: dict) -> cq.Shape:
    t, r = params["thickness"], params["inner_radius"]
    width, depth, rise = params["base_width"], params["depth"], params["flange_height"]
    relief = params["relief_width"]
    bracket = _section(t, r, width, rise).extrude(-depth)
    # A relief runs into the base past the bend; `relief_into_base = false` cuts the flange and the bend back only.
    zone = r + t + (relief if params["relief_into_base"] else 0.0)
    for y in (-1, depth - relief):
        for x in (-1, width - zone):
            cut = cq.Workplane("XY").box(zone + 1, relief + 1, rise + 2, centered=False).translate((x, y, -1))
            bracket = bracket.cut(cut)
    hole = cq.Workplane("XY").circle(params["hole_diameter"] / 2).extrude(t + 2).translate((params["hole_x"], depth / 2, -1))
    return bracket.cut(hole).val()
