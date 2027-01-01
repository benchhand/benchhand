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
- ``in_place`` the occurrences in place at the step's state, less what travels: in the main build every one, the
  existing parts among them; in a bench sub-build only the sub-build's own, as it is assembled away from the existing
  parts. The step's ``into``, the receiver, is one of them: the part must not cross its wall (PR #1778 review r1, P1);
- ``fits`` the step's ``interface``, when it is a fit or contact that states a region and pairs the travelling
  occurrence with the receiver: the intended engagement region, where the part's overlap with the receiver is the
  fit. An overlap the kernel finds outside it is a collision, and one at the installed pose with no region is
  ``unknown``, never a pass;
- ``receiving`` the step's ``into``, the frame of ``direction``, else the travelling occurrence, and ``approach``
  the step's ``direction``. Its ``reach_mm`` is set by the build (:func:`~benchhand_core.checks.insertion.
  with_travel`), which knows each part's bounds.

A step the kernel can't be asked about is a :class:`~benchhand_core.checks.reach.Doubt`: ``insertion.direction_missing``
for one with no ``direction``, and ``insertion.unassessed`` for a declared ``path``, which the straight sweep doesn't
follow, a reference that names no one occurrence, a receiver not in place, an occurrence the scene doesn't hold, or
reaches past the one request's bounds. The plan counts its reaches against :data:`MAX_REACHES` before it makes them,
so the steps before the bound keep theirs and only those past it are declined (PR #1778 review r1, P2)."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from typing import Final

from benchhand_contracts.models.project.interfaces_schema import ProjectInterface
from benchhand_contracts.models.provider.protocol_schema import KernelReach, KernelToolReachInput
from pydantic import BaseModel

from benchhand_core.checks.insertion import DIRECTION_MISSING, UNASSESSED
from benchhand_core.checks.reach import Access, Doubt, Reach, StepReach
from benchhand_core.checks.sweep import fit_regions
from benchhand_core.project.checks.loaded import LoadedProject
from benchhand_core.project.checks.order import Sequenced, Stopped, sequenced
from benchhand_core.record.rules.steps.model import INSTALLING, AssemblyOperation, StepState

__all__ = ["insertion_plan"]


def _most(model: type[BaseModel], name: str) -> int:
    """The most items the generated contract lets ``model``'s list field ``name`` hold."""
    return next(
        int(each.max_length)
        for each in model.model_fields[name].metadata
        if getattr(each, "max_length", None) is not None
    )


MAX_REACHES: Final = _most(KernelToolReachInput, "reaches")
"""The most reaches one ``tool_reach`` request holds, as the contract bounds them."""
MAX_OCCURRENCES: Final = min(_most(KernelReach, "unit"), _most(KernelReach, "in_place"))
"""The most occurrences one reach's ``unit`` or ``in_place`` names, as the contract bounds them."""
MAX_FITS: Final = _most(KernelReach, "fits")
"""The most fits one reach carries, as the contract bounds them."""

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
    interfaces = project.interfaces.model.root if project.interfaces.model is not None else {}
    states = {step.operation.id: step for step in found.state.steps}
    plan: list[StepReach] = []
    left = MAX_REACHES
    for place in found.read.places:
        op = inserting.get(str(place.ident))
        if op is None:
            continue
        accesses: list[Access] = []
        for copy in found.walked.copies.get(op.id, (op.id,)):
            made = _copy(found, copy, states.get(copy), (op, interfaces), left)
            left -= sum(isinstance(each, Reach) for each in made)
            accesses.extend(made)
        plan.append(StepReach(place.subject, tuple(accesses)))
    return tuple(plan)


def _copy(
    found: Sequenced,
    copy: str,
    step: StepState | None,
    declared: tuple[AssemblyOperation, Mapping[str, ProjectInterface]],
    left: int,
) -> list[Access]:
    """The reaches of one copy of the step ``op`` of ``declared``, in the state ``step``, with the project's
    interfaces by id, while the request has room for ``left`` more reaches."""
    op, interfaces = declared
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
    too_many = _past_bounds(travel, left)
    if too_many is not None:
        return [Doubt(label, UNASSESSED, too_many)]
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
            fits=_fits(found, (op, interfaces), member, travel.receiving),
        )
        for member in travel.members
    ]


def _past_bounds(travel: _Travel, left: int) -> str | None:
    """Why the reaches of ``travel`` don't fit the one request a build sends, checked before any is made: more
    travelling occurrences than the reaches the request has room ``left`` for, or more occurrences in a reach's
    ``unit`` or ``in_place`` than it holds (PR #1778 review r1, P2). The steps before keep their reaches."""
    if len(travel.members) > left:
        return (
            f"its {len(travel.members)} travelling occurrence(s) are past the {MAX_REACHES} reaches one request "
            "sweeps, with the steps before it"
        )
    most = max(len(travel.members), len(travel.in_place))
    if most > MAX_OCCURRENCES:
        return f"its {most} occurrences are past the {MAX_OCCURRENCES} one reach of the kernel names"
    return None


def _fits(
    found: Sequenced,
    declared: tuple[AssemblyOperation, Mapping[str, ProjectInterface]],
    member: str,
    receiving: str | None,
) -> tuple[dict[str, object], ...]:
    """The fit regions of the step's interface that pair ``member`` with the receiver, or none."""
    op, interfaces = declared
    interface = interfaces.get(op.interface) if op.interface is not None else None
    if interface is None or receiving is None or receiving == member:
        return ()
    rows = fit_regions(op.interface or "", interface, found.scene.built.instances, member, receiving)
    return tuple(rows[:MAX_FITS])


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
    obstacles = set(around) - members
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
