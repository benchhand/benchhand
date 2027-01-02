# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""A press fit that states its limits explains each overlap component on its mating surfaces (bead bhn-5ecrd, the
lead's D18; provider protocol 2.31.0), through the real provider and the core's judgement.

`task kernel-test -- build123d providers/kernel/tests/kernel/test_press_fit.py`. The scenes are synthetic, built
like gate-test's crush ribs: a ring with a bore of radius 5 over z 0 to 10 (``RNG-0001``) and a collar
(``COL-0001``), a journal of radius 4.9 with ribs that reach 0.3 mm into the bore, and for the shoulder cases a
flange of radius 8 that sinks 0.2 mm into the ring's top. IF-012's limits give a hole of 10 to 10.015 and a shaft of
10.55 to 10.65, so the most it explains is half of 10.65 less 10, 0.325 mm. The sweep tests need pin and python-fcl,
which only the build123d environment holds."""

from __future__ import annotations

import hashlib
import json
import math
import os
from typing import Any

import pytest
from test_inspect import IDENTITY, World

pytestmark = pytest.mark.skipif(
    os.environ.get("BENCHHAND_KERNEL_SUITE") != "build123d",
    reason="the scenes are built with OCP, and the sweep needs pin and python-fcl",
)

RING, COLLAR = "RNG-0001", "COL-0001"
LIMITS = {
    "hole": "a",
    "limits": {
        "a": {"size_mm": 10.0, "lower_mm": 0.0, "upper_mm": 0.015},
        "b": {"size_mm": 10.6, "lower_mm": -0.05, "upper_mm": 0.05},
    },
}
SHALLOW, DEEP = 5.3, 5.5
"""How far out a rib's top lies: 0.3 mm into the bore, within IF-012's 0.325, or 0.5 mm, past it."""
BORE = {"kind": "bore", "source": "drawing_features", "locator": {"patches": [
    {"support_type": "cylinder", "point_mm": [0.0, 5.0, 5.0], "normal": [0.0, -1.0, 0.0]}
]}}  # fmt: skip


def _cylinder(radius: float, z: float, height: float) -> Any:
    from OCP.BRepPrimAPI import BRepPrimAPI_MakeCylinder
    from OCP.gp import gp_Ax2, gp_Dir, gp_Pnt

    return BRepPrimAPI_MakeCylinder(gp_Ax2(gp_Pnt(0, 0, z), gp_Dir(0, 0, 1)), radius, height).Shape()


def _turned(point: tuple[float, float, float], degrees: float) -> list[float]:
    turn = math.radians(degrees)
    x, y, z = point
    return [x * math.cos(turn) - y * math.sin(turn), x * math.sin(turn) + y * math.cos(turn), z]


def _rib(degrees: float, top: float, high: float, low: float = 1.0) -> Any:
    """A rib 0.6 mm wide from radius 4.8 out to ``top``, from z ``low`` up to ``high``, turned ``degrees`` about z."""
    from OCP.BRepBuilderAPI import BRepBuilderAPI_Transform
    from OCP.BRepPrimAPI import BRepPrimAPI_MakeBox
    from OCP.gp import gp_Ax1, gp_Dir, gp_Pnt, gp_Trsf

    turn = gp_Trsf()
    turn.SetRotation(gp_Ax1(gp_Pnt(0, 0, 0), gp_Dir(0, 0, 1)), math.radians(degrees))
    rib = BRepPrimAPI_MakeBox(gp_Pnt(4.8, -0.3, low), top - 4.8, 0.6, high - low).Shape()
    return BRepBuilderAPI_Transform(rib, turn, True).Shape()


def _patches(degrees: float, top: float, high: float, low: float = 1.0) -> list[dict[str, Any]]:
    """A witness on each face of the rib that lies in the ring: its top, its sides, its lower end and, when the
    flange doesn't swallow it, its upper end."""
    across = (5.0 + top) / 2
    faces = [
        ((top, 0.0, 5.0), (1.0, 0.0, 0.0)),
        ((across, 0.3, 5.0), (0.0, 1.0, 0.0)),
        ((across, -0.3, 5.0), (0.0, -1.0, 0.0)),
        ((across, 0.0, low), (0.0, 0.0, -1.0)),
    ]
    if high < 9.8:
        faces.append(((across, 0.0, high), (0.0, 0.0, 1.0)))
    return [
        {"support_type": "plane", "point_mm": _turned(point, degrees), "normal": _turned(normal, degrees)}
        for point, normal in faces
    ]


def _collar(ribs: list[tuple[float, ...]], flange: bool) -> tuple[Any, dict[str, Any]]:
    """The collar with ``ribs``, each ``(degrees, top, high)`` or ``(degrees, top, high, low)``, and its ``ribs``
    feature."""
    from OCP.BRepAlgoAPI import BRepAlgoAPI_Fuse

    shape = _cylinder(4.9, 0.0, 10.0)
    for each in ribs:
        shape = BRepAlgoAPI_Fuse(shape, _rib(*each)).Shape()
    if flange:
        shape = BRepAlgoAPI_Fuse(shape, _cylinder(8.0, 9.8, 1.2)).Shape()
    patches = [patch for each in ribs for patch in _patches(*each)]
    return shape, {"kind": "ribs", "source": "drawing_features", "locator": {"patches": patches}}


def _ring(chamfer: float = 0.0) -> Any:
    """The ring, with a chamfer of ``chamfer`` mm on its bore's lower edge when it is more than 0."""
    from OCP.BRepAdaptor import BRepAdaptor_Curve
    from OCP.BRepAlgoAPI import BRepAlgoAPI_Cut
    from OCP.BRepFilletAPI import BRepFilletAPI_MakeChamfer
    from OCP.TopAbs import TopAbs_EDGE
    from OCP.TopExp import TopExp_Explorer
    from OCP.TopoDS import TopoDS

    ring = BRepAlgoAPI_Cut(_cylinder(10.0, 0.0, 10.0), _cylinder(5.0, -1.0, 12.0)).Shape()
    if chamfer <= 0.0:
        return ring
    cut = BRepFilletAPI_MakeChamfer(ring)
    edges = TopExp_Explorer(ring, TopAbs_EDGE)
    while edges.More():
        edge = (getattr(TopoDS, "Edge_s", None) or TopoDS.Edge)(edges.Current())
        curve = BRepAdaptor_Curve(edge)
        start = curve.Value(curve.FirstParameter())
        if abs(start.Z()) < 1e-9 and abs(math.hypot(start.X(), start.Y()) - 5.0) < 1e-6:
            cut.Add(chamfer, edge)
        edges.Next()
    return cut.Shape()


def _pocketed_ring(low: float, high: float) -> Any:
    """A thin ring, its bore of radius 5 and its outside of 5.28, over z 0 to 10, with a pocket sealed in its wall: x
    5.08 to 5.16, y -0.4 to 0.4 and z ``low`` to ``high``. A rib reaching 5.3 mm meets the bore, crosses the pocket and
    meets the wall beyond it."""
    from OCP.BRepAlgoAPI import BRepAlgoAPI_Cut
    from OCP.BRepPrimAPI import BRepPrimAPI_MakeBox
    from OCP.gp import gp_Pnt

    ring = BRepAlgoAPI_Cut(_cylinder(5.28, 0.0, 10.0), _cylinder(5.0, -1.0, 12.0)).Shape()
    pocket = BRepPrimAPI_MakeBox(gp_Pnt(5.08, -0.4, low), gp_Pnt(5.16, 0.4, high)).Shape()
    return BRepAlgoAPI_Cut(ring, pocket).Shape()


def _scene(
    world: World,
    collar: tuple[Any, dict[str, Any]],
    placement: list[float] = IDENTITY,
    ring: Any = None,
    bore: dict[str, Any] = BORE,
) -> dict[str, Any]:
    """The geometry, the instances and the features file of a ring with its ``bore`` feature and ``collar``, a shape
    and its ribs feature (:func:`_collar`), both at ``placement``."""
    from benchhand_contracts.models.project.assembly_schema import ProjectRole
    from benchhand_core.kernel.scene import Instance

    shape, ribs_feature = collar
    path = world.snapshot / "features.json"
    document = {
        "format": "benchhand.features/1",
        "parts": {RING: {"features": {"bore": bore}}, COLLAR: {"features": {"ribs": ribs_feature}}},
    }
    path.write_text(json.dumps(document), encoding="utf-8")
    return {
        "geometry": [world.part(RING, _ring() if ring is None else ring), world.part(COLLAR, shape)],
        "instances": [
            Instance("collar", COLLAR, ProjectRole.product, tuple(placement)),
            Instance("ring", RING, ProjectRole.product, tuple(placement)),
        ],
        "features": {"path": str(path), "sha256": hashlib.sha256(path.read_bytes()).hexdigest()},
    }


def _interfaces(limits: bool = True, stated: dict[str, Any] = LIMITS) -> dict[str, Any]:
    from benchhand_contracts.models.project.interfaces_schema import ProjectInterface

    value: dict[str, Any] = {
        "kind": "fit",
        "a": {"occ": "ring", "feature": "bore"},
        "b": {"occ": "collar", "feature": "ribs"},
        "fit": stated if limits else {"hole": "a"},
    }
    return {"IF-012": ProjectInterface.model_validate(value)}


def _judged(world: World, scene: dict[str, Any], interfaces: dict[str, Any]) -> Any:
    """The core's ``no_interference`` result of the pair, from the provider's reply to the request a build sends."""
    return _inspected(world, scene, interfaces)[0]


def _inspected(world: World, scene: dict[str, Any], interfaces: dict[str, Any]) -> tuple[Any, Any]:
    """:func:`_judged`'s result, with the provider's reply it was judged from."""
    from benchhand_contracts.models.provider.protocol_schema import KernelInterferenceOutput
    from benchhand_core.checks.interference import interference_input, interference_results, surface_fits

    pairs = [("collar", "ring")]
    fits = surface_fits(scene["instances"], interfaces, pairs)
    request = interference_input(scene["instances"], scene["geometry"], pairs, fits, scene["features"])
    output = KernelInterferenceOutput.model_validate(world.inspect(request).result["output"])
    (result,) = interference_results(pairs, output.values.pairs, scene["instances"], interfaces)
    return result, output


def _verdicts(result: Any) -> list[tuple[str, str | None]]:
    return sorted((each["verdict"], each["interface"]) for each in result.report["components"])


@pytest.mark.parametrize("joined", [False, True], ids=["apart", "joined"])
def test_the_ribs_of_a_press_fit_are_intended_and_the_shoulder_beside_them_still_fails(
    tmp_path: Any, joined: bool
) -> None:
    """D18's deciding case: four ribs and a flange that sinks into the ring. Joined, the first rib runs up into the
    flange, so its overlap and the shoulder's are one component, which fails whole; the other ribs are still credited."""
    world = World(tmp_path)
    first = (0.0, SHALLOW, 10.5 if joined else 9.0)
    ribs = [first, *((degrees, SHALLOW, 9.0) for degrees in (90.0, 180.0, 270.0))]

    result = _judged(world, _scene(world, _collar(ribs, flange=True)), _interfaces())

    assert (result.check, result.subject, result.status.value, result.reason) == (
        "no_interference",
        "collar+ring",
        "fail",
        None,
    )
    ribs_credited = 3 if joined else 4
    assert _verdicts(result) == [("intended", "IF-012")] * ribs_credited + [("unintended", None)]
    shoulder = max(result.report["components"], key=lambda each: each["volume_mm3"])
    assert (shoulder["verdict"], shoulder["bbox"]["max"][0] > 7.9) == ("unintended", True)


def test_a_rib_deeper_than_the_limits_allow_fails_and_the_others_are_credited(tmp_path: Any) -> None:
    world = World(tmp_path)
    ribs = [(0.0, DEEP, 9.0), *((degrees, SHALLOW, 9.0) for degrees in (90.0, 180.0, 270.0))]

    result = _judged(world, _scene(world, _collar(ribs, flange=False)), _interfaces())

    assert result.status.value == "fail"
    deep = max(result.report["components"], key=lambda each: each["volume_mm3"])
    assert (deep["verdict"], deep["bbox"]["max"][0] > 5.45) == ("unintended", True)
    assert _verdicts(result) == [("intended", "IF-012")] * 3 + [("unintended", None)]
    assert result.report["press_fits"] == [
        {"interface": "IF-012", "max_depth_mm": pytest.approx(0.325), "resolved": True}
    ]


TILTED = [1.0, 0.0, 0.0, 7.0, 0.0, 0.8, -0.6, -3.0, 0.0, 0.6, 0.8, 2.0, 0.0, 0.0, 0.0, 1.0]
"""A turn about x and a move: the bore's axis is no longer a world axis."""


def test_the_ribs_read_the_same_with_the_pair_turned_and_moved(tmp_path: Any) -> None:
    world = World(tmp_path)
    ribs = [(0.0, DEEP, 9.0), *((degrees, SHALLOW, 9.0) for degrees in (90.0, 180.0, 270.0))]

    result = _judged(world, _scene(world, _collar(ribs, flange=False), TILTED), _interfaces())

    assert _verdicts(result) == [("intended", "IF-012")] * 3 + [("unintended", None)]


def test_a_rib_that_runs_past_the_bore_onto_its_chamfer_is_not_credited_and_one_that_ends_at_the_edge_is(
    tmp_path: Any,
) -> None:
    """The rib runs from below the ring up to z 9. Where the bore ends square, its overlap ends at the ring's lower
    face, at the bore's edge. Where a 0.5 mm chamfer cuts the edge, the rib sinks into the chamfer too, beyond the
    bore's face: the whole component is read, so none of it is credited."""

    ribs = [(0.0, SHALLOW, 9.0, -1.0)]
    found = {}
    for name, ring in (("square", _ring()), ("chamfered", _ring(0.5))):
        (tmp_path / name).mkdir()
        world = World(tmp_path / name)
        found[name] = _verdicts(
            _judged(world, _scene(world, _collar(ribs, flange=False), ring=ring), _interfaces())
        )

    assert found == {"square": [("intended", "IF-012")], "chamfered": [("unintended", None)]}


LEAD_IN = {"support_type": "cone", "point_mm": [0.0, 5.25, 0.25], "normal": [0.0, -0.5**0.5, -0.5**0.5],
           "region": "lead_in"}  # fmt: skip
"""A witness on the 0.5 mm chamfer of the ring's bore, :func:`_ring`'s, at 90 degrees: its lead-in."""


@pytest.mark.parametrize(
    ("lead_in", "credited"),
    [(LEAD_IN, True), ({**LEAD_IN, "region": "cheek"}, False)],
    ids=["a lead-in", "no lead-in"],
)
def test_a_rib_that_runs_onto_the_bore_s_chamfer_is_credited_when_the_bore_names_it_as_its_lead_in(
    tmp_path: Any, lead_in: dict[str, Any], credited: bool
) -> None:
    """Bead bhn-4umo9, the design note's chamfer case: the rib runs from below the ring onto the chamfer of its bore.
    Named as the bore's lead-in, the chamfer is one of the bore's faces, so the rib is credited at its reach past the
    bore's radius. On main a cone in the bore's feature left the fit unresolved, a false fail. A cone patch of another
    region is still one of the bore's cylinders, and it isn't one, so the fit is unresolved and says why."""
    world = World(tmp_path)
    bore = {**BORE, "locator": {"patches": [*BORE["locator"]["patches"], lead_in]}}

    result = _judged(
        world,
        _scene(world, _collar([(0.0, SHALLOW, 9.0, -1.0)], flange=False), ring=_ring(0.5), bore=bore),
        _interfaces(),
    )

    if credited:
        assert (result.status.value, _verdicts(result)) == ("pass", [("intended", "IF-012")])
        assert result.report["press_fits"] == [
            {"interface": "IF-012", "max_depth_mm": pytest.approx(0.325), "resolved": True}
        ]
    else:
        assert (result.status.value, _verdicts(result)) == ("fail", [("unintended", None)])
        assert result.report["press_fits"] == [
            {
                "interface": "IF-012",
                "max_depth_mm": pytest.approx(0.325),
                "resolved": False,
                "reason": "a face of the bore isn't a cylinder",
            }
        ]


def test_a_lead_in_that_isn_t_a_cone_of_the_bore_leaves_the_fit_unresolved(tmp_path: Any) -> None:
    """A ``lead_in`` patch on the ring's lower face, a plane, is no lead-in: the fit is unresolved, credits nothing, and
    its row says why."""
    world = World(tmp_path)
    plane = {
        "support_type": "plane",
        "point_mm": [0.0, 7.5, 0.0],
        "normal": [0.0, 0.0, -1.0],
        "region": "lead_in",
    }
    bore = {**BORE, "locator": {"patches": [*BORE["locator"]["patches"], plane]}}

    result = _judged(
        world, _scene(world, _collar([(0.0, SHALLOW, 9.0)], flange=False), bore=bore), _interfaces()
    )

    assert (result.status.value, _verdicts(result)) == ("fail", [("unintended", None)])
    (row,) = result.report["press_fits"]
    assert (row["resolved"], row["reason"]) == (False, "a lead-in of the bore isn't a cone")


BEARING_BORE = {"kind": "bore", "source": "record", "locator": {"patches": [
    {"support_type": "cylinder", "point_mm": [0.0, 20.0, 5.0], "normal": [0.0, -1.0, 0.0]}
]}}  # fmt: skip
IF_012 = {
    "hole": "a",
    "limits": {
        "a": {"size_mm": 40.0, "lower_mm": -0.012, "upper_mm": 0.0},
        "b": {"size_mm": 40.5, "lower_mm": -0.5, "upper_mm": 0.5},
    },
}
"""gate-test's IF-012 limits, from v36: the most they explain is half of 41.0 less 39.988, 0.506 mm."""


def _bearing() -> Any:
    """A bearing's inner race, as gate-test's GHA-0101: its bore of radius 20 and its outside of 26, over z 0 to 10."""
    from OCP.BRepAlgoAPI import BRepAlgoAPI_Cut

    return BRepAlgoAPI_Cut(_cylinder(26.0, 0.0, 10.0), _cylinder(20.0, -1.0, 12.0)).Shape()


def _flatted_collar() -> tuple[Any, dict[str, Any]]:
    """A copy of gate-test's GHA-0001 journal: a cylinder of radius 20.25 from z -2 to 8, a 0.8 mm lead-in chamfer at
    its top, and 12 flats at 19.86 mm between its 12 ribs, so each rib is a tip of radius 20.25 between two flats, and
    its ``bearing_journal`` feature, a shaft: every tip, every flat and the lead-in cone."""
    from OCP.BRepAdaptor import BRepAdaptor_Curve
    from OCP.BRepAlgoAPI import BRepAlgoAPI_Cut
    from OCP.BRepBuilderAPI import BRepBuilderAPI_Transform
    from OCP.BRepFilletAPI import BRepFilletAPI_MakeChamfer
    from OCP.BRepPrimAPI import BRepPrimAPI_MakeBox
    from OCP.gp import gp_Ax1, gp_Dir, gp_Pnt, gp_Trsf
    from OCP.TopAbs import TopAbs_EDGE
    from OCP.TopExp import TopExp_Explorer
    from OCP.TopoDS import TopoDS

    journal = _cylinder(20.25, -2.0, 10.0)
    cut = BRepFilletAPI_MakeChamfer(journal)
    edges = TopExp_Explorer(journal, TopAbs_EDGE)
    while edges.More():
        edge = (getattr(TopoDS, "Edge_s", None) or TopoDS.Edge)(edges.Current())
        curve = BRepAdaptor_Curve(edge)
        if abs(curve.Value(curve.FirstParameter()).Z() - 8.0) < 1e-9:
            cut.Add(0.8, edge)
        edges.Next()
    shape = cut.Shape()
    patches = []
    for rib in range(12):
        tip, flat = 30.0 * rib + 7.5, 30.0 * rib + 22.5  # clear of the cylinder's seam, at 0 degrees
        turn = gp_Trsf()
        turn.SetRotation(gp_Ax1(gp_Pnt(0, 0, 0), gp_Dir(0, 0, 1)), math.radians(flat))
        box = BRepPrimAPI_MakeBox(gp_Pnt(19.86, -15.0, -3.0), gp_Pnt(30.0, 15.0, 9.0)).Shape()
        shape = BRepAlgoAPI_Cut(shape, BRepBuilderAPI_Transform(box, turn, True).Shape()).Shape()
        patches += [
            {"support_type": "cylinder", "point_mm": _turned((20.25, 0.0, 3.0), tip), "normal": _turned((1, 0, 0), tip)},
            {"support_type": "plane", "point_mm": _turned((19.86, 0.0, 3.0), flat), "normal": _turned((1, 0, 0), flat)},
        ]  # fmt: skip
    side = 0.5**0.5
    cone = {"point_mm": _turned((19.85, 0.0, 7.6), 7.5), "normal": _turned((side, 0.0, side), 7.5)}
    patches.append({"support_type": "cone", **cone})
    return shape, {"kind": "shaft", "source": "record", "locator": {"patches": patches}}


def test_a_copy_of_if_012_credits_all_12_collar_ribs_with_their_flats_and_lead_in_cone(tmp_path: Any) -> None:
    """The design note's P2 (bead bhn-4umo9): the 12 ribs of the collar's journal sink 0.25 mm into the bearing's
    bore, each with its two flats and the lead-in cone above it. The cone faces away from the axis, as a cylinder of
    the journal does, so all 12 are intended at 0.25 mm against IF-012's 0.506. On main a cone explained nothing, so
    none was. Each rib's measured depth, not just the limit, is read: the tips' 0.25 mm, within the bound's rounding."""
    world = World(tmp_path)

    scene = _scene(world, _flatted_collar(), ring=_bearing(), bore=BEARING_BORE)
    result, output = _inspected(world, scene, _interfaces(stated=IF_012))

    assert (result.status.value, result.reason) == ("pass", None), result.message
    assert _verdicts(result) == [("intended", "IF-012")] * 12
    (pair,) = output.values.pairs
    depths = [reading.depth_mm for each in pair.components for reading in each.surfaces or []]
    assert len(depths) == 12
    assert all(0.25 <= each <= 0.26 for each in depths), depths
    assert result.report["press_fits"] == [
        {"interface": "IF-012", "max_depth_mm": pytest.approx(0.506), "resolved": True}
    ]


def test_a_rib_with_a_face_its_feature_doesnt_name_is_not_credited(tmp_path: Any) -> None:
    """The second witness, on the first rib's side, is left out: that face of its overlap comes from no face the fit
    names, so the rib is a collision, and the rib whose faces are all named is still credited."""
    world = World(tmp_path)
    ribs = [(0.0, SHALLOW, 9.0), (180.0, SHALLOW, 9.0)]

    shape, feature = _collar(ribs, flange=False)
    del feature["locator"]["patches"][1]

    result = _judged(world, _scene(world, (shape, feature)), _interfaces())

    assert result.status.value == "fail"
    assert _verdicts(result) == [("intended", "IF-012"), ("unintended", None)]


def test_a_rib_that_crosses_a_pocket_in_the_wall_is_credited_only_where_it_meets_the_bore(
    tmp_path: Any,
) -> None:
    """The ring's wall holds a sealed pocket, so the rib's overlap is two components: one on the bore, ending at the
    pocket, and one beyond the pocket, where the rib meets the wall's far side. That one lies over the bore and within
    the depth, but touches no face of it: it is a collision."""
    world = World(tmp_path)

    scene = _scene(world, _collar([(0.0, SHALLOW, 9.0)], flange=False), ring=_pocketed_ring(0.5, 9.5))
    result = _judged(world, scene, _interfaces())

    assert result.status.value == "fail"
    found = sorted((each["bbox"]["max"][0] < 5.1, each["verdict"]) for each in result.report["components"])
    assert found == [(False, "unintended"), (True, "intended")]


def test_a_component_joined_to_a_collision_beyond_a_pocket_fails_whole_and_a_clean_rib_is_credited(
    tmp_path: Any,
) -> None:
    """The pocket ends inside the rib's length, so the rib's overlap on the bore and the one beyond the pocket join
    above and below it. The joined component meets the bore but holds the far-wall collision, so it fails whole; the
    rib opposite, clear of the pocket, is credited."""
    world = World(tmp_path)
    ribs = [(0.0, SHALLOW, 9.0), (180.0, SHALLOW, 9.0)]

    scene = _scene(world, _collar(ribs, flange=False), ring=_pocketed_ring(2.0, 8.0))
    result = _judged(world, scene, _interfaces())

    assert result.status.value == "fail"
    found = sorted((each["bbox"]["min"][0] > 0.0, each["verdict"]) for each in result.report["components"])
    assert found == [(False, "intended"), (True, "unintended")]


def test_limits_whose_lower_deviation_exceeds_the_upper_explain_no_depth(tmp_path: Any) -> None:
    """The shaft's limits run from 1.0 down to 0.5 mm, an empty interval: read as written they'd explain 0.55 mm and
    credit even the deep rib. They explain nothing past today's one component, and the result names them."""
    from benchhand_contracts.models.project.interfaces_schema import ProjectInterface

    world = World(tmp_path)
    ribs = [(0.0, DEEP, 9.0), *((degrees, SHALLOW, 9.0) for degrees in (90.0, 180.0, 270.0))]
    inverted = {**LIMITS["limits"], "b": {"size_mm": 10.6, "lower_mm": 1.0, "upper_mm": 0.5}}
    value = {**_interfaces()["IF-012"].model_dump(mode="json"), "fit": {"hole": "a", "limits": inverted}}

    result = _judged(
        world, _scene(world, _collar(ribs, flange=False)), {"IF-012": ProjectInterface.model_validate(value)}
    )

    assert (result.status.value, result.reason) == ("fail", "interference.fit_limits_unordered")
    assert "intended" not in {each["verdict"] for each in result.report["components"]}
    assert "IF-012" in result.message


def test_a_fit_without_limits_still_accounts_for_its_largest_component_only(tmp_path: Any) -> None:
    world = World(tmp_path)
    ribs = [(degrees, SHALLOW, 9.0) for degrees in (0.0, 90.0, 180.0, 270.0)]

    result = _judged(world, _scene(world, _collar(ribs, flange=False)), _interfaces(limits=False))

    assert result.status.value == "fail"
    assert _verdicts(result) == [("unintended", None)] * 3 + [("unlocalized", "IF-012")]
    assert "press_fits" not in result.report


def _sweep(world: World, scene: dict[str, Any], interfaces: dict[str, Any]) -> dict[str, dict[str, Any]]:
    """The subjects of a sweep that slides the collar off centre along x, 0 to 0.5 mm, by ``joint/side``."""
    from benchhand_contracts.models.project.assembly_schema import ProjectJoint
    from benchhand_core.checks.sweep import sweep_input

    joint = ProjectJoint.model_validate(
        {
            "type": "prismatic",
            "parent": "ring",
            "child": "collar",
            "axis": [1.0, 0.0, 0.0],
            "origin": [0.0, 0.0, 0.0],
            "nominal": 0.0,
            "range": [0.0, 0.5],
        }
    )
    request = {
        **sweep_input({"j-001": joint}, scene["instances"], interfaces, scene["geometry"]),
        "features": scene["features"],
    }
    values = world.values(request)
    return {f"{each['joint']}/{each['side']}": each for each in values["subjects"]}


def test_in_a_sweep_the_engaged_ribs_are_left_out_and_the_collar_slipping_off_centre_collides(
    tmp_path: Any,
) -> None:
    """At nominal the ribs sit in the bore and are intended, so the low side, which has no travel, passes with the
    fit left out. Sliding off centre, the rib opposite sinks past 0.325 mm and the journal meets the bore: a collision
    within the first 0.1 mm, not at nominal."""
    world = World(tmp_path)
    ribs = [(degrees, SHALLOW, 9.0) for degrees in (0.0, 90.0, 180.0, 270.0)]
    scene = _scene(world, _collar(ribs, flange=False))

    subjects = _sweep(world, scene, _interfaces())

    row = {
        "id": "IF-012",
        "kind": "fit",
        "a": "ring",
        "b": "collar",
        "surfaces": {
            "hole": "ring",
            "hole_feature": "bore",
            "shaft_feature": "ribs",
            "hole_diameter_mm": {"min": 10.0, "max": 10.015},
            "max_depth_mm": pytest.approx(0.325),
        },
    }
    assert [each["left_out"] for each in subjects.values()] == [[row], [row]]
    low, high = subjects["j-001/low"], subjects["j-001/high"]
    assert (low["status"], low["measured"]) == ("pass", 0.0)
    assert (high["status"], high["reason"], high["collision"]["a"], high["collision"]["b"]) == (
        "fail",
        "sweep.collision",
        "collar",
        "ring",
    )
    assert 0.0 < high["collision"]["pose"] < 0.1


def test_in_a_sweep_a_collision_beyond_a_pocket_fails_at_nominal(tmp_path: Any) -> None:
    """The pocketed ring's rib, at nominal: the part of its overlap beyond the pocket meets no face of the bore, so
    the low side, which has no travel, collides at its first pose."""
    world = World(tmp_path)
    scene = _scene(world, _collar([(0.0, SHALLOW, 9.0)], flange=False), ring=_pocketed_ring(0.5, 9.5))

    low = _sweep(world, scene, _interfaces())["j-001/low"]

    assert (low["status"], low["reason"]) == ("fail", "sweep.collision")
    assert low["collision"]["pose"] == 0.0


def _frustum_ring() -> Any:
    """The r1 review's ring on PR #1694: the R5 bore cut through a frustum whose outside runs from radius 5.10 at z 0
    to 5.40 at z 10, so a rib reaching 5.3 mm breaks through its outer taper below z 6.67."""
    from OCP.BRepAlgoAPI import BRepAlgoAPI_Cut
    from OCP.BRepPrimAPI import BRepPrimAPI_MakeCone
    from OCP.gp import gp_Ax2, gp_Dir, gp_Pnt

    frustum = BRepPrimAPI_MakeCone(gp_Ax2(gp_Pnt(0, 0, 0), gp_Dir(0, 0, 1)), 5.10, 5.40, 10.0).Shape()
    return BRepAlgoAPI_Cut(frustum, _cylinder(5.0, -1.0, 12.0)).Shape()


def test_a_rib_that_breaks_through_the_hole_s_outer_taper_is_a_collision_at_nominal(tmp_path: Any) -> None:
    """r1 review on PR #1694, P0 1: the rib breaks out through the ring's outer taper at its lower end, and its upper
    end still gives a named face of the shaft within the 0.325 mm the fit explains. The taper faces away from the axis,
    but it is a cone of the hole's that no lead-in of the bore names, so it explains nothing: the component is a
    collision, in the pair and at the sweep's first pose."""
    world = World(tmp_path)
    scene = _scene(world, _collar([(0.0, SHALLOW, 9.0)], flange=False), ring=_frustum_ring())

    result = _judged(world, scene, _interfaces())
    low = _sweep(world, scene, _interfaces())["j-001/low"]

    assert (result.status.value, _verdicts(result)) == ("fail", [("unintended", None)])
    assert (low["status"], low["reason"], low["collision"]["pose"]) == ("fail", "sweep.collision", 0.0)


TILT = 40e-6
"""The r1 review's tilt of the shaft's axis about y, in radians: within ``fit_surface.AXIS_COSINE``'s 44.7 µrad."""


def _tilted_shaft() -> tuple[Any, dict[str, Any]]:
    """r1 review on PR #1694, P0 2: a shaft whose axis is tilted ``TILT`` about y through the bore's axis at z 2, a
    cone widening from radius 4.80 to 5.25 over 0.0000045 mm, then a cylinder of radius 5.25 up to z 12. The cone's seam
    lies on +x, so its UV midpoint is on -x. Its feature names the cylinder and the cone."""
    from OCP.BRepAlgoAPI import BRepAlgoAPI_Fuse
    from OCP.BRepPrimAPI import BRepPrimAPI_MakeCone, BRepPrimAPI_MakeCylinder
    from OCP.gp import gp_Ax2, gp_Dir, gp_Pnt

    axis = gp_Dir(math.sin(TILT), 0.0, math.cos(TILT))
    seam = gp_Dir(math.cos(TILT), 0.0, -math.sin(TILT))
    height = 4.5e-6
    cone = BRepPrimAPI_MakeCone(gp_Ax2(gp_Pnt(0, 0, 2.0), axis, seam), 4.80, 5.25, height).Shape()
    top = gp_Pnt(height * axis.X(), 0.0, 2.0 + height * axis.Z())
    cylinder = BRepPrimAPI_MakeCylinder(gp_Ax2(top, axis, seam), 5.25, 10.0).Shape()
    shape = BRepAlgoAPI_Fuse(cone, cylinder).Shape()
    patches = [_witness(shape, kind, 5.1) for kind in ("cylinder", "cone")]
    return shape, {"kind": "shaft", "source": "drawing_features", "locator": {"patches": patches}}


def _faces(shape: Any, kind: str) -> list[Any]:
    from OCP.BRepAdaptor import BRepAdaptor_Surface
    from OCP.GeomAbs import GeomAbs_Cone, GeomAbs_Cylinder
    from OCP.TopAbs import TopAbs_FACE
    from OCP.TopExp import TopExp_Explorer
    from OCP.TopoDS import TopoDS

    wanted = {"cone": GeomAbs_Cone, "cylinder": GeomAbs_Cylinder}[kind]
    found, faces = [], TopExp_Explorer(shape, TopAbs_FACE)
    while faces.More():
        face = (getattr(TopoDS, "Face_s", None) or TopoDS.Face)(faces.Current())
        if BRepAdaptor_Surface(face, True).GetType() == wanted:
            found.append(face)
        faces.Next()
    return found


def _at(face: Any, u: float, v: float) -> tuple[list[float], list[float]]:
    """The point of ``face`` at ``(u, v)`` and its outward unit normal there."""
    from OCP.BRepGProp import BRepGProp_Face
    from OCP.gp import gp_Pnt, gp_Vec

    point, normal = gp_Pnt(), gp_Vec()
    BRepGProp_Face(face).Normal(u, v, point, normal)
    normal.Normalize()
    return [point.X(), point.Y(), point.Z()], [normal.X(), normal.Y(), normal.Z()]


def _witness(shape: Any, kind: str, radius: float) -> dict[str, Any]:
    """A witness on the one face of ``kind`` of ``shape`` at a quarter turn, at ``radius`` on the cone or halfway up
    the cylinder."""
    from OCP.BRepAdaptor import BRepAdaptor_Surface
    from OCP.BRepTools import BRepTools

    (face,) = _faces(shape, kind)
    _u_low, _u_high, v_low, v_high = BRepTools.UVBounds_s(face)
    v = (v_low + v_high) / 2
    if kind == "cone":
        cone = BRepAdaptor_Surface(face, True).Cone()
        v = (radius - cone.RefRadius()) / math.sin(cone.SemiAngle())
    point, normal = _at(face, math.pi / 2, v)
    return {"support_type": kind, "point_mm": point, "normal": normal}


def test_a_cone_tilted_within_the_axis_tolerance_whose_facing_turns_across_it_explains_nothing(
    tmp_path: Any,
) -> None:
    """r1 review on PR #1694, P0 2: the shaft's steep cone is tilted within the tolerance that admits it as coaxial,
    and the tilt turns the sign of its ``n · r`` across the overlap's face of it: it faces away from the axis on -x,
    where its UV midpoint lies, and toward it on +x. Its facing isn't proved over the face, so the component is a
    collision in the pair and at the sweep's first pose, though its reach, 0.25 mm, is within the fit's 0.325."""
    from OCP.BRepAlgoAPI import BRepAlgoAPI_Common
    from OCP.BRepTools import BRepTools

    world = World(tmp_path)
    shaft = _tilted_shaft()
    (face,) = _faces(BRepAlgoAPI_Common(shaft[0], _ring()).Shape(), "cone")
    u_low, u_high, v_low, v_high = BRepTools.UVBounds_s(face)
    signs = set()
    for u in (u_low, u_high, (u_low + u_high) / 2):
        point, normal = _at(face, u, (v_low + v_high) / 2)
        signs.add((point[0] > 0.0, normal[0] * point[0] + normal[1] * point[1] > 0.0))
    assert signs == {(True, False), (False, True)}

    scene = _scene(world, shaft)
    result = _judged(world, scene, _interfaces())
    low = _sweep(world, scene, _interfaces())["j-001/low"]

    assert (result.status.value, _verdicts(result)) == ("fail", [("unintended", None)])
    assert (low["status"], low["reason"], low["collision"]["pose"]) == ("fail", "sweep.collision", 0.0)


class _RealHost:
    """The build's interference and sweep kernel over the real host, as ``HostKernel`` asks it: the real provider
    started from its manifest, one ``kernel/inspect`` call through ``call_hook``, whose outcome verifies the reply's
    ``outDir`` (``benchhand_core.providers.artifacts``), read by the stages' own ``interference_of`` and ``sweep_of``.
    It keeps what each ``outDir`` held once its reply was verified."""

    def __init__(self, root: Any) -> None:
        self.root = root
        self.left: dict[str, list[str]] = {}

    def _call(self, out_dir: Any, request: Any) -> Any:
        import sys

        from benchhand_core.providers import HookRequest, ProviderFailure, call_hook, start_provider
        from benchhand_core.providers.manifests import load_manifest
        from test_inspect import MANIFESTS, SUITE

        asked = request.model_dump(mode="json", by_alias=True, exclude_none=True)
        manifest = load_manifest(MANIFESTS / f"kernel-{SUITE}.toml")
        connection = start_provider(
            manifest, [sys.executable, "-m", "benchhand_kernel"], project_root=self.root
        )
        assert not isinstance(connection, ProviderFailure), connection
        try:
            params = {"projectRoot": str(self.root), "outDir": str(out_dir), "input": asked}
            outcome = call_hook([connection], HookRequest("kernel", "inspect", params)).result(timeout=300)
        finally:
            connection.close()
        self.left[out_dir.name] = sorted(str(each.relative_to(out_dir)) for each in out_dir.rglob("*"))
        return outcome

    def interference(self, kernel: Any, out_dir: Any, request: Any) -> Any:
        from benchhand_core.kernel.interference_stage import interference_of

        return interference_of(f"kernel-{kernel.value}", self._call(out_dir, request))

    def sweep(self, out_dir: Any, request: Any) -> Any:
        from benchhand_core.kernel.sweep_stage import sweep_of

        return sweep_of("kernel-build123d", self._call(out_dir, request))


def _built(world: World, scene: dict[str, Any]) -> Any:
    """The build's own record (``build_job._Rows``) of a build that assembled ``scene``: a job directory of the
    project, each part's verified geometry and its verified features document, the four files of the ``assemble``
    stage, and the scene's instances."""
    from pathlib import Path

    import pygit2
    from benchhand_contracts.models.provider.protocol_schema import (
        ExportTree,
        ExportTreeLeaf,
        ExportTreeNode,
        KernelName,
    )
    from benchhand_core.kernel import build_job
    from benchhand_core.kernel.assemble_stage import KEPT, PUBLISHED, PartFiles
    from benchhand_core.kernel.build_stage import FEATURES_ROLE
    from benchhand_core.kernel.scene import Built
    from benchhand_core.project.checks.loaded import load_project
    from benchhand_core.project.job import Job
    from benchhand_core.providers.artifacts import VerifiedArtifact

    folder = world.base / ".benchhand" / "tmp" / "job-press"
    folder.mkdir(parents=True)
    info = folder.stat()
    job = Job(
        "job-press", folder, "v1", pygit2.Oid(hex="0" * 40), folder / "source", {}, (info.st_dev, info.st_ino)
    )
    data = Path(scene["features"]["path"]).read_bytes()
    document = VerifiedArtifact(
        "features.json", "application/json", FEATURES_ROLE, len(data), scene["features"]["sha256"], data
    )
    geometry = {
        each["pn"]: PartFiles(
            world.snapshot / f"{each['pn']}.step",
            each["step"]["sha256"],
            world.snapshot / f"{each['pn']}.glb",
            each["glb"]["sha256"],
        )
        for each in scene["geometry"]
    }
    leaves: list[ExportTreeNode | ExportTreeLeaf] = [
        ExportTreeLeaf(occurrence=each.path, pn=each.pn, placement=list(each.placement), role=None)
        for each in scene["instances"]
    ]
    node = ExportTreeNode(key="press", label="press", hidden=False, children=leaves)
    built = build_job._Rows(  # noqa: SLF001
        job, {}, lambda: False, frozenset(), {}, load_project(job.source)
    )
    built.scene = Built(ExportTree(model="press", product=node, scene=node), tuple(scene["instances"]), ())
    built.geometry = geometry
    built.analysis = {pn: (None, document, None) for pn in geometry}
    built.kernels = {KernelName.build123d}
    built.assembled = {  # the assemble stage's files, by role: each inspection is judged from them, none reads them
        role: hashlib.sha256(role.encode()).hexdigest() for role in (*PUBLISHED.values(), *KEPT.values())
    }
    return built


def test_the_builds_interference_and_sweep_of_a_press_fit_are_judged_through_the_real_host(
    tmp_path: Any,
) -> None:
    """Bead bhn-wbvdk, a regression of #1653: the build published the press fit's features file inside each
    request's ``outDir``, so the real host refused every reply with ``provider-output-invalid`` for a file it doesn't
    list, and each pair and each joint read ``not_run``. The build's own stages send the requests here, through the
    real host to the real provider: the pair passes with its ribs intended, the sweep passes at nominal and collides
    sliding off centre, and each ``outDir`` holds nothing the reply doesn't list."""
    from types import SimpleNamespace

    from benchhand_contracts.models.project.assembly_schema import ProjectJoint
    from benchhand_core.kernel import build_job

    world = World(tmp_path)
    scene = _scene(world, _collar([(degrees, SHALLOW, 9.0) for degrees in (0.0, 90.0, 180.0, 270.0)], False))
    built, host, interfaces = _built(world, scene), _RealHost(world.base), _interfaces()
    call: Any = SimpleNamespace(cancelled=lambda: False)
    joint = {"type": "prismatic", "parent": "ring", "child": "collar", "axis": [1.0, 0.0, 0.0]}
    joints = {
        "j-001": ProjectJoint.model_validate(
            {**joint, "origin": [0.0] * 3, "nominal": 0.0, "range": [0, 0.5]}
        )
    }

    interfered = build_job._interference(host, built, call, ["collar+ring"], interfaces)  # noqa: SLF001
    swept = build_job._sweep(host, built, call, (joints, interfaces))  # noqa: SLF001

    found = (
        [(each.check, each.subject, each.status.value, each.reason) for each in interfered],
        sorted((each.subject, each.status.value, each.reason) for each in swept),
        host.left,
    )
    assert found == (
        [("no_interference", "collar+ring", "pass", None)],
        [("j-001/high", "fail", "sweep.collision"), ("j-001/low", "pass", None)],
        {"interference": [], "sweep": []},
    ), [each.message for each in (*interfered, *swept)]
