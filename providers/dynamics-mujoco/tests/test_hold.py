# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""``dynamics/hold`` on the provider process, against answers worked out by hand (design-v8.8 M6.9b).

The pendulum is a point of mass m on a horizontal arm of length L, about a hinge along y, under gravity g down z,
with a dry friction torque f. Gravity's torque is m g L, and the point's inertia about the hinge m L^2. Over a short
run the arm stays near horizontal, so its angular acceleration is (m g L - f) / (m L^2), and its drift after t is
half that times t^2. At 0.05 s the arm has turned 3.4 deg, where the torque has fallen by 0.2 %."""

from __future__ import annotations

import math
from typing import Any

import pytest
from benchhand_dynamics_mujoco import run
from benchhand_dynamics_mujoco.provider import TIMEOUT, hold_result
from benchhand_provider.conformance.cases import Kit
from conftest import IDENTITY, call, error_of, pendulum, result_of

G = 9.81


def drift(message: dict[str, Any]) -> tuple[str, str, float]:
    result = result_of(message)
    assert result["coverage"] == {"status": "pass"}, result
    ((one),) = result["output"]["drift"]
    return one["joint"], one["unit"], one["value"]


def test_a_pendulum_with_known_friction_drifts_its_closed_form_answer_within_2_percent(kit: Kit) -> None:
    mass, arm, friction, seconds = 1.0, 0.1, 0.5, 0.05
    closed = math.degrees(0.5 * (mass * G * arm - friction) / (mass * arm**2) * seconds**2)

    joint, unit, value = drift(call(kit, pendulum(friction_nm=friction, duration_s=seconds)))

    assert (joint, unit) == ("j-001", "deg")
    assert closed == pytest.approx(3.4449, abs=1e-4)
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
    request["bodies"][1]["mass_g"] = 1.0
    request["bodies"][1]["centre_mm"] = [50, 0, 0]
    request["bodies"].append(
        {"occurrence": "fore", "placement": IDENTITY, "mass_g": 1000.0, "centre_mm": [200, 0, 0]}
    )
    return request


def test_a_joint_the_case_doesn_t_hold_stays_welded_at_its_start_and_sets_the_held_joint_s_load(
    kit: Kit,
) -> None:
    _, _, straight = drift(call(kit, two_link(0.0)))
    _, _, folded = drift(call(kit, two_link(90.0)))
    torque = 1.0 * G * 0.2 + 0.001 * G * 0.05 - 1.5
    inertia = 1.0 * 0.2**2 + 0.001 * 0.05**2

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
    ],
    ids=["no-bodies", "parent-missing", "zero-axis", "not-rigid", "payload-nowhere"],
)
def test_a_scene_the_model_can_t_be_built_from_is_refused_before_any_run(
    kit: Kit, change: Any, wanted: str
) -> None:
    request = pendulum()
    change(request)

    code, message = error_of(call(kit, request))

    assert code == "invalid-params"
    assert wanted in message
