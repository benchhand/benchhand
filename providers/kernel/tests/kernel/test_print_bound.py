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
names before bounding any. The trim is held by direction and whole interval: two filled squares over an annulus's hole
and a disk's polygon over a sliver of its circle are unbounded. And it holds the triangles the files hold: a spike
whose sides the 3MF's decimals drop isn't vouched for."""

from __future__ import annotations

import math
import os
from typing import Any

import pytest
from benchhand_kernel import export, glb, print_bound, rotation
from OCP.BRep import BRep_Tool
from OCP.BRepAdaptor import BRepAdaptor_Curve, BRepAdaptor_Surface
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
    BRepPrimAPI_MakeSphere,
    BRepPrimAPI_MakeTorus,
)
from OCP.gp import gp_Ax2, gp_Dir, gp_Elips, gp_Pnt, gp_Pnt2d, gp_Vec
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
    ],
    ids=["box", "cylinder", "cone", "torus-section", "elliptic-prism"],
)
def test_the_bound_holds_a_plane_a_cylinder_a_cone_a_torus_and_an_extrusion_as_meshed(shape: Any) -> None:
    """Each kind the bound closes for, meshed at its deflection, is held within the reach: their own meshes lie
    0.01 to 0.02 mm off by the bound, against a reach of 0.155 mm."""
    assert doubts(shape) == (None,)


def test_a_face_of_a_kind_the_bound_doesnt_close_for_leaves_its_shell_unvouched_before_any_is_bounded() -> (
    None
):
    """A box whose faces are B-splines: the bound names the first before bounding any, so no time goes on a shell
    it can't clear."""
    shape = BRepBuilderAPI_NurbsConvert(BRepPrimAPI_MakeBox(10.0, 20.0, 30.0).Shape(), True).Shape()
    assert doubts(shape) == (
        "the export's own mesh of the STEP can't be held within reach of it everywhere: face 1 of the STEP's shell "
        "is a BSplineSurface, which the bound doesn't close for",
    )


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
    assert print_bound._bspline_bounds(curve) == pytest.approx((math.sqrt(5), 2.0))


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
