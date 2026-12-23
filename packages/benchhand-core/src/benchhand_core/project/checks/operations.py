# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The ``assembly_operations`` save check: the fields of each ``[[operation]]`` step, by its kind (design-v8.7 §2,
Assembly operations; ADR-0021; M4.8, bead bhn-hdcaj.8). A project runs it by listing it under ``flow.toml``'s
``[save]``.

Each step is read by the one step normalizer, ``record/rules/steps/normalize.py``'s ``normalize_step``, with the
per-kind rules that ``contracts/project/assembly.tsp``'s ``ProjectOperation`` states (``step_fields.read``): the fields
each kind requires, the few a bench step may carry, those a place step must not (its joint facts and ``closes``),
those only some kinds carry, the shapes of the facts, vectors, paths, acceptance, cure and ``retained_by``, and
``instructions``, a list of non-blank strings on any kind, which only the build guide reads. A
step that breaks one is ``fail`` with ``operation.fields``, its message naming the field; every step is read, so a
bad one hides no other. The sequence is the steps of ``assembly.toml`` and then of each ``assembly/<sub>.toml`` in
name order, the order the loader reads the files.

Then the rules of ADR-0021 that name parts and other steps, each a ``fail``:

- ``operation.reference_unknown``: a ``part``, ``into`` or ``closes`` that names no part of the project and no
  occurrence, nor, for a ``part``, a subassembly (a sub-build's unit).
- ``assembly.place_unretained``: a ``place`` of a unit, or of a part whose role is ``product``, without
  ``retained_by``. A part's role is its occurrence's, else its subassembly's, else ``context`` for an existing part
  and ``product`` for any other; a part number placed more than once needs it when any of its occurrences is
  ``product``.
- ``assembly.retained_by_unknown`` and ``assembly.retained_by_not_joining``: a ``retained_by`` id that names no step,
  or a step that isn't a later joining step of the place's own build, before that build's unit is installed.
- ``existing.installed`` and ``existing.equipment_operated``: an ``existing`` part as the ``part`` of any kind but
  ``place`` and ``disassemble``. A part whose ``part.toml`` gives no readable ``supply`` leaves that unknown:
  ``unknown`` with ``operation.part_unread``, never a pass.

The order, closure and access rules are ``assembly_order``'s (M4.9). An assembly the loader couldn't make one
document of is ``unknown`` with ``operation.input_invalid``, so the check never passes over it."""

from __future__ import annotations

from collections.abc import Iterator, Mapping
from dataclasses import dataclass
from typing import Any

from benchhand_contracts.models.project.assembly_schema import ProjectOperation
from benchhand_contracts.validation import schema_at

from benchhand_core.project.checks.loaded import LoadedProject
from benchhand_core.project.checks.status import FAIL, UNKNOWN, Issue, issue
from benchhand_core.project.load import Loaded
from benchhand_core.record.finding import pointer
from benchhand_core.record.rules.step_fields import StepRules, read
from benchhand_core.record.rules.steps.build_rules import EXISTING_OPERATED_KINDS, EXISTING_REFUSED
from benchhand_core.record.rules.steps.model import JOINING, AssemblyOperation, OperationsError
from benchhand_core.record.rules.steps.normalize import normalize_step

OPERATIONS = "operation"
_CONTRACTS = "https://benchhand.dev/contracts/project/"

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
class _Project:
    """What the part and role rules read: each part's supply, and each occurrence's part and role."""

    supply: Mapping[Any, Any]
    occurrences: Mapping[Any, Mapping[str, Any]]
    subassemblies: Mapping[Any, Any]

    def pns(self, ref: str) -> list[str] | None:
        """The part numbers ``ref`` names: a part number, or ``@`` and an occurrence id. ``None`` for neither."""
        if ref.startswith("@"):
            pn = self.occurrences.get(ref[1:], {}).get("pn")
            return [pn] if isinstance(pn, str) and pn in self.supply else None
        return [ref] if ref in self.supply else None

    def existing(self, ref: str) -> bool:
        return any(self.supply.get(pn) == "existing" for pn in self.pns(ref) or ())

    def unread(self, ref: str) -> bool:
        """Whether a part ``ref`` names has no readable supply, so whether it is existing isn't known."""
        return any(not isinstance(self.supply.get(pn), str) for pn in self.pns(ref) or ())

    def product(self, ref: str) -> bool:
        """Whether the part ``ref`` names takes the role ``product``: its occurrence's, or any occurrence of its part
        number, or the default when the part number is placed nowhere."""
        if ref.startswith("@"):
            entry = self.occurrences.get(ref[1:])
            return entry is not None and self._role(entry) == "product"
        placed = [entry for entry in self.occurrences.values() if entry.get("pn") == ref]
        if not placed:
            return self.supply.get(ref) != "existing"
        return any(self._role(entry) == "product" for entry in placed)

    def _role(self, entry: Mapping[str, Any]) -> Any:
        if "role" in entry:
            return entry["role"]
        sub = self.subassemblies.get(entry.get("parent"))
        if isinstance(sub, Mapping) and "role" in sub:
            return sub["role"]
        return "context" if self.supply.get(entry.get("pn")) == "existing" else "product"


def assembly_operations_issues(project: LoadedProject) -> list[Issue]:
    """What ``assembly_operations`` finds in ``project``'s assembly steps."""
    assembly = project.assembly
    if assembly.document is None:
        message = f"{assembly.path} isn't one readable document, so its operations aren't judged"
        return [issue(UNKNOWN, "operation.input_invalid", assembly.path, message, subject=assembly.path)]
    found: list[Issue] = []
    steps = list(_steps(assembly, found))
    facts = _facts(project, assembly.document)
    for step in steps:
        if step.operation is not None:
            found.extend(_rules(step, step.operation, steps, facts))
    return found


def _documents(assembly: Loaded[Any]) -> Mapping[str, Mapping[str, Any]]:
    return assembly.documents or {assembly.path: assembly.document or {}}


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


def _facts(project: LoadedProject, merged: Mapping[str, Any]) -> _Project:
    supply = {pn: (part.document or {}).get("supply") for pn, part in project.parts.items()}
    occurrences = merged.get("occurrence")
    subassemblies = merged.get("subassembly")
    return _Project(
        supply,
        {
            key: entry
            for key, entry in (occurrences.items() if isinstance(occurrences, Mapping) else ())
            if isinstance(entry, Mapping)
        },
        subassemblies if isinstance(subassemblies, Mapping) else {},
    )


def _rules(step: _Step, op: AssemblyOperation, steps: list[_Step], facts: _Project) -> Iterator[Issue]:
    unresolved = _unresolved(op, facts)
    yield from (_fail(step, "operation.reference_unknown", message) for message in unresolved)
    if op.kind == "place" and op.retained_by is None and _needs_retainer(op, facts, unresolved):
        message = f"place {op.id} names no step that retains what it places: list them in retained_by"
        yield _fail(step, "assembly.place_unretained", message)
    if isinstance(op.retained_by, tuple):
        yield from _retainer_issues(step, op, op.retained_by, steps)
    if not op.names_unit and facts.existing(op.part):
        yield from _existing_issues(step, op)
    elif not op.names_unit and facts.unread(op.part) and op.kind not in ("place", "disassemble"):
        message = f"{op.id} names part {op.part}, whose part.toml states no readable supply, so whether it is existing isn't known"
        yield issue(
            UNKNOWN,
            "operation.part_unread",
            step.path,
            message,
            pointer=pointer(OPERATIONS, step.index),
            subject=step.ident,
        )


def _needs_retainer(op: AssemblyOperation, facts: _Project, unresolved: list[str]) -> bool:
    """Whether a place needs ``retained_by``: a unit always, a part when its role is ``product``, and a part that
    resolves to nothing too, so an unknown role never lets a place pass."""
    if op.installs_unit:
        return True
    return facts.pns(op.part) is None or facts.product(op.part) or bool(unresolved)


def _unresolved(op: AssemblyOperation, facts: _Project) -> list[str]:
    """A message for each of the step's part, receiver and closed parts that names nothing of the project."""
    names = [("into", op.into), *(("closes", each) for each in op.closes)]
    found = [
        f"{op.id} names {role} {name!r}, which is no part of the project and no occurrence of one"
        for role, name in names
        if name is not None and facts.pns(name) is None
    ]
    if facts.pns(op.part) is None and op.part not in facts.subassemblies:
        found.insert(
            0, f"{op.id} names part {op.part!r}, which is no part, occurrence or subassembly of the project"
        )
    return found


def _retainer_issues(
    step: _Step, op: AssemblyOperation, ids: tuple[str, ...], steps: list[_Step]
) -> Iterator[Issue]:
    """One ``fail`` per ``retained_by`` id that names no step, or a step that can't retain the place: not a joining
    step of the place's build that comes later and, in a sub-build, before the build's unit is installed."""
    by_id = {each.ident: each for each in steps if each.ident is not None}
    install = _first_install(op.sub_build, steps)
    for ident in ids:
        other = by_id.get(ident)
        if other is None:
            message = f"retained_by of {op.id} names {ident}, which is no step of the assembly"
            yield _fail(step, "assembly.retained_by_unknown", message)
        elif other.operation is not None and not _retains(op, other.operation, install):
            message = (
                f"retained_by of {op.id} names {ident}, which isn't a later joining step of the place's build "
                "before its unit is installed"
            )
            yield _fail(step, "assembly.retained_by_not_joining", message)


def _first_install(build: str | None, steps: list[_Step]) -> int | None:
    """The sequence index of the first step that installs the unit ``build``, for a sub-build."""
    if build is None:
        return None
    return next(
        (
            each.operation.index
            for each in steps
            if each.operation is not None and each.operation.installs_unit and each.operation.part == build
        ),
        None,
    )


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
