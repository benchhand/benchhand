# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The horizontal skins of ``wall_thickness`` of ``kernel/inspect`` (design-v8.8 §14 M6.5; bead bhn-bn3w.9.15).

`task kernel-test -- cadquery|build123d providers/kernel/tests/kernel/test_wall_skins.py` drives the real provider
over the protocol, in either kernel, because the operation needs OCCT only. A skin is a pair of opposed horizontal
planar faces with the exact distance between their planes; the part is turned by the request's ``rotation`` first."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest
from benchhand_kernel import measure, skins
from OCP.BRepAlgoAPI import BRepAlgoAPI_Cut
from OCP.BRepPrimAPI import BRepPrimAPI_MakeSphere
from OCP.gp import gp_Ax2, gp_Dir, gp_Pnt
from test_inspect import World, box, hollow_box

FLOOR, DOME = "TST-0031", "TST-0032"


@pytest.fixture
def world(tmp_path: Path) -> World:
    return World(tmp_path)


def _rows(world: World, shape: Any, **extra: Any) -> list[dict[str, Any]] | None:
    """The ``skins`` of the one part's wall row, None when the row has none."""
    request = {"operation": "wall_thickness", "geometry": [world.part(FLOOR, shape)], **extra}
    (row,) = world.values(request)["parts"]
    assert row["status"] == "sampled"
    return row.get("skins")


def _levels(shape: Any, skin: dict[str, Any]) -> tuple[float, float]:
    """The z of the lower and of the upper face a skin names, read from the shape's own faces."""
    lower, upper = (measure.face_at(shape, skin[name]) for name in ("lower_face", "upper_face"))
    return measure.bounds_of(lower)[0][2], measure.bounds_of(upper)[0][2]


def test_a_0_4_mm_floor_lists_its_two_faces_and_their_exact_distance(world: World) -> None:
    floor = box((0, 0, 0), (20, 20, 0.4))
    (skin,) = _rows(world, floor) or []
    assert skin["thickness_mm"] == pytest.approx(0.4, abs=1e-12)
    assert _levels(floor, skin) == pytest.approx((0.0, 0.4))


def test_the_same_floor_turned_on_its_side_has_no_0_4_mm_skin(world: World) -> None:
    upright = box((0, 0, 0), (20, 0.4, 20))
    (skin,) = _rows(world, upright) or []
    assert skin["thickness_mm"] == pytest.approx(20.0), "its top and bottom are 20 mm apart"


def test_a_rotation_lays_the_upright_plate_down_and_its_0_4_mm_faces_become_the_skin(world: World) -> None:
    upright = box((0, 0, 0), (20, 0.4, 20))
    rotation = {"axis": [1, 0, 0], "deg": 90}
    (skin,) = _rows(world, upright, rotation=rotation) or []
    assert skin["thickness_mm"] == pytest.approx(0.4, abs=1e-9)
    faces = [measure.face_at(upright, skin[name]) for name in ("lower_face", "upper_face")]
    assert [measure.bounds_of(each)[0][1] for each in faces] == pytest.approx([0.0, 0.4]), (
        "the plate's y faces, the quarter turn about x takes y to z, so y 0 is the lower face"
    )


def test_a_hollow_box_lists_each_skin_of_its_cavity_thinnest_first(world: World) -> None:
    found = _rows(world, hollow_box()) or []
    assert [round(each["thickness_mm"], 9) for each in found] == [2.4, 2.4, 30.0]


def test_a_dome_has_no_pair_of_horizontal_planar_faces(world: World) -> None:
    sphere = BRepPrimAPI_MakeSphere(gp_Ax2(gp_Pnt(0, 0, 0), gp_Dir(0, 0, 1)), 10.0, 0.0, 1.5707963267948966)
    inner = BRepPrimAPI_MakeSphere(gp_Ax2(gp_Pnt(0, 0, 0), gp_Dir(0, 0, 1)), 9.4, 0.0, 1.5707963267948966)
    dome = BRepAlgoAPI_Cut(sphere.Shape(), inner.Shape()).Shape()
    assert _rows(world, dome) == []


def test_a_rotation_about_an_axis_of_no_length_is_refused(world: World) -> None:
    request = {
        "operation": "wall_thickness",
        "geometry": [world.part(FLOOR, box((0, 0, 0), (20, 20, 0.4)))],
        "rotation": {"axis": [0, 0, 0], "deg": 90},
    }
    output = world.inspect(request).result["output"]
    assert output["invalid"]["code"] == "kernel.query_invalid"
    assert set(output) == {"operation", "kernel", "invalid"}


def test_a_part_with_more_horizontal_faces_than_the_bound_lists_none(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(skins, "SKIN_FACES_MAX", 1)
    assert skins.skins(box((0, 0, 0), (20, 20, 0.4))) is None


def test_only_the_thinnest_pairs_are_kept_when_there_are_more_than_the_bound(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(skins, "SKIN_PAIRS_MAX", 1)
    kept = skins.skins(hollow_box()) or []
    assert [round(each.thickness_mm, 9) for each in kept] == [2.4]
