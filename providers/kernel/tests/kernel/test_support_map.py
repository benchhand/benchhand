# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""``support_map`` of ``kernel/inspect`` judged by ``fdm.protect_supports`` (design-v8.8 §14 M6.5; bead
bhn-bn3w.9.16).

`task kernel-test -- cadquery|build123d providers/kernel/tests/kernel/test_support_map.py` drives the real provider
over the protocol, in either kernel, as the operation needs OCCT only. Each case asks for the map the plugin's own
request names (:func:`benchhand_core.process.fdm.supports.request`) and judges the provider's row with the real
check, so the acceptance of the bead is read end to end."""

from __future__ import annotations

import hashlib
import json
import math
from pathlib import Path
from typing import Any

import pytest
from benchhand_contracts.models.process.check_result_schema import CheckResult
from benchhand_contracts.models.process.fdm_schema import FdmMachine
from benchhand_contracts.models.project.part_schema import PartFile
from benchhand_core.process.fdm import supports
from benchhand_core.process.fdm.inputs import Inputs
from benchhand_core.process.plugin import Part
from benchhand_kernel import measure, rotation
from OCP.BRepAlgoAPI import BRepAlgoAPI_Cut, BRepAlgoAPI_Fuse
from OCP.BRepBuilderAPI import BRepBuilderAPI_MakeFace
from OCP.BRepPrimAPI import BRepPrimAPI_MakeCylinder, BRepPrimAPI_MakeSphere
from OCP.gp import gp_Ax2, gp_Dir, gp_Pln, gp_Pnt
from test_inspect import World, box

PN = "TST-0041"
MACHINE = FdmMachine.model_validate(
    {
        "process": "fdm",
        "build_volume_mm": [256, 256, 256],
        "nozzle_mm": [0.4],
        "hotend_max_c": 300,
        "bed_max_c": 110,
        "enclosed": True,
    }
)
FLIPPED = {"axis": [1, 0, 0], "deg": 180}


@pytest.fixture
def world(tmp_path: Path) -> World:
    return World(tmp_path)


def _patch(
    point: tuple[float, float, float], normal: tuple[float, float, float], kind: str
) -> dict[str, Any]:
    return {"support_type": kind, "point_mm": list(point), "normal": list(normal)}


def _features(world: World, features: dict[str, list[dict[str, Any]]]) -> dict[str, str]:
    """A features.json of the part with ``features``, each a list of patches, as a file reference."""
    document = {
        "format": "benchhand.features/1",
        "parts": {
            PN: {
                "features": {
                    name: {"kind": "face", "source": "drawing_features", "locator": {"patches": patches}}
                    for name, patches in features.items()
                }
            }
        },
    }
    path = world.snapshot / "features.json"
    path.write_text(json.dumps(document), encoding="utf-8")
    return {"path": str(path), "sha256": hashlib.sha256(path.read_bytes()).hexdigest()}


def _calibrated(overhang_max_deg: float) -> FdmMachine:
    """:data:`MACHINE` calibrated to print overhangs up to ``overhang_max_deg`` without support."""
    document = MACHINE.model_dump(mode="json", exclude_none=True)
    return FdmMachine.model_validate({**document, "calibrated": {"overhang_max_deg": overhang_max_deg}})


def _inputs(
    shape: Any, hints: dict[str, Any], row: dict[str, Any] | None, machine: FdmMachine = MACHINE
) -> Inputs:
    document = {
        "title": "Seat",
        "supply": "make",
        "material": "petg",
        "process": "fdm",
        "hints": {"fdm": hints},
    }
    low, high = measure.bounds_of(shape)
    found: dict[str, Any] = {"bounds": {"bounds_mm": {"min": list(low), "max": list(high)}}}
    if row is not None:
        found[supports.SUPPORTS] = row
    return Inputs(Part(PN, PartFile.model_validate(document)), None, machine, found)


def _judged(
    world: World,
    shape: Any,
    features: dict[str, str],
    hints: dict[str, Any],
    machine: FdmMachine = MACHINE,
) -> CheckResult:
    """``fdm.protect_supports`` over the provider's map of ``shape``, asked as the plugin asks it."""
    asked = supports.request(_inputs(shape, hints, None, machine))
    assert asked is not None
    request = {
        "operation": asked.operation,
        **asked.arguments,
        "geometry": [world.part(PN, shape)],
        "features": features,
    }
    (row,) = world.values(request)["parts"]
    return supports.protect_supports(_inputs(shape, hints, row, machine))


def _seat_block() -> Any:
    """A 20 x 20 x 10 block with a blind bore of diameter 6 down from its top to z 4."""
    bore = BRepPrimAPI_MakeCylinder(gp_Ax2(gp_Pnt(10, 10, 4), gp_Dir(0, 0, 1)), 3.0, 7.0).Shape()
    return BRepAlgoAPI_Cut(box((0, 0, 0), (20, 20, 10)), bore).Shape()


def _seat(world: World) -> dict[str, str]:
    """``seat_bore``: the bore's wall and its flat bottom, which faces up as modelled."""
    patches = [_patch((13, 10, 7), (-1, 0, 0), "cylinder"), _patch((10, 10, 4), (0, 0, 1), "plane")]
    return _features(world, {"seat_bore": patches})


def test_a_seat_bore_facing_down_fails_naming_it_and_the_next_action_lists_the_turn_that_puts_it_up_first(
    world: World,
) -> None:
    found = _judged(world, _seat_block(), _seat(world), {"orientation": FLIPPED, "protect": ["seat_bore"]})
    assert found.status.value == "fail"
    assert found.report is not None
    assert {(each["feature"], each["found"]) for each in found.report["hinted"]} == {
        ("seat_bore", "needs_support")
    }
    turns = [each["orientation"] for each in found.report["next_action"]["orientations"]]
    assert turns[0] == "as-modelled"
    assert turns == ["as-modelled", *({"axis": [0, 0, 1], "deg": deg} for deg in (90, 180, 270))], (
        "the four turns with the bore opening up; a turn on its side puts the bore's top under support"
    )


def test_the_seat_bore_passes_in_the_turn_the_next_action_lists_first(world: World) -> None:
    found = _judged(
        world, _seat_block(), _seat(world), {"orientation": "as-modelled", "protect": ["seat_bore"]}
    )
    assert (found.status.value, found.basis.value if found.basis else None) == ("pass", "generic")
    assert found.report is not None and found.report["hinted"] == []


def _bridge() -> Any:
    """A 30 x 20 base 5 high, a pillar at x 0 to 5 and a roof from z 15 to 20 over the whole base."""
    pillar = BRepAlgoAPI_Fuse(box((0, 0, 0), (30, 20, 5)), box((0, 0, 5), (5, 20, 10))).Shape()
    return BRepAlgoAPI_Fuse(pillar, box((0, 0, 15), (30, 20, 5))).Shape()


def test_a_protected_face_under_an_overhang_that_drops_supports_on_it_fails_naming_both_faces(
    world: World,
) -> None:
    shape = _bridge()
    features = _features(world, {"deck": [_patch((20, 10, 5), (0, 0, 1), "plane")]})
    found = _judged(world, shape, features, {"protect": ["deck"]})
    assert found.status.value == "fail"
    assert found.report is not None
    (landed,) = found.report["hinted"]
    (deck,) = found.report["faces"]["deck"]
    (roof,) = landed["from"]
    assert (landed["feature"], landed["face"], landed["found"]) == ("deck", deck, "landed")
    roof_face = measure.face_at(shape, roof)
    assert measure.bounds_of(roof_face)[0][2] == pytest.approx(15.0), "the roof's underside, at z 15"


def test_a_protected_face_the_kernel_cant_classify_is_unknown_with_support_unclassified(world: World) -> None:
    dome = BRepPrimAPI_MakeSphere(gp_Ax2(gp_Pnt(10, 10, 10), gp_Dir(0, 0, 1)), 5.0, 0.0, 1.5707963267948966)
    shape = BRepAlgoAPI_Fuse(box((0, 0, 0), (20, 20, 10)), dome.Shape()).Shape()
    features = _features(world, {"dome": [_patch((10, 10, 15), (0, 0, 1), "sphere")]})
    found = _judged(world, shape, features, {"protect": ["dome"]})
    assert (found.status.value, found.reason) == ("unknown", "support.unclassified")
    assert found.report is not None
    assert [(each["found"], each["reason"]) for each in found.report["hinted"]] == [
        ("unclassified", "curved")
    ]


def test_a_protected_face_under_an_overhang_between_its_rays_is_shadowed_never_clean(world: World) -> None:
    """A 2 mm rib on the deck, at x 9 to 11, lies under the roof between the columns its rays drop from, x 7.5 and
    12.5: no ray lands on it, but the exact projection of the roof covers it."""
    ribbed = BRepAlgoAPI_Fuse(_bridge(), box((9, 0, 5), (2, 20, 1))).Shape()
    features = _features(world, {"rib": [_patch((10, 10, 6), (0, 0, 1), "plane")]})
    found = _judged(world, ribbed, features, {"protect": ["rib"]})
    assert (found.status.value, found.reason) == ("unknown", "support.unclassified")
    assert found.report is not None
    assert [(each["found"], each["reason"]) for each in found.report["hinted"]] == [
        ("unclassified", "shadowed")
    ]


def test_a_feature_with_no_face_at_its_witness_is_unknown_with_support_feature_unknown(world: World) -> None:
    features = _features(world, {"seat_bore": [_patch((10, 10, 6), (0, 0, 1), "plane")]})
    found = _judged(world, _seat_block(), features, {"protect": ["seat_bore"]})
    assert (found.status.value, found.reason) == ("unknown", "support.feature_unknown")


def test_a_seat_bore_facing_down_fails_past_a_calibrated_limit_whose_sine_is_within_a_billionth_of_one(
    world: World,
) -> None:
    """At 89.999 degrees the threshold's sine is 1 - 1.5e-10: the bore's floor, a horizontal ceiling once flipped,
    still points down past it, and no tolerance clears it."""
    found = _judged(
        world,
        _seat_block(),
        _seat(world),
        {"orientation": FLIPPED, "protect": ["seat_bore"]},
        _calibrated(89.999),
    )
    assert (found.status.value, found.basis.value if found.basis else None) == ("fail", "calibrated")
    assert found.report is not None
    assert ("seat_bore", "needs_support") in {
        (each["feature"], each["found"]) for each in found.report["hinted"]
    }


def test_a_flat_underside_a_hair_above_the_bed_is_never_clear(world: World) -> None:
    """Two blocks side by side, the second raised 8e-7 mm: its underside is in the air, however little."""
    raised = measure.compound([box((0, 0, 0), (10, 10, 10)), box((20, 0, 8e-7), (10, 10, 10))])
    features = _features(world, {"underside": [_patch((25, 5, 8e-7), (0, 0, -1), "plane")]})
    found = _judged(world, raised, features, {"protect": ["underside"]})
    assert found.status.value != "pass"
    assert found.report is not None
    assert [each["found"] for each in found.report["hinted"]] in (["needs_support"], ["unclassified"])


def test_a_protected_face_outside_the_part_s_closed_solids_is_unknown_never_clean(world: World) -> None:
    """A block and a loose sheet facing down above the bed: the map decides only faces of closed solids, so the part
    is unmapped and the sheet, protected by its witness, is never credited as clean."""
    sheet = BRepBuilderAPI_MakeFace(gp_Pln(gp_Pnt(30, 10, 5), gp_Dir(0, 0, -1)), -2.0, 2.0, -2.0, 2.0).Face()
    loose = measure.compound([box((0, 0, 0), (20, 20, 10)), sheet])
    features = _features(world, {"sheet": [_patch((30, 10, 5), (0, 0, -1), "plane")]})
    found = _judged(world, loose, features, {"protect": ["sheet"]})
    assert (found.status.value, found.reason) == ("unknown", "support.unclassified")


def _padded() -> Any:
    """The bridge with a 0.0005 by 0.001 mm pad 0.5 mm high on its deck at x 10, y 10, under the roof between the
    columns its rays drop from."""
    return BRepAlgoAPI_Fuse(_bridge(), box((10, 10, 5), (0.0005, 0.001, 0.5))).Shape()


def _pad(world: World) -> dict[str, str]:
    return _features(world, {"pad": [_patch((10.00025, 10.0005, 5.5), (0, 0, 1), "plane")]})


def test_a_protected_face_under_an_overhang_is_shadowed_however_small_its_shadow(world: World) -> None:
    found = _judged(world, _padded(), _pad(world), {"protect": ["pad"]})
    assert (found.status.value, found.reason) == ("unknown", "support.unclassified")
    assert found.report is not None
    assert [(each["found"], each["reason"]) for each in found.report["hinted"]] == [
        ("unclassified", "shadowed")
    ]


def test_a_turn_that_leaves_a_tiny_protected_face_in_shadow_is_never_offered_as_clean(world: World) -> None:
    found = _judged(world, _padded(), _pad(world), {"orientation": FLIPPED, "protect": ["pad"]})
    assert found.status.value == "fail"
    assert found.report is not None
    offered = [each["orientation"] for each in found.report["next_action"]["orientations"]]
    assert "as-modelled" not in offered


def test_a_wall_the_print_files_tilt_past_the_threshold_by_their_rounding_never_passes(world: World) -> None:
    """A block turned 44.99999 degrees about +x against a limit of 44.999995: its -y wall points down at 44.99999
    degrees, short of the limit, but the print files turn it by the six-decimal matrix, whose sine and cosine
    both read 0.707107, which tilts the wall to 45 degrees, past it. The map reads the wall as they place it."""
    hinted = {"axis": [1, 0, 0], "deg": 44.99999}
    limit = 44.999995
    corners = [(0.0, 0.0, 0.0), (20.0, 0.0, 0.0), (0.0, 0.0, 10.0)]
    exact = rotation.matrix(hinted["axis"], hinted["deg"])
    assert exact is not None
    (a, b, c) = rotation.turn(corners, rotation.rounded(exact))
    one = [q - p for p, q in zip(a, b, strict=True)]
    other = [q - p for p, q in zip(a, c, strict=True)]
    normal = (
        one[1] * other[2] - one[2] * other[1],
        one[2] * other[0] - one[0] * other[2],
        one[0] * other[1] - one[1] * other[0],
    )
    assert normal[1] < 0, "the cross product is the wall's outward normal, along -y before the turn"
    assert -normal[2] / math.hypot(*normal) > math.sin(math.radians(limit)), (
        "the printed wall is past the limit"
    )

    features = _features(world, {"wall": [_patch((10, 0, 5), (0, -1, 0), "plane")]})
    shape = box((0, 0, 0), (20, 20, 10))
    found = _judged(world, shape, features, {"orientation": hinted, "protect": ["wall"]}, _calibrated(limit))
    assert found.status.value == "fail"
    assert found.report is not None
    assert [each["found"] for each in found.report["hinted"]] == ["needs_support"]


def test_the_seat_bore_passes_spun_by_a_turn_the_print_files_round(world: World) -> None:
    """Spun 30 degrees about z, the print files' matrix isn't a rotation, so the map reads the part through it: the
    bore still opens up, under nothing, and its floor is clean."""
    hints = {"orientation": {"axis": [0, 0, 1], "deg": 30}, "protect": ["seat_bore"]}
    found = _judged(world, _seat_block(), _seat(world), hints)
    assert found.status.value == "pass"
