# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""Assembly steps: the findings that validate gives for the order check (see `record.rules.assembly_steps`)."""

from __future__ import annotations

import types
from collections.abc import Mapping
from typing import Any

from benchhand_core.record.finding import Finding, error, pointer
from benchhand_core.record.rules.assembly import Inventory
from benchhand_core.record.rules.steps.build_rules import (
    BENCH_MISPLACED,
    BENCH_SUBASSEMBLY_UNKNOWN,
    EXISTING_BASE,
    EXISTING_INSTALLED,
    EXISTING_MEMBER,
    EXISTING_OPERATED,
    PLACE_INTERFACE_END,
    PLACE_INTERFACE_UNKNOWN,
    PLACE_UNRETAINED,
    RETAINED_BY_NOT_JOINING,
    RETAINED_BY_UNKNOWN,
    RETAINED_PART_ABSENT,
    STEP_REFERENCE,
    SUB_BUILD_BASE_ABSENT,
    SUB_BUILD_BASE_REMOVED,
    SUB_BUILD_JOINT_END,
    SUB_BUILD_NESTED,
    SUB_BUILD_NOT_INSTALLED,
    SUB_BUILD_PART_KIND,
    SUB_BUILD_SHARED,
    SUB_BUILD_UNFINISHED,
    SUB_BUILD_UNKNOWN,
)
from benchhand_core.record.rules.steps.model import (
    ASSEMBLY,
    CURE_UNSOURCED,
    HOLD_SHORT,
    Operations,
    OperationsError,
    OrderReport,
)
from benchhand_core.record.rules.steps.normalize import normalize
from benchhand_core.record.rules.steps.order import check_order
from benchhand_core.record.rules.steps.sequence import BuildFacts

# --------------------------------------------------------------------------- validate

# The validate message and action of each pin rule: fixed text, as the OrderReport's text quotes step ids and
# parts. The step is the finding's subject and its pointer.
VALIDATE_TEXT = types.MappingProxyType(
    {
        "assembly.predecessor_unknown": (
            "a predecessor of the step names no operation",
            "name an existing operation as the predecessor, or remove it",
        ),
        "assembly.order_impossible": (
            "the step comes before one of its predecessors in the sequence",
            "move the step after its predecessors, or correct its predecessors",
        ),
        "assembly.closed_before_install": (
            "the step reaches a part that an earlier step's closes encloses",
            "install the part before the step that encloses it, or give it an access path that step doesn't close",
        ),
        "assembly.into_absent": (
            "the step's receiving part isn't in place at this step",
            "install the receiving part before the step",
        ),
        "assembly.installed_twice": (
            "the step installs an occurrence that is already in place",
            "remove the duplicate step, or disassemble the occurrence first",
        ),
        "assembly.part_absent": (
            "the step needs a part that isn't in place at this step",
            "install the part before the step",
        ),
        HOLD_SHORT: (
            "the hold is shorter than its datasheet cure time, or can't be shown to last it",
            "hold for the datasheet cure time, or choose an adhesive whose datasheet cure time fits the hold",
        ),
        STEP_REFERENCE: (
            "the step names a part, a receiver or a closed part that resolves to no single occurrence of the assembly",
            "name an occurrence by its @id, or a PN the assembly places exactly once",
        ),
        PLACE_UNRETAINED: (
            "the place step names no step that retains what it places",
            "list the joining steps that retain it in retained_by, or record retained_by as unknown with a reason",
        ),
        RETAINED_BY_UNKNOWN: (
            "a retained_by id of the place step names no step",
            "name the id of the joining step that retains the part",
        ),
        RETAINED_BY_NOT_JOINING: (
            "a retained_by id of the place step names no later joining step of its build before its unit is installed",
            "name a joining step of the same build that comes later, and before the build's unit is installed",
        ),
        RETAINED_PART_ABSENT: (
            "a retained_by id of the place step names a step that comes once a step has removed the part it placed",
            "name a joining step that comes while the placed part is still in place, before any step removes it",
        ),
        PLACE_INTERFACE_END: (
            "the interface the place step cites doesn't have the placed part at either end",
            "cite the interface between the placed part and its receiver, or correct the interface's ends",
        ),
        PLACE_INTERFACE_UNKNOWN: (
            "the interface the place step cites isn't in the record's interfaces",
            "cite the id of the interface between the placed part and its receiver, or add that interface",
        ),
    }
)


# The build and existing-equipment rules, whose OrderReport text already names no record value.
VALUE_FREE = frozenset(
    (
        BENCH_MISPLACED,
        BENCH_SUBASSEMBLY_UNKNOWN,
        SUB_BUILD_UNKNOWN,
        SUB_BUILD_UNFINISHED,
        SUB_BUILD_SHARED,
        SUB_BUILD_NOT_INSTALLED,
        SUB_BUILD_NESTED,
        SUB_BUILD_PART_KIND,
        SUB_BUILD_JOINT_END,
        SUB_BUILD_BASE_ABSENT,
        SUB_BUILD_BASE_REMOVED,
        EXISTING_BASE,
        EXISTING_MEMBER,
        EXISTING_INSTALLED,
        EXISTING_OPERATED,
        CURE_UNSOURCED,
    )
)


UNLISTED_TEXT = ("the step breaks an assembly order rule", "correct the step against the declared sequence")


NEVER_INSTALLED = "assembly.never_installed"


# A sub-build's floating occurrence in validate: fixed text, the sub-build the finding's subject only.
SUB_BUILD_FLOATING = (
    "an occurrence of the sub-build is neither its base nor installed by any of its steps, so it floats beside the base",
    "add the sub-build step that installs the occurrence, or remove the occurrence from the sub-build's subassembly",
)


def _step_finding(step: str, code: str, text: tuple[str, str], position: Mapping[str, int]) -> Finding:
    """The producer finding of an order rule about the step `step`: fixed text, at the step's pointer."""
    message, action = text
    return error(
        code, ASSEMBLY, message, pointer=pointer("operations", position[step]), subject=step, action=action
    )


def _validate_text(item: Mapping[str, Any]) -> tuple[str, str]:
    """The message and action validate gives a producer finding: fixed text, never a record value."""
    code = item["code"]
    if code in VALUE_FREE:
        return item["measured"]["text"], item["remedy"]
    return VALIDATE_TEXT.get(code, UNLISTED_TEXT)


def _explicit_entries(assembly: Mapping[str, Any]) -> dict[str, str]:
    """The pointer of each explicit occurrence id's first entry under `occurrences`, as role_checks points."""
    entries: dict[str, str] = {}
    for index, raw in enumerate(assembly.get("occurrences") or []):
        if isinstance(raw, Mapping) and isinstance(raw.get("id"), str):
            entries.setdefault(raw["id"], pointer("occurrences", index))
    return entries


def _implicit_entries(assembly: Mapping[str, Any]) -> dict[str, str]:
    """The pointer of each part number's first entry in a subassembly's `parts` list, in record order: the entry
    of the implicit occurrence the inventory makes of it."""
    entries: dict[str, str] = {}
    for index, raw in enumerate(assembly.get("subassemblies") or []):
        parts = raw.get("parts") if isinstance(raw, Mapping) else None
        for position, pn in enumerate(parts or []):
            if isinstance(pn, str):
                entries.setdefault(pn, pointer("subassemblies", index, "parts", position))
    return entries


def _member_pointer(
    ident: str, inventory: Inventory | None, explicit: Mapping[str, str], implicit: Mapping[str, str]
) -> str | None:
    """The pointer of the entry that declares occurrence `ident`, or None when none is found."""
    occurrence = inventory.occurrences.get(ident) if inventory is not None else None
    if occurrence is None:
        return None
    return (explicit if occurrence.explicit else implicit).get(ident)


def _floating_findings(
    assembly: Mapping[str, Any], operations: Operations, report: OrderReport, inventory: Inventory | None
) -> list[Finding]:
    """One `assembly.never_installed` per floating member of a sub-build (FR-023), sub-build in build order and
    member in record order: the sub-build is the subject, and the pointer is the member's own entry, under
    `occurrences` for an explicit occurrence or in a subassembly's `parts` list for an implicit one. A member with
    no entry found falls back to the `sub_build` key of its sub-build's first step in record order, where the
    sub-build starts, so it still gets its finding."""
    first: dict[str, int] = {}
    for op in operations.items:
        if op.sub_build is not None:
            first.setdefault(op.sub_build, op.index)
    explicit, implicit = _explicit_entries(assembly), _implicit_entries(assembly)
    message, action = SUB_BUILD_FLOATING
    return [
        error(
            NEVER_INSTALLED,
            ASSEMBLY,
            message,
            pointer=_member_pointer(ident, inventory, explicit, implicit)
            or pointer("operations", first[key], "sub_build"),
            subject=key,
            action=action,
        )
        for key, members in report.floating_builds.items()
        for ident in members
    ]


def validator_findings(
    assembly: Mapping[str, Any], inventory: Inventory | None, facts: BuildFacts | None = None
) -> list[Finding]:
    """The order findings validate gives: one error per producer finding about a step, and one
    `assembly.step_reference` per step whose references a usable inventory can't resolve, each at assembly.yaml
    and that step's pointer with fixed text; then one `assembly.never_installed` per floating member of a
    sub-build, the sub-build its subject and the member's entry its pointer; or one error when the steps cannot be normalized. The main build's
    `assembly.never_installed` findings stay in the OrderReport: as at the pin, they reach the user through a
    producer packet and the evidence assessment (NeverInstalledPacketTests). `facts` decides the bench rules."""
    try:
        operations = normalize(assembly)
    except OperationsError as problem:
        return [error(problem.code, ASSEMBLY, str(problem), subject=problem.subject)]
    position = {op.id: op.index for op in operations.items}
    try:
        report = check_order(operations, inventory, facts)
    except OperationsError as problem:  # the walk's states past MAX_STEP_STATE
        return [error(problem.code, ASSEMBLY, str(problem))]
    steps = [
        _step_finding(step, item["code"], _validate_text(item), position)
        for item in report.findings
        if (step := item["subject"].get("assembly_operation")) in position
    ]
    steps += [
        _step_finding(step, STEP_REFERENCE, VALIDATE_TEXT[STEP_REFERENCE], position)
        for step in report.unresolved
        if step in position
    ]
    steps.sort(key=lambda finding: position[finding.subject or ""])
    return [*steps, *_floating_findings(assembly, operations, report, inventory)]
