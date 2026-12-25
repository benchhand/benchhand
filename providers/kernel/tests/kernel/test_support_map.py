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
from pathlib import Path
from typing import Any

import pytest
from benchhand_contracts.models.process.check_result_schema import CheckResult
from benchhand_contracts.models.process.fdm_schema import FdmMachine
from benchhand_contracts.models.project.part_schema import PartFile
from benchhand_core.process.fdm import supports
from benchhand_core.process.fdm.inputs import Inputs
from benchhand_core.process.plugin import Part
from benchhand_kernel import measure
from OCP.BRepAlgoAPI import BRepAlgoAPI_Cut, BRepAlgoAPI_Fuse
from OCP.BRepPrimAPI import BRepPrimAPI_MakeCylinder, BRepPrimAPI_MakeSphere
from OCP.gp import gp_Ax2, gp_Dir, gp_Pnt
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


def _inputs(shape: Any, hints: dict[str, Any], row: dict[str, Any] | None) -> Inputs:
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
    return Inputs(Part(PN, PartFile.model_validate(document)), None, MACHINE, found)


def _judged(world: World, shape: Any, features: dict[str, str], hints: dict[str, Any]) -> CheckResult:
    """``fdm.protect_supports`` over the provider's map of ``shape``, asked as the plugin asks it."""
    asked = supports.request(_inputs(shape, hints, None))
    assert asked is not None
    request = {
        "operation": asked.operation,
        **asked.arguments,
        "geometry": [world.part(PN, shape)],
        "features": features,
    }
    (row,) = world.values(request)["parts"]
    return supports.protect_supports(_inputs(shape, hints, row))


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
