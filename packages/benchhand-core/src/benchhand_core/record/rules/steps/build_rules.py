# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""Assembly steps: the sub-build, unit installation and bench rules of the order check (see `record.rules.assembly_steps`)."""

from __future__ import annotations

from collections import Counter
from collections.abc import Mapping
from dataclasses import dataclass, field

from benchhand_contracts.models.record.assembly_schema import Role

from benchhand_core.record.rules.steps.model import (
    JOINING,
    UNIT_INSTALLING,
    AssemblyOperation,
    AssemblyState,
    Build,
    Installers,
    Operations,
    Problem,
    StepState,
)
from benchhand_core.record.rules.steps.sequence import BuildFacts, _claimed

# --------------------------------------------------------------------------- build rules (FR-021, FR-023)

# Each rule's text names no record value: the step is the finding's subject and its pointer.
BENCH_MISPLACED = "assembly.bench_misplaced"


BENCH_SUBASSEMBLY_UNKNOWN = "assembly.bench_subassembly_unknown"


SUB_BUILD_UNKNOWN = "assembly.sub_build_unknown"


SUB_BUILD_UNFINISHED = "assembly.sub_build_unfinished"


SUB_BUILD_SHARED = "assembly.sub_build_shared"


SUB_BUILD_NOT_INSTALLED = "assembly.sub_build_not_installed"


SUB_BUILD_NESTED = "assembly.sub_build_nested"


SUB_BUILD_PART_KIND = "assembly.sub_build_part_kind"


SUB_BUILD_JOINT_END = "assembly.sub_build_joint_end"
# The text of the one `SUB_BUILD_JOINT_END` problem whose joint has the right child but a parent inside the unit: the
# legacy migration keeps it, as the "no base child" advice it gives the other problems of the code would be wrong.
UNIT_JOINT_PARENT_INSIDE = "the joint the step verifies has a member of its own unit as its receiver end"


SUB_BUILD_BASE_ABSENT = "assembly.sub_build_base_absent"


SUB_BUILD_BASE_REMOVED = "assembly.sub_build_base_removed"


EXISTING_BASE = "existing.base"


EXISTING_MEMBER = "existing.sub_build_member"


EXISTING_INSTALLED = "existing.installed"


EXISTING_OPERATED = "existing.equipment_operated"


# The kinds whose part may not be existing equipment (FR-008, data-model.md `existing.installed`).
EXISTING_REFUSED = JOINING | {"close", "bench"}


# The kinds that act on their part in place, which existing equipment isn't the build's to do (FR-008,
# `existing.equipment_operated`): an adjust, an inspect and a hold (lead ruling 2026-12-04; bhn-b120 teaches `hold`).
EXISTING_OPERATED_KINDS = frozenset(("adjust", "inspect", "hold"))


STEP_REFERENCE = "assembly.step_reference"


PLACE_UNRETAINED = "assembly.place_unretained"


RETAINED_BY_UNKNOWN = "assembly.retained_by_unknown"


RETAINED_BY_NOT_JOINING = "assembly.retained_by_not_joining"


RETAINED_PART_ABSENT = "assembly.retained_part_absent"


PLACE_INTERFACE_END = "assembly.place_interface_end"


PLACE_INTERFACE_UNKNOWN = "assembly.place_interface_unknown"


UNKNOWN_INTERFACE_END = (
    "an end of the interface the place step cites is a description, not a part, so whether the placed part is at one "
    "of its ends is unknown"
)


UNDECIDED_PLACE_ROLE = (
    "the placed part's role isn't known, so whether the place step needs retained_by is undecided"
)


UNPLACED_RETAINER = "a step the place's retained_by names has a part that names no single occurrence, so what it holds isn't known"


UNREAD_INTERFACE_ENDS = (
    "the record's interfaces aren't known, so whether the interface the place step cites has the placed part at one "
    "of its ends is unknown"
)


UNDECIDED_UNIT_JOINT_END = (
    "the record's joints weren't given, so whether the joint the unit-installing step verifies has the unit's base as "
    "its part end is unknown"
)


UNKNOWN_HOLD = "the hold's duration is not a known positive time, so the hold may not keep the part in place"


UNKNOWN_CURE = (
    "the hold's datasheet cure time is not a known positive time that can be compared with the hold, "
    "so the hold may not last the cure"
)


UNDECIDED_BENCH = (
    "the record's subassemblies and resolved roles weren't given, so whether the bench step's base is a product "
    "occurrence of a record subassembly is unknown"
)


REFUSED_BUILDS = (
    "the assembly inventory is refused, so no build state is made and the step's order is unknown"
)


@dataclass(frozen=True)
class _Context:
    """What the order rules of one record read beside a step."""

    state: AssemblyState
    position: Mapping[str, int]
    installers: Installers
    first_claims: Mapping[tuple[str | None, str], int]  # (build, occurrence) -> the index of its first claim
    pending: Mapping[int, int]  # a unit-installing step's index -> its unit's own steps still to come
    facts: BuildFacts | None
    first_installs: Mapping[str, int] = field(
        default_factory=dict
    )  # a unit -> the index of its first install
    # An installed unit's base -> (the unit, the index of its first install, the occurrences that install moved):
    # one entry per unit, so a disassemble of a base is judged in one lookup.
    unit_bases: Mapping[str, tuple[str, int, frozenset[str]]] = field(default_factory=dict)
    # Each step id -> its step state, for a place's `retained_by` (FR-018).
    steps_by_id: Mapping[str, StepState] = field(default_factory=dict)
    # (build, occurrence) -> the indices of the steps that take it out of that build, in record order: a retainer
    # after one of them holds no placement made before it (FR-018).
    removals: Mapping[tuple[str | None, str], tuple[int, ...]] = field(default_factory=dict)

    def build(self, step: StepState) -> Build:
        return self.state.builds[step.build]

    def moving(self, step: StepState) -> tuple[str, ...]:
        """The members a unit install moves into its build: its unit's, at that unit's first install only."""
        op = step.operation
        unit = self.state.builds.get(step.part) if op.installs_unit else None
        if unit is None or self.first_installs.get(step.part) != op.index:
            return ()
        return tuple(sorted(unit.moved))


def _installers(state: AssemblyState) -> tuple[Installers, dict[str, int]]:
    """(build, occurrence) -> the steps that put it in place in that build, and each unit -> the index of its first
    install, in one ordered pass (#334 `_installers`). A unit's first install puts each member it moves in place in
    its receiving build, so each unit's members are visited once, however often it is installed."""
    installers: dict[tuple[str | None, str], list[AssemblyOperation]] = {}
    first_installs: dict[str, int] = {}
    for step in state.steps:
        op = step.operation
        if op.installs_unit and step.part not in first_installs:
            first_installs[step.part] = op.index
            unit = state.builds.get(step.part)
            for ref in unit.moved if unit is not None else ():
                installers.setdefault((step.build, ref), []).append(op)
        elif op.installs and not op.names_unit:
            installers.setdefault((step.build, step.part), []).append(op)
    return installers, first_installs


def _unit_bases(
    state: AssemblyState, first_installs: Mapping[str, int]
) -> dict[str, tuple[str, int, frozenset[str]]]:
    """Each installed unit's base -> (the unit, its first install's index, what that install moved): one pass over
    the units, never over the steps."""
    bases: dict[str, tuple[str, int, frozenset[str]]] = {}
    for unit, index in first_installs.items():
        build = state.builds.get(unit)
        if build is not None and build.base is not None:
            bases.setdefault(build.base, (unit, index, build.moved))
    return bases


def _context(operations: Operations, state: AssemblyState, facts: BuildFacts | None) -> _Context:
    installers, first_installs = _installers(state)
    first: dict[tuple[str | None, str], int] = {}
    removals: dict[tuple[str | None, str], list[int]] = {}
    for step in state.steps:
        op = step.operation
        for ref in _claimed(op, step.part, step.into, step.closes):
            first.setdefault((step.build, ref), op.index)
        if op.removes and not op.names_unit:
            removals.setdefault((step.build, step.part), []).append(op.index)
    position = {op.id: op.index for op in operations.items}
    return _Context(
        state,
        position,
        installers,
        first,
        _pending(state),
        facts,
        first_installs,
        _unit_bases(state, first_installs),
        {step.operation.id: step for step in state.steps},
        {key: tuple(indices) for key, indices in removals.items()},
    )


def _pending(state: AssemblyState) -> dict[int, int]:
    """Each unit-installing step's index -> how many of its unit's own steps come after it, in one ordered pass:
    the unit's step count less those already passed."""
    passed: Counter[str | None] = Counter()
    pending: dict[int, int] = {}
    for step in state.steps:
        passed[step.build] += 1
        unit = state.builds.get(step.part) if step.operation.installs_unit else None
        if unit is not None:
            pending[step.operation.index] = len(unit.steps) - passed[step.part]
    return pending


def _bench_repeated(step: StepState, context: _Context) -> list[Problem]:
    if context.build(step).benches[0] is step.operation:
        return []
    return [
        Problem(
            BENCH_MISPLACED,
            "a second bench step for its sub-build: a sub-build has at most one",
            "the unit's base is named twice, so its bench setup is ambiguous",
            "keep one bench step for the sub-build and remove the others",
        )
    ]


def _bench_not_first(step: StepState, context: _Context) -> list[Problem]:
    if context.build(step).steps[0] is step.operation:
        return []
    return [
        Problem(
            BENCH_MISPLACED,
            "the bench step isn't the first step of its sub-build in record order",
            "steps of the unit come before its base is on the bench",
            "move the bench step before every other step of its sub-build",
        )
    ]


def _bench_base_unresolved(step: StepState, context: _Context) -> list[Problem]:
    if step.operation.id not in context.state.unresolved:
        return []
    return [
        Problem(
            BENCH_MISPLACED,
            "the bench step's base names no single occurrence of the assembly",
            "the unit has no base, so its bench setup can't be followed",
            "name as the base one occurrence of the record subassembly the unit builds",
        )
    ]


def _bench_base_installed(step: StepState, context: _Context) -> list[Problem]:
    if step.part not in context.build(step).installed:
        return []
    return [
        Problem(
            BENCH_MISPLACED,
            "a step of its sub-build installs the occurrence the bench step names as the base",
            "the unit's base is installed into its own unit, so the unit has no base",
            "name as the base an occurrence that no step of the sub-build installs",
        )
    ]


def _bench_not_product(step: StepState, context: _Context) -> list[Problem]:
    role = None if context.facts is None else context.facts.roles.get(step.part)
    if role is None or role is Role.product:
        return []
    return [
        Problem(
            BENCH_MISPLACED,
            "the bench step's base doesn't resolve to the product role",
            "a unit of the product is built on a base that isn't delivered",
            "name a product occurrence as the base, or correct the occurrence's role",
        )
    ]


def _bench_subassembly_unknown(step: StepState, context: _Context) -> list[Problem]:
    facts = context.facts
    if facts is None or step.operation.sub_build in facts.subassemblies:
        return []
    return [
        Problem(
            BENCH_SUBASSEMBLY_UNKNOWN,
            "the bench step's sub_build names no subassembly of the record",
            "the unit builds no subassembly, so its members and its place in the product tree are unknown",
            "set sub_build to the id of the subassembly the unit builds, or add that subassembly",
        )
    ]


def _bench_problems(step: StepState, context: _Context) -> list[Problem]:
    """FR-021: one bench per sub-build, first in it, its base one occurrence, not installed in it and a product
    occurrence, its sub_build a record subassembly."""
    return [
        *_bench_repeated(step, context),
        *_bench_not_first(step, context),
        *_bench_base_unresolved(step, context),
        *_bench_base_installed(step, context),
        *_bench_not_product(step, context),
        *_bench_subassembly_unknown(step, context),
    ]


def _unit_unknown(step: StepState, context: _Context) -> list[Problem]:
    """#334: a step installs a sub-build that no step belongs to."""
    if not step.operation.installs_unit or step.part in context.state.builds:
        return []
    return [
        Problem(
            SUB_BUILD_UNKNOWN,
            "the step installs a sub-build that no step belongs to",
            "nothing builds the unit this step puts in place",
            "give the unit's steps its sub_build key, or name an existing sub-build",
        )
    ]


def _unit_unfinished(step: StepState, context: _Context) -> list[Problem]:
    """#334: a step installs a sub-build before the unit's own last step."""
    pending = context.pending.get(step.operation.index, 0)
    if not pending:
        return []
    return [
        Problem(
            SUB_BUILD_UNFINISHED,
            f"the step installs its sub-build before {pending} of the unit's own steps",
            "the unit goes into the assembly unfinished: its later bench steps can't be done in place",
            "move the step after the last step of the sub-build it installs",
        )
    ]


def _build_name(key: str | None, own: bool) -> str:
    if key is None:
        return "the main build"
    return "its sub-build" if own else "another sub-build"


def _shared(step: StepState, context: _Context) -> list[Problem]:
    """#334: an occurrence two builds own fails at the first step of each later claimant that claims it."""
    op = step.operation
    problems = []
    for ref in _claimed(op, step.part, step.into, step.closes):
        owners = context.state.claims.get(ref, ())
        if len(owners) < 2 or owners[0] == step.build:
            continue
        if context.first_claims.get((step.build, ref)) != op.index:
            continue
        here, first = _build_name(step.build, own=True), _build_name(owners[0], own=False)
        problems.append(
            Problem(
                SUB_BUILD_SHARED,
                f"the step uses an occurrence in {here} that {first} also uses",
                f"one physical part can't be built into {len(owners)} builds",
                "keep the occurrence in one build, or add an occurrence for the other",
            )
        )
    return problems


# --------------------------------------------------------------------------- unit installation (FR-023, FR-024)


def _unit_installed_twice(step: StepState, context: _Context) -> list[Problem]:
    """#334: a unit that an earlier step already installed."""
    first = context.first_installs.get(step.part)
    if first is None or first >= step.operation.index:
        return []
    return [
        Problem(
            "assembly.installed_twice",
            "the step installs its unit, which an earlier step already installed",
            "the sequence installs the same unit twice",
            "remove the duplicate install step",
            severity="major",
        )
    ]


def _unit_nested(step: StepState, context: _Context) -> list[Problem]:
    """FR-023: a unit installed into a sub-build that is still open, one no earlier step has installed. A step of a
    sub-build after that sub-build's install is its install's `assembly.sub_build_unfinished`."""
    op = step.operation
    if not op.installs_unit or op.sub_build is None:
        return []
    installed = context.first_installs.get(op.sub_build)
    if installed is not None and installed < op.index:
        return []
    return [
        Problem(
            SUB_BUILD_NESTED,
            "the step installs a unit into a sub-build that is still open",
            "one unit goes into another on the bench, so neither build's order can be followed",
            "install the unit with a step of the build that receives the finished sub-build",
        )
    ]


def _unit_joint_end(step: StepState, context: _Context) -> list[Problem]:
    """FR-024: a joining step that installs a unit makes its joint at the unit's base, so the joint its
    `verify_joint` names has that base as its part end, the joint's child, as a step's part is the child of the
    joint it makes (the record's parent and child order). A step that names no joint of the record shows no end, so
    it fails too. Without the record's facts (a caller that isn't the validator) the end isn't judged, and the step is
    unknown (`_unit_joint_doubt`)."""
    op = step.operation
    facts = context.facts
    unit = context.state.builds.get(step.part)
    if op.kind not in JOINING or not op.installs_unit or facts is None or unit is None:
        return []
    if op.verify_joint is None or op.verify_joint not in facts.joints:
        return [
            Problem(
                SUB_BUILD_JOINT_END,
                "the step names no joint of the record, so its unit's base can't be shown to be the joint's part end",
                "the joint that holds the unit is unknown, so the unit may be joined through a member instead of its base",
                "set verify_joint to the record's joint whose child is the base occurrence of the unit the step installs",
            )
        ]
    if op.verify_joint in facts.dangling_joints:
        return [
            Problem(
                SUB_BUILD_JOINT_END,
                "the joint the step verifies has an end that names no placed part, so it joins nothing known",
                "the joint holds nothing known of the unit or its receiver, so the unit's base isn't shown to be joined",
                "name placed parts at both of the joint's ends, the unit's base as its child",
            )
        ]
    child = facts.joint_children.get(op.verify_joint)
    if child is not None and child != unit.base:
        return [
            Problem(
                SUB_BUILD_JOINT_END,
                "the joint the step verifies doesn't have its unit's base as its part end",
                "the unit is joined through one of its members instead of its base, so the joint doesn't hold the unit",
                "name as the joint's child the base occurrence of the unit the step installs",
            )
        ]
    return _unit_joint_parent(op.verify_joint, unit, facts)


def _unit_joint_parent(joint: str, unit: Build, facts: BuildFacts) -> list[Problem]:
    """FR-024: the joint's parent is the receiver end, so it must lie outside the unit: a parent that is another
    member of the unit joins the unit to itself and holds nothing to the receiver. A parent the record doesn't
    resolve to one occurrence is its joints check's error (`BuildFacts.dangling_joints` in a project)."""
    parent = facts.joint_parents.get(joint)
    if parent is None or parent not in unit.members | unit.moved:
        return []
    return [
        Problem(
            SUB_BUILD_JOINT_END,
            UNIT_JOINT_PARENT_INSIDE,
            "the unit is joined to one of its own members, so the joint holds nothing of the unit to its receiver",
            "name as the joint's parent an occurrence outside the unit, on the side that receives it",
        )
    ]


def _unit_base_absent(step: StepState, context: _Context) -> list[Problem]:
    """FR-024: the first install of a unit whose base occurrence isn't among the occurrences it moves, because an
    earlier step of the sub-build disassembled it or the unit has no base. A repeat install is
    `assembly.installed_twice`, and an existing base is `existing.base`'s, so neither is judged here."""
    op = step.operation
    unit = context.state.builds.get(step.part) if op.installs_unit else None
    if unit is None or context.first_installs.get(step.part) != op.index:
        return []
    if unit.base in context.state.existing or (unit.base is not None and unit.base in unit.moved):
        return []
    return [
        Problem(
            SUB_BUILD_BASE_ABSENT,
            "the step installs a unit whose base occurrence isn't in place in the sub-build",
            "the unit has nothing to be installed by, so its joint and placement don't hold",
            "install the unit before any step of the sub-build disassembles its base",
        )
    ]


def _unit_base_removed(step: StepState, context: _Context) -> list[Problem]:
    """FR-024: a disassemble of the base of a unit an earlier step installed, while another occurrence that install
    moved is still in place at this step."""
    if not step.operation.removes:
        return []
    found = context.unit_bases.get(step.part)
    if found is None or found[1] >= step.operation.index:
        return []
    if not any(member != step.part and member in step.present for member in found[2]):
        return []
    return [
        Problem(
            SUB_BUILD_BASE_REMOVED,
            "the step disassembles the base of an installed unit while other parts of that unit are still on it",
            "the unit's parts lose the occurrence they're built on",
            "disassemble the unit's other parts first, or don't disassemble its base",
        )
    ]


def _part_kind(step: StepState, _context: _Context) -> list[Problem]:
    """FR-024: a sub-build id as the part of a kind that installs no unit."""
    op = step.operation
    if not op.names_unit or op.kind in UNIT_INSTALLING:
        return []
    return [
        Problem(
            SUB_BUILD_PART_KIND,
            "the step's part is a sub-build id, which only a place or a joining step may install",
            "a unit is no single part, so the step can't act on it",
            "name an occurrence as the part, or install the unit with a place or a joining step",
        )
    ]


def _not_installed(step: StepState, context: _Context) -> list[Problem]:
    """#334: a sub-build that no step installs fails at its own last step."""
    if step.build is None:
        return []
    build = context.build(step)
    if build.unit_installed or build.steps[-1] is not step.operation:
        return []
    return [
        Problem(
            SUB_BUILD_NOT_INSTALLED,
            "no step installs the sub-build that this step ends",
            "the unit is built on the bench but never reaches the assembly",
            "after the sub-build's last step, add a place or joining step whose part is the sub-build id",
        )
    ]


def _unit_problems(step: StepState, context: _Context) -> list[Problem]:
    """#334's rules on a unit-installing step, then FR-023's nesting and FR-024's joint end."""
    return [
        *_unit_unknown(step, context),
        *_unit_unfinished(step, context),
        *_unit_nested(step, context),
        *_unit_joint_end(step, context),
        *_unit_base_absent(step, context),
        *_unit_base_removed(step, context),
    ]
