# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""BOX-0001: a box folded from one 1.5 mm strip, the sheet fixture whose bends no order clears (design-v8.7 §14 M3.25).

The strip is four flats of ``flat`` mm joined by three 90 degree bends of ``inner_radius``, every one turning the same
way, so the flats close round a square of the box's four sides with a seam where the last flat meets the first. The
punch can't reach the last flange in any order: each bend's flange meets it whichever bends were made before. The
section is in x and y and is extruded ``width`` along z. A bend draws its inner and outer skins as arcs about one
centre, as the sheet-bracket's do.
"""

import math

import cadquery as cq

KERNEL = "cadquery"


def _normal(heading: float) -> tuple[float, float]:
    return (-math.sin(heading), math.cos(heading))


def _skins(t: float, r: float, flat: float) -> tuple[list, list]:
    """The left and right skins of the strip as ``("line", end)`` and ``("arc", middle, end)`` pieces from the origin
    along x, with the bends turning left."""
    left: list = []
    right: list = []
    at, heading = (0.0, 0.0), 0.0
    for index in range(4):
        end = (at[0] + flat * math.cos(heading), at[1] + flat * math.sin(heading))
        n = _normal(heading)
        left.append(("line", (end[0] + n[0] * t / 2, end[1] + n[1] * t / 2)))
        right.append(("line", (end[0] - n[0] * t / 2, end[1] - n[1] * t / 2)))
        at = end
        if index == 3:
            break
        centre_radius = r + t / 2
        centre = (at[0] + centre_radius * n[0], at[1] + centre_radius * n[1])
        for skin, radius in ((left, centre_radius - t / 2), (right, centre_radius + t / 2)):
            points = []
            for phi in (math.pi / 4, math.pi / 2):
                turned = _normal(heading + phi)
                points.append((centre[0] - radius * turned[0], centre[1] - radius * turned[1]))
            skin.append(("arc", points[0], points[1]))
        heading += math.pi / 2
        turned = _normal(heading)
        at = (centre[0] - centre_radius * turned[0], centre[1] - centre_radius * turned[1])
    return left, right


def build(params: dict) -> cq.Shape:
    t, r, flat, width = params["thickness"], params["inner_radius"], params["flat"], params["width"]
    left, right = _skins(t, r, flat)
    sketch = cq.Workplane("XY").moveTo(0.0, t / 2)
    for piece in left:
        sketch = sketch.lineTo(*piece[1]) if piece[0] == "line" else sketch.threePointArc(piece[1], piece[2])
    sketch = sketch.lineTo(*right[-1][1])
    # The right skin back to the start: each piece reversed, its arcs through the same middle.
    ends = [(0.0, -t / 2)] + [piece[-1] for piece in right[:-1]]
    for piece, start in zip(reversed(right), reversed(ends), strict=True):
        if piece[0] == "line":
            sketch = sketch.lineTo(*start)
        else:
            sketch = sketch.threePointArc(piece[1], start)
    return sketch.close().extrude(width).val()
