# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The ``joint_sweep`` operation of ``kernel/inspect`` (design-v8.7 §6 Motion sweeps; §14 M3.11; O20, C-03, C-23).

`task kernel-test -- build123d providers/kernel/tests/kernel/test_joint_sweep.py` drives the real provider over the
protocol, on the sweep fixtures of M3.19 (``tests/fixtures``) and on small scenes this module builds. python-fcl and
pin are in the build123d environment only. Each sweep runs once per module, because a sweep of 1 deg steps over a
range takes seconds in OCCT: a kernel suite never runs on a pull request (docs/testing.md), so no case is a PR case.

The hinge fixtures touch at exactly 60.0 deg and the slider's carriage at exactly 20.0 mm: a face meeting a face. A
touch has no overlap, and its distance of 0 never certifies the interval beside it, so the halving reaches its floor of
1/64 on both sides of it: ``measured`` is the last halved sample before the touch whose intervals are all certified,
and the collision is the first halved sample past it."""

from __future__ import annotations

import math
import os
import tomllib
from pathlib import Path
from typing import Any

import pytest
from test_inspect import IDENTITY, World, box

pytestmark = pytest.mark.skipif(
    os.environ.get("BENCHHAND_KERNEL_SUITE") != "build123d",
    reason="python-fcl and pin are in the build123d environment only",
)

FIXTURES = Path(__file__).resolve().parents[4] / "tests" / "fixtures"
FLOOR = 1 / 64
FIT = {
    "id": "IF-001",
    "kind": "fit",
    "a": "moving",
    "b": "fixed",
    "a_region": {"min": [-15.0, -4.5, -4.5], "max": [15.0, 4.5, 4.5]},
}


def _fixture_part(fixture: str, pn: str) -> Any:
    from benchhand_kernel.adapters.build123d import load_shape

    folder = FIXTURES / fixture / "parts" / pn
    parameters = tomllib.loads((folder / "part.toml").read_text(encoding="utf-8")).get("parameters", {})
    return load_shape(folder / "model.py", parameters).wrapped


def _fixture_request(world: World, fixture: str) -> dict[str, Any]:
    """The ``joint_sweep`` request of a fixture as a build sends it (``benchhand_core.checks.sweep.sweep_input``): its
    occurrences as §2 composes them, its joints and its fit and contact interfaces, over the fixture's geometry."""
    from benchhand_core.checks.sweep import sweep_input
    from benchhand_core.kernel.scene import Built, load_scene
    from benchhand_core.project.checks.loaded import load_project

    built = load_scene(FIXTURES / fixture, fixture)
    assert isinstance(built, Built), built
    loaded = load_project(FIXTURES / fixture)
    assert loaded.assembly.model is not None and loaded.interfaces.model is not None
    geometry = [world.part(pn, _fixture_part(fixture, pn)) for pn in sorted({i.pn for i in built.instances})]
    joints, interfaces = loaded.assembly.model.joint or {}, loaded.interfaces.model.root
    return sweep_input(joints, built.instances, interfaces, geometry)


def _sweep(world: World, request: dict[str, Any]) -> dict[str, dict[str, Any]]:
    """The subjects of a sweep by ``joint/side``, or by ``joint`` for a fixed joint, from the provider."""
    values = world.values(request)
    return {
        f"{each['joint']}/{each['side']}" if "side" in each else each["joint"]: each
        for each in values["subjects"]
    }


@pytest.fixture(scope="module")
def make_world(tmp_path_factory: pytest.TempPathFactory) -> Any:
    def make() -> World:
        return World(tmp_path_factory.mktemp("sweep"))

    return make


@pytest.fixture(scope="module")
def clear(make_world: Any) -> dict[str, dict[str, Any]]:
    world = make_world()
    return _sweep(world, _fixture_request(world, "hinge-sweep-clear"))


@pytest.fixture(scope="module")
def hinge(make_world: Any) -> dict[str, Any]:
    """The hinge-sweep request, and the subjects of two runs of it, each in a provider of its own."""
    world = make_world()
    request = _fixture_request(world, "hinge-sweep")
    return {"request": request, "runs": [world.values(request), world.values(request)], "world": world}


def _subjects(values: dict[str, Any]) -> dict[str, dict[str, Any]]:
    return {f"{each['joint']}/{each['side']}": each for each in values["subjects"]}


def test_in_hinge_sweep_clear_every_interval_of_both_sides_is_certified_and_both_pass_with_45_and_90_deg(
    clear: dict[str, dict[str, Any]],
) -> None:
    assert {name: (each["status"], each["measured"], each["unit"]) for name, each in clear.items()} == {
        "j-001/low": ("pass", 45.0, "deg"),
        "j-001/high": ("pass", 90.0, "deg"),
    }


def test_each_result_names_the_fit_region_left_out_of_the_bound_and_records_the_mesh_deflection(
    clear: dict[str, dict[str, Any]],
) -> None:
    assert [each["left_out"] for each in clear.values()] == [[FIT], [FIT]]
    assert {each["deflection_mm"] for each in clear.values()} == {0.05}


def test_in_hinge_sweep_high_fails_with_a_collision_at_the_first_halved_sample_past_60_deg_naming_the_block(
    hinge: dict[str, Any],
) -> None:
    high = _subjects(hinge["runs"][0])["j-001/high"]

    assert high["status"] == "fail"
    assert high["reason"] == "sweep.collision"
    assert high["collision"]["pose"] == 60 + FLOOR
    assert (high["collision"]["a"], high["collision"]["b"]) == ("moving", "stop-block")
    assert high["measured"] == 60 - FLOOR
    assert high["collision"]["overlap_mm3"] == pytest.approx(0.0006872123811414914, rel=1e-6)


def test_in_hinge_sweep_low_passes_with_the_stop_block_on_the_other_side(hinge: dict[str, Any]) -> None:
    low = _subjects(hinge["runs"][0])["j-001/low"]

    assert (low["status"], low["measured"]) == ("pass", 45.0)


def test_two_runs_of_a_sweep_give_identical_results(hinge: dict[str, Any]) -> None:
    first, second = hinge["runs"]

    assert first == second


def test_a_block_that_the_plate_clears_by_a_micron_leaves_the_halving_at_its_floor_and_the_side_unknown(
    make_world: Any,
) -> None:
    """The block moves 0.001 mm along the plate's top normal at 60 deg, and the range ends there, so the last
    interval's distance is 0.001 mm at one end, below what any interval of 1/64 deg can certify at 40 mm."""
    world = make_world()
    request = _fixture_request(world, "hinge-sweep")
    normal = (0.0, -math.sin(math.radians(60)), math.cos(math.radians(60)))
    [block] = [each for each in request["occurrences"] if each["occurrence"] == "stop-block"]
    for row, offset in zip((3, 7, 11), (0, 4, 8), strict=True):
        block["placement"][row] += 0.001 * sum(block["placement"][offset + k] * normal[k] for k in range(3))
    request["joints"][0]["range"] = [-45, 60]

    high = _sweep(world, request)["j-001/high"]

    assert (high["status"], high["reason"]) == ("unknown", "sweep.clearance_unbounded")
    assert "measured" not in high
    last = high["unbounded"][-1]
    assert (last["a"], last["b"], last["to"]) == ("moving", "stop-block", 60.0)
    assert last["to"] - last["from"] == FLOOR


def _fin_scene(world: World, revolute: bool, post_at: float = 10.5) -> dict[str, Any]:
    """A fin 0.05 mm thick on a joint and a post 0.05 mm thick in its way, which meet only between the samples at
    30 and 31 deg, or 10 and 11 mm, on a joint with a fixed ``base`` as its parent. A prismatic post stands at
    ``post_at`` mm."""
    parts = {
        "TST-0001": box((100, 100, 100), (1, 1, 1)),
        "TST-0002": box((-1, 20, -0.025), (2, 10, 0.05)) if revolute else box((-0.025, -1, -1), (0.05, 2, 2)),
        "TST-0003": box((-1, 20, -0.025), (2, 10, 0.05)) if revolute else box((-0.025, -1, -1), (0.05, 2, 2)),
    }
    post = IDENTITY.copy()
    if revolute:
        c, s = math.cos(math.radians(30.5)), math.sin(math.radians(30.5))
        post[5], post[6], post[9], post[10] = c, -s, s, c
    else:
        post[3] = post_at
    return {
        "operation": "joint_sweep",
        "geometry": [world.part(pn, shape) for pn, shape in parts.items()],
        "occurrences": [
            {"occurrence": "base", "pn": "TST-0001", "placement": IDENTITY},
            {"occurrence": "fin", "pn": "TST-0002", "placement": IDENTITY},
            {"occurrence": "post", "pn": "TST-0003", "placement": post},
        ],
        "joints": [
            {
                "joint": "j-001",
                "type": "revolute" if revolute else "prismatic",
                "parent": "base",
                "child": "fin",
                "axis": [1, 0, 0],
                "origin": [0, 0, 0],
                "nominal": 0,
                "range": [-10, 45] if revolute else [-10, 20],
            }
        ],
    }


@pytest.mark.parametrize(
    ("revolute", "unit", "pose", "measured"),
    [(True, "deg", 30.359375, 30.34375), (False, "mm", 10.453125, 10.4375)],
)
def test_a_thin_fin_that_meets_a_thin_post_only_between_two_first_step_samples_is_never_a_pass(
    make_world: Any, revolute: bool, unit: str, pose: float, measured: float
) -> None:
    """The prismatic fin first reaches the post at 10.45 mm: the halving certifies up to 10.4375, and its next sample,
    1/64 mm on, overlaps."""
    world = make_world()

    subjects = _sweep(world, _fin_scene(world, revolute))

    high = subjects["j-001/high"]
    assert (high["status"], high["reason"], high["unit"]) == ("fail", "sweep.collision", unit)
    assert (high["collision"]["pose"], high["measured"]) == (pose, measured)
    assert (high["collision"]["a"], high["collision"]["b"]) == ("fin", "post")
    assert subjects["j-001/low"]["status"] == "pass"
    assert subjects["j-001/low"]["measured"] == 10.0


def test_a_collision_at_a_first_step_sample_never_hides_an_earlier_one_between_samples(
    make_world: Any,
) -> None:
    """A second post at 11 mm overlaps the fin at the sample at 11; the one at 10.5 mm meets it before."""
    world = make_world()
    request = _fin_scene(world, False)
    later = IDENTITY.copy()
    later[3] = 11.0
    request["occurrences"].append({"occurrence": "post-2", "pn": "TST-0003", "placement": later})

    high = _sweep(world, request)["j-001/high"]

    assert (high["status"], high["collision"]["a"], high["collision"]["b"]) == ("fail", "fin", "post")
    assert (high["collision"]["pose"], high["measured"]) == (10.453125, 10.4375)


def _turned(degrees: float) -> list[float]:
    """The placement that turns an occurrence ``degrees`` about the X axis through the origin."""
    c, s = math.cos(math.radians(degrees)), math.sin(math.radians(degrees))
    matrix = IDENTITY.copy()
    matrix[5], matrix[6], matrix[9], matrix[10] = c, -s, s, c
    return matrix


def _arm_scene(
    world: World, parts: dict[str, Any], others: list[dict[str, Any]], span: list[int], nominal: int = 0
) -> dict[str, Any]:
    """A request with a fixed ``base``, an ``arm`` (part TST-0002) on a revolute joint about the X axis through the
    origin at ``nominal``, and ``others`` that don't move."""
    return {
        "operation": "joint_sweep",
        "geometry": [world.part(pn, shape) for pn, shape in parts.items()],
        "occurrences": [
            {"occurrence": "base", "pn": "TST-0001", "placement": IDENTITY},
            {"occurrence": "arm", "pn": "TST-0002", "placement": IDENTITY},
            *others,
        ],
        "joints": [
            {
                "joint": "j-001",
                "type": "revolute",
                "parent": "base",
                "child": "arm",
                "axis": [1, 0, 0],
                "origin": [0, 0, 0],
                "nominal": nominal,
                "range": span,
            }
        ],
    }


def _overlapping(arm: Any, post: Any, post_at: float, poses: range) -> list[float]:
    """The exhaustive sweep: the poses, ``poses`` in steps of 1/64 deg, at which the arm turned that far overlaps the
    post turned ``post_at``, by the kernel's exact Boolean at every pose."""
    from benchhand_kernel import measure

    still = measure.placed(post, _turned(post_at))
    return [
        step * FLOOR
        for step in poses
        if measure.overlap_components(measure.placed(arm, _turned(step * FLOOR)), still)
    ]


def test_a_thin_post_near_the_axis_of_a_long_arm_fails_where_the_exhaustive_sweep_first_finds_an_overlap(
    make_world: Any,
) -> None:
    """An arm 99 mm long and 0.05 mm thick, and a post 0.05 mm thick 8 to 12 mm from the axis at 30.5 deg, which
    meet only between the samples at 30 and 31 deg. The bound near the post is the post's reach, a fraction of the
    arm's, and still the sweep certifies no travel past the first pose of the exhaustive one, every 1/64 deg, that
    overlaps."""
    world = make_world()
    arm, post = box((-1, 1, -0.025), (2, 99, 0.05)), box((-1, 8, -0.025), (2, 4, 0.05))
    parts = {"TST-0001": box((100, 100, 100), (1, 1, 1)), "TST-0002": arm, "TST-0003": post}
    placed = {"occurrence": "post", "pn": "TST-0003", "placement": _turned(30.5)}

    subjects = _sweep(world, _arm_scene(world, parts, [placed], [-10, 45]))
    exhaustive_high = _overlapping(arm, post, 30.5, range(45 * 64 + 1))
    exhaustive_low = _overlapping(arm, post, 30.5, range(-10 * 64, 1))

    high = subjects["j-001/high"]
    assert (exhaustive_high[0], exhaustive_high[-1]) == (30.15625, 30.84375)
    assert (high["status"], high["reason"], high["collision"]["b"]) == ("fail", "sweep.collision", "post")
    assert (high["measured"], high["collision"]["pose"]) == (30.125, 30.15625)
    assert exhaustive_low == []
    assert (subjects["j-001/low"]["status"], subjects["j-001/low"]["measured"]) == ("pass", 10.0)


def test_a_long_arm_turning_0_2_mm_between_the_plates_of_a_fork_is_certified_without_halving_a_first_step(
    make_world: Any,
) -> None:
    """The lamp's head turns in its link like this: an arm 100 mm long whose knuckle turns 0.2 mm from each plate of
    a fork about the axis. A point of the arm can only meet a plate within the plate's reach of 4.24 mm from the axis,
    so 0.2 mm certifies each first step of 1 deg, and a side takes one sample a degree."""
    world = make_world()
    parts = {
        "TST-0001": box((100, 100, 100), (1, 1, 1)),
        "TST-0002": box((-1, -2, -1), (2, 102, 2)),
        "TST-0003": box((1.2, -3, -3), (1, 6, 6)),
    }
    across = IDENTITY.copy()
    across[3] = -3.4
    plates = [
        {"occurrence": "plate-1", "pn": "TST-0003", "placement": IDENTITY},
        {"occurrence": "plate-2", "pn": "TST-0003", "placement": across},
    ]

    subjects = _sweep(world, _arm_scene(world, parts, plates, [-10, 20]))

    assert {name: (each["status"], each["measured"], each["samples"]) for name, each in subjects.items()} == {
        "j-001/low": ("pass", 10.0, 11),
        "j-001/high": ("pass", 20.0, 21),
    }


def _evaluated(nominal: int, travels: list[float]) -> list[tuple[float, ...]]:
    """The arm's placement that the kinematic model gives at each of ``travels`` from ``nominal``: the poses a sweep
    evaluates, rounded through the absolute joint value as the sweep's are."""
    from benchhand_contracts.models.project.assembly_schema import ProjectJoint
    from benchhand_kernel.kinematics import Kinematics

    joint = {"type": "revolute", "parent": "base", "child": "arm", "axis": [1, 0, 0], "origin": [0, 0, 0]}
    joint |= {"nominal": nominal, "range": [nominal, nominal + 1]}
    model = Kinematics({"j-001": ProjectJoint.model_validate(joint)}, {"base": IDENTITY, "arm": IDENTITY})
    return [model.placements({"j-001": nominal + each})["arm"] for each in travels]


def test_a_huge_nominal_bounds_the_arm_by_the_angle_the_model_evaluates_not_the_step_requested(
    make_world: Any,
) -> None:
    """At a nominal of 2**48 deg the joint values round to 1/16 deg and their radians to 2**-10, so the model turns
    the arm 9/1024 rad, 0.5036 deg, for each half of the first step of 1 deg. A post 10 mm from the axis sits at that
    turn; both ends of the step clear it by 0.0878 mm, more than half a degree's travel there, 0.0873 mm. The sweep
    bounds the step by the turn evaluated, halves it, and fails at the first pose that overlaps."""
    from benchhand_kernel import measure

    world = make_world()
    nominal = 2**48
    arm, post = box((-1, 1, -0.00005), (2, 99, 0.0001)), box((-1, 9.999, -0.00005), (2, 0.002, 0.0001))
    parts = {"TST-0001": box((100, 100, 100), (1, 1, 1)), "TST-0002": arm, "TST-0003": post}
    turned = _turned(math.degrees(9 / 1024))
    placed = {"occurrence": "post", "pn": "TST-0003", "placement": turned}
    travels = [step * FLOOR for step in range(65)]
    still = measure.placed(post, turned)
    exhaustive = [
        travel
        for travel, matrix in zip(travels, _evaluated(nominal, travels), strict=True)
        if measure.overlap_components(measure.placed(arm, matrix), still)
    ]

    high = _sweep(world, _arm_scene(world, parts, [placed], [nominal, nominal + 1], nominal))["j-001/high"]

    assert exhaustive[0] == 30 * FLOOR
    assert 1.0 not in exhaustive
    assert (high["status"], high.get("reason")) == ("fail", "sweep.collision")
    assert (high["collision"]["b"], high["collision"]["pose"]) == ("post", 30 * FLOOR)
    assert high["measured"] < 30 * FLOOR


def test_a_fit_whose_region_holds_the_whole_post_still_bounds_the_fin_outside_its_own_region(
    make_world: Any,
) -> None:
    """The post's region holds the whole post and the joint's origin, and the fin's holds the origin and only the
    fin's middle. The overlap at 10.5 mm lies outside the fin's region, so the fit doesn't explain it."""
    world = make_world()
    request = _fin_scene(world, False)
    fit = {
        "id": "IF-002",
        "kind": "fit",
        "a": "fin",
        "b": "post",
        "a_region": {"min": [-0.01, -0.5, -0.5], "max": [0.01, 0.5, 0.5]},
        "b_region": {"min": [-11.0, -2.0, -2.0], "max": [1.0, 2.0, 2.0]},
    }
    request["fits"] = [fit]

    subjects = _sweep(world, request)

    high = subjects["j-001/high"]
    assert (high["status"], high["collision"]["a"], high["collision"]["b"]) == ("fail", "fin", "post")
    assert high["collision"]["pose"] < 10.55
    assert high["left_out"] == [fit]
    assert (subjects["j-001/low"]["status"], subjects["j-001/low"]["measured"]) == ("pass", 10.0)


def test_a_fit_region_that_holds_the_fin_by_less_than_the_rounding_still_bounds_the_fin_between_samples(
    make_world: Any,
) -> None:
    """The fin's region holds the whole fin, but reaches only 5e-7 mm past each of its X faces: within the rounding
    of the kernel's bounds. The fin misses the post at the samples at 10 and 11 mm, and its overlap at 10.5 mm reaches
    the region's face, so the bound keeps the band by the face and the halving finds that overlap on the boundary."""
    world = make_world()
    request = _fin_scene(world, False)
    edge = 0.025 + 5e-7
    request["fits"] = [
        {
            "id": "IF-004",
            "kind": "fit",
            "a": "fin",
            "b": "post",
            "a_region": {"min": [-edge, -1.5, -1.5], "max": [edge, 1.5, 1.5]},
        }
    ]

    high = _sweep(world, request)["j-001/high"]

    assert (high["status"], high["reason"]) == ("unknown", "sweep.fit_boundary")
    assert high["boundary"][0]["pose"] == 10.453125
    assert 10.45 < high["boundary"][-1]["pose"] < 10.55


def test_a_side_shorter_than_the_rounding_of_a_step_is_still_bounded_and_a_touch_leaves_it_unknown(
    make_world: Any,
) -> None:
    """The post touches the fin at nominal, and the high side moves 5e-10 mm into it."""
    world = make_world()
    request = _fin_scene(world, False, post_at=0.05)
    request["joints"][0]["range"] = [0, 5e-10]

    subjects = _sweep(world, request)

    high = subjects["j-001/high"]
    assert (high["status"], high["reason"]) == ("unknown", "sweep.clearance_unbounded")
    assert [(each["from"], each["to"]) for each in high["unbounded"]] == [(0.0, 5e-10)]
    assert (subjects["j-001/low"]["status"], subjects["j-001/low"]["measured"]) == ("pass", 0.0)


def test_a_fit_whose_region_can_t_be_cut_is_not_left_out_and_bounds_nothing(make_world: Any) -> None:
    """A region of no thickness holds the joint's origin, so the fit qualifies, but OCCT has no box to cut."""
    world = make_world()
    request = _fin_scene(world, False)
    request["fits"] = [
        {
            "id": "IF-003",
            "kind": "fit",
            "a": "fin",
            "b": "post",
            "a_region": {"min": [-0.01, -0.5, 0.0], "max": [0.01, 0.5, 0.0]},
        }
    ]

    subjects = _sweep(world, request)

    assert [each["left_out"] for each in subjects.values()] == [[], []]
    assert (subjects["j-001/low"]["status"], subjects["j-001/low"]["measured"]) == ("pass", 10.0)
    assert (subjects["j-001/high"]["status"], subjects["j-001/high"]["collision"]["pose"]) == (
        "fail",
        10.453125,
    )


@pytest.fixture(scope="module")
def lug(make_world: Any) -> dict[str, dict[str, Any]]:
    world = make_world()
    return _sweep(world, _fixture_request(world, "hinge-sweep-lug"))


def test_in_hinge_sweep_lug_the_lug_outside_the_fit_region_never_passes_on_the_high_side(
    lug: dict[str, dict[str, Any]],
) -> None:
    """The pin and the bushing overlap the whole way, inside IF-001's region. The lug on the moving plate meets the
    stop on the bushing's plate only between the samples at 30 and 31 deg, outside it, and the halving finds it."""
    high = lug["j-001/high"]

    assert (high["status"], high["reason"]) == ("fail", "sweep.collision")
    assert high["collision"]["pose"] == 30.46875
    assert (high["collision"]["a"], high["collision"]["b"]) == ("moving", "fixed")
    assert high["measured"] == 30.453125
    assert high["left_out"] == [FIT]


def test_in_hinge_sweep_lug_the_low_side_passes_because_only_the_fit_region_is_left_out(
    lug: dict[str, dict[str, Any]],
) -> None:
    assert (lug["j-001/low"]["status"], lug["j-001/low"]["measured"]) == ("pass", 45.0)


def test_without_a_region_a_fit_leaves_nothing_out_and_its_overlap_is_a_collision_at_nominal(
    make_world: Any,
) -> None:
    world = make_world()
    request = _fixture_request(world, "hinge-sweep-clear")
    del request["fits"][0]["a_region"]

    subjects = _sweep(world, request)

    assert {
        name: (each["status"], each["collision"]["pose"], each["measured"]) for name, each in subjects.items()
    } == {
        "j-001/low": ("fail", 0.0, 0.0),
        "j-001/high": ("fail", 0.0, 0.0),
    }
    assert [each["left_out"] for each in subjects.values()] == [[], []]


def test_a_region_that_does_not_contain_the_joint_s_origin_leaves_nothing_out(make_world: Any) -> None:
    world = make_world()
    request = _fixture_request(world, "hinge-sweep-clear")
    request["fits"][0]["a_region"] = {"min": [-15.0, 10.0, -4.5], "max": [15.0, 20.0, 4.5]}

    subjects = _sweep(world, request)

    assert {each["status"] for each in subjects.values()} == {"fail"}
    assert [each["left_out"] for each in subjects.values()] == [[], []]


def test_in_slider_sweep_the_low_side_passes_in_mm_and_the_high_side_fails_at_the_end_stop(
    make_world: Any,
) -> None:
    """IF-001's region holds the carriage with 1 mm to spare along the rail, so the sleeve the carriage and the rail
    overlap in lies inside it by more than the rounding of the kernel's bounds."""
    world = make_world()

    subjects = _sweep(world, _fixture_request(world, "slider-sweep"))

    assert (
        subjects["j-001/low"]["status"],
        subjects["j-001/low"]["measured"],
        subjects["j-001/low"]["unit"],
    ) == (
        "pass",
        20.0,
        "mm",
    )
    high = subjects["j-001/high"]
    assert (high["status"], high["unit"], high["measured"]) == ("fail", "mm", 20 - FLOOR)
    assert (high["collision"]["pose"], high["collision"]["a"], high["collision"]["b"]) == (
        20 + FLOOR,
        "carriage",
        "end-stop",
    )


@pytest.mark.parametrize("beyond", [0.0, 5e-7])
def test_an_overlap_that_reaches_a_fit_region_s_face_is_unknown_on_the_boundary_never_intended(
    make_world: Any, beyond: float
) -> None:
    """The region of IF-001 ends at the carriage's own ends, x -10 and 10, or within the rounding of the kernel's
    bounds past them, so the sleeve the carriage and the rail overlap in reaches its face at every sample (design-v8.7
    §2, as ``no_interference`` reads it). The bound keeps that band, which touches the rail, so no interval of the pair
    is certified either. The high side's collision with the end stop is still a fail, and none of its travel is
    credited clear past the ambiguous nominal."""
    world = make_world()
    request = _fixture_request(world, "slider-sweep")
    edge = 10.0 + beyond
    request["fits"][0]["a_region"] = {"min": [-edge, -5.5, -5.5], "max": [edge, 5.5, 5.5]}

    subjects = _sweep(world, request)

    low = subjects["j-001/low"]
    assert (low["status"], low["reason"]) == ("unknown", "sweep.fit_boundary")
    assert "measured" not in low
    assert low["boundary"][0] == {"pose": 0.0, "a": "carriage", "b": "rail", "interface": "IF-001"}
    assert len(low["boundary"]) == min(low["samples"], 64)
    assert [each["pose"] for each in low["boundary"]] == sorted(each["pose"] for each in low["boundary"])
    assert {(each["a"], each["b"]) for each in low["unbounded"]} == {("carriage", "rail")}
    high = subjects["j-001/high"]
    assert (high["status"], high["collision"]["b"]) == ("fail", "end-stop")
    assert high["collision"]["pose"] > 20
    assert high["measured"] == 0.0


def test_a_fixed_joint_is_not_applicable_with_fixed_joint_and_has_no_side(make_world: Any) -> None:
    world = make_world()
    request = _fin_scene(world, True)
    request["joints"].append(
        {
            "joint": "j-002",
            "type": "fixed",
            "parent": "base",
            "child": "post",
            "axis": [1, 0, 0],
            "origin": [0, 0, 0],
            "nominal": 0,
            "range": [0, 0],
        }
    )

    values = world.values(request)

    assert [(each["joint"], each.get("side"), each["status"]) for each in values["subjects"]] == [
        ("j-001", "low", "pass"),
        ("j-001", "high", "fail"),
        ("j-002", None, "not_applicable"),
    ]
    assert values["subjects"][2] == {"joint": "j-002", "status": "not_applicable", "reason": "fixed_joint"}


def test_a_nominal_outside_the_range_is_refused_as_a_malformed_query(make_world: Any) -> None:
    world = make_world()
    request = _fin_scene(world, True)
    request["joints"][0]["nominal"] = 50

    output = world.inspect(request).result["output"]

    assert output["operation"] == "joint_sweep"
    assert output["invalid"]["code"] == "kernel.query_invalid"
    assert "j-001" in output["invalid"]["message"]


def test_an_interface_that_names_an_occurrence_the_request_lacks_is_refused(make_world: Any) -> None:
    world = make_world()
    request = _fin_scene(world, True)
    request["fits"] = [{"id": "IF-009", "kind": "fit", "a": "fin", "b": "ghost"}]

    output = world.inspect(request).result["output"]

    assert output["invalid"]["code"] == "kernel.query_invalid"
    assert "ghost" in output["invalid"]["message"]
