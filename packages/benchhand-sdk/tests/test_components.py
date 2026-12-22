# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The component binder (spec 016, FR-043): ``bind`` binds each disconnected solid of a manufacturing state once, by
witness, locator or multiplicity, and refuses any binding it would have to guess.

They need OCP, so they run in a kernel environment: ``task kernel-test -- cadquery|build123d
packages/benchhand-sdk/tests/test_components.py``. The workspace environment, which holds no kernel, skips this module.

Boxes are 10 mm cubes unless said otherwise: ``A`` at the origin, ``B`` 20 mm along X, ``C`` 40 mm along X, so A, B and
C are congruent, and ``BIG``, 20 x 10 x 10 mm, 60 mm along X.
"""

# OCP, CadQuery and build123d come from the kernel environment the code runs in; the workspace one holds none.
# pyright: reportMissingImports=false

from __future__ import annotations

import os
from dataclasses import dataclass
from typing import Any

import pytest

SUITE = os.environ.get("BENCHHAND_KERNEL_SUITE", "")
if SUITE not in ("cadquery", "build123d"):
    pytest.skip("needs a kernel: run it with task kernel-test -- cadquery|build123d", allow_module_level=True)

from benchhand_sdk import (  # noqa: E402
    BindingError,
    _occ,  # noqa: E402
    bind,
)
from benchhand_sdk.components import check_points, overlaps, solids  # noqa: E402
from OCP.BRepAlgoAPI import BRepAlgoAPI_Cut  # noqa: E402
from OCP.BRepPrimAPI import BRepPrimAPI_MakeBox, BRepPrimAPI_MakeCylinder  # noqa: E402
from OCP.gp import gp_Ax1, gp_Ax2, gp_Dir, gp_Pnt, gp_Trsf  # noqa: E402
from OCP.TopLoc import TopLoc_Location  # noqa: E402


def box(x0: float, size: tuple[float, float, float] = (10, 10, 10)) -> Any:
    return BRepPrimAPI_MakeBox(gp_Pnt(x0, 0, 0), gp_Pnt(x0 + size[0], size[1], size[2])).Shape()


@dataclass(frozen=True)
class Spec:
    id: str
    witness: tuple[float, float, float] | None = None
    locator: dict[str, Any] | None = None
    multiplicity: int = 1


def state(*shapes: Any) -> Any:
    return _occ.compound(shapes)


def plate(y0: float, offsets: tuple[float, ...]) -> Any:
    """A 30 x 10 x 2 mm plate centred on X = 0 from Y = ``y0``, with a 1 mm through hole at each X offset."""
    shape = BRepPrimAPI_MakeBox(gp_Pnt(-15, y0, 0), gp_Pnt(15, y0 + 10, 2)).Shape()
    for x in offsets:
        drill = BRepPrimAPI_MakeCylinder(gp_Ax2(gp_Pnt(x, y0 + 5, -1), gp_Dir(0, 0, 1)), 0.5, 4).Shape()
        shape = BRepAlgoAPI_Cut(shape, drill).Shape()
    return shape


def turned(
    shape: Any, pivot: tuple[float, float, float], axis: tuple[float, float, float], angle: float
) -> Any:
    motion = gp_Trsf()
    motion.SetRotation(gp_Ax1(gp_Pnt(*pivot), gp_Dir(*axis)), angle)
    return shape.Moved(TopLoc_Location(motion))


A, B, C, BIG = box(0), box(20), box(40), box(60, (20, 10, 10))
OVERLAPPING = box(5)


def test_a_sole_solid_is_its_own_implicit_component_main() -> None:
    (bound,) = bind(A, [], None)
    assert (bound.id, bound.binding, len(bound.members), bound.points) == ("main", "implicit", 1, ())
    assert bound.volume_mm3 == pytest.approx(1000.0)


def test_each_solid_binds_once_by_its_witness_point() -> None:
    first, second = bind(state(A, BIG), [Spec("lid", (5, 5, 5)), Spec("base", (70, 5, 5))], None)
    assert (first.id, first.binding, first.points, first.volume_mm3) == (
        "lid",
        "witness",
        ((5, 5, 5),),
        pytest.approx(1000),
    )
    assert (second.id, second.binding, second.volume_mm3) == ("base", "witness", pytest.approx(2000))


def test_a_component_with_a_multiplicity_takes_the_congruent_solids_too() -> None:
    (feet, base) = bind(
        state(A, B, C, BIG), [Spec("foot", (5, 5, 5), multiplicity=3), Spec("base", (70, 5, 5))], None
    )
    assert [member.index for member in feet.members] == [0, 1, 2]
    assert feet.volume_mm3 == pytest.approx(3000.0)
    assert base.volume_mm3 == pytest.approx(2000.0)


def test_a_feature_locator_binds_the_solid_its_patch_points_lie_on() -> None:
    features = {"rim": {"patches": [{"point_mm": [20, 5, 5], "region": "left"}, {"point_mm": [30, 5, 5]}]}}
    cover, body = bind(
        state(A, B), [Spec("cover", locator={"feature": "rim"}), Spec("body", (5, 5, 5))], features
    )
    assert (cover.id, cover.binding, cover.points) == ("cover", "locator", ((20, 5, 5), (30, 5, 5)))
    assert (cover.members[0].index, cover.locator) == (1, {"feature": "rim"})
    assert (body.id, body.members[0].index) == ("body", 0)


def test_a_locator_region_picks_its_patches_only() -> None:
    features = {"rim": {"patches": [{"point_mm": [20, 5, 5], "region": "left"}, {"point_mm": [3, 5, 5]}]}}
    (cover,) = bind(B, [Spec("cover", locator={"feature": "rim", "region": "left"})], features)
    assert cover.points == ((20, 5, 5),)


def test_a_locator_whose_points_lie_on_no_one_solid_is_refused() -> None:
    features = {"rim": {"patches": [{"point_mm": [20, 5, 5]}, {"point_mm": [0, 5, 5]}]}}
    with pytest.raises(BindingError, match="component cover: feature rim lies on 0 solids, not exactly one"):
        bind(state(A, B), [Spec("cover", locator={"feature": "rim"}), Spec("body", (5, 5, 5))], features)


def test_several_solids_with_no_declared_component_are_refused() -> None:
    with pytest.raises(
        BindingError, match=r"holds 2 disconnected solids .* and the part declares no components"
    ):
        bind(state(A, B), [], None)


def test_a_witness_inside_no_solid_is_refused() -> None:
    with pytest.raises(BindingError) as caught:
        bind(A, [Spec("lid", (50, 5, 5))], None)
    assert (
        str(caught.value)
        == "component lid: witness (50, 5, 5) lies inside no solid of the manufacturing state"
    )


def test_a_witness_on_a_surface_is_refused() -> None:
    with pytest.raises(
        BindingError, match=r"component lid: witness \(10, 5, 5\) lies within 0.001 mm of the surface"
    ):
        bind(A, [Spec("lid", (10, 5, 5))], None)


def test_overlapping_solids_are_refused() -> None:
    with pytest.raises(
        BindingError, match=r"overlap by 500 mm3: a part's components are disconnected solids"
    ):
        bind(state(A, OVERLAPPING), [Spec("lid", (2, 5, 5)), Spec("base", (12, 5, 5))], None)


def test_a_small_solid_overlapping_a_large_one_is_refused() -> None:
    # A 4 mm cube 0.25 mm into a 200 mm one shares 4 mm3: 6.25 % of the small cube, and far below a tolerance scaled
    # to the 8,000,000 mm3 of the large one.
    large = BRepPrimAPI_MakeBox(gp_Pnt(0, 0, 0), gp_Pnt(200, 200, 200)).Shape()
    small = BRepPrimAPI_MakeBox(gp_Pnt(-3.75, 10, 10), gp_Pnt(0.25, 14, 14)).Shape()
    ((i, j, shared),) = overlaps(solids(state(large, small)))
    assert (i, j, shared) == (0, 1, pytest.approx(4.0))
    with pytest.raises(BindingError, match=r"overlap by 4 mm3: a part's components are disconnected solids"):
        bind(state(large, small), [Spec("body", (100, 100, 100)), Spec("key", (-2, 12, 12))], None)


def test_a_millimetre_penetration_between_large_solids_is_an_overlap_and_touching_faces_are_not() -> None:
    # Two 200 mm cubes 1.5 mm into each other on every axis share 3.375 mm3, a few millionths of either cube.
    first = BRepPrimAPI_MakeBox(gp_Pnt(0, 0, 0), gp_Pnt(200, 200, 200)).Shape()
    second = BRepPrimAPI_MakeBox(gp_Pnt(198.5, 198.5, 198.5), gp_Pnt(398.5, 398.5, 398.5)).Shape()
    touching = BRepPrimAPI_MakeBox(gp_Pnt(200, 0, 0), gp_Pnt(400, 200, 200)).Shape()
    ((i, j, shared),) = overlaps(solids(state(first, second)))
    assert (i, j, shared) == (0, 1, pytest.approx(3.375))
    with pytest.raises(
        BindingError, match=r"overlap by 3.375 mm3: a part's components are disconnected solids"
    ):
        bind(state(first, second), [Spec("a", (100, 100, 100)), Spec("b", (300, 300, 300))], None)
    assert overlaps(solids(state(first, touching))) == []
    assert (
        len(bind(state(first, touching), [Spec("a", (100, 100, 100)), Spec("b", (300, 100, 100))], None)) == 2
    )


def test_a_component_id_declared_twice_is_refused() -> None:
    # Two entries named lid on two solids would both own a solid while the second overwrote the first's binding.
    with pytest.raises(BindingError) as caught:
        bind(state(A, B), [Spec("lid", (5, 5, 5)), Spec("lid", (25, 5, 5))], None)
    assert (
        str(caught.value) == "component lid is declared more than once; each component ID names one component"
    )


def test_two_components_on_one_solid_are_refused() -> None:
    with pytest.raises(BindingError, match="components lid and cover both bind solid 0"):
        bind(state(A, B), [Spec("lid", (5, 5, 5)), Spec("cover", (4, 4, 4))], None)


def test_a_solid_no_component_binds_is_refused() -> None:
    with pytest.raises(BindingError, match="solid 1 .* is bound by no declared component"):
        bind(state(A, B), [Spec("lid", (5, 5, 5))], None)


def test_a_group_without_its_count_of_congruent_members_is_refused() -> None:
    with pytest.raises(
        BindingError, match="non-equivalent grouping: multiplicity 3 needs 2 other solids congruent"
    ):
        bind(state(A, B, BIG), [Spec("foot", (5, 5, 5), multiplicity=3), Spec("base", (70, 5, 5))], None)
    with pytest.raises(
        BindingError, match="ambiguous grouping: multiplicity 2 needs 1 other solids congruent"
    ):
        bind(state(A, B, C), [Spec("foot", (5, 5, 5), multiplicity=2)], None)


def test_a_solid_with_the_same_measures_but_another_shape_is_no_group_member() -> None:
    # Holes at X = +-1, +-8 and at +-4, +-7: both patterns are centred and their squared offsets sum to 130, so the two
    # plates share their volume, area and principal moments, but their hole spacings differ.
    first, other = plate(0, (-8, -1, 1, 8)), plate(20, (-7, -4, 4, 7))
    with pytest.raises(
        BindingError,
        match=r"component plate: non-equivalent grouping: multiplicity 2 needs 1 other solids congruent to solid 0 "
        r".*, found 0; solid 1 .* share its volume, area and principal moments, but no rigid motion tried lays "
        r"them onto it",
    ):
        bind(state(first, other), [Spec("plate", (0, 3, 1), multiplicity=2)], None)
    # A copy of the first plate turned about Z, and one turned over about X, are laid onto it and join its group.
    kit = state(
        first, other, turned(first, (0, 50, 1), (0, 0, 1), 1.234), turned(first, (0, -50, 1), (1, 0, 0), 3.0)
    )
    plates, odd = bind(kit, [Spec("plate", (0, 3, 1), multiplicity=3), Spec("odd", (0, 23, 1))], None)
    assert ([m.index for m in plates.members], [m.index for m in odd.members]) == ([0, 2, 3], [1])


def test_large_blocks_whose_small_holes_sit_apart_are_no_group() -> None:
    # Two 200 x 210 x 220 mm blocks, each with two 1 mm blind holes 2 mm deep in its top, at X = +-5 from its middle on
    # one and at X = +-30 on the other. Their measures agree within the shortlist, and laid on each other by their
    # centres they differ by 2 pi mm3, a millionth of their volume, but the holes are 25 mm out of position.
    def block(x0: float, offsets: tuple[float, ...]) -> Any:
        shape = BRepPrimAPI_MakeBox(gp_Pnt(x0, 0, 0), gp_Pnt(x0 + 200, 210, 220)).Shape()
        for x in offsets:
            drill = BRepPrimAPI_MakeCylinder(
                gp_Ax2(gp_Pnt(x0 + 100 + x, 105, 218), gp_Dir(0, 0, 1)), 0.5, 3
            ).Shape()
            shape = BRepAlgoAPI_Cut(shape, drill).Shape()
        return shape

    with pytest.raises(
        BindingError, match=r"component block: non-equivalent grouping: .* found 0; solid 1 .* share"
    ):
        bind(
            state(block(0, (-5, 5)), block(300, (-30, 30))),
            [Spec("block", (100, 100, 100), multiplicity=2)],
            None,
        )


def test_a_component_with_neither_witness_nor_locator_is_refused() -> None:
    with pytest.raises(BindingError, match="component lid declares neither a witness nor a locator"):
        bind(A, [Spec("lid")], None)


def test_a_locator_without_its_feature_is_refused() -> None:
    with pytest.raises(
        BindingError, match="component lid: feature rim has no locator in this manufacturing state"
    ):
        bind(A, [Spec("lid", locator={"feature": "rim"})], {})


def test_the_solids_of_a_state_are_measured_in_exploration_order() -> None:
    first, second = solids(state(A, BIG))
    assert (first.index, first.volume_mm3, first.area_mm2) == (0, pytest.approx(1000.0), pytest.approx(600.0))
    assert (second.index, second.low, second.high) == (1, (60.0, 0.0, 0.0), (80.0, 10.0, 10.0))
    assert overlaps([first, second]) == []


def test_the_binding_is_read_again_from_its_points() -> None:
    both = state(A, B)
    assert check_points(both, [(5, 5, 5)], "in")
    assert check_points(both, [(10, 5, 5)], "on")
    assert not check_points(both, [(5, 5, 5)], "on")
    assert not check_points(both, [(15, 5, 5)], "in")
