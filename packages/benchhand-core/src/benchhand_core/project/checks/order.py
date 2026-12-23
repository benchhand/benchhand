# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The ``assembly_order`` save check: the order, closure and access rules of ADR-0021's steps over the TOML
layout (design-v8.7 §2, Assembly operations; §14, M4.9, bead bhn-hdcaj.9).

The rules are ``record/rules/assembly_steps.py``'s, unchanged: ``sequence``, ``check_order`` and ``access_plan``.
This module gives them the project as they read a record:

- **The steps** are those of each ``assembly/<sub>.toml`` in name order, then of ``assembly.toml``
  (``project.assembly.in_sequence``), each read by the one step normalizer with ``ProjectOperation``'s rules, as
  ``assembly_operations`` reads them.
- **The inventory** is one occurrence per expanded part instance, as ``kernel/scene.py`` expands the assembly,
  each named ``@`` and its id, and a part number names the one occurrence that places it. An occurrence belongs to
  the subassembly its ``parent`` names, so a ``bench`` unit owns that subassembly's occurrences.
- **The facts** are the scene's effective roles, the ``existing`` parts, each joint's child (by instance path), and
  the ends of each interface of ``interfaces.toml`` (an occurrence id or a part number).

Each step gets one result, whose subject is its id, and the product one more, whose subject is ``product``
(``check_order``'s ``assembly.order@op:<id>`` and ``assembly.order@product``). A result passes when the declared
sequence is possible, each step judged in its own build (``assembly_steps.py`` ``check_order``); it fails with the
rule's findings, and is ``unknown`` with ``order.undecided`` and the rule's reason when a fact it needs is open. The
product result's ``assembly.never_installed`` names the part number of each occurrence no step installs. A step
with ``tool_access`` is ``unknown`` with ``access.reach_unknown`` too: a tool's reach is no fact the contract holds
(``assembly.tsp``), and no geometric access check runs on a save.

Never a pass on what isn't judged. Every result is ``unknown``, with a named reason, when the sequence can't be
read as a whole (``order.steps_unread``: a step that breaks its kind's rules, an ``operation`` that isn't an array
of tables, or a step named ``product``), when the assembly or a part record it places doesn't
load or the scene refuses it (``order.input_invalid``), when a subassembly placed more than once makes one
occurrence two instances, which the rules' one-instance inventory can't hold (``order.instances_repeated``), and
when the walk's states pass their fixed bound (``assembly.too_large``)."""

from __future__ import annotations

from collections import Counter
from collections.abc import Callable, Iterable, Iterator, Mapping, Sequence
from dataclasses import dataclass
from typing import Any

from benchhand_contracts.models.process.check_result_schema import CheckResult
from benchhand_contracts.models.project.assembly_schema import AssemblyFile
from benchhand_contracts.models.project.part_schema import PartFile, PartSupply
from benchhand_contracts.models.record.assembly_schema import Role

from benchhand_core.kernel.scene import Built, SceneRefusedError, build_scene
from benchhand_core.project.assembly import in_sequence
from benchhand_core.project.checks.loaded import LoadedProject
from benchhand_core.project.checks.operations import RULES
from benchhand_core.project.checks.status import FAIL, UNKNOWN, Issue, issue, result
from benchhand_core.project.load import Loaded
from benchhand_core.record.finding import pointer
from benchhand_core.record.rules.assembly import Inventory, Occurrence
from benchhand_core.record.rules.steps.access import AccessRequest, access_plan
from benchhand_core.record.rules.steps.model import (
    PRODUCT_ORDER,
    AssemblyOperation,
    Operations,
    OperationsError,
)
from benchhand_core.record.rules.steps.normalize import normalize_step
from benchhand_core.record.rules.steps.order import check_order
from benchhand_core.record.rules.steps.sequence import BuildFacts, InterfaceEnds

ASSEMBLY_ORDER = "assembly_order"
PRODUCT = "product"
"""The subject of the product's result."""
OPERATIONS = "operation"
_STEP = "assembly.order@op:"
_NO_STEPS = "intent.assembly_operations@product"
"""The product row ``check_order`` gives when the assembly holds no steps at all."""

JsonDict = dict[str, Any]


@dataclass(frozen=True)
class _Place:
    """Where a step stands: the subject of its result, its file and its index in that file's array."""

    subject: str
    path: str
    index: int


@dataclass(frozen=True)
class _Read:
    """The sequence as read: where each step stands, and its steps normalized, or why they aren't."""

    places: tuple[_Place, ...]
    operations: Operations | None
    problem: str | None


@dataclass(frozen=True)
class _Placed:
    """The inventory and facts the rules read."""

    inventory: Inventory
    facts: BuildFacts


Why = Callable[[str, str, str | None], Issue]
"""An unknown issue for a result whose subject, file and pointer are given."""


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
        return _every(read, assembly.path, _steps_unread(read.problem or "the steps aren't read"))
    placed = _placed(project)
    if not isinstance(placed, _Placed):
        return _every(read, assembly.path, placed)
    try:
        report = check_order(read.operations, placed.inventory, placed.facts)
        plan = access_plan(read.operations, placed.inventory, placed.facts.existing)
    except OperationsError as refused:
        return _every(read, assembly.path, _refused(refused))
    return _results(read, assembly.path, (report.outcomes, report.findings), plan)


# --------------------------------------------------------------------------- the steps


def _read(assembly: Loaded[Any]) -> _Read:
    """Every step of the sequence, normalized; the first reason the sequence can't be read as a whole."""
    places: list[_Place] = []
    items: list[AssemblyOperation] = []
    problems: list[str] = []
    for path, document in _documents(assembly).items():
        tables = document.get(OPERATIONS, [])
        if not isinstance(tables, list):
            problems.append(f"{path} holds {OPERATIONS} as something other than an array of tables")
            continue
        for index, entry in enumerate(tables):
            places.append(_place(path, index, entry))
            problems.extend(_normalized(entry, places, items))
    problem = next(iter(problems), None) or _named_product([each.subject for each in places])
    if problem is not None:
        return _Read(tuple(places), None, problem)
    if not any(OPERATIONS in document for document in _documents(assembly).values()):
        return _Read((), Operations("none", (), "the assembly holds no steps"), None)
    return _Read(tuple(places), Operations("operations", tuple(items)), None)


def _place(path: str, index: int, entry: Any) -> _Place:
    """Where a step stands; its subject is its id, or its file and index while it has none."""
    ident = entry.get("id") if isinstance(entry, Mapping) else None
    return _Place(ident if isinstance(ident, str) and ident else f"{path}/{OPERATIONS}/{index}", path, index)


def _normalized(entry: Any, places: list[_Place], items: list[AssemblyOperation]) -> list[str]:
    """The step ``entry``, the last of ``places``, normalized onto ``items``; why it can't be, else nothing."""
    subject = places[-1].subject
    try:
        items.append(normalize_step(entry, len(places) - 1, subject, RULES, intervals=True))
    except OperationsError as broken:
        return [f"{subject} breaks its kind's rules ({broken}): see assembly_operations"]
    return []


def _named_product(subjects: list[str]) -> str | None:
    """Why a step's result would share the product's subject. The loader refuses a repeated step id."""
    return f"a step is named {PRODUCT}, the subject of the product's result" if PRODUCT in subjects else None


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
    merged = project.assembly.document or {}
    return _Placed(_inventory(merged, built, project), _facts(merged, built, parts, project))


def _occurrence(path: str) -> str:
    return path.rsplit("/", 1)[-1]


def _mapping(value: Any) -> Mapping[Any, Any]:
    return value if isinstance(value, Mapping) else {}


def _inventory(merged: Mapping[str, Any], built: Built, project: LoadedProject) -> Inventory:
    """One explicit occurrence per part instance, in the order the assembly files hold them, each in the
    subassembly its ``parent`` names."""
    pns = {_occurrence(each.path): each.pn for each in built.instances}
    occurrences = _mapping(merged.get("occurrence"))
    subs = _mapping(merged.get("subassembly"))
    order = [*(key for key in occurrences if key in pns), *(key for key in pns if key not in occurrences)]
    belongs = {}
    for key in order:
        parent = _mapping(occurrences.get(key)).get("parent")
        if isinstance(parent, str) and parent in subs:
            belongs[key] = parent
    return Inventory(
        {key: Occurrence(key, pns[key], explicit=True) for key in order},
        frozenset(project.parts),
        subassembly_of=belongs,
    )


def _facts(
    merged: Mapping[str, Any], built: Built, parts: Mapping[str, PartFile], project: LoadedProject
) -> BuildFacts:
    """The roles, existing parts, joint children and interface ends, by occurrence id."""
    instances = {_occurrence(each.path): each for each in built.instances}
    by_path = {each.path: key for key, each in instances.items()}
    existing = frozenset(
        key for key, each in instances.items() if parts[each.pn].supply is PartSupply.existing
    )
    joints = _mapping(merged.get("joint"))
    children = {}
    for ident, joint in joints.items():
        child = _mapping(joint).get("child")
        if isinstance(ident, str) and isinstance(child, str) and child in by_path:
            children[ident] = by_path[child]
    return BuildFacts(
        frozenset(key for key in _mapping(merged.get("subassembly")) if isinstance(key, str)),
        {key: Role(each.role.value) for key, each in instances.items()},
        existing,
        children,
        frozenset(key for key in joints if isinstance(key, str)),
        _interface_ends(project, instances.keys(), {each.pn for each in instances.values()}),
        {key: each.pn for key, each in instances.items()},
    )


def _interface_ends(
    project: LoadedProject, occurrences: Iterable[str], pns: set[str]
) -> Mapping[str, InterfaceEnds] | None:
    """Each interface id -> what its ends name: an occurrence id, or a part number some occurrence places. An end
    that names neither leaves the interface unresolved. ``None`` while interfaces.toml isn't one readable
    document, so no end is judged."""
    document = project.interfaces.document
    if document is None:
        return None
    known = frozenset(occurrences)
    ends: dict[str, InterfaceEnds] = {}
    for ident, interface in document.items():
        named = [_mapping(_mapping(interface).get(side)).get("occ") for side in ("a", "b")]
        at = frozenset(each for each in named if each in known)
        by_pn = frozenset(
            each for each in named if isinstance(each, str) and each not in known and each in pns
        )
        ends[str(ident)] = InterfaceEnds(at, by_pn, len(at) + len(by_pn) == len(named))
    return ends


# --------------------------------------------------------------------------- the results


def _results(
    read: _Read,
    path: str,
    report: tuple[Sequence[JsonDict], Sequence[JsonDict]],
    plan: Sequence[AccessRequest],
) -> dict[str, list[Issue]]:
    outcomes, findings = report
    rows = {row["obligation"]: row for row in outcomes}
    mine: dict[str, list[JsonDict]] = {}
    for each in findings:
        mine.setdefault(each["obligation"], []).append(each)
    reach = {request.operation.id: request for request in plan}
    judged: dict[str, list[Issue]] = {}
    for place in read.places:
        obligation = _STEP + place.subject
        at = pointer(OPERATIONS, place.index)
        issues = list(
            _row_issues(rows.get(obligation), mine.get(obligation, []), (place.subject, place.path, at))
        )
        issues.extend(_reach(reach.get(place.subject), (place.subject, place.path, at)))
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


def _reach(request: AccessRequest | None, where: tuple[str, str, str | None]) -> Iterator[Issue]:
    """``unknown`` for a step with ``tool_access``: no check establishes a tool's reach past what is in place."""
    if request is None:
        return
    declared = [tool.name for tool in request.tools if tool.declared]
    if not declared:
        return
    subject, path, at = where
    message = (
        f"{subject} needs {', '.join(declared)} to reach it past {len(request.tool_obstacles):,} occurrence(s) in "
        "place, and no check establishes a tool's reach: waive it at release"
    )
    yield issue(UNKNOWN, "access.reach_unknown", path, message, pointer=at, subject=subject)


def _every(read: _Read, path: str, why: Why) -> dict[str, list[Issue]]:
    """Every step's result and the product's, each ``unknown`` for the same reason."""
    judged = {
        place.subject: [why(place.subject, place.path, pointer(OPERATIONS, place.index))]
        for place in read.places
    }
    judged[PRODUCT] = [why(PRODUCT, path, None)]
    return judged


def _undecided(message: str, subject: str, path: str, at: str | None) -> Issue:
    return issue(UNKNOWN, "order.undecided", path, message, pointer=at, subject=subject)


def _steps_unread(problem: str) -> Why:
    message = f"the sequence isn't read as a whole, so no step's order is judged: {problem}"
    return lambda subject, path, at: issue(
        UNKNOWN, "order.steps_unread", path, message, pointer=at, subject=subject
    )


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
