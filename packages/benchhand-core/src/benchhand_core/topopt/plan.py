# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The groups of a topology run: one for each feature and role, under ids the core chooses (design-v8.7 §6 Topology
optimisation; M3.21).

The mesh request and the density request must name the same group, so both come from one :class:`GroupPlan`. A group's id
is its place in the order the features first appear: each case's fixed features, then its forces' features, case by
case, and last the keep set. Two forces of one case on one feature are one load, their sum, since each force is spread
evenly over its feature's faces."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import Any

from benchhand_contracts.models.project.part_schema import LoadCase

__all__ = ["HELD", "KEEP", "LOADED", "GroupPlan", "plan_groups"]

HELD, LOADED, KEEP = "held", "loaded", "keep"


@dataclass(frozen=True)
class GroupPlan:
    """The groups to mark (``SolverGroupRequest`` as JSON), the cases in terms of their ids (``SolverDensityCase``)
    and the ids of the keep set."""

    groups: tuple[Mapping[str, Any], ...]
    cases: tuple[Mapping[str, Any], ...]
    keep: tuple[int, ...]


def plan_groups(cases: Sequence[LoadCase], keep: Sequence[str]) -> GroupPlan:
    """The plan for ``cases`` and the features ``keep`` leaves solid."""
    ids: dict[tuple[str, str], int] = {}

    def group(role: str, feature: str) -> int:
        return ids.setdefault((role, feature), len(ids) + 1)

    planned = []
    for case in cases:
        held = list(dict.fromkeys(group(HELD, feature) for feature in case.fixed))
        loads: dict[int, list[float]] = {}
        for force in case.forces:
            total = loads.setdefault(group(LOADED, force.feature), [0.0, 0.0, 0.0])
            total[:] = [a + b for a, b in zip(total, force.n, strict=True)]
        planned.append(
            {
                "id": case.id,
                "held": held,
                "loads": [{"group": identifier, "forceN": force} for identifier, force in loads.items()],
            }
        )
    kept = tuple(dict.fromkeys(group(KEEP, feature) for feature in keep))
    requests = tuple(
        {"id": identifier, "role": role, "feature": feature} for (role, feature), identifier in ids.items()
    )
    return GroupPlan(requests, tuple(planned), kept)
