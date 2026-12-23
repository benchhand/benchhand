# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""Cylindrical bores of a part, measured on its read-back STEP solid so every kernel lists the same holes.

A bore is made of concave cylindrical faces of one solid on one axis line and one radius. Along the
axis it is cut into slices at every face boundary, and a slice belongs to the bore only when the
faces spanning it close the full circle. Two half-turn faces side by side (a seam the kernel split)
close it; faces that only follow each other along the axis (a half-round channel cut in two
pieces) do not. A run of faces that covers less than the full circle (a slot end, a concave
fillet, a channel open on one side) is not a hole, nor is a convex cylinder (a boss or a pin).

An end of a run is open when every face across its rim reaches outside the bore radius: a boundary
face, a lead-in chamfer or round of any angle, a slot, or a larger coaxial step. It is closed when
every face across its rim stays within the radius: a flat floor, a drill point, a ball end, a corner
radius, or the shoulder where a counterbore steps down to a smaller bore. The rim is only the edges
in the end's plane, the ones measured exactly below. Edges elsewhere on the wall, such as a side
slot's or a cross bore's opening, decide nothing.
Neighbouring runs on one axis are one bore only when both facing ends are open, as in a clevis pin
bore across its slot. Two blind holes drilled from opposite faces stay two bores. A bore open at
both ends is through. Each coaxial step of a counterbore or stepped bore is its own bore, the
larger one blind down to the shoulder where the smaller one starts.

A bore's entry and depth are reported only where they are measured exactly. At every end of every run, the rim is
arcs of circles in one plane perpendicular to the axis that close the full circle, within OCCT's linear tolerance
(1e-7 mm). The faces across those arcs must also agree on whether the end opens. A bore drilled at an angle to the
face it enters, one that ends in a cross bore or passes through a larger one, one whose rim is partly on a step however small, or
one whose rim faces disagree is refused. ``holes`` raises a :class:`HoleError` that names the bore, never reporting
the bounds of its wall instead. The error refuses the whole call, so it lists no other hole of the shape either.

``holes`` lists the bores of a shape and ``bore_walls`` the faces it measured. Both take a raw OCCT shape and run on the
OCP of the environment, 7.9 under CadQuery and 8.0 under build123d, with the same result (spec 016, FR-043). The
generators that emit hole fragments for a ``model.py`` belong to list item 33, part sourcing.
"""

# OCP comes from the kernel environment the code runs in; the workspace one holds none.
# pyright: reportMissingImports=false

from __future__ import annotations

import math
from dataclasses import dataclass
from typing import Any

__all__ = ["HoleError", "bore_walls", "holes"]

from . import _occ as occ

RADIUS_TOL_MM = 1e-4  # same-radius faces; how far a face across a rim must reach outside to open it
AXIS_TOL_MM = 1e-4  # coaxial: distance between the two axis lines
LINEAR_TOL_MM = (
    1e-7  # OCCT's linear tolerance (Precision::Confusion): axial cuts and rim planes closer than this merge
)
PARALLEL_TOL = 1e-7  # coaxial: |sin| of the angle between the two axis directions
FULL_TURN = 2.0 * math.pi - 1e-6
EDGE_SAMPLES = 8  # points per edge, both ends included

Vec = tuple[float, float, float]


class HoleError(ValueError):
    """A bore whose entry or depth the helper can't measure exactly: the rim of an end is no full circle in a plane
    perpendicular to its axis, or its faces disagree on whether the end opens."""


def _sub(a: Vec, b: Vec) -> Vec:
    return (a[0] - b[0], a[1] - b[1], a[2] - b[2])


def _dot(a: Vec, b: Vec) -> float:
    return a[0] * b[0] + a[1] * b[1] + a[2] * b[2]


def _cross(a: Vec, b: Vec) -> Vec:
    return (a[1] * b[2] - a[2] * b[1], a[2] * b[0] - a[0] * b[2], a[0] * b[1] - a[1] * b[0])


def _along(origin: Vec, direction: Vec, t: float) -> Vec:
    return (origin[0] + t * direction[0], origin[1] + t * direction[1], origin[2] + t * direction[2])


def _xyz(point: Any) -> Vec:
    return (point.X(), point.Y(), point.Z())


@dataclass(frozen=True, eq=False)
class _Wall:
    """One concave cylindrical face: its axis line, radius, angular span, and axial parameter range."""

    face: Any
    origin: Vec
    direction: Vec
    radius: float
    u_span: float
    v_range: tuple[float, float]


def _wall(face: Any) -> _Wall | None:
    """The face as a bore wall; None unless it is a concave cylinder."""
    from OCP.BRepAdaptor import BRepAdaptor_Surface
    from OCP.BRepTools import BRepTools
    from OCP.GeomAbs import GeomAbs_Cylinder
    from OCP.gp import gp_Pnt, gp_Vec
    from OCP.TopAbs import TopAbs_REVERSED

    surface = BRepAdaptor_Surface(face, True)
    if surface.GetType() != GeomAbs_Cylinder:
        return None
    cylinder = surface.Cylinder()
    axis = cylinder.Axis()
    origin, direction = _xyz(axis.Location()), _xyz(axis.Direction())
    u0, u1, v0, v1 = BRepTools.UVBounds_s(face)
    u_mid, v_mid = (u0 + u1) / 2.0, (v0 + v1) / 2.0
    point, du, dv = gp_Pnt(), gp_Vec(), gp_Vec()
    surface.D1(u_mid, v_mid, point, du, dv)
    normal = _xyz(du.Crossed(dv))
    if face.Orientation() == TopAbs_REVERSED:
        normal = (-normal[0], -normal[1], -normal[2])
    p = _xyz(point)
    outward = _sub(p, _along(origin, direction, _axial(p, origin, direction)))
    if _dot(normal, outward) >= 0.0:  # material inside the cylinder: a boss or pin
        return None
    return _Wall(face, origin, direction, cylinder.Radius(), u1 - u0, (v0, v1))


def _coaxial(a: _Wall, b: _Wall) -> bool:
    if abs(a.radius - b.radius) > RADIUS_TOL_MM:
        return False
    if math.sqrt(sum(c * c for c in _cross(a.direction, b.direction))) > PARALLEL_TOL:
        return False
    offset = _sub(b.origin, a.origin)
    return math.sqrt(sum(c * c for c in _cross(offset, a.direction))) <= AXIS_TOL_MM


def _axial(point: Vec, origin: Vec, direction: Vec) -> float:
    return _dot(_sub(point, origin), direction)


def _radial(point: Vec, wall: _Wall) -> float:
    return math.sqrt(sum(c * c for c in _cross(_sub(point, wall.origin), wall.direction)))


def _groups(solid: Any) -> list[list[_Wall]]:
    """The solid's concave cylindrical faces, grouped by axis line and radius."""
    groups: list[list[_Wall]] = []
    for face in occ.subshapes(solid, "FACE"):
        wall = _wall(occ.downcast(face, "FACE"))
        if wall is None:
            continue
        group = next((g for g in groups if _coaxial(g[0], wall)), None)
        if group is None:
            groups.append([wall])
        else:
            group.append(wall)
    return groups


@dataclass(frozen=True, eq=False)
class _Span:
    """A wall's axial extent as parameters along the bore's reference axis."""

    low: float
    high: float
    wall: _Wall


def _span(wall: _Wall, origin: Vec, direction: Vec) -> _Span:
    t0, t1 = sorted(_axial(_along(wall.origin, wall.direction, v), origin, direction) for v in wall.v_range)
    return _Span(t0, t1, wall)


@dataclass(eq=False)
class _Run:
    """An axial stretch on which the walls close the full circle, and the walls that overlap it."""

    low: float
    high: float
    spans: list[_Span]


def _cuts(spans: list[_Span]) -> list[float]:
    """The ends of the spans in axial order, those within the linear tolerance of the one before left out."""
    cuts: list[float] = []
    for t in sorted(t for s in spans for t in (s.low, s.high)):
        if not cuts or t - cuts[-1] > LINEAR_TOL_MM:
            cuts.append(t)
    return cuts


def _runs(spans: list[_Span]) -> list[_Run]:
    """Maximal stretches of consecutive full-circle slices, in axial order."""
    cuts = _cuts(spans)
    runs: list[_Run] = []
    for low, high in zip(cuts, cuts[1:], strict=False):
        inside = [s for s in spans if s.low <= low + LINEAR_TOL_MM and s.high >= high - LINEAR_TOL_MM]
        if sum(s.wall.u_span for s in inside) < FULL_TURN:
            continue
        _join(runs, low, high, inside)
    return runs


def _join(runs: list[_Run], low: float, high: float, inside: list[_Span]) -> None:
    """Add the full-circle slice ``low`` to ``high`` to ``runs``: it extends the last run when that ends where the
    slice starts, else it starts a run."""
    if runs and runs[-1].high == low:
        runs[-1].high = high
        runs[-1].spans.extend(s for s in inside if s not in runs[-1].spans)
    else:
        runs.append(_Run(low, high, inside))


def _samples(edge: Any) -> list[Vec]:
    """EDGE_SAMPLES + 1 points along the edge, both ends included."""
    from OCP.BRepAdaptor import BRepAdaptor_Curve

    curve = BRepAdaptor_Curve(edge)
    first, last = curve.FirstParameter(), curve.LastParameter()
    return [_xyz(curve.Value(first + (last - first) * i / EDGE_SAMPLES)) for i in range(EDGE_SAMPLES + 1)]


def _edges(shape: Any) -> list[Any]:
    """The non-degenerate edges of a face or wire."""
    from OCP.BRep import BRep_Tool

    edges = (occ.downcast(item, "EDGE") for item in occ.subshapes(shape, "EDGE"))
    return [edge for edge in edges if not BRep_Tool.Degenerated_s(edge)]


def _is_axial_line(edge: Any, direction: Vec) -> bool:
    from OCP.BRepAdaptor import BRepAdaptor_Curve
    from OCP.GeomAbs import GeomAbs_Line

    curve = BRepAdaptor_Curve(edge)
    if curve.GetType() != GeomAbs_Line:
        return False
    return math.sqrt(sum(c * c for c in _cross(_xyz(curve.Line().Direction()), direction))) <= PARALLEL_TOL


@dataclass(frozen=True, eq=False)
class _RimEdge:
    """An edge on the rim of one end of a run, the wall it bounds, and its sample points."""

    edge: Any
    wall: _Wall
    points: list[Vec]


def _rim(run: _Run, low_end: bool, ref: _Wall) -> list[_RimEdge]:
    """The rim of one end of a run: the outer-wire edges of the walls that end there, on that side of each wall's
    middle, without axial lines (seams, splits)."""
    from OCP.BRepTools import BRepTools

    end = run.low if low_end else run.high
    rim: list[_RimEdge] = []
    for span in run.spans:
        if abs((span.low if low_end else span.high) - end) > LINEAR_TOL_MM:
            continue
        middle = (span.low + span.high) / 2.0
        for edge in _edges(BRepTools.OuterWire_s(span.wall.face)):
            if _is_axial_line(edge, ref.direction):
                continue
            points = _samples(edge)
            if (sum(_axial(p, ref.origin, ref.direction) for p in points) / len(points) < middle) != low_end:
                continue
            rim.append(_RimEdge(edge, span.wall, points))
    return rim


def _plane_rim(rim: list[_RimEdge], end: float, ref: _Wall) -> list[_RimEdge] | None:
    """The rim edges in the plane perpendicular to the axis at ``end``, when the helper measures that rim exactly: the
    edges that reach the plane are arcs of circles in it, within the kernel's linear tolerance, and they close the full
    circle. None for an angled, curved, partial or empty rim. An edge that never reaches the plane, such as the
    opening of a cross bore or a slot in the wall, is no part of the rim."""
    from OCP.BRepAdaptor import BRepAdaptor_Curve
    from OCP.GeomAbs import GeomAbs_Circle

    plane: list[_RimEdge] = []
    turn = 0.0
    for item in rim:
        offsets = [abs(_axial(p, ref.origin, ref.direction) - end) for p in item.points]
        if min(offsets) > LINEAR_TOL_MM or any(item.edge.IsSame(other.edge) for other in plane):
            continue
        curve = BRepAdaptor_Curve(item.edge)
        if curve.GetType() != GeomAbs_Circle or max(offsets) > LINEAR_TOL_MM:
            return None
        plane.append(item)
        turn += curve.LastParameter() - curve.FirstParameter()
    return plane if turn >= FULL_TURN else None


def _opens(plane: list[_RimEdge], group: list[_Wall], adjacency: occ.Adjacency) -> bool | None:
    """Whether an end with the exact rim ``plane`` is open: every face across the rim, other than a wall of the bore,
    reaches outside the bore radius (a boundary face, a lead-in, a slot, a step), or closed: none does (a floor, a
    drill point, a shoulder). None when the rim's faces disagree or there is none across it."""
    ref = group[0]
    across = [
        face
        for item in plane
        for face in adjacency.across(item.edge, item.wall.face)
        if not any(face.IsSame(w.face) for w in group)
    ]
    reach = ref.radius + RADIUS_TOL_MM
    outside = [
        any(_radial(p, ref) > reach for edge in _edges(face) for p in _samples(edge)) for face in across
    ]
    if not outside or any(outside) != all(outside):
        return None
    return outside[0]


def _end(run: _Run, low_end: bool, group: list[_Wall], adjacency: occ.Adjacency) -> bool:
    """Whether one end of a run is open, decided only from its exact rim. Raises :class:`HoleError` for an end whose
    rim isn't exact or whose openness that rim leaves undecided."""
    ref = group[0]
    plane = _plane_rim(_rim(run, low_end, ref), run.low if low_end else run.high, ref)
    if plane is None:
        raise _refuse(ref, run, low_end, _INEXACT)
    opens = _opens(plane, group, adjacency)
    if opens is None:
        raise _refuse(ref, run, low_end, _UNDECIDED)
    return opens


_INEXACT = (
    "is no full circle in a plane perpendicular to its axis (an angled, curved or partial rim), so its entry and "
    "depth can't be measured exactly"
)
_UNDECIDED = "has faces across it that disagree on whether it opens, so whether the bore ends there can't be measured exactly"


def _refuse(ref: _Wall, run: _Run, low_end: bool, why: str) -> HoleError:
    def where(point: Vec) -> str:
        return ", ".join(f"{round(c, 3) + 0.0:g}" for c in point)

    middle = _along(ref.origin, ref.direction, (run.low + run.high) / 2.0)
    d = ref.direction
    toward = (-d[0], -d[1], -d[2]) if low_end else d
    return HoleError(
        f"the {round(2.0 * ref.radius, 3):g} mm bore along ({where(ref.direction)}) through ({where(middle)}): "
        f"the rim of its end toward ({where(toward)}) {why}"
    )


def _canonical(direction: Vec) -> Vec:
    """`direction` or its reverse, whichever points down: first non-zero of z, y, x negative."""
    for c in (direction[2], direction[1], direction[0]):
        if abs(c) > PARALLEL_TOL:
            return direction if c < 0 else (-direction[0], -direction[1], -direction[2])
    return direction


def _bores(group: list[_Wall], adjacency: occ.Adjacency) -> list[dict[str, Any]]:
    """The holes one group of coaxial walls makes: one per chain of runs joined across open ends.

    Raises :class:`HoleError` when an end of a run has a rim that isn't measured exactly or doesn't settle whether it
    opens."""
    ref = group[0]
    forward = ref.direction
    back = (-forward[0], -forward[1], -forward[2])
    runs = _runs([_span(w, ref.origin, forward) for w in group])
    ends = [(_end(run, True, group, adjacency), _end(run, False, group, adjacency)) for run in runs]
    chains: list[list[int]] = []
    for i in range(len(runs)):
        if chains and ends[i - 1][1] and ends[i][0]:
            chains[-1].append(i)
        else:
            chains.append([i])
    found = []
    for chain in chains:
        low, high = runs[chain[0]].low, runs[chain[-1]].high
        low_open, high_open = ends[chain[0]][0], ends[chain[-1]][1]
        # Enter at the one open end; a through (or closed) bore enters from the end its canonical axis leaves.
        enters_low = low_open if low_open != high_open else _canonical(forward) == forward
        axis, entry = (forward, low) if enters_low else (back, high)
        found.append(
            {
                "diameter_mm": round(2.0 * ref.radius, 3),
                "axis": [round(c, 9) + 0.0 for c in axis],
                "position": [round(c, 6) + 0.0 for c in _along(ref.origin, forward, entry)],
                "depth_mm": round(high - low, 6),
                "through": low_open and high_open,
            }
        )
    return found


def _shape(value: Any) -> Any:
    """The OCCT shape behind ``value``: a raw shape, or a CadQuery or build123d one that wraps it."""
    shape = occ.topods_shape(value)
    if shape is None:
        raise TypeError(
            f"holes need a TopoDS_Shape or a CadQuery/build123d shape, got {type(value).__name__}"
        )
    return shape


def holes(shape: Any) -> list[dict[str, Any]]:
    """Every bore of every solid in `shape`, sorted by (diameter_mm, position) and numbered H1, H2, ...

    ``shape`` is a raw OCCT shape or a CadQuery or build123d one. Each hole has its ``id``, ``diameter_mm``, ``axis``
    (the direction it is entered along), ``position`` (where the axis enters), ``depth_mm`` and ``through``.

    Raises :class:`HoleError` for a bore with a run end whose rim is no full circle perpendicular to its axis, or
    whose rim faces disagree on whether it opens: the whole call, with no hole listed."""
    found = []
    for solid in occ.subshapes(_shape(shape), "SOLID"):
        groups = _groups(solid)
        if groups:
            adjacency = occ.Adjacency(solid)
            for group in groups:
                found.extend(_bores(group, adjacency))
    found.sort(key=lambda h: (h["diameter_mm"], [round(c, 3) for c in h["position"]]))
    return [{"id": f"H{i}", **hole} for i, hole in enumerate(found, start=1)]


def bore_walls(shape: Any) -> list[Any]:
    """The concave cylindrical faces `holes` measures: walls on a full-circle slice of some bore."""
    walls: list[Any] = []
    for solid in occ.subshapes(_shape(shape), "SOLID"):
        for group in _groups(solid):
            ref = group[0]
            spans = [_span(w, ref.origin, ref.direction) for w in group]
            runs = _runs(spans)
            walls.extend(s.wall.face for s in spans if any(s in run.spans for run in runs))
    return walls
