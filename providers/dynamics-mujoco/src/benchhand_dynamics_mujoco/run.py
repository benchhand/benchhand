# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

# pyright: reportAttributeAccessIssue=false
# mujoco's names come from its C extension by star import, with no type stubs, so pyright can't see them.

"""One run of a hold case: the model steps for the case's ``duration_s`` and each held joint's drift is the largest
distance from its start it reached at the end of any step (design-v8.8 M6.9b).

The steps fit the duration exactly: the run takes the fewest steps of at most the scene's timestep that end at
``duration_s``, so no sample lies past the time the case asks about. The run is single-threaded and deterministic:
MuJoCo steps one ``MjData`` on the calling thread, and nothing in the run is random, so one input gives the same drift
on one host every time.

A step is credited only when MuJoCo took it as asked: every ``qpos`` and ``qvel`` entry finite, no warning counted
(MuJoCo resets the data after a bad position, velocity or acceleration and counts a warning, and a reset pose is no
drift), and the clock at the step's end. Anything else is :class:`Diverged`, and no drift is returned.

The run is bounded in wall time by one ``deadline`` on :func:`clock`, set by the caller before it builds the scene: it
is checked after the model's first ``mj_forward``, every :data:`CHECK_EVERY` steps after the checkpoint, and once more
after the last; past it the run is :class:`OverBound`, whatever simulated time it reached."""

from __future__ import annotations

import math
import time
from collections.abc import Callable
from dataclasses import dataclass
from typing import Final

import mujoco
import numpy as np

from .scene import Scene

__all__ = ["BOUND_S", "CHECK_EVERY", "Diverged", "OverBound", "clock", "drifts"]

BOUND_S: Final = 240.0
"""The wall time a run may take, below the host's default hook deadline of 300 s, so the provider answers first."""
CHECK_EVERY: Final = 1000
_CLOCK_SLACK: Final = 1e-9
"""Relative: how far MuJoCo's summed clock may sit from the step count times the timestep."""


def clock() -> float:
    """The wall clock the bound is kept on: ``time.monotonic``, which a test replaces."""
    return time.monotonic()


class OverBound(Exception):
    """The run passed its bound of wall time, ``bound_s``, at ``reached_s`` of simulated time."""

    def __init__(self, bound_s: float, reached_s: float) -> None:
        super().__init__(
            f"the run passed its bound of {bound_s:g} s of wall time at {reached_s:g} s of the case"
        )
        self.bound_s = bound_s
        self.reached_s = reached_s


class Diverged(Exception):
    """MuJoCo didn't take a step as asked: a value stopped being finite, it counted a warning, or its clock slipped."""


@dataclass(frozen=True)
class Drift:
    joint: str
    unit: str
    value: float


def _shown(kind: str, value: float) -> tuple[str, float]:
    return ("deg", math.degrees(value)) if kind == "revolute" else ("mm", value * 1000.0)


def _sound(model: object, data: object, expected_s: float, previous_s: float | None = None) -> None:
    """:class:`Diverged` unless the data is what a step MuJoCo took as asked leaves: finite, no warning, on time, and,
    after a step, its clock past ``previous_s``, the time before it: a clock that stood still took no step, however
    near the time asked it reads."""
    warned = [index for index in range(int(mujoco.mjtWarning.mjNWARNING)) if data.warning[index].number > 0]
    if warned:
        names = ", ".join(mujoco.mjtWarning(index).name for index in warned)
        raise Diverged(f"MuJoCo warned of {names} by {data.time:g} s, so it may have reset the run")
    if not (np.isfinite(data.qpos).all() and np.isfinite(data.qvel).all()):
        raise Diverged(f"a joint left the finite numbers by {data.time:g} s")
    time = float(data.time)
    if not math.isfinite(time) or (previous_s is not None and not time > previous_s):
        raise Diverged(f"MuJoCo's clock reads {time:g} s after a step from {previous_s or 0.0:g} s")
    if abs(time - expected_s) > _CLOCK_SLACK * max(expected_s, 1.0):
        raise Diverged(f"MuJoCo's clock reads {time:g} s where the run has reached {expected_s:g} s")


def _over(deadline: float, bound_s: float, reached_s: float) -> None:
    if clock() > deadline:
        raise OverBound(bound_s, reached_s)


def drifts(
    scene: Scene,
    duration_s: float,
    checkpoint: Callable[[float], None] = lambda _fraction: None,
    bound: tuple[float, float] | None = None,
) -> list[Drift]:
    """Each held joint's drift over ``duration_s``, in the scene's held order. ``checkpoint`` is called with the
    fraction done every :data:`CHECK_EVERY` steps and after the last, and may raise to stop the run. ``bound`` is the
    ``(deadline, bound_s)`` the caller set on :func:`clock`; None starts :data:`BOUND_S` now."""
    deadline, bound_s = bound if bound is not None else (clock() + BOUND_S, BOUND_S)
    model = scene.model
    steps = max(1, math.ceil(duration_s / model.opt.timestep - 1e-9))
    model.opt.timestep = duration_s / steps
    data = mujoco.MjData(model)
    for held in scene.held:
        data.qpos[held.address] = held.start
    mujoco.mj_forward(model, data)
    _sound(model, data, 0.0)
    _over(deadline, bound_s, 0.0)
    peak = [0.0] * len(scene.held)
    for step in range(1, steps + 1):
        before = float(data.time)
        mujoco.mj_step(model, data)
        _sound(model, data, step * model.opt.timestep, before)
        for index, held in enumerate(scene.held):
            peak[index] = max(peak[index], abs(float(data.qpos[held.address]) - held.start))
        if step % CHECK_EVERY == 0 or step == steps:
            _over(deadline, bound_s, float(data.time))
            checkpoint(step / steps)
            _over(deadline, bound_s, float(data.time))
    return [
        Drift(held.joint, *_shown(held.type, value)) for held, value in zip(scene.held, peak, strict=True)
    ]
