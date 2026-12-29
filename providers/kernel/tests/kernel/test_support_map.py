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
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest
from benchhand_contracts.models.process.check_result_schema import CheckResult
from benchhand_contracts.models.process.fdm_schema import FdmMachine
from benchhand_contracts.models.project.part_schema import PartFile
from benchhand_core.process.fdm import supports
from benchhand_core.process.fdm.inputs import Inputs
from benchhand_core.process.plugin import Part
from benchhand_kernel import export, glb, inspection, measure, rotation, skins, step, threemf
from OCP.BRepAdaptor import BRepAdaptor_Surface
from OCP.BRepAlgoAPI import BRepAlgoAPI_Cut, BRepAlgoAPI_Fuse
from OCP.BRepBuilderAPI import BRepBuilderAPI_MakeFace, BRepBuilderAPI_MakePolygon
from OCP.BRepPrimAPI import (
    BRepPrimAPI_MakeCone,
    BRepPrimAPI_MakeCylinder,
    BRepPrimAPI_MakePrism,
    BRepPrimAPI_MakeSphere,
)
from OCP.GeomAbs import GeomAbs_Cone, GeomAbs_Plane
from OCP.gp import gp_Ax2, gp_Dir, gp_Pln, gp_Pnt, gp_Vec
from test_export import World as Exports
from test_export import declared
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
    assert {(each["found"], each.get("reason")) for each in found.report["hinted"]} == {
        ("needs_support", None),
        ("unclassified", "shadowed"),
    }, (
        "the floor needs support, and the wall, which the print files may lean into it, lies under its projection"
    )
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


def test_a_seat_bore_facing_down_never_clears_a_calibrated_limit_whose_sine_is_within_a_billionth_of_one(
    world: World,
) -> None:
    """At 89.999 degrees the threshold's sine is 1 - 1.5e-10: the bore's floor, a horizontal ceiling once flipped,
    points down past it, and no tolerance clears it, though the print files' precision can tilt a floor 6 mm across
    back past so steep a limit, so it is undecided."""
    found = _judged(
        world,
        _seat_block(),
        _seat(world),
        {"orientation": FLIPPED, "protect": ["seat_bore"]},
        _calibrated(89.999),
    )
    assert (found.status.value, found.basis.value if found.basis else None) == ("unknown", "calibrated")
    assert found.report is not None
    assert ("unclassified", "ambiguous") in {
        (each["found"], each.get("reason")) for each in found.report["hinted"]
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
    """The bridge with a 0.1 mm square pad 0.5 mm high on the corner of its deck, all but 0.0005 mm of it each way
    past the roof: the roof's projection covers 2.5e-7 mm2 of the pad's top, and none of the columns its rays drop
    from."""
    return BRepAlgoAPI_Fuse(_bridge(), box((29.9995, 19.9995, 5), (0.1, 0.1, 0.5))).Shape()


def _pad(world: World) -> dict[str, str]:
    return _features(world, {"pad": [_patch((30.04, 20.04, 5.5), (0, 0, 1), "plane")]})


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
    both read 0.707107, which tilts the wall to 45 degrees, past it. The map reads the wall as they place it, and as
    their precision may tilt it more either way, it is never clear."""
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
    assert found.status.value != "pass"
    assert found.report is not None
    assert [each["found"] for each in found.report["hinted"]] in (["needs_support"], ["unclassified"])


def test_the_seat_bore_passes_spun_by_a_turn_the_print_files_round(world: World) -> None:
    """Spun 30 degrees about z, the print files' matrix isn't a rotation, so the map reads the part through it: the
    bore still opens up, under nothing, and its floor is clean."""
    hints = {"orientation": {"axis": [0, 0, 1], "deg": 30}, "protect": ["seat_bore"]}
    found = _judged(world, _seat_block(), _seat(world), hints)
    assert found.status.value == "pass"


ROUNDED_TURN = {"axis": [1, 0, 0], "deg": 44.99999}
"""A turn whose six-decimal matrix, which the print files apply, isn't a rotation: its sine and cosine both read
0.707107, which turns the part 1e-5 degrees further about +x."""


def _is_cone(face: Any) -> bool:
    return BRepAdaptor_Surface(face, True).GetType() == GeomAbs_Cone


def _cone_under_a_roof() -> tuple[Any, tuple[float, float, float], tuple[float, float, float]]:
    """A part that :data:`ROUNDED_TURN` stands up as a cone under a 40 mm square roof: in the exactly turned frame,
    the cone stands on the bed at x 4, y 4, between the columns the roof's rays drop from, 50 mm high, its radius
    falling from 0.5 to 0.499995 mm, so its wall faces up by 1e-7, and its first sample faces -y once the STEP
    reads it back, which turns its axis over. The print files' extra turn tips that side down and the other side up.
    The part as modelled, and a witness point on the cone's +y side with its normal, turned back."""
    exact = rotation.matrix(ROUNDED_TURN["axis"], ROUNDED_TURN["deg"])
    assert exact is not None
    first = math.pi / measure.WALL_GRID
    x_direction = gp_Dir(math.cos(first - math.pi / 2), math.sin(first - math.pi / 2), 0)
    cone = BRepPrimAPI_MakeCone(gp_Ax2(gp_Pnt(4, 4, 0), gp_Dir(0, 0, 1), x_direction), 0.5, 0.499995, 50.0)
    standing = measure.compound([cone.Shape(), box((-20, -20, 60), (40, 40, 5))])
    (a, b, c), (d, e, f), (g, h, i) = exact
    back = ((a, d, g), (b, e, h), (c, f, i))
    lean = math.atan(5e-6 / 50.0)
    point = rotation.turn([(4.0, 4.0 + 0.4999975, 25.0)], back)[0]
    outward = rotation.turn([(0.0, math.cos(lean), math.sin(lean))], back)[0]
    return skins.turned(standing, back), point, outward


def test_a_cone_the_print_files_tip_up_on_one_side_under_a_roof_is_shadowed_never_clean(world: World) -> None:
    shape, point, outward = _cone_under_a_roof()
    ((_, read),) = step.read_shapes(Path(world.part(PN, shape)["step"]["path"]))
    exact = rotation.matrix(ROUNDED_TURN["axis"], ROUNDED_TURN["deg"])
    assert exact is not None
    (wall,) = [each for each in measure.faces_of(skins.turned(read, exact)) if _is_cone(each)]
    (_, normal), *_ = measure.face_samples(wall)
    assert normal[1] < -0.99 and 0 < normal[2] < 2e-7, (
        "the first sample the map reads faces -y, and up by 1e-7"
    )
    features = _features(world, {"cone": [_patch(point, outward, "cone")]})
    found = _judged(world, shape, features, {"orientation": ROUNDED_TURN, "protect": ["cone"]})
    assert (found.status.value, found.reason) == ("unknown", "support.unclassified")
    assert found.report is not None
    assert [(each["found"], each["reason"]) for each in found.report["hinted"]] == [
        ("unclassified", "shadowed")
    ]


def _leaning_prism() -> Any:
    """A prism 20 mm along x whose -y wall runs from y 1 at z 0 to y 3e-7 at z 1: edge vectors (20, 0, 0) and
    (0, -0.9999997, 1), so it faces down at 44.9999914 degrees. The 3MF writes y 3e-7 as 0, which puts it at 45."""
    points = [gp_Pnt(0, 1, 0), gp_Pnt(0, 10, 0), gp_Pnt(0, 10, 1), gp_Pnt(0, 3e-7, 1)]
    wire = BRepBuilderAPI_MakePolygon()
    for each in points:
        wire.Add(each)
    wire.Close()
    face = BRepBuilderAPI_MakeFace(wire.Wire()).Face()
    return BRepPrimAPI_MakePrism(face, gp_Vec(20, 0, 0)).Shape()


def _written_wall(tmp_path: Path, shape: Any) -> list[float]:
    """The downward sine of each 3MF triangle of the prism's -y wall, as the export writes it."""
    (tmp_path / "export").mkdir()
    exports = Exports(tmp_path / "export")
    result = exports.export(exports.request([exports.part(PN, shape)], [declared(PN)], ("stl", "3mf")))
    assert result.result["coverage"] == {"status": "pass"}, "the 3MF agrees with the STL"
    (package,) = threemf.read(exports.exported(PN, "3mf")).objects
    sines = []
    for triangle in package.triangles:
        a, b, c = (package.vertices[each] for each in triangle)
        one = [q - p for p, q in zip(a, b, strict=True)]
        other = [q - p for p, q in zip(a, c, strict=True)]
        normal = (
            one[1] * other[2] - one[2] * other[1],
            one[2] * other[0] - one[0] * other[2],
            one[0] * other[1] - one[1] * other[0],
        )
        if normal[1] < 0 and normal[2] < 0:
            sines.append(-normal[2] / math.hypot(*normal))
    return sines


def test_a_wall_the_3mf_s_six_decimals_tilt_past_the_threshold_never_passes_nor_is_offered_clean(
    world: World, tmp_path: Path
) -> None:
    limit = 44.999995
    shape = _leaning_prism()
    written = _written_wall(tmp_path, shape)
    assert len(written) == 2 and all(each == pytest.approx(math.sqrt(0.5), abs=1e-12) for each in written), (
        "the 3MF's wall is at 45 degrees"
    )
    assert all(each > math.sin(math.radians(limit)) for each in written), "past the limit as written"

    features = _features(world, {"wall": [_patch((10, 0.5, 0.5), (0, -1, -0.9999997), "plane")]})
    machine = _calibrated(limit)
    found = _judged(world, shape, features, {"orientation": "as-modelled", "protect": ["wall"]}, machine)
    assert found.status.value != "pass"
    assert found.report is not None
    assert [(each["found"], each.get("reason")) for each in found.report["hinted"]] == [
        ("unclassified", "ambiguous")
    ]

    quarter = _judged(
        world, shape, features, {"orientation": {"axis": [1, 0, 0], "deg": 90}, "protect": ["wall"]}, machine
    )
    assert quarter.status.value != "pass"
    assert quarter.report is not None
    offered = [each["orientation"] for each in quarter.report["next_action"]["orientations"]]
    assert "as-modelled" not in offered


WALL_RUN = 10 * math.tan(math.radians(44))
"""How far the 44-degree wall of :func:`_steep_wall` runs along y over its 10 mm height."""
WALL_NORMAL = (0.0, -10 / math.hypot(10, WALL_RUN), -WALL_RUN / math.hypot(10, WALL_RUN))


def _steep_wall(notched: bool) -> Any:
    """A prism 20 mm along x whose -y wall faces down at 44 degrees, 1 degree short of the generic limit, from y
    9.66 at z 0 to y 0 at z 10. ``notched`` cuts the wall's top corner at x 0 back by 0.05 mm, which leaves the wall
    two edges under 0.07 mm long, so its mesh holds a triangle no wider."""
    points = [gp_Pnt(0, WALL_RUN, 0), gp_Pnt(0, 20, 0), gp_Pnt(0, 20, 10), gp_Pnt(0, 0, 10)]
    wire = BRepBuilderAPI_MakePolygon()
    for each in points:
        wire.Add(each)
    wire.Close()
    prism = BRepPrimAPI_MakePrism(BRepBuilderAPI_MakeFace(wire.Wire()).Face(), gp_Vec(20, 0, 0)).Shape()
    return BRepAlgoAPI_Cut(prism, box((-1, -1, 9.95), (1.05, 1.5, 1.05))).Shape() if notched else prism


def _wall_widths(tmp_path: Path, shape: Any) -> list[float]:
    """The width, least altitude, of each 3MF triangle of the wall, as the export writes it."""
    (tmp_path / "export").mkdir()
    exports = Exports(tmp_path / "export")
    result = exports.export(exports.request([exports.part(PN, shape)], [declared(PN)], ("stl", "3mf")))
    assert result.result["coverage"] == {"status": "pass"}, "the 3MF agrees with the STL"
    (package,) = threemf.read(exports.exported(PN, "3mf")).objects
    widths = []
    for triangle in package.triangles:
        a, b, c = (package.vertices[each] for each in triangle)
        one = [q - p for p, q in zip(a, b, strict=True)]
        other = [q - p for p, q in zip(a, c, strict=True)]
        normal = (
            one[1] * other[2] - one[2] * other[1],
            one[2] * other[0] - one[0] * other[2],
            one[0] * other[1] - one[1] * other[0],
        )
        twice_area = math.hypot(*normal)
        if sum(n * w for n, w in zip(normal, WALL_NORMAL, strict=True)) > 0.999 * twice_area:
            widths.append(twice_area / max(math.dist(a, b), math.dist(b, c), math.dist(c, a)))
    return widths


def test_a_wall_whose_print_mesh_has_a_sliver_the_print_files_can_tilt_past_the_threshold_is_ambiguous(
    world: World, tmp_path: Path
) -> None:
    """A wall 1 degree short of the limit: whole, its two triangles are over 11 mm wide and its print files turn it
    by under 0.01 degree, so it passes. Notched, its 3MF holds a triangle under 0.05 mm wide, which a 1e-3 mm move
    of its corners turns by over 2 degrees, past the limit, so the wall is ambiguous, never clear."""
    whole, notched = _steep_wall(notched=False), _steep_wall(notched=True)
    assert min(_wall_widths(tmp_path, notched)) < 0.05, "the notched wall's 3MF has a sliver"

    features = _features(world, {"wall": [_patch((10, WALL_RUN / 2, 5), WALL_NORMAL, "plane")]})
    hints = {"orientation": "as-modelled", "protect": ["wall"]}
    clear = _judged(world, whole, features, hints)
    assert clear.status.value == "pass"
    found = _judged(world, notched, features, hints)
    assert (found.status.value, found.reason) == ("unknown", "support.unclassified")
    assert found.report is not None
    assert [(each["found"], each.get("reason")) for each in found.report["hinted"]] == [
        ("unclassified", "ambiguous")
    ]


def _judged_here(
    world: World, shape: Any, features: dict[str, str], hints: dict[str, Any], staged: Callable[[], None]
) -> CheckResult:
    """As :func:`_judged`, with the operation run in this process once ``staged`` has run, after the part's STEP and
    GLB are written, so a case can stand in for part of the kernel."""
    asked = supports.request(_inputs(shape, hints, None))
    assert asked is not None
    request = {
        "operation": asked.operation,
        **asked.arguments,
        "geometry": [world.part(PN, shape)],
        "features": features,
    }
    staged()
    work = inspection.Work(world.base / "tmp", world.base)
    work.folder.mkdir(exist_ok=True)
    found = inspection.op_support_map(inspection.KernelSupportMapInput.model_validate(request), work)
    (row,) = json.loads(json.dumps(found.values))["parts"]
    return supports.protect_supports(_inputs(shape, hints, row))


def _hinted(found: CheckResult) -> list[tuple[str, str | None]]:
    assert found.report is not None
    return [(each["found"], each.get("reason")) for each in found.report["hinted"]]


def _facing(normal: tuple[float, float, float]) -> Callable[[Any], bool]:
    """Whether a planar face's outward normal is ``normal``."""

    def facing(face: Any) -> bool:
        if BRepAdaptor_Surface(face, True).GetType() != GeomAbs_Plane:
            return False
        ((_, found), *_) = measure.face_samples(face)
        return sum(a * b for a, b in zip(found, normal, strict=True)) > 0.999999

    return facing


def _with_triangle(
    monkeypatch: pytest.MonkeyPatch, wanted: Callable[[Any], bool], corners: list[tuple[float, float, float]]
) -> None:
    """The print files' mesh (``glb.face_meshes``) with the triangle ``corners``, wound as given, added to each face
    ``wanted`` names: the export's and the map's both, as they read one mesh."""
    real = glb.face_meshes

    def meshes(shape: Any) -> list[Any]:
        found = real(shape)
        for number, face in enumerate(glb.sub_shapes(shape, "Face")):
            meshed = found[number]
            if meshed is not None and wanted(face):
                points, triangles = meshed
                start = len(points)
                found[number] = ([*points, *corners], [*triangles, (start, start + 1, start + 2)])
        return found

    monkeypatch.setattr(glb, "face_meshes", meshes)


def test_a_sliver_the_exporter_s_mesh_cuts_into_a_wall_the_map_s_own_wouldn_t_is_ambiguous_never_offered(
    world: World, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The steep wall whole passes: its own mesh has two wide triangles. Cut by the exporter into a sliver 1e-5 mm
    wide, as another OCCT may cut it, the print files hold it, and the map, which reads the exporter's own mesh,
    finds the wall ambiguous as hinted and offers no turn that leaves it so."""
    shape = _steep_wall(notched=False)
    features = _features(world, {"wall": [_patch((10, WALL_RUN / 2, 5), WALL_NORMAL, "plane")]})
    hints = {"orientation": "as-modelled", "protect": ["wall"]}
    assert _judged_here(world, shape, features, hints, lambda: None).status.value == "pass"

    offset = 1e-5 / math.hypot(WALL_RUN, 10)
    corners = [
        (5.0, WALL_RUN / 2, 5.0),
        (15.0, WALL_RUN / 2, 5.0),
        (10.0, WALL_RUN * (0.5 - offset), 10 * (0.5 + offset)),
    ]
    _with_triangle(monkeypatch, _facing(WALL_NORMAL), corners)
    vertices, triangles = export.tessellate(_steep_wall(notched=False))
    widths = []
    for triangle in triangles:
        a, b, c = (vertices[each] for each in triangle)
        one, other = [q - p for p, q in zip(a, b, strict=True)], [q - p for p, q in zip(a, c, strict=True)]
        twice_area = math.hypot(
            one[1] * other[2] - one[2] * other[1],
            one[2] * other[0] - one[0] * other[2],
            one[0] * other[1] - one[1] * other[0],
        )
        widths.append(twice_area / max(math.dist(a, b), math.dist(b, c), math.dist(c, a)))
    assert min(widths) < 2e-5, "the exporter's mesh, which the print files hold, has the sliver"

    found = _judged_here(world, shape, features, hints, lambda: None)
    assert (found.status.value, found.reason) == ("unknown", "support.unclassified")
    assert _hinted(found) == [("unclassified", "ambiguous")]
    quarter = {"orientation": {"axis": [1, 0, 0], "deg": 90}, "protect": ["wall"]}
    turned = _judged_here(world, shape, features, quarter, lambda: None)
    assert turned.status.value != "pass"
    assert turned.report is not None
    assert "as-modelled" not in [each["orientation"] for each in turned.report["next_action"]["orientations"]]


UNDERSIDE = (0.0, 0.0, -1.0)


@pytest.mark.parametrize("only_underside", [True, False], ids=["the underside's", "every face's"])
def test_a_protected_underside_on_the_bed_with_no_print_mesh_is_ambiguous_never_clean(
    world: World, monkeypatch: pytest.MonkeyPatch, only_underside: bool
) -> None:
    """A box as modelled protects its underside, on the bed. With no triangle of it in the print files' mesh, the
    map has no evidence of how they place it, so the bed doesn't clear it: the check is unknown, never a pass."""
    shape = box((0, 0, 0), (20, 20, 10))
    features = _features(world, {"underside": [_patch((10, 10, 0), UNDERSIDE, "plane")]})
    hints = {"orientation": "as-modelled", "protect": ["underside"]}
    assert _judged_here(world, shape, features, hints, lambda: None).status.value == "pass"
    real, underside = glb.face_triangles, _facing(UNDERSIDE)

    def triangles(face: Any, *, in_mm: bool = False) -> Any:
        if not only_underside or underside(face):
            raise glb.MeshError("a face has no triangle")
        return real(face, in_mm=in_mm)

    found = _judged_here(
        world, shape, features, hints, lambda: monkeypatch.setattr(glb, "face_triangles", triangles)
    )
    assert (found.status.value, found.reason) == ("unknown", "support.unclassified")
    assert _hinted(found) == [("unclassified", "ambiguous")]


def test_a_protected_underside_the_turned_part_s_index_doesn_t_name_earns_no_credit(
    world: World, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A face of the STEP the turned part's index drops is never decided, so it is ambiguous, not clean."""
    shape = box((0, 0, 0), (20, 20, 10))
    features = _features(world, {"underside": [_patch((10, 10, 0), UNDERSIDE, "plane")]})
    hints = {"orientation": "as-modelled", "protect": ["underside"]}
    (dropped,) = [number for number, face in enumerate(measure.faces_of(shape)) if _facing(UNDERSIDE)(face)]
    real = measure.FaceIndex.of

    def of(self: measure.FaceIndex, face: Any) -> int | None:
        found = real(self, face)
        return None if found == dropped else found

    found = _judged_here(
        world, shape, features, hints, lambda: monkeypatch.setattr(measure.FaceIndex, "of", of)
    )
    assert (found.status.value, found.reason) == ("unknown", "support.unclassified")
    assert _hinted(found) == [("unclassified", "ambiguous")]


FLARE = math.tan(math.radians(30))
"""How far the cone of :func:`_flared_cone` widens per mm up: its wall faces down at 30 degrees, short of 45."""
FLARE_NORMAL = (math.cos(math.radians(30)), 0.0, -math.sin(math.radians(30)))


def _flared_cone() -> Any:
    """A cone standing on the bed on its 5 mm radius, widening to the top at z 5, under a dome of radius 10 on it:
    each normal of the cone's wall points down, so no vertical ray enters it, and the dome's shadow covers it."""
    cone = BRepPrimAPI_MakeCone(gp_Ax2(gp_Pnt(0, 0, 0), gp_Dir(0, 0, 1)), 5.0, 5.0 + 5 * FLARE, 5.0).Shape()
    dome = BRepPrimAPI_MakeSphere(gp_Ax2(gp_Pnt(0, 0, 5), gp_Dir(0, 0, 1)), 10.0, 0.0, math.pi / 2).Shape()
    return BRepAlgoAPI_Fuse(cone, dome).Shape()


@pytest.mark.parametrize(
    ("corners", "verdict"),
    [
        pytest.param(
            [(0.0, 0.0, 0.0), (1.0, 0.0, 0.0), (0.0, 1.0, 0.0)], "shadowed", id="a triangle facing up"
        ),
        pytest.param(
            [(0.0, 0.0, 0.0), (0.0, 1.0, 0.0), (math.sqrt(0.75), 0.0, 0.5)],
            "ambiguous",
            id="one past the limit",
        ),
    ],
)
def test_a_cone_whose_print_mesh_turns_a_triangle_another_way_than_its_normals_is_never_clean(
    world: World, monkeypatch: pytest.MonkeyPatch, corners: list[tuple[float, float, float]], verdict: str
) -> None:
    """The flared cone's wall passes: its normals and its mesh's all point down short of the limit. A triangle of its
    print mesh, a chord of it, can point another way than any normal of the cone: one facing up can take a vertical
    ray, so the dome's shadow makes the wall shadowed, and one facing down past the limit makes it ambiguous."""
    shape = _flared_cone()
    point = (5.0 + 2.5 * FLARE, 0.0, 2.5)
    features = _features(world, {"wall": [_patch(point, FLARE_NORMAL, "cone")]})
    hints = {"orientation": "as-modelled", "protect": ["wall"]}
    assert _judged_here(world, shape, features, hints, lambda: None).status.value == "pass"

    _with_triangle(monkeypatch, _is_cone, corners)
    found = _judged_here(world, shape, features, hints, lambda: None)
    assert (found.status.value, found.reason) == ("unknown", "support.unclassified")
    assert _hinted(found) == [("unclassified", verdict)]
