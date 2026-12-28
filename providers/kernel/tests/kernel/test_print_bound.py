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
names before bounding any."""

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
