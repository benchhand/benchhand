# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The ``assembly.insertion_access`` result of one assembly step: whether the part it inserts has a clear path
into place past the parts placed before it (bead bhn-i1lhf).

``assembly_order`` judges which parts are in place at each step, never their geometry, so an order it passes may
still push a part through one already seated. This check sweeps each inserted part along its step's ``direction``
in the kernel: the kernel's ``tool_reach``, judged by :mod:`benchhand_core.checks.reach` with ``insertion`` set, with the part itself as the envelope and ``unit_travels`` set, so what
travels with it is no obstacle (provider protocol 2.36.0). A step that installs a sub-build's unit sweeps each
occurrence of the unit, the unit travelling together.

- **Obstacles.** The occurrences in place at the step's state in its own build, less what travels. The step's
  ``into``, the receiver the part ends engaged in, is one of them: the kernel lets the part meet it only where the
  step's ``interface`` states a fit region that explains the overlap, the intended engagement region, and over the
  engagement tolerance at the seat. An overlap with it at the installed pose that no region explains can't be told
  from a wall the part is pressed through, so the step is ``unknown``, never ``pass`` (PR #1778 review r1). A bench
  sub-build is assembled away from the product, so the existing parts, which stand where the product goes, are no
  obstacle of its steps. A main-build step meets them.
- **Travel.** From the installed pose back against ``direction``, as far as the diagonal of the box that holds the
  travelling part and every obstacle, its receiver among them, at the installed pose, plus 1 mm: at that distance
  the part's box is past every obstacle's, so a clear sweep is a clear path from outside.
- **Status.** ``pass`` when every travelling occurrence is certified clear over the whole travel. ``fail`` with
  ``insertion.blocked`` naming the obstacle and the distance from the installed pose. ``unknown`` with
  ``insertion.direction_missing`` for a step with no ``direction``, ``insertion.unassessed`` for one whose
  geometry can't be assessed (a declared ``path``, an occurrence the scene or the walk doesn't place, a part with no
  verified geometry or bounds, a travel past the kernel's 10,000 mm), ``insertion.clearance_unbounded`` when the
  kernel couldn't certify a stretch, ``insertion.not_run`` when the kernel wasn't asked or gave no usable reply,
  ``insertion.timeout`` when the host stopped the request at its hook deadline,
  and ``insertion.reply_inconsistent`` for a reply that contradicts the request. Never ``pass`` on what isn't swept.

Not judged: a declared multi-leg ``path``, which is ``unknown``, and a press fit that states its mating surfaces
and no region, whose overlap with the receiver no interval between samples bounds: such a step is ``unknown``."""

from __future__ import annotations

import math
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import replace
from typing import Final

from benchhand_core.checks.reach import INSERTION_BLOCKED as BLOCKED
from benchhand_core.checks.reach import INSERTION_CHECK as CHECK
from benchhand_core.checks.reach import INSERTION_INCONSISTENT as INCONSISTENT
from benchhand_core.checks.reach import INSERTION_NOT_RUN as NOT_RUN
from benchhand_core.checks.reach import INSERTION_UNASSESSED as UNASSESSED
from benchhand_core.checks.reach import INSERTION_UNBOUNDED as UNBOUNDED
from benchhand_core.checks.reach import (
    MAX_REACH_MM,
    Access,
    Doubt,
    Reach,
    StepReach,
)
from benchhand_core.kernel.scene import Instance

__all__ = [
    "BLOCKED",
    "CHECK",
    "DIRECTION_MISSING",
    "NOT_RUN",
    "INCONSISTENT",
    "UNASSESSED",
    "UNBOUNDED",
    "with_travel",
]

DIRECTION_MISSING: Final = "insertion.direction_missing"
CLEARANCE_MM: Final = 1.0
"""How far past the diagonal of the swept box the part travels."""

Bounds = Mapping[str, Sequence[float]]


def _world_box(instance: Instance, bounds: Bounds) -> tuple[list[float], list[float]]:
    """The axis-aligned world box of ``bounds``, a part's box in its model frame, placed by ``instance``."""
    matrix = list(instance.placement)
    low, high = list(bounds["min"]), list(bounds["max"])
    corners = [(x, y, z) for x in (low[0], high[0]) for y in (low[1], high[1]) for z in (low[2], high[2])]
    placed = [
        [
            sum(matrix[4 * row + column] * corner[column] for column in range(3)) + matrix[4 * row + 3]
            for row in range(3)
        ]
        for corner in corners
    ]
    return [min(each[axis] for each in placed) for axis in range(3)], [
        max(each[axis] for each in placed) for axis in range(3)
    ]


def _bounded(value: Bounds | None) -> bool:
    if value is None:
        return False
    low, high = value.get("min"), value.get("max")
    if low is None or high is None or len(low) != 3 or len(high) != 3:
        return False
    return all(math.isfinite(each) for each in (*low, *high)) and all(
        a <= b for a, b in zip(low, high, strict=True)
    )


def _travel(reach: Reach, placed: Mapping[str, Instance], bounds: Mapping[str, Bounds]) -> float | str:
    """How far ``reach``'s part travels back out, or why that isn't known."""
    paths = sorted({reach.base, *(set(reach.in_place) - set(reach.unit))})
    lows: list[list[float]] = []
    highs: list[list[float]] = []
    for path in paths:
        instance = placed.get(path)
        if instance is None:
            return f"the scene places no occurrence {path}"
        box = bounds.get(instance.pn)
        if not _bounded(box):
            return f"{instance.pn} has no bounds in its build record, so how far {reach.tool} must travel is unknown"
        low, high = _world_box(instance, box)  # type: ignore[arg-type]
        lows.append(low)
        highs.append(high)
    low = [min(each[axis] for each in lows) for axis in range(3)]
    high = [max(each[axis] for each in highs) for axis in range(3)]
    travel = math.dist(low, high) + CLEARANCE_MM
    if not math.isfinite(travel) or travel > MAX_REACH_MM:
        return f"its travel of {travel:g} mm is past the {MAX_REACH_MM:g} mm the kernel sweeps"
    return travel


def _access(access: Access, placed: Mapping[str, Instance], bounds: Mapping[str, Bounds]) -> Access:
    if isinstance(access, Doubt):
        return access
    travel = _travel(access, placed, bounds)
    if isinstance(travel, str):
        return Doubt(access.tool, UNASSESSED, travel)
    return replace(access, reach_mm=travel)


def with_travel(
    steps: Iterable[StepReach], instances: Sequence[Instance], bounds: Mapping[str, Bounds]
) -> list[StepReach]:
    """``steps`` with each reach's travel set from the scene's ``instances`` and each part's model-frame ``bounds``
    (its build record's ``bounds_mm``), by part number; a reach whose travel isn't known is ``insertion.unassessed``."""
    placed = {each.path: each for each in instances}
    return [
        StepReach(step.step, tuple(_access(each, placed, bounds) for each in step.accesses)) for step in steps
    ]
