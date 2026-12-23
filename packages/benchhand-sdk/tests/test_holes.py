# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The hole helper (spec 016, FR-043): ``holes`` reads the bores of a shape the same way in both kernels.

The cases are the prototype's ``test_holes.py`` geometry (opposed blind bores, a clevis bore across its slot, a
through bore, a counterbore, a split channel and a seam-split bore, lead-ins and a rounded mouth, a drill point, a ball
end and a corner radius, a boss that is no hole) built on raw OCCT shapes, each with its exact expected holes, as its
``tests/fixtures/<kernel>/hole_case.py`` builds them. A bore whose rim is no full circle perpendicular to its axis is
refused.
They need OCP, so they run in a kernel environment: ``task kernel-test -- cadquery|build123d
packages/benchhand-sdk/tests/test_holes.py``. The workspace environment, which holds no kernel, skips this module.

The base is a block of 40 x 30 x 20 mm with a corner at the origin.
"""

# OCP, CadQuery and build123d come from the kernel environment the code runs in; the workspace one holds none.
# pyright: reportMissingImports=false

from __future__ import annotations

import math
import os
from typing import Any

import pytest

SUITE = os.environ.get("BENCHHAND_KERNEL_SUITE", "")
if SUITE not in ("cadquery", "build123d"):
    pytest.skip("needs a kernel: run it with task kernel-test -- cadquery|build123d", allow_module_level=True)

from benchhand_sdk import HoleError, _occ, holes  # noqa: E402
from OCP.BRepAdaptor import BRepAdaptor_Curve  # noqa: E402
from OCP.BRepAlgoAPI import BRepAlgoAPI_Common, BRepAlgoAPI_Cut, BRepAlgoAPI_Fuse  # noqa: E402
from OCP.BRepFilletAPI import BRepFilletAPI_MakeFillet  # noqa: E402
from OCP.BRepPrimAPI import (  # noqa: E402
    BRepPrimAPI_MakeBox,
    BRepPrimAPI_MakeCone,
    BRepPrimAPI_MakeCylinder,
    BRepPrimAPI_MakeSphere,
)
from OCP.GeomAbs import GeomAbs_Circle  # noqa: E402
from OCP.gp import gp_Ax2, gp_Dir, gp_Pnt  # noqa: E402

DOWN = [0.0, 0.0, -1.0]
UP = [0.0, 0.0, 1.0]


def box(low: tuple[float, float, float], high: tuple[float, float, float]) -> Any:
    return BRepPrimAPI_MakeBox(gp_Pnt(*low), gp_Pnt(*high)).Shape()


def cylinder(
    origin: tuple[float, float, float], axis: tuple[float, float, float], radius: float, height: float
) -> Any:
    return BRepPrimAPI_MakeCylinder(gp_Ax2(gp_Pnt(*origin), gp_Dir(*axis)), radius, height).Shape()


def cut(shape: Any, *tools: Any) -> Any:
    for tool in tools:
        shape = BRepAlgoAPI_Cut(shape, tool).Shape()
    return shape


def hole(n: int, **fields: Any) -> dict[str, Any]:
    return {"id": f"H{n}", **fields}


BLOCK = box((0, 0, 0), (40, 30, 20))
X, Y = 20.0, 15.0  # the prototype fixture's bores run along z on (X, Y)


def drill(diameter: float, z0: float, z1: float) -> Any:
    return cylinder((X, Y, z0), (0, 0, 1), diameter / 2, z1 - z0)


def along_x(diameter: float, x0: float, x1: float, z: float) -> Any:
    return cylinder((x0, Y, z), (1, 0, 0), diameter / 2, x1 - x0)


def cone(r0: float, r1: float, z0: float, z1: float) -> Any:
    return BRepPrimAPI_MakeCone(gp_Ax2(gp_Pnt(X, Y, z0), gp_Dir(0, 0, 1)), r0, r1, z1 - z0).Shape()


def lead_in(degrees: float, length: float) -> Any:
    """A 4 mm through bore whose top ``length`` mm widens at ``degrees`` half-angle."""
    z0 = 20 - length
    return cut(BLOCK, drill(4, -1, 21), cone(2, 2 + (21 - z0) * math.tan(math.radians(degrees)), z0, 21))


def round_rim(shape: Any, z: float, r: float, radius: float) -> Any:
    """``shape`` with every circular edge of radius ``r`` at height ``z`` filleted by ``radius``."""
    fillet = BRepFilletAPI_MakeFillet(shape)
    for item in _occ.subshapes(shape, "EDGE"):
        edge = _occ.downcast(item, "EDGE")
        curve = BRepAdaptor_Curve(edge)
        if (
            curve.GetType() == GeomAbs_Circle
            and abs(curve.Circle().Radius() - r) < 1e-6
            and abs(curve.Value(curve.FirstParameter()).Z() - z) < 1e-6
        ):
            fillet.Add(radius, edge)
    return fillet.Shape()


def half_bore(diameter: float, x0: float) -> Any:
    """The half of a through bore of ``diameter`` on x0 <= x <= x0 + 20, as its own cutting tool."""
    return BRepAlgoAPI_Common(drill(diameter, -1, 21), box((x0, 0, -2), (x0 + 20, 30, 22))).Shape()


def test_a_through_bore_is_entered_from_the_end_its_canonical_axis_leaves() -> None:
    part = cut(BLOCK, cylinder((20, 15, -1), (0, 0, 1), 2, 22))
    assert holes.holes(part) == [
        hole(1, diameter_mm=4.0, axis=DOWN, position=[20.0, 15.0, 20.0], depth_mm=20.0, through=True)
    ]


def test_a_blind_bore_is_entered_at_its_open_end() -> None:
    from_below = cut(BLOCK, cylinder((20, 15, 0), (0, 0, 1), 2, 5))
    from_above = cut(BLOCK, cylinder((20, 15, 20), (0, 0, -1), 2, 5))
    assert holes.holes(from_below) == [
        hole(1, diameter_mm=4.0, axis=UP, position=[20.0, 15.0, 0.0], depth_mm=5.0, through=False)
    ]
    assert holes.holes(from_above) == [
        hole(1, diameter_mm=4.0, axis=DOWN, position=[20.0, 15.0, 20.0], depth_mm=5.0, through=False)
    ]


def test_two_blind_bores_from_opposite_faces_stay_two_bores() -> None:
    part = cut(BLOCK, cylinder((20, 15, 0), (0, 0, 1), 2, 5), cylinder((20, 15, 20), (0, 0, -1), 2, 5))
    assert holes.holes(part) == [
        hole(1, diameter_mm=4.0, axis=UP, position=[20.0, 15.0, 0.0], depth_mm=5.0, through=False),
        hole(2, diameter_mm=4.0, axis=DOWN, position=[20.0, 15.0, 20.0], depth_mm=5.0, through=False),
    ]


def test_a_bore_across_a_slot_is_one_bore() -> None:
    slot = box((15, -1, 8), (25, 31, 21))
    part = cut(BLOCK, slot, cylinder((40, 15, 12), (-1, 0, 0), 2, 40))
    assert holes.holes(part) == [
        hole(
            1,
            diameter_mm=4.0,
            axis=[-1.0, 0.0, 0.0],
            position=[40.0, 15.0, 12.0],
            depth_mm=40.0,
            through=True,
        )
    ]


def test_a_counterbore_is_a_through_bore_and_a_blind_bore_down_to_its_shoulder() -> None:
    part = cut(BLOCK, cylinder((20, 15, -1), (0, 0, 1), 1.5, 22), cylinder((20, 15, 17), (0, 0, 1), 3, 4))
    assert holes.holes(part) == [
        hole(1, diameter_mm=3.0, axis=DOWN, position=[20.0, 15.0, 17.0], depth_mm=17.0, through=True),
        hole(2, diameter_mm=6.0, axis=DOWN, position=[20.0, 15.0, 20.0], depth_mm=3.0, through=False),
    ]


def test_a_cross_bore_leaves_both_bores_through() -> None:
    part = cut(BLOCK, cylinder((20, 15, -1), (0, 0, 1), 2, 22), cylinder((-1, 15, 10), (1, 0, 0), 2, 42))
    assert holes.holes(part) == [
        hole(1, diameter_mm=4.0, axis=DOWN, position=[20.0, 15.0, 20.0], depth_mm=20.0, through=True),
        hole(
            2,
            diameter_mm=4.0,
            axis=[-1.0, 0.0, 0.0],
            position=[40.0, 15.0, 10.0],
            depth_mm=40.0,
            through=True,
        ),
    ]


def test_a_floor_beside_a_side_slot_closes_the_bore() -> None:
    # A 4 mm bore up from z = 0 to a flat floor at z = 20 in a 30 mm block, and a side slot at z = 16 to 18 from the
    # bore out through x = 40, across the seam of the wall. The slot's edges lie on the wall away from the floor, so
    # they decide nothing about it: the floor closes the bore.
    part = cut(box((0, 0, 0), (40, 30, 30)), drill(4, -1, 20), box((19, 14, 16), (41, 16, 18)))
    assert holes.holes(part) == [
        hole(1, diameter_mm=4.0, axis=UP, position=[20.0, 15.0, 0.0], depth_mm=20.0, through=False)
    ]


def test_a_t_junction_refuses_the_whole_call() -> None:
    # A 3 mm bore down from the top that ends in a 4 mm cross bore has a saddle rim, so the call returns nothing,
    # not even the cross bore or the square 4 mm bore beside them.
    part = cut(
        BLOCK,
        cylinder((-1, 15, 10), (1, 0, 0), 2, 42),
        cylinder((20, 15, 10), (0, 0, 1), 1.5, 11),
        cylinder((35, 25, -1), (0, 0, 1), 2, 22),
    )
    with pytest.raises(
        HoleError, match=r"the 3 mm bore along \(0, 0, 1\) through .*: the rim of its end toward"
    ):
        holes.holes(part)


def test_a_bore_through_a_larger_cross_bore_is_refused() -> None:
    # A 3 mm bore through an 8 mm cross bore stops on the cross bore's wall on both sides, so its inner ends' rims are
    # saddles. They are not in a plane, so they can't settle whether the two halves join, and the call is refused.
    part = cut(BLOCK, cylinder((-1, 15, 10), (1, 0, 0), 4, 42), cylinder((20, 15, -1), (0, 0, 1), 1.5, 22))
    with pytest.raises(
        HoleError, match=r"the 3 mm bore along \(0, 0, 1\) through .*: the rim of its end toward"
    ):
        holes.holes(part)


def test_a_split_channel_is_no_hole_while_a_seam_split_bore_is_one() -> None:
    # A 6 mm half-round channel along the top edge, cut as two 20 mm pieces end to end; a 1.6 mm through bore cut as
    # two half-bores side by side.
    channel = cut(cut(BLOCK, along_x(6, -1, 20, 20)), along_x(6, 20, 41, 20))
    seam_split = cut(cut(BLOCK, half_bore(1.6, 0)), half_bore(1.6, 20))
    assert holes.holes(channel) == []
    assert holes.holes(seam_split) == [
        hole(1, diameter_mm=1.6, axis=DOWN, position=[20.0, 15.0, 20.0], depth_mm=20.0, through=True)
    ]


def test_a_slice_whose_angular_span_is_nan_is_still_a_run() -> None:
    # The run test skips a slice only when its walls' angular spans sum to less than a full turn, so a NaN span, for
    # which no comparison holds, keeps the slice.
    span = holes._Span(
        0.0, 1.0, holes._Wall(None, (0.0, 0.0, 0.0), (0.0, 0.0, 1.0), 1.0, float("nan"), (0.0, 1.0))
    )
    assert [(r.low, r.high, r.spans) for r in holes._runs([span])] == [(0.0, 1.0, [span])]


@pytest.mark.parametrize(
    ("mouth", "entry"),
    [
        (lambda: lead_in(15, 3), 17.0),  # 3 mm at 15 degrees
        (lambda: lead_in(3, 2), 18.0),  # 2 mm at 3 degrees
        (lambda: round_rim(cut(BLOCK, drill(4, -1, 21)), 20, 2, 1), 19.0),  # an r1 round
    ],
    ids=["lead_in_15", "lead_in_3", "rounded_mouth"],
)
def test_a_lead_in_of_any_angle_or_a_round_opens_the_end(mouth: Any, entry: float) -> None:
    assert holes.holes(mouth()) == [
        hole(1, diameter_mm=4.0, axis=DOWN, position=[20.0, 15.0, entry], depth_mm=entry, through=True)
    ]


@pytest.mark.parametrize(
    ("end", "diameter", "depth"),
    [
        (lambda: cut(BLOCK, drill(4, 12, 21), cone(0, 2, 12 - 2 / math.tan(math.radians(59)), 12)), 4.0, 8.0),
        (lambda: cut(BLOCK, drill(4, 12, 21), BRepPrimAPI_MakeSphere(gp_Pnt(X, Y, 12), 2).Shape()), 4.0, 8.0),
        (lambda: round_rim(cut(BLOCK, drill(6, 12, 21)), 12, 3, 1), 6.0, 7.0),
    ],
    ids=["drill_point", "ball_end", "corner_radius"],
)
def test_a_drill_point_ball_end_or_corner_radius_closes_the_end(
    end: Any, diameter: float, depth: float
) -> None:
    # A 118 degree drill point, a ball and an r1 corner at the floor of a bore 8 mm deep.
    assert holes.holes(end()) == [
        hole(1, diameter_mm=diameter, axis=DOWN, position=[20.0, 15.0, 20.0], depth_mm=depth, through=False)
    ]


def test_a_bore_at_an_angle_to_its_face_is_refused_and_a_square_one_is_measured() -> None:
    # A 4 mm bore at 45 degrees through the top and the bottom, its axis entering the top at (10, 15, 20): its rims
    # are ellipses, reaching 2 mm along the axis past where the axis enters.
    slant = (math.sqrt(0.5), 0.0, -math.sqrt(0.5))
    start = (10 - 5 * slant[0], 15.0, 20 - 5 * slant[2])
    angled = cut(BLOCK, cylinder(start, slant, 2, 40))
    square = cut(BLOCK, cylinder((10, 15, -1), (0, 0, 1), 2, 22))
    with pytest.raises(
        HoleError,
        match=r"the 4 mm bore along \(0\.707, 0, -0\.707\) through .*: the rim of its end toward \(-0\.707, 0, "
        r"0\.707\) is no full circle in a plane perpendicular to its axis",
    ):
        holes.holes(angled)
    assert holes.holes(square) == [
        hole(1, diameter_mm=4.0, axis=DOWN, position=[10.0, 15.0, 20.0], depth_mm=20.0, through=True)
    ]


def test_a_bore_whose_rim_is_partly_on_a_step_is_refused() -> None:
    # The top of the block steps down 5 mm at x = 20, across the middle of a 4 mm through bore.
    stepped = cut(BLOCK, box((20, -1, 15), (41, 31, 21)), drill(4, -1, 21))
    with pytest.raises(
        HoleError,
        match=r"the 4 mm bore along \(0, 0, 1\) through \(20, 15, 10\): the rim of its end toward \(0, 0, 1\)",
    ):
        holes.holes(stepped)


def test_a_rim_on_two_planes_a_tiny_step_apart_is_refused() -> None:
    # The top of a 20.00005 mm block steps down 0.00005 mm at x = 20, across a 4 mm through bore: far more than the
    # kernel's 1e-7 mm linear tolerance, so its rim is two half circles on two planes.
    stepped = cut(box((0, 0, 0), (40, 30, 20.00005)), box((20, -1, 20), (41, 31, 21)), drill(4, -1, 21))
    with pytest.raises(
        HoleError, match=r"the 4 mm bore along \(0, 0, 1\) .*: the rim of its end toward \(0, 0, 1\)"
    ):
        holes.holes(stepped)


def test_a_boss_is_not_a_hole() -> None:
    part = BRepAlgoAPI_Fuse(BLOCK, cylinder((20, 15, 20), (0, 0, 1), 3, 5)).Shape()
    assert holes.holes(part) == []
    assert holes.bore_walls(part) == []


def test_a_block_without_a_bore_has_no_holes() -> None:
    assert holes.holes(BLOCK) == []


def test_bore_walls_are_the_faces_of_the_bores_measured() -> None:
    part = cut(BLOCK, cylinder((20, 15, -1), (0, 0, 1), 1.5, 22), cylinder((20, 15, 17), (0, 0, 1), 3, 4))
    assert len(holes.bore_walls(part)) == 2


def test_a_value_that_is_no_shape_is_refused() -> None:
    with pytest.raises(TypeError, match="holes need a TopoDS_Shape or a CadQuery/build123d shape, got str"):
        holes.holes("a block")


def test_a_kernel_shape_gives_the_same_holes_as_its_raw_shape() -> None:
    if SUITE == "build123d":
        import build123d

        part = build123d.Box(40, 30, 20, align=build123d.Align.MIN) - build123d.Pos(
            20, 15, 20
        ) * build123d.Cylinder(
            2, 10, align=(build123d.Align.CENTER, build123d.Align.CENTER, build123d.Align.MAX)
        )
        raw = part.wrapped
    else:
        import cadquery

        part = (
            cadquery.Workplane()
            .box(40, 30, 20, centered=False)
            .faces(">Z")
            .workplane()
            .center(20, 15)
            .hole(4, 10)
        )
        raw = part.val().wrapped
    assert (
        holes.holes(part)
        == holes.holes(raw)
        == [hole(1, diameter_mm=4.0, axis=DOWN, position=[20.0, 15.0, 20.0], depth_mm=10.0, through=False)]
    )
