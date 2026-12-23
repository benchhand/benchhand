# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The ``mount_distance`` operation of ``kernel/inspect`` (design-v8.7 §2 Assembly operations, §14 M4.22a; O28).

`task kernel-test -- cadquery|build123d providers/kernel/tests/kernel/test_mount_distance.py` drives the real provider
over the protocol, in either kernel, because the operation needs OCCT only. The scene is a block with a through bore
and a sleeve seated in it, which touches the bore wall: the lamp's base and bushing in miniature. The lamp's own parts
build through ``cadmodel``, which no kernel environment holds, so M4.22 proves the lamp.

The block is 20 x 20 x 10 about the z axis with a bore of radius 4, and the sleeve has an outer radius of 4, an inner
radius of 2.5 and runs from z 2 to 12, two above the block. Its outer wall is the seat."""

from __future__ import annotations

import sys
from pathlib import Path
from typing import Any

import pytest
from _builds import SUITE
from benchhand_core.providers import HookRequest, ProviderFailure, call_hook, start_provider
from benchhand_core.providers.manifests import load_manifest
from OCP.BRepAlgoAPI import BRepAlgoAPI_Cut
from test_inspect import IDENTITY, MANIFESTS, World, box

BLOCK, SLEEVE = "TST-0001", "TST-0002"
SEAT_R = 4.0


@pytest.fixture
def world(tmp_path: Path) -> World:
    return World(tmp_path)


def _cylinder(radius: float, low: float, high: float) -> Any:
    from OCP.BRepPrimAPI import BRepPrimAPI_MakeCylinder
    from OCP.gp import gp_Ax2, gp_Dir, gp_Pnt

    return BRepPrimAPI_MakeCylinder(gp_Ax2(gp_Pnt(0, 0, low), gp_Dir(0, 0, 1)), radius, high - low).Shape()


def block() -> Any:
    return BRepAlgoAPI_Cut(box((-10, -10, 0), (20, 20, 10)), _cylinder(SEAT_R, -1, 11)).Shape()


def sleeve() -> Any:
    return BRepAlgoAPI_Cut(_cylinder(SEAT_R, 2, 12), _cylinder(2.5, 1, 13)).Shape()


def _at(x: float, y: float, z: float) -> list[float]:
    return [*IDENTITY[:3], x, *IDENTITY[4:7], y, *IDENTITY[8:11], z, *IDENTITY[12:]]


def _request(
    world: World, point: list[float], *, parent_at: tuple[float, float, float] = (0, 0, 0)
) -> dict[str, Any]:
    """A request for one mount of joint ``j-007``: the block is the parent, placed at ``parent_at``, and the sleeve
    sits in its bore, moved with it."""
    return {
        "operation": "mount_distance",
        "geometry": [world.part(BLOCK, block()), world.part(SLEEVE, sleeve())],
        "occurrences": [
            {"occurrence": "base", "pn": BLOCK, "placement": _at(*parent_at)},
            {"occurrence": "base-bushing", "pn": SLEEVE, "placement": _at(*parent_at)},
        ],
        "mounts": [{"joint": "j-007", "parent": "base", "child": "base-bushing", "point": point}],
    }


def _mount(world: World, request: dict[str, Any]) -> dict[str, Any]:
    (found,) = world.values(request)["mounts"]
    return found


def _distances(found: dict[str, Any]) -> tuple[float, float]:
    return found["parent"]["distance_mm"], found["child"]["distance_mm"]


def test_a_point_on_the_seat_is_on_both_solids_through_the_real_host(world: World) -> None:
    """The real host starts the provider from its manifest and negotiates with its own ``initialize``."""
    request = _request(world, [SEAT_R, 0.0, 6.0])
    out = world.out_path("unused").parent
    world.runs += 1
    manifest = load_manifest(MANIFESTS / f"kernel-{SUITE}.toml")
    connection = start_provider(
        manifest, [sys.executable, "-m", "benchhand_kernel"], project_root=world.project
    )
    assert not isinstance(connection, ProviderFailure), connection
    try:
        params = {"projectRoot": str(world.project), "outDir": str(out), "input": request}
        outcome = call_hook([connection], HookRequest("kernel", "inspect", params)).result(timeout=300)
    finally:
        connection.close()
    assert outcome.failure is None, outcome.failure
    assert outcome.coverage == "pass"
    assert outcome.result is not None
    (found,) = outcome.result["output"]["values"]["mounts"]
    assert found["joint"] == "j-007"
    assert found["world_mm"] == [SEAT_R, 0.0, 6.0]
    assert found["parent"] == pytest.approx({"occurrence": "base", "pn": BLOCK, "distance_mm": 0.0}, abs=1e-9)
    assert found["child"] == pytest.approx(
        {"occurrence": "base-bushing", "pn": SLEEVE, "distance_mm": 0.0}, abs=1e-9
    )


def test_a_point_moved_off_the_seat_is_the_distance_from_both_solids(world: World) -> None:
    """0.1 mm outward from the seat is inside the block, 0.1 mm from the bore wall, and in the open 0.1 mm from the
    sleeve's outer wall."""
    found = _mount(world, _request(world, [SEAT_R + 0.1, 0.0, 6.0]))
    assert _distances(found) == pytest.approx((0.1, 0.1), abs=1e-9)
    assert found["world_mm"] == pytest.approx([4.1, 0.0, 6.0])


def test_a_point_on_one_solid_only_is_far_from_the_other(world: World) -> None:
    """The sleeve stands 2 above the block: its outer wall at z 11 is 1 mm above the block's top face, whose bore
    edge is the nearest point."""
    found = _mount(world, _request(world, [SEAT_R, 0.0, 11.0]))
    assert _distances(found) == pytest.approx((1.0, 0.0), abs=1e-9)


def test_a_point_inside_a_solid_is_its_distance_to_the_nearest_face_never_0(world: World) -> None:
    """(6, 0, 5) is inside the block, 2 from its bore wall and farther from every other face. A solid's own distance
    is 0 there; a mount is on a boundary, so the face's distance is what the operation gives."""
    found = _mount(world, _request(world, [6.0, 0.0, 5.0]))
    assert _distances(found) == pytest.approx((2.0, 2.0), abs=1e-9)


def test_the_point_is_taken_through_the_parents_placement(world: World) -> None:
    """Both occurrences moved by (100, 20, 5): the point on the seat, stated in the parent's frame, is on it in the
    world, and the result gives it there."""
    found = _mount(world, _request(world, [SEAT_R, 0.0, 6.0], parent_at=(100, 20, 5)))
    assert found["world_mm"] == pytest.approx([104.0, 20.0, 11.0])
    assert _distances(found) == pytest.approx((0.0, 0.0), abs=1e-9)


def test_each_mount_is_answered_in_the_requests_order(world: World) -> None:
    request = _request(world, [SEAT_R, 0.0, 6.0])
    request["mounts"].append({**request["mounts"][0], "joint": "j-008", "point": [6.0, 0.0, 5.0]})
    found = world.values(request)["mounts"]
    assert [each["joint"] for each in found] == ["j-007", "j-008"]
    assert _distances(found[1]) == pytest.approx((2.0, 2.0), abs=1e-9)


def _unknown_occurrence(request: dict[str, Any]) -> None:
    request["mounts"][0]["child"] = "nowhere"


def _same_side(request: dict[str, Any]) -> None:
    request["mounts"][0]["child"] = "base"


def _joint_twice(request: dict[str, Any]) -> None:
    request["mounts"].append(dict(request["mounts"][0]))


def _occurrence_twice(request: dict[str, Any]) -> None:
    request["occurrences"].append(dict(request["occurrences"][0]))


def _bad_placement(request: dict[str, Any]) -> None:
    request["occurrences"][0]["placement"] = [*IDENTITY[:12], 0.0, 0.0, 0.0, 2.0]


@pytest.mark.parametrize(
    ("break_it", "named"),
    [
        (_unknown_occurrence, "nowhere"),
        (_same_side, "both sides"),
        (_joint_twice, "a joint twice"),
        (_occurrence_twice, "an occurrence twice"),
        (_bad_placement, "placement of base"),
    ],
)
def test_a_request_the_kernel_cant_answer_is_refused_never_answered_in_part(
    world: World, break_it: Any, named: str
) -> None:
    request = _request(world, [SEAT_R, 0.0, 6.0])
    break_it(request)
    output = world.inspect(request).result["output"]
    assert output["operation"] == "mount_distance"
    assert output["invalid"]["code"] == "kernel.query_invalid"
    assert named in output["invalid"]["message"]
    assert "values" not in output


def test_a_part_the_geometry_lacks_is_refused(world: World) -> None:
    request = _request(world, [SEAT_R, 0.0, 6.0])
    request["geometry"] = request["geometry"][:1]
    output = world.inspect(request).result["output"]
    assert output["invalid"]["code"] == "kernel.query_invalid"
    assert SLEEVE in output["invalid"]["message"]


def test_both_kernels_serve_it(world: World) -> None:
    """The reply names the kernel that ran, which is this suite's."""
    output = world.inspect(_request(world, [SEAT_R, 0.0, 6.0])).result["output"]
    assert output["kernel"]["name"] == SUITE
    assert Path(world.project).exists()
