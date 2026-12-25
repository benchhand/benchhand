# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

# pyright: reportAttributeAccessIssue=false
# mujoco's names come from its C extension by star import, with no type stubs, so pyright can't see them.

"""``dynamics/hold`` on the provider process, against answers worked out by hand (design-v8.8 M6.9b).

The pendulum is a solid cube of mass m and side a on a horizontal arm of length L, about a hinge along y, under
gravity g down z, with a dry friction torque f. Gravity's torque is m g L, and the cube's inertia about the hinge
m L^2 + m a^2 / 6. Over a short run the arm stays near horizontal, so its angular acceleration is
(m g L - f) / (m L^2 + m a^2 / 6), and its drift after t is half that times t^2. At 0.05 s the arm has turned
3.4 deg, where the torque has fallen by 0.2 %."""

from __future__ import annotations

import math
from pathlib import Path
from typing import Any

import pytest
from benchhand_dynamics_mujoco import run
from benchhand_dynamics_mujoco.provider import TIMEOUT, hold_result
from benchhand_provider import ProtocolError
from benchhand_provider.conformance.cases import Kit
from conftest import IDENTITY, body, call, cube_kg_m2, error_of, pendulum, result_of

G = 9.81


def drift(message: dict[str, Any]) -> tuple[str, str, float]:
    result = result_of(message)
    assert result["coverage"] == {"status": "pass"}, result
    ((one),) = result["output"]["drift"]
    return one["joint"], one["unit"], one["value"]


def test_a_pendulum_with_known_friction_drifts_its_closed_form_answer_within_2_percent(kit: Kit) -> None:
    mass, arm, friction, seconds = 1.0, 0.1, 0.5, 0.05
    closed = math.degrees(0.5 * (mass * G * arm - friction) / (mass * arm**2 + cube_kg_m2(mass)) * seconds**2)

    joint, unit, value = drift(call(kit, pendulum(friction_nm=friction, duration_s=seconds)))

    assert (joint, unit) == ("j-001", "deg")
    assert closed == pytest.approx(3.4392, abs=1e-4)
    assert value == pytest.approx(closed, rel=0.02)


def test_a_slide_with_known_friction_drifts_its_closed_form_answer_in_mm_within_2_percent(kit: Kit) -> None:
    """A vertical slide: the force is m g - f whatever the travel, so the drift is exact at any time."""
    request = pendulum(friction_nm=4.0, duration_s=0.1, type="prismatic", axis=[0, 0, 1])
    closed = 0.5 * (1.0 * G - 4.0) / 1.0 * 0.1**2 * 1000

    joint, unit, value = drift(call(kit, request))

    assert (joint, unit) == ("j-001", "mm")
    assert value == pytest.approx(closed, rel=0.02)


def test_friction_above_gravity_s_torque_holds_the_joint_still(kit: Kit) -> None:
    _, _, value = drift(call(kit, pendulum(friction_nm=1.5, duration_s=10.0)))

    assert value < 1e-6


def test_damping_slows_the_drift(kit: Kit) -> None:
    _, _, free = drift(call(kit, pendulum()))
    _, _, damped = drift(call(kit, pendulum(damping=0.2)))

    assert damped < free * 0.9


def test_two_runs_of_one_input_give_identical_drifts(kit: Kit) -> None:
    request = pendulum(friction_nm=0.9, duration_s=2.0)

    first, second = call(kit, request), call(kit, request)

    assert result_of(first)["output"] == result_of(second)["output"]


def two_link(elbow_start: float) -> dict[str, Any]:
    """A shoulder ``j-001`` held with 1.5 N m, and an elbow ``j-002`` at x = 100 mm that the case doesn't hold, at
    ``elbow_start``. The forearm is 1 kg at x = 200 mm: straight, its lever about the shoulder is 0.2 m, 1.96 N m;
    folded down by 90 deg about y, 0.1 m, 0.98 N m."""
    request = pendulum(friction_nm=1.5, duration_s=0.05)
    request["joints"].append(
        {
            "joint": "j-002",
            "type": "revolute",
            "parent": "arm",
            "child": "fore",
            "axis": [0, 1, 0],
            "origin": [100, 0, 0],
            "nominal": 0,
            "range": [-90, 90],
            "start": elbow_start,
            "held": False,
        }
    )
    request["bodies"][1] = body("arm", 1.0, [50, 0, 0])
    request["bodies"].append(body("fore", 1000.0, [200, 0, 0]))
    return request


def test_a_joint_the_case_doesn_t_hold_stays_welded_at_its_start_and_sets_the_held_joint_s_load(
    kit: Kit,
) -> None:
    _, _, straight = drift(call(kit, two_link(0.0)))
    _, _, folded = drift(call(kit, two_link(90.0)))
    torque = 1.0 * G * 0.2 + 0.001 * G * 0.05 - 1.5
    inertia = 1.0 * 0.2**2 + cube_kg_m2(1.0) + 0.001 * 0.05**2 + cube_kg_m2(0.001)

    assert straight == pytest.approx(math.degrees(0.5 * torque / inertia * 0.05**2), rel=0.02)
    assert folded < 1e-6


def test_a_payload_adds_its_weight_at_its_point(kit: Kit) -> None:
    """500 g at 100 mm on the arm raises the torque from 0.98 to 1.47 N m, past the 1.2 N m of friction."""
    request = pendulum(friction_nm=1.2, duration_s=0.05)
    _, _, unloaded = drift(call(kit, request))
    request["payloads"] = [{"occurrence": "arm", "mass_g": 500.0, "at": [100, 0, 0]}]

    _, _, loaded = drift(call(kit, request))

    assert unloaded < 1e-6
    assert loaded > 0.5


class _Ctx:
    """The two calls a run makes on its context, between steps."""

    def raise_if_cancelled(self) -> None:
        return None

    def progress(self, fraction: float | None = None, **_: Any) -> None:
        return None


def test_a_run_past_its_bound_fails_with_motion_timeout_and_no_drift() -> None:
    result = hold_result(pendulum(duration_s=1.0), _Ctx(), bound_s=0.0)  # type: ignore[arg-type]

    assert result.coverage.status.value == "fail"
    assert result.coverage.reason is not None
    assert result.coverage.reason.startswith(f"{TIMEOUT}: the run passed its bound of 0 s of wall time")
    assert result.output is None


def test_the_bound_sits_below_the_host_s_default_hook_deadline() -> None:
    assert run.BOUND_S < 300


@pytest.mark.parametrize(
    ("change", "wanted"),
    [
        (lambda r: r.pop("bodies"), "the input names no bodies"),
        (
            lambda r: r["joints"][0].update(parent="nowhere"),
            "the parent of joint j-001, nowhere, names no body",
        ),
        (lambda r: r["joints"][0].update(axis=[0, 0, 0]), "the axis of joint j-001 has no length"),
        (
            lambda r: r["bodies"][1].update(placement=[2.0, *IDENTITY[1:]]),
            "the placement of body arm isn't a rigid",
        ),
        (
            lambda r: r.update(payloads=[{"occurrence": "ghost", "mass_g": 5.0, "at": [0, 0, 0]}]),
            "a payload sits on ghost, which is no body",
        ),
        (lambda r: r["bodies"][1].pop("inertia_g_mm2"), "the body arm has no inertia_g_mm2"),
        (
            lambda r: r["bodies"][1].update(inertia_g_mm2=[-1e6, 1e6, 1e6, 0, 0, 0]),
            "the inertia of body arm is no solid's",
        ),
        (
            lambda r: r["bodies"][1].update(inertia_g_mm2=[1e6, 1e6, 3e6, 0, 0, 0]),
            "the inertia of body arm is no solid's",
        ),
        (lambda r: r["bodies"].append(body("arm", 1.0, [100, 0, 0])), "the body arm is named twice"),
        (
            lambda r: r["joints"].append(dict(r["joints"][0], friction_nm=5.0)),
            "the joint j-001 is named twice",
        ),
    ],
    ids=[
        "no-bodies",
        "parent-missing",
        "zero-axis",
        "not-rigid",
        "payload-nowhere",
        "no-inertia",
        "negative-inertia",
        "inertia-no-triangle",
        "body-twice",
        "joint-twice",
    ],
)
def test_a_scene_the_model_can_t_be_built_from_is_refused_before_any_run(
    kit: Kit, change: Any, wanted: str
) -> None:
    request = pendulum()
    change(request)

    code, message = error_of(call(kit, request))

    assert code == "invalid-params"
    assert wanted in message


def coaxial(link_inertias_g_mm2: tuple[float, float]) -> dict[str, Any]:
    """Two frictionless hinges on one axis, y at the origin, both held: ``link`` turns on ``j-001`` and ``tip`` on
    ``j-002`` about the same axis. Each is 1 kg with its centre 100 mm out along x, and each has its own inertia about
    its centre, about y, from ``link_inertias_g_mm2``."""
    request = pendulum(friction_nm=0.0, duration_s=0.01)
    request["joints"][0]["child"] = "link"
    request["joints"].append(dict(request["joints"][0], joint="j-002", parent="link", child="tip"))
    own = [[0.6 * each, each, 0.6 * each, 0.0, 0.0, 0.0] for each in link_inertias_g_mm2]
    request["bodies"][1:] = [
        body("link", 1000.0, [100, 0, 0], own[0]),
        body("tip", 1000.0, [100, 0, 0], own[1]),
    ]
    return request


def test_two_coaxial_links_of_one_lever_and_different_inertias_turn_apart(kit: Kit) -> None:
    """PR #1271 review r1 (P0): a point-mass model gives each link the same m r^2 about the axis, so both fall alike
    and the second joint never moves. With their own inertias, 0.001 and 0.010 kg m^2 about their centres, the links'
    inertias about the axis are 0.011 and 0.020 kg m^2, and the tip turns against the link by half of
    m g r (1/0.011 - 1/0.020) t^2: 0.115 deg in 10 ms, past a 0.05 deg limit the point model would pass."""
    message = call(kit, coaxial((1e6, 1e7)))
    result = result_of(message)
    drifts = {each["joint"]: each["value"] for each in result["output"]["drift"]}
    relative = math.degrees(0.5 * 1.0 * G * 0.1 * (1 / 0.011 - 1 / 0.020) * 0.01**2)
    alone = math.degrees(0.5 * 1.0 * G * 0.1 / 0.011 * 0.01**2)

    assert relative == pytest.approx(0.115, abs=1e-3)
    assert drifts["j-002"] == pytest.approx(relative, rel=0.02)
    assert drifts["j-001"] == pytest.approx(alone, rel=0.02)
    assert drifts["j-002"] > 0.05


def test_a_moving_body_whose_inertia_is_a_point_s_is_refused_with_no_drift() -> None:
    """PR #1271 delta review (P0): six zeros pass every check a solid's tensor must, and would give back the point
    model that holds the second link still, within a 0.05 deg limit it drifts past (above). A solid that moves needs
    each principal moment above 0, so the case is refused and nothing is measured."""
    with pytest.raises(ProtocolError) as refused:
        hold_result(coaxial((0.0, 0.0)), _Ctx())  # type: ignore[arg-type]

    assert refused.value.code == "invalid-params"
    assert "the inertia of body link, which moves, has a principal moment of 0" in str(refused.value)


def test_a_body_that_stays_in_the_world_needs_no_inertia_above_0() -> None:
    """The base rides no joint, so its inertia turns nothing: a zero tensor there leaves the drift as it was."""
    request = pendulum()
    solid = hold_result(request, _Ctx())  # type: ignore[arg-type]
    request["bodies"][0]["inertia_g_mm2"] = [0.0] * 6

    point = hold_result(request, _Ctx())  # type: ignore[arg-type]

    assert solid.output is not None
    assert point.output == solid.output


def test_a_slide_s_drift_is_sampled_only_within_the_duration_asked(kit: Kit) -> None:
    """PR #1271 review r1 (P1): a frictionless vertical slide falls g t^2 / 2, 0.0003066 mm in 0.25 ms. A step of the
    whole 0.5 ms timestep would measure 0.0012263 mm, past a 0.00075 mm minimum the case doesn't reach: the steps end
    at the duration."""
    request = pendulum(friction_nm=0.0, duration_s=0.00025, type="prismatic", axis=[0, 0, 1])

    _, unit, value = drift(call(kit, request))

    assert unit == "mm"
    assert value == pytest.approx(0.5 * G * 0.00025**2 * 1000, rel=1e-6)
    assert value < 0.00075


def test_a_step_mujoco_resets_for_a_bad_velocity_gives_no_drift(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """PR #1271 review r1 (P1): MuJoCo resets the data when a step starts with a bad velocity and counts a warning,
    which leaves a finite pose at nominal. A one-step hold that starts at nominal would read that as no drift: the
    warning refuses it, so the host gets an error and credits nothing. MuJoCo logs the warning to MUJOCO_LOG.TXT in
    the working folder, so the test runs in its own."""
    monkeypatch.chdir(tmp_path)
    real = run.mujoco.mj_step

    def bad_velocity(model: Any, data: Any) -> None:
        data.qvel[0] = math.nan
        real(model, data)

    monkeypatch.setattr(run.mujoco, "mj_step", bad_velocity)

    with pytest.raises(ProtocolError) as refused:
        hold_result(pendulum(duration_s=0.0005), _Ctx())  # type: ignore[arg-type]

    assert refused.value.code == "internal-error"
    assert "BADQVEL" in str(refused.value)


@pytest.mark.parametrize(
    ("clock_after_step", "duration_s"),
    [(lambda _before: math.nan, 0.0005), (lambda before: before, 1e-10)],
    ids=["not-a-number", "stalled"],
)
def test_a_step_whose_clock_isn_t_finite_or_doesn_t_advance_gives_no_drift(
    monkeypatch: pytest.MonkeyPatch, clock_after_step: Any, duration_s: float
) -> None:
    """PR #1271 delta review (note): a clock of NaN escapes a comparison with the time asked, and on a run shorter
    than the clock's slack a clock that stood still reads near enough. A step must leave a finite time past the one
    before it."""
    real = run.mujoco.mj_step

    def odd_clock(model: Any, data: Any) -> None:
        before = float(data.time)
        real(model, data)
        data.time = clock_after_step(before)

    monkeypatch.setattr(run.mujoco, "mj_step", odd_clock)

    with pytest.raises(ProtocolError) as refused:
        hold_result(pendulum(duration_s=duration_s), _Ctx())  # type: ignore[arg-type]

    assert refused.value.code == "internal-error"
    assert "MuJoCo's clock reads" in str(refused.value)


class _Clock:
    """A wall clock that only moves when a test moves it."""

    def __init__(self) -> None:
        self.now = 0.0

    def __call__(self) -> float:
        return self.now


def test_work_past_the_deadline_in_the_first_forward_pass_is_motion_timeout(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """PR #1271 review r1 (P1): the deadline starts before the scene is built, so time spent before the first step
    counts against it."""
    clock, real = _Clock(), run.mujoco.mj_forward

    def slow(model: Any, data: Any) -> None:
        real(model, data)
        clock.now += 11.0

    monkeypatch.setattr(run, "clock", clock)
    monkeypatch.setattr(run.mujoco, "mj_forward", slow)

    result = hold_result(pendulum(duration_s=0.01), _Ctx(), bound_s=10.0)  # type: ignore[arg-type]

    assert (result.coverage.status.value, result.output) == ("fail", None)
    assert result.coverage.reason is not None
    assert result.coverage.reason.startswith(TIMEOUT)


def test_work_past_the_deadline_in_the_last_checkpoint_is_motion_timeout(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """PR #1271 review r1 (P1): the clock is read again after the last checkpoint, so a run that ends past its bound
    returns no drift."""
    clock = _Clock()

    class Slow(_Ctx):
        def progress(self, fraction: float | None = None, **_: Any) -> None:
            if fraction == 1.0:
                clock.now += 11.0

    monkeypatch.setattr(run, "clock", clock)

    result = hold_result(pendulum(duration_s=0.01), Slow(), bound_s=10.0)  # type: ignore[arg-type]

    assert (result.coverage.status.value, result.output) == ("fail", None)
    assert result.coverage.reason is not None
    assert result.coverage.reason.startswith(TIMEOUT)
