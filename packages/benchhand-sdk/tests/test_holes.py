# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The hole helper (spec 016, FR-043): ``holes`` reads the bores of a shape the same way in both kernels.

The cases are the prototype's ``test_holes.py`` geometry (opposed blind bores, a clevis bore across its slot, a
through bore, a counterbore, a boss that is no hole) built on raw OCCT shapes, each with its exact expected holes.
They need OCP, so they run in a kernel environment: ``just kernel-test cadquery|build123d --
packages/benchhand-sdk/tests/test_holes.py``. The workspace environment, which holds no kernel, skips this module.

The base is a block of 40 x 30 x 20 mm with a corner at the origin.
"""

# OCP, CadQuery and build123d come from the kernel environment the code runs in; the workspace one holds none.
# pyright: reportMissingImports=false

from __future__ import annotations

import os
from typing import Any

import pytest

SUITE = os.environ.get("BENCHHAND_KERNEL_SUITE", "")
if SUITE not in ("cadquery", "build123d"):
    pytest.skip("needs a kernel: run it with just kernel-test cadquery|build123d", allow_module_level=True)

from benchhand_sdk import holes  # noqa: E402
from OCP.BRepAlgoAPI import BRepAlgoAPI_Cut, BRepAlgoAPI_Fuse  # noqa: E402
from OCP.BRepPrimAPI import BRepPrimAPI_MakeBox, BRepPrimAPI_MakeCylinder  # noqa: E402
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
