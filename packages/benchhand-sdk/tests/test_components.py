# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The component binder (spec 016, FR-043): ``bind`` binds each disconnected solid of a manufacturing state once, by
witness, locator or multiplicity, and refuses any binding it would have to guess.

They need OCP, so they run in a kernel environment: ``just kernel-test cadquery|build123d --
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
    pytest.skip("needs a kernel: run it with just kernel-test cadquery|build123d", allow_module_level=True)

from benchhand_sdk import (  # noqa: E402
    BindingError,
    _occ,  # noqa: E402
    bind,
)
from benchhand_sdk.components import check_points, overlaps, solids  # noqa: E402
from OCP.BRepPrimAPI import BRepPrimAPI_MakeBox  # noqa: E402
from OCP.gp import gp_Pnt  # noqa: E402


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
