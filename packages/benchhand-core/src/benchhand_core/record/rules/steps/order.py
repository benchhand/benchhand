# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""Assembly steps: the order check, `check_order` and the presence and closure rules it applies (see `record.rules.assembly_steps`)."""

from __future__ import annotations

from collections.abc import Mapping

from benchhand_core.record.rules.assembly import Inventory
from benchhand_core.record.rules.steps.build_rules import (
    REFUSED_BUILDS,
    UNDECIDED_BENCH,
    UNDECIDED_PLACE_ROLE,
    UNDECIDED_UNIT_JOINT_END,
    UNKNOWN_CURE,
    UNKNOWN_HOLD,
    UNKNOWN_INTERFACE_END,
    UNPLACED_RETAINER,
    UNREAD_INTERFACE_ENDS,
    _bench_problems,
    _Context,
    _context,
    _not_installed,
    _part_kind,
    _shared,
    _unit_installed_twice,
    _unit_problems,
)
from benchhand_core.record.rules.steps.model import (
    JOINING,
    ORDER_COVERAGE,
    ORDER_METHOD,
    PRODUCT_ORDER,
    AssemblyOperation,
    AssemblyState,
    Build,
    Installers,
    JsonDict,
    Operations,
    OrderReport,
    Problem,
    StepState,
    _finding,
    _slug,
)
from benchhand_core.record.rules.steps.normalize import _inventory_within_budget, positive_time
from benchhand_core.record.rules.steps.sequence import BuildFacts, sequence
from benchhand_core.record.rules.steps.step_rules import (
    CureOrder,
    _cure_order,
    _existing_problems,
    _hold_problems,
    _interface_end,
    _names_existing,
    _place_interface_missing,
    _place_problems,
)
from benchhand_core.record.units import Unknown


def _predecessor_problems(op: AssemblyOperation, position: Mapping[str, int]) -> list[Problem]:
    problems = []
    for predecessor in op.predecessors:
        if predecessor not in position:
            problems.append(
                Problem(
                    "assembly.predecessor_unknown",
                    f"predecessor {predecessor} is not an operation",
                    "the declared order cannot be followed",
                    f"name an existing operation, or remove {predecessor}",
                    severity="major",
                )
            )
        elif position[predecessor] >= op.index:
            problems.append(
                Problem(
                    "assembly.order_impossible",
                    f"{op.id} comes before its predecessor {predecessor} in the sequence",
                    f"{op.id} cannot be carried out in the declared sequence",
                    f"move {op.id} after {predecessor}, or correct its predecessors",
                )
            )
    return problems


def predecessor_problems(operations: Operations) -> dict[str, list[Problem]]:
    """Each step id -> the problems of its predecessors: one that names no step, or one that comes after it. They
    need only the step ids and their order, so a caller that can make no build state still has them [C-09]."""
    position = {op.id: op.index for op in operations.items}
    return {op.id: _predecessor_problems(op, position) for op in operations.items}


def _reached(step: StepState, context: _Context) -> tuple[str | None, ...]:
    """The occurrences a step reaches: its part and its receiver, or for a unit install its receiver and the members
    the install moves (#334 `reached`). A unit's id is no occurrence, even when an occurrence has the same id."""
    op = step.operation
    if op.installs_unit:
        return (step.into, *context.moving(step))
    return (None if op.names_unit else step.part, step.into)


def _enclosed(step: StepState, context: _Context) -> list[str]:
    """What the step reaches that an earlier step of its build encloses, its receiver too: no later step reaches a
    part a step's `closes` lists (assembly.tsp `closes`), whichever kind encloses it, and a close's own `closes`
    take effect only after it. A unit's members count from the receiving build's closures (#334
    test_a_main_closure_before_the_unit_install)."""
    return [ref for ref in _reached(step, context) if ref is not None and ref in step.closed]


def _closed_problems(step: StepState, enclosed: list[str]) -> list[Problem]:
    op = step.operation
    problems = []
    for ref in enclosed:
        closer = step.closed[ref]
        alternatives = (
            (f"reorder: {op.id} before {closer}", "check that nothing else needs the open state after it"),
            (
                f"split the closing part so {ref} stays reachable",
                "adds a joint, fasteners and a tolerance stack",
            ),
        )
        problems.append(
            Problem(
                "assembly.closed_before_install",
                f"{op.id} ({op.kind}) reaches {ref}, which {closer} encloses earlier in the sequence",
                f"{ref} cannot be reached once {closer} has closed it: the {op.kind} is impossible",
                f"install {ref} before {closer}, or give {ref} an access path that {closer} does not close",
                alternatives=alternatives,
            )
        )
    return problems


def _later(installers: Installers, ref: str, step: StepState) -> list[str]:
    """The steps of `step`'s own build that install `ref` after it."""
    op = step.operation
    return [other.id for other in installers.get((step.build, ref), []) if other.index > op.index]


def _into_problems(step: StepState, enclosed: list[str], installers: Installers) -> list[Problem]:
    """The receiver isn't in place. An enclosed part or receiver fails `closed_before_install` instead; for a unit
    install only an enclosed receiver does, as an enclosed member says nothing of the receiver (#334)."""
    op = step.operation
    blocked = step.into in enclosed if op.installs_unit else bool(enclosed)
    if step.into is None or step.into in step.present or blocked:
        return []
    later = _later(installers, step.into, step)
    when = f" (installed later by {', '.join(later)})" if later else " (removed earlier)"
    return [
        Problem(
            "assembly.into_absent",
            f"{op.id} puts {op.part} into {op.into}, which is not in place yet{when}",
            "the receiving part is missing at this step: the declared order is impossible",
            f"install {op.into} before {op.id}",
        )
    ]


def _presence_problems(step: StepState, enclosed: list[str], context: _Context) -> list[Problem]:
    """The part installed twice or absent. A unit's id is installed twice when an earlier step installed it; a step
    of another kind that names one is `assembly.sub_build_part_kind`, and existing equipment that a joining, close or
    bench step installs is `existing.installed`, or an adjust or an inspect acts on `existing.equipment_operated`,
    which say what is wrong instead."""
    op = step.operation
    if op.installs_unit:
        return _unit_installed_twice(step, context)
    if op.names_unit or _names_existing(step, context):
        return []
    if op.installs and step.part in step.present and step.part in context.state.existing:
        return [
            Problem(
                "assembly.installed_twice",
                f"{op.id} installs {op.part}, which is existing equipment, in place from the start",
                "existing equipment counts as in place before the first step, so no step installs it",
                f"delete {op.id}, as existing equipment needs no step and an adjust, inspect or hold of it is refused too",
                severity="major",
            )
        ]  # bead bhn-gr4vm: the fix names the one operation the next save accepts
    if op.installs and step.part in step.present:
        return [
            Problem(
                "assembly.installed_twice",
                f"{op.id} installs {op.part}, which is already in place",
                "the sequence installs the same occurrence twice",
                f"delete {op.id}, or add a disassemble of {op.part} before it",
                severity="major",
            )
        ]
    if not op.installs and step.part not in step.present and not enclosed:
        return [
            Problem(
                "assembly.part_absent",
                f"{op.id} ({op.kind}) needs {op.part}, which is not in place",
                f"the {op.kind} cannot be done at this step",
                f"move {op.id} after {op.part} is installed",
            )
        ]
    return []


def _closes_problems(step: StepState, installers: Installers) -> list[Problem]:
    """Each part a step's `closes` encloses that is not in place, a joining step's as a close's; one installed later
    fails at that later step instead."""
    op = step.operation
    return [
        Problem(
            "assembly.part_absent",
            f"{op.id} encloses {ref}, which is not in place",
            f"{ref} is missing inside the closed assembly",
            f"install {ref} before {op.id}",
        )
        for ref in step.closes
        if ref not in step.present and ref != step.part and not _later(installers, ref, step)
    ]


def _problems(step: StepState, context: _Context, order: CureOrder) -> list[Problem]:
    """Every order rule on one step against its own build's state: a bench step's rules, else the pin's, then
    #334's unit rules; then a unit id's kind, a sub-build left uninstalled, existing equipment, a hold's and a place's
    own rules, and whether it shares an occurrence with another build."""
    if step.operation.kind == "bench":
        own = _bench_problems(step, context)
    else:
        own = [*_step_problems(step, context), *_unit_problems(step, context)]
    return [
        *own,
        *_part_kind(step, context),
        *_not_installed(step, context),
        *_existing_problems(step, context),
        *_hold_problems(step.operation, order),
        *_place_problems(step, context),
        *_shared(step, context),
    ]


def _step_problems(step: StepState, context: _Context) -> list[Problem]:
    """Every order rule on one step, in the prototype's order (assembly_operations.py:487-534)."""
    enclosed = _enclosed(step, context)
    return [
        *_predecessor_problems(step.operation, context.position),
        *_closed_problems(step, enclosed),
        *_into_problems(step, enclosed, context.installers),
        *_presence_problems(step, enclosed, context),
        *_closes_problems(step, context.installers),
    ]


def _unique_id(ident: str, taken: set[str]) -> str:
    """`ident`, or `ident_2`, `ident_3`... when the report already has it (`cure-left` and `cure_left` slug alike);
    the id is then taken."""
    unique, count = ident, 1
    while unique in taken:
        count += 1
        unique = f"{ident}_{count}"
    taken.add(unique)
    return unique


def _step_findings(
    op: AssemblyOperation, problems: list[Problem], obligation: str, taken: set[str]
) -> list[JsonDict]:
    """One finding per problem; an id the report already has takes a numeric suffix (`_unique_id`)."""
    subject = {"assembly_operation": op.id}
    return [
        _finding(
            _unique_id(f"{_slug(op.id)}_{problem.code.split('.')[-1]}", taken), problem, obligation, subject
        )
        for problem in problems
    ]


def _outcome(obligation: str, mine: list[JsonDict]) -> JsonDict:
    row: JsonDict = {
        "obligation": obligation,
        "outcome": "fail" if mine else "pass",
        "level": "process_planned",
        "method": ORDER_METHOD,
        "coverage": ORDER_COVERAGE,
    }
    if mine:
        row["findings"] = [f["id"] for f in mine]
    return row


def _unknown_row(obligation: str, uncertainty: str) -> JsonDict:
    return {**_outcome(obligation, []), "outcome": "unknown", "uncertainty": uncertainty}


def _place_doubt(step: StepState, context: _Context) -> str | None:
    """Why a place with no finding still can't pass: FR-019 needs the placed part's role and the caller gave none, or
    FR-016 can't tell whether the cited interface has the placed part at an end."""
    op, facts = step.operation, context.facts
    if op.retained_by is None and not op.installs_unit and (facts is None or step.part not in facts.roles):
        return UNDECIDED_PLACE_ROLE
    if isinstance(op.retained_by, tuple) and any(each in context.state.unplaced for each in op.retained_by):
        return UNPLACED_RETAINER
    end = _interface_end(step, context)
    if end == "unread":
        return UNREAD_INTERFACE_ENDS
    return UNKNOWN_INTERFACE_END if end == "unknown" else None


def _unit_joint_doubt(step: StepState, context: _Context) -> str | None:
    """Why a joining step that installs a unit with no finding still can't pass: FR-024 needs the record's joints and
    the caller gave none (`_unit_joint_end` judges nothing without them)."""
    op = step.operation
    judged = op.kind in JOINING and op.installs_unit and step.part in context.state.builds
    return UNDECIDED_UNIT_JOINT_END if judged and context.facts is None else None


def _doubt(step: StepState, context: _Context, order: CureOrder) -> str | None:
    """Why a step with no finding still can't pass: a bench step whose role and subassembly facts are missing, or a
    hold whose duration isn't a known positive time (FR-025; #334 `_hold_doubt`), or whose sourced cure time can't be
    compared with it (bhn-6eef), or a place the facts given can't decide (`_place_doubt`), or a unit-installing joining
    step with no facts (`_unit_joint_doubt`). The text names no record value."""
    if step.operation.kind == "hold":
        if not positive_time(step.operation.duration):
            return UNKNOWN_HOLD
        return UNKNOWN_CURE if isinstance(order, Unknown) else None
    if step.operation.kind == "place":
        return _place_doubt(step, context)
    if step.operation.kind != "bench":
        return _unit_joint_doubt(step, context)
    facts = context.facts
    return UNDECIDED_BENCH if facts is None or step.part not in facts.roles else None


def _step_row(step: StepState, context: _Context, taken: set[str]) -> tuple[JsonDict, list[JsonDict]]:
    """One step's order outcome and its findings. A step whose references name no single occurrence still has its
    predecessors judged (they need only the step ids and their order), its hold's own findings (the cure figures need
    no occurrence) and a place's cited interface missing from the read interfaces (no end is judged): they fail it,
    else it is unknown."""
    op = step.operation
    obligation = f"assembly.order@op:{op.id}"
    order = _cure_order(op)
    if op.id in context.state.unresolved and op.kind != "bench":
        problems = [
            *_predecessor_problems(op, context.position),
            *_hold_problems(op, order),
            *_place_interface_missing(step, context),
        ]
        mine = _step_findings(op, problems, obligation, taken)
        if mine:
            return _outcome(obligation, mine), mine
        return _unknown_row(obligation, f"{op.id}: {context.state.unresolved[op.id]}"), []
    mine = _step_findings(op, _problems(step, context, order), obligation, taken)
    doubt = None if mine else _doubt(step, context, order)
    return (_outcome(obligation, mine) if doubt is None else _unknown_row(obligation, doubt)), mine


def _refused_builds(operations: Operations, inventory: Inventory | None) -> OrderReport | None:
    """Every step and the product unknown when a refused inventory would carry a sub-build: it may resolve a
    reference to a guess, so no build state is made from it. A record without sub-builds keeps the pin's check."""
    if inventory is None or not inventory.refused:
        return None
    if not any(op.sub_build is not None for op in operations.items):
        return None
    rows = [_unknown_row(f"assembly.order@op:{op.id}", REFUSED_BUILDS) for op in operations.items]
    rows.append(_unknown_row(PRODUCT_ORDER, REFUSED_BUILDS))
    return OrderReport(tuple(rows), ())


def check_order(
    operations: Operations, inventory: Inventory | None = None, facts: BuildFacts | None = None
) -> OrderReport:
    """`assembly.order@op:<id>` for every step, and `assembly.order@product` with an inventory (or
    `intent.assembly_operations@product` unknown when the steps are unknown): pass when the declared sequence
    is possible, else fail with its findings (assembly_operations.py:460), each step judged in its own build.
    `facts` decides a bench step's role and subassembly rules; without it a bench step with no other finding is
    unknown. OperationsError `assembly.too_large` for an inventory past the size budget (FR-055), or for steps whose
    states pass `MAX_STEP_STATE`."""
    _inventory_within_budget(inventory)
    if operations.unknown is not None:
        row = {
            "obligation": "intent.assembly_operations@product",
            "outcome": "unknown",
            "level": "process_planned",
            "method": ORDER_METHOD,
            "coverage": "no operations are recorded",
            "uncertainty": operations.unknown,
        }
        return OrderReport((row,), ())
    refused = _refused_builds(operations, inventory)
    if refused is not None:
        return refused
    state = sequence(operations, inventory, facts.existing if facts is not None else frozenset())
    context = _context(operations, state, facts)
    outcomes: list[JsonDict] = []
    findings: list[JsonDict] = []
    taken: set[str] = set()
    for step in state.steps:
        row, mine = _step_row(step, context, taken)
        outcomes.append(row)
        findings.extend(mine)
    floating: dict[str, tuple[str, ...]] = {}
    if inventory is not None:
        never = _never_installed(state, inventory, taken)
        outcomes.append(_outcome(PRODUCT_ORDER, never))
        findings.extend(never)
        floating = _floating_members(state, inventory)
    unresolved = _unresolved_steps(operations, state, inventory)
    return OrderReport(tuple(outcomes), tuple(findings), unresolved, floating)


def _unresolved_steps(
    operations: Operations, state: AssemblyState, inventory: Inventory | None
) -> tuple[str, ...]:
    """The non-bench steps whose references a usable inventory can't resolve; a refused inventory's own finding
    blocks, and a bench step's unresolved base is `assembly.bench_misplaced`."""
    if inventory is None or inventory.refused:
        return ()
    return tuple(op.id for op in operations.items if op.id in state.unresolved and op.kind != "bench")


def _sub_floating(build: Build) -> frozenset[str]:
    """The occurrences a sub-build owns that none of its steps installs and that aren't its base. Its starting own
    occurrences hold no existing one, which never floats (FR-007)."""
    return build.starting.own - {build.base}


def _floating_members(state: AssemblyState, inventory: Inventory) -> dict[str, tuple[str, ...]]:
    """Each sub-build with a floating occurrence, in build order, to those occurrences in the inventory's record
    order; one the inventory doesn't list follows, by id, so no member is dropped."""
    rank = {ident: index for index, ident in enumerate(inventory.occurrences)}
    found: dict[str, tuple[str, ...]] = {}
    for key, build in state.builds.items():
        loose = _sub_floating(build)
        if key is not None and loose:
            found[key] = tuple(sorted(loose, key=lambda ident: (rank.get(ident, len(rank)), ident)))
    return found


def _floating(state: AssemblyState) -> list[tuple[str, str | None, str]]:
    """(occurrence, its build's base, where) for every occurrence a build owns that none of its steps installs and
    that isn't its base (#334 `_never_installed`): the main build's, then each sub-build's. An existing occurrence
    never floats (FR-007)."""
    rows = [(ident, state.ground, "the assembly") for ident in sorted(state.floating)]
    for key, build in state.builds.items():
        if key is not None:
            rows += [(ident, build.base, "its sub-build") for ident in sorted(_sub_floating(build))]
    return rows


def _never_installed(state: AssemblyState, inventory: Inventory, taken: set[str]) -> list[JsonDict]:
    """A finding per occurrence of the inventory that no step of its build installs and that is not its build's
    one base: it would pass as a second base, but nothing says where it comes from (assembly_operations.py:548;
    per build, #334). The base of a build is never `never_installed`."""
    found: list[JsonDict] = []
    for occurrence_id, ground, where in _floating(state):
        occurrence = inventory.occurrences[occurrence_id]
        known = inventory.occurrences.get(ground) if ground is not None else None
        base = known.ref if known is not None else "none"
        subject: JsonDict = {"PN": occurrence.pn}
        if occurrence.explicit:
            subject["occurrence"] = occurrence.ref
        ident = _unique_id(f"{_slug(occurrence_id)}_never_installed", taken)
        ref = occurrence.ref
        problem = Problem(
            "assembly.never_installed",
            f"no operation installs {ref}, and {where} has one base (the base is {base})",
            f"{ref} is in {where} but the sequence never puts it in place, so it floats "
            f"beside the base and {where} cannot be built as recorded",
            f"add the installing operation for {ref}, or remove the occurrence from {where}",
        )
        found.append(_finding(ident, problem, PRODUCT_ORDER, subject))
    return found
