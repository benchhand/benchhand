# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The horizontal skins of ``wall_thickness`` of ``kernel/inspect`` (design-v8.8 §14 M6.5; bead bhn-bn3w.9.15).

`task kernel-test -- cadquery|build123d providers/kernel/tests/kernel/test_wall_skins.py` drives the real provider
over the protocol, in either kernel, because the operation needs OCCT only. A skin is a pair of opposed horizontal
planar faces with the exact distance between their planes, never rounded up; the part is turned by the request's
``rotation`` first. ``fdm.min_feature`` judges the wall over every ray, a skin's own too, and a skin can only add a
fail: the regressions of PR #1311's reviews run the real provider's row through the real check."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest
from benchhand_contracts.models.process.check_result_schema import CheckResult
from benchhand_contracts.models.process.fdm_schema import FdmMachine
from benchhand_contracts.models.project.part_schema import PartFile
from benchhand_core.process.fdm.feature import min_feature
from benchhand_core.process.fdm.inputs import Inputs
from benchhand_core.process.plugin import Part
from benchhand_kernel import measure, skins
from OCP.BRepAlgoAPI import BRepAlgoAPI_Cut
from OCP.BRepPrimAPI import BRepPrimAPI_MakeCylinder, BRepPrimAPI_MakeSphere
from OCP.gp import gp_Ax2, gp_Dir, gp_Pnt
from test_inspect import World, box, hollow_box, open_box

FLOOR, DOME = "TST-0031", "TST-0032"
MACHINE: dict[str, Any] = {
    "process": "fdm",
    "build_volume_mm": [256, 256, 256],
    "nozzle_mm": [0.4],
    "hotend_max_c": 300,
    "bed_max_c": 110,
    "enclosed": True,
    "layer_min_mm": 0.08,
    "layer_max_mm": 0.3,
}


@pytest.fixture
def world(tmp_path: Path) -> World:
    return World(tmp_path)


def _row(world: World, shape: Any, **extra: Any) -> dict[str, Any]:
    """The one part's sampled wall row."""
    request = {"operation": "wall_thickness", "geometry": [world.part(FLOOR, shape)], **extra}
    (row,) = world.values(request)["parts"]
    assert row["status"] == "sampled"
    return row


def _rows(world: World, shape: Any, **extra: Any) -> list[dict[str, Any]] | None:
    """The ``skins`` of the one part's wall row, None when the row has none."""
    return _row(world, shape, **extra).get("skins")


def _judged(
    row: dict[str, Any], layer_mm: float | None, layer_max_mm: float = 0.3, **calibrated: float
) -> CheckResult:
    """``fdm.min_feature`` over the provider's ``row``, for a part printed on a 0.4 mm nozzle at the hinted
    ``layer_mm``, or with no hint on a machine whose largest layer is ``layer_max_mm``."""
    fields = {**MACHINE, "layer_max_mm": layer_max_mm, **({"calibrated": calibrated} if calibrated else {})}
    machine = FdmMachine.model_validate(fields)
    document: dict[str, Any] = {"title": "Floor", "supply": "make", "material": "petg", "process": "fdm"}
    if layer_mm is not None:
        document["hints"] = {"fdm": {"layer_height_mm": layer_mm}}
    file = PartFile.model_validate(document)
    return min_feature(Inputs(Part(FLOOR, file), None, machine, {"wall": row}))


def _dome(outer: float, inner: float, z: float = 0.0) -> Any:
    """A hemispherical shell about the z axis from height ``z``, its walls ``outer - inner`` thick."""
    shells = [
        BRepPrimAPI_MakeSphere(
            gp_Ax2(gp_Pnt(0, 0, z), gp_Dir(0, 0, 1)), radius, 0.0, 1.5707963267948966
        ).Shape()
        for radius in (outer, inner)
    ]
    return BRepAlgoAPI_Cut(*shells).Shape()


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
    assert _rows(world, _dome(10.0, 9.4)) == []


def test_a_0_6_mm_floor_at_0_2_mm_layers_adds_no_fail_and_reads_the_wall_rule(world: World) -> None:
    """The exact boundary: 0.6 mm is 3 layers of 0.2 mm, so the skin adds nothing, and the wall rule's warning under
    two nozzles stands."""
    row = _row(world, box((0, 0, 0), (20, 20, 0.6)))
    assert [each["thickness_mm"] for each in row["skins"]] == [0.6]
    assert row["sampled_min_mm"] == pytest.approx(0.6, abs=1e-6)
    assert row["unskinned_min_mm"] == pytest.approx(20.0, abs=1e-6), "the rays up and down are the skin's own"
    assert row["rays_outside_skins"] == {"across": 0, "up": 0}
    found = _judged(row, 0.2)
    assert (found.status.value, found.basis.value if found.basis else None) == ("warn", "machine")
    assert (
        found.message
        == "a wall measures 0.6 mm, under 0.8 mm (two nozzle widths), so it may print with fewer than two perimeters"
    )


def test_a_floor_drawn_away_from_z_0_is_never_given_more_than_its_planes_are_apart(world: World) -> None:
    (skin,) = _rows(world, box((0, 0, 10.0), (20, 20, 0.6))) or []
    assert skin["thickness_mm"] == 10.6 - 10.0, (
        "0.5999999999999996 in floating point, never rounded up to 0.6"
    )


def test_a_floor_a_hair_under_three_layers_fails_by_its_layers(world: World) -> None:
    """PR #1311 review 2: 0.74999999975 mm holds two whole layers of 0.25 mm; rounded to 9 decimals it read as three."""
    row = _row(world, box((0, 0, 0), (20, 20, 0.74999999975)))
    assert [each["thickness_mm"] for each in row["skins"]] == [0.74999999975]
    found = _judged(row, 0.25)
    assert (found.status.value, found.basis.value if found.basis else None) == ("fail", "generic")
    assert found.message.startswith(
        "the thinnest horizontal skin is 0.74999999975 mm, 2 layers of 0.25 mm, fewer than the 3"
    )


def test_a_plate_with_a_thin_ligament_beside_a_bore_never_passes(world: World) -> None:
    """PR #1311 review 2: a radius-3 mm through-hole at (16.7, 20) in a 20 x 50 x 0.6 mm plate, its seam facing +x,
    leaves a 0.3 mm ligament at x = 20 that no sample crosses; the plate's skin is no bound on it."""
    bore = BRepPrimAPI_MakeCylinder(gp_Ax2(gp_Pnt(16.7, 20, -1), gp_Dir(0, 0, 1), gp_Dir(1, 0, 0)), 3.0, 3.0)
    row = _row(world, BRepAlgoAPI_Cut(box((0, 0, 0), (20, 50, 0.6)), bore.Shape()).Shape())
    assert row["skins"][0]["thickness_mm"] == 0.6
    assert row["sampled_min_mm"] > 0.3, "the sample misses the ligament"
    found = _judged(row, None, layer_max_mm=0.2)
    assert found.status.value != "pass"
    assert (found.status.value, found.basis.value if found.basis else None) == ("warn", "machine")


def test_a_thin_upright_wall_beside_a_passing_floor_fails_by_its_calibrated_limit_and_warns_without_it(
    world: World,
) -> None:
    """PR #1311 review 1: the floor earns three layers, and the wall is judged over every ray, its 0.65 mm too."""
    floor, wall = box((0, 0, 0), (20, 20, 0.65)), box((30, 0, 0), (20, 0.7, 20))
    row = _row(world, measure.compound([floor, wall]))
    assert row["sampled_min_mm"] == pytest.approx(0.65, abs=1e-6)
    assert row["skins"][0]["thickness_mm"] == 0.65
    assert row["unskinned_min_mm"] == pytest.approx(0.7, abs=1e-6)
    assert row["rays_outside_skins"]["across"] > 0
    failed = _judged(row, 0.2, min_feature_mm=0.75)
    assert (failed.status.value, failed.basis.value if failed.basis else None) == ("fail", "calibrated")
    warned = _judged(row, 0.2)
    assert (warned.status.value, warned.basis.value if warned.basis else None) == ("warn", "machine")
    assert (
        warned.message
        == "a wall measures 0.65 mm, under 0.8 mm (two nozzle widths), so it may print with fewer than two perimeters"
    )


def test_an_upright_wall_a_hair_under_the_nozzle_beside_a_passing_skin_fails(world: World) -> None:
    floor, wall = box((0, 0, 0), (20, 20, 0.4)), box((30, 0, 0), (20, 0.39995, 20))
    row = _row(world, measure.compound([floor, wall]))
    found = _judged(row, 0.125)
    assert (found.status.value, found.basis.value if found.basis else None) == ("fail", "machine")


@pytest.mark.parametrize(
    ("thickness_mm", "expected"), [(0.6, ("warn", None)), (1.2, ("unknown", "wall.sampled"))]
)
def test_a_domed_skin_is_judged_by_the_wall_rule_never_pass(
    world: World, thickness_mm: float, expected: tuple[str, str | None]
) -> None:
    row = _row(world, _dome(10.0, 10.0 - thickness_mm))
    assert row["rays_outside_skins"]["up"] > 0
    found = _judged(row, 0.2)
    assert (found.status.value, found.reason) == expected


def test_a_floor_with_a_dome_beside_it_does_not_pass_on_its_skin(world: World) -> None:
    row = _row(world, measure.compound([box((20, 20, 0), (20, 20, 0.6)), _dome(10.0, 8.8)]))
    assert row["skins"][0]["thickness_mm"] == 0.6
    found = _judged(row, 0.2)
    assert (found.status.value, found.basis.value if found.basis else None) == ("warn", "machine")


@pytest.mark.parametrize("shape", [box((0, 0, 0), (20, 20, 0.4)), open_box()], ids=["sampled", "open"])
def test_a_rotation_about_an_axis_of_no_length_is_refused(world: World, shape: Any) -> None:
    request = {
        "operation": "wall_thickness",
        "geometry": [world.part(FLOOR, shape)],
        "rotation": {"axis": [0, 0, 0], "deg": 90},
    }
    output = world.inspect(request).result["output"]
    assert output["invalid"]["code"] == "kernel.query_invalid"
    assert set(output) == {"operation", "kernel", "invalid"}


def test_a_part_with_more_horizontal_faces_than_the_bound_lists_none(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(skins, "SKIN_FACES_MAX", 1)
    assert skins.listing(box((0, 0, 0), (20, 20, 0.4)), None) is None


def test_the_bound_on_horizontal_faces_is_over_the_whole_part_not_each_solid(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(skins, "SKIN_FACES_MAX", 3)
    two = measure.compound([box((0, 0, 0), (10, 10, 1)), box((20, 0, 0), (10, 10, 1))])
    assert skins.listing(two, None) is None, "each box has 2 horizontal faces, the part 4"


def test_only_the_thinnest_pairs_are_kept_when_there_are_more_than_the_bound(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(skins, "SKIN_PAIRS_MAX", 1)
    found = skins.listing(hollow_box(), None)
    assert [round(each.thickness_mm, 9) for each in (found.skins if found else [])] == [2.4]
