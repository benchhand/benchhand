# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The ``assembly_operations`` save check: the fields of each ``[[operation]]`` step, by its kind (design-v8.7 §2,
Assembly operations; ADR-0021; M4.8, bead bhn-hdcaj.8). A project runs it by listing it under ``flow.toml``'s
``[save]``; one that holds operations and leaves it out gets it as ``check.excluded`` (``run.py``).

Each step is read by the one step normalizer, ``record/rules/steps/normalize.py``'s ``normalize_step``, with the
per-kind rules that ``contracts/project/assembly.tsp``'s ``ProjectOperation`` states (``step_fields.read``): the fields
each kind requires, the few a bench step may carry, those a place step must not (its joint facts and ``closes``),
those only some kinds carry, the shapes of the facts, vectors, paths, acceptance, cure and ``retained_by``, and
``instructions``, a list of non-blank strings on any kind, which only the build guide reads. A step the normalizer
reads is then judged against ``ProjectOperation`` itself, so whatever the schema refuses, an empty or repeated
``closes``, a key it doesn't declare, a fact of the wrong shape, never passes here while ``schema`` fails. A step that
breaks either is ``fail`` with ``operation.fields``, its message naming the field; every step is read, so a bad one
hides no other. The sequence is the steps of each ``assembly/<sub>.toml`` in name order and then of
``assembly.toml`` (``project.assembly.in_sequence``).

Then the rules of ADR-0021 that name parts and other steps, each a ``fail``:

- ``operation.reference_unknown``: a ``part``, ``into`` or ``closes`` that names no occurrence of a part: an
  ``@`` and an occurrence id, or a part number the assembly places once. A subassembly id names a sub-build's unit.
- ``operation.reference_ambiguous``: a part number the assembly places more than once, so which occurrence the step
  acts on isn't known; ``@`` and the occurrence id names one.
- ``operation.unit_not_installing``: a unit as the ``part`` of a kind that doesn't install one: only ``place`` and
  the joining kinds do.
- ``assembly.place_unretained``: a ``place`` of a unit, or of an occurrence whose effective role is ``product`` in
  any of its instances, without ``retained_by``. The roles are the scene's (``kernel/scene.py``): an occurrence's
  own, else the nearest subassembly's that states one, else ``context`` for an existing part and ``product`` for
  any other. While the assembly or a part record it names doesn't load, no role is known, and such a place is
  ``unknown`` with ``operation.role_unknown``, never a pass.
- ``assembly.retained_by_unknown`` and ``assembly.retained_by_not_joining``: a ``retained_by`` id that names no step,
  or a step that isn't a later joining step of the place's own build, before that build's unit is installed.
- ``existing.installed`` and ``existing.equipment_operated``: an ``existing`` part as the ``part`` of any kind but
  ``place`` and ``disassemble``. A part whose ``part.toml`` states no supply of ``make``, ``buy`` or ``existing``
  leaves that unknown: ``unknown`` with ``operation.part_unread``, never a pass.

Every lookup reads the files as parsed, valid or not, and takes a value as a key only once it is a string. The
indexes the rules read, the occurrences by part number, the steps by id and each unit's first install, are built once
per assembly, so the check is linear in the steps and occurrences.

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
            if each.operation is not None and each.operation.installs_unit:
                installs.setdefault(each.operation.part, each.operation.index)
        return cls(by_id, installs)


@dataclass(frozen=True)
class _Project:
    """What the part and role rules read, each indexed once: each part's supply as its part.toml states it, the part
    number of each occurrence of a part, the occurrences of each part number, the subassembly ids, and the effective
    roles of each occurrence's instances, ``None`` when the scene can't be built."""

    supply: Mapping[str, Any]
    occurrence_pn: Mapping[str, str]
    placed: Mapping[str, list[str]]
    subassemblies: frozenset[str]
    roles: Mapping[str, frozenset[str]] | None

    def occurrence(self, ref: str) -> str | None:
        """The occurrence id ``ref`` names: ``@`` and an occurrence of a part, or a part number placed once."""
        if ref.startswith("@"):
            return ref[1:] if ref[1:] in self.occurrence_pn else None
        placed = self.placed.get(ref, [])
        return placed[0] if len(placed) == 1 else None

    def ambiguous(self, ref: str) -> list[str]:
        """The occurrences of the part number ``ref`` when the assembly places it more than once, else none."""
        placed = [] if ref.startswith("@") else self.placed.get(ref, [])
        return placed if len(placed) > 1 else []

    def supply_of(self, ref: str) -> Any:
        occurrence = self.occurrence(ref)
        return None if occurrence is None else self.supply.get(self.occurrence_pn[occurrence])

    def product(self, ref: str) -> bool | None:
        """Whether any instance of the occurrence ``ref`` names has the role ``product``; ``None`` when no role is
        known."""
        occurrence = self.occurrence(ref)
        if self.roles is None or occurrence is None or occurrence not in self.roles:
            return None
        return PRODUCT in self.roles[occurrence]


def assembly_operations_issues(project: LoadedProject) -> list[Issue]:
    """What ``assembly_operations`` finds in ``project``'s assembly steps."""
    assembly = project.assembly
    if assembly.document is None:
        message = f"{assembly.path} isn't one readable document, so its operations aren't judged"
        return [issue(UNKNOWN, "operation.input_invalid", assembly.path, message, subject=assembly.path)]
    found: list[Issue] = []
    steps = list(_steps(assembly, found))
    facts = _facts(project, assembly.document)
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
        operation = normalize_step(entry, sequence, where, RULES)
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


def _facts(project: LoadedProject, merged: Mapping[str, Any]) -> _Project:
    supply = {pn: (part.document or {}).get("supply") for pn, part in project.parts.items()}
    occurrences = merged.get("occurrence")
    occurrence_pn: dict[str, str] = {}
    placed: dict[str, list[str]] = {}
    for key, entry in occurrences.items() if isinstance(occurrences, Mapping) else ():
        pn = entry.get("pn") if isinstance(entry, Mapping) else None
        if isinstance(key, str) and isinstance(pn, str) and pn in supply:
            occurrence_pn[key] = pn
            placed.setdefault(pn, []).append(key)
    subassemblies = merged.get("subassembly")
    held = subassemblies if isinstance(subassemblies, Mapping) else {}
    subs = frozenset(key for key in held if isinstance(key, str))
    return _Project(supply, occurrence_pn, placed, subs, _roles(project))


def _roles(project: LoadedProject) -> Mapping[str, frozenset[str]] | None:
    """The effective roles of each occurrence's instances, by occurrence id, as the scene gives them; ``None`` when
    the assembly or a part record it names doesn't load, or the scene refuses the assembly."""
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
    roles: dict[str, set[str]] = {}
    for each in built.instances:
        roles.setdefault(each.path.rsplit("/", 1)[-1], set()).add(each.role.value)
    return {occurrence: frozenset(found) for occurrence, found in roles.items()}


def _rules(step: _Step, op: AssemblyOperation, steps: _Steps, facts: _Project) -> Iterator[Issue]:
    yield from _references(step, op, facts)
    if op.kind == "place" and op.retained_by is None:
        yield from _retainer_needed(step, op, facts)
    if isinstance(op.retained_by, tuple):
        yield from _retainer_issues(step, op, op.retained_by, steps)
    if op.names_unit or facts.occurrence(op.part) is None:
        return
    supply = facts.supply_of(op.part)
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
    unresolved = not op.names_unit and facts.occurrence(op.part) is None
    product = True if op.names_unit or unresolved else facts.product(op.part)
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
    and for a unit as the part of a kind that doesn't install one."""
    if op.names_unit and op.part not in facts.subassemblies:
        message = (
            f"{op.id} names part {op.part!r}, which is no part, occurrence or subassembly of the project"
        )
        yield _fail(step, "operation.reference_unknown", message)
    elif op.names_unit and op.kind not in UNIT_INSTALLING:
        message = (
            f"{op.id} is a {op.kind} of the unit {op.part}, which only a place or a joining step installs"
        )
        yield _fail(step, "operation.unit_not_installing", message)
    named = [("into", op.into), *(("closes", each) for each in op.closes)]
    if not op.names_unit:
        named.insert(0, ("part", op.part))
    for role, ref in named:
        if ref is None or facts.occurrence(ref) is not None:
            continue
        if placed := facts.ambiguous(ref):
            message = (
                f"{op.id} names {role} {ref}, which the assembly places {len(placed)} times: name one of "
                f"{_some(placed)}"
            )
            yield _fail(step, "operation.reference_ambiguous", message)
        else:
            message = f"{op.id} names {role} {ref!r}, which names no occurrence of a part of the project"
            yield _fail(step, "operation.reference_unknown", message)


def _some(occurrences: list[str]) -> str:
    """The first ``NAMED`` of ``occurrences`` as ``@`` references, and how many more, so a message stays short however
    often a part number is placed."""
    named = ", ".join(f"@{each}" for each in occurrences[:NAMED])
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
