# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

# pyright: reportAttributeAccessIssue=false
# mujoco's names come from its C extension by star import, with no type stubs, so pyright can't see them.

"""One run of a hold case: the model steps at its fixed timestep for the case's ``duration_s``, and each held joint's
drift is the largest distance from its start it reached at the end of any step (design-v8.8 M6.9b).

The run is single-threaded and deterministic: MuJoCo steps one ``MjData`` on the calling thread, and nothing in the
run is random, so one input gives the same drift on one host every time. It is bounded in time: past
:data:`BOUND_S` of wall time it stops and is :class:`OverBound`, whatever simulated time it reached. The bound and
the cancel are checked every :data:`CHECK_EVERY` steps."""

from __future__ import annotations

import math
import time
from collections.abc import Callable
from dataclasses import dataclass
from typing import Final

import mujoco

from .scene import Scene

__all__ = ["BOUND_S", "CHECK_EVERY", "Diverged", "OverBound", "drifts"]

BOUND_S: Final = 240.0
"""The wall time a run may take, below the host's default hook deadline of 300 s, so the provider answers first."""
CHECK_EVERY: Final = 1000


class OverBound(Exception):
    """The run passed its bound of wall time, ``bound_s``, at ``reached_s`` of simulated time."""

    def __init__(self, bound_s: float, reached_s: float) -> None:
        super().__init__(
            f"the run passed its bound of {bound_s:g} s of wall time at {reached_s:g} s of the case"
        )
        self.bound_s = bound_s
        self.reached_s = reached_s


class Diverged(Exception):
    """A joint's value stopped being a finite number."""


@dataclass(frozen=True)
class Drift:
    joint: str
    unit: str
    value: float


def _shown(kind: str, value: float) -> tuple[str, float]:
    return ("deg", math.degrees(value)) if kind == "revolute" else ("mm", value * 1000.0)


def drifts(
    scene: Scene,
    duration_s: float,
    checkpoint: Callable[[float], None] = lambda _fraction: None,
    bound_s: float = BOUND_S,
) -> list[Drift]:
    """Each held joint's drift over ``duration_s``, in the scene's held order. ``checkpoint`` is called with the
    fraction done every :data:`CHECK_EVERY` steps, and may raise to stop the run."""
    model = scene.model
    data = mujoco.MjData(model)
    for held in scene.held:
        data.qpos[held.address] = held.start
    mujoco.mj_forward(model, data)
    steps = max(1, math.ceil(duration_s / model.opt.timestep - 1e-9))
    peak = [0.0] * len(scene.held)
    deadline = time.monotonic() + bound_s
    for step in range(1, steps + 1):
        mujoco.mj_step(model, data)
        for index, held in enumerate(scene.held):
            moved = abs(float(data.qpos[held.address]) - held.start)
            if not math.isfinite(moved):
                raise Diverged(f"joint {held.joint} left the finite numbers at {data.time:g} s")
            peak[index] = max(peak[index], moved)
        if step % CHECK_EVERY == 0 or step == steps:
            if time.monotonic() > deadline:
                raise OverBound(bound_s, float(data.time))
            checkpoint(step / steps)
    return [
        Drift(held.joint, *_shown(held.type, value)) for held, value in zip(scene.held, peak, strict=True)
    ]
