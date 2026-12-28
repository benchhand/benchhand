# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The tool reaches of a project's steps: what a build asks the kernel's ``tool_reach`` (design-v8.8 §14 M6.7b; bead
bhn-bn3w.9.21).

The plan reads the steps as ``assembly_order`` does (:func:`~benchhand_core.project.checks.order.sequenced`: the same
walk, once per installed instance of a sub-build's unit, and the same state before each step), so a step is judged
in the state its order is. For each step with ``tool_access``, and each copy of it, a declared tool is one
:class:`~benchhand_core.checks.reach.Reach`:

- ``base`` is the operated occurrence: the step's ``part``, or for a step that installs a sub-build's unit the unit's
  base, the part its bench step names; ``unit`` is what moves with it, the part alone or every occurrence the unit
  holds;
- ``in_place`` is every occurrence in place at the step's state, and the operated part and its unit;
- ``receiving`` is the step's ``into``, the occurrence whose frame the approach is in, else the operated part, as
  ``access_plan`` takes the frame; an ``into`` that isn't in place at the step's state, though the scene holds it,
  leaves the access ``reach.unplaced``: the approach would be in the frame of a part the envelope never meets;
- ``reach_mm`` is the greatest figure of the tool's known reach, in mm: a range backs the envelope out as far as its
  upper end, which only asks the kernel for more clearance;
- the envelope is the built geometry of the tool's ``envelope_part``.

A tool access the kernel can't be asked is a :class:`~benchhand_core.checks.reach.Doubt` with its code: a tool known
by name only, one with no approach or reach, or an envelope that is a sourced file, which no build stages
(``reach.envelope_missing``), and a step whose part or unit names no one occurrence, an occurrence the walk doesn't hold,
or whose receiving part isn't in place yet (``reach.unplaced``)."""

from __future__ import annotations

import math
from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any

from benchhand_contracts.quantity import unit_entry

from benchhand_core.checks.reach import (
    ENVELOPE_MISSING,
    MAX_REACH_MM,
    UNPLACED,
    Access,
    Doubt,
    Reach,
    StepReach,
)
from benchhand_core.project.checks.loaded import LoadedProject
from benchhand_core.project.checks.order import Sequenced, Stopped, sequenced
from benchhand_core.record.rules.steps.model import AssemblyOperation, StepState, Tool

__all__ = ["reach_plan"]


@dataclass(frozen=True)
class _Where:
    """The instance paths of a step's operated occurrence, its unit, everything in place and its receiving one."""

    base: str
    unit: tuple[str, ...]
    in_place: tuple[str, ...]
    receiving: str


def reach_plan(project: LoadedProject) -> tuple[StepReach, ...] | str:
    """One :class:`~benchhand_core.checks.reach.StepReach` for each step of ``project`` with ``tool_access``, in the
    order of the sequence, keyed by its id; or why no step's state is known, which leaves each of them
    ``reach.not_run`` in the build."""
    found = sequenced(project)
    if isinstance(found, Stopped):
        return found.reason
    declared = {op.id: op for op in found.operations.items if any(tool.declared for tool in op.tools)}
    states = {step.operation.id: step for step in found.state.steps}
    plan: list[StepReach] = []
    for place in found.read.places:
        op = declared.get(str(place.ident))
        if op is None:
            continue
        accesses: list[Access] = []
        for copy in found.walked.copies.get(op.id, (op.id,)):
            accesses.extend(_copy(found, copy, states.get(copy), op))
        plan.append(StepReach(place.subject, tuple(accesses)))
    return tuple(plan)


def _copy(found: Sequenced, copy: str, step: StepState | None, op: AssemblyOperation) -> list[Access]:
    """The accesses of one copy of the step ``op``, in the state ``step``."""
    tools = [tool for tool in op.tools if tool.declared]
    state = found.state
    why = (
        found.walked.doubts.get(copy)
        or state.unresolved.get(copy)
        or (f"{copy} names no one occurrence to operate on" if copy in state.unplaced else None)
    )
    if step is None:
        why = why or f"the walk holds no state for {copy}"
    if why is not None or step is None:
        return [Doubt(tool.name, UNPLACED, why or "") for tool in tools]
    placed = _occurrences(found, step)
    if isinstance(placed, str):
        return [Doubt(tool.name, UNPLACED, placed) for tool in tools]
    return [_access(tool, placed) for tool in tools]


def _occurrences(found: Sequenced, step: StepState) -> _Where | str:
    """The base, the unit, what is in place and the receiving occurrence of ``step``, each an instance path, or why
    the step's occurrences aren't known."""
    op = step.operation
    paths = {each: path for path, each in found.scene.tree.ids.items()}
    if op.installs_unit:
        build = found.state.builds.get(step.part)
        if build is None or build.base is None:
            return f"{op.id} installs a unit whose base is no one occurrence"
        base, members = build.base, set(build.present.own) | {build.base}
    else:
        base, members = step.part, {step.part}
    receiving = step.into or base
    named = {base, receiving, *members, *step.present}
    absent = sorted(each for each in named if each not in paths)
    if absent:
        return f"the scene holds no occurrence {absent[0]}"
    if step.into is not None and step.into not in step.present:
        return f"its receiving part {paths[step.into]} isn't in place at {op.id}'s state"
    in_place = {*step.present, *members}
    return _Where(
        paths[base],
        tuple(sorted(paths[each] for each in members)),
        tuple(sorted(paths[each] for each in in_place)),
        paths[receiving],
    )


def _access(tool: Tool, placed: _Where) -> Access:
    """``tool`` as a reach in the occurrences ``placed``, or why the kernel can't be asked."""
    envelope, approach = tool.envelope_part, tool.approach
    if envelope is None:
        if tool.envelope_artifact is not None:
            why = "its envelope is a sourced file, which no build stages: name a project part as its envelope_part"
        else:
            why = "it is known by name only: it has no envelope_part, so its envelope is unknown"
        return Doubt(tool.name, ENVELOPE_MISSING, why)
    if approach is None or not any(approach):
        return Doubt(
            tool.name, ENVELOPE_MISSING, "it has no approach direction, so its envelope can't be placed"
        )
    reach_mm = _reach_mm(tool)
    if isinstance(reach_mm, str):
        return Doubt(tool.name, ENVELOPE_MISSING, reach_mm)
    direction = (approach[0], approach[1], approach[2])
    return Reach(
        tool.name, placed.base, placed.unit, placed.in_place, placed.receiving, direction, reach_mm, envelope
    )


def _reach_mm(tool: Tool) -> float | str:
    """The greatest figure of the tool's known reach in mm, or why there is none."""
    fact: Mapping[str, Any] | None = tool.reach
    value = fact.get("value") if fact is not None and fact.get("status") == "known" else None
    entry = unit_entry(str(value.get("units"))) if isinstance(value, Mapping) else None
    metre = unit_entry("mm")
    if not isinstance(value, Mapping) or entry is None or metre is None or entry.dimension != metre.dimension:
        return "its reach isn't a known length, so how far its envelope backs out is unknown"
    figures = [value[key] for key in ("value", "lower", "upper") if isinstance(value.get(key), int | float)]
    if not figures or not all(math.isfinite(each) for each in figures):
        return "its reach isn't a known length, so how far its envelope backs out is unknown"
    millimetres = max(figures) * entry.factor / metre.factor
    if not 0 < millimetres <= MAX_REACH_MM:
        return f"its reach of {millimetres:g} mm is outside 0 to {MAX_REACH_MM:g} mm, which the kernel takes"
    return millimetres
