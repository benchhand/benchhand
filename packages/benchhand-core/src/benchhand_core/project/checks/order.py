# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The ``assembly_order`` save check: the order, closure and access rules of ADR-0021's steps over the TOML
layout (design-v8.7 §2, Assembly operations; §14, M4.9, bead bhn-hdcaj.9).

The rules are ``record/rules/assembly_steps.py``'s: ``sequence`` and ``check_order``, and the in-place obstacles of
``access_plan``. This module gives them the project as they read a record:

- **The steps** are those of each ``assembly/<sub>.toml`` in name order, then of ``assembly.toml``
  (``project.assembly.in_sequence``), each read by the one step normalizer with ``ProjectOperation``'s rules, as
  ``assembly_operations`` reads them, once the record's admission check (``too_large``: FR-055's 2,000 steps and
  10,000 ``retained_by`` ids) passes, before any is read. A ``unit@placement`` part whose placement places that unit
  reads as the bare unit, the one instance the one-instance inventory holds; any other keeps its reference, which
  resolves to no occurrence.
- **The inventory** is one occurrence per expanded part instance, as ``kernel/scene.py`` expands the assembly,
  each named ``@`` and its id, and a part number names the one occurrence that places it. An occurrence belongs to
  the subassembly its ``parent`` names, so a ``bench`` unit owns that subassembly's occurrences.
- **The facts** are the scene's effective roles, the ``existing`` parts, each joint's child (by instance path,
  once both ends resolve; a joint whose parent or child names no instance is dangling, so a unit-joining step that
  verifies it fails), and the ends of
  each interface of ``interfaces.toml`` (an occurrence id or a part number). An end is read only once it is a
  string: one that isn't, a schema failure the save still records, names nothing, so the interface's ends are
  unresolved.

Each step gets one result, whose subject is its id, and the product one more, whose subject is ``PRODUCT``
(``check_order``'s ``assembly.order@op:<id>`` and ``assembly.order@product``). No step id is ``PRODUCT``, since an id
is lower case; a step whose id the schema refuses as ``PRODUCT`` takes its file and index as its subject instead. A
result passes when the declared sequence is possible, each step judged in its own build (``assembly_steps.py``
``check_order``); it fails with the rule's findings, and is ``unknown`` with ``order.undecided`` and the rule's
reason when a fact it needs is open. A place whose ``retained_by`` is an open fact is ``unknown`` too, with the
fact's reason: the field is complete (FR-017), but no step is known to hold the part. The product result's
``assembly.never_installed`` names the part number of each occurrence no step installs. A step with
``tool_access`` is ``unknown`` with ``access.reach_unknown``: a tool's reach is no fact the contract holds
(``assembly.tsp``), and no geometric access check runs on a save. Only such a step's obstacles are counted, from
the walk's shared snapshots.

Never a pass on what isn't judged. Every result is ``unknown``, with a named reason, when the sequence can't be
read as a whole (``order.steps_unread``: a step that breaks its kind's rules, or an ``operation`` that isn't an
array of tables), when the steps pass the admission check (``assembly.too_large``), when the assembly or a part
record it places doesn't load or the scene refuses it (``order.input_invalid``), when a subassembly placed more than
once makes one occurrence two instances, which the rules' one-instance inventory can't hold
(``order.instances_repeated``), and when the walk's states pass their fixed bound (``assembly.too_large``). A known
failure stays one [C-09]: once the steps are read, a step whose predecessor comes after it fails whatever else is
open, since that needs only the step ids and their order."""

from __future__ import annotations

from collections import Counter
from collections.abc import Callable, Iterable, Iterator, Mapping, Sequence
from dataclasses import dataclass, replace
from typing import Any

from benchhand_contracts import Finding
from benchhand_contracts.models.process.check_result_schema import CheckResult
from benchhand_contracts.models.project.assembly_schema import AssemblyFile
from benchhand_contracts.models.project.part_schema import PartFile, PartSupply
from benchhand_contracts.models.record.assembly_schema import Role

from benchhand_core.kernel.scene import Built, SceneRefusedError, build_scene
from benchhand_core.project.assembly import in_sequence
from benchhand_core.project.checks.loaded import LoadedProject
from benchhand_core.project.checks.operations import RULES, placed_unit
from benchhand_core.project.checks.status import FAIL, UNKNOWN, Issue, issue, result
from benchhand_core.project.load import Loaded
from benchhand_core.record.finding import pointer
from benchhand_core.record.rules.assembly import ASSEMBLY, TOO_LARGE, Inventory, Occurrence, too_large
from benchhand_core.record.rules.steps.model import (
    PRODUCT_ORDER,
    AssemblyOperation,
    Operations,
    OperationsError,
    Problem,
    StepState,
)
from benchhand_core.record.rules.steps.normalize import normalize_step
from benchhand_core.record.rules.steps.order import check_order, predecessor_problems
from benchhand_core.record.rules.steps.sequence import BuildFacts, InterfaceEnds, sequence

ASSEMBLY_ORDER = "assembly_order"
PRODUCT = "PRODUCT"
"""The subject of the product's result. A step id is lower case (``ProjectEntityId``), so it is never this."""
OPERATIONS = "operation"
_STEP = "assembly.order@op:"
_NO_STEPS = "intent.assembly_operations@product"
"""The product row ``check_order`` gives when the assembly holds no steps at all."""

JsonDict = dict[str, Any]


@dataclass(frozen=True)
class _Place:
    """Where a step stands: the subject of its result, its id (``None`` while it has none), its file and its index in
    that file's array."""

    subject: str
    ident: str | None
    path: str
    index: int


Why = Callable[[str, str, str | None], Issue]
"""An unknown issue for a result whose subject, file and pointer are given."""


@dataclass(frozen=True)
class _Read:
    """The sequence as read: where each step stands, and its steps normalized, or why they aren't."""

    places: tuple[_Place, ...]
    operations: Operations | None
    why: Why | None


@dataclass(frozen=True)
class _Placed:
    """The inventory and facts the rules read."""

    inventory: Inventory
    facts: BuildFacts


@dataclass(frozen=True)
class _Reach:
    """A step's tools declared in ``tool_access``, and how many occurrences are in place around it."""

    tools: tuple[str, ...]
    obstacles: int


def assembly_order_results(project: LoadedProject, also: Sequence[Issue] = ()) -> tuple[CheckResult, ...]:
    """One ``assembly_order`` result per step, then the product's; each carries ``also`` first."""
    judged = _judged(project)
    return tuple(
        result(ASSEMBLY_ORDER, [*also, *issues], subject=subject) for subject, issues in judged.items()
    )


def _judged(project: LoadedProject) -> dict[str, list[Issue]]:
    assembly = project.assembly
    if assembly.document is None:
        message = f"{assembly.path} isn't one readable document, so the order of its steps isn't judged"
        return {PRODUCT: [_input_invalid(message)(PRODUCT, assembly.path, None)]}
    read = _read(assembly)
    if read.operations is None:
        return _every(read, assembly.path, read.why or _steps_unread("the steps aren't read"))
    placed = _placed(project)
    if not isinstance(placed, _Placed):
        return _every(read, assembly.path, placed, read.operations)
    try:
        report = check_order(read.operations, placed.inventory, placed.facts)
        reach = _reach(read.operations, placed)
    except OperationsError as refused:
        return _every(read, assembly.path, _refused(refused), read.operations)
    return _results(read, (assembly.path, read.operations), (report.outcomes, report.findings), reach)


# --------------------------------------------------------------------------- the steps


def _read(assembly: Loaded[Any]) -> _Read:
    """Every step of the sequence, normalized once the admission check passes; the first reason the sequence can't be
    read as a whole."""
    documents = _documents(assembly)
    entries, problems = _entries(documents)
    places = tuple(place for place, _ in entries)
    refusal = too_large({"operations": [entry for _, entry in entries]})
    if refusal is not None:
        return _Read(places, None, _too_large(refusal))
    items: list[AssemblyOperation] = []
    for number, (place, entry) in enumerate(entries):
        problems.extend(_normalized(entry, number, place.subject, items))
    if problems:
        return _Read(places, None, _steps_unread(problems[0]))
    if not any(OPERATIONS in document for document in documents.values()):
        return _Read((), Operations("none", (), "the assembly holds no steps"), None)
    return _Read(places, Operations("operations", _units(items, assembly.document)), None)


def _units(items: list[AssemblyOperation], merged: Mapping[str, Any] | None) -> tuple[AssemblyOperation, ...]:
    """The steps, each ``unit@placement`` whose placement places that unit read as the bare unit: the order rules
    run only while every occurrence expands to one instance, so the unit is placed once and the placement names it.
    One whose placement places no such unit keeps its reference, which the rules resolve to no occurrence."""
    occurrences = _mapping((merged or {}).get("occurrence"))
    return tuple(
        replace(each, part=unit) if (unit := placed_unit(each.part, occurrences)) is not None else each
        for each in items
    )


def _entries(documents: Mapping[str, Mapping[str, Any]]) -> tuple[list[tuple[_Place, Any]], list[str]]:
    """Each step's place and raw table, in the order of the sequence; a file whose ``operation`` isn't an array."""
    entries: list[tuple[_Place, Any]] = []
    problems: list[str] = []
    for path, document in documents.items():
        tables = document.get(OPERATIONS, [])
        if not isinstance(tables, list):
            problems.append(f"{path} holds {OPERATIONS} as something other than an array of tables")
            continue
        entries.extend((_place(path, index, entry), entry) for index, entry in enumerate(tables))
    return entries, problems


def _place(path: str, index: int, entry: Any) -> _Place:
    """Where a step stands; its subject is its id, or its file and index while it has none or its id is the
    product's subject, which only an id the schema refuses can be."""
    raw = entry.get("id") if isinstance(entry, Mapping) else None
    ident = raw if isinstance(raw, str) and raw else None
    subject = ident if ident is not None and ident != PRODUCT else f"{path}/{OPERATIONS}/{index}"
    return _Place(subject, ident, path, index)


def _normalized(entry: Any, number: int, subject: str, items: list[AssemblyOperation]) -> list[str]:
    """The step ``entry``, the ``number``-th of the sequence, normalized onto ``items``; why it can't be, else
    nothing."""
    try:
        items.append(normalize_step(entry, number, subject, RULES, intervals=True))
    except OperationsError as broken:
        return [f"{subject} breaks its kind's rules ({broken}): see assembly_operations"]
    return []


def _documents(assembly: Loaded[Any]) -> Mapping[str, Mapping[str, Any]]:
    """Each assembly file's document, by its path, in the order of the sequence."""
    documents = assembly.documents or {assembly.path: assembly.document or {}}
    return {path: documents[path] for path in in_sequence(documents)}


# --------------------------------------------------------------------------- the inventory and the facts


def _placed(project: LoadedProject) -> _Placed | Why:
    """The inventory and facts of the expanded assembly, or why there are none."""
    model = project.assembly.model
    parts = {pn: part.model for pn, part in project.parts.items() if isinstance(part.model, PartFile)}
    if not isinstance(model, AssemblyFile):
        return _input_invalid("the assembly breaks its contract, so its occurrences aren't known")
    try:
        built = build_scene(ASSEMBLY_ORDER, model, parts)
    except SceneRefusedError as refused:
        return _input_invalid(f"the assembly can't be expanded ({refused}), so its occurrences aren't known")
    counts = Counter(_occurrence(each.path) for each in built.instances)
    twice = sorted(each for each, count in counts.items() if count > 1)
    if twice:
        message = (
            f"the occurrence {twice[0]} expands to {counts[twice[0]]} instances, since a subassembly is placed "
            "more than once, and the order rules hold one instance per occurrence"
        )
        return _instances_repeated(message)
    return _Placed(_inventory(model, built, project), _facts(model, built, parts, project))


def _occurrence(path: str) -> str:
    return path.rsplit("/", 1)[-1]


def _mapping(value: Any) -> Mapping[Any, Any]:
    return value if isinstance(value, Mapping) else {}


def _inventory(model: AssemblyFile, built: Built, project: LoadedProject) -> Inventory:
    """One explicit occurrence per part instance, in the order the assembly files hold them, each in the
    subassembly its ``parent`` names."""
    pns = {_occurrence(each.path): each.pn for each in built.instances}
    occurrences = model.occurrence or {}
    subs = model.subassembly or {}
    order = [*(key for key in occurrences if key in pns), *(key for key in pns if key not in occurrences)]
    belongs = {}
    for key in order:
        entry = occurrences.get(key)
        parent = None if entry is None else entry.parent
        if parent is not None and parent in subs:
            belongs[key] = parent
    return Inventory(
        {key: Occurrence(key, pns[key], explicit=True) for key in order},
        frozenset(project.parts),
        subassembly_of=belongs,
    )


def _facts(
    model: AssemblyFile, built: Built, parts: Mapping[str, PartFile], project: LoadedProject
) -> BuildFacts:
    """The roles, existing parts, joint children and interface ends, by occurrence id. A joint is credited only once
    both its ends name an instance: one whose parent or child names none is dangling."""
    instances = {_occurrence(each.path): each for each in built.instances}
    by_path = {each.path: key for key, each in instances.items()}
    existing = frozenset(
        key for key, each in instances.items() if parts[each.pn].supply is PartSupply.existing
    )
    joints = model.joint or {}
    joined = {
        ident: joint for ident, joint in joints.items() if {joint.parent, joint.child} <= by_path.keys()
    }
    children = {ident: by_path[joint.child] for ident, joint in joined.items()}
    parents = {ident: by_path[joint.parent] for ident, joint in joined.items()}
    return BuildFacts(
        frozenset(model.subassembly or {}),
        {key: Role(each.role.value) for key, each in instances.items()},
        existing,
        children,
        frozenset(joints),
        _interface_ends(project, instances.keys(), {each.pn for each in instances.values()}),
        {key: each.pn for key, each in instances.items()},
        dangling_joints=frozenset(joints.keys() - children.keys()),
        joint_parents=parents,
    )


def _interface_ends(
    project: LoadedProject, occurrences: Iterable[str], pns: set[str]
) -> Mapping[str, InterfaceEnds] | None:
    """Each interface id -> what its ends name: an occurrence id, or a part number some occurrence places. An end
    that names neither, or isn't a string, leaves the interface unresolved; whether each end resolves is decided
    before the ends that do are collected, so two ends that name one part are both resolved. ``None`` while
    interfaces.toml isn't one readable document, so no end is judged."""
    document = project.interfaces.document
    if document is None:
        return None
    known = frozenset(occurrences)
    ends: dict[str, InterfaceEnds] = {}
    for ident, interface in document.items():
        named = [_mapping(_mapping(interface).get(side)).get("occ") for side in ("a", "b")]
        at = [each for each in named if isinstance(each, str) and each in known]
        by_pn = [each for each in named if isinstance(each, str) and each not in known and each in pns]
        ends[str(ident)] = InterfaceEnds(frozenset(at), frozenset(by_pn), len(at) + len(by_pn) == len(named))
    return ends


def _reach(operations: Operations, placed: _Placed) -> dict[str, _Reach]:
    """Each step that declares a tool in ``tool_access`` -> its tools and the occurrences in place around it, the
    tool obstacles of ``access_plan``: those present before it, less its own part. The walk runs only when some step
    declares a tool, and its snapshots are shared; no other step's obstacles are made."""
    declared = {op.id: tuple(tool.name for tool in op.tools if tool.declared) for op in operations.items}
    wanted = {ident: tools for ident, tools in declared.items() if tools}
    if not wanted:
        return {}
    state = sequence(operations, placed.inventory, placed.facts.existing)
    return {
        step.operation.id: _Reach(wanted[step.operation.id], _obstacles(step))
        for step in state.steps
        if step.operation.id in wanted
    }


def _obstacles(step: StepState) -> int:
    return len(step.present) - (step.part in step.present)


# --------------------------------------------------------------------------- the results


def _results(
    read: _Read,
    sequence_read: tuple[str, Operations],
    report: tuple[Sequence[JsonDict], Sequence[JsonDict]],
    reach: Mapping[str, _Reach],
) -> dict[str, list[Issue]]:
    path, operations = sequence_read
    outcomes, findings = report
    rows = {row["obligation"]: row for row in outcomes}
    mine: dict[str, list[JsonDict]] = {}
    for each in findings:
        mine.setdefault(each["obligation"], []).append(each)
    steps = {op.id: op for op in operations.items}
    judged: dict[str, list[Issue]] = {}
    for place in read.places:
        obligation = _STEP + str(place.ident)
        where = (place.subject, place.path, pointer(OPERATIONS, place.index))
        issues = list(_row_issues(rows.get(obligation), mine.get(obligation, []), where))
        issues.extend(_open_retention(steps.get(str(place.ident)), where))
        issues.extend(_reach_issue(reach.get(str(place.ident)), where))
        judged[place.subject] = issues
    product = rows.get(PRODUCT_ORDER) or rows.get(_NO_STEPS)
    judged[PRODUCT] = list(_row_issues(product, mine.get(PRODUCT_ORDER, []), (PRODUCT, path, None)))
    return judged


def _row_issues(
    row: JsonDict | None, findings: list[JsonDict], where: tuple[str, str, str | None]
) -> Iterator[Issue]:
    """The issues of one outcome row: a ``fail`` per finding, an ``unknown`` for a row the facts can't decide or a
    row the rules didn't give, and none for a pass."""
    subject, path, at = where
    if row is None:
        yield _undecided(f"the order rules gave {subject} no outcome", subject, path, at)
        return
    for each in findings:
        yield _from_finding(each, subject, path, at)
    if row.get("outcome") == "unknown":
        yield _undecided(str(row.get("uncertainty") or "the facts don't decide it"), subject, path, at)
    elif row.get("outcome") != "pass" and not findings:
        yield _undecided(
            f"the order rules gave {subject} the outcome {row.get('outcome')!r}", subject, path, at
        )


def _from_finding(found: JsonDict, subject: str, path: str, at: str | None) -> Issue:
    """A rule's finding as a ``fail``. A product finding is about an occurrence: its subject is the part number,
    and it points at the occurrence."""
    text = f"{found['measured']['text']}: {found['remedy']}"
    named = _mapping(found.get("subject"))
    if subject == PRODUCT and isinstance(named.get("PN"), str):
        occurrence = str(named.get("occurrence") or "").removeprefix("@")
        where = pointer("occurrence", occurrence) if occurrence else None
        return issue(FAIL, found["code"], path, f"{text} ({named['PN']})", pointer=where, subject=named["PN"])
    return issue(FAIL, found["code"], path, text, pointer=at, subject=subject)


def _open_retention(op: AssemblyOperation | None, where: tuple[str, str, str | None]) -> Iterator[Issue]:
    """``unknown`` for a place whose ``retained_by`` is an open fact, with the fact's reason: the field is complete
    (FR-017), but no step is known to hold what it places."""
    if op is None or op.kind != "place" or not isinstance(op.retained_by, Mapping):
        return
    subject, path, at = where
    reason = op.retained_by.get("reason")
    message = f"{subject}'s retained_by is an open fact, so no step is known to hold the placed part"
    yield _undecided(
        f"{message}: {reason}" if isinstance(reason, str) and reason else message, subject, path, at
    )


def _reach_issue(reach: _Reach | None, where: tuple[str, str, str | None]) -> Iterator[Issue]:
    """``unknown`` for a step with ``tool_access``: no check establishes a tool's reach past what is in place."""
    if reach is None:
        return
    subject, path, at = where
    message = (
        f"{subject} needs {', '.join(reach.tools)} to reach it past {reach.obstacles:,} occurrence(s) in place, and "
        "no check establishes a tool's reach: waive it at release"
    )
    yield issue(UNKNOWN, "access.reach_unknown", path, message, pointer=at, subject=subject)


def _every(read: _Read, path: str, why: Why, operations: Operations | None = None) -> dict[str, list[Issue]]:
    """Every step's result and the product's, each ``unknown`` for the same reason; a step whose predecessor comes
    after it, once ``operations`` are read, fails as well, since that needs no build state."""
    late = predecessor_problems(operations) if operations is not None else {}
    judged: dict[str, list[Issue]] = {}
    for place in read.places:
        at = pointer(OPERATIONS, place.index)
        failed = [
            _from_problem(each, (place.subject, place.path, at)) for each in late.get(str(place.ident), ())
        ]
        judged[place.subject] = [*failed, why(place.subject, place.path, at)]
    judged[PRODUCT] = [why(PRODUCT, path, None)]
    return judged


def _from_problem(problem: Problem, where: tuple[str, str, str | None]) -> Issue:
    subject, path, at = where
    message = f"{problem.measured}: {problem.remedy}"
    return issue(FAIL, problem.code, path, message, pointer=at, subject=subject)


def _undecided(message: str, subject: str, path: str, at: str | None) -> Issue:
    return issue(UNKNOWN, "order.undecided", path, message, pointer=at, subject=subject)


def _steps_unread(problem: str) -> Why:
    message = f"the sequence isn't read as a whole, so no step's order is judged: {problem}"
    return lambda subject, path, at: issue(
        UNKNOWN, "order.steps_unread", path, message, pointer=at, subject=subject
    )


def _too_large(refusal: Finding) -> Why:
    """The admission check's refusal, naming the bound and the count, and no record value."""
    counted = refusal.message.removeprefix(f"{ASSEMBLY} has ")
    message = f"the order isn't judged: the assembly files hold {counted}, so no step is read"
    return lambda subject, path, at: issue(UNKNOWN, TOO_LARGE, path, message, pointer=at, subject=subject)


def _input_invalid(problem: str) -> Why:
    message = f"the order isn't judged: {problem}"
    return lambda subject, path, at: issue(
        UNKNOWN, "order.input_invalid", path, message, pointer=at, subject=subject
    )


def _instances_repeated(problem: str) -> Why:
    message = f"the order isn't judged: {problem}"
    return lambda subject, path, at: issue(
        UNKNOWN, "order.instances_repeated", path, message, pointer=at, subject=subject
    )


def _refused(refused: OperationsError) -> Why:
    message = f"the order isn't judged: {refused}"
    return lambda subject, path, at: issue(UNKNOWN, refused.code, path, message, pointer=at, subject=subject)
