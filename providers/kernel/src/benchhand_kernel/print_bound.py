# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""How far the export's own mesh of each STEP shell may lie from the shell at any point, both ways (bhn-iradr,
bhn-l0vrv).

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
follows, as an engraving's walls are. It closes too for a B-spline surface that is C1, whose ``M`` come from its
control net: the net of each derivative holds it in its hull, and a rational one, ``A / w``, is bounded through ``A``'s
and ``w``'s (``_net_bounds``), its control points centred on theirs, with what floats round away in centring them
added back; a net whose weights are all the same is taken as it is. The sizes of their derivatives' control points are taken without squaring them, and
raised past the floats' rounding (``OUTWARD``), and a surface whose parameters' range is so far from its points' size
that floats lose a derivative's control point is unbounded. And for a surface of revolution of a profile whose ``|C'|`` and ``|C''|`` it follows,
whose ``M_uu`` is the profile's distance from the axis (bhn-l0vrv). Their points come from OCCT, one call a point, so
the bound estimates them before any work, and a part whose bound could take more than ``MAX_EVALUATIONS`` is
unbounded at once. Every other surface, such as an offset one, leaves its shell unbounded at once, before any work.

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
triangles, lies on that homotopy, within ``η`` of an edge's curve, taken in ``u`` and in ``v`` apart: the nodes'
distance from the curve plus ``|curve''| Δt² / 8``, each in its parameter. The face is that far off, at most, times
the surface's largest ``|S_u|`` and ``|S_v|``, summed. A line, a circle, an ellipse and a B-spline that is C1, rational
or not, have a bound on ``curve''``, a B-spline's on each span between its knots, from that span's own control net;
a periodic one is taken as the same curve made not periodic. Any other curve, an edge that isn't same-parameter, and
a degenerate edge, such as a sphere's pole, leave the face unbounded. A B-spline's bounds hold over its knots' range:
a node past it by more than its parameters' rounding leaves the face unbounded, and one within that is moved onto it.
So does an edge's curve on the face that runs past it anywhere in its interval, by the box that holds it: a line's
ends, a circle's or an ellipse's centre and largest radius, a B-spline's poles (``_trim_within``).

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

KINDS = (
    "Plane",
    "Cylinder",
    "Cone",
    "Sphere",
    "Torus",
    "SurfaceOfExtrusion",
    "BSplineSurface",
    "SurfaceOfRevolution",
)
"""The surfaces the bound closes for."""
EVALUATED = ("SurfaceOfExtrusion", "BSplineSurface", "SurfaceOfRevolution")
"""The surfaces whose points OCCT gives, one call a point, which ``MAX_EVALUATIONS`` bounds."""
DEPTH = 3
"""The times a triangle whose bound doesn't clear is split in four: 64 sub-triangles at most."""
MAX_PIECES = 4_000_000
"""The most sub-triangles one face's bound holds at a level; past it the shell is unbounded."""
MAX_EVALUATIONS = 2_000_000
"""The most points OCCT may give the bound of one part's shells (``EVALUATED``), estimated before any face is
bounded: each face's nodes, and three midpoints of every sub-triangle its splits could make. One takes about a
microsecond, so the bound of a part takes a few seconds at most; past it every shell is unbounded."""
INTERVAL = 1e-9
"""How far an edge's polygon's ends may lie from its curve's interval's, as a fraction of the interval, at least 1;
and how far a parameter may lie past a B-spline's knots, as a fraction of the knots' span at that end, never absolute
(``_within_knots``, ``_box``)."""
OUTWARD = 1e-9
"""The fraction each bound on a derivative, and each second-order term, is raised by: floats round each of the few
steps that make one by at most a part in 2^53, and the bound must not round below what it bounds."""
SPLIT = ((0, 3, 5), (3, 1, 4), (5, 4, 2), (3, 4, 5))
"""The four sub-triangles of corners ``a b c`` and midpoints ``ab bc ca`` (3, 4, 5)."""


class Unbounded(Exception):
    """Why the bound can't hold a face's mesh within reach."""


@dataclass(frozen=True)
class Surface:
    """A face's surface as OCCT parametrises it, in mm in the part's frame: its kind, the frame's origin and axes, and
    its radius and second figure (a torus's minor radius, a cone's half-angle), 0 where it has none. A linear
    extrusion ``C(u) + v D`` has instead bounds on ``|C''|`` and ``|C'|`` in their place, and OCCT's ``adaptor``
    gives its points. A B-spline and a surface of revolution have their bounds in ``terms`` (``_bspline``,
    ``_revolution``), and the parameters they hold over in ``domain``, ``u`` then ``v``, each low and high, with the
    width of the knots' span at each of those ends in ``ends``, by which the rounding a parameter may lie past them is
    measured (``_box``)."""

    kind: str
    origin: Any
    x: Any
    y: Any
    z: Any
    radius: float = 0.0
    second: float = 0.0
    adaptor: Any = None
    terms: tuple[float, ...] = ()
    domain: tuple[float, float, float, float] = (-math.inf, math.inf, -math.inf, math.inf)
    ends: tuple[float, float, float, float] = (0.0, 0.0, 0.0, 0.0)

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
        return _outward((uu * ru * ru + 2 * uv_ * ru * rv + vv * rv * rv) / 8)

    def stretch(self, low: float, high: float) -> tuple[float, float]:
        """Bounds on ``|S_u|`` and ``|S_v|`` where ``v`` runs from ``low`` to ``high``: ``|S(p) - S(q)|`` is at most
        their sum, each times ``p`` and ``q``'s distance in its parameter, between parameters there."""
        import numpy as np  # noqa: PLC0415

        uu, vv = _FIRST[self.kind](self, np.array([low]), np.array([high]))
        return float(uu[0]), float(vv[0])


def _outward(value: Any) -> Any:
    """``value``, a bound, raised past the rounding of the floats that made it (``OUTWARD``)."""
    return value * (1 + OUTWARD)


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
    "BSplineSurface": lambda s, lo, hi: (
        _both(lo, hi, s.terms[2]),
        _both(lo, hi, s.terms[3]),
        _both(lo, hi, s.terms[4]),
    ),
    "SurfaceOfRevolution": lambda s, lo, hi: (
        _from_axis(s, lo, hi),
        _both(lo, hi, s.terms[0]),
        _both(lo, hi, s.terms[1]),
    ),
}
"""Bounds on ``|S_uu|``, ``|S_uv|`` and ``|S_vv|`` where ``v`` runs from ``lo`` to ``hi``."""

_FIRST: dict[str, Callable[[Surface, Any, Any], tuple[Any, Any]]] = {
    "Plane": lambda s, lo, hi: (_both(lo, hi, 1.0), _both(lo, hi, 1.0)),
    "Cylinder": lambda s, lo, hi: (_both(lo, hi, s.radius), _both(lo, hi, 1.0)),
    "Cone": lambda s, lo, hi: (_cone_widest(s, lo, hi), _both(lo, hi, 1.0)),
    "Sphere": lambda s, lo, hi: (_both(lo, hi, s.radius), _both(lo, hi, s.radius)),
    "Torus": lambda s, lo, hi: (_both(lo, hi, abs(s.radius) + s.second), _both(lo, hi, s.second)),
    "SurfaceOfExtrusion": lambda s, lo, hi: (_both(lo, hi, s.second), _both(lo, hi, 1.0)),
    "BSplineSurface": lambda s, lo, hi: (_both(lo, hi, s.terms[0]), _both(lo, hi, s.terms[1])),
    "SurfaceOfRevolution": lambda s, lo, hi: (_from_axis(s, lo, hi), _both(lo, hi, s.terms[0])),
}
"""Bounds on ``|S_u|`` and ``|S_v|`` where ``v`` runs from ``lo`` to ``hi``."""


def _from_axis(surface: Surface, low: Any, high: Any) -> Any:
    """A bound on a surface of revolution's profile's distance from its axis, ``ρ``, where ``v`` runs from ``low``
    to ``high``: ``|S_u|`` and ``|S_uu|`` are ``ρ``. The profile's hull bounds it, and so does ``ρ`` at the face's
    middle ``v`` plus ``|C'|`` times the farthest ``v`` lies from it."""
    import numpy as np  # noqa: PLC0415

    speed, _, hull, middle, at = surface.terms
    away = np.maximum(np.abs(np.asarray(low) - at), np.abs(np.asarray(high) - at))
    return np.minimum(hull, middle + speed * away)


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
    "BSplineSurface": lambda a: _bspline(a),
    "SurfaceOfRevolution": lambda a: _revolution(a),
}


def _extrusion(adaptor: Any) -> Surface:
    """A linear extrusion of a curve whose ``|C'|`` and ``|C''|`` the bound follows (``_CURVES``), along a unit
    direction; its frame is unused. A B-spline curve's bounds hold over its knots' range."""
    import numpy as np  # noqa: PLC0415

    basis = adaptor.BasisCurve()
    first, second = _curve_bounds(basis)
    spline = str(basis.GetType()).endswith("BSplineCurve")
    low, high = (basis.FirstParameter(), basis.LastParameter()) if spline else (-math.inf, math.inf)
    ends = _curve_ends(basis, low, high) if spline else (0.0, 0.0)
    zero = np.zeros(3)
    return Surface(
        "SurfaceOfExtrusion",
        zero,
        zero,
        zero,
        zero,
        second,
        first,
        adaptor,
        domain=(low, high, -math.inf, math.inf),
        ends=(*ends, 0.0, 0.0),
    )


def _unframed(
    kind: str,
    adaptor: Any,
    terms: tuple[float, ...],
    domain: tuple[float, float, float, float],
    ends: tuple[float, float, float, float],
) -> Surface:
    import numpy as np  # noqa: PLC0415

    zero = np.zeros(3)
    return Surface(kind, zero, zero, zero, zero, adaptor=adaptor, terms=terms, domain=domain, ends=ends)


def _end_spans(knots: Any, low: float, high: float) -> tuple[float, float]:
    """The width of the knots' span at ``low`` and at ``high``, the ends of the range they hold: from each to the
    nearest knot strictly between them, or to the other end when none is; 0 at an end that isn't finite."""

    if not (math.isfinite(low) and math.isfinite(high)):
        return 0.0, 0.0
    inner = knots[(knots > low) & (knots < high)]
    return float(inner.min(initial=high) - low), float(high - inner.max(initial=low))


def _curve_ends(adaptor: Any, low: float, high: float) -> tuple[float, float]:
    """``_end_spans`` of a B-spline curve's knots between ``low`` and ``high``."""
    import numpy as np  # noqa: PLC0415

    curve = adaptor.BSpline()
    return _end_spans(
        np.array([curve.Knot(i) for i in range(1, curve.NbKnots() + 1)], dtype=float), low, high
    )


def _bspline(adaptor: Any) -> Surface:
    """A B-spline surface that is C1, with bounds on ``|S_u|``, ``|S_v|``, ``|S_uu|``, ``|S_uv|`` and ``|S_vv|`` from
    its control net (``_net_bounds``) over its knots' range; a periodic one is taken as the same surface made not
    periodic. They are taken in the surface's own frame, which the face's location moves rigidly, so they hold in
    the part's."""
    import numpy as np  # noqa: PLC0415

    local = adaptor.Surface().BSpline()
    if local.IsUPeriodic() or local.IsVPeriodic():
        local = local.Copy()
        local.SetUNotPeriodic()
        local.SetVNotPeriodic()
    if not (local.IsCNu(1) and local.IsCNv(1)):
        raise Unbounded("it is a kinked B-spline")
    rows, columns = range(1, local.NbUPoles() + 1), range(1, local.NbVPoles() + 1)
    poles = np.array([[_coordinates(local.Pole(i, j)) for j in columns] for i in rows], dtype=float)
    weights = np.array([[local.Weight(i, j) for j in columns] for i in rows], dtype=float)
    u_knots, v_knots = _knots(local.UKnotSequence()), _knots(local.VKnotSequence())
    terms = _net_bounds(poles, weights, ((u_knots, local.UDegree()), (v_knots, local.VDegree())))
    low_u, high_u, low_v, high_v = local.Bounds()
    ends = (*_end_spans(u_knots, low_u, high_u), *_end_spans(v_knots, low_v, high_v))
    return _unframed("BSplineSurface", adaptor, terms, (low_u, high_u, low_v, high_v), ends)


def _revolution(adaptor: Any) -> Surface:
    """A surface of revolution ``S(u, v)``, its profile ``C(v)`` turned by ``u`` about its axis: ``|S_u|`` and
    ``|S_uu|`` are the profile's distance from the axis, ``ρ``, ``|S_uv| <= |C'|``, ``|S_v| = |C'|`` and ``|S_vv| =
    |C''|``, which the bound follows of the profile (``_CURVES``). The terms are ``|C'|``, ``|C''|``, a bound on ``ρ``
    from the profile's hull, and ``ρ`` at the face's middle ``v``, and that ``v``. The profile and its axis are taken
    in the surface's own frame, which the face's location moves rigidly. A B-spline profile's bounds hold over its
    knots' range, and an analytic one's everywhere."""
    local = adaptor.Surface()
    profile, axis = local.BasisCurve(), local.AxeOfRevolution()
    speed, curvature = _curve_bounds(profile)
    middle = (adaptor.FirstVParameter() + adaptor.LastVParameter()) / 2
    terms = (speed, curvature, _hull_from_axis(profile, axis), _off_axis(profile.Value(middle), axis), middle)
    spline = str(profile.GetType()).endswith("BSplineCurve")
    low, high = (profile.FirstParameter(), profile.LastParameter()) if spline else (-math.inf, math.inf)
    ends = _curve_ends(profile, low, high) if spline else (0.0, 0.0)
    return _unframed(
        "SurfaceOfRevolution", adaptor, terms, (-math.inf, math.inf, low, high), (0.0, 0.0, *ends)
    )


def _off_axis(point: Any, axis: Any) -> float:
    from OCP.gp import gp_Lin  # noqa: PLC0415

    return float(gp_Lin(axis).Distance(point))


def _hull_from_axis(profile: Any, axis: Any) -> float:
    """A bound on a profile's distance from ``axis`` wherever it runs: a circle's or an ellipse's centre's distance
    plus its largest radius, or the farthest pole of a B-spline, whose hull holds it, and a line's is none."""
    kind = str(profile.GetType()).rsplit("_", 1)[-1]
    if kind == "Circle":
        return _off_axis(profile.Circle().Location(), axis) + profile.Circle().Radius()
    if kind == "Ellipse":
        return _off_axis(profile.Ellipse().Location(), axis) + profile.Ellipse().MajorRadius()
    if kind == "BSplineCurve":
        curve = profile.BSpline()
        return max(_off_axis(curve.Pole(i), axis) for i in range(1, curve.NbPoles() + 1))
    return math.inf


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


def _knots(sequence: Any) -> Any:
    import numpy as np  # noqa: PLC0415

    return np.array([sequence.Value(i) for i in range(sequence.Lower(), sequence.Upper() + 1)], dtype=float)


def _bspline_spans(adaptor: Any) -> tuple[Any, Any, Any]:
    """The knots of a B-spline curve that is C1, and bounds on ``|c'|`` and ``|c''|`` on each span between them, from
    each span's own control net as a Bezier curve (``_arc_bounds``), rational or not. A periodic one is taken as the
    same curve made not periodic. Its knots must hold the adaptor's whole interval, past them by ``INTERVAL`` of the
    span at that end at most (``_within_knots``): past them the curve isn't held by its poles or its spans' bounds."""
    import numpy as np  # noqa: PLC0415
    from OCP.GeomAbs import GeomAbs_Shape  # noqa: PLC0415

    curve = adaptor.BSpline()
    if curve.IsPeriodic():
        curve = curve.Copy()
        curve.SetNotPeriodic()
    if curve.Continuity().value < GeomAbs_Shape.GeomAbs_C1.value:
        raise Unbounded("an edge's or a surface's curve is a kinked B-spline")
    low, high = curve.FirstParameter(), curve.LastParameter()
    knots = np.array([curve.Knot(i) for i in range(1, curve.NbKnots() + 1)], dtype=float)
    ends = knots[(knots >= low) & (knots <= high)]
    if len(ends) < 2 or not _within_knots(ends, adaptor.FirstParameter(), adaptor.LastParameter()):
        raise Unbounded("an edge's or a surface's curve runs past its B-spline's knots")
    convert = _bezier_converter(curve)
    if len(ends) != convert.NbArcs() + 1:
        raise Unbounded("an edge's or a surface's curve doesn't split into a Bezier curve a span")
    bounds = [
        _arc_bounds(convert.Arc(number), ends[number - 1], ends[number])
        for number in range(1, convert.NbArcs() + 1)
    ]
    return ends, np.array([each[0] for each in bounds]), np.array([each[1] for each in bounds])


def _within_knots(knots: Any, first: float, last: float) -> bool:
    """Whether ``first`` to ``last`` lies within the increasing ``knots``' range, or past an end of it by ``INTERVAL``
    of the span at that end at most, the rounding of a parameter. The slack is a part of the span, never absolute, so
    a curve whose spans are tiny can't run many of them past its knots."""
    low, high = float(knots[0]), float(knots[-1])
    below, above = INTERVAL * (float(knots[1]) - low), INTERVAL * (high - float(knots[-2]))
    return low - below <= first <= last <= high + above


def _bezier_converter(curve: Any) -> Any:
    """OCCT's split of a B-spline curve, in a plane or in space, into one Bezier curve a span."""
    if hasattr(curve.Pole(1), "Z"):
        from OCP.GeomConvert import GeomConvert_BSplineCurveToBezierCurve  # noqa: PLC0415

        return GeomConvert_BSplineCurveToBezierCurve(curve)
    from OCP.Geom2dConvert import Geom2dConvert_BSplineCurveToBezierCurve  # noqa: PLC0415

    return Geom2dConvert_BSplineCurveToBezierCurve(curve)


def _arc_bounds(arc: Any, low: float, high: float) -> tuple[Any, Any]:
    """Bounds on ``c'`` and ``c''`` of one span, from ``low`` to ``high``, a Bezier curve over 0 to 1: the B-spline of
    its poles with knots ``low`` and ``high``, each as many times as it has poles. Each bound is on the length, then
    on the size of each coordinate, taken as a curve of its own (``Parts``)."""
    import numpy as np  # noqa: PLC0415

    count = range(1, arc.NbPoles() + 1)
    poles = np.array([_coordinates(arc.Pole(i)) for i in count], dtype=float)
    weights = np.array([arc.Weight(i) for i in count], dtype=float)[:, None]
    knots = (
        (np.array([low] * len(count) + [high] * len(count), dtype=float), arc.Degree()),
        (np.zeros(2), 0),
    )
    found = [_net_bounds(poles[:, None], weights, knots)] + [
        _net_bounds(poles[:, None, [axis]], weights, knots) for axis in range(poles.shape[1])
    ]
    return np.array([each[0] for each in found]), np.array([each[2] for each in found])


def _net_bounds(
    poles: Any, weights: Any, knots: tuple[tuple[Any, int], tuple[Any, int]]
) -> tuple[float, ...]:
    """Bounds on ``|S_u|``, ``|S_v|``, ``|S_uu|``, ``|S_uv|`` and ``|S_vv|`` of a B-spline, C1 and not periodic, of
    control points ``poles`` (u by v by coordinate) and ``weights``, with each direction's knots and degree (a curve
    is one column of degree 0 in ``v``). The B-spline holds each derivative's control points in their hull, so the
    largest bounds it. With every weight the same it is the net of the poles, whose steps the bounds take as they
    are. A rational one is ``S = A / w``, and ``Q = S - c`` for the poles' centre ``c`` is ``B / w`` with ``B``'s
    control points ``w_i (P_i - c)``: then ``Q_u = (B_u - w_u Q) / w``, ``Q_uu = (B_uu - 2 w_u Q_u - w_uu Q) / w``
    and ``Q_uv = (B_uv - w_u Q_v - w_v Q_u - w_uv Q) / w``, with ``|Q|`` at most the farthest pole from ``c`` and
    ``w`` at least the least weight, as both are averages of the poles' and the weights by the positive ``N_i w_i``
    and ``N_i``. Floats round each of ``B``'s control points by ``CENTRING`` of its size at most, which can be far
    more than a step between two of them, so each bound on ``B``'s derivatives is raised by what that rounding
    could add to it (``_centring_loss``): a step centring rounds away is never taken as 0."""
    import numpy as np  # noqa: PLC0415

    lowest = float(weights.min())
    if not lowest > 0:
        raise Unbounded("it is a B-spline with a weight that isn't positive")
    (u_knots, u_degree), (v_knots, v_degree) = knots
    if lowest == float(weights.max()):
        net, reach, loss = np.concatenate([poles, np.ones(poles.shape[:-1] + (1,))], axis=-1), 0.0, None
        lowest = 1.0
    else:
        centred = poles - poles.reshape(-1, poles.shape[-1]).mean(axis=0)
        reach = float(_lengths(centred).max())
        net = np.concatenate([centred * weights[..., None], weights[..., None]], axis=-1)
        loss = _centring_loss(net, knots)
    along_u, along_v = _differenced(net, u_knots, u_degree, 0), _differenced(net, v_knots, v_degree, 1)
    found = [
        _largest(along_u),
        _largest(along_v),
        _largest(_differenced(along_u, u_knots[1:-1], u_degree - 1, 0)),
        _largest(_differenced(along_u, v_knots, v_degree, 1)),
        _largest(_differenced(along_v, v_knots[1:-1], v_degree - 1, 1)),
    ]
    (bu, wu), (bv, wv), (buu, wuu), (buv, wuv), (bvv, wvv) = (
        (size + (0.0 if loss is None else loss[number]), weight)
        for number, (size, weight) in enumerate(found)
    )
    su, sv = _outward((bu + wu * reach) / lowest), _outward((bv + wv * reach) / lowest)
    return (
        su,
        sv,
        _outward((buu + 2 * wu * su + wuu * reach) / lowest),
        _outward((buv + wu * sv + wv * su + wuv * reach) / lowest),
        _outward((bvv + 2 * wv * sv + wvv * reach) / lowest),
    )


CENTRING = 2.0**-51
"""How far floats may round each of a rational B-spline's centred control points ``w_i (P_i - c)``, as a fraction of
its length: a subtraction and a product, each by a part in 2^53 at most, with room to spare."""


def _centring_loss(net: Any, knots: tuple[tuple[Any, int], tuple[Any, int]]) -> tuple[float, ...]:
    """Bounds on how much the rounding of a homogeneous ``net``'s centred points, ``CENTRING`` of each one's length
    at most, can add to the largest length of its derivatives' control points, in ``_net_bounds``' order: ``u``,
    ``v``, ``uu``, ``uv`` and ``vv``. A derivative's control point is a step between two of the net's, scaled, so
    the rounding it takes is at most the sum of theirs, scaled the same (``_differenced``, ``summed``)."""
    error = CENTRING * _lengths(net[..., :-1])[..., None]
    (u_knots, u_degree), (v_knots, v_degree) = knots
    along_u = _differenced(error, u_knots, u_degree, 0, summed=True)
    along_v = _differenced(error, v_knots, v_degree, 1, summed=True)
    nets = (
        along_u,
        along_v,
        _differenced(along_u, u_knots[1:-1], u_degree - 1, 0, summed=True),
        _differenced(along_u, v_knots, v_degree, 1, summed=True),
        _differenced(along_v, v_knots[1:-1], v_degree - 1, 1, summed=True),
    )
    return tuple(_outward(float(each.max(initial=0.0))) for each in nets)


def _lengths(points: Any) -> Any:
    """The length of each point, along the last axis, taken without squaring its coordinates, which would round a
    small one to 0 or a large one past the floats' range."""
    import numpy as np  # noqa: PLC0415

    return np.hypot.reduce(np.abs(points), axis=-1)


def _largest(net: Any) -> tuple[float, float]:
    """The largest length of a homogeneous net's points, and the largest size of its weights, 0 for none."""
    import numpy as np  # noqa: PLC0415

    return (
        float(_lengths(net[..., :-1]).max(initial=0.0)),
        float(np.abs(net[..., -1]).max(initial=0.0)),
    )


def _differenced(poles: Any, knots: Any, degree: int, axis: int, *, summed: bool = False) -> Any:
    """The control points of a B-spline's derivative along ``axis``; a span of no width has none, and a B-spline of
    degree 0 none at all, as one that is C1 is constant there. ``summed`` takes the sum of each two poles' sizes in
    place of their step, which bounds how far rounding them can move the step. ``Unbounded`` when floats can't hold
    one: a step between two poles that isn't 0 rounds to 0 or below the floats' least normal size, or one overflows,
    as where its parameters' range is far from the size of its points."""
    import numpy as np  # noqa: PLC0415

    moved = np.moveaxis(poles, axis, 0)
    if degree < 1:
        return np.moveaxis(moved[:0], 0, axis)
    count = len(moved) - 1
    widths = knots[degree + 1 : degree + 1 + count] - knots[1 : 1 + count]
    kept = widths > 0
    steps = (np.abs(moved[1:]) + np.abs(moved[:-1]) if summed else np.diff(moved, axis=0))[kept]
    with np.errstate(all="ignore"):
        scale = (degree / widths[kept]).reshape((-1,) + (1,) * (moved.ndim - 1))
        derived = steps * scale
    lost = (steps != 0) & ~(np.abs(derived) >= np.finfo(float).tiny)
    if lost.any() or not np.isfinite(derived).all():
        raise Unbounded(
            "its parameters' range is too far from its points' size for floats to hold its derivatives' bounds"
        )
    return np.moveaxis(derived, 0, axis)


Parts = Any
"""Bounds on a curve's derivative, a row a span: on its length, then on the size of each coordinate."""


def _constant(first: tuple[float, ...], second: tuple[float, ...]) -> tuple[Any, Parts, Parts]:
    import numpy as np  # noqa: PLC0415

    return np.array([-math.inf, math.inf]), np.array([first]), np.array([second])


def _line(adaptor: Any) -> tuple[Any, Parts, Parts]:
    direction = tuple(abs(each) for each in _coordinates(adaptor.Line().Direction()))
    return _constant((1.0, *direction), (0.0,) * (len(direction) + 1))


def _round(adaptor: Any, radius: float) -> tuple[Any, Parts, Parts]:
    row = (radius,) * (len(_coordinates(adaptor.Value(adaptor.FirstParameter()))) + 1)
    return _constant(row, row)


_CURVES: dict[str, Callable[[Any], tuple[Any, Parts, Parts]]] = {
    "Line": _line,
    "Circle": lambda c: _round(c, c.Circle().Radius()),
    "Ellipse": lambda c: _round(c, c.Ellipse().MajorRadius()),
    "BSplineCurve": _bspline_spans,
}
"""The spans of each kind of curve, and bounds on ``c'`` and ``c''`` on each (``Parts``), by OCCT's parameter: a
line's length, its unit direction's, a circle's and an ellipse's angle, each coordinate at most the radius, one span
of all of it."""


def _curve_spans(adaptor: Any) -> tuple[Any, Parts, Parts]:
    kind = str(adaptor.GetType()).rsplit("_", 1)[-1]
    if kind not in _CURVES:
        raise Unbounded(f"a curve of it is a {kind}, which the bound doesn't follow")
    return _CURVES[kind](adaptor)


def _curve_bounds(adaptor: Any) -> tuple[float, float]:
    """Bounds on ``|c'|`` and ``|c''|`` over the curve's whole interval."""
    _, first, second = _curve_spans(adaptor)
    return float(first[:, 0].max()), float(second[:, 0].max())


def _curving_between(spans: tuple[Any, Parts, Parts], params: Any) -> Any:
    """A bound on the size of each coordinate of ``c''`` between each two consecutive ``params``, increasing: the
    largest of the spans they overlap."""
    import numpy as np  # noqa: PLC0415

    knots, _, second = spans
    last = len(second) - 1
    starts = np.clip(np.searchsorted(knots, params[:-1], side="right") - 1, 0, last)
    ends = np.clip(np.searchsorted(knots, params[1:], side="left") - 1, 0, last)
    return np.array(
        [second[start : max(start, end) + 1, 1:].max(axis=0) for start, end in zip(starts, ends, strict=True)]
    )


def _edge_chords(
    edge: Any, face: Any, found: Any, location: Any, uv: Any
) -> tuple[list[tuple[int, int]], Any]:
    """The chords of one edge's polygon on the face's triangulation, by node from 0, each in the direction the face's
    wire runs it, and the farthest ``η`` any lies from the edge's curve on the face, in ``u`` and in ``v``. The
    polygon must run the curve's whole interval, in order; ``face`` is oriented forward, so the edge's orientation is
    the wire's."""
    import numpy as np  # noqa: PLC0415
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
    spans = _curve_spans(curve)
    if not _within_knots(spans[0], params[0], params[-1]):
        raise Unbounded("an edge's polygon runs past its curve's B-spline's knots")
    along = np.array(params)
    width = np.diff(along)[:, None]
    chord = np.maximum(off[:-1], off[1:]) + _outward(_curving_between(spans, along) * width * width / 8)
    eta = _outward(spans[1][:, 1:].max(axis=0) * gap) + chord.max(axis=0)
    if edge.Orientation() == TopAbs_REVERSED:
        nodes = nodes[::-1]
    return list(zip(nodes, nodes[1:], strict=False)), eta


def _xy(point: Any) -> tuple[float, float]:
    return (point.X(), point.Y())


def _nearer_polygon(
    edge: Any, face: Any, triangulation: tuple[Any, Any], uv: Any, curve: Any
) -> tuple[list[int], list[float], Any]:
    """The nodes, from 0, and parameters of the edge's polygon on the triangulation, with its location, that lies
    nearest its curve on the face, and each node's distance from that curve in ``u`` and in ``v``. A seam has two of each, one each side of
    the face's parameters, and OCCT doesn't give its polygon and its curve by the same orientation, so the nearer is
    taken: the distances are measured either way, and the two sides must take polygons of their own (``_chords``)."""
    from OCP.BRep import BRep_Tool  # noqa: PLC0415
    from OCP.TopoDS import TopoDS  # noqa: PLC0415

    sides = [edge, TopoDS.Edge(edge.Reversed())] if BRep_Tool.IsClosed_s(edge, face) else [edge]
    import numpy as np  # noqa: PLC0415

    candidates: list[tuple[float, list[int], list[float], Any]] = []
    for side in sides:
        polygon = BRep_Tool.PolygonOnTriangulation_s(side, *triangulation)
        if polygon is None or not polygon.HasParameters():
            raise Unbounded("an edge has no polygon with parameters on it")
        nodes = [polygon.Node(i) - 1 for i in range(1, polygon.NbNodes() + 1)]
        params = [polygon.Parameter(i) for i in range(1, polygon.NbNodes() + 1)]
        off = np.abs(uv[nodes] - np.array([_xy(curve.Value(param)) for param in params]).reshape(-1, 2))
        candidates.append((float(np.linalg.norm(off, axis=1).max(initial=0.0)), nodes, params, off))
    _, nodes, params, off = min(candidates, key=lambda each: each[0])
    return nodes, params, off


def _chords(face: Any, found: Any, location: Any, uv: Any) -> tuple[Any, Any]:
    """The keys of the directed chords of all the face's edges' polygons, sorted, and the farthest ``η`` of any, in
    ``u`` and in ``v``. No
    two chords may join the same nodes, either way: a seam's two sides are two polygons."""
    import numpy as np  # noqa: PLC0415
    from OCP.TopAbs import TopAbs_EDGE, TopAbs_FORWARD  # noqa: PLC0415
    from OCP.TopExp import TopExp_Explorer  # noqa: PLC0415
    from OCP.TopoDS import TopoDS  # noqa: PLC0415

    forward = TopoDS.Face(face.Oriented(TopAbs_FORWARD))
    pairs: list[tuple[int, int]] = []
    eta = np.zeros(2)
    edges = TopExp_Explorer(forward, TopAbs_EDGE)
    while edges.More():
        chords, far = _edge_chords(TopoDS.Edge(edges.Current()), forward, found, location, uv)
        pairs.extend(chords)
        eta = np.maximum(eta, far)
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
    mesh = _within_domain(surface, mesh)
    keys, eta = _chords(face, found, location, mesh.uv)
    _trim_within(face, surface)
    if not (len(keys) == len(boundary := _boundary(mesh)) and (keys == boundary).all()):
        raise Unbounded(
            "its triangles' outline, by direction, isn't the polygon of its edges as its wires run them"
        )
    _all_kept(mesh)
    along_u, along_v = surface.stretch(
        float(mesh.uv[:, 1].min()) - eta[1], float(mesh.uv[:, 1].max()) + eta[1]
    )
    trim = along_u * float(eta[0]) + along_v * float(eta[1])
    return _bounded(surface, mesh, reach_mm - trim) + trim


def _within_domain(surface: Surface, mesh: Triangulation) -> Triangulation:
    """``mesh`` with its nodes' parameters moved into those the surface's bounds hold over, such as a B-spline's
    knots' range, a box, so each triangle of parameters lies in it too. A node may lie past it by the rounding of its
    parameters, ``INTERVAL`` of the knots' span at that end at most (``_box``), else the face is ``Unbounded``. The
    bound follows the moved parameters throughout: the node's distance from the surface, and from its edge's curve, is
    measured at them."""
    import numpy as np  # noqa: PLC0415

    low, high, least, most = _box(surface)
    if not ((mesh.uv >= least).all() and (mesh.uv <= most).all()):
        raise Unbounded("its triangulation's parameters run past the range its surface's bounds hold over")
    return Triangulation(mesh.points, np.clip(mesh.uv, low, high), mesh.triangles)


def _box(surface: Surface) -> tuple[Any, Any, Any, Any]:
    """The low and high corners, ``u`` then ``v``, of the parameters the surface's ``domain`` holds, and the least
    and most a parameter may be, past them by its rounding: ``INTERVAL`` of the knots' span at that end (``ends``),
    never absolute, so a surface whose spans are tiny can't be run many of them past its knots."""
    import numpy as np  # noqa: PLC0415

    low_u, high_u, low_v, high_v = surface.domain
    below_u, above_u, below_v, above_v = surface.ends
    low, high = np.array([low_u, low_v]), np.array([high_u, high_v])
    return (
        low,
        high,
        low - INTERVAL * np.array([below_u, below_v]),
        high + INTERVAL * np.array([above_u, above_v]),
    )


def _trim_within(face: Any, surface: Surface) -> None:
    """``Unbounded`` when a curve of an edge on ``face`` runs, anywhere in its interval, past the parameters the
    ``surface``'s domain holds, where the surface's bounds don't: the trim is charged by them between each curve and its
    polygon's chords, whose nodes lie in the domain, so the curve must too, and the domain is a box, so all between
    them does. Each curve is held in a box (``_hull``), which must lie in the domain, or past it by the rounding of its
    parameters at most, as a node may (``_box``)."""
    import numpy as np  # noqa: PLC0415
    from OCP.BRepAdaptor import BRepAdaptor_Curve2d  # noqa: PLC0415
    from OCP.TopAbs import TopAbs_EDGE, TopAbs_FORWARD  # noqa: PLC0415
    from OCP.TopExp import TopExp_Explorer  # noqa: PLC0415
    from OCP.TopoDS import TopoDS  # noqa: PLC0415

    if not np.isfinite(surface.domain).any():
        return
    _, _, least, most = _box(surface)
    forward = TopoDS.Face(face.Oriented(TopAbs_FORWARD))
    edges = TopExp_Explorer(forward, TopAbs_EDGE)
    while edges.More():
        low, high = _hull(BRepAdaptor_Curve2d(TopoDS.Edge(edges.Current()), forward))
        if not ((low >= least).all() and (high <= most).all()):
            raise Unbounded("an edge's curve on it runs past the range its surface's bounds hold over")
        edges.Next()


def _hull(curve: Any) -> tuple[Any, Any]:
    """The low and high corners of a box that holds the curve over its whole interval: a line's ends, a circle's or an
    ellipse's centre less and plus its largest radius, and a B-spline's poles, whose hull holds it, its weights
    positive. Every other kind leaves the face unbounded (``_curve_spans``)."""
    import numpy as np  # noqa: PLC0415

    kind = str(curve.GetType()).rsplit("_", 1)[-1]
    if kind == "Line":
        points = [_xy(curve.Value(curve.FirstParameter())), _xy(curve.Value(curve.LastParameter()))]
    elif kind in ("Circle", "Ellipse"):
        conic = curve.Circle() if kind == "Circle" else curve.Ellipse()
        radius = conic.Radius() if kind == "Circle" else conic.MajorRadius()
        centre = _xy(conic.Location())
        points = [(centre[0] - radius, centre[1] - radius), (centre[0] + radius, centre[1] + radius)]
    elif kind == "BSplineCurve":
        spline = curve.BSpline()
        if not min(spline.Weight(i) for i in range(1, spline.NbPoles() + 1)) > 0:
            raise Unbounded("an edge's curve on it is a B-spline with a weight that isn't positive")
        points = [_xy(spline.Pole(i)) for i in range(1, spline.NbPoles() + 1)]
    else:
        raise Unbounded(f"a curve of it is a {kind}, which the bound doesn't follow")
    held = np.array(points, dtype=float)
    return held.min(axis=0), held.max(axis=0)


def evaluations(face: Any) -> int:
    """The most points OCCT gives the bound of ``face``: none for a surface whose points the bound gives itself, else
    its nodes and three midpoints of each sub-triangle ``DEPTH`` splits could make, ``(4^DEPTH - 1)`` a triangle."""
    from OCP.BRep import BRep_Tool  # noqa: PLC0415
    from OCP.TopLoc import TopLoc_Location  # noqa: PLC0415

    if readback._surface_name(face) not in EVALUATED:
        return 0
    found = BRep_Tool.Triangulation_s(face, TopLoc_Location())
    return 0 if found is None else found.NbNodes() + (4**DEPTH - 1) * found.NbTriangles()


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
    ``print_shapes.references`` gives them. When the bound of all of them could take more than ``MAX_EVALUATIONS``,
    each is unbounded before any is."""
    from OCP.TopAbs import TopAbs_SHELL  # noqa: PLC0415
    from OCP.TopExp import TopExp_Explorer  # noqa: PLC0415

    reach = readback.reach_mm(deflection_mm)
    shells: list[Any] = []
    explorer = TopExp_Explorer(shape, TopAbs_SHELL)
    while explorer.More():
        shells.append(explorer.Current())
        explorer.Next()
    work = sum(evaluations(face) for shell in shells for face in glb.sub_shapes(shell, "Face"))
    if work > MAX_EVALUATIONS:
        past = f"its bound could take {work} surface points from OCCT, past the bound's {MAX_EVALUATIONS}"
        return tuple(past for _ in shells)
    return tuple(shell_doubt(shell, reach) for shell in shells)
