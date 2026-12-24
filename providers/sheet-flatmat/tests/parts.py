# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""Folded sheet-metal test parts, written as STEP with OCP (which flatmat brings).

A part is a profile extruded by ``width``: flats joined by bends along the sheet's centre line. A bend turns the
centre line by a signed angle (positive is left) with an inner radius, so its two skins are concentric arcs of
radius ``r`` and ``r + t``; ``r = 0`` gives a sharp inner corner. Straight flats have the same length on both skins,
so the flat length is ``sum(flats) + sum(|angle| * (r + k * t))``, as in flatmat's own test parts.
"""

from __future__ import annotations

import math
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

from OCP.BRepAlgoAPI import BRepAlgoAPI_Cut, BRepAlgoAPI_Fuse
from OCP.BRepBuilderAPI import BRepBuilderAPI_MakeEdge, BRepBuilderAPI_MakeFace, BRepBuilderAPI_MakeWire
from OCP.BRepPrimAPI import (
    BRepPrimAPI_MakeBox,
    BRepPrimAPI_MakeCylinder,
    BRepPrimAPI_MakePrism,
    BRepPrimAPI_MakeSphere,
    BRepPrimAPI_MakeWedge,
)
from OCP.GC import GC_MakeArcOfCircle, GC_MakeSegment
from OCP.gp import gp_Ax2, gp_Dir, gp_Pnt, gp_Vec
from OCP.IFSelect import IFSelect_RetDone
from OCP.Interface import Interface_Static
from OCP.STEPControl import STEPControl_AsIs, STEPControl_Writer
from OCP.TopoDS import TopoDS_Shape

Point = tuple[float, float]
Piece = tuple[str, tuple[Point, ...]]


@dataclass(frozen=True)
class Part:
    t: float
    width: float
    flats: tuple[float, ...]
    bends: tuple[tuple[float, float], ...]
    """``(signed angle in degrees, inner radius)`` after each flat but the last."""

    def flat_length(self, k: float) -> float:
        return sum(self.flats) + sum(math.radians(abs(a)) * (r + k * self.t) for a, r in self.bends)

    def flat_length_by(self, k_of: Callable[[float], float]) -> float:
        """The flat length when each bend's K is ``k_of(r / t)``, as a K table or DIN 6935 gives it."""
        return sum(self.flats) + sum(
            math.radians(abs(a)) * (r + k_of(r / self.t) * self.t) for a, r in self.bends
        )


def zigzag(bends: int, flat: float) -> Part:
    """A strip of ``bends`` right-angle bends, up and down in turn: a part with many bends for the bend-order search."""
    signs = (90.0, -90.0)
    return Part(
        t=1.5, width=40.0, flats=(flat,) * (bends + 1), bends=tuple((signs[i % 2], 1.5) for i in range(bends))
    )


SLOW_SEARCH = zigzag(24, 20.0)
"""Its bend-order search runs to flatmat's limit of 2000 nodes, about 15 s, and finds no order."""
JOGGLE = Part(t=2.0, width=20.0, flats=(30.0, 3.0, 30.0), bends=((45.0, 2.0), (-45.0, 2.0)))
"""Two opposite bends 3 mm apart, which flatmat takes for a joggle: one stroke of an offset tool, not the press brake."""


def _normal(heading: float) -> Point:
    return (-math.sin(heading), math.cos(heading))


def _offset(point: Point, heading: float, distance: float) -> Point:
    n = _normal(heading)
    return (point[0] + n[0] * distance, point[1] + n[1] * distance)


def _bend_pieces(at: Point, heading: float, bend: tuple[float, float], t: float) -> tuple[list, list, Point]:
    """The left and right skin arcs of one bend that starts at ``at``, and where the centre line ends."""
    angle, r = bend
    theta = math.radians(angle)
    side = 1.0 if theta > 0 else -1.0
    centre_radius = r + t / 2
    n = _normal(heading)
    centre = (at[0] + side * centre_radius * n[0], at[1] + side * centre_radius * n[1])

    def on_arc(phi: float, radius: float) -> Point:
        turned = _normal(heading + phi)
        return (centre[0] - side * radius * turned[0], centre[1] - side * radius * turned[1])

    pieces: list[list[Piece]] = [[], []]
    for index, radius in enumerate((centre_radius - side * t / 2, centre_radius + side * t / 2)):
        if radius > 1e-12:  # a sharp inner corner: the neighbouring lines meet at the centre
            pieces[index].append(
                ("arc", (on_arc(0, radius), on_arc(theta / 2, radius), on_arc(theta, radius)))
            )
    return pieces[0], pieces[1], on_arc(theta, centre_radius)


def _profile(part: Part) -> tuple[list[Piece], list[Piece]]:
    """The left and right skins of the profile, from the start of the centre line to its end."""
    left: list[Piece] = []
    right: list[Piece] = []
    at, heading = (0.0, 0.0), 0.0
    for index, length in enumerate(part.flats):
        end = (at[0] + length * math.cos(heading), at[1] + length * math.sin(heading))
        if length > 0:
            left.append(("line", (_offset(at, heading, part.t / 2), _offset(end, heading, part.t / 2))))
            right.append(("line", (_offset(at, heading, -part.t / 2), _offset(end, heading, -part.t / 2))))
        at = end
        if index < len(part.bends):
            arcs_left, arcs_right, at = _bend_pieces(at, heading, part.bends[index], part.t)
            left += arcs_left
            right += arcs_right
            heading += math.radians(part.bends[index][0])
    return left, right


def _edge(kind: str, points: tuple[Point, ...]):
    p = [gp_Pnt(x, y, 0.0) for x, y in points]
    curve = GC_MakeSegment(p[0], p[1]) if kind == "line" else GC_MakeArcOfCircle(p[0], p[1], p[2])
    return BRepBuilderAPI_MakeEdge(curve.Value()).Edge()


def folded(part: Part) -> TopoDS_Shape:
    """The part's solid: its profile, closed at both ends, extruded by its width along z."""
    left, right = _profile(part)
    wire = BRepBuilderAPI_MakeWire()
    for kind, points in left:
        wire.Add(_edge(kind, points))
    wire.Add(_edge("line", (left[-1][1][-1], right[-1][1][-1])))
    for kind, points in reversed(right):
        wire.Add(_edge(kind, tuple(reversed(points))))
    wire.Add(_edge("line", (right[0][1][0], left[0][1][0])))
    face = BRepBuilderAPI_MakeFace(wire.Wire()).Face()
    return BRepPrimAPI_MakePrism(face, gp_Vec(0, 0, part.width)).Shape()


def drilled(part: Part, x: float, z: float, radius: float) -> TopoDS_Shape:
    """The folded part with a round hole through its first flat, centred ``x`` along it and ``z`` across it."""
    axis = gp_Ax2(gp_Pnt(x, -part.t, z), gp_Dir(0.0, 1.0, 0.0))
    hole = BRepPrimAPI_MakeCylinder(axis, radius, 3 * part.t).Shape()
    return BRepAlgoAPI_Cut(folded(part), hole).Shape()


def box(x: float, y: float, z: float) -> TopoDS_Shape:
    return BRepPrimAPI_MakeBox(x, y, z).Shape()


def wedge(length: float, thick_end: float, width: float, thin_end: float) -> TopoDS_Shape:
    """A plate whose thickness goes from ``thick_end`` to ``thin_end`` along x."""
    return BRepPrimAPI_MakeWedge(length, thick_end, width, thin_end).Shape()


def stepped_plate(length: float, width: float, thin: float, thick: float) -> TopoDS_Shape:
    """Two plates side by side along x, one ``thin`` and one ``thick``: a part of two thicknesses."""
    second = BRepPrimAPI_MakeBox(gp_Pnt(length, 0.0, 0.0), length, width, thick).Shape()
    return BRepAlgoAPI_Fuse(box(length, width, thin), second).Shape()


def sphere(radius: float) -> TopoDS_Shape:
    return BRepPrimAPI_MakeSphere(radius).Shape()


def write_step(shape: TopoDS_Shape, path: Path, unit: str = "MM") -> Path:
    """Write ``shape`` as a STEP file in ``unit``, such as ``MM`` or ``INCH``; the model's lengths are in mm."""
    writer = STEPControl_Writer()
    Interface_Static.SetCVal_s("write.step.unit", unit)
    try:
        writer.Transfer(shape, STEPControl_AsIs)
        if writer.Write(str(path)) != IFSelect_RetDone:
            raise RuntimeError(f"the STEP write of {path.name} failed")
    finally:
        Interface_Static.SetCVal_s("write.step.unit", "MM")
    return path
