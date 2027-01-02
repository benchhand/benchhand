# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""A press fit whose hole is a ``ribbed_bore`` is read by its rib set (bead bhn-gaqnh; design note bhn-7m48k sections
3 and 4; provider protocol 2.33.0), through the real provider and the core's judgement, and ``wall_thickness`` sets
the rib rays apart.

`task kernel-test -- build123d providers/kernel/tests/kernel/test_ribbed_bore.py`. The scenes are synthetic, built
like gate-test's IF-011: a ring (``RNG-0002``) whose seat of radius 26.5 over z 0 to 10 carries ``COUNT`` crush ribs,
each with its tip on radius 25.75 and tapered flanks from 0.3 mm wide at the tip to about 0.5 mm at the seat, and a
bearing (``BRG-0001``) whose outer diameter, radius 26, runs over z 2 to 8. The limits give a hole of 51 to 52 and a
shaft of 51.987 to 52, so the most the fit explains is half of 52 less 51, 0.5 mm; each rib meets the bearing 0.25 mm
deep. The sweep needs pin and python-fcl, which only the build123d environment holds."""

from __future__ import annotations

import hashlib
import json
import math
import os
from pathlib import Path
from typing import Any

import pytest
from test_inspect import IDENTITY, World

pytestmark = pytest.mark.skipif(
    os.environ.get("BENCHHAND_KERNEL_SUITE") != "build123d",
    reason="the scenes are built with OCP, and the sweep needs pin and python-fcl",
)

RING, BEARING = "RNG-0002", "BRG-0001"
COUNT = 6
TIP, SEAT, OUTSIDE = 25.75, 26.5, 30.0
LIMITS = {
    "hole": "b",
    "limits": {
        "a": {"size_mm": 52.0, "lower_mm": -0.013, "upper_mm": 0.0},
        "b": {"size_mm": 51.5, "lower_mm": -0.5, "upper_mm": 0.5},
    },
}


def _cylinder(radius: float, low: float, high: float) -> Any:
    from OCP.BRepPrimAPI import BRepPrimAPI_MakeCylinder
    from OCP.gp import gp_Ax2, gp_Dir, gp_Pnt

    return BRepPrimAPI_MakeCylinder(gp_Ax2(gp_Pnt(0, 0, low), gp_Dir(0, 0, 1)), radius, high - low).Shape()


def _turned(point: tuple[float, float, float], degrees: float) -> list[float]:
    turn = math.radians(degrees)
    x, y, z = point
    return [x * math.cos(turn) - y * math.sin(turn), x * math.sin(turn) + y * math.cos(turn), z]


def _rotated(shape: Any, degrees: float) -> Any:
    from OCP.BRepBuilderAPI import BRepBuilderAPI_Transform
    from OCP.gp import gp_Ax1, gp_Dir, gp_Pnt, gp_Trsf

    turn = gp_Trsf()
    turn.SetRotation(gp_Ax1(gp_Pnt(0, 0, 0), gp_Dir(0, 0, 1)), math.radians(degrees))
    return BRepBuilderAPI_Transform(shape, turn, True).Shape()


FLANK_FROM, FLANK_TO = (TIP - 0.5, 0.15), (SEAT + 0.5, 0.25)
"""Two points of a rib's +y flank at 0 degrees, as (x, y): its flanks are the planes through them and their mirror."""


def _flank_at(x: float) -> float:
    (x0, y0), (x1, y1) = FLANK_FROM, FLANK_TO
    return y0 + (x - x0) * (y1 - y0) / (x1 - x0)


def _prism(points: list[tuple[float, float]], low: float, high: float) -> Any:
    from OCP.BRepBuilderAPI import BRepBuilderAPI_MakeFace, BRepBuilderAPI_MakePolygon
    from OCP.BRepPrimAPI import BRepPrimAPI_MakePrism
    from OCP.gp import gp_Pnt, gp_Vec

    polygon = BRepBuilderAPI_MakePolygon()
    for x, y in points:
        polygon.Add(gp_Pnt(x, y, low))
    polygon.Close()
    face = BRepBuilderAPI_MakeFace(polygon.Wire()).Face()
    return BRepPrimAPI_MakePrism(face, gp_Vec(0, 0, high - low)).Shape()


def _rib(degrees: float, tip: float = TIP, low: float = 0.0, high: float = 10.0, turn: float = 0.0) -> Any:
    """One rib at ``degrees``: the tapered prism between its flanks, cut to the annulus from ``tip`` to past the seat,
    from z ``low`` to ``high``. ``turn`` turns the prism alone further, so the annulus keeps the rib's frame."""
    from OCP.BRepAlgoAPI import BRepAlgoAPI_Common, BRepAlgoAPI_Cut

    (x0, y0), (x1, y1) = FLANK_FROM, FLANK_TO
    prism = _rotated(_prism([(x0, -y0), (x1, -y1), (x1, y1), (x0, y0)], low, high), turn)
    annulus = BRepAlgoAPI_Cut(_cylinder(SEAT + 0.2, low, high), _cylinder(tip, low - 1.0, high + 1.0)).Shape()
    return _rotated(BRepAlgoAPI_Common(prism, annulus).Shape(), degrees)


def _angles() -> list[float]:
    return [index * 360.0 / COUNT for index in range(COUNT)]


def _ring(tips: dict[int, float] | None = None, stub: bool = False, chamfer: float = 0.0) -> Any:
    """The ring with its ribs, the rib of index ``i`` with its tip on ``tips[i]`` where given. ``stub`` adds a low
    bump on the seat between the first two ribs, its top on radius 26.2, that touches no tip. ``chamfer`` cuts a
    lead-in cone on each rib's lower tip edge."""
    from OCP.BRepAlgoAPI import BRepAlgoAPI_Cut, BRepAlgoAPI_Fuse

    shape = BRepAlgoAPI_Cut(_cylinder(OUTSIDE, 0.0, 10.0), _cylinder(SEAT, -1.0, 11.0)).Shape()
    for index, degrees in enumerate(_angles()):
        shape = BRepAlgoAPI_Fuse(shape, _rib(degrees, (tips or {}).get(index, TIP))).Shape()
    if stub:
        bump = BRepAlgoAPI_Cut(_prism([(26.0, -0.3), (26.8, -0.3), (26.8, 0.3), (26.0, 0.3)], 3.0, 7.0),
                               _cylinder(26.2, -1.0, 11.0)).Shape()  # fmt: skip
        shape = BRepAlgoAPI_Fuse(shape, _rotated(bump, 180.0 / COUNT)).Shape()
    shape = _unified(shape)
    return _chamfered(shape, chamfer) if chamfer > 0.0 else shape


def _unified(shape: Any) -> Any:
    from OCP.ShapeUpgrade import ShapeUpgrade_UnifySameDomain

    unify = ShapeUpgrade_UnifySameDomain(shape, True, True, True)
    unify.Build()
    return unify.Shape()


def _chamfered(shape: Any, size: float) -> Any:
    """``shape`` with each arc of radius ``TIP`` at z 0, a rib's lower tip edge, chamfered by ``size``."""
    from OCP.BRepAdaptor import BRepAdaptor_Curve
    from OCP.BRepFilletAPI import BRepFilletAPI_MakeChamfer
    from OCP.GeomAbs import GeomAbs_Circle
    from OCP.TopAbs import TopAbs_EDGE
    from OCP.TopExp import TopExp_Explorer
    from OCP.TopoDS import TopoDS

    cut = BRepFilletAPI_MakeChamfer(shape)
    edges = TopExp_Explorer(shape, TopAbs_EDGE)
    while edges.More():
        edge = (getattr(TopoDS, "Edge_s", None) or TopoDS.Edge)(edges.Current())
        curve = BRepAdaptor_Curve(edge)
        if curve.GetType() == GeomAbs_Circle and abs(curve.Circle().Radius() - TIP) < 1e-6:
            start = curve.Value(curve.FirstParameter())
            if abs(start.Z()) < 1e-9:
                cut.Add(size, edge)
        edges.Next()
    return cut.Shape()


def _patch(support: str, point: tuple[float, float, float], normal: tuple[float, float, float], degrees: float,
           region: str | None = None) -> dict[str, Any]:  # fmt: skip
    found = {"support_type": support, "point_mm": _turned(point, degrees), "normal": _turned(normal, degrees)}
    return found | ({"region": region} if region else {})


def _flank_patches(degrees: float, z: float = 5.0) -> list[dict[str, Any]]:
    """A witness on a rib's +y flank and one on its -y flank, at height ``z``."""
    x = (TIP + SEAT) / 2
    (x0, y0), (x1, y1) = FLANK_FROM, FLANK_TO
    length = math.hypot(x1 - x0, y1 - y0)
    out = (-(y1 - y0) / length, (x1 - x0) / length)
    return [
        _patch("plane", (x, _flank_at(x), z), (out[0], out[1], 0.0), degrees, "flank"),
        _patch("plane", (x, -_flank_at(x), z), (out[0], -out[1], 0.0), degrees, "flank"),
    ]


def _rib_patches(degrees: float, tip: float = TIP) -> list[dict[str, Any]]:
    return [_patch("cylinder", (tip, 0.0, 5.0), (-1.0, 0.0, 0.0), degrees, "tip"), *_flank_patches(degrees)]


def _seat_patch() -> dict[str, Any]:
    return _patch("cylinder", (SEAT, 0.0, 5.0), (-1.0, 0.0, 0.0), 180.0 / COUNT + 7.0, "seat")


def _lead_in_patches(chamfer: float) -> list[dict[str, Any]]:
    """A witness on each rib's lead-in cone, at the middle of its slope."""
    radius, z = TIP + chamfer / 2, chamfer / 2
    normal = (-math.sqrt(0.5), 0.0, -math.sqrt(0.5))
    return [_patch("cone", (radius, 0.0, z), normal, degrees, "lead_in") for degrees in _angles()]


def _ribbed(patches: list[dict[str, Any]] | None = None, ribs: int = COUNT) -> dict[str, Any]:
    """The ring's ``bearing_seat``, a stored ``ribbed_bore`` with source ``record``."""
    found = (
        patches if patches is not None else [p for d in _angles() for p in _rib_patches(d)] + [_seat_patch()]
    )
    return {"kind": "ribbed_bore", "source": "record", "ribs": ribs, "locator": {"patches": found}}


def _od(low: float = 2.0, high: float = 8.0, radius: float = 26.0) -> dict[str, Any]:
    """The bearing's ``outer_diameter``: its outside, at 270 degrees between two ribs, and its two end faces, which
    bound each rib's overlap along the axis."""
    return {"kind": "shaft", "source": "record", "locator": {"patches": [
        {"support_type": "cylinder", "point_mm": [0.0, -radius, 5.0], "normal": [0.0, -1.0, 0.0]},
        {"support_type": "plane", "point_mm": [0.0, -23.0, low], "normal": [0.0, 0.0, -1.0]},
        {"support_type": "plane", "point_mm": [0.0, -23.0, high], "normal": [0.0, 0.0, 1.0]},
    ]}}  # fmt: skip


OD = _od()


def _bearing(
    radius: float = 26.0, lug: tuple[float, float, float, float, float] | None = None, low: float = 2.0
) -> Any:
    """The bearing's outer ring, from radius 20 to ``radius`` over z 2 to 8, with a ``lug`` ``(degrees, inner, outer,
    half_width, low)``: a box from ``inner`` to ``outer`` along its direction, ``half_width`` either side, from z
    ``low`` to 8, fused to it. ``low`` moves its lower end."""
    from OCP.BRepAlgoAPI import BRepAlgoAPI_Cut, BRepAlgoAPI_Fuse

    shape = BRepAlgoAPI_Cut(_cylinder(radius, low, 8.0), _cylinder(20.0, low - 1.0, 9.0)).Shape()
    if lug is not None:
        degrees, inner, outer, half, bottom = lug
        box = _prism([(inner, -half), (outer, -half), (outer, half), (inner, half)], bottom, 8.0)
        shape = _unified(BRepAlgoAPI_Fuse(shape, _rotated(box, degrees)).Shape())
    return shape


def _scene(
    world: World, ring: Any, bearing: Any, seat: dict[str, Any], od: dict[str, Any] = OD
) -> dict[str, Any]:
    from benchhand_contracts.models.project.assembly_schema import ProjectRole
    from benchhand_core.kernel.scene import Instance

    path = world.snapshot / "features.json"
    document = {
        "format": "benchhand.features/1",
        "parts": {RING: {"features": {"bearing_seat": seat}}, BEARING: {"features": {"outer_diameter": od}}},
    }
    path.write_text(json.dumps(document), encoding="utf-8")
    return {
        "geometry": [world.part(RING, ring), world.part(BEARING, bearing)],
        "instances": [
            Instance("bearing", BEARING, ProjectRole.product, tuple(IDENTITY)),
            Instance("ring", RING, ProjectRole.product, tuple(IDENTITY)),
        ],
        "features": {"path": str(path), "sha256": hashlib.sha256(path.read_bytes()).hexdigest()},
    }


def _interfaces(stated: dict[str, Any] = LIMITS) -> dict[str, Any]:
    from benchhand_contracts.models.project.interfaces_schema import ProjectInterface

    value = {
        "kind": "fit",
        "a": {"occ": "bearing", "feature": "outer_diameter"},
        "b": {"occ": "ring", "feature": "bearing_seat"},
        "fit": stated,
    }
    return {"IF-011": ProjectInterface.model_validate(value)}


def _judged(world: World, scene: dict[str, Any], interfaces: dict[str, Any] | None = None) -> Any:
    from benchhand_contracts.models.provider.protocol_schema import KernelInterferenceOutput
    from benchhand_core.checks.interference import interference_input, interference_results, surface_fits

    interfaces = interfaces or _interfaces()
    pairs = [("bearing", "ring")]
    fits = surface_fits(scene["instances"], interfaces, pairs)
    request = interference_input(scene["instances"], scene["geometry"], pairs, fits, scene["features"])
    output = KernelInterferenceOutput.model_validate(world.inspect(request).result["output"])
    (result,) = interference_results(pairs, output.values.pairs, scene["instances"], interfaces)
    return result


def _verdicts(result: Any) -> list[str]:
    return sorted(each["verdict"] for each in result.report["components"])


def _press(result: Any) -> dict[str, Any]:
    (row,) = result.report["press_fits"]
    return row


def test_a_copy_of_if_011_credits_every_rib_with_its_tapered_flanks_at_its_depth(tmp_path: Any) -> None:
    """P1: each rib's component meets the bearing's outer diameter 0.25 mm past its tip, within the 0.5 mm the limits
    give, across tapered flanks that face the axis: every one is intended, and each rib is credited."""
    world = World(tmp_path)
    scene = _scene(world, _ring(), _bearing(), _ribbed())

    result = _judged(world, scene)

    assert (result.status.value, _verdicts(result)) == ("pass", ["intended"] * COUNT)
    assert _press(result) == {
        "interface": "IF-011",
        "max_depth_mm": pytest.approx(0.5),
        "resolved": True,
        "ribbed": {
            "ribs": COUNT,
            "tip_diameter_mm": pytest.approx(2 * TIP),
            "seat_diameter_mm": pytest.approx(2 * SEAT),
            "ribs_credited": COUNT,
        },
    }


def test_ribs_whose_tips_run_onto_lead_in_cones_are_credited(tmp_path: Any) -> None:
    """A lead-in cone on each rib's lower tip edge, named as the ribbed bore's ``lead_in``: the bearing, lowered to
    reach it, meets each cone as well as the tip, and every rib is still intended."""
    world = World(tmp_path)
    patches = [p for d in _angles() for p in _rib_patches(d)] + [_seat_patch(), *_lead_in_patches(0.4)]
    scene = _scene(world, _ring(chamfer=0.4), _bearing(low=-0.1), _ribbed(patches), _od(low=-0.1))

    result = _judged(world, scene)

    assert (result.status.value, _verdicts(result)) == ("pass", ["intended"] * COUNT)
    assert _press(result)["ribbed"]["ribs_credited"] == COUNT


def test_a_shaft_that_crushes_the_ribs_past_the_limit_fails_every_rib(tmp_path: Any) -> None:
    """F3: a bearing of radius 26.3 reaches 0.55 mm past the tips, over the 0.5 mm the limits give: each rib is located
    but too deep, so none is intended and no rib is credited."""
    world = World(tmp_path)
    scene = _scene(world, _ring(), _bearing(26.3), _ribbed(), _od(radius=26.3))

    result = _judged(world, scene)

    assert (result.status.value, _verdicts(result)) == ("fail", ["unintended"] * COUNT)
    assert _press(result)["ribbed"]["ribs_credited"] == 0


def test_a_shaft_crushed_past_rib_height_meets_the_seat_and_explains_nothing(tmp_path: Any) -> None:
    """A bearing of radius 26.6 runs past the seat: its overlap is one ring that holds the seat's faces, which are
    never mating faces, so it is unintended."""
    world = World(tmp_path)
    scene = _scene(world, _ring(), _bearing(26.6), _ribbed(), _od(radius=26.6))

    result = _judged(world, scene, _interfaces(_wide()))

    assert result.status.value == "fail"
    assert "intended" not in _verdicts(result)


def _wide() -> dict[str, Any]:
    """Limits that explain up to 1.0 mm, so only the reading, not the depth, can fail a component."""
    return {
        "hole": "b",
        "limits": {
            "a": {"size_mm": 53.0, "lower_mm": -0.013, "upper_mm": 0.0},
            "b": {"size_mm": 51.5, "lower_mm": -0.5, "upper_mm": 0.5},
        },
    }


@pytest.mark.parametrize("named", [False, True], ids=["unnamed", "named"])
def test_a_lug_that_presses_a_flank_sideways_fails_whatever_names_it(tmp_path: Any, named: bool) -> None:
    """F4: a lug on the bearing, 0.4 mm wide beside the first rib and out to radius 26.2, presses its flank sideways
    by 0.05 mm, its radial reach within the limit. The side opposite the ribs must be a surface of revolution, so the
    joined component fails, named in the shaft's feature or not, and the other ribs are still credited."""
    world = World(tmp_path)
    lug = (math.degrees(math.atan2(0.35, 26.0)), 25.5, 26.2, 0.2, 3.0)
    od = OD
    if named:
        sides = _lug_patches(lug)
        od = {**OD, "locator": {"patches": [*OD["locator"]["patches"], *sides]}}
    scene = _scene(world, _ring(), _bearing(lug=lug), _ribbed(), od)

    result = _judged(world, scene, _interfaces(_wide()))

    assert (result.status.value, _verdicts(result)) == ("fail", ["intended"] * (COUNT - 1) + ["unintended"])
    assert _press(result)["ribbed"]["ribs_credited"] == COUNT - 1


def _lug_patches(lug: tuple[float, float, float, float, float]) -> list[dict[str, Any]]:
    """A witness on the lug's two sides and its outer end, the faces that can bound its overlap with a rib."""
    degrees, inner, outer, half, low = lug
    x, z = 26.1, (low + 8.0) / 2
    return [
        _patch("plane", (x, half, z), (0.0, 1.0, 0.0), degrees),
        _patch("plane", (x, -half, z), (0.0, -1.0, 0.0), degrees),
        _patch("plane", (outer, 0.0, z), (1.0, 0.0, 0.0), degrees),
    ]


@pytest.mark.parametrize("joined", [False, True], ids=["apart", "joined"])
def test_a_shoulder_collision_beside_valid_ribs_fails_and_the_other_ribs_are_credited(
    tmp_path: Any, joined: bool
) -> None:
    """F1, D18's case on a ribbed hole: a lug on the bearing sinks into the ring's wall past the seat, joined to the
    first rib's component or apart from every rib. The collision fails, and every rib it doesn't join is credited."""
    world = World(tmp_path)
    degrees = 0.0 if joined else 180.0 / COUNT
    lug = (degrees, 25.9, 27.0, 0.4, 6.0)
    scene = _scene(world, _ring(), _bearing(lug=lug), _ribbed())

    result = _judged(world, scene, _interfaces(_wide()))

    credited = COUNT - 1 if joined else COUNT
    assert result.status.value == "fail"
    assert _verdicts(result).count("intended") == credited
    assert _verdicts(result).count("unintended") == 1
    assert _press(result)["ribbed"]["ribs_credited"] == credited


LEDGE_FROM = 6.0
"""The height a stop ledge joined to the second rib starts at, where the fifth rib, cut short, ends."""
LEDGE_TURN = 0.5
"""How far, in degrees, the ledge, a copy of the second rib's profile, is turned from it: it overlaps the rib, so it is
joined to it, and reaches about 0.2 mm past its +y flank."""


def _ledged_ring() -> Any:
    """The ring whose fifth rib ends at ``LEDGE_FROM`` and whose second rib carries a stop ledge above that height: a
    copy of its profile turned by ``LEDGE_TURN``. The ledge's inner face lies on the tips' cylinder and joins the second
    rib's tip, and its transverse face lies in the plane of the fifth rib's top trim."""
    from OCP.BRepAlgoAPI import BRepAlgoAPI_Cut, BRepAlgoAPI_Fuse

    shape = BRepAlgoAPI_Cut(_cylinder(OUTSIDE, 0.0, 10.0), _cylinder(SEAT, -1.0, 11.0)).Shape()
    for index, degrees in enumerate(_angles()):
        shape = BRepAlgoAPI_Fuse(shape, _rib(degrees, high=LEDGE_FROM if index == 4 else 10.0)).Shape()
    shape = BRepAlgoAPI_Fuse(shape, _rib(_angles()[1], low=LEDGE_FROM, turn=LEDGE_TURN)).Shape()
    return _unified(shape)


def test_a_stop_ledge_joined_to_a_rib_at_another_rib_s_trim_height_explains_nothing(tmp_path: Any) -> None:
    """F1 review on PR #1718: a ledge joined to the second rib reaches 0.2 mm past its flank, and the bearing meets it
    within the seat's radius and 0.25 mm deep, within the limit. Its transverse face lies in the plane of the fifth
    rib's top trim, but outside the second rib's cross-section, so the joined component is unintended and the pair
    fails. The fifth rib, cut short, ends inside the bearing at its own trim and is still credited."""
    world = World(tmp_path)
    ledge_flank = _flank_patches(_angles()[1] + LEDGE_TURN, z=8.0)[0]
    scene = _scene(
        world, _ledged_ring(), _bearing(), _ribbed([*_ribbed()["locator"]["patches"], ledge_flank])
    )

    result = _judged(world, scene)

    assert (result.status.value, _verdicts(result)) == ("fail", ["intended"] * (COUNT - 1) + ["unintended"])
    assert _press(result)["ribbed"]["ribs_credited"] == COUNT - 1


WEB_GAP = 0.35
"""The thickness of a relief web between two ribs' flanks, under a 0.4 mm nozzle but over its 0.3 mm rib limit."""


def _webbed_ring() -> Any:
    """The ring with two ribs at 0 degrees, one over z 0 to 4 across y -0.5 to ``WEB_GAP`` and one over z 6 to 10
    across y 0 to 0.85, joined by a web at their common root, over y 0 to ``WEB_GAP`` from radius 26 out. The web's
    faces across y lie in the planes of the first rib's +y flank and the second's -y flank, so they are those flanks."""
    from OCP.BRepAlgoAPI import BRepAlgoAPI_Common, BRepAlgoAPI_Cut, BRepAlgoAPI_Fuse

    shape = BRepAlgoAPI_Cut(_cylinder(OUTSIDE, 0.0, 10.0), _cylinder(SEAT, -1.0, 11.0)).Shape()
    annulus = BRepAlgoAPI_Cut(_cylinder(SEAT + 0.2, 0.0, 10.0), _cylinder(TIP, -1.0, 11.0)).Shape()
    for (low_y, high_y), (low, high) in (((-0.5, WEB_GAP), (0.0, 4.0)), ((0.0, 0.85), (6.0, 10.0))):
        box = _prism(
            [(TIP - 1.0, low_y), (SEAT + 1.0, low_y), (SEAT + 1.0, high_y), (TIP - 1.0, high_y)], low, high
        )
        shape = BRepAlgoAPI_Fuse(shape, BRepAlgoAPI_Common(box, annulus).Shape()).Shape()
    web = _prism([(26.0, 0.0), (SEAT + 1.0, 0.0), (SEAT + 1.0, WEB_GAP), (26.0, WEB_GAP)], 0.0, 10.0)
    return _unified(BRepAlgoAPI_Fuse(shape, BRepAlgoAPI_Common(web, annulus).Shape()).Shape())


def _webbed() -> dict[str, Any]:
    """The webbed ring's ``bearing_seat``: each rib's tip and its two flanks witnessed apart, and its seat."""

    def plane(x: float, y: float, z: float, side: float) -> dict[str, Any]:
        return _patch("plane", (x, y, z), (0.0, side, 0.0), 0.0, "flank")

    patches = [
        _patch("cylinder", (TIP, 0.0, 2.0), (-1.0, 0.0, 0.0), 0.0, "tip"),
        plane(25.9, -0.5, 2.0, -1.0),
        plane(25.9, WEB_GAP, 2.0, 1.0),
        _patch(
            "cylinder",
            (math.sqrt(TIP**2 - 0.16), 0.4, 8.0),
            (-math.sqrt(1 - 0.16 / TIP**2), -0.4 / TIP, 0.0),
            0.0,
            "tip",
        ),
        plane(25.9, 0.85, 8.0, 1.0),
        plane(25.9, 0.0, 8.0, -1.0),
        _patch("cylinder", (SEAT, 0.0, 5.0), (-1.0, 0.0, 0.0), 180.0, "seat"),
    ]
    return _ribbed(patches, ribs=2)


def test_a_ray_across_a_web_between_two_ribs_keeps_the_wall_limit(tmp_path: Any) -> None:
    """F2 review on PR #1718: two ribs, each witnessed apart, over a 0.35 mm relief web at their common root. A ray
    that enters on one rib's flank, crosses the web and leaves on the other's measures neither rib, so it is no rib
    ray: it is the shortest of the other rays, and ``fdm.min_feature`` fails it on the 0.4 mm wall limit, though it
    clears the 0.3 mm rib limit."""
    from benchhand_contracts.models.process.fdm_schema import FdmMachine
    from benchhand_contracts.models.project.part_schema import PartFile
    from benchhand_core.process.fdm.feature import min_feature
    from benchhand_core.process.fdm.inputs import Inputs
    from benchhand_core.process.plugin import Part

    world = World(tmp_path)

    row = _walls(world, _webbed_ring(), _webbed())

    ribs = row["ribs"]
    assert ribs["features"] == ["bearing_seat"] and "unresolved" not in ribs
    assert ribs["unribbed_min_mm"] == pytest.approx(WEB_GAP) == row["sampled_min_mm"]
    assert ribs["min_mm"] > 0.8
    machine = FdmMachine.model_validate(
        {"process": "fdm", "build_volume_mm": [256, 256, 256], "nozzle_mm": [0.4], "hotend_max_c": 300,
         "bed_max_c": 110, "enclosed": True, "layer_min_mm": 0.08, "layer_max_mm": 0.3}
    )  # fmt: skip
    part = PartFile.model_validate({"title": "Ring", "supply": "make", "material": "petg", "process": "fdm"})
    found = min_feature(Inputs(Part(RING, part), None, machine, {"wall": row}))
    assert (found.status.value, found.basis.value if found.basis else None) == ("fail", "machine")
    assert found.message.startswith(
        f"a wall measures {row['sampled_min_mm']:g} mm, under the 0.4 mm set as the least feature this machine prints"
    )


def _unresolved(result: Any) -> str:
    row = _press(result)
    assert row["resolved"] is False, row
    assert "ribbed" not in row
    assert "intended" not in _verdicts(result)
    return row["reason"]


BAD = [
    ("rib count", lambda: (_ring(), _ribbed(ribs=COUNT + 1)), "groups joined by shared edges, not the"),
    ("two tip radii", lambda: (_ring(tips={2: 25.8}), _ribbed([p for i, d in enumerate(_angles())
        for p in _rib_patches(d, 25.8 if i == 2 else TIP)] + [_seat_patch()])), "aren't of one radius"),
    ("orphan flank", lambda: (_ring(stub=True), _ribbed([*_ribbed()["locator"]["patches"],
        _patch("plane", (26.35, 0.3, 5.0), (0.0, 1.0, 0.0), 180.0 / COUNT, "flank")])), "shares no edge"),
    ("flank outside the annulus", lambda: (_ring(), _ribbed([*_ribbed()["locator"]["patches"],
        _patch("plane", (28.0, 0.0, 10.0), (0.0, 0.0, 1.0), 0.0, "flank")])), "lies across its axis"),
    ("seat named a flank", lambda: (_ring(), _ribbed([*_ribbed()["locator"]["patches"],
        {**_seat_patch(), "region": "flank"}])), "isn't a plane"),
    ("no seat", lambda: (_ring(), _ribbed([p for d in _angles() for p in _rib_patches(d)])), "names no seat"),
    ("a rib without its flanks", lambda: (_ring(), _ribbed([_rib_patches(0.0)[0], *[p for d in _angles()[1:]
        for p in _rib_patches(d)], _seat_patch()])), "hold no flank, so they show no rib"),
    ("no region", lambda: (_ring(), _ribbed([*_ribbed()["locator"]["patches"],
        {k: v for k, v in _seat_patch().items() if k != "region"}])), "names no region"),
]  # fmt: skip
"""A ribbed bore whose rib set doesn't hold, F5, and what the reason says."""


@pytest.mark.parametrize(("make", "says"), [case[1:] for case in BAD], ids=[case[0] for case in BAD])
def test_a_ribbed_bore_whose_rib_set_doesn_t_hold_is_unresolved_and_credits_nothing(
    tmp_path: Any, make: Any, says: str
) -> None:
    world = World(tmp_path)
    ring, seat = make()
    scene = _scene(world, ring, _bearing(), seat)

    result = _judged(world, scene)

    assert result.status.value == "fail"
    assert says in _unresolved(result)


def test_a_flank_beyond_the_seat_is_unresolved(tmp_path: Any) -> None:
    """F5: a ``flank`` patch on a plane beyond R_seat, a flat cut on the ring's outside, lies outside the annulus
    between the tips and the seats."""
    from OCP.BRepAlgoAPI import BRepAlgoAPI_Cut
    from OCP.BRepPrimAPI import BRepPrimAPI_MakeBox
    from OCP.gp import gp_Pnt

    world = World(tmp_path)
    ring = _unified(
        BRepAlgoAPI_Cut(_ring(), BRepPrimAPI_MakeBox(gp_Pnt(29.5, -3, -1), gp_Pnt(31, 3, 11)).Shape()).Shape()
    )
    flat = _patch("plane", (29.5, 0.0, 5.0), (1.0, 0.0, 0.0), 0.0, "flank")
    scene = _scene(world, ring, _bearing(), _ribbed([*_ribbed()["locator"]["patches"], flat]))

    assert "doesn't lie wholly between its tips and its seats" in _unresolved(_judged(world, scene))


def test_a_stated_hole_size_the_tips_don_t_measure_leaves_the_fit_unresolved(tmp_path: Any) -> None:
    """The tips measure 51.5 mm across; limits that give a hole of 51.6 to 52.6 don't hold them, so the fit is
    unresolved, with both diameters in its reason, and nothing is credited."""
    world = World(tmp_path)
    scene = _scene(world, _ring(), _bearing(), _ribbed())
    stated = {
        **LIMITS,
        "limits": {**LIMITS["limits"], "b": {"size_mm": 52.1, "lower_mm": -0.5, "upper_mm": 0.5}},
    }
    stated["limits"]["a"] = {"size_mm": 53.0, "lower_mm": -0.013, "upper_mm": 0.0}

    reason = _unresolved(_judged(world, scene, _interfaces(stated)))

    assert "measured tip diameter, 51.500000 mm, lies outside the 51.6 to 52.6 mm" in reason


def test_ribs_on_both_ends_of_one_fit_are_unresolved(tmp_path: Any) -> None:
    world = World(tmp_path)
    scene = _scene(world, _ring(), _bearing(), _ribbed(), od={**OD, "kind": "ribbed_bore", "ribs": 1})

    assert "ribs on both ends" in _unresolved(_judged(world, scene))


def test_a_ribbed_bore_s_unordered_limits_still_explain_no_depth(tmp_path: Any) -> None:
    """F7: limits whose lower deviation exceeds the upper on the hole's side state no interval, so no surfaces are
    read, every rib's component is unexplained and the result names the unordered side, where the same ribs under
    ordered limits pass."""
    from benchhand_contracts.models.project.interfaces_schema import ProjectInterface

    world = World(tmp_path)
    scene = _scene(world, _ring(), _bearing(), _ribbed())
    inverted = {**LIMITS["limits"], "b": {"size_mm": 51.5, "lower_mm": 0.5, "upper_mm": -0.5}}
    value = {**_interfaces()["IF-011"].model_dump(mode="json"), "fit": {"hole": "b", "limits": inverted}}
    interfaces = {"IF-011": ProjectInterface.model_validate(value)}

    ordered = _judged(world, scene)
    result = _judged(world, scene, interfaces)

    assert ordered.status.value == "pass"
    assert (result.status.value, result.reason) == ("fail", "interference.fit_limits_unordered")
    assert "press_fits" not in result.report


def _sweep(world: World, scene: dict[str, Any], interfaces: dict[str, Any]) -> dict[str, dict[str, Any]]:
    """The subjects of a sweep that turns the bearing in the ring about its axis, 0 to 30 degrees."""
    from benchhand_contracts.models.project.assembly_schema import ProjectJoint
    from benchhand_core.checks.sweep import sweep_input

    joint = ProjectJoint.model_validate(
        {"type": "revolute", "parent": "ring", "child": "bearing", "axis": [0.0, 0.0, 1.0],
         "origin": [0.0, 0.0, 0.0], "nominal": 0.0, "range": [0.0, 30.0]}
    )  # fmt: skip
    request = {
        **sweep_input({"j-001": joint}, scene["instances"], interfaces, scene["geometry"]),
        "features": scene["features"],
    }
    return {f"{each['joint']}/{each['side']}": each for each in world.values(request)["subjects"]}


def test_in_a_sweep_the_ribs_stay_intended_as_the_bearing_turns(tmp_path: Any) -> None:
    """The bearing turns in the ring about the fit's axis: at every sample each rib's component lies on the rib set
    and the bearing's outer diameter within the limits, so the side that travels doesn't collide, but the engaged fit
    bounds no interval between samples, so it is unknown with its intervals unbounded. The fit's surfaces carry the
    hole's diameter range."""
    world = World(tmp_path)
    scene = _scene(world, _ring(), _bearing(), _ribbed())

    subjects = _sweep(world, scene, _interfaces())

    high = subjects["j-001/high"]
    assert (high["status"], high["reason"]) == ("unknown", "sweep.clearance_unbounded"), high
    assert high["unbounded"]
    (left_out,) = high["left_out"]
    assert left_out["surfaces"]["hole_diameter_mm"] == {
        "min": pytest.approx(51.0),
        "max": pytest.approx(52.0),
    }


def test_in_a_sweep_a_collision_beside_the_ribs_fails_at_nominal(tmp_path: Any) -> None:
    """F2 in a sweep: the lug that sinks into the ring's wall past the seat, apart from every rib, explains nothing,
    so the side with no travel collides at its first pose."""
    world = World(tmp_path)
    scene = _scene(world, _ring(), _bearing(lug=(180.0 / COUNT, 25.9, 27.0, 0.4, 6.0)), _ribbed())

    low = _sweep(world, scene, _interfaces(_wide()))["j-001/low"]

    assert (low["status"], low["reason"], low["collision"]["pose"]) == ("fail", "sweep.collision", 0.0)


def _walls(world: World, ring: Any, seat: dict[str, Any] | None) -> dict[str, Any]:
    geometry = [world.part(RING, ring)]
    request: dict[str, Any] = {"operation": "wall_thickness", "geometry": geometry, "parts": [RING]}
    if seat is not None:
        path = world.snapshot / "features.json"
        path.write_text(json.dumps({"format": "benchhand.features/1",
                                    "parts": {RING: {"features": {"bearing_seat": seat}}}}), encoding="utf-8")  # fmt: skip
        request["features"] = {"path": str(path), "sha256": hashlib.sha256(path.read_bytes()).hexdigest()}
    (row,) = world.values(request)["parts"]
    return row


def test_wall_thickness_sets_the_rays_between_two_faces_of_a_rib_set_apart(tmp_path: Any) -> None:
    """The ribs are about 0.3 to 0.5 mm across, thinner than any other wall of the ring: with the ribbed bore named,
    the rays across them are rib rays, the shortest ray of the sample is among them, and every other ray is at least
    the ring's 3.5 mm wall less its ribs' roots. Without features, no ray is set apart."""
    world = World(tmp_path)
    ring = _ring()

    named = _walls(world, ring, _ribbed())
    (tmp_path / "plain").mkdir()
    plain = _walls(World(tmp_path / "plain"), ring, None)

    ribs = named["ribs"]
    assert ribs["features"] == ["bearing_seat"] and "unresolved" not in ribs
    assert ribs["rays"] > 0
    assert 0.3 <= ribs["min_mm"] < 0.5
    assert ribs["min_mm"] == named["sampled_min_mm"] == plain["sampled_min_mm"]
    assert ribs["unribbed_min_mm"] > 1.0
    assert "ribs" not in plain


def test_a_ribbed_bore_that_doesn_t_resolve_sets_no_ray_apart(tmp_path: Any) -> None:
    world = World(tmp_path)

    row = _walls(world, _ring(), _ribbed(ribs=COUNT + 1))

    assert row["ribs"]["features"] == [] and row["ribs"]["rays"] == 0
    assert "min_mm" not in row["ribs"]
    assert row["ribs"]["unribbed_min_mm"] == row["sampled_min_mm"]
    ((unresolved),) = row["ribs"]["unresolved"]
    assert unresolved["feature"] == "bearing_seat" and "not the" in unresolved["reason"]


def test_a_ribbed_bore_table_is_checked_and_stored_with_its_ribs(tmp_path: Any) -> None:
    """A part.toml ``[features]`` table's ``ribbed_bore`` holds its kind's geometry, and is stored with its ``ribs``;
    one whose count its rib set doesn't fall into is ``kernel.features_invalid``."""
    from benchhand_kernel import features, record_features

    world = World(tmp_path)
    shape = _read_back(world, _ring())
    table = {
        "bearing_seat": {"kind": "ribbed_bore", "ribs": COUNT, "patches": _ribbed()["locator"]["patches"]}
    }

    stored = features.from_record(table)
    features.located(stored, shape, features.TABLE)
    record_features.check(stored, shape)

    assert stored["bearing_seat"]["ribs"] == COUNT
    wrong = features.from_record({"bearing_seat": {**table["bearing_seat"], "ribs": 2}})
    with pytest.raises(features.FeaturesInvalid, match="not the 2 ribs it states"):
        record_features.check(wrong, shape)


def _read_back(world: World, shape: Any) -> Any:
    """``shape`` as its STEP reads back, as the build checks a table against it."""
    from benchhand_kernel import measure, step

    entry = world.part(RING, shape)
    return measure.compound([step.read_shape(Path(entry["step"]["path"]))[1]])
