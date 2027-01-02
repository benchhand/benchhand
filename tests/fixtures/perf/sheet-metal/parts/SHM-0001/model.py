# SPDX-FileCopyrightText: 2027 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""SHM-0001 of ``perf/sheet-metal``: a strip of ``thickness`` bent from flats of the lengths ``flats`` lists, with a 90
degree bend of ``inner_radius`` between each two, turning left for 1 and right for -1 in ``turns``. The section is in
x and y, from the origin along x, and is extruded ``width`` along z. Synthetic, for the performance corpus (bead
bhn-zgpoc)."""

import math

import cadquery as cq

KERNEL = "cadquery"


def _normal(heading: float) -> tuple[float, float]:
    return (-math.sin(heading), math.cos(heading))


def _offset(point: tuple[float, float], normal: tuple[float, float], distance: float) -> tuple[float, float]:
    return (point[0] + normal[0] * distance, point[1] + normal[1] * distance)


def _skins(params: dict) -> tuple[list, list]:
    """The left and right skins as ``("line", end)`` and ``("arc", middle, end)`` pieces, the centre line from the
    origin along x."""
    t, r, flats, turns = params["thickness"], params["inner_radius"], params["flats"], params["turns"]
    left: list = []
    right: list = []
    at, heading = (0.0, 0.0), 0.0
    centre_radius = r + t / 2
    for index, flat in enumerate(flats):
        end = (at[0] + flat * math.cos(heading), at[1] + flat * math.sin(heading))
        left.append(("line", _offset(end, _normal(heading), t / 2)))
        right.append(("line", _offset(end, _normal(heading), -t / 2)))
        if index == len(flats) - 1:
            break
        side = turns[index]
        centre = _offset(end, _normal(heading), side * centre_radius)
        for skin, radius in ((left, centre_radius - side * t / 2), (right, centre_radius + side * t / 2)):
            middle, last = (
                _offset(centre, _normal(heading + side * phi), -side * radius)
                for phi in (math.pi / 4, math.pi / 2)
            )
            skin.append(("arc", middle, last))
        heading += side * math.pi / 2
        at = _offset(centre, _normal(heading), -side * centre_radius)
    return left, right


def build(params: dict) -> cq.Shape:
    t = params["thickness"]
    left, right = _skins(params)
    sketch = cq.Workplane("XY").moveTo(0.0, t / 2)
    for piece in left:
        sketch = sketch.lineTo(*piece[1]) if piece[0] == "line" else sketch.threePointArc(piece[1], piece[2])
    sketch = sketch.lineTo(*right[-1][1])
    starts = [(0.0, -t / 2)] + [piece[-1] for piece in right[:-1]]
    for piece, start in zip(reversed(right), reversed(starts), strict=True):
        sketch = sketch.lineTo(*start) if piece[0] == "line" else sketch.threePointArc(piece[1], start)
    return sketch.close().extrude(params["width"]).val()
