# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The ``assembly_operations`` save check: the fields of each ``[[operation]]`` step, by its kind (design-v8.7 §2,
Assembly operations; ADR-0021; M4.8, bead bhn-hdcaj.8). A project runs it by listing it under ``flow.toml``'s
``[save]``; one that holds operations and leaves it out gets it as ``check.excluded`` (``run.py``).

Each step is read by the one step normalizer, ``record/rules/steps/normalize.py``'s ``normalize_step``, with the
per-kind rules that ``contracts/project/assembly.tsp``'s ``ProjectOperation`` states (``step_fields.read``): the fields
each kind requires, the few a bench step may carry, those a place step must not (its joint facts and ``closes``),
those only some kinds carry, the shapes of the facts, vectors, paths, acceptance, cure and ``retained_by``, the
order of every quantity interval (``lower <= upper``, which the JSON Schema can't state: torque, engagement, a tool's
reach, the edge distance, the hold's duration and its cure's time and temperature), and
``instructions``, a list of non-blank strings on any kind, which only the build guide reads. A step the normalizer
reads is then judged against ``ProjectOperation`` itself, so whatever the schema refuses, an empty or repeated
``closes``, a key it doesn't declare, a fact of the wrong shape, never passes here while ``schema`` fails. A step that
breaks either is ``fail`` with ``operation.fields``, its message naming the field; every step is read, so a bad one
hides no other. The sequence is the steps of each ``assembly/<sub>.toml`` in name order and then of
``assembly.toml`` (``project.assembly.in_sequence``).

Then the rules of ADR-0021 that name parts and other steps, each a ``fail``:

- ``operation.reference_unknown``: a ``part``, ``into`` or ``closes`` that names no occurrence of a part: an
  ``@`` and an occurrence id, or a part number the expanded assembly places once. A subassembly id names a sub-build's
  unit. An occurrence that names both a part and a subassembly, which the contract forbids, is never a target.
- ``operation.reference_ambiguous``: a part number the assembly places more than once, counted as the scene
  expands it (``kernel/scene.py``): a subassembly that two occurrences place places each of its parts twice. ``@``
  and an occurrence id names one only when that occurrence expands to a single instance, so an id inside a
  subassembly that is placed twice is as ambiguous as its part number. A step of a sub-build acts once per instance
  of the sub-build's unit, so it counts a reference within one instance of that unit: a part number placed once in
  the unit resolves though the unit is placed twice, and one placed twice in it is ambiguous. A reference with no
  occurrence in the unit is counted over the whole assembly. A unit that a place or joining step installs is
  counted the same way, within one instance of the step's own sub-build's unit when that holds it, else over the
  whole assembly: a unit held more than once there names no one instance to install, and one whose instances
  can't be counted is ``operation.placements_unknown``. ``unit@placement`` names one placement of a unit
  (project/assembly 0.3.0, ``ProjectUnitPlacementRef``), as ``@`` and an occurrence id names one placed part: the
  placement is an occurrence that places the unit and names no part, else ``operation.reference_unknown``, and its
  container is counted as a bare unit is, the same tree the scene expands, so a placement inside a subassembly that
  the step's build holds twice is ``operation.reference_ambiguous`` too. A bare unit held more than once stays
  refused, naming the placements that each resolve.
- ``operation.placements_unknown``: a part number placed fewer than twice as far as it can be counted, with an
  occurrence in a subassembly whose instances can't be: on its way to the top, a container names no subassembly, or
  an occurrence that places one names a part too. It is ``unknown``, never a pass. The count reads the files as
  parsed, so a part record or a step that breaks its contract doesn't leave it unknown.
- ``operation.unit_not_installing``: a unit as the ``part`` of a kind that doesn't install one: only ``place`` and
  the joining kinds do.
- ``assembly.place_unretained``: a ``place`` of a unit, or of an occurrence whose effective role is ``product`` in
  any of its instances, without ``retained_by``. The roles are the scene's (``kernel/scene.py``): an occurrence's
  own, else the nearest subassembly's that states one, else ``context`` for an existing part and ``product`` for
  any other. A place of a sub-build's step reads the roles of the instances inside its unit, those it acts on. While
  the assembly or a part record it names doesn't load, no role is known, and such a place is
  ``unknown`` with ``operation.role_unknown``, never a pass.
- ``assembly.retained_by_unknown`` and ``assembly.retained_by_not_joining``: a ``retained_by`` id that names no step,
  or a step that isn't a later joining step of the place's own build, before that build's unit is installed.
- ``existing.installed`` and ``existing.equipment_operated``: an ``existing`` part as the ``part`` of any kind but
  ``place`` and ``disassemble``. A part whose ``part.toml`` states no supply of ``make``, ``buy`` or ``existing``
  leaves that unknown: ``unknown`` with ``operation.part_unread``, never a pass.

Every lookup reads the files as parsed, valid or not, and takes a value as a key only once it is a string. The
indexes the rules read, the occurrences by part number, the steps by id and each unit's first install, are built once
per assembly, so the rules are linear in the steps and occurrences. The counts within a sub-build's unit take one
walk of the subassemblies for each unit the steps name, and keep only the subassemblies the unit holds; the roles
within it keep only the occurrences it holds. The scene is built once, within its own bounds.

The order, closure and access rules are ``assembly_order``'s (M4.9). An assembly the loader couldn't make one
document of is ``unknown`` with ``operation.input_invalid``, so the check never passes over it."""

from __future__ import annotations

from collections.abc import Iterator, Mapping
from dataclasses import dataclass
from typing import Any

from benchhand_contracts import violations
from benchhand_contracts.models.project.assembly_schema import AssemblyFile, ProjectOperation
from benchhand_contracts.models.project.part_schema import PartFile, PartSupply
from benchhand_contracts.validation import schema_at

from benchhand_core.kernel.scene import SceneRefusedError, build_scene
from benchhand_core.project.assembly import in_sequence
from benchhand_core.project.checks.loaded import LoadedProject
from benchhand_core.project.checks.status import FAIL, UNKNOWN, Issue, issue
from benchhand_core.project.load import Loaded
from benchhand_core.record.errors import described
from benchhand_core.record.finding import pointer
from benchhand_core.record.rules.step_fields import StepRules, read
from benchhand_core.record.rules.steps.build_rules import EXISTING_OPERATED_KINDS, EXISTING_REFUSED
from benchhand_core.record.rules.steps.model import (
    JOINING,
    UNIT_INSTALLING,
    AssemblyOperation,
    OperationsError,
)
from benchhand_core.record.rules.steps.normalize import normalize_step

OPERATIONS = "operation"
_CONTRACTS = "https://benchhand.dev/contracts/project/"
OPERATION_SCHEMA = _CONTRACTS + "assembly.schema.json#/$defs/ProjectOperation"
SUPPLIES = frozenset(each.value for each in PartSupply)
"""The supplies a part.toml can state; any other value leaves whether a part is existing unknown."""
PRODUCT = "product"
NAMED = 3
"""The most occurrences a message names."""
MANY = 2
"""How far placements are counted: a part number placed this often or more names no one occurrence."""

RULES: StepRules = read(
    schema_at(_CONTRACTS + "assembly.schema.json"),
    "ProjectOperation",
    frozenset(field.alias or name for name, field in ProjectOperation.model_fields.items()),
    {"shared.schema.json": schema_at(_CONTRACTS + "shared.schema.json")},
)
"""The per-kind field rules of project/assembly's ProjectOperation."""


@dataclass(frozen=True)
class _Step:
    """One step as the sequence holds it: the file, its index there, and the normalized step, or ``None`` for one
    that broke its kind's rules."""

    path: str
    index: int
    ident: str | None
    operation: AssemblyOperation | None


@dataclass(frozen=True)
class _Steps:
    """The steps by id, the first of an id kept, and the sequence index of the first step that installs each unit."""

    by_id: Mapping[str, _Step]
    installs: Mapping[str, int]

    @classmethod
    def of(cls, steps: list[_Step]) -> _Steps:
        by_id: dict[str, _Step] = {}
        installs: dict[str, int] = {}
        for each in steps:
            if each.ident is not None:
                by_id.setdefault(each.ident, each)
            unit = None if each.operation is None else unit_reference(each.operation)
            if unit is not None and each.operation is not None and each.operation.kind in UNIT_INSTALLING:
                installs.setdefault(unit[0], each.operation.index)
        return cls(by_id, installs)


@dataclass(frozen=True)
class _Roles:
    """The effective roles of each occurrence's instances, by occurrence id, as the scene gives them: over the whole
    assembly, and within the instances of each unit a step names as its ``sub_build``, there only for the
    occurrences with an instance inside one."""

    whole: Mapping[str, frozenset[str]]
    within: Mapping[str, Mapping[str, frozenset[str]]]

    def of(self, occurrence: str, unit: str | None) -> frozenset[str] | None:
        """The roles of ``occurrence``'s instances, those inside an instance of ``unit`` while it is given; ``None``
        while none is known."""
        found = self.whole if unit is None else self.within.get(unit, {})
        return found.get(occurrence)


@dataclass(frozen=True)
class _Project:
    """What the part and role rules read, each indexed once: each part's supply as its part.toml states it, the part
    number and the container of each occurrence that places a part and no subassembly, the occurrences of each part
    number, the occurrences that name both a part and a subassembly, the subassembly ids, how many instances each
    subassembly expands to (``_expansions``), and, within one instance of each unit a step names as its
    ``sub_build``, the subassemblies it holds and how often (``within``: only those it holds or can't count, so one
    that is absent has no instance there), and the roles (``None`` when the scene can't be built)."""

    supply: Mapping[str, Any]
    occurrence_pn: Mapping[str, str]
    container: Mapping[str, Any]
    placed: Mapping[str, list[str]]
    both: frozenset[str]
    subassemblies: frozenset[str]
    expansions: Mapping[str, int | None]
    within: Mapping[str, Mapping[str, int | None]]
    roles: _Roles | None
    unit_placed: Mapping[str, tuple[str, Any]]

    def _inside(self, scope: str | None) -> Mapping[str, int | None] | None:
        return None if scope is None else self.within.get(scope)

    def _instances(self, container: Any, inside: Mapping[str, int | None] | None) -> int | None:
        """How many instances ``container`` has over the whole assembly, or, with ``inside``, within one instance of
        a unit: none for the top or a subassembly ``inside`` doesn't hold, ``None`` for one that names no
        subassembly."""
        if inside is None:
            return _count(container, self.expansions)
        if container is _TOP:
            return 0
        return (
            inside.get(container, 0)
            if isinstance(container, str) and container in self.subassemblies
            else None
        )

    def _view(self, ref: str, scope: str | None) -> tuple[list[str], list[int | None], bool]:
        """The occurrences ``ref`` may name, the instances each counts, and whether they are counted within one
        instance of the unit ``scope``: those of the part number, or the one an ``@`` and an id names. A step of the
        sub-build ``scope`` counts them within one instance of its unit, unless none of them is in the unit, or it
        names no unit of the project: then over the whole assembly."""
        if ref.startswith("@"):
            candidates = [ref[1:]] if ref[1:] in self.occurrence_pn else []
        else:
            candidates = self.placed.get(ref, [])
        inside = self._inside(scope)
        if inside is not None:
            counts = [self._instances(self.container[each], inside) for each in candidates]
            if _sum(counts) != 0:
                return candidates, counts, True
        return candidates, [self._instances(self.container[each], None) for each in candidates], False

    def occurrence(self, ref: str, scope: str | None = None) -> str | None:
        """The occurrence id ``ref`` names: an ``@`` and an occurrence of a part, or a part number, that expands to
        one instance, as the sub-build ``scope`` counts it."""
        candidates, counts, _ = self._view(ref, scope)
        if _sum(counts) != 1:
            return None
        return next(each for each, count in zip(candidates, counts, strict=True) if count == 1)

    def placements(self, ref: str, scope: str | None = None) -> int | None:
        """How many instances ``ref`` has once the subassemblies expand, counted to ``MANY``; ``None`` while one
        of its occurrences can't be counted and the others make fewer than ``MANY``. ``0`` for a reference that
        names no occurrence of a part."""
        return _sum(self._view(ref, scope)[1])

    def unit_placements(self, unit: str, scope: str | None = None) -> int | None:
        """How many instances the subassembly ``unit`` has, counted to ``MANY``, within one instance of the unit
        ``scope`` when it holds one there, else over the whole assembly; ``None`` while that can't be counted."""
        inside = self._inside(scope)
        if inside is not None and unit != scope and inside.get(unit, 0) != 0:
            return inside[unit]
        return self.expansions.get(unit)

    def placement_instances(self, placement: str, scope: str | None = None) -> int | None:
        """How many instances the occurrence ``placement``, which places a unit, has, counted to ``MANY``: its
        container's, within one instance of the unit ``scope`` when that holds the container, else over the whole
        assembly, as the install of a bare unit counts it; ``None`` while that can't be counted."""
        container = self.unit_placed[placement][1]
        inside = self._inside(scope)
        if inside is not None:
            count = self._instances(container, inside)
            if count != 0:
                return count
        return _count(container, self.expansions)

    def unit_nameable(self, unit: str, scope: str | None = None) -> list[str]:
        """The placements of ``unit`` that each have one instance, so ``unit@`` and the id names it."""
        return [
            each
            for each, (sub, _) in self.unit_placed.items()
            if sub == unit and self.placement_instances(each, scope) == 1
        ]

    def ambiguous(self, ref: str, scope: str | None = None) -> bool:
        """Whether ``ref`` expands to more than one instance."""
        return self.placements(ref, scope) == MANY

    def uncounted(self, ref: str, scope: str | None = None) -> bool:
        """Whether the number of instances ``ref`` expands to isn't known."""
        return self.placements(ref, scope) is None

    def nameable(self, ref: str, scope: str | None = None) -> list[str]:
        """The occurrences of the part number ``ref`` that each expand to one instance, so ``@`` and the id names
        it."""
        candidates, counts, _ = self._view(ref, scope)
        return [each for each, count in zip(candidates, counts, strict=True) if count == 1]

    def supply_of(self, ref: str, scope: str | None = None) -> Any:
        occurrence = self.occurrence(ref, scope)
        return None if occurrence is None else self.supply.get(self.occurrence_pn[occurrence])

    def product(self, ref: str, scope: str | None = None) -> bool | None:
        """Whether any instance that ``ref`` names has the role ``product``: within the instances of the unit
        ``scope`` when the reference is counted there, so an instance outside it, which the step doesn't act on,
        gives it no role. ``None`` when no role is known."""
        occurrence = self.occurrence(ref, scope)
        if self.roles is None or occurrence is None:
            return None
        scoped = self._view(ref, scope)[2]
        found = self.roles.of(occurrence, scope if scoped else None)
        return None if found is None else PRODUCT in found


def assembly_operations_issues(project: LoadedProject) -> list[Issue]:
    """What ``assembly_operations`` finds in ``project``'s assembly steps."""
    assembly = project.assembly
    if assembly.document is None:
        message = f"{assembly.path} isn't one readable document, so its operations aren't judged"
        return [issue(UNKNOWN, "operation.input_invalid", assembly.path, message, subject=assembly.path)]
    found: list[Issue] = []
    steps = list(_steps(assembly, found))
    units = {each.operation.sub_build for each in steps if each.operation is not None}
    facts = _facts(project, assembly.document, units)
    index = _Steps.of(steps)
    for step in steps:
        if step.operation is not None:
            found.extend(_rules(step, step.operation, index, facts))
    return found


def has_operations(assembly: Loaded[Any]) -> bool:
    """Whether any assembly file, as parsed, holds ``operation``: then ``assembly_operations`` applies."""
    return any(OPERATIONS in document for document in _documents(assembly).values())


def _documents(assembly: Loaded[Any]) -> Mapping[str, Mapping[str, Any]]:
    """Each assembly file's document, by its path, in the order of the sequence."""
    documents = assembly.documents or {assembly.path: assembly.document or {}}
    return {path: documents[path] for path in in_sequence(documents)}


def _steps(assembly: Loaded[Any], found: list[Issue]) -> Iterator[_Step]:
    """Every step of the sequence, normalized by the project's rules; a ``fail`` in ``found`` for each that breaks
    them, and for an ``operation`` that isn't an array of tables."""
    sequence = 0
    for path, document in _documents(assembly).items():
        tables = document.get(OPERATIONS, [])
        if not isinstance(tables, list):
            message = f"{path} holds {OPERATIONS} as something other than an array of [[{OPERATIONS}]] tables"
            found.append(issue(FAIL, "operation.fields", path, message, pointer=pointer(OPERATIONS)))
            continue
        for index, entry in enumerate(tables):
            step = _step(path, index, sequence, entry, found)
            sequence += 1
            yield step


def _step(path: str, index: int, sequence: int, entry: Any, found: list[Issue]) -> _Step:
    ident = entry.get("id") if isinstance(entry, Mapping) else None
    ident = ident if isinstance(ident, str) and ident else None
    where = ident or f"{OPERATIONS}/{index}"
    try:
        operation = normalize_step(entry, sequence, where, RULES, intervals=True)
        _instructions(entry, where)
        _schema(entry, where)
    except OperationsError as problem:
        at = pointer(OPERATIONS, index)
        found.append(issue(FAIL, "operation.fields", path, str(problem), pointer=at, subject=ident))
        return _Step(path, index, ident, None)
    return _Step(path, index, ident, operation)


def _instructions(entry: Mapping[str, Any], where: str) -> None:
    """A step's ``instructions``, which no check reads but the build guide prints: a list of at least one string
    with a character that isn't whitespace. OperationsError for anything else, a number in the list among them."""
    if "instructions" not in entry:
        return
    lines = entry["instructions"]
    if (
        not isinstance(lines, list)
        or not lines
        or not all(isinstance(line, str) and line.strip() for line in lines)
    ):
        raise OperationsError(f"{where}/instructions must be a list of non-blank strings")


def _schema(entry: Mapping[str, Any], where: str) -> None:
    """OperationsError, naming the field and its rule, for a step that ``ProjectOperation`` refuses though the
    normalizer read it, so the step fails here as ``schema`` fails it."""
    try:
        refused = violations(OPERATION_SCHEMA, entry)
    except Exception as error:  # noqa: BLE001 - the engine's own errors are not a stable set
        raise OperationsError(
            f"{where} can't be judged against its contract ({type(error).__name__})"
        ) from error
    if refused:
        first = refused[0]
        raise OperationsError(f"{where}{first.pointer}: {described(first)}")


def _facts(project: LoadedProject, merged: Mapping[str, Any], units: set[str | None]) -> _Project:
    """The project's index, with the instances within one instance of each subassembly of ``units``. An occurrence
    that names both a part and a subassembly is no target: the contract allows one of them, so it places no one part,
    and the schema check fails it."""
    supply = {pn: (part.document or {}).get("supply") for pn, part in project.parts.items()}
    occurrences = _mapping(merged.get("occurrence"))
    subs = _mapping(merged.get("subassembly"))
    containers = _containers(subs, occurrences)
    occurrence_pn: dict[str, str] = {}
    container: dict[str, Any] = {}
    placed: dict[str, list[str]] = {}
    both: set[str] = set()
    for key, entry in occurrences.items():
        pn = entry.get("pn") if isinstance(entry, Mapping) else None
        if not (isinstance(key, str) and isinstance(pn, str)):
            continue
        if "sub" in entry:
            both.add(key)
        elif pn in supply:
            occurrence_pn[key] = pn
            container[key] = entry.get("parent", _TOP)
            placed.setdefault(pn, []).append(key)
    names = frozenset(containers)
    scopes = frozenset(unit for unit in units if unit in names)
    return _Project(
        supply,
        occurrence_pn,
        container,
        placed,
        frozenset(both),
        names,
        _expansions(containers),
        {unit: _within(unit, containers) for unit in scopes},
        _roles(project, scopes),
        _unit_placed(occurrences),
    )


def _unit_placed(occurrences: Mapping[Any, Any]) -> Mapping[str, tuple[str, Any]]:
    """The subassembly and the container of each occurrence that places a subassembly and names no part, by its
    id: the placements a ``unit@placement`` reference may name. The container is the one ``_containers`` expands the
    subassembly in, so a placement is counted as the install of a bare unit counts it."""
    return {
        key: (entry["sub"], entry.get("parent", _TOP))
        for key, entry in occurrences.items()
        if isinstance(key, str)
        and isinstance(entry, Mapping)
        and isinstance(entry.get("sub"), str)
        and "pn" not in entry
    }


def unit_reference(op: AssemblyOperation) -> tuple[str, str | None] | None:
    """The unit a step's ``part`` names and the placement that qualifies it: ``(unit, None)`` for a subassembly id,
    ``(unit, placement)`` for ``unit@placement`` (project/assembly's ``ProjectUnitPlacementRef``), else ``None``: a
    part number or an ``@`` and an occurrence id names a part."""
    if op.names_unit:
        return op.part, None
    unit, at, placement = op.part.partition("@")
    return (unit, placement) if unit and at and placement else None


def placed_unit(part: str, occurrences: Mapping[Any, Any]) -> str | None:
    """The unit ``part`` names when it is ``unit@placement`` and ``placement`` is an occurrence that places that
    unit and names no part; ``None`` for anything else, so a placement that names no such occurrence is never read
    as its unit."""
    unit, at, placement = part.partition("@")
    if not (unit and at and placement):
        return None
    found = _unit_placed(occurrences).get(placement)
    return unit if found is not None and found[0] == unit else None


def _within(unit: str, containers: Mapping[str, list[Any]]) -> Mapping[str, int | None]:
    """How many instances each subassembly has within one instance of the subassembly ``unit``, ``unit`` itself
    once: only those it holds, or can't count, so the index holds no row for what lies outside the unit."""
    counts = _expansions(containers, 0, {unit: 1})
    return {key: count for key, count in counts.items() if count != 0}


def _mapping(value: Any) -> Mapping[Any, Any]:
    return value if isinstance(value, Mapping) else {}


_TOP = object()
"""The container of an occurrence or a subassembly that states no ``parent``: the top, which expands once."""
_UNREAD = object()
"""A container that can't be read: a subassembly that isn't a table, or an occurrence that names a part too."""


def _count(container: Any, expansions: Mapping[str, int | None], top: int = 1) -> int | None:
    """How many instances ``container`` expands to: ``top`` for the top, a subassembly's count, else ``None``."""
    if container is _TOP:
        return top
    return expansions.get(container) if isinstance(container, str) else None


def _sum(counts: list[int | None]) -> int | None:
    """The instances of ``counts`` together, to ``MANY``; ``None`` while one is unknown and the rest are fewer."""
    known = min(sum(count for count in counts if count is not None), MANY)
    return None if known < MANY and None in counts else known


def _containers(subs: Mapping[Any, Any], occurrences: Mapping[Any, Any]) -> Mapping[str, list[Any]]:
    """What each subassembly is expanded in, as ``kernel/scene.py`` expands the assembly: the container of each
    occurrence that places it, or, while none places it, its ``parent``. A container is ``_UNREAD`` for a
    subassembly that isn't a table or an occurrence that names a part too."""
    placers: dict[str, list[Any]] = {}
    for entry in occurrences.values():
        if isinstance(entry, Mapping) and isinstance(entry.get("sub"), str):
            container = _UNREAD if "pn" in entry else entry.get("parent", _TOP)
            placers.setdefault(entry["sub"], []).append(container)
    return {
        key: placers.get(key) or [value.get("parent", _TOP) if isinstance(value, Mapping) else _UNREAD]
        for key, value in subs.items()
        if isinstance(key, str)
    }


def _expansions(
    containers: Mapping[str, list[Any]], top: int = 1, fixed: Mapping[str, int | None] | None = None
) -> Mapping[str, int | None]:
    """How many instances each subassembly of ``containers`` expands to, counted to ``MANY``: once for each
    instance of each of its containers. ``None`` where that isn't known: a subassembly in a cycle, or one whose
    container names no subassembly, isn't a string or can't be read. Each subassembly is counted once, without
    recursion, so the count is linear in the occurrences and subassemblies. The top expands ``top`` times, and the
    subassemblies of ``fixed`` have the count it gives, so ``top=0`` and one unit fixed at ``1`` counts the instances
    within one instance of that unit."""
    counts: dict[str, int | None] = dict(fixed or {})
    for key in containers:
        _expand(key, containers, counts, top)
    return counts


def _expand(start: str, containers: Mapping[str, list[Any]], counts: dict[str, int | None], top: int) -> None:
    """``counts`` of ``start`` and of each subassembly it waits on, depth first; a subassembly that waits on one
    still open is in a cycle, and its count is ``None``. The loader refuses a cycle, so this only keeps the walk
    finite."""
    stack, open_ = [start], set[str]()
    while stack:
        key = stack[-1]
        if key in counts:
            stack.pop()
            continue
        waiting = [
            each
            for each in containers[key]
            if isinstance(each, str) and each in containers and each not in counts
        ]
        if any(each in open_ for each in waiting):
            counts[key] = None
        elif waiting:
            open_.add(key)
            stack.extend(waiting)
            continue
        else:
            counts[key] = _sum([_count(each, counts, top) for each in containers[key]])
        open_.discard(key)
        stack.pop()


def _roles(project: LoadedProject, units: frozenset[str]) -> _Roles | None:
    """The effective roles of each occurrence's instances as the scene gives them, over the whole assembly and within
    the instances of each of ``units``; ``None`` when the assembly or a part record it names doesn't load, or the
    scene refuses the assembly."""
    model = project.assembly.model
    if not isinstance(model, AssemblyFile):
        return None
    parts: dict[str, PartFile] = {
        pn: part.model for pn, part in project.parts.items() if isinstance(part.model, PartFile)
    }
    try:
        built = build_scene("assembly_operations", model, parts)
    except SceneRefusedError:
        return None
    holders = _Holders(model)
    whole: dict[str, set[str]] = {}
    within: dict[str, dict[str, set[str]]] = {}
    for each in built.instances:
        occurrence, role = each.path.rsplit("/", 1)[-1], each.role.value
        whole.setdefault(occurrence, set()).add(role)
        held = holders.of(each.path) if units else frozenset[str]()
        if held is None:
            return None
        for unit in held & units:
            within.setdefault(unit, {}).setdefault(occurrence, set()).add(role)
    return _Roles(_frozen(whole), {unit: _frozen(found) for unit, found in within.items()})


def _frozen(roles: Mapping[str, set[str]]) -> Mapping[str, frozenset[str]]:
    return {occurrence: frozenset(found) for occurrence, found in roles.items()}


class _Holders:
    """The subassemblies that hold an instance of an assembly the scene built, read off its path as the scene
    makes it: each id on the path is an occurrence, and what holds it is its ``parent`` and, while that is a
    subassembly no occurrence places, that subassembly's ``parent``, up to a placed one or the top. The scene
    refuses a container that isn't defined and a cycle, so each walk ends; each container's is made once."""

    def __init__(self, model: AssemblyFile) -> None:
        self._occurrences = model.occurrence or {}
        self._subs = model.subassembly or {}
        self._placed = frozenset(each.sub for each in self._occurrences.values() if each.sub is not None)
        self._chains: dict[str | None, frozenset[str]] = {}

    def of(self, path: str) -> frozenset[str] | None:
        """The subassemblies that hold the instance at ``path``; ``None`` for a path with an id that is no
        occurrence, which leaves the roles within a unit unknown rather than empty."""
        chains: list[frozenset[str]] = []
        for ident in path.split("/"):
            occurrence = self._occurrences.get(ident)
            if occurrence is None:
                return None
            chains.append(self._chain(occurrence.parent))
        return frozenset[str]().union(*chains)

    def _chain(self, container: str | None) -> frozenset[str]:
        if container in self._chains:
            return self._chains[container]
        found: list[str] = []
        sub = container
        while sub is not None and sub in self._subs and sub not in found:
            found.append(sub)
            sub = None if sub in self._placed else self._subs[sub].parent
        self._chains[container] = frozenset(found)
        return self._chains[container]


def _rules(step: _Step, op: AssemblyOperation, steps: _Steps, facts: _Project) -> Iterator[Issue]:
    yield from _references(step, op, facts)
    if op.kind == "place" and op.retained_by is None:
        yield from _retainer_needed(step, op, facts)
    if isinstance(op.retained_by, tuple):
        yield from _retainer_issues(step, op, op.retained_by, steps)
    if unit_reference(op) is not None or facts.occurrence(op.part, op.sub_build) is None:
        return
    supply = facts.supply_of(op.part, op.sub_build)
    if supply == PartSupply.existing.value:
        yield from _existing_issues(step, op)
    elif not (isinstance(supply, str) and supply in SUPPLIES) and op.kind not in ("place", "disassemble"):
        message = (
            f"{op.id} names part {op.part}, whose part.toml states no supply of make, buy or existing, so whether "
            "it is existing isn't known"
        )
        yield _unknown_step(step, "operation.part_unread", message)


def _retainer_needed(step: _Step, op: AssemblyOperation, facts: _Project) -> Iterator[Issue]:
    """A place without ``retained_by``: a ``fail`` for a unit, a ``product`` occurrence or a part that names no one
    occurrence, so an unresolved part never lets a place pass; ``unknown`` while no role is known."""
    scope = op.sub_build
    unit = unit_reference(op) is not None
    unresolved = not unit and facts.occurrence(op.part, scope) is None and not facts.uncounted(op.part, scope)
    product = True if unit or unresolved else facts.product(op.part, scope)
    if product is None:
        message = (
            f"place {op.id} names no step that retains {op.part}, whose role isn't known: the assembly or a part "
            "record it names doesn't load"
        )
        yield _unknown_step(step, "operation.role_unknown", message)
    elif product:
        message = f"place {op.id} names no step that retains what it places: list them in retained_by"
        yield _fail(step, "assembly.place_unretained", message)


def _references(step: _Step, op: AssemblyOperation, facts: _Project) -> Iterator[Issue]:
    """A ``fail`` for each of the step's part, receiver and closed parts that names no one occurrence of a part,
    for a unit as the part of a kind that doesn't install one, and for a unit its build holds more than once."""
    unit = unit_reference(op)
    if unit is not None:
        yield from _unit_issues(step, op, unit, facts)
    named = [("into", op.into), *(("closes", each) for each in op.closes)]
    if unit is None:
        named.insert(0, ("part", op.part))
    for role, ref in named:
        if ref is not None and facts.occurrence(ref, op.sub_build) is None:
            yield _unresolved(step, op, (role, ref), facts)


def _unit_issues(
    step: _Step, op: AssemblyOperation, named: tuple[str, str | None], facts: _Project
) -> Iterator[Issue]:
    """Why the unit the step's ``part`` names, bare or as ``unit@placement``, is no one instance it can install."""
    unit, placement = named
    if unit not in facts.subassemblies:
        message = (
            f"{op.id} names part {op.part!r}, which is no part, occurrence or subassembly of the project"
        )
        yield _fail(step, "operation.reference_unknown", message)
    elif op.kind not in UNIT_INSTALLING:
        message = (
            f"{op.id} is a {op.kind} of the unit {op.part}, which only a place or a joining step installs"
        )
        yield _fail(step, "operation.unit_not_installing", message)
    elif unit == op.sub_build:
        message = (
            f"{op.id} names part {op.part}, the unit its own build is of: a unit holds its parts, not another "
            "instance of itself, so the step installs no instance of it"
        )
        yield _fail(step, "operation.reference_unknown", message)
    elif placement is not None:
        yield from _placement_issues(step, op, (unit, placement), facts)
    elif facts.unit_placements(unit, op.sub_build) != 1:
        yield _unit_unresolved(step, op, facts.unit_placements(unit, op.sub_build), facts)


def _placement_issues(
    step: _Step, op: AssemblyOperation, named: tuple[str, str], facts: _Project
) -> Iterator[Issue]:
    """Why ``unit@placement`` names no one instance: ``placement`` is no occurrence that places the unit, or its
    container is counted, as the step's build holds it, more than once or not at all."""
    unit, placement = named
    found = facts.unit_placed.get(placement)
    if found is None or found[0] != unit:
        yield _fail(step, "operation.reference_unknown", _no_placement(op, named, facts))
        return
    count = facts.placement_instances(placement, op.sub_build)
    if count is None:
        message = (
            f"{op.id} names part {op.part}, whose placement {placement} sits in a subassembly whose instances "
            "can't be counted: on its way to the top, a container names no subassembly, or an occurrence that "
            "places one names a part too"
        )
        yield _unknown_step(step, "operation.placements_unknown", message)
    elif count != 1:
        message = (
            f"{op.id} names part {op.part}, whose placement {placement} sits in a subassembly its build holds "
            "more than once as the assembly expands, so the step names no one instance of the unit to install"
        )
        yield _fail(step, "operation.reference_ambiguous", message)


def _no_placement(op: AssemblyOperation, named: tuple[str, str], facts: _Project) -> str:
    unit, placement = named
    found = facts.unit_placed.get(placement)
    if found is not None:
        return f"{op.id} names part {op.part!r}, but the occurrence {placement} places {found[0]}, not {unit}"
    if placement in facts.both:
        return (
            f"{op.id} names part {op.part!r}, whose placement {placement} names both a part and a subassembly"
        )
    return f"{op.id} names part {op.part!r}, but {placement} is no occurrence that places the unit {unit}"


def _unresolved(step: _Step, op: AssemblyOperation, named: tuple[str, str], facts: _Project) -> Issue:
    """Why ``ref`` names no one occurrence: a part number placed more than once, one whose placements can't be
    counted, an occurrence that names both a part and a subassembly, or nothing."""
    role, ref = named
    scope = op.sub_build
    if facts.ambiguous(ref, scope):
        message = (
            f"{op.id} names {role} {ref}, which the assembly places more than once as it expands: "
            + _how(ref, facts, scope)
        )
        return _fail(step, "operation.reference_ambiguous", message)
    if facts.uncounted(ref, scope):
        message = (
            f"{op.id} names {role} {ref}, which sits in a subassembly whose instances can't be counted: on its way to "
            "the top, a container names no subassembly, or an occurrence that places one names a part too"
        )
        return _unknown_step(step, "operation.placements_unknown", message)
    if ref.startswith("@") and ref[1:] in facts.both:
        message = f"{op.id} names {role} {ref!r}, an occurrence that names both a part and a subassembly"
        return _fail(step, "operation.reference_unknown", message)
    message = f"{op.id} names {role} {ref!r}, which names no occurrence of a part of the project"
    return _fail(step, "operation.reference_unknown", message)


def _unit_unresolved(step: _Step, op: AssemblyOperation, count: int | None, facts: _Project) -> Issue:
    """Why the unit ``op`` installs is no one instance: its build holds it more than once, or how often can't be
    counted. A subassembly always expands at least once, so a count of none is never a pass either. A unit held more
    than once names the placements that each name one instance as ``unit@placement``."""
    if count is None:
        message = (
            f"{op.id} names part {op.part}, a subassembly whose instances can't be counted: on its way to the top, "
            "a container names no subassembly, or an occurrence that places one names a part too"
        )
        return _unknown_step(step, "operation.placements_unknown", message)
    message = (
        f"{op.id} names part {op.part}, which its build holds {'more than once' if count else 'no instance of'} "
        "as the assembly expands, so the step names no one instance of the unit to install"
    )
    nameable = facts.unit_nameable(op.part, op.sub_build) if count else []
    if nameable:
        message += ": name one of " + _some([f"{op.part}@{each}" for each in nameable], "")
    return _fail(step, "operation.reference_ambiguous", message)


def _how(ref: str, facts: _Project, scope: str | None) -> str:
    """What names one instance in place of the ambiguous ``ref``: an occurrence id, if one expands to one."""
    if ref.startswith("@"):
        return "its subassembly is placed more than once, so no id names one instance of it"
    nameable = facts.nameable(ref, scope)
    return f"name one of {_some(nameable)}" if nameable else "no occurrence id names one of them alone"


def _some(occurrences: list[str], prefix: str = "@") -> str:
    """The first ``NAMED`` of ``occurrences`` as references, each after ``prefix``, and how many more, so a message
    stays short however often a part number or a unit is placed."""
    named = ", ".join(f"{prefix}{each}" for each in occurrences[:NAMED])
    return named if len(occurrences) <= NAMED else f"{named} or {len(occurrences) - NAMED:,} more"


def _retainer_issues(
    step: _Step, op: AssemblyOperation, ids: tuple[str, ...], steps: _Steps
) -> Iterator[Issue]:
    """One ``fail`` per ``retained_by`` id that names no step, or a step that can't retain the place: not a joining
    step of the place's build that comes later and, in a sub-build, before the build's unit is installed."""
    install = None if op.sub_build is None else steps.installs.get(op.sub_build)
    for ident in ids:
        other = steps.by_id.get(ident)
        if other is None:
            message = f"retained_by of {op.id} names {ident}, which is no step of the assembly"
            yield _fail(step, "assembly.retained_by_unknown", message)
        elif other.operation is not None and not _retains(op, other.operation, install):
            message = (
                f"retained_by of {op.id} names {ident}, which isn't a later joining step of the place's build "
                "before its unit is installed"
            )
            yield _fail(step, "assembly.retained_by_not_joining", message)


def _retains(op: AssemblyOperation, other: AssemblyOperation, install: int | None) -> bool:
    if other.kind not in JOINING or other.sub_build != op.sub_build or other.index <= op.index:
        return False
    return install is None or other.index < install


def _existing_issues(step: _Step, op: AssemblyOperation) -> Iterator[Issue]:
    """An existing part is the part of a place or a disassemble only: no joint, closure or bench is built on it, and
    the build doesn't adjust, inspect or hold it."""
    if op.kind in EXISTING_REFUSED:
        message = (
            f"{op.id} is a {op.kind} of existing part {op.part}, which only a place or a disassemble may move"
        )
        yield _fail(step, "existing.installed", message)
    elif op.kind in EXISTING_OPERATED_KINDS:
        message = f"{op.id} is a {op.kind} of existing part {op.part}, which the build doesn't act on"
        yield _fail(step, "existing.equipment_operated", message)


def _fail(step: _Step, code: str, message: str) -> Issue:
    return issue(FAIL, code, step.path, message, pointer=pointer(OPERATIONS, step.index), subject=step.ident)


def _unknown_step(step: _Step, code: str, message: str) -> Issue:
    return issue(
        UNKNOWN, code, step.path, message, pointer=pointer(OPERATIONS, step.index), subject=step.ident
    )
