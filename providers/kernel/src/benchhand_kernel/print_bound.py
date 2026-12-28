# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""How far the export's own mesh of each STEP shell may lie from the shell at any point, both ways (bhn-iradr).

The print readback compares a file with its STEP at samples (``print_shapes``). A pass is worth something only where
the export's own mesh, which a correct file holds, lies within the reach of the shell at every point, both ways:
otherwise a correct file lies past the reach where no sample falls, and the pass claims what isn't so.
``print_readback.vouched`` therefore holds each shell to the bound here, and a shell the bound can't clear is
``readback.not_compared``, never a pass. A sample never clears a face.

The bound follows each face's own triangulation, the one the export writes. BRepMesh meshes a face in its
parameters: each node has a point ``P`` and parameters ``u``, and each triangle maps to a triangle of parameters. At
barycentric ``λ`` the mesh holds ``Σλ P_i``, and the face holds ``S(Σλ u_i)``. The two lie apart by at most
``max |P_i - S(u_i)|`` plus a second-order term: ``(M_uu ru² + 2 M_uv ru rv + M_vv rv²) / 8``, with ``ru`` and
``rv`` the triangle's spans in ``u`` and ``v`` and ``M`` bounds on the surface's second derivatives over it
(Taylor's remainder, and ``Σλ (u_i - ū)² <= ru² / 4``). A triangle whose bound doesn't clear is split in four, at the
flat triangle's midpoints, whose distance to ``S`` at their parameters is measured, and the sub-triangles are bounded
again, to ``DEPTH`` levels. A triangle still over is unbounded. The bound closes for a plane, a cylinder, a cone, a
sphere and a torus, whose ``M`` are their radii and angles, and a linear extrusion of a curve whose ``|C''|`` it
follows, as an engraving's walls are. Every other surface, such as a B-spline or a surface of revolution, leaves its
shell unbounded at once, before any work: a first-order bound costs 50 to 750 OCCT distances a triangle, and
LMP-0004's shade holds 16,000 such triangles (bhn-iradr; a second-order bound for them is bhn-l0vrv).

The trim. A triangle can reach past its face's trim, as over the chord of a hole. The face's parameters are the
region its edges' curves on the surface bound, each wire run with the face on its left. The triangulation's are the
polygon of its boundary nodes, each on an edge's curve at its parameter ``t``. The bound first checks the
triangulation: each triangle keeps one orientation, and each inner edge is shared by two triangles in opposite
directions. Then each edge's polygon must run its curve's whole interval in order, a seam's two sides by two polygons
of their own, and the edges used once, in the direction the triangles run them, must be exactly the chords between
consecutive nodes of the edges' polygons, in the direction the face's wires run them. The chords and the curves then
bound the same region, counted with direction, up to a linear homotopy between each chord and its curve, ``chord(t)``
to ``curve(t)``: away from it the triangles cover each point of the face once and no point outside it, so two layers
or a filled hole fail the check. Every point of a triangle outside the face, and every point of the face outside the
triangles, lies on that homotopy, within ``η`` of an edge's curve: the nodes' distance from the curve plus
``|curve''| Δt² / 8``. The face is that far off, at most, times the surface's largest first derivative. A line, a
circle, an ellipse and a polynomial B-spline that is C1 have a bound on ``curve''``; any other curve, an edge that
isn't same-parameter, and a degenerate edge, such as a sphere's pole, leave the face unbounded.

The rounding. The bound holds the triangles the files hold: the nodes at the 3MF's six decimals
(``glb.rounded_mm``), which the export writes. A triangle two of whose corners the decimals merge is left out of the
files (``export.tessellate``), and nothing then holds the face near the files where it was, so a face that loses one
is unbounded."""

from __future__ import annotations

import math
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

from benchhand_kernel import glb, readback

KINDS = ("Plane", "Cylinder", "Cone", "Sphere", "Torus", "SurfaceOfExtrusion")
"""The surfaces the bound closes for."""
DEPTH = 3
"""The times a triangle whose bound doesn't clear is split in four: 64 sub-triangles at most."""
MAX_PIECES = 4_000_000
"""The most sub-triangles one face's bound holds at a level; past it the shell is unbounded."""
INTERVAL = 1e-9
"""How far an edge's polygon's ends may lie from its curve's interval's, as a fraction of the interval, at least 1."""
SPLIT = ((0, 3, 5), (3, 1, 4), (5, 4, 2), (3, 4, 5))
"""The four sub-triangles of corners ``a b c`` and midpoints ``ab bc ca`` (3, 4, 5)."""


class Unbounded(Exception):
    """Why the bound can't hold a face's mesh within reach."""


@dataclass(frozen=True)
class Surface:
    """A face's surface as OCCT parametrises it, in mm in the part's frame: its kind, the frame's origin and axes, and
    its radius and second figure (a torus's minor radius, a cone's half-angle), 0 where it has none. A linear
    extrusion ``C(u) + v D`` has instead bounds on ``|C''|`` and ``|C'|`` in their place, and OCCT's ``adaptor``
    gives its points."""

    kind: str
    origin: Any
    x: Any
    y: Any
    z: Any
    radius: float = 0.0
    second: float = 0.0
    adaptor: Any = None

    def at(self, uv: Any) -> Any:
        """The surface's points at the parameters ``uv``, an n by 2 array."""
        import numpy as np  # noqa: PLC0415

        if self.adaptor is not None:
            return np.array(
                [glb._to_mm(self.adaptor.Value(u, v)) for u, v in uv.tolist()], dtype=float
            ).reshape(-1, 3)
        return self.origin + _POINTS[self.kind](self, uv[:, 0:1], uv[:, 1:2])

    def curving(self, uv: Any) -> Any:
        """The second-order bound of each triangle of parameters in ``uv``, an n by 3 by 2 array."""
        import numpy as np  # noqa: PLC0415

        ru, rv = np.ptp(uv[:, :, 0], axis=1), np.ptp(uv[:, :, 1], axis=1)
        uu, uv_, vv = _SECOND[self.kind](self, uv[:, :, 1].min(axis=1), uv[:, :, 1].max(axis=1))
        return (uu * ru**2 + 2 * uv_ * ru * rv + vv * rv**2) / 8

    def stretch(self, low: float, high: float) -> float:
        """The largest ``|S(p) - S(q)| / |p - q|`` between parameters with ``v`` from ``low`` to ``high``."""
        import numpy as np  # noqa: PLC0415

        uu, vv = _FIRST[self.kind](self, np.array([low]), np.array([high]))
        return float(math.hypot(uu[0], vv[0]))


def _ring(surface: Surface, u: Any) -> Any:
    import numpy as np  # noqa: PLC0415

    return np.cos(u) * surface.x + np.sin(u) * surface.y


def _cone_radius(surface: Surface, v: Any) -> Any:
    return surface.radius + v * math.sin(surface.second)


_POINTS: dict[str, Callable[[Surface, Any, Any], Any]] = {
    "Plane": lambda s, u, v: u * s.x + v * s.y,
    "Cylinder": lambda s, u, v: s.radius * _ring(s, u) + v * s.z,
    "Cone": lambda s, u, v: _cone_radius(s, v) * _ring(s, u) + v * math.cos(s.second) * s.z,
    "Sphere": lambda s, u, v: s.radius * (_cos(v) * _ring(s, u) + _sin(v) * s.z),
    "Torus": lambda s, u, v: (s.radius + s.second * _cos(v)) * _ring(s, u) + s.second * _sin(v) * s.z,
}
"""``S(u, v) - origin`` for each kind (OCCT's ``ElSLib``)."""


def _cos(v: Any) -> Any:
    import numpy as np  # noqa: PLC0415

    return np.cos(v)


def _sin(v: Any) -> Any:
    import numpy as np  # noqa: PLC0415

    return np.sin(v)


def _both(low: Any, high: Any, value: float) -> Any:
    import numpy as np  # noqa: PLC0415

    return np.full(np.shape(low), value, dtype=float)


def _cone_widest(surface: Surface, low: Any, high: Any) -> Any:
    import numpy as np  # noqa: PLC0415

    return np.maximum(np.abs(_cone_radius(surface, low)), np.abs(_cone_radius(surface, high)))


Terms = Callable[[Surface, Any, Any], tuple[Any, Any, Any]]

_SECOND: dict[str, Terms] = {
    "Plane": lambda s, lo, hi: (_both(lo, hi, 0.0), _both(lo, hi, 0.0), _both(lo, hi, 0.0)),
    "Cylinder": lambda s, lo, hi: (_both(lo, hi, s.radius), _both(lo, hi, 0.0), _both(lo, hi, 0.0)),
    "Cone": lambda s, lo, hi: (
        _cone_widest(s, lo, hi),
        _both(lo, hi, abs(math.sin(s.second))),
        _both(lo, hi, 0.0),
    ),
    "Sphere": lambda s, lo, hi: (_both(lo, hi, s.radius), _both(lo, hi, s.radius), _both(lo, hi, s.radius)),
    "Torus": lambda s, lo, hi: (
        _both(lo, hi, abs(s.radius) + s.second),
        _both(lo, hi, s.second),
        _both(lo, hi, s.second),
    ),
    "SurfaceOfExtrusion": lambda s, lo, hi: (_both(lo, hi, s.radius), _both(lo, hi, 0.0), _both(lo, hi, 0.0)),
}
"""Bounds on ``|S_uu|``, ``|S_uv|`` and ``|S_vv|`` where ``v`` runs from ``lo`` to ``hi``."""

_FIRST: dict[str, Callable[[Surface, Any, Any], tuple[Any, Any]]] = {
    "Plane": lambda s, lo, hi: (_both(lo, hi, 1.0), _both(lo, hi, 1.0)),
    "Cylinder": lambda s, lo, hi: (_both(lo, hi, s.radius), _both(lo, hi, 1.0)),
    "Cone": lambda s, lo, hi: (_cone_widest(s, lo, hi), _both(lo, hi, 1.0)),
    "Sphere": lambda s, lo, hi: (_both(lo, hi, s.radius), _both(lo, hi, s.radius)),
    "Torus": lambda s, lo, hi: (_both(lo, hi, abs(s.radius) + s.second), _both(lo, hi, s.second)),
    "SurfaceOfExtrusion": lambda s, lo, hi: (_both(lo, hi, s.second), _both(lo, hi, 1.0)),
}
"""Bounds on ``|S_u|`` and ``|S_v|`` where ``v`` runs from ``lo`` to ``hi``."""


def _vector(direction: Any) -> Any:
    import numpy as np  # noqa: PLC0415

    return np.array([direction.X(), direction.Y(), direction.Z()], dtype=float)


def _framed(kind: str, position: Any, radius: float = 0.0, second: float = 0.0) -> Surface:
    return Surface(
        kind,
        _vector(position.Location()),
        _vector(position.XDirection()),
        _vector(position.YDirection()),
        _vector(position.Direction()),
        radius,
        second,
    )


_SURFACES: dict[str, Callable[[Any], Surface]] = {
    "Plane": lambda a: _framed("Plane", a.Plane().Position()),
    "Cylinder": lambda a: _framed("Cylinder", a.Cylinder().Position(), a.Cylinder().Radius()),
    "Cone": lambda a: _framed("Cone", a.Cone().Position(), a.Cone().RefRadius(), a.Cone().SemiAngle()),
    "Sphere": lambda a: _framed("Sphere", a.Sphere().Position(), a.Sphere().Radius()),
    "Torus": lambda a: _framed(
        "Torus", a.Torus().Position(), a.Torus().MajorRadius(), a.Torus().MinorRadius()
    ),
    "SurfaceOfExtrusion": lambda a: _extrusion(a),
}


def _extrusion(adaptor: Any) -> Surface:
    """A linear extrusion of a curve whose ``|C'|`` and ``|C''|`` the bound follows (``_CURVES``), along a unit
    direction; its frame is unused."""
    import numpy as np  # noqa: PLC0415

    first, second = _curve_bounds(adaptor.BasisCurve())
    zero = np.zeros(3)
    return Surface("SurfaceOfExtrusion", zero, zero, zero, zero, second, first, adaptor)


def surface_of(face: Any) -> Surface:
    """The surface of the B-rep ``face``, located; ``Unbounded`` for a kind the bound doesn't close for."""
    from OCP.BRepAdaptor import BRepAdaptor_Surface  # noqa: PLC0415

    kind = readback._surface_name(face)
    if kind not in _SURFACES:
        raise Unbounded(f"it is a {kind}, which the bound doesn't close for")
    return _SURFACES[kind](BRepAdaptor_Surface(face))


@dataclass(frozen=True)
class Triangulation:
    """A face's triangulation in mm in the part's frame: its nodes' points, at the files' decimals, and parameters
    and its triangles, by node, from 0."""

    points: Any
    uv: Any
    triangles: Any


def _triangulation(face: Any) -> tuple[Any, Any, Triangulation]:
    import numpy as np  # noqa: PLC0415
    from OCP.BRep import BRep_Tool  # noqa: PLC0415
    from OCP.TopLoc import TopLoc_Location  # noqa: PLC0415

    location = TopLoc_Location()
    found = BRep_Tool.Triangulation_s(face, location)
    if found is None or found.NbTriangles() < 1 or not found.HasUVNodes():
        raise Unbounded("it has no triangulation in its parameters")
    trsf = location.Transformation()
    if abs(trsf.ScaleFactor() - 1.0) > 1e-12:
        raise Unbounded("it is placed with a scale")
    nodes = range(1, found.NbNodes() + 1)
    points = np.array(
        [glb.rounded_mm(glb._to_mm(found.Node(i).Transformed(trsf))) for i in nodes], dtype=float
    )
    uv = np.array([(found.UVNode(i).X(), found.UVNode(i).Y()) for i in nodes], dtype=float)
    triangles = (
        np.array([found.Triangle(i).Get() for i in range(1, found.NbTriangles() + 1)], dtype=np.int64) - 1
    )
    return found, location, Triangulation(points, uv, triangles)


def _all_kept(mesh: Triangulation) -> None:
    """``Unbounded`` when the files' decimals merge two corners of a triangle, which the export leaves out."""
    corners = mesh.points[mesh.triangles]
    if any((corners[:, a] == corners[:, b]).all(axis=1).any() for a, b in ((0, 1), (1, 2), (2, 0))):
        raise Unbounded(
            "the export's six decimals merge two corners of a triangle of its mesh, which the files leave out"
        )


def _coordinates(point: Any) -> tuple[float, ...]:
    return (point.X(), point.Y(), point.Z()) if hasattr(point, "Z") else (point.X(), point.Y())


def _bspline_bounds(curve: Any) -> tuple[float, float]:
    """Bounds on ``|c'|`` and ``|c''|`` of a polynomial B-spline curve that is C1: the largest of its derivatives'
    control points, which hold each derivative in their hull."""
    import numpy as np  # noqa: PLC0415
    from OCP.GeomAbs import GeomAbs_Shape  # noqa: PLC0415

    if curve.IsRational() or curve.IsPeriodic() or curve.Continuity().value < GeomAbs_Shape.GeomAbs_C1.value:
        raise Unbounded("an edge's or a surface's curve is a rational, periodic or kinked B-spline")
    degree = curve.Degree()
    poles = np.array([_coordinates(curve.Pole(i)) for i in range(1, curve.NbPoles() + 1)], dtype=float)
    sequence = curve.KnotSequence()
    knots = np.array([sequence.Value(i) for i in range(sequence.Lower(), sequence.Upper() + 1)])
    first = _differenced(poles, knots, degree)
    if degree < 2:  # a C1 B-spline of degree 1 has no inner knot: a line
        return float(np.linalg.norm(first, axis=1).max(initial=0.0)), 0.0
    second = _differenced(first, knots[1:-1], degree - 1)
    return (
        float(np.linalg.norm(first, axis=1).max(initial=0.0)),
        float(np.linalg.norm(second, axis=1).max(initial=0.0)),
    )


def _differenced(poles: Any, knots: Any, degree: int) -> Any:
    """The control points of a B-spline's derivative; a span of no width has none."""
    import numpy as np  # noqa: PLC0415

    count = len(poles) - 1
    widths = knots[degree + 1 : degree + 1 + count] - knots[1 : 1 + count]
    steps = np.diff(poles, axis=0)
    kept = widths > 0
    return degree * steps[kept] / widths[kept][:, None]


_CURVES: dict[str, Callable[[Any], tuple[float, float]]] = {
    "Line": lambda c: (1.0, 0.0),
    "Circle": lambda c: (c.Circle().Radius(), c.Circle().Radius()),
    "Ellipse": lambda c: (c.Ellipse().MajorRadius(), c.Ellipse().MajorRadius()),
    "BSplineCurve": lambda c: _bspline_bounds(c.BSpline()),
}
"""Bounds on ``|c'|`` and ``|c''|`` of each kind of curve, by OCCT's parameter: a line's length, a circle's and an
ellipse's angle. A line's direction is a unit vector."""


def _curve_bounds(adaptor: Any) -> tuple[float, float]:
    kind = str(adaptor.GetType()).rsplit("_", 1)[-1]
    if kind not in _CURVES:
        raise Unbounded(f"a curve of it is a {kind}, which the bound doesn't follow")
    return _CURVES[kind](adaptor)


def _edge_chords(
    edge: Any, face: Any, found: Any, location: Any, uv: Any
) -> tuple[list[tuple[int, int]], float]:
    """The chords of one edge's polygon on the face's triangulation, by node from 0, each in the direction the face's
    wire runs it, and the farthest ``η`` any lies from the edge's curve on the face. The polygon must run the curve's
    whole interval, in order; ``face`` is oriented forward, so the edge's orientation is the wire's."""
    from OCP.BRep import BRep_Tool  # noqa: PLC0415
    from OCP.BRepAdaptor import BRepAdaptor_Curve2d  # noqa: PLC0415
    from OCP.TopAbs import TopAbs_FORWARD, TopAbs_REVERSED  # noqa: PLC0415

    if BRep_Tool.Degenerated_s(edge) or not BRep_Tool.SameParameter_s(edge):
        raise Unbounded("it has a degenerate edge, such as a pole, or one that isn't same-parameter")
    if edge.Orientation() not in (TopAbs_FORWARD, TopAbs_REVERSED):
        raise Unbounded("an edge runs neither way along its wire")
    if BRep_Tool.CurveOnSurface_s(edge, face, 0.0, 0.0) is None:
        raise Unbounded("an edge has no curve on it")
    curve = BRepAdaptor_Curve2d(edge, face)
    nodes, params, off = _nearer_polygon(edge, face, (found, location), uv, curve)
    steps = [later - earlier for earlier, later in zip(params, params[1:], strict=False)]
    if not steps or not (all(step > 0 for step in steps) or all(step < 0 for step in steps)):
        raise Unbounded("an edge's polygon doesn't run its curve in order")
    if steps[0] < 0:
        nodes, params, off = nodes[::-1], params[::-1], off[::-1]
    first, last = curve.FirstParameter(), curve.LastParameter()
    gap = max(abs(params[0] - first), abs(params[-1] - last))
    if not gap <= INTERVAL * max(1.0, abs(last - first)):
        raise Unbounded(f"an edge's polygon doesn't run its curve's whole interval, {first:g} to {last:g}")
    speed, second = _curve_bounds(curve)
    eta = speed * gap + max(
        max(off[k], off[k + 1]) + second * (params[k + 1] - params[k]) ** 2 / 8 for k in range(len(steps))
    )
    if edge.Orientation() == TopAbs_REVERSED:
        nodes = nodes[::-1]
    return list(zip(nodes, nodes[1:], strict=False)), eta


def _xy(point: Any) -> tuple[float, float]:
    return (point.X(), point.Y())


def _nearer_polygon(
    edge: Any, face: Any, triangulation: tuple[Any, Any], uv: Any, curve: Any
) -> tuple[list[int], list[float], list[float]]:
    """The nodes, from 0, and parameters of the edge's polygon on the triangulation, with its location, that lies
    nearest its curve on the face, and each node's distance from that curve. A seam has two of each, one each side of
    the face's parameters, and OCCT doesn't give its polygon and its curve by the same orientation, so the nearer is
    taken: the distances are measured either way, and the two sides must take polygons of their own (``_chords``)."""
    from OCP.BRep import BRep_Tool  # noqa: PLC0415
    from OCP.TopoDS import TopoDS  # noqa: PLC0415

    sides = [edge, TopoDS.Edge(edge.Reversed())] if BRep_Tool.IsClosed_s(edge, face) else [edge]
    candidates: list[tuple[float, list[int], list[float], list[float]]] = []
    for side in sides:
        polygon = BRep_Tool.PolygonOnTriangulation_s(side, *triangulation)
        if polygon is None or not polygon.HasParameters():
            raise Unbounded("an edge has no polygon with parameters on it")
        nodes = [polygon.Node(i) - 1 for i in range(1, polygon.NbNodes() + 1)]
        params = [polygon.Parameter(i) for i in range(1, polygon.NbNodes() + 1)]
        off = [
            math.dist(uv[node], _xy(curve.Value(param))) for node, param in zip(nodes, params, strict=True)
        ]
        candidates.append((max(off, default=0.0), nodes, params, off))
    _, nodes, params, off = min(candidates, key=lambda each: each[0])
    return nodes, params, off


def _chords(face: Any, found: Any, location: Any, uv: Any) -> tuple[Any, float]:
    """The keys of the directed chords of all the face's edges' polygons, sorted, and the farthest ``η`` of any. No
    two chords may join the same nodes, either way: a seam's two sides are two polygons."""
    import numpy as np  # noqa: PLC0415
    from OCP.TopAbs import TopAbs_EDGE, TopAbs_FORWARD  # noqa: PLC0415
    from OCP.TopExp import TopExp_Explorer  # noqa: PLC0415
    from OCP.TopoDS import TopoDS  # noqa: PLC0415

    forward = TopoDS.Face(face.Oriented(TopAbs_FORWARD))
    pairs: list[tuple[int, int]] = []
    eta = 0.0
    edges = TopExp_Explorer(forward, TopAbs_EDGE)
    while edges.More():
        chords, far = _edge_chords(TopoDS.Edge(edges.Current()), forward, found, location, uv)
        pairs.extend(chords)
        eta = max(eta, far)
        edges.Next()
    directed = np.array(pairs, dtype=np.int64).reshape(-1, 2)
    if len(np.unique(_keys(directed, len(uv)))) != len(directed):
        raise Unbounded("its edges' polygons share a chord, as a seam's two sides on one polygon")
    return np.sort(directed[:, 0] * len(uv) + directed[:, 1]), eta


def _keys(pairs: Any, count: int) -> Any:
    """The key of each pair of nodes, whichever way it runs."""
    import numpy as np  # noqa: PLC0415

    return np.minimum(pairs[:, 0], pairs[:, 1]) * count + np.maximum(pairs[:, 0], pairs[:, 1])


def _boundary(mesh: Triangulation) -> Any:
    """The keys of the edges of the triangulation used once, each in the direction its triangle runs it with the
    triangles turned counterclockwise in the face's parameters, sorted, after checking each triangle keeps one
    orientation and each other edge is shared by two triangles, in opposite directions."""
    import numpy as np  # noqa: PLC0415

    corners = mesh.uv[mesh.triangles]
    one, two = corners[:, 1] - corners[:, 0], corners[:, 2] - corners[:, 0]
    area = one[:, 0] * two[:, 1] - one[:, 1] * two[:, 0]
    if not ((area > 0).all() or (area < 0).all()):
        raise Unbounded("its triangles don't all keep one orientation in its parameters")
    turned = mesh.triangles if (area > 0).all() else mesh.triangles[:, ::-1]
    directed = turned[:, [0, 1, 1, 2, 2, 0]].reshape(-1, 2)
    keys = _keys(directed, len(mesh.uv))
    found, inverse, counts = np.unique(keys, return_inverse=True, return_counts=True)
    forward = np.bincount(inverse, weights=(directed[:, 0] < directed[:, 1]), minlength=len(found))
    if (counts > 2).any() or (forward[counts == 2] != 1).any():
        raise Unbounded("its triangles don't meet edge to edge")
    once = directed[counts[inverse] == 1]
    return np.sort(once[:, 0] * len(mesh.uv) + once[:, 1])


def _bounded(surface: Surface, mesh: Triangulation, target: float) -> float:
    """The largest bound of any point of the triangles over the distance to the surface at its parameters, each
    triangle split to ``DEPTH`` levels until its bound is within ``target``; ``Unbounded`` when one isn't."""
    import numpy as np  # noqa: PLC0415

    corners, uv = mesh.points[mesh.triangles], mesh.uv[mesh.triangles]
    off = np.linalg.norm(mesh.points - surface.at(mesh.uv), axis=1)[mesh.triangles]
    worst = 0.0
    for depth in range(DEPTH + 1):
        bound = surface.curving(uv) + off.max(axis=1)
        over = ~(bound <= target)  # a NaN is never within it
        worst = max(worst, float(bound[~over].max(initial=0.0)))
        if not over.any():
            return worst
        if depth == DEPTH or 4 * int(over.sum()) > MAX_PIECES:
            raise Unbounded(
                f"a triangle of its mesh lies up to {float(np.nanmax(bound[over])):.3f} mm from it by the bound, "
                f"after {depth} splits, beyond {target:.3f} mm"
            )
        corners, uv, off = _split(surface, corners[over], uv[over], off[over])
    return worst


def _split(surface: Surface, corners: Any, uv: Any, off: Any) -> tuple[Any, Any, Any]:
    """Each triangle split in four at its midpoints, with each midpoint's distance to the surface at its
    parameters."""
    import numpy as np  # noqa: PLC0415

    count = len(corners)
    mid_corners = (corners + np.roll(corners, -1, axis=1)) / 2
    mid_uv = (uv + np.roll(uv, -1, axis=1)) / 2
    mid_off = np.linalg.norm(mid_corners.reshape(-1, 3) - surface.at(mid_uv.reshape(-1, 2)), axis=1).reshape(
        count, 3
    )
    pieces = np.array(SPLIT)
    return (
        np.concatenate([corners, mid_corners], axis=1)[:, pieces].reshape(-1, 3, 3),
        np.concatenate([uv, mid_uv], axis=1)[:, pieces].reshape(-1, 3, 2),
        np.concatenate([off, mid_off], axis=1)[:, pieces].reshape(-1, 3),
    )


def face_bound(face: Any, reach_mm: float) -> float:
    """How far, at most, the export's own mesh of the B-rep ``face`` and the face lie from each other at any point,
    both ways; ``Unbounded`` when that can't be shown within ``reach_mm``."""
    surface = surface_of(face)
    found, location, mesh = _triangulation(face)
    keys, eta = _chords(face, found, location, mesh.uv)
    if not (len(keys) == len(boundary := _boundary(mesh)) and (keys == boundary).all()):
        raise Unbounded(
            "its triangles' outline, by direction, isn't the polygon of its edges as its wires run them"
        )
    _all_kept(mesh)
    trim = surface.stretch(float(mesh.uv[:, 1].min()) - eta, float(mesh.uv[:, 1].max()) + eta) * eta
    return _bounded(surface, mesh, reach_mm - trim) + trim


def shell_doubt(shell: Any, reach_mm: float) -> str | None:
    """Why the export's own mesh of the STEP ``shell``, meshed in place, can't be held within ``reach_mm`` of it at
    every point, both ways, or None when it can. A face of a kind the bound doesn't close for is named before any
    face is bounded."""
    faces = glb.sub_shapes(shell, "Face")
    kinds = [readback._surface_name(face) for face in faces]
    for number, kind in enumerate(kinds):
        if kind not in KINDS:
            return f"face {number + 1} of the STEP's shell is a {kind}, which the bound doesn't close for"
    for number, face in enumerate(faces):
        try:
            face_bound(face, reach_mm)
        except Unbounded as why:
            return f"face {number + 1} ({kinds[number]}) of the STEP's shell: {why}"
    return None


def doubts(shape: Any, deflection_mm: float) -> tuple[str | None, ...]:
    """``shell_doubt`` of each shell of ``shape``, meshed in place by the export, at the bare reach, in the order
    ``print_shapes.references`` gives them."""
    from OCP.TopAbs import TopAbs_SHELL  # noqa: PLC0415
    from OCP.TopExp import TopExp_Explorer  # noqa: PLC0415

    reach = readback.reach_mm(deflection_mm)
    found: list[str | None] = []
    shells = TopExp_Explorer(shape, TopAbs_SHELL)
    while shells.More():
        found.append(shell_doubt(shells.Current(), reach))
        shells.Next()
    return tuple(found)
