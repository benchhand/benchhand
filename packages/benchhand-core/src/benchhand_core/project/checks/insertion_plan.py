# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The insertion paths of a project's steps: what a build asks the kernel's ``tool_reach`` for
``assembly.insertion_access`` (bead bhn-i1lhf; :mod:`benchhand_core.checks.insertion`).

The plan reads the steps as ``assembly_order`` does (:func:`~benchhand_core.project.checks.order.sequenced`), so a
step is swept in the state its order is judged in, once per installed instance of a sub-build's unit. Each step whose
kind installs a part (:data:`~benchhand_core.record.rules.steps.model.INSTALLING`) gives one
:class:`~benchhand_core.checks.reach.Reach` for each occurrence that travels: its ``part``, or every occurrence of
the unit a unit install carries. Each reach has:

- ``base`` the travelling occurrence, whose geometry is the envelope, and ``unit`` everything that travels with it,
  with ``travels`` set, so none of them is an obstacle;
- ``in_place`` the occurrences in place at the step's state, less what travels and the step's ``into``: in the main
  build every one, the existing parts among them; in a bench sub-build only the sub-build's own, as it is assembled
  away from the existing parts;
- ``receiving`` the step's ``into``, the frame of ``direction``, else the travelling occurrence, and ``approach``
  the step's ``direction``. Its ``reach_mm`` is set by the build (:func:`~benchhand_core.checks.insertion.
  with_travel`), which knows each part's bounds.

A step the kernel can't be asked about is a :class:`~benchhand_core.checks.reach.Doubt`: ``insertion.direction_missing``
for one with no ``direction``, and ``insertion.unassessed`` for a declared ``path``, which the straight sweep doesn't
follow, a reference that names no one occurrence, a receiver not in place, or an occurrence the scene doesn't hold."""

from __future__ import annotations

from dataclasses import dataclass

from benchhand_core.checks.insertion import DIRECTION_MISSING, UNASSESSED
from benchhand_core.checks.reach import Access, Doubt, Reach, StepReach
from benchhand_core.project.checks.loaded import LoadedProject
from benchhand_core.project.checks.order import Sequenced, Stopped, sequenced
from benchhand_core.record.rules.steps.model import INSTALLING, AssemblyOperation, StepState

__all__ = ["insertion_plan"]

_PENDING_MM = 1.0
"""The travel of a reach before the build sets it from the parts' bounds."""


@dataclass(frozen=True)
class _Travel:
    """The instance paths of what travels, of the obstacles and of the receiving occurrence."""

    members: tuple[str, ...]
    in_place: tuple[str, ...]
    receiving: str | None


def insertion_plan(project: LoadedProject) -> tuple[StepReach, ...] | str:
    """One :class:`~benchhand_core.checks.reach.StepReach` for each step of ``project`` that installs a part, in the
    order of the sequence, keyed by its id; or why no step's state is known."""
    found = sequenced(project)
    if isinstance(found, Stopped):
        return found.reason
    inserting = {op.id: op for op in found.operations.items if op.kind in INSTALLING}
    states = {step.operation.id: step for step in found.state.steps}
    plan: list[StepReach] = []
    for place in found.read.places:
        op = inserting.get(str(place.ident))
        if op is None:
            continue
        accesses: list[Access] = []
        for copy in found.walked.copies.get(op.id, (op.id,)):
            accesses.extend(_copy(found, copy, states.get(copy), op))
        plan.append(StepReach(place.subject, tuple(accesses)))
    return tuple(plan)


def _copy(found: Sequenced, copy: str, step: StepState | None, op: AssemblyOperation) -> list[Access]:
    """The reaches of one copy of the step ``op``, in the state ``step``."""
    label = op.part
    if op.direction is None or not any(op.direction):
        return [
            Doubt(
                label, DIRECTION_MISSING, f"{op.id} gives no direction, so the path of {op.part} is unknown"
            )
        ]
    if op.path is not None:
        why = (
            f"{op.id} declares an insertion path, which the straight sweep along its direction doesn't follow"
        )
        return [Doubt(label, UNASSESSED, why)]
    state = found.state
    why = (
        found.walked.doubts.get(copy)
        or state.unresolved.get(copy)
        or (f"{copy} names no one occurrence to insert" if copy in state.unplaced else None)
    )
    if why is None and step is None:
        why = f"the walk holds no state for {copy}"
    if why is not None or step is None:
        return [Doubt(label, UNASSESSED, why or "")]
    travel = _travelling(found, step)
    if isinstance(travel, str):
        return [Doubt(label, UNASSESSED, travel)]
    direction = (float(op.direction[0]), float(op.direction[1]), float(op.direction[2]))
    pns = {each.path: each.pn for each in found.scene.built.instances}
    unknown = next((member for member in travel.members if member not in pns), None)
    if unknown is not None:
        return [Doubt(label, UNASSESSED, f"the scene places no occurrence {unknown}")]
    return [
        Reach(
            member,
            member,
            travel.members,
            travel.in_place,
            travel.receiving or member,
            direction,
            _PENDING_MM,
            pns[member],
            travels=True,
        )
        for member in travel.members
    ]


def _travelling(found: Sequenced, step: StepState) -> _Travel | str:
    """What travels, what it must pass and its receiver, each an instance path, or why they aren't known."""
    op = step.operation
    paths = {each: path for path, each in found.scene.tree.ids.items()}
    if op.installs_unit:
        build = found.state.builds.get(step.part)
        if build is None or build.base is None:
            return f"{op.id} installs a unit whose base is no one occurrence"
        members = set(build.present.own) | {build.base}
    else:
        members = {step.part}
    if step.into is not None and step.into not in step.present:
        return f"its receiving part {step.into} isn't in place at {op.id}'s state"
    around = step.present.own if step.build is not None else frozenset(step.present)
    obstacles = set(around) - members - ({step.into} if step.into else set())
    absent = sorted(
        each for each in {*members, *obstacles, *([step.into] if step.into else [])} if each not in paths
    )
    if absent:
        return f"the scene holds no occurrence {absent[0]}"
    return _Travel(
        tuple(sorted(paths[each] for each in members)),
        tuple(sorted(paths[each] for each in obstacles)),
        paths[step.into] if step.into else None,
    )
