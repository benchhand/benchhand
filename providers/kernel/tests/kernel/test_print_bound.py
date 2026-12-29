# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The bound that holds the export's own mesh of each STEP shell to the shell at every point (``print_bound``,
bhn-iradr). Each case runs in the provider's environment (``task kernel-test -- build123d``) on a real B-rep and the
mesh BRepMesh gives it, which is the mesh the export writes.

The vouch credits a reference only where the bound holds every point of the export's own mesh within reach, so a
pass never rests on a sample. These cases hold it to a triangle whose centre lies within reach while its long
edge's midpoint doesn't, the review's case on a unit sphere; to a node of a fillet's torus, measured on the B-rep,
that sits out past the reach while the centres of its triangles lie within it; to a node of a torus whose reference
lies within its budget, a shell with no face measured on the B-rep, which the sample alone held before; to a mesh
whose triangles fold over in the face's parameters; and to faces whose surface or edges it can't bound, which it
names before bounding any. B-spline surfaces, rational or not, and surfaces of revolution of a B-spline or a circular
profile are held by bounds from their control nets, and a node moved off one is seen; the work is estimated before any,
and a part past it is unbounded at once (bhn-l0vrv). A B-spline whose curvature squares to nothing in floats, and one
whose trim's curves run past its knots, are unbounded, by a part of the knots' end span at most, never an absolute
slack, and so is one whose trim's B-spline curve runs past its own knots. The trim is held by direction and whole interval: two filled squares over an annulus's hole
and a disk's polygon over a sliver of its circle are unbounded. And it holds the triangles the files hold: a spike
whose sides the 3MF's decimals drop isn't vouched for."""

from __future__ import annotations

import math
import os
import re
from typing import Any

import pytest
from benchhand_kernel import export, glb, print_bound, rotation
from OCP.BRep import BRep_Tool
from OCP.BRepAdaptor import BRepAdaptor_Curve, BRepAdaptor_Curve2d, BRepAdaptor_Surface
from OCP.BRepBuilderAPI import (
    BRepBuilderAPI_MakeEdge,
    BRepBuilderAPI_MakeFace,
    BRepBuilderAPI_MakeVertex,
    BRepBuilderAPI_MakeWire,
    BRepBuilderAPI_NurbsConvert,
)
from OCP.BRepExtrema import BRepExtrema_DistShapeShape
from OCP.BRepFilletAPI import BRepFilletAPI_MakeFillet
from OCP.BRepPrimAPI import (
    BRepPrimAPI_MakeBox,
    BRepPrimAPI_MakeCone,
    BRepPrimAPI_MakeCylinder,
    BRepPrimAPI_MakePrism,
    BRepPrimAPI_MakeRevol,
    BRepPrimAPI_MakeSphere,
    BRepPrimAPI_MakeTorus,
)
from OCP.GC import GC_MakeArcOfCircle
from OCP.Geom import Geom_Parabola, Geom_TrimmedCurve
from OCP.Geom2dAdaptor import Geom2dAdaptor_Curve
from OCP.GeomConvert import GeomConvert
from OCP.gp import gp_Ax1, gp_Ax2, gp_Dir, gp_Elips, gp_Parab, gp_Pnt, gp_Pnt2d, gp_Vec
from OCP.TopAbs import TopAbs_EDGE
from OCP.TopExp import TopExp_Explorer
from OCP.TopLoc import TopLoc_Location
from OCP.TopoDS import TopoDS

if os.environ.get("BENCHHAND_KERNEL_SUITE") != "build123d":
    pytest.skip("the print readback runs in the build123d suite", allow_module_level=True)

SPHERE_REACH_MM = 0.155
"""The reach of the review's case: the lamp's, at a 0.05 mm deflection."""


def cylinder(radius: float, height: float) -> Any:
    return BRepPrimAPI_MakeCylinder(gp_Ax2(gp_Pnt(0, 0, 0), gp_Dir(0, 0, 1)), radius, height).Shape()


def filleted_cylinder(diameter: float, fillet: float, height: float = 20.0) -> Any:
    """A cylinder ``diameter`` across and ``height`` high with its top edge rounded by ``fillet``: a torus face whose
    reference mesh lies past its budget, so the readback measures it on the B-rep."""
    solid = cylinder(diameter / 2, height)
    rounded = BRepFilletAPI_MakeFillet(solid)
    for edge in glb.sub_shapes(solid, "Edge"):
        curve = BRepAdaptor_Curve(edge)
        if abs(curve.Value(curve.FirstParameter()).Z() - height) < 1e-9:
            rounded.Add(fillet, edge)
    return rounded.Shape()


def elliptic_prism() -> Any:
    """An ellipse 20 by 10 mm across pushed 15 mm up: its side is a linear extrusion of the ellipse."""
    ellipse = gp_Elips(gp_Ax2(gp_Pnt(0, 0, 0), gp_Dir(0, 0, 1)), 10.0, 5.0)
    wire = BRepBuilderAPI_MakeWire(BRepBuilderAPI_MakeEdge(ellipse).Edge()).Wire()
    return BRepPrimAPI_MakePrism(BRepBuilderAPI_MakeFace(wire).Face(), gp_Vec(0, 0, 15)).Shape()


def nurbs_torus_patch() -> Any:
    """A patch of a torus 60 mm across with a 5 mm tube, a quarter of the tube turned 60 degrees, every face a
    B-spline: the tube's a rational one both ways, as OCCT converts a circle."""
    patch = BRepPrimAPI_MakeTorus(30.0, 5.0, 0.0, math.pi / 2, math.pi / 3).Shape()
    return BRepBuilderAPI_NurbsConvert(patch, True).Shape()


def revolved(profile: Any) -> Any:
    """A ring turned whole about the z axis from the profile in the xz plane bounded by the B-spline ``profile``, from
    ``(20, 0)`` to ``(20, 10)`` and bulging out to ``x = 22``, and the lines back through ``(10, 10)`` and
    ``(10, 0)``: its outer side a surface of revolution of the B-spline."""
    corners = [gp_Pnt(20, 0, 10), gp_Pnt(10, 0, 10), gp_Pnt(10, 0, 0), gp_Pnt(20, 0, 0)]
    wire = BRepBuilderAPI_MakeWire()
    wire.Add(BRepBuilderAPI_MakeEdge(profile).Edge())
    for start, end in zip(corners, corners[1:], strict=False):
        wire.Add(BRepBuilderAPI_MakeEdge(start, end).Edge())
    face = BRepBuilderAPI_MakeFace(wire.Wire(), True).Face()
    return BRepPrimAPI_MakeRevol(face, gp_Ax1(gp_Pnt(0, 0, 0), gp_Dir(0, 0, 1)), 2 * math.pi).Shape()


def parabola_profile() -> Any:
    """A parabola ``x = 22 - t² / 12.5``, ``z = 5 - t``, from ``t = 5`` to ``-5``, as a polynomial B-spline."""
    parabola = Geom_Parabola(gp_Parab(gp_Ax2(gp_Pnt(22, 0, 5), gp_Dir(0, -1, 0), gp_Dir(-1, 0, 0)), 3.125))
    return GeomConvert.CurveToBSplineCurve_s(Geom_TrimmedCurve(parabola, 5.0, -5.0))


def arc_profile() -> Any:
    """A circle's arc through ``(20, 0)``, ``(22, 5)`` and ``(20, 10)``, as a rational B-spline."""
    arc = GC_MakeArcOfCircle(gp_Pnt(20, 0, 0), gp_Pnt(22, 0, 5), gp_Pnt(20, 0, 10)).Value()
    return GeomConvert.CurveToBSplineCurve_s(arc)


def doubts(shape: Any) -> tuple[str | None, ...]:
    """The vouch's doubt of each shell of ``shape``, as the export states it."""
    return tuple(each.doubt for each in export.readback_expected(shape, rotation.IDENTITY).references)


def faces_of(shape: Any, kind: str) -> list[Any]:
    return [
        face
        for face in glb.sub_shapes(shape, "Face")
        if str(BRepAdaptor_Surface(face).GetType()).endswith(kind)
    ]


def inner_node(face: Any) -> tuple[Any, int]:
    """The face's triangulation and a node of it, from 1, on no edge's polygon: moving it opens no crack."""
    location = TopLoc_Location()
    found = BRep_Tool.Triangulation_s(face, location)
    edged: set[int] = set()
    edges = TopExp_Explorer(face, TopAbs_EDGE)
    while edges.More():
        polygon = BRep_Tool.PolygonOnTriangulation_s(TopoDS.Edge(edges.Current()), found, location)
        edged |= {polygon.Node(i) for i in range(1, polygon.NbNodes() + 1)}
        edges.Next()
    inner = sorted(set(range(1, found.NbNodes() + 1)) - edged)
    return found, inner[len(inner) // 3]


def nudged(shape: Any, kind: str, by_mm: float) -> Any:
    """``shape`` meshed as the export meshes it, with one inner node of its first ``kind`` face moved ``by_mm`` along
    the surface's normal, as a mesher that missed its deflection there would leave it. The export keeps a mesh it
    finds, so it writes this one."""
    glb.mesh_shape(shape, glb.deflection_mm(shape))
    face = faces_of(shape, kind)[0]
    found, node = inner_node(face)
    uv = found.UVNode(node)
    point, along_u, along_v = gp_Pnt(), gp_Vec(), gp_Vec()
    BRepAdaptor_Surface(face).D1(uv.X(), uv.Y(), point, along_u, along_v)
    normal = along_u.Crossed(along_v).Normalized().Multiplied(by_mm)
    found.SetNode(node, found.Node(node).Translated(normal))
    return shape


NUDGE_MM = 0.3
"""How far ``nudged`` moves a node off the surface in the cases that read the bound's own statement."""


def densest_deviation_at_nudged_node(face: Any, steps: int = 10) -> float:
    """The largest distance from the face to any point of the triangles at the node ``nudged`` moved, found by
    OCCT's own distance on a barycentric grid of ``steps`` a side: no part of the bound is used."""
    found, node = inner_node(face)
    worst = 0.0
    for index in range(1, found.NbTriangles() + 1):
        corners = found.Triangle(index).Get()
        if node not in corners:
            continue
        first, second, third = (found.Node(each).XYZ() for each in corners)
        for i in range(steps + 1):
            for j in range(steps + 1 - i):
                weighted = first.Multiplied(i / steps).Added(second.Multiplied(j / steps))
                at = gp_Pnt(weighted.Added(third.Multiplied((steps - i - j) / steps)))
                distance = BRepExtrema_DistShapeShape(BRepBuilderAPI_MakeVertex(at).Vertex(), face)
                worst = max(worst, distance.Value())
    return worst


def test_the_reviews_unit_sphere_triangle_cant_clear_the_reach_though_its_centre_lies_within_it() -> None:
    """The triangle ``(0.8, ±0.6, 0)``, ``(1, 0, 0)`` has its corners on a unit sphere and its centre 0.133 mm from
    it, within the 0.155 mm reach, so a check of centres passes it; its long edge's midpoint lies 0.200 mm away. The
    bound follows the triangle's parameters on the sphere, so it can't hold it within the reach, at any split."""
    import numpy as np  # noqa: PLC0415

    (face,) = glb.sub_shapes(BRepPrimAPI_MakeSphere(1.0).Shape(), "Face")
    surface = print_bound.surface_of(face)
    angle = math.atan2(0.6, 0.8)
    triangle = print_bound.Triangulation(
        np.array([(0.8, -0.6, 0.0), (0.8, 0.6, 0.0), (1.0, 0.0, 0.0)]),
        np.array([(-angle, 0.0), (angle, 0.0), (0.0, 0.0)]),
        np.array([(0, 1, 2)]),
    )
    centre = BRepExtrema_DistShapeShape(BRepBuilderAPI_MakeVertex(gp_Pnt(13 / 15, 0.0, 0.0)).Vertex(), face)
    assert centre.Value() == pytest.approx(2 / 15)
    assert centre.Value() < SPHERE_REACH_MM
    with pytest.raises(print_bound.Unbounded, match="lies up to 0.20"):
        print_bound._bounded(surface, triangle, SPHERE_REACH_MM)
    assert print_bound._bounded(surface, triangle, 1.0) >= 0.2


def test_a_node_of_a_torus_measured_on_the_b_rep_past_the_reach_leaves_the_shell_unvouched() -> None:
    """The Ø60 mm cylinder's 1.2 mm fillet is vouched for as meshed. One node of its torus moved 0.3 mm out lies
    past the 0.136 mm reach while its triangles' centres lie within it, so a check of centres and a sample passed it
    (bhn-iradr): the bound sees the node, and the reference isn't vouched for."""
    assert doubts(filleted_cylinder(60.0, 1.2)) == (None,)
    (doubt,) = doubts(nudged(filleted_cylinder(60.0, 1.2), "Torus", 0.3))
    assert doubt is not None
    assert (
        "face 2 (Torus) of the STEP's shell: a triangle of its mesh lies up to 0.300 mm from it by the bound"
        in doubt
    )


def test_a_node_past_the_reach_on_a_shell_with_no_face_measured_on_the_b_rep_leaves_it_unvouched() -> None:
    """A torus 60 mm across with a 5 mm tube: its reference mesh lies within its budget everywhere, so no face is
    measured on the B-rep and the comparison only samples, which passed a node moved 0.2 mm in, past the 0.154 mm
    reach. The bound covers every face whatever its reference, and sees it."""
    assert doubts(BRepPrimAPI_MakeTorus(30.0, 5.0).Shape()) == (None,)
    (doubt,) = doubts(nudged(BRepPrimAPI_MakeTorus(30.0, 5.0).Shape(), "Torus", -0.2))
    assert doubt is not None
    assert "face 1 (Torus) of the STEP's shell: a triangle of its mesh lies up to 0.201 mm from it" in doubt


@pytest.mark.parametrize(
    "shape",
    [
        BRepPrimAPI_MakeBox(10.0, 20.0, 30.0).Shape(),
        cylinder(10.0, 20.0),
        BRepPrimAPI_MakeCone(5.0, 2.0, 10.0).Shape(),
        BRepPrimAPI_MakeTorus(30.0, 1.0, 3.0).Shape(),
        elliptic_prism(),
        BRepBuilderAPI_NurbsConvert(BRepPrimAPI_MakeBox(10.0, 20.0, 30.0).Shape(), True).Shape(),
        nurbs_torus_patch(),
        revolved(parabola_profile()),
        revolved(arc_profile()),
    ],
    ids=[
        "box",
        "cylinder",
        "cone",
        "torus-section",
        "elliptic-prism",
        "bspline-box",
        "rational-bspline-torus-patch",
        "revolved-bspline",
        "revolved-rational-bspline",
    ],
)
def test_the_bound_holds_each_kind_it_closes_for_as_meshed(shape: Any) -> None:
    """Each kind the bound closes for, meshed at its deflection, is held within the reach of 0.155 mm: a plane, a
    cylinder, a cone, a torus, an extrusion, B-spline surfaces, polynomial and rational, and surfaces of revolution
    of a polynomial and a rational B-spline profile (bhn-l0vrv)."""
    assert doubts(shape) == (None,)


@pytest.mark.parametrize(
    ("shape", "kind"),
    [(nurbs_torus_patch(), "BSplineSurface"), (revolved(parabola_profile()), "SurfaceOfRevolution")],
    ids=["rational-bspline", "revolution"],
)
def test_a_node_moved_off_a_b_spline_or_a_revolution_leaves_its_shell_unvouched(
    shape: Any, kind: str
) -> None:
    """A B-spline's and a surface of revolution's own meshes are held within the reach, so a correct file passes;
    one node moved 0.3 mm off the surface, as a mesher that missed its deflection would leave it, lies past the
    reach, and the bound sees it: the shell isn't vouched for, and its file can't pass (bhn-l0vrv).

    The bound it states is held to the deviation measured densely on the B-rep, never to a float: the mesh BRepMesh
    gives, and so the rounded bound, moves with the platform. It is at least the deviation, and past it by no more
    than the second-order term of the finest triangles, which each split cuts to a quarter."""
    assert doubts(shape) == (None,)
    (doubt,) = doubts(nudged(shape, kind, NUDGE_MM))
    assert doubt is not None
    assert f"face 1 ({kind}) of the STEP's shell: a triangle of its mesh lies up to " in doubt
    stated = float(re.search(r"lies up to (\d+\.\d+) mm", doubt)[1])  # type: ignore[index]
    face = faces_of(shape, kind)[0]
    measured = densest_deviation_at_nudged_node(face)
    assert measured == pytest.approx(NUDGE_MM, abs=1e-3)
    coarsest = print_bound.face_bound(face, 1e9)
    printed = 5e-4  # the message prints three decimals
    assert stated + printed >= measured
    assert stated - printed <= measured + coarsest / 4**print_bound.DEPTH


def test_a_face_of_a_kind_the_bound_doesnt_close_for_leaves_its_shell_unvouched_before_any_is_bounded() -> (
    None
):
    """A shell of a square and a surface offset from a B-spline, a kind the bound has no bounds for: it names the
    offset face before it bounds any, so no time goes on a shell it can't clear."""
    from OCP.BRep import BRep_Builder  # noqa: PLC0415
    from OCP.Geom import Geom_OffsetSurface  # noqa: PLC0415
    from OCP.TopoDS import TopoDS_Shell  # noqa: PLC0415

    (round_side,) = faces_of(nurbs_torus_patch(), "BSplineSurface")[:1]
    offset = Geom_OffsetSurface(BRep_Tool.Surface_s(round_side), 1.0)
    shell, builder = TopoDS_Shell(), BRep_Builder()
    builder.MakeShell(shell)
    builder.Add(shell, plane_face(square_wire(0.0, 10.0)))
    builder.Add(shell, BRepBuilderAPI_MakeFace(offset, 0.0, 1.0, 0.0, 1.0, 1e-7).Face())
    glb.mesh_shape(shell, 0.05)
    assert print_bound.doubts(shell, 0.05) == (
        "face 2 of the STEP's shell is a OffsetSurface, which the bound doesn't close for",
    )


def test_a_part_whose_bound_could_take_more_surface_points_than_its_budget_is_unbounded_before_any_work(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The elliptic prism's side is an extrusion whose points OCCT gives, one call a point: the bound counts the
    nodes and every midpoint its splits could take, 63 a triangle, before it bounds any face, and a part past
    ``MAX_EVALUATIONS`` is unbounded at once (bhn-l0vrv)."""
    shape = elliptic_prism()
    glb.mesh_shape(shape, glb.deflection_mm(shape))
    (side,) = faces_of(shape, "SurfaceOfExtrusion")
    found = BRep_Tool.Triangulation_s(side, TopLoc_Location())
    work = found.NbNodes() + 63 * found.NbTriangles()
    assert print_bound.doubts(shape, glb.deflection_mm(shape)) == (None,)
    monkeypatch.setattr(print_bound, "MAX_EVALUATIONS", work - 1)
    assert print_bound.doubts(shape, glb.deflection_mm(shape)) == (
        f"its bound could take {work} surface points from OCCT, past the bound's {work - 1}",
    )


def test_a_node_past_a_b_splines_knots_leaves_its_face_unbounded() -> None:
    """A B-spline's bounds hold over its knots' range only: a node of its triangulation 1 past it, in ``u``, leaves
    the face unbounded, before anything else is measured."""
    shape = BRepBuilderAPI_NurbsConvert(BRepPrimAPI_MakeBox(10.0, 20.0, 30.0).Shape(), True).Shape()
    glb.mesh_shape(shape, glb.deflection_mm(shape))
    face = glb.sub_shapes(shape, "Face")[0]
    found = BRep_Tool.Triangulation_s(face, TopLoc_Location())
    last = BRepAdaptor_Surface(face).BSpline().Bounds()[1]
    found.SetUVNode(1, gp_Pnt2d(last + 1.0, found.UVNode(1).Y()))
    with pytest.raises(print_bound.Unbounded, match="run past the range its surface's bounds hold over"):
        print_bound.face_bound(face, SPHERE_REACH_MM)


def test_a_sphere_with_its_poles_is_unbounded_as_the_parameters_fold_there() -> None:
    """A sphere's poles are degenerate edges, where a triangle's parameters say nothing of its points."""
    (doubt,) = doubts(BRepPrimAPI_MakeSphere(5.0).Shape())
    assert doubt is not None
    assert doubt.endswith(
        "face 1 (Sphere) of the STEP's shell: it has a degenerate edge, such as a pole, or one that isn't same-parameter"
    )


def test_triangles_that_fold_over_in_the_faces_parameters_leave_it_unbounded() -> None:
    """A node's parameters moved across its neighbours fold a triangle over, so the triangles no longer cover the
    face once and nothing holds a point of the face near them."""
    shape = BRepPrimAPI_MakeTorus(30.0, 5.0).Shape()
    glb.mesh_shape(shape, glb.deflection_mm(shape))
    (face,) = glb.sub_shapes(shape, "Face")
    found, node = inner_node(face)
    uv = found.UVNode(node)
    found.SetUVNode(node, gp_Pnt2d(uv.X() + 1.0, uv.Y()))
    (doubt,) = doubts(shape)
    assert doubt is not None
    assert doubt.endswith("its triangles don't all keep one orientation in its parameters")


def test_a_b_splines_derivative_bounds_hold_a_parabola_to_its_own() -> None:
    """A parabola ``(u² / (4 f), u)`` with ``f = 0.25`` from ``u = -1`` to ``1`` as a polynomial B-spline: its
    derivatives' control points give ``|c'| <= √5`` and ``|c''| <= 2``, the curve's own largest."""
    from OCP.Geom2d import Geom2d_Parabola, Geom2d_TrimmedCurve  # noqa: PLC0415
    from OCP.Geom2dConvert import Geom2dConvert  # noqa: PLC0415
    from OCP.gp import gp_Ax22d, gp_Dir2d, gp_Parab2d  # noqa: PLC0415

    parabola = Geom2d_Parabola(gp_Parab2d(gp_Ax22d(gp_Pnt2d(0, 0), gp_Dir2d(1, 0), gp_Dir2d(0, 1)), 0.25))
    curve = Geom2dConvert.CurveToBSplineCurve_s(Geom2d_TrimmedCurve(parabola, -1.0, 1.0))
    assert print_bound._curve_bounds(Geom2dAdaptor_Curve(curve)) == pytest.approx((math.sqrt(5), 2.0))


def test_a_rational_b_splines_derivative_bounds_hold_a_circles_arc() -> None:
    """A quarter of a circle of radius 10 as a rational quadratic B-spline, by OCCT's angle, ``|c'| = |c''| = 10``:
    its poles ``(10, 0)``, ``(10, 10)``, ``(0, 10)`` lie at most ``√500 / 3`` from their centre, its least weight is
    ``√2 / 2``, and the bounds of ``A / w`` from them hold both, ``|c'| <= 20.27`` and ``|c''| <= 39.44`` (bhn-l0vrv)."""
    from OCP.Geom2d import Geom2d_Circle, Geom2d_TrimmedCurve  # noqa: PLC0415
    from OCP.Geom2dConvert import Geom2dConvert  # noqa: PLC0415
    from OCP.gp import gp_Ax2d, gp_Circ2d, gp_Dir2d  # noqa: PLC0415

    circle = Geom2d_Circle(gp_Circ2d(gp_Ax2d(gp_Pnt2d(0, 0), gp_Dir2d(1, 0)), 10.0))
    curve = Geom2dConvert.CurveToBSplineCurve_s(Geom2d_TrimmedCurve(circle, 0.0, math.pi / 2))
    assert curve.IsRational()
    first, second = print_bound._curve_bounds(Geom2dAdaptor_Curve(curve))
    assert (first, second) == pytest.approx((20.274, 39.435), abs=0.001)


def plane_face(outer: Any, *holes: Any) -> Any:
    """A face on the plane ``z = 0`` whose parameters are ``x`` and ``y``, bounded by the wire ``outer``, with each
    wire of ``holes`` cut out."""
    from OCP.BRepBuilderAPI import BRepBuilderAPI_MakeFace  # noqa: PLC0415
    from OCP.gp import gp_Ax3, gp_Pln  # noqa: PLC0415

    plane = gp_Pln(gp_Ax3(gp_Pnt(0, 0, 0), gp_Dir(0, 0, 1), gp_Dir(1, 0, 0)))
    made = BRepBuilderAPI_MakeFace(plane, outer)
    for hole in holes:
        made.Add(hole)
    return made.Face()


def square_wire(low: float, high: float) -> Any:
    """The square from ``(low, low)`` to ``(high, high)`` on ``z = 0``, counterclockwise."""
    from OCP.BRepBuilderAPI import BRepBuilderAPI_MakePolygon  # noqa: PLC0415

    corners = [gp_Pnt(low, low, 0), gp_Pnt(high, low, 0), gp_Pnt(high, high, 0), gp_Pnt(low, high, 0)]
    return BRepBuilderAPI_MakePolygon(*corners, True).Wire()


def meshed_by_hand(face: Any, xy: list[tuple[float, float]], triangles: list[tuple[int, int, int]]) -> Any:
    """``face`` with a triangulation of nodes ``xy`` on ``z = 0``, their own parameters, and ``triangles``, from 0."""
    from OCP.BRep import BRep_Builder  # noqa: PLC0415
    from OCP.Poly import Poly_Triangle, Poly_Triangulation  # noqa: PLC0415

    mesh = Poly_Triangulation(len(xy), len(triangles), True)
    for number, (x, y) in enumerate(xy, start=1):
        mesh.SetNode(number, gp_Pnt(x, y, 0))
        mesh.SetUVNode(number, gp_Pnt2d(x, y))
    for number, (a, b, c) in enumerate(triangles, start=1):
        mesh.SetTriangle(number, Poly_Triangle(a + 1, b + 1, c + 1))
    BRep_Builder().UpdateFace(face, mesh)
    return mesh


def polygon_on(edge: Any, mesh: Any, nodes: list[int], params: list[float]) -> None:
    """Give ``edge`` the polygon of ``nodes``, from 0, at ``params`` of its curve on ``mesh``."""
    from OCP.BRep import BRep_Builder  # noqa: PLC0415
    from OCP.Poly import Poly_PolygonOnTriangulation  # noqa: PLC0415

    polygon = Poly_PolygonOnTriangulation(len(nodes), True)
    for number, (node, param) in enumerate(zip(nodes, params, strict=True), start=1):
        polygon.SetNode(number, node + 1)
        polygon.SetParameter(number, param)
    BRep_Builder().UpdateEdge(edge, polygon, mesh, TopLoc_Location())


def test_two_filled_squares_that_fill_an_annulus_hole_leave_the_face_unbounded() -> None:
    """A 10 mm square with a 0.36 mm square hole, meshed as two counterclockwise filled squares, one on each loop
    (the review's case): each edge's chord is an edge of the triangles used once, at no distance from its curve, but
    the inner square runs the hole's loop the wrong way, so the mesh fills the hole, whose centre lies 0.18 mm from
    the face, past the 0.155 mm reach. The trim is held by direction, and the face is unbounded."""
    from OCP.BRepCheck import BRepCheck_Analyzer  # noqa: PLC0415

    face = plane_face(square_wire(0.0, 10.0), TopoDS.Wire(square_wire(4.82, 5.18).Reversed()))
    assert BRepCheck_Analyzer(face).IsValid()
    xy = [
        (0.0, 0.0),
        (10.0, 0.0),
        (10.0, 10.0),
        (0.0, 10.0),
        (4.82, 4.82),
        (5.18, 4.82),
        (5.18, 5.18),
        (4.82, 5.18),
    ]
    mesh = meshed_by_hand(face, xy, [(0, 1, 2), (0, 2, 3), (4, 5, 6), (4, 6, 7)])
    for edge in glb.sub_shapes(face, "Edge"):
        curve = BRepAdaptor_Curve(edge)
        ends = [curve.Value(curve.FirstParameter()), curve.Value(curve.LastParameter())]
        nodes = [min(range(len(xy)), key=lambda n, at=at: math.dist(xy[n], (at.X(), at.Y()))) for at in ends]
        polygon_on(edge, mesh, nodes, [curve.FirstParameter(), curve.LastParameter()])
    with pytest.raises(print_bound.Unbounded, match="outline"):
        print_bound.face_bound(face, SPHERE_REACH_MM)


def test_an_edge_polygon_over_a_sliver_of_its_circle_leaves_a_disk_unbounded() -> None:
    """A disk of radius 10 mm meshed as one sliver at ``(10, 0)``, its edge's closed polygon running only from 0 to
    0.003 of the circle's 0 to 2π (the review's case): each chord lies within 0.03 mm of the circle at its parameters,
    but almost the whole disk is missing. A polygon must run its curve's whole interval."""
    from OCP.gp import gp_Circ  # noqa: PLC0415

    circle = gp_Circ(gp_Ax2(gp_Pnt(0, 0, 0), gp_Dir(0, 0, 1), gp_Dir(1, 0, 0)), 10.0)
    face = plane_face(BRepBuilderAPI_MakeWire(BRepBuilderAPI_MakeEdge(circle).Edge()).Wire())
    xy = [(10 * math.cos(t), 10 * math.sin(t)) for t in (0.0, 0.001, 0.002)]
    mesh = meshed_by_hand(face, xy, [(0, 1, 2)])
    (edge,) = glb.sub_shapes(face, "Edge")
    polygon_on(edge, mesh, [0, 1, 2, 0], [0.0, 0.001, 0.002, 0.003])
    with pytest.raises(print_bound.Unbounded, match="whole interval"):
        print_bound.face_bound(face, SPHERE_REACH_MM)


def bspline_patch(columns: list[tuple[float, float]], span: float) -> Any:
    """The B-spline surface quadratic in ``u``, over 0 to ``span``, and linear in ``v``, over 0 to 1, whose poles are
    ``(x, v, z)`` for each ``(x, z)`` of ``columns`` and ``v`` 0 and 1: one Bezier patch."""
    return bspline_net([[(x, 0.0, z), (x, 1.0, z)] for x, z in columns], span, 1.0)


def bspline_net(rows: list[list[tuple[float, float, float]]], u_span: float, v_span: float) -> Any:
    """The B-spline surface quadratic in ``u``, over 0 to ``u_span``, and linear in ``v``, over 0 to ``v_span``, whose
    poles are ``rows``, three of two each, every weight 1: one Bezier patch."""
    from OCP.Geom import Geom_BSplineSurface  # noqa: PLC0415
    from OCP.OCP.collections import Array1_double, Array1_int, Array2_gp_Pnt  # noqa: PLC0415

    poles = Array2_gp_Pnt(1, len(rows), 1, 2)
    for row, pair in enumerate(rows, start=1):
        for column, point in enumerate(pair, start=1):
            poles.SetValue(row, column, gp_Pnt(*point))

    def array(kind: Any, values: list[Any]) -> Any:
        made = kind(1, len(values))
        for number, value in enumerate(values, start=1):
            made.SetValue(number, value)
        return made

    return Geom_BSplineSurface(
        poles,
        array(Array1_double, [0.0, u_span]),
        array(Array1_double, [0.0, v_span]),
        array(Array1_int, [3, 3]),
        array(Array1_int, [2, 2]),
        2,
        1,
    )


def meshed_on(face: Any, uv: list[tuple[float, float]], triangles: list[tuple[int, int, int]]) -> None:
    """``face`` with a triangulation of nodes at parameters ``uv``, each at its surface's point there, and
    ``triangles``, from 0; each edge's polygon joins the nodes nearest its curve's ends, each moved into the nodes'
    box, at the ends of its interval."""
    from OCP.BRepAdaptor import BRepAdaptor_Curve2d  # noqa: PLC0415

    mesh = meshed_by_hand(face, uv, triangles)
    surface = BRepAdaptor_Surface(face)
    for number, (u, v) in enumerate(uv, start=1):
        mesh.SetNode(number, surface.Value(u, v))
    low = [min(each[axis] for each in uv) for axis in (0, 1)]
    high = [max(each[axis] for each in uv) for axis in (0, 1)]
    for edge in glb.sub_shapes(face, "Edge"):
        curve = BRepAdaptor_Curve2d(TopoDS.Edge(edge), face)
        ends = [curve.FirstParameter(), curve.LastParameter()]
        nodes = []
        for end in ends:
            at = [
                min(max(value, low[axis]), high[axis]) for axis, value in enumerate(curve.Value(end).Coord())
            ]
            nodes.append(min(range(len(uv)), key=lambda n, at=at: math.dist(uv[n], at)))
        polygon_on(edge, mesh, nodes, ends)


def test_a_b_spline_whose_curvature_squares_to_nothing_in_floats_leaves_its_face_unbounded() -> None:
    """The quadratic patch ``S(u, v) = (10 t, v, 2 t²)``, ``t = u / 1e83``, meshed as two triangles joining its four
    corners (the review's case): ``|S_uu| = 4e-166``, whose square underflows to 0 in floats, though its curving term
    over the patch is 0.5 mm, and its middle lies 0.49 mm from the mesh, past the 0.155 mm reach. The derivatives'
    sizes are taken without squaring them, and the face is unbounded."""
    face = BRepBuilderAPI_MakeFace(bspline_patch([(0.0, 0.0), (5.0, 0.0), (10.0, 2.0)], 1e83), 1e-7).Face()
    meshed_on(face, [(0.0, 0.0), (1e83, 0.0), (1e83, 1.0), (0.0, 1.0)], [(0, 1, 2), (0, 2, 3)])
    with pytest.raises(print_bound.Unbounded, match="lies up to 0.50"):
        print_bound.face_bound(face, SPHERE_REACH_MM)


def test_a_trim_whose_curves_run_past_a_b_splines_knots_leaves_its_face_unbounded() -> None:
    """The patch ``S(u, v) = (0.001 u, v, 0.001 u²)`` with knots over ``[0, 1]²``, trimmed by curves around ``[0,
    21] × [0, 1]`` and meshed only over ``[0, 1]²`` (the review's case), each edge's polygon over its curve's whole
    interval: the bounds on its derivatives, which hold over the knots, charged the trim 0.045 mm, though past them
    the surface rises to 0.441 mm and the mesh ends at 0.001 mm. The trim's curves must lie where the bounds hold, and
    the face is unbounded."""
    surface = bspline_patch([(0.0, 0.0), (0.0005, 0.0), (0.001, 0.001)], 1.0)
    face = BRepBuilderAPI_MakeFace(surface, 0.0, 21.0, 0.0, 1.0, 1e-7).Face()
    meshed_on(face, [(0.0, 0.0), (1.0, 0.0), (1.0, 1.0), (0.0, 1.0)], [(0, 1, 2), (0, 2, 3)])
    with pytest.raises(
        print_bound.Unbounded, match="curve on it runs past the range its surface's bounds hold"
    ):
        print_bound.face_bound(face, SPHERE_REACH_MM)


CENTRED_SPAN, CENTRED_FAR = 2e155, 2.0**58
"""The review's knot domain ``[0, U] × [0, M]`` of a net whose centring rounds away a step its bound needs."""


def centred_away() -> list[list[tuple[float, float, float]]]:
    """The review's net: ``x`` poles 0, 5 and 10 in both columns, ``(y, z)`` of ``(0, [0, 2, 0])`` in the first and
    ``(M, M)`` in the second. Its poles' centre lies about ``M / 2`` from the first column's ``z``, where floats
    step by 32, so centring the poles makes the first column's three ``z`` the same."""
    first = [(x, 0.0, z) for x, z in ((0.0, 0.0), (5.0, 2.0), (10.0, 0.0))]
    return [[pole, (pole[0], CENTRED_FAR, CENTRED_FAR)] for pole in first]


def test_a_b_splines_bound_takes_its_steps_before_centring_could_round_them_away() -> None:
    """The review's net over ``[0, U] × [0, M]``, ``U = 2e155``, ``M = 2^58``, every weight 1, meshed as two
    triangles joining the corners of ``[0, U] × [0, 1]``: its middle lies about 0.707 mm from the mesh. Centring its
    poles made the first column's ``z`` the same, so its curving came to 0 and the mesh cleared the reach. Its
    steps are taken from its own poles, and its curving, ``8 / U²``, is below the floats' least normal size, so the
    face is unbounded."""
    import numpy as np  # noqa: PLC0415

    poles = np.array(centred_away())
    knots = ((np.array([0.0] * 3 + [CENTRED_SPAN] * 3), 2), (np.array([0.0] * 2 + [CENTRED_FAR] * 2), 1))
    with pytest.raises(print_bound.Unbounded, match="too far from its points' size"):
        print_bound._net_bounds(poles, np.ones(poles.shape[:2]), knots)
    face = BRepBuilderAPI_MakeFace(bspline_net(centred_away(), CENTRED_SPAN, CENTRED_FAR), 1e-7).Face()
    with pytest.raises(print_bound.Unbounded, match="too far from its points' size"):
        surface = print_bound.surface_of(face)
        uv = np.array([(0.0, 0.0), (CENTRED_SPAN, 0.0), (CENTRED_SPAN, 1.0), (0.0, 1.0)])
        mesh = print_bound.Triangulation(surface.at(uv), uv, np.array([(0, 1, 2), (0, 2, 3)]))
        print_bound._bounded(surface, mesh, SPHERE_REACH_MM)


def test_a_rational_b_splines_bound_holds_what_centring_its_poles_rounds_away() -> None:
    """The review's net over ``[0, 1]²``, its first column's weights 1 and its second's 2: at ``v = 0`` it is its
    first column's parabola, whose ``|S_uu|`` is 8. Centring its poles rounds the first column's ``z`` to one, as
    in the case above, and the bound on ``|S_uu|`` came to 0; the rounding centring makes is now part of it."""
    import numpy as np  # noqa: PLC0415

    poles = np.array(centred_away())
    weights = np.array([[1.0, 2.0]] * 3)
    knots = ((np.array([0.0] * 3 + [1.0] * 3), 2), (np.array([0.0] * 2 + [1.0] * 2), 1))
    assert print_bound._net_bounds(poles, weights, knots)[2] >= 8.0


TINY_SPAN = 4e-11
"""The review's knot span ``h``, small enough that a trim many spans past it lies within ``INTERVAL`` of 1."""


def test_a_trim_many_tiny_spans_past_a_b_splines_knots_leaves_its_face_unbounded() -> None:
    """The same patch with knots over ``[0, h] × [0, 1]``, ``h = 4e-11``, trimmed by curves around ``[0, 21 h] × [0,
    1]`` and meshed only over ``[0, h] × [0, 1]`` (the review's case): the trim's 20 h past the knots lay within the
    rounding slack of 1e-9, though past them the surface rises to 0.441 mm and the mesh ends at 0.001 mm. The slack is a
    part of the knots' end span, and the face is unbounded."""
    h = TINY_SPAN
    surface = bspline_patch([(0.0, 0.0), (0.0005, 0.0), (0.001, 0.001)], h)
    face = BRepBuilderAPI_MakeFace(surface, 0.0, 21 * h, 0.0, 1.0, 1e-7).Face()
    meshed_on(face, [(0.0, 0.0), (h, 0.0), (h, 1.0), (0.0, 1.0)], [(0, 1, 2), (0, 2, 3)])
    reach = max(
        BRepAdaptor_Curve2d(TopoDS.Edge(edge), face).Value(end).X()
        for edge in glb.sub_shapes(face, "Edge")
        for end in (
            BRepAdaptor_Curve2d(TopoDS.Edge(edge), face).FirstParameter(),
            BRepAdaptor_Curve2d(TopoDS.Edge(edge), face).LastParameter(),
        )
    )
    assert reach == pytest.approx(21 * h)
    assert surface.Value(21 * h, 0.0).Z() == pytest.approx(0.441)
    with pytest.raises(
        print_bound.Unbounded, match="curve on it runs past the range its surface's bounds hold"
    ):
        print_bound.face_bound(face, SPHERE_REACH_MM)


def extrapolated_side(h: float, past: float) -> Any:
    """The curve ``u = 0.5 - 0.3 g(t)``, ``v = t / T``, ``t = s / h``, with ``g(t) = t⁸ / 56 - T⁷ t / 56`` and ``T = (h
    + past) / h``, a B-spline of degree 8 with knots ``[0, h]``, of the polynomial's Bezier poles over ``t`` in ``[0,
    1]``: ``g'' = t⁶`` is at most 1 there, and ``g`` is 0 at both ends of ``[0, T]``."""
    from OCP.Geom2d import Geom2d_BSplineCurve  # noqa: PLC0415
    from OCP.OCP.collections import Array1_double, Array1_gp_Pnt2d, Array1_int  # noqa: PLC0415

    degree, whole = 8, (h + past) / h
    power = {1: -(whole**7) / 56, 8: 1 / 56}
    poles = Array1_gp_Pnt2d(1, degree + 1)
    for k in range(degree + 1):
        g = sum(math.comb(k, j) / math.comb(degree, j) * a for j, a in power.items() if j <= k)
        poles.SetValue(k + 1, gp_Pnt2d(0.5 - 0.3 * g, k / degree / whole))
    knots, mults = Array1_double(1, 2), Array1_int(1, 2)
    for number, knot in enumerate((0.0, h), start=1):
        knots.SetValue(number, knot)
        mults.SetValue(number, degree + 1)
    return Geom2d_BSplineCurve(poles, knots, mults, degree)


def test_a_trim_curve_run_past_its_own_knots_leaves_its_face_unbounded() -> None:
    """The flat patch ``S(u, v) = (u, v, 0)`` over ``[0, 1]²``, meshed over ``[0, 0.5] × [0, 1]``, whose right side's
    curve has knots ``[0, h]``, ``h = 1.2e-9``, and runs to ``h + 0.95e-9``, within the rounding slack of 1e-9 (after
    the review's case, whose 4e-11 span OCCT won't split into a Bezier curve): its poles and its ends lie in the
    patch, but past its knots it reaches ``u = 0.870``, 0.370 mm from the mesh, which its derivatives over its own
    knots charged 0.120 mm, within the 0.155 mm reach. A curve must run within its own knots, by a part of its end
    span, and the face is unbounded."""
    from OCP.BRepLib import BRepLib  # noqa: PLC0415
    from OCP.Geom2d import Geom2d_Line  # noqa: PLC0415
    from OCP.gp import gp_Dir2d  # noqa: PLC0415

    h, past = 1.2e-9, 0.95e-9
    surface = bspline_patch([(0.0, 0.0), (0.5, 0.0), (1.0, 0.0)], 1.0)
    side = extrapolated_side(h, past)
    assert side.Value(1.3312 * h).X() == pytest.approx(0.8698, abs=1e-4)
    assert all(0.5 <= side.Pole(i).X() <= 1.0 for i in range(1, side.NbPoles() + 1))
    corners = [(0.0, 0.0), (0.5, 0.0), (0.5, 1.0), (0.0, 1.0)]
    vertices = [BRepBuilderAPI_MakeVertex(gp_Pnt(u, v, 0.0)).Vertex() for u, v in corners]

    def segment(a: int, b: int) -> Any:
        (ua, va), (ub, vb) = corners[a], corners[b]
        line = Geom2d_Line(gp_Pnt2d(ua, va), gp_Dir2d(ub - ua, vb - va))
        return BRepBuilderAPI_MakeEdge(line, surface, vertices[a], vertices[b]).Edge()

    edges = [segment(a, b) for a, b in ((0, 1), (2, 3), (3, 0))]
    right = BRepBuilderAPI_MakeEdge(side, surface, vertices[1], vertices[2], 0.0, h + past).Edge()
    face = BRepBuilderAPI_MakeFace(
        surface, BRepBuilderAPI_MakeWire(edges[0], right, *edges[1:]).Wire()
    ).Face()
    BRepLib.BuildCurves3d_s(face)
    curve = BRepAdaptor_Curve2d(TopoDS.Edge(glb.sub_shapes(face, "Edge")[1]), face)
    assert (curve.FirstParameter(), curve.LastParameter()) == (0.0, h + past)
    meshed_on(face, corners, [(0, 1, 2), (0, 2, 3)])
    with pytest.raises(print_bound.Unbounded, match="runs past its B-spline's knots"):
        print_bound.face_bound(face, SPHERE_REACH_MM)


def spiked_pocket(height: float) -> Any:
    """A 10 by 10 by 5 mm block with a 2 mm deep pocket, and on its floor a tetrahedral spike ``height`` tall whose
    three base corners lie within one cell of the 3MF's six decimals, each side one planar triangle."""
    from OCP.BRep import BRep_Builder  # noqa: PLC0415
    from OCP.BRepAlgoAPI import BRepAlgoAPI_Cut, BRepAlgoAPI_Fuse  # noqa: PLC0415
    from OCP.BRepBuilderAPI import BRepBuilderAPI_MakeSolid  # noqa: PLC0415
    from OCP.TopoDS import TopoDS_Shell  # noqa: PLC0415

    low, side = 4.9999996, 8e-7
    corners = [
        (low, low, 3.0),
        (low + side, low, 3.0),
        (low, low + side, 3.0),
        (low + side / 3, low + side / 3, 3.0 + height),
    ]
    vertices = [BRepBuilderAPI_MakeVertex(gp_Pnt(*corner)).Vertex() for corner in corners]
    edges = {
        (a, b): BRepBuilderAPI_MakeEdge(vertices[a], vertices[b]).Edge()
        for a, b in ((0, 1), (0, 2), (0, 3), (1, 2), (1, 3), (2, 3))
    }
    shell, builder = TopoDS_Shell(), BRep_Builder()
    builder.MakeShell(shell)
    for a, b, c in ((0, 2, 1), (0, 1, 3), (1, 2, 3), (2, 0, 3)):
        sides = [edges[min(p, q), max(p, q)] for p, q in ((a, b), (b, c), (c, a))]
        builder.Add(shell, BRepBuilderAPI_MakeFace(BRepBuilderAPI_MakeWire(*sides).Wire(), True).Face())
    block = BRepAlgoAPI_Cut(
        BRepPrimAPI_MakeBox(10.0, 10.0, 5.0).Shape(),
        BRepPrimAPI_MakeBox(gp_Pnt(2, 2, 3), 6.0, 6.0, 3.0).Shape(),
    ).Shape()
    return BRepAlgoAPI_Fuse(block, BRepBuilderAPI_MakeSolid(shell).Solid()).Shape()


def test_a_spike_whose_triangles_the_files_drop_leaves_its_shell_unvouched() -> None:
    """A 0.075 mm spike on a pocket's floor whose base corners the 3MF's six decimals merge (the review's case): the
    export leaves out its three sides, so the files miss its tip, 0.075 mm past the floor, beyond the 0.028 mm reach,
    while the sides' centres lie 0.025 mm above it, so the sample passed the shell. The bound holds the triangles the
    files hold, and a face that loses one isn't vouched for."""
    from OCP.BRepCheck import BRepCheck_Analyzer  # noqa: PLC0415

    shape = spiked_pocket(0.075)
    assert BRepCheck_Analyzer(shape).IsValid()
    kept = len(export.tessellate(shape)[1])
    assert kept < sum(len(each[1]) for each in glb.face_meshes(shape) if each is not None)
    (doubt,) = doubts(shape)
    assert doubt is not None
    assert "the export's six decimals merge two corners of a triangle of its mesh" in doubt
