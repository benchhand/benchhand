# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The one occurrence resolver that selection and change impact share (spec 013 FR-025, IR-068).

It is a thin layer over spec 006's `Inventory.resolve` and `Inventory.endpoint` (`record/rules/assembly.py`) and
walks no inventory of its own. An `@occurrence` reference, or a bare PN, maps to its occurrence and so to its
part; one that doesn't resolve is one `selection.occurrence_unresolved` finding that names the reference and the
inventory's reason. Every reader takes the resolved part, so a requirement on an occurrence, or on an interface
whose pair names occurrences, keeps its requirement. A refused inventory (one that may hold a guess, such as a
duplicate occurrence id, or a subassembly cycle) resolves nothing: its own findings come back, with the nesting
check's, and no part is mapped. An interface, requirement or preference id that two rows hold maps no part and
is one duplicate finding, whichever row comes first; each row's own unresolved occurrences are still reported.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass, field

from benchhand_contracts.models.record import common_schema, interfaces_schema, requirements_schema

from benchhand_core.record import documents
from benchhand_core.record.finding import Finding, error, pointer
from benchhand_core.record.model import Interfaces, Record, Requirements
from benchhand_core.record.rules import nesting
from benchhand_core.record.rules.assembly import Inventory, Occurrence, inventory

OCCURRENCE_UNRESOLVED = "selection.occurrence_unresolved"
REQUIREMENTS = documents.REQUIREMENTS.path
INTERFACES = documents.INTERFACES.path

Subject = common_schema.Subject1 | common_schema.Subject2 | common_schema.Subject3 | common_schema.Subject4


@dataclass(frozen=True)
class RequirementParts:
    """The parts each requirement and preference is on, by its id, in part-number order, and one finding on each
    reference that names no occurrence. A refused inventory maps nothing: every id has no part and the findings
    are the inventory's own. `unresolved` is the requirement ids whose parts are not all known: a subject, a
    visibility binding or a named interface's pair names no occurrence, two rows hold the id, or the inventory
    is refused."""

    parts: dict[str, tuple[str, ...]]
    findings: tuple[Finding, ...]
    unresolved: frozenset[str]


@dataclass(frozen=True)
class Placement:
    """The assembly inventory of a record and the findings that built it. A refused inventory always has at least
    one finding, so that a refusal is never silent."""

    inventory: Inventory
    findings: tuple[Finding, ...]

    def __post_init__(self) -> None:
        if self.inventory.refused and not self.findings:
            raise ValueError("a refused inventory has no finding")


def placement(record: Record) -> Placement:
    """The assembly inventory of `record`, with its own findings (a duplicate occurrence id, a part model frame
    it does not allow). Its `refused` flag says the inventory may hold a guess, so nothing resolves through it.
    A refused inventory also carries spec 006's nesting findings: a subassembly cycle is refused by the inventory
    but reported by the nesting check."""
    placed, findings = inventory(record.assembly, record.parts)
    if placed.refused:
        findings = [*findings, *nesting.check(record.assembly, placed)]
    return Placement(placed, tuple(findings))


def occurrence_of(
    placed: Placement, ref: str, where: str, *, path: str = REQUIREMENTS, pn: str | None = None
) -> Occurrence | tuple[Finding, ...]:
    """The occurrence `ref` names, or its findings. A refused inventory resolves nothing: its own findings come
    back and no occurrence. Otherwise a reference that names none is one finding at `where`, a JSON Pointer into
    the document at `path`. With `pn`, `ref` must be an occurrence of that part (a subject's PN and occurrence)."""
    if placed.inventory.refused:
        return placed.findings
    found = _lookup(placed.inventory, ref, where, path=path, pn=pn)
    return (found,) if isinstance(found, Finding) else found


def _lookup(
    placed: Inventory, ref: str, where: str, *, path: str = REQUIREMENTS, pn: str | None = None
) -> Occurrence | Finding:
    """The occurrence `ref` names in an inventory that is not refused, or its one finding. A caller has checked
    `refused`; this does not."""
    found = placed.resolve(ref) if pn is None else placed.endpoint(pn, ref)
    if isinstance(found, Occurrence):
        return found
    return error(OCCURRENCE_UNRESOLVED, path, found, pointer=where, subject=ref)


@dataclass
class _Context:
    """What one pass over the requirements resolves through: the inventory, each interface's parts and findings
    by id, and the interfaces a subject named (the findings of those, and only those, are reported, once)."""

    placed: Inventory
    interfaces: dict[str, tuple[set[str], list[Finding]]]
    named: set[str] = field(default_factory=set)


def _pair_parts(
    placed: Inventory, interface: interfaces_schema.Interface, index: int
) -> tuple[set[str], list[Finding]]:
    """The parts one interface row's `pair` resolves to, and a finding on each endpoint that names no occurrence."""
    parts: set[str] = set()
    findings: list[Finding] = []
    for position, ref in enumerate(interface.pair or []):
        at = pointer("interfaces", index, "pair", position)
        occurrence = _lookup(placed, ref.root, at, path=INTERFACES)
        if isinstance(occurrence, Finding):
            findings.append(occurrence)
        else:
            parts.add(occurrence.pn)
    return parts, findings


def _repeated_interface(interface: interfaces_schema.Interface, index: int) -> Finding:
    """The one finding on the second row of an interface id that two rows hold."""
    message = f"interface {interface.id} is defined more than once"
    at = pointer("interfaces", index, "id")
    return error(OCCURRENCE_UNRESOLVED, INTERFACES, message, pointer=at, subject=interface.id)


def _interface_parts(placed: Inventory, interfaces: Interfaces) -> dict[str, tuple[set[str], list[Finding]]]:
    """The parts of each interface's `pair`: each endpoint, a PN or an `@occurrence`, resolves to one occurrence.
    An id two rows hold maps no part and gives one finding, and each row's own unresolved endpoints are still
    reported: neither row is chosen by file order."""
    found: dict[str, tuple[set[str], list[Finding]]] = {}
    repeated: set[str] = set()
    for index, interface in enumerate(interfaces.interfaces):
        parts, problems = _pair_parts(placed, interface, index)
        if interface.id not in found:
            found[interface.id] = (parts, problems)
            continue
        findings = found[interface.id][1]
        if interface.id not in repeated:
            repeated.add(interface.id)
            findings.append(_repeated_interface(interface, index))
        findings.extend(problems)
        found[interface.id] = (set(), findings)
    return found


def _subject_part(placed: Inventory, subject: Subject, where: str) -> str | Finding | None:
    """The PN a subject is on: its own PN, checked against its occurrence when it names one; None for a subject
    with no PN (the product, an interface, an assembly operation)."""
    if subject.pn is None:
        return None
    if subject.occurrence is None:
        return subject.pn
    found = _lookup(placed, subject.occurrence, f"{where}/occurrence", pn=subject.pn)
    return found if isinstance(found, Finding) else found.pn


def _subjects_parts(
    context: _Context, subjects: Sequence[Subject] | None, where: tuple[str | int, ...]
) -> tuple[set[str], list[Finding]]:
    """The parts of the subjects: each one's PN, and the parts of the interface it names."""
    parts: set[str] = set()
    findings: list[Finding] = []
    for index, subject in enumerate(subjects or []):
        found = _subject_part(context.placed, subject, pointer(*where, "subjects", index))
        if isinstance(found, Finding):
            findings.append(found)
        elif found is not None:
            parts.add(found)
        if subject.interface in context.interfaces:
            context.named.add(subject.interface)
            parts |= context.interfaces[subject.interface][0]
    return parts, findings


def _visibility_parts(
    placed: Inventory, requirement: requirements_schema.Requirement, where: tuple[str | int, ...]
) -> tuple[set[str], list[Finding]]:
    """The parts of a requirement's visibility bindings: each window and target part reference resolves to one
    occurrence."""
    parts: set[str] = set()
    findings: list[Finding] = []
    for index, binding in enumerate(requirement.visibility or []):
        for side in ("window", "targets"):
            for position, part in enumerate(getattr(binding, side)):
                at = pointer(*where, "visibility", index, side, position)
                found = _lookup(placed, part.root, at)
                if isinstance(found, Finding):
                    findings.append(found)
                else:
                    parts.add(found.pn)
    return parts, findings


def _repeated_ids(requirements: Requirements) -> dict[str, Finding]:
    """One `requirements.duplicate` finding, on the second row, for each preference or requirement id that two
    rows hold. The code and message are those of spec 006's check."""
    rows = [("preferences", number, item.id) for number, item in enumerate(requirements.preferences or [])]
    rows += [("requirements", number, item.id) for number, item in enumerate(requirements.requirements)]
    first: dict[str, str] = {}
    repeated: dict[str, Finding] = {}
    for kind, number, identifier in rows:
        if identifier in first and identifier not in repeated:
            message = f"{identifier} is also the id of {first[identifier]}"
            at = pointer(kind, number, "id")
            repeated[identifier] = error(
                "requirements.duplicate", REQUIREMENTS, message, pointer=at, subject=identifier
            )
        first.setdefault(identifier, f"{kind}/{number}")
    return repeated


def _interface_unresolved(context: _Context, subjects: Sequence[Subject] | None) -> bool:
    """Whether an interface a subject names has an endpoint that names no occurrence, or an id two rows hold."""
    return any(context.interfaces.get(subject.interface or "", (set(), []))[1] for subject in subjects or [])


def _parts_of_requirement(
    context: _Context, requirement: requirements_schema.Requirement, number: int
) -> tuple[tuple[str, ...], list[Finding], bool]:
    """The parts of requirement ``number``, its problems, and whether any reference of it, or of an interface it
    names, is unresolved."""
    where = ("requirements", number)
    on, problems = _subjects_parts(context, requirement.subjects, where)
    seen, more = _visibility_parts(context.placed, requirement, where)
    unresolved = bool(problems or more or _interface_unresolved(context, requirement.subjects))
    return tuple(sorted(on | seen)), problems + more, unresolved


def _refused_parts(requirements: Requirements, placed: Placement) -> RequirementParts:
    """A refused inventory maps no part: each row maps to none, every requirement is unresolved, and the
    findings are the inventory's own."""
    ids = [preference.id for preference in requirements.preferences or []]
    ids += [requirement.id for requirement in requirements.requirements]
    every = {requirement.id for requirement in requirements.requirements}
    return RequirementParts({identifier: () for identifier in ids}, placed.findings, frozenset(every))


def requirement_parts(
    requirements: Requirements, interfaces: Interfaces, placed: Placement
) -> RequirementParts:
    """Each requirement's and preference's parts: every PN a subject names, with the occurrence a subject names
    checked to be of that PN, the parts of an interface a subject names, and every part a visibility binding's
    `@occurrence` or PN resolves to. A refused inventory maps no part: its own findings are returned. An id two
    rows hold maps no part and gives one finding, and each row's own unresolved references are still reported;
    neither row is chosen by file order."""
    if placed.inventory.refused:
        return _refused_parts(requirements, placed)
    repeated = _repeated_ids(requirements)
    context = _Context(placed.inventory, _interface_parts(placed.inventory, interfaces))
    parts: dict[str, tuple[str, ...]] = {identifier: () for identifier in repeated}
    findings: list[Finding] = []
    unresolved = {requirement.id for requirement in requirements.requirements if requirement.id in repeated}
    for number, preference in enumerate(requirements.preferences or []):
        on, problems = _subjects_parts(context, preference.subjects, ("preferences", number))
        if preference.id not in repeated:
            parts[preference.id] = tuple(sorted(on))
        findings.extend(problems)
    for number, requirement in enumerate(requirements.requirements):
        on, problems, open_references = _parts_of_requirement(context, requirement, number)
        if requirement.id not in repeated:
            parts[requirement.id] = on
        if open_references:
            unresolved.add(requirement.id)
        findings.extend(problems)
    for named in sorted(context.named):
        findings.extend(context.interfaces[named][1])
    return RequirementParts(parts, (*findings, *repeated.values()), frozenset(unresolved))
