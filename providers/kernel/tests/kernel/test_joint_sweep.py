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
from typing import Any

import pytest
from provider_driver import FEATURES
from repo_support import CHECKOUT
from test_inspect import IDENTITY, World, box

pytestmark = pytest.mark.skipif(
    os.environ.get("BENCHHAND_KERNEL_SUITE") != "build123d",
    reason="python-fcl and pin are in the build123d environment only",
)

FIXTURES = CHECKOUT / "tests" / "fixtures"
FLOOR = 1 / 64
REUSE = (*FEATURES, "sweep-reuse")
"""What a host that reuses sweep sides offers: ``joint_sweep`` then gives each side's ``moving``, ``engaged`` and
``envelope``."""
RECORD_PAD_MM = 0.1
"""The pad the host's lookup adds to ``CUT_INSET_MM`` in the margin it grows a side's envelope by before it reads a
static occurrence's placed record box against it (result cache design §5.6)."""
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


def _sweep(
    world: World, request: dict[str, Any], features: tuple[str, ...] = REUSE
) -> dict[str, dict[str, Any]]:
    """The subjects of a sweep by ``joint/side``, or by ``joint`` for a fixed joint, from a provider the host offered
    ``features``."""
    values = world.values(request, features)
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


def _evaluated(joint: dict[str, Any], travels: list[float]) -> list[tuple[float, ...]]:
    """The placement of the joint's child that the kinematic model gives at each of ``travels`` from its nominal:
    the poses a sweep evaluates, rounded through the absolute joint value as the sweep's are."""
    from benchhand_contracts.models.project.assembly_schema import ProjectJoint
    from benchhand_kernel.kinematics import Kinematics

    table = {"j-001": ProjectJoint.model_validate({key: joint[key] for key in joint if key != "joint"})}
    model = Kinematics(table, {joint["parent"]: IDENTITY, joint["child"]: IDENTITY})
    return [model.placements({"j-001": joint["nominal"] + each})[joint["child"]] for each in travels]


HUGE = 2**48
"""A joint value whose poses round by more than a sweep resolves: to 1/16 deg or mm, and to 2**-10 rad."""
SLIDE = {"joint": "j-001", "type": "prismatic", "parent": "base", "child": "slide", "axis": [1, 0, 0]}
THIN = ((-3 / 256, -1, -1), (3 / 128, 2, 2))
"""A plate 3/128 mm thin along X, centred on its origin."""


def _slide_scene(world: World, joint: dict[str, Any], post_at: float) -> dict[str, Any]:
    """A thin slide (TST-0002) on the prismatic ``joint``, a post as thin ``post_at`` mm along X, and a ``base`` out
    of the way."""
    parts = {"TST-0001": box((100, 100, 100), (1, 1, 1)), "TST-0002": box(*THIN), "TST-0003": box(*THIN)}
    post = IDENTITY.copy()
    post[3] = post_at
    return {
        "operation": "joint_sweep",
        "geometry": [world.part(pn, shape) for pn, shape in parts.items()],
        "occurrences": [
            {"occurrence": "base", "pn": "TST-0001", "placement": IDENTITY},
            {"occurrence": "slide", "pn": "TST-0002", "placement": IDENTITY},
            {"occurrence": "post", "pn": "TST-0003", "placement": post},
        ],
        "joints": [joint],
    }


@pytest.mark.parametrize(
    "huge",
    [
        {"type": "revolute", "child": "arm", "origin": [0, 0, 0], "nominal": HUGE, "range": [HUGE, HUGE + 1]},
        {"origin": [HUGE + 1 / 16, 0, 0], "nominal": HUGE, "range": [HUGE, HUGE + 7 / 16]},
        {"origin": [-HUGE, 0, 0]},
        {"axis": [HUGE, 0, 0]},
        {"placement": HUGE},
    ],
    ids=["revolute", "prismatic", "origin", "axis", "placement"],
)
def test_a_number_at_2_48_is_refused_at_the_kernels_admission_and_never_swept(
    make_world: Any, huge: dict[str, Any]
) -> None:
    """Review r1's revolute case, where half a degree turned the arm 9/1024 rad, and the delta review's prismatic one,
    where the model adds the travel to an origin of 2**48 mm, so a pose rounds by 1/16 mm: each strays further than
    the bound between two samples allowed for. The kernel admits no joint number or placement past 1e6 (its rule, not
    the wire's): it refuses the request with ``kernel.query_invalid`` and a reason before it reads a part, so the host
    reads the sweep as ``unknown``, never ``pass``."""
    from benchhand_contracts.models.provider.protocol_schema import KernelJointSweepInput
    from benchhand_kernel import sweep

    world = make_world()
    request = _slide_scene(world, SLIDE | {"origin": [0, 0, 0], "nominal": 0, "range": [0, 1]}, 3 / 8)
    request["occurrences"][1]["occurrence"] = request["joints"][0]["child"] = huge.get("child", "slide")
    if "placement" in huge:
        request["occurrences"][2]["placement"][3] = huge["placement"]
    else:
        request["joints"][0] |= huge

    output = world.inspect(request).result["output"]
    with pytest.raises(sweep.SweepError) as refused:
        sweep.joint_sweep(KernelJointSweepInput.model_validate(request), lambda pn: pytest.fail(f"read {pn}"))

    assert output["invalid"]["code"] == "kernel.query_invalid"
    assert "holds a number beyond 1e+06 in magnitude" in output["invalid"]["message"]
    assert output["invalid"]["message"] == str(refused.value)


def test_past_the_admission_the_bound_of_the_poses_evaluated_at_2_48_mm_still_never_passes_the_slide(
    make_world: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The delta review's prismatic case with the admission taken away: the model adds each travel to an origin of
    2**48 + 1/16 mm and the poses round to 1/16 mm, so the ends of [7/32, 7/16] are 13/128 mm from the post, more than
    half the configurations' difference there, 3/32 mm, while the pose at 21/64 overlaps it. The bound takes the motion the two
    placements evaluate, not the configurations' difference, so the side never passes nor credits travel through the
    overlap. Before, it passed with 7/16 mm."""
    from benchhand_contracts.models.provider.protocol_schema import KernelJointSweepInput
    from benchhand_kernel import sweep

    world = make_world()
    request = KernelJointSweepInput.model_validate(
        _slide_scene(world, SLIDE | {"origin": [0, 0, 0], "nominal": 0, "range": [0, 1]}, 3 / 8)
    )
    joint = request.joints[0]
    joint.origin, joint.nominal, joint.range = [HUGE + 1 / 16, 0, 0], HUGE, [HUGE, HUGE + 7 / 16]  # type: ignore[assignment]
    shapes = {"TST-0001": box((100, 100, 100), (1, 1, 1)), "TST-0002": box(*THIN), "TST-0003": box(*THIN)}
    monkeypatch.setattr(sweep, "_admit", lambda _: None)

    high = sweep.joint_sweep(request, shapes.__getitem__)["subjects"][1]

    assert (high["side"], high["status"], high["reason"], high["collision"]["b"]) == (
        "high",
        "fail",
        "sweep.collision",
        "post",
    )
    assert high["measured"] < 21 / 64


def test_a_slide_near_1e6_mm_fails_where_the_exhaustive_sweep_first_finds_a_thin_post(
    make_world: Any,
) -> None:
    """The delta review's prismatic case moved in range: an origin and a nominal near 999,990 mm, so each pose rounds
    through a joint value near 1e6. A post 3/128 mm thin sits 3 21/64 mm out, between the samples at 3 and 4 mm, so
    only the halving reaches it. The exhaustive check of the poses the model evaluates, every 1/64 mm, first overlaps
    at 3 20/64 mm; the sweep fails there. The interval before it ends 1/128 mm from the post, which is no more than
    half its step, so the sweep certifies no travel past the pose 2/64 mm short of the overlap."""
    from benchhand_kernel import measure

    world = make_world()
    nominal = 999_990
    joint = SLIDE | {"origin": [nominal + 1 / 16, 0, 0], "nominal": nominal, "range": [nominal, nominal + 7]}
    request = _slide_scene(world, joint, 3 + 21 / 64)
    still = measure.placed(box(*THIN), request["occurrences"][2]["placement"])
    travels = [step * FLOOR for step in range(7 * 64 + 1)]
    exhaustive = [
        travel
        for travel, matrix in zip(travels, _evaluated(joint, travels), strict=True)
        if measure.overlap_components(measure.placed(box(*THIN), matrix), still)
    ]

    subjects = _sweep(world, request)

    high = subjects["j-001/high"]
    assert (exhaustive[0], exhaustive[-1]) == (3 + 20 / 64, 3 + 22 / 64)
    assert (high["status"], high["reason"], high["collision"]["b"]) == ("fail", "sweep.collision", "post")
    assert (high["collision"]["pose"], high["measured"]) == (exhaustive[0], exhaustive[0] - 2 * FLOOR)
    assert (subjects["j-001/low"]["status"], subjects["j-001/low"]["measured"]) == ("pass", 0.0)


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


def _chain_scene(world: World) -> dict[str, Any]:
    """A chain: an ``arm`` on ``j-arm`` about the X axis through the origin, a ``tip`` on ``j-tip`` below it about the
    X axis through (0, 50, 0), a ``cap`` fixed to the tip, a ``post`` the tip meets past about 40 deg, and a ``far``
    block no side comes near. The base is a speck out of the way."""
    parts = {
        "TST-0001": box((100, 100, 100), (1, 1, 1)),
        "TST-0002": box((-1, 1, -1), (2, 48, 2)),
        "TST-0003": box((-1, 51, -1), (2, 20, 2)),
        "TST-0004": box((-1, 72, -1), (2, 3, 2)),
        "TST-0005": box((-1, 60, 8), (2, 2, 2)),
        "TST-0006": box((-100, -100, -100), (5, 5, 5)),
    }
    revolute = {"type": "revolute", "axis": [1, 0, 0], "nominal": 0}
    return {
        "operation": "joint_sweep",
        "geometry": [world.part(pn, shape) for pn, shape in parts.items()],
        "occurrences": [
            {"occurrence": name, "pn": pn, "placement": IDENTITY}
            for name, pn in zip(("base", "arm", "tip", "cap", "post", "far"), parts, strict=True)
        ],
        "joints": [
            {
                "joint": "j-arm",
                **revolute,
                "parent": "base",
                "child": "arm",
                "origin": [0, 0, 0],
                "range": [-5, 5],
            },
            {
                "joint": "j-tip",
                **revolute,
                "parent": "arm",
                "child": "tip",
                "origin": [0, 50, 0],
                "range": [-30, 60],
            },
            {
                "joint": "j-cap",
                "type": "fixed",
                "parent": "tip",
                "child": "cap",
                "axis": [1, 0, 0],
                "origin": [0, 0, 0],
                "nominal": 0,
                "range": [0, 0],
            },
        ],
    }


@pytest.fixture(scope="module")
def chain(make_world: Any) -> dict[str, Any]:
    """The chain's request, its world and the subjects of a sweep of every joint."""
    world = make_world()
    request = _chain_scene(world)
    return {"world": world, "request": request, "full": _sweep(world, request)}


@pytest.mark.parametrize("subset", [["j-tip"], ["j-cap", "j-arm"]], ids=["below", "above-and-fixed"])
def test_a_sweep_of_a_joint_subset_gives_the_subjects_of_the_full_sweep_for_those_joints(
    chain: dict[str, Any], subset: list[str]
) -> None:
    """The kernel still poses the scene from the whole joint table: each subject of the subset is the one a sweep of
    every joint gives, moving, engaged and envelope included, in the joint table's order, and no other joint's. In
    the full sweep the tip collides with the post and every other side passes, so the subsets hold both outcomes."""
    world, request, full = chain["world"], chain["request"], chain["full"]

    found = world.values({**request, "sweep": subset}, REUSE)["subjects"]

    assert {name: each["status"] for name, each in full.items()} == {
        "j-arm/low": "pass",
        "j-arm/high": "pass",
        "j-tip/low": "pass",
        "j-tip/high": "fail",
        "j-cap": "not_applicable",
    }
    assert (full["j-tip/high"]["collision"]["a"], full["j-tip/high"]["collision"]["b"]) == ("tip", "post")
    expected = [each for name, each in full.items() if name.split("/")[0] in subset]
    assert found == expected


def test_a_sweep_naming_a_joint_the_table_doesn_t_hold_is_refused_as_a_malformed_query(
    chain: dict[str, Any],
) -> None:
    output = (
        chain["world"].inspect({**chain["request"], "sweep": ["j-arm", "j-none"]}, REUSE).result["output"]
    )

    assert output["invalid"] == {
        "code": "kernel.query_invalid",
        "message": "the sweep names the joint j-none, which the joints don't hold",
    }


def test_each_side_names_what_moved_and_the_static_occurrences_it_engaged(chain: dict[str, Any]) -> None:
    """A side moves the occurrences that ride on its joint or below it, in the request's order. The post the tip
    meets is engaged; the far block, which only ever clears by a box gap, never is, nor is anything that moves."""
    full = chain["full"]

    assert {name: each.get("moving") for name, each in full.items()} == {
        "j-arm/low": ["arm", "tip", "cap"],
        "j-arm/high": ["arm", "tip", "cap"],
        "j-tip/low": ["tip", "cap"],
        "j-tip/high": ["tip", "cap"],
        "j-cap": None,
    }
    assert "post" in full["j-tip/high"]["engaged"]
    for name, each in full.items():
        if name != "j-cap":
            assert not {"far", *each["moving"]} & set(each["engaged"]), name


def test_a_host_that_doesn_t_offer_sweep_reuse_gets_the_same_results_without_what_reuse_reads(
    chain: dict[str, Any],
) -> None:
    world, request, full = chain["world"], chain["request"], chain["full"]

    plain = _sweep(world, request, FEATURES)

    reuse = {"moving", "engaged", "envelope"}
    assert plain == {name: {k: v for k, v in each.items() if k not in reuse} for name, each in full.items()}


def test_a_reply_gives_what_reuse_reads_for_the_sides_the_whole_reply_s_budget_holds_and_keeps_every_result(
    chain: dict[str, Any],
) -> None:
    """The message limit holds the results and the reuse fields of the first sides only: the later sides' results
    are whole, and only their ``moving``, ``engaged`` and ``envelope`` are left out."""
    from benchhand_contracts.models.provider.protocol_schema import KernelJointSweepInput
    from benchhand_kernel import inspection, sweep
    from benchhand_provider import framing

    world, request, full = chain["world"], chain["request"], chain["full"]
    parsed = KernelJointSweepInput.model_validate(request)
    shape = inspection.Parts(parsed.geometry, world.work).shape
    bare = sweep.joint_sweep(parsed, shape)
    whole = sweep.joint_sweep(parsed, shape, reuse_budget=1 << 30)
    budget = len(framing.dumps(whole)) - 1

    found = sweep.joint_sweep(parsed, shape, reuse_budget=budget)

    assert whole["subjects"] == list(full.values())
    assert len(framing.dumps(found)) <= budget
    kept = ["envelope" in each for each in found["subjects"] if "side" in each]
    assert kept[0] and not kept[-1] and kept == sorted(kept, reverse=True), kept
    reuse = {"moving", "engaged", "envelope"}
    for got, was, plain in zip(found["subjects"], whole["subjects"], bare["subjects"], strict=True):
        assert got in (was, plain), got["joint"]
        assert {k: v for k, v in got.items() if k not in reuse} == plain


def _inside(box_: tuple[Any, Any], envelope: list[dict[str, list[float]]]) -> bool:
    low, high = box_
    return any(
        all(each["min"][k] <= low[k] and high[k] <= each["max"][k] for k in range(3)) for each in envelope
    )


def _meets(box_: tuple[Any, Any], envelope: list[dict[str, list[float]]], margin: float = 0.0) -> bool:
    low, high = box_
    return any(
        all(low[k] <= each["max"][k] + margin and each["min"][k] - margin <= high[k] for k in range(3))
        for each in envelope
    )


def _assert_every_pose_inside(world: World, request: dict[str, Any], subjects: dict[str, Any]) -> None:
    """Every pose of each side on the grid of 1/64 of a step, which holds every sample the kernel takes, up to its
    last sample: the kinematic model poses the moving occurrences as the kernel does, and each one's OCCT box there
    lies inside one of the side's at most 64 envelope boxes."""
    from benchhand_contracts.models.project.assembly_schema import ProjectJoint
    from benchhand_contracts.models.provider.protocol_schema import KernelJointSweepInput
    from benchhand_kernel import inspection, measure
    from benchhand_kernel.kinematics import Kinematics

    parts = inspection.Parts(KernelJointSweepInput.model_validate(request).geometry, world.work)
    pn = {each["occurrence"]: each["pn"] for each in request["occurrences"]}
    table = {
        each["joint"]: ProjectJoint.model_validate({key: each[key] for key in each if key != "joint"})
        for each in request["joints"]
    }
    model = Kinematics(
        table, {each["occurrence"]: tuple(each["placement"]) for each in request["occurrences"]}
    )
    for name, subject in subjects.items():
        if "side" not in subject:
            continue
        envelope = subject["envelope"]
        assert 1 <= len(envelope) <= 64, name
        last = subject["collision"]["pose"] if subject["status"] == "fail" else subject["measured"]
        sign = -1 if subject["side"] == "low" else 1
        for step in range(round(last * 64) + 1):
            placed = model.placements({subject["joint"]: sign * step * FLOOR})
            for path in subject["moving"]:
                found = measure.box(measure.placed(parts.shape(pn[path]), placed[path]))
                corners = (found.CornerMin().Coord(), found.CornerMax().Coord())
                assert _inside(corners, envelope), (name, path, step * FLOOR)


def test_every_box_a_moving_occurrence_takes_at_a_pose_of_a_side_lies_inside_its_envelope(
    chain: dict[str, Any],
) -> None:
    """Each side's envelope holds every pose of its moving occurrences. The far block's box meets none of them."""
    from benchhand_kernel import measure

    world, request, full = chain["world"], chain["request"], chain["full"]
    [far] = [each for each in request["occurrences"] if each["occurrence"] == "far"]
    shape = measure.box(measure.placed(_part_shape(world, request, far["pn"]), far["placement"]))
    far_box = (shape.CornerMin().Coord(), shape.CornerMax().Coord())

    _assert_every_pose_inside(world, request, full)

    for name, subject in full.items():
        if "side" in subject:
            assert not _meets(far_box, subject["envelope"]), name


def _part_shape(world: World, request: dict[str, Any], pn: str) -> Any:
    """The shape of ``pn`` as the kernel reads it from the request's geometry."""
    from benchhand_contracts.models.provider.protocol_schema import KernelJointSweepInput
    from benchhand_kernel import inspection

    return inspection.Parts(KernelJointSweepInput.model_validate(request).geometry, world.work).shape(pn)


def test_a_side_of_more_first_steps_than_64_joins_consecutive_ones_into_at_most_64_envelope_boxes(
    make_world: Any,
) -> None:
    """The fork's arm turns 100 deg each way, certified one sample a degree: 100 first-step intervals a side, more
    than 64 envelope boxes hold one each, so consecutive ones share a box, and the boxes still hold every pose."""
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
    request = _arm_scene(world, parts, plates, [-100, 100])

    subjects = _sweep(world, request)

    for name in ("j-001/low", "j-001/high"):
        side = subjects[name]
        assert (side["status"], side["samples"]) == ("pass", 101), name
        assert len(side["envelope"]) <= 64, name
    _assert_every_pose_inside(world, request, subjects)


def _roof_shelf() -> Any:
    """A shelf 20 by 10 mm whose roof is an unmeshed Bezier surface with Z control values 0, 20 and 0 across X, so
    it peaks at 10 mm over a base at -5 mm, while OCCT's plain box of it reaches the control pole at 20 mm."""
    from build123d import Bezier, Face, Polyline, Shell, Solid, Vector, Wire

    roof = Face.make_bezier_surface(
        [[Vector(x, y, z) for y in (0, 10)] for x, z in ((0, 0), (10, 20), (20, 0))]
    )

    def side(y: float) -> Any:
        curve = Bezier((0, y, 0), (10, y, 20), (20, y, 0))
        return Face(Wire([curve, *Polyline((20, y, 0), (20, y, -5), (0, y, -5), (0, y, 0)).edges()]))

    def flat(*corners: tuple[float, float, float]) -> Any:
        return Face(Wire(Polyline(*corners, corners[0]).edges()))

    walls = [
        flat((0, 0, -5), (20, 0, -5), (20, 10, -5), (0, 10, -5)),
        flat((0, 0, 0), (0, 0, -5), (0, 10, -5), (0, 10, 0)),
        flat((20, 0, 0), (20, 0, -5), (20, 10, -5), (20, 10, 0)),
    ]
    return Solid(Shell([roof, side(0), side(10), *walls])).wrapped


def _slider_scene(world: World, shelf: tuple[str, Any]) -> dict[str, Any]:
    """A slider 2 mm thick at Z 14 to 16 mm that slides 60 mm along X over ``shelf``, ``(pn, shape)``, placed at
    the origin, on a prismatic joint with a far fixed ``base`` as its parent."""
    pn, shape = shelf
    parts = {
        "TST-0001": box((100, 100, 100), (1, 1, 1)),
        "TST-0002": box((-30, 0, 14), (5, 10, 2)),
        pn: shape,
    }
    return {
        "operation": "joint_sweep",
        "geometry": [world.part(each, solid) for each, solid in parts.items()],
        "occurrences": [
            {"occurrence": "base", "pn": "TST-0001", "placement": IDENTITY},
            {"occurrence": "slider", "pn": "TST-0002", "placement": IDENTITY},
            {"occurrence": "shelf", "pn": pn, "placement": IDENTITY},
        ],
        "joints": [
            {
                "joint": "j-001",
                "type": "prismatic",
                "parent": "base",
                "child": "slider",
                "axis": [1, 0, 0],
                "origin": [0, 0, 0],
                "nominal": 0,
                "range": [-5, 60],
            }
        ],
    }


def test_a_static_part_the_lookup_reads_as_clear_of_a_side_s_envelope_by_its_record_box_can_t_change_the_side(
    make_world: Any,
) -> None:
    """Review of #1899: a pass is primed with a flat block under the slider's path, then only the block is replaced
    by the Bezier-roofed shelf. The host's lookup reads the shelf by its record box, ``bounds_mm`` placed and grown
    by the lookup's margin, which stays below the old sides' envelopes, so it would reuse each side: the fresh sweep
    gives the very sides the block gave and engages nothing. OCCT's plain box of the shelf reaches the slider, so a
    sweep that read static boxes by it would engage the shelf and differ."""
    from benchhand_kernel import measure, sweep

    world = make_world()
    primed = _sweep(world, _slider_scene(world, ("TST-0003", box((0, 0, -5), (20, 10, 5)))))
    request = _slider_scene(world, ("TST-0004", _roof_shelf()))

    fresh = _sweep(world, request)

    shelf = _part_shape(world, request, "TST-0004")
    loose = measure.box(shelf)
    assert loose.CornerMax().Z() > 16 > 14 > measure.bounds_of(shelf)[1][2]
    record = measure.bounds_of(shelf)
    margin = sweep.CUT_INSET_MM + RECORD_PAD_MM
    for name in ("j-001/low", "j-001/high"):
        assert primed[name]["status"] == "pass", name
        assert not _meets(record, primed[name]["envelope"], margin), name
        assert fresh[name] == primed[name], name
        assert fresh[name]["engaged"] == [], name


def _carried_and_exact(
    request: dict[str, Any], world: World, monkeypatch: pytest.MonkeyPatch
) -> tuple[dict[str, Any], dict[str, Any], int, int]:
    """The values of one sweep as shipped and of the same sweep that takes every exact distance, with no distance
    carried from an earlier sample (the walk before bead bhn-l1x22), and the exact distances each took."""
    from benchhand_contracts.models.provider.protocol_schema import KernelJointSweepInput
    from benchhand_kernel import inspection, measure, sweep

    parsed = KernelJointSweepInput.model_validate(request)
    shape = inspection.Parts(parsed.geometry, world.work).shape
    exact = measure.distance
    calls = [0]

    def counted(*args: Any, **kwargs: Any) -> float:
        calls[0] += 1
        return exact(*args, **kwargs)

    monkeypatch.setattr(measure, "distance", counted)
    carried = sweep.joint_sweep(parsed, shape, reuse_budget=1 << 30)
    carried_calls, calls[0] = calls[0], 0
    with monkeypatch.context() as patched:
        patched.setattr(sweep.Side, "_carried", lambda *_: -math.inf)
        every = sweep.joint_sweep(parsed, shape, reuse_budget=1 << 30)
    return carried, every, carried_calls, calls[0]


@pytest.mark.parametrize(
    ("fixture", "fewer"),
    [("hinge-sweep", True), ("hinge-sweep-clear", True), ("hinge-sweep-lug", False), ("slider-sweep", True)],
)
def test_a_distance_carried_from_an_earlier_sample_gives_the_subjects_every_exact_distance_gives(
    fixture: str, fewer: bool, make_world: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Bead bhn-l1x22: a pair whose last exact distance, less the most its moving occurrence moved since, still
    clears the bound takes no exact distance there. Every subject of each sweep fixture, its ``engaged`` and envelope
    included, is what the walk that measures every distance gives, with fewer exact distances taken where a pair
    stays apart by more than a step's motion (``fewer``); the lug's pairs stay within it, so it takes them all."""
    world = make_world()
    carried, every, carried_calls, every_calls = _carried_and_exact(
        _fixture_request(world, fixture), world, monkeypatch
    )

    assert carried == every
    assert (carried_calls < every_calls) == fewer, (carried_calls, every_calls)


def test_the_chain_s_subjects_are_the_same_with_a_distance_carried(
    chain: dict[str, Any], monkeypatch: pytest.MonkeyPatch
) -> None:
    """The chain's joints, revolute ones among them, each sweep its moving occurrences past static ones it stays
    near: the carried distance changes no subject there either."""
    carried, every, carried_calls, every_calls = _carried_and_exact(
        chain["request"], chain["world"], monkeypatch
    )

    assert carried == every
    assert carried_calls <= every_calls
