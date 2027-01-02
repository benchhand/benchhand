# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The ``tool_reach`` operation of ``kernel/inspect`` (design-v8.8 §14 M6.7).

`task kernel-test -- cadquery|build123d providers/kernel/tests/kernel/test_tool_reach.py` drives the real provider
over the protocol. Both kernels serve it: the collision model only orders the obstacles.

``blocked-socket`` is ported from ``reference/skills/cad-motion/tests/fixtures/blocked_socket.yaml`` with its geometry
from ``access_fixture.py``: a housing with a bearing and a cover, a screw driven into the cover, and a bracket over the
screw whose hole passes the screw's head but not a socket. Every part is modelled in place, at the identity. The
reference's socket envelope is a tube over the head, z 24.5 to 30, and a bar up to z 80 for its holder. Here the
envelope is the tube and the tool access's ``reach`` is the bar's 50 mm: the tube backs out along the approach, 0 0 -1,
and meets the bracket's underside, z 40, after 10 mm. That touch is a face meeting a face, with no overlap, so the
halving reaches its floor of 1/64 mm on both sides of it, as in the joint sweep's fixtures, and the collision is the
first halved sample past it. The tube clears the cover's top by 0.5 mm at the engaged pose.

The bench-unit scene is a unit built on the bench, a body and its cap, placed on a frame: the tool engages the body,
the unit's base, and its envelope reaches into the cap, which moves with the body."""

from __future__ import annotations

import copy
import math
import sys
from pathlib import Path
from typing import Any

import pytest
from _builds import SUITE
from benchhand_contracts.models.provider.protocol_schema import KernelFileRef, KernelToolReachInput
from benchhand_core.providers import HookRequest, ProviderFailure, call_hook, start_provider
from benchhand_core.providers.manifests import load_manifest
from benchhand_kernel import inspection, measure, reach
from OCP.Bnd import Bnd_Box
from OCP.BRepAlgoAPI import BRepAlgoAPI_Cut, BRepAlgoAPI_Fuse
from OCP.BRepBndLib import BRepBndLib
from OCP.BRepPrimAPI import BRepPrimAPI_MakeCylinder
from OCP.gp import gp_Ax2, gp_Dir, gp_Pnt
from test_inspect import IDENTITY, MANIFESTS, World, box

FLOOR = 1 / 64
HOUSING, BEARING, COVER, SCREW, BRACKET = "TST-0101", "TST-0102", "TST-0103", "TST-0104", "TST-0105"
SOCKET_BOX = {"min": [15.5, -4.5, 24.5], "max": [24.5, 4.5, 30.0]}


def _cylinder(x: float, y: float, z: float, radius: float, height: float) -> Any:
    return BRepPrimAPI_MakeCylinder(gp_Ax2(gp_Pnt(x, y, z), gp_Dir(0, 0, 1)), radius, height).Shape()


def _cut(shape: Any, *tools: Any) -> Any:
    for tool in tools:
        shape = BRepAlgoAPI_Cut(shape, tool).Shape()
    return shape


def _corners(low: tuple[float, float, float], high: tuple[float, float, float]) -> Any:
    return box(low, (high[0] - low[0], high[1] - low[1], high[2] - low[2]))


def blocked_socket() -> dict[str, Any]:
    """access_fixture.py's parts, each in place, by part number."""
    return {
        HOUSING: _cut(
            _corners((-30, -30, 0), (30, 30, 20)), _cylinder(0, 0, 8, 11, 13), _cylinder(20, 0, 10, 1.6, 11)
        ),
        BEARING: _cut(_cylinder(0, 0, 8, 11, 8), _cylinder(0, 0, 7, 5, 10)),
        COVER: _cut(_corners((-30, -30, 20), (30, 30, 24)), _cylinder(20, 0, 19, 1.8, 6)),
        SCREW: BRepAlgoAPI_Fuse(_cylinder(20, 0, 12, 1.5, 12), _cylinder(20, 0, 24, 2.8, 3)).Shape(),
        BRACKET: _cut(_corners((14, -8, 40), (40, 8, 44)), _cylinder(20, 0, 39, 3.5, 6)),
    }


def socket() -> Any:
    """The socket's tube over the screw head, in the screw's frame at the engaged pose."""
    return _cut(_cylinder(20, 0, 24.5, 4.5, 5.5), _cylinder(20, 0, 24, 3.0, 7))


def _moved(x: float, y: float, z: float) -> list[float]:
    return [1.0, 0.0, 0.0, x, 0.0, 1.0, 0.0, y, 0.0, 0.0, 1.0, z, 0.0, 0.0, 0.0, 1.0]


TURNED = [0.0, -1.0, 0.0, 0.0, 1.0, 0.0, 0.0, 0.0, 0.0, 0.0, 1.0, 0.0, 0.0, 0.0, 0.0, 1.0]
"""A quarter turn about z through the origin."""
FLIPPED = [1.0, 0.0, 0.0, 0.0, 0.0, -1.0, 0.0, 0.0, 0.0, 0.0, -1.0, 0.0, 0.0, 0.0, 0.0, 1.0]
"""A half turn about x through the origin."""


def _reach(
    ident: str, base: str, in_place: list[str], envelope: dict[str, Any], **extra: Any
) -> dict[str, Any]:
    return {
        "id": ident,
        "base": base,
        "unit": [base],
        "in_place": in_place,
        "receiving": "cover",
        "approach": [0.0, 0.0, -1.0],
        "reach_mm": 50.0,
        "envelope": envelope,
        **extra,
    }


def socket_request(world: World) -> dict[str, Any]:
    """fasten-cover's tool access in the blocked-socket state, and beside it the same tool in other states and
    poses: each an occurrence of its own, so one provider answers them all."""
    parts = blocked_socket()
    geometry = [world.part(pn, shape) for pn, shape in parts.items()]
    envelope = {"step": world.part("TST-0199", socket())["step"]}
    names = {HOUSING: "housing", BEARING: "bearing", COVER: "cover", SCREW: "screw", BRACKET: "bracket"}
    occurrences = [{"occurrence": name, "pn": pn, "placement": IDENTITY} for pn, name in names.items()]
    occurrences += [
        {"occurrence": "screw-shifted", "pn": SCREW, "placement": _moved(0.0, 5.0, 0.0)},
        {"occurrence": "screw-turned", "pn": SCREW, "placement": TURNED},
        {"occurrence": "cover-flipped", "pn": COVER, "placement": FLIPPED},
    ]
    blocked = ["housing", "bearing", "cover", "screw", "bracket"]
    clear = ["housing", "bearing", "cover", "screw"]
    rest = ["housing", "bearing", "cover"]
    return {
        "operation": "tool_reach",
        "geometry": geometry,
        "occurrences": occurrences,
        "reaches": [
            _reach("fasten-cover/0", "screw", blocked, envelope),
            _reach("again/0", "screw", blocked, envelope),
            _reach("unblocked/0", "screw", clear, envelope),
            _reach("shifted/0", "screw-shifted", [*rest, "screw-shifted"], envelope),
            _reach("turned/0", "screw-turned", [*rest, "screw-turned"], envelope),
            _reach("flipped/0", "screw", clear, envelope, receiving="cover-flipped"),
        ],
    }


@pytest.fixture(scope="module")
def socket_run(tmp_path_factory: pytest.TempPathFactory) -> dict[str, Any]:
    world = World(tmp_path_factory.mktemp("reach"))
    values = world.values(socket_request(world))
    return {"values": values, "reaches": {each["id"]: each for each in values["reaches"]}}


def _box(found: dict[str, Any]) -> tuple[list[float], list[float]]:
    return found["envelope_mm"]["min"], found["envelope_mm"]["max"]


def test_on_blocked_socket_the_bracket_is_found_10_mm_along_the_approach(socket_run: dict[str, Any]) -> None:
    found = socket_run["reaches"]["fasten-cover/0"]

    assert (found["status"], found["reason"]) == ("fail", "reach.collision")
    assert (found["collision"]["obstacle"], found["collision"]["pose"]) == ("bracket", 10 + FLOOR)
    assert found["collision"]["overlap_mm3"] == pytest.approx(math.pi * (4.5**2 - 3.5**2) * FLOOR, rel=1e-6)
    assert found["measured"] == 10 - FLOOR
    assert [(each["from"], each["to"], each["status"], each["obstacles"]) for each in found["intervals"]] == [
        (0.0, 10 - FLOOR, "clear", []),
        (10 - FLOOR, 10 + FLOOR, "unbounded", ["bracket"]),
        (10 + FLOOR, 10 + FLOOR, "collision", ["bracket"]),
    ]
    assert _box(found) == (
        pytest.approx(SOCKET_BOX["min"], abs=1e-6),
        pytest.approx(SOCKET_BOX["max"], abs=1e-6),
    )


def test_with_the_bracket_removed_every_interval_is_clear(socket_run: dict[str, Any]) -> None:
    found = socket_run["reaches"]["unblocked/0"]

    assert (found["status"], found["measured"]) == ("pass", 50.0)
    assert found["intervals"] == [{"from": 0.0, "to": 50.0, "status": "clear", "obstacles": []}]


def test_a_screw_head_that_meets_its_seat_at_the_engaged_pose_is_no_obstacle_of_its_own_tool(
    socket_run: dict[str, Any],
) -> None:
    """The head's underside lies on the cover's top face at the engaged pose, z 24, so the screw touches its seat there
    (bead bhn-r8r). ``unblocked/0`` has the cover, the receiving part, and the screw in place, and the screw alone is
    its unit: the touch is the operated part's own, so the reach passes."""
    head, seat = Bnd_Box(), Bnd_Box()
    BRepBndLib.Add_s(_cylinder(20, 0, 24, 2.8, 3), head)
    BRepBndLib.Add_s(blocked_socket()[COVER], seat)
    assert head.CornerMin().Z() == pytest.approx(seat.CornerMax().Z())

    found = socket_run["reaches"]["unblocked/0"]

    assert (found["status"], found["measured"]) == ("pass", 50.0)


def test_a_joint_shifted_by_5_mm_moves_the_placed_box_by_5_mm(socket_run: dict[str, Any]) -> None:
    """The screw's occurrence placed 5 mm along y, as a joint shifted by 5 mm places it: the envelope rides on the
    operated part, so its box moves by the same 5 mm and nothing else."""
    low, high = _box(socket_run["reaches"]["shifted/0"])
    before = socket_run["reaches"]["unblocked/0"]

    assert low == pytest.approx([15.5, 0.5, 24.5], abs=1e-6)
    assert high == pytest.approx([24.5, 9.5, 30.0], abs=1e-6)
    assert [b - a for a, b in zip(_box(before)[0], low, strict=True)] == pytest.approx([0, 5, 0], abs=1e-6)


def test_the_envelope_is_in_the_operated_parts_frame(socket_run: dict[str, Any]) -> None:
    """The screw turned a quarter about z takes the envelope with it, from x 20 to y 20."""
    low, high = _box(socket_run["reaches"]["turned/0"])

    assert low == pytest.approx([-4.5, 15.5, 24.5], abs=1e-6)
    assert high == pytest.approx([4.5, 24.5, 30.0], abs=1e-6)


def test_the_approach_is_in_the_receiving_parts_frame(socket_run: dict[str, Any]) -> None:
    """A receiving part turned upside down turns the approach to 0 0 1, so the tube backs out downward into the
    cover, 0.5 mm below it."""
    found = socket_run["reaches"]["flipped/0"]

    assert (found["status"], found["collision"]["obstacle"]) == ("fail", "cover")
    assert found["collision"]["pose"] == 0.5 + FLOOR


def test_reaches_of_equal_states_share_one_obstacle_set(socket_run: dict[str, Any]) -> None:
    """Six reaches in four states: the operated screw is an obstacle past the engaged pose, so the blocked state and
    the one without the bracket are two sets, and the shifted and the turned screw are one each; the flipped reach
    shares the unblocked one's."""
    values = socket_run["values"]

    assert values["obstacle_sets"] == 4
    assert (
        socket_run["reaches"]["again/0"] | {"id": "fasten-cover/0"} == socket_run["reaches"]["fasten-cover/0"]
    )
    assert values["samples"] == sum(each["samples"] for each in values["reaches"])
    assert values["budget"] == 20_000


def test_both_kernels_serve_it(tmp_path: Path) -> None:
    world = World(tmp_path)
    request = socket_request(world) | {"reaches": socket_request(world)["reaches"][2:3]}

    output = world.inspect(request).result["output"]

    assert output["kernel"]["name"] == SUITE
    assert output["values"]["reaches"][0]["status"] == "pass"


def test_a_request_whose_budget_assessed_no_reach_reports_coverage_unknown_not_pass(tmp_path: Path) -> None:
    """The clear 50 mm reach with a budget of 1: the engaged pose is sampled and the budget is spent before any
    travel is certified, so the hook's own coverage is ``unknown`` with a reason, and never ``pass``."""
    world = World(tmp_path)
    request = socket_request(world)
    request |= {"reaches": [request["reaches"][2]], "budget": 1}

    result = world.inspect(request).result

    assert result["coverage"]["status"] == "unknown"
    assert result["coverage"]["reason"] == (
        "1 of 1 reaches are unknown (1 reach.budget_exceeded), the first unblocked/0"
    )
    [found] = result["output"]["values"]["reaches"]
    assert (found["status"], found["reason"], found["samples"]) == ("unknown", "reach.budget_exceeded", 1)
    assert "measured" not in found


def test_a_request_whose_every_reach_is_answered_reports_coverage_pass(socket_run: dict[str, Any]) -> None:
    """A collision is an answer: the six socket reaches, two of them failing, are all assessed."""
    assert reach.coverage(socket_run["values"]) is None


def test_an_approach_of_any_nonzero_length_names_the_same_direction(tmp_path: Path) -> None:
    """0 0 -1 and 0 0 -1e-12 are the same approach: the clear reach passes alike with either."""
    world = World(tmp_path)
    request = socket_request(world)
    unit, tiny = (request["reaches"][2] | {"id": ident} for ident in ("unit/0", "tiny/0"))
    tiny["approach"] = [0.0, 0.0, -1e-12]

    found = world.values(request | {"reaches": [unit, tiny]})["reaches"]

    assert found[0]["status"] == "pass"
    assert found[0] | {"id": "tiny/0"} == found[1]


def _counting(work: inspection.Work, calls: list[str]) -> Any:
    def sourced(ref: KernelFileRef) -> Any:
        calls.append(ref.path)
        return measure.compound(inspection.load_step(ref, work, "the envelope"))

    return sourced


def test_an_envelope_shared_by_six_reaches_is_read_once(tmp_path: Path) -> None:
    """Every socket reach names the same sourced envelope: its file is read, verified and imported once."""
    world = World(tmp_path)
    request = KernelToolReachInput.model_validate(socket_request(world))
    calls: list[str] = []

    with inspection.scratch(tmp_path / "out", tmp_path) as work:
        values = reach.tool_reach(
            request, inspection.Parts(request.geometry, work).shape, _counting(work, calls)
        )

    assert calls == [request.reaches[0].envelope.step.path]  # type: ignore[union-attr]
    assert len(values["reaches"]) == 6


def test_an_envelope_at_another_path_with_the_same_sha256_is_verified_too(tmp_path: Path) -> None:
    """A second path that claims the shared envelope's digest is read and checked, not taken on the first's word."""
    world = World(tmp_path)
    request = socket_request(world)
    other = world.snapshot / "socket-copy.step"
    other.write_bytes(Path(request["geometry"][0]["step"]["path"]).read_bytes())
    claimed = request["reaches"][1]["envelope"]["step"]
    request["reaches"][1]["envelope"] = {"step": {"path": str(other), "sha256": claimed["sha256"]}}

    output = world.inspect(request).result["output"]

    assert output["invalid"]["code"] == "kernel.geometry_mismatch"
    assert "values" not in output


def test_with_the_budget_lowered_the_reach_is_budget_exceeded_not_a_pass(tmp_path: Path) -> None:
    """The unblocked reach passes in full; with a budget of 3 samples it runs out, and so does the reach after it."""
    world = World(tmp_path)
    request = socket_request(world)
    request |= {"reaches": [request["reaches"][2], request["reaches"][3]], "budget": 3}

    values = world.values(request)

    assert [(each["status"], each["reason"], each["samples"]) for each in values["reaches"]] == [
        ("unknown", "reach.budget_exceeded", 3),
        ("unknown", "reach.budget_exceeded", 0),
    ]
    assert [each.get("measured") for each in values["reaches"]] == [None, None]
    assert (values["samples"], values["budget"]) == (3, 3)


UNIT_AT = [0.0, -1.0, 0.0, 100.0, 1.0, 0.0, 0.0, 0.0, 0.0, 0.0, 1.0, 0.0, 0.0, 0.0, 0.0, 1.0]
"""The unit's placement on the frame: at x 100, turned a quarter about z."""


def bench_unit(world: World, unit: list[str], envelope_low: float = 11.0) -> dict[str, Any]:
    """The body and its cap, a unit, placed on the frame at x 100 and turned a quarter about z. The envelope, a
    part of the project, is in the body's frame from z ``envelope_low`` up: by default it reaches 1 mm into the cap at
    the engaged pose, and from 12 it meets the cap's top face there."""
    geometry = [
        world.part("TST-0201", _corners((-30, -30, -5), (130, 30, 0))),
        world.part("TST-0202", _corners((-10, -10, 0), (10, 10, 10))),
        world.part("TST-0203", _corners((-10, -10, 10), (10, 10, 12))),
        world.part("TST-0209", _corners((-5, -8, envelope_low), (5, 8, 25))),
    ]
    unit_at = UNIT_AT
    return {
        "operation": "tool_reach",
        "geometry": geometry,
        "occurrences": [
            {"occurrence": "frame", "pn": "TST-0201", "placement": IDENTITY},
            {"occurrence": "body", "pn": "TST-0202", "placement": unit_at},
            {"occurrence": "cap", "pn": "TST-0203", "placement": unit_at},
        ],
        "reaches": [
            {
                "id": "s-body/0",
                "base": "body",
                "unit": unit,
                "in_place": ["frame", "body", "cap"],
                "receiving": "frame",
                "approach": [0.0, 0.0, -1.0],
                "reach_mm": 20.0,
                "envelope": {"pn": "TST-0209"},
            }
        ],
    }


def test_on_the_bench_unit_the_request_names_the_base_and_the_moving_unit_apart(tmp_path: Path) -> None:
    """With the body alone moving the cap is an obstacle, and the envelope is in it at the engaged pose. With the
    whole unit moving the cap is an obstacle past the engagement tolerance: the envelope that holds the cap 1 mm deep
    still holds it 1/64 mm out, so it fails there too (PR #1441 review r1, P0), where 98eeb1b4 passed it, and no travel
    of the band is clear, as the envelope holds the cap deeper than the tolerance (review r2, P0). Either way
    the envelope is in the body's frame."""
    world = World(tmp_path)

    [whole] = world.values(bench_unit(world, ["body", "cap"]))["reaches"]
    [alone] = world.values(bench_unit(world, ["body"]))["reaches"]

    assert (whole["status"], whole["collision"]["obstacle"], whole["collision"]["pose"]) == (
        "fail",
        "cap",
        reach.ENGAGEMENT_MM,
    )
    assert whole["measured"] == 0.0
    assert whole["collision"]["overlap_mm3"] == pytest.approx(10 * 16 * (1.0 - FLOOR), rel=1e-6)
    assert (alone["status"], alone["collision"]["obstacle"], alone["collision"]["pose"]) == (
        "fail",
        "cap",
        0.0,
    )
    assert alone["collision"]["overlap_mm3"] == pytest.approx(10 * 16 * 1.0, rel=1e-6)
    for found in (whole, alone):
        assert _box(found) == (pytest.approx([92, -5, 11], abs=1e-6), pytest.approx([108, 5, 25], abs=1e-6))
        assert found["base_placement"] == UNIT_AT


@pytest.mark.parametrize(
    ("envelope_low", "expected"),
    [
        (12.0, ("pass", None)),
        (12.0 - FLOOR / 2, ("unknown", "reach.clearance_unbounded")),
        (12.0 - FLOOR, ("unknown", "reach.clearance_unbounded")),
        (12.0 - 2 * FLOOR, ("fail", "reach.collision")),
    ],
    ids=["touching", "within-tolerance", "at-tolerance", "past-tolerance"],
)
def test_an_envelope_meets_its_unit_only_within_the_engagement_tolerance(
    tmp_path: Path, envelope_low: float, expected: tuple[str, str | None]
) -> None:
    """Ported from ``reference/skills/cad-motion/tests/test_engagement.py`` (``ClassifyTests``), whose engagement
    exempts the interference of a run that ends inside its cap and collides past it. The tool's cap is the
    engagement tolerance, 1/64 mm. An envelope whose underside lies on the cap's top face at the engaged pose backs
    straight off it and passes. One that holds the cap no deeper than the tolerance leaves it within it, but backs off
    a face no farther than the halving floor resolves, so no bound certifies the stretch and the reach is unknown,
    never a pass. One that holds it deeper still meets it past the tolerance and fails, naming the cap."""
    world = World(tmp_path)

    [found] = world.values(bench_unit(world, ["body", "cap"], envelope_low=envelope_low))["reaches"]

    assert (found["status"], found.get("reason")) == expected
    if expected[0] == "pass":
        assert found["measured"] == 20.0
    if expected[0] == "fail":
        assert (found["collision"]["obstacle"], found["collision"]["pose"]) == ("cap", reach.ENGAGEMENT_MM)


@pytest.mark.parametrize("reach_mm", [0.01, reach.ENGAGEMENT_MM], ids=["shorter", "equal"])
def test_a_reach_no_longer_than_the_tolerance_still_fails_an_envelope_1_mm_inside_its_unit(
    tmp_path: Path, reach_mm: float
) -> None:
    """PR #1441 review r2, P0: the tolerance limits how deep the envelope may hold its unit, not only how far it
    travels before the unit counts. A reach of 0.01 mm lies wholly inside the 1/64 mm band, where d60edd39 never took
    the unit's overlap and certified it clear, so it passed an envelope 1 mm inside the cap at both ends. Its
    non-engaged start is checked like any pose, so it fails there, naming the cap."""
    world = World(tmp_path)
    request = bench_unit(world, ["body", "cap"])
    request["reaches"][0]["reach_mm"] = reach_mm

    [found] = world.values(request)["reaches"]

    assert (found["status"], found["reason"]) == ("fail", "reach.collision")
    assert (found["collision"]["obstacle"], found["collision"]["pose"]) == ("cap", reach_mm)
    assert not [each for each in found["intervals"] if each["status"] == "clear"]


def test_a_seated_head_passes_a_reach_shorter_than_the_tolerance(tmp_path: Path) -> None:
    """The non-engaged start of a short reach of a head that only touches its seat is clear of it, so the reach still
    passes: the check of that start takes no credit from a contact the tolerance allows."""
    world = World(tmp_path)
    request = socket_request(world)
    request["reaches"] = [dict(request["reaches"][2], reach_mm=0.01)]

    [found] = world.values(request)["reaches"]

    assert (found["status"], found["measured"]) == ("pass", 0.01)


LIPPED = "TST-0106"
"""The screw with a stem up its axis and a lip on it, z 55 to 56, wider than the socket's bore."""


def lipped_screw() -> Any:
    """The screw, its stem as wide as its head up to z 55 and a lip 4 mm in radius from there to z 56: the socket's
    tube clears all of it by 0.2 mm at the engaged pose, and its top, z 30, meets the lip 25 mm out."""
    stem = BRepAlgoAPI_Fuse(blocked_socket()[SCREW], _cylinder(20, 0, 27, 2.8, 28)).Shape()
    return BRepAlgoAPI_Fuse(stem, _cylinder(20, 0, 55, 4.0, 1)).Shape()


def lipped_request(world: World) -> dict[str, Any]:
    """The socket's request with the lipped screw beside the screw: the lipped reach, then the unblocked one."""
    request = socket_request(world)
    request["geometry"].append(world.part(LIPPED, lipped_screw()))
    request["occurrences"].append({"occurrence": "screw-lipped", "pn": LIPPED, "placement": IDENTITY})
    lipped = _reach(
        "lipped/0", "screw-lipped", ["housing", "bearing", "cover", "screw-lipped"], {"pn": LIPPED}
    )
    lipped["envelope"] = request["reaches"][2]["envelope"]
    request["reaches"] = [lipped, request["reaches"][2]]
    return request


def test_a_lip_of_the_operated_part_the_tool_crosses_halfway_out_fails_the_reach(tmp_path: Path) -> None:
    """PR #1441 review r1, P0: the operated part is an obstacle past the engaged pose. The socket clears the lipped
    screw there, and every other obstacle all the way, but its tube meets the lip halfway through its 50 mm, so the
    reach fails at the screw 25 mm out, where 98eeb1b4 passed it. Without the lip the same reach passes."""
    world = World(tmp_path)

    found, plain = world.values(lipped_request(world))["reaches"]

    assert (found["status"], found["reason"]) == ("fail", "reach.collision")
    assert (found["collision"]["obstacle"], found["collision"]["pose"]) == ("screw-lipped", 25 + FLOOR)
    assert found["collision"]["overlap_mm3"] == pytest.approx(math.pi * (4.0**2 - 3.0**2) * FLOOR, rel=1e-6)
    assert found["measured"] == 25 - FLOOR
    assert (plain["status"], plain["measured"]) == ("pass", 50.0)


OLDER_PROVIDER = (
    "from benchhand_provider import claim_stdout\n"
    "claim_stdout()\n"
    "import runpy\n"
    "from benchhand_kernel import provider\n"
    "provider.OPTIONAL_FEATURES = tuple(\n"
    "    each for each in provider.OPTIONAL_FEATURES if each != provider.REACH_ENGAGEMENT\n"
    ")\n"
    "runpy.run_module('benchhand_kernel', run_name='__main__', alter_sys=True)\n"
)
"""The kernel provider as one before schema 2.26.0 lists its features: without ``reach-engagement``."""


@pytest.mark.parametrize("listed", [True, False], ids=["reach-engagement", "older"])
def test_the_real_host_asks_a_tool_reach_only_of_a_provider_that_lists_reach_engagement(
    tmp_path: Path, listed: bool
) -> None:
    """PR #1441 review r2, P0: a provider before schema 2.26.0 exempts the unit over the whole travel, and its valid
    pass of the lipped screw would be credited. The real host starts the provider from its manifest and negotiates:
    one that lists ``reach-engagement`` is asked, and fails the reach at the lipped screw; one that doesn't is never
    sent the request, and the call is unknown with ``kernel.provider_outdated``."""
    world = World(tmp_path)
    request = lipped_request(world)
    out = world.out_path("unused").parent
    manifest = load_manifest(MANIFESTS / f"kernel-{SUITE}.toml")
    command = [sys.executable, "-m", "benchhand_kernel"] if listed else [sys.executable, "-c", OLDER_PROVIDER]
    connection = start_provider(manifest, command, project_root=world.base)
    assert not isinstance(connection, ProviderFailure), connection
    try:
        assert ("reach-engagement" in connection.negotiated.features) is listed
        params = {"projectRoot": str(world.base), "outDir": str(out), "input": request}
        pending = call_hook([connection], HookRequest("kernel", "inspect", params))
        outcome = pending.result(timeout=300)
    finally:
        connection.close()

    assert pending.dispatched is listed
    if listed:
        assert outcome.failure is None, outcome.failure
        assert outcome.result is not None
        found, _ = outcome.result["output"]["values"]["reaches"]
        assert (found["status"], found["collision"]["obstacle"]) == ("fail", "screw-lipped")
        return
    assert outcome.coverage == "unknown"
    assert outcome.result is None
    assert outcome.failure is not None
    assert outcome.failure.code == "kernel.provider_outdated"
    assert "reach-engagement" in str(outcome.failure.fix)


def test_a_non_rigid_placement_of_a_unit_member_is_refused(tmp_path: Path) -> None:
    """The cap moves with the body, so the envelope rides on the body's placement alone; the cap's sheared placement
    is still refused, before any file is read."""
    world = World(tmp_path)
    request = bench_unit(world, ["body", "cap"])
    request["occurrences"][2]["placement"] = [*UNIT_AT[:1], 0.25, *UNIT_AT[2:]]

    output = world.inspect(request).result["output"]

    assert output["invalid"] == {
        "code": "kernel.query_invalid",
        "message": "the placement of cap isn't a rotation: it scales or shears",
    }
    assert "values" not in output


def test_a_receiving_placement_whose_last_row_is_not_exactly_0_0_0_1_is_refused(tmp_path: Path) -> None:
    """The cap, a unit member, is the receiving frame: a last row of 0 0 5e-7 1 is within the rotation's tolerance
    but isn't a rigid placement, so the request is refused before any file is read and never passes. With the exact
    row the same request, whose envelope meets the cap only at the engaged pose, passes."""
    world = World(tmp_path)
    request = bench_unit(world, ["body", "cap"], envelope_low=12.0)
    request["reaches"][0]["receiving"] = "cap"
    projective = list(UNIT_AT)
    projective[14] = 5e-7
    refused = copy.deepcopy(request)
    refused["occurrences"][2]["placement"] = projective

    result = world.inspect(refused).result
    [passed] = world.values(request)["reaches"]

    assert result["output"]["invalid"] == {
        "code": "kernel.query_invalid",
        "message": "the placement of cap has a last row other than exactly 0 0 0 1",
    }
    assert "values" not in result["output"]
    assert result["coverage"]["status"] != "pass"
    assert (passed["status"], passed["measured"]) == ("pass", 20.0)


def test_a_sliver_of_an_envelope_that_would_cross_a_sliver_between_samples_is_never_a_pass(
    tmp_path: Path,
) -> None:
    """An envelope 0.001 mm wide backs out past an obstacle 0.001 mm wide, 0.005 mm away: every sample misses it,
    as the floor of 1/64 mm steps over it, so no bound certifies the travel and the reach is unknown."""
    world = World(tmp_path)
    geometry = [
        world.part("TST-0301", _corners((0.0, 0.0, 0.0), (0.001, 1.0, 1.0))),
        world.part("TST-0302", _corners((0.006, 0.0, 0.0), (0.007, 1.0, 1.0))),
    ]
    occurrences = [
        {"occurrence": "holder", "pn": "TST-0301", "placement": IDENTITY},
        {"occurrence": "sliver", "pn": "TST-0302", "placement": IDENTITY},
    ]
    sweep_out = _reach("sliver/0", "holder", ["holder", "sliver"], {"pn": "TST-0301"}, receiving="holder")
    sweep_out |= {"approach": [-1.0, 0.0, 0.0], "reach_mm": 1.0}

    [found] = world.values(
        {"operation": "tool_reach", "geometry": geometry, "occurrences": occurrences, "reaches": [sweep_out]}
    )["reaches"]

    assert (found["status"], found["reason"]) == ("unknown", "reach.clearance_unbounded")
    assert "measured" not in found


def test_the_obstacle_paths_a_request_lists_are_bounded_and_the_rest_counted() -> None:
    """The intervals of one request share the byte bound: what an interval can't list it counts."""
    names = reach.Names(left=2 * (5 + 3))

    first = names.interval(0.0, 1.0, "unbounded", ["alpha", "bravo", "delta"])
    second = names.interval(1.0, 2.0, "unbounded", ["gamma"])

    assert first == {
        "from": 0.0,
        "to": 1.0,
        "status": "unbounded",
        "obstacles": ["alpha", "bravo"],
        "obstacles_omitted": 1,
    }
    assert second == {"from": 1.0, "to": 2.0, "status": "unbounded", "obstacles": [], "obstacles_omitted": 1}
    assert reach.NAME_BYTES == 1 << 20


def _base_outside(request: dict[str, Any]) -> None:
    request["reaches"][0]["unit"] = ["bracket"]


def _fits_on_a_tool(request: dict[str, Any]) -> None:
    request["reaches"][0]["fits"] = [{"id": "IF-001", "a": "cover", "b": "screw", "a_region": _REGION}]


def _fit_off_the_base(request: dict[str, Any]) -> None:
    request["reaches"][0]["unit_travels"] = True
    request["reaches"][0]["fits"] = [{"id": "IF-001", "a": "cover", "b": "bracket", "a_region": _REGION}]


_REGION = {"min": [0.0, 0.0, 0.0], "max": [1.0, 1.0, 1.0]}


def _unknown_in_place(request: dict[str, Any]) -> None:
    request["reaches"][0]["in_place"].append("lid")


def _no_direction(request: dict[str, Any]) -> None:
    request["reaches"][0]["approach"] = [0.0, 0.0, 0.0]


def _id_twice(request: dict[str, Any]) -> None:
    request["reaches"][1]["id"] = request["reaches"][0]["id"]


def _no_envelope_part(request: dict[str, Any]) -> None:
    request["reaches"][0]["envelope"] = {"pn": "TST-0198"}


HUGE = 2**48
"""A coordinate whose poses round to 1/16 mm, more than the 1/64 mm a walk resolves (M3.12c)."""


def _huge_placement(request: dict[str, Any]) -> None:
    request["occurrences"][0]["placement"] = _moved(HUGE, 0.0, 0.0)


TOO_FAR = "the placement of housing holds a number beyond 1e+06 in magnitude, the most a sweep admits"


REFUSALS = {
    "base outside its unit": (_base_outside, "the reach fasten-cover/0 has its base screw outside its unit"),
    "unknown occurrence": (
        _unknown_in_place,
        "the reach fasten-cover/0 names the occurrence lid, which the request doesn't hold",
    ),
    "approach of length 0": (_no_direction, "the approach of the reach fasten-cover/0 has no direction"),
    "fits on a tool's reach": (
        _fits_on_a_tool,
        "the reach fasten-cover/0 carries fits, which only a part's own insertion path may",
    ),
    "fit that doesn't pair the base": (
        _fit_off_the_base,
        "the fit IF-001 of the reach fasten-cover/0 doesn't pair its base with another occurrence",
    ),
    "reach id twice": (_id_twice, "the reaches name a reach id twice"),
    "envelope part without geometry": (_no_envelope_part, "the request has no geometry for TST-0198"),
    "placement at 2**48": (_huge_placement, TOO_FAR),
}


@pytest.mark.parametrize("case", list(REFUSALS), ids=list(REFUSALS))
def test_a_request_the_kernel_cant_answer_is_refused_never_answered_in_part(
    tmp_path: Path, case: str
) -> None:
    change, message = REFUSALS[case]
    world = World(tmp_path)
    request = socket_request(world)
    change(request)

    output = world.inspect(request).result["output"]

    assert output["invalid"] == {"code": "kernel.query_invalid", "message": message}
    assert "values" not in output


def test_a_placement_at_2_48_is_refused_at_the_kernels_admission_before_any_part_is_read(
    tmp_path: Path,
) -> None:
    """M3.12c's admission holds for a reach too: at 2**48 mm each pose the walk evaluates rounds to 1/16 mm, so no
    bound between two samples could be trusted. The kernel refuses a placement past 1e6 before it reads a part or an
    envelope, so the host reads the reach as ``unknown``, never ``pass``."""
    request = socket_request(World(tmp_path))
    _huge_placement(request)

    with pytest.raises(reach.ReachError) as refused:
        reach.tool_reach(
            KernelToolReachInput.model_validate(request),
            lambda pn: pytest.fail(f"read {pn}"),
            lambda ref: pytest.fail(f"read {ref.path}"),
        )

    assert str(refused.value) == TOO_FAR


def test_an_envelope_that_holds_no_solid_is_refused(tmp_path: Path) -> None:
    """A sheet can't overlap anything, so an envelope of one could never collide: it is refused, not passed."""
    from OCP.BRepBuilderAPI import BRepBuilderAPI_MakeFace
    from OCP.gp import gp_Pln

    world = World(tmp_path)
    request = socket_request(world)
    sheet = BRepBuilderAPI_MakeFace(gp_Pln(gp_Pnt(0, 0, 30), gp_Dir(0, 0, 1)), 15, 25, -5, 5).Face()
    request["geometry"].append(world.part("TST-0198", sheet))
    request["reaches"][0]["envelope"] = {"pn": "TST-0198"}

    output = world.inspect(request).result["output"]

    assert output["invalid"] == {
        "code": "kernel.query_invalid",
        "message": "the envelope of the reach fasten-cover/0 holds no solid",
    }


def _grid_walk(side: Any, found: Any = None) -> Any:
    """The walk before bead bhn-5tni5: every first-step interval searched in turn, then the sample at its end."""
    import itertools

    from benchhand_kernel import sweep

    found = sweep.Outcome() if found is None else found
    stops = side.stops()
    found.hit = side.sample(stops[0], side.pairs, found)
    for start, end in itertools.pairwise(stops):
        if found.hit is not None:
            break
        side.walked.append((start, end))
        found.hit = side.certify(start, end, side.pairs, found) or side.sample(end, side.pairs, found)
    return found


def _reach_in_process(
    request: dict[str, Any], monkeypatch: pytest.MonkeyPatch, grid: bool
) -> tuple[Any, int]:
    """The reaches of a request run in this process, and the exact distances they took: with the adaptive walk, or
    with the grid walk before it, certified only by the box gap or the exact distances at an interval's ends."""
    from benchhand_kernel import step, sweep

    def read(path: str) -> Any:
        return measure.compound([shape for _, shape in step.read_shapes(Path(path))])

    shapes = {each["pn"]: step.read_shapes(Path(each["step"]["path"]))[0][1] for each in request["geometry"]}
    calls = [0]
    exact = sweep.Pose.apart

    def counted(pose: Any, *arguments: Any) -> float:
        calls[0] += 1
        return exact(pose, *arguments)

    with monkeypatch.context() as patched:
        patched.setattr(sweep.Pose, "apart", counted)
        if grid:
            patched.setattr(reach.ReachSide, "walk", _grid_walk)
            patched.setattr(
                reach.ReachSide, "certified", lambda side, pair, travel: side.pose(travel).gap(pair)
            )
            patched.setattr(reach.ReachSide, "_advances", lambda *_: False)
            patched.setattr(reach.ReachSide, "_clear_by_steps", lambda *_: False)
        values = reach.tool_reach(
            KernelToolReachInput.model_validate(request), shapes.__getitem__, lambda ref: read(ref.path)
        )
    return {each["id"]: each for each in values["reaches"]}, calls[0]


@pytest.mark.parametrize(("scene", "spare"), [("socket", 8), ("lipped", 0), ("bench", 0)])
def test_the_adaptive_walk_gives_the_grid_walk_s_reach_verdicts_and_first_contact(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, scene: str, spare: int
) -> None:
    """Bead bhn-5tni5's equality for tool reach: each reach of the blocked socket, the lipped screw and the bench
    unit has the grid walk's status, reason and obstacle, and its collision pose and certified travel within 1/64
    mm, with no more exact distances than the grid walk took, or ``spare`` more. The walk certifies an interval of
    many steps at once where it can, so it measures its far end first; a reach that collides measures ends past its
    collision that the grid walk, stopped there, never did: on the blocked socket three reaches collide and their
    tool stays within a step's motion of the sleeves (116 against 108)."""
    world = World(tmp_path)
    builders = {
        "socket": socket_request,
        "lipped": lipped_request,
        "bench": lambda each: bench_unit(each, ["body", "cap"]),
    }
    request = builders[scene](world)

    adaptive, taken = _reach_in_process(request, monkeypatch, grid=False)
    grid, before = _reach_in_process(request, monkeypatch, grid=True)

    assert adaptive.keys() == grid.keys()
    for ident, found in adaptive.items():
        was = grid[ident]
        collided = [
            None if each.get("collision") is None else each["collision"]["obstacle"] for each in (found, was)
        ]
        assert (found["status"], found.get("reason"), collided[0]) == (
            was["status"],
            was.get("reason"),
            collided[1],
        )
        if "measured" in was:
            assert abs(found["measured"] - was["measured"]) <= FLOOR, ident
        if "collision" in was:
            assert abs(found["collision"]["pose"] - was["collision"]["pose"]) <= FLOOR, ident
    assert taken <= before + spare
