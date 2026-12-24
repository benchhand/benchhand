# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""Assembly steps: declared interference, the place steps' retention and the tool envelopes (see `record.rules.assembly_steps`)."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any, Literal

from benchhand_contracts.models.record.assembly_schema import Role

from benchhand_core.record.finding import Finding, error, pointer
from benchhand_core.record.rules.assembly import (
    ComposedPlacement,
    Inventory,
    Occurrence,
)
from benchhand_core.record.rules.steps.build_rules import _Context, _context
from benchhand_core.record.rules.steps.model import (
    ASSEMBLY,
    AssemblyOperation,
    AssemblyState,
    OperationsError,
    StepState,
    Tool,
    unit_base,
)
from benchhand_core.record.rules.steps.normalize import normalize
from benchhand_core.record.rules.steps.sequence import BuildFacts, sequence
from benchhand_core.record.rules.steps.step_rules import accepts_retainer

# --------------------------------------------------------------------------- declared interference (FR-030)


@dataclass(frozen=True)
class DeclaredInterference:
    """One pair of occurrences a `heat_set` step declares interference between: the step's part and its receiver, as
    occurrence ids.

    The Phase 4 interference check (spec 31) reads these pairs beside the interface fits (RULE-39): a placed part's
    fit comes from the interface the step cites, and the step declares only that this pair interferes."""

    step: str
    part: str
    into: str


def _interference_pair(
    step: StepState, state: AssemblyState, inventory: Inventory
) -> DeclaredInterference | None:
    """The pair a `heat_set` step declares, or None when its part or receiver isn't exactly one occurrence."""
    op = step.operation
    if op.kind != "heat_set" or step.into is None or op.id in state.unresolved:
        return None
    part = unit_base(state, step.part) if op.names_unit else step.part
    if part is None or part not in inventory.occurrences or step.into not in inventory.occurrences:
        return None
    if op.names_unit and part not in state.builds[step.part].moved:
        return None
    return DeclaredInterference(op.id, part, step.into)


def declared_interference(
    assembly: Mapping[str, Any], inventory: Inventory, facts: BuildFacts | None = None
) -> tuple[DeclaredInterference, ...]:
    """The occurrence pairs whose interference the steps declare, in step order (spec 006 FR-030): each `heat_set`
    step's `part` and `into`. A sub-build id as the part stands for its unit's base occurrence (the unit's `Build.base`).
    `place`, `bench`, `hold`, `fasten` and every other kind declare none: a placed part's fit comes from the interface
    it cites.

    Fails closed. A refused or over-budget inventory gives none, and so do steps that can't be normalized. A
    `heat_set` whose part or `into` doesn't resolve to exactly one occurrence gives no pair, never a guessed one; validate
    blocks that step already: `assembly.step_reference` for a reference that names no single occurrence, and
    `assembly.sub_build_unknown` for a sub-build id that names no sub-build. A unit with no base occurrence in the
    inventory gives no pair either; its bench step's `assembly.bench_misplaced` blocks the one case a record can state.
    A unit whose base isn't among the occurrences its first install moved gives none either (an earlier step of the
    sub-build disassembled the base): validate blocks it with `assembly.sub_build_base_absent` at the installing step.
    `facts` gives the existing occurrences, as validate gives them to `sequence`: an existing base is never moved, so
    its unit gives no pair, and validate blocks it with `existing.base`.
    The Phase 4 interference check (spec 31) reads the pairs beside the interface fits (RULE-39)."""
    if inventory.refused:
        return ()
    try:
        state = sequence(normalize(assembly), inventory, facts.existing if facts is not None else frozenset())
    except OperationsError:
        return ()
    pairs = (_interference_pair(step, state, inventory) for step in state.steps)
    return tuple(pair for pair in pairs if pair is not None)


# --------------------------------------------------------------------------- place steps' retention (FR-020)

EXEMPT_ROLES = frozenset((Role.context, Role.tooling, Role.kit))


@dataclass(frozen=True)
class Placement:
    """What FR-020 reads of one `place` step. `retained_by` is the step's own statement: its ids, an open fact or
    None. `retainers` are the ids among them that FR-018 accepts. `held` is the occurrence the step holds in place: its
    part, or a unit's base. `role` is that occurrence's resolved role, None for a unit or when roles weren't given."""

    retained_by: tuple[str, ...] | Mapping[str, Any] | None
    retainers: tuple[str, ...]
    held: str | None
    role: Role | None

    @property
    def exempt(self) -> bool:
        """Whether the step is an exempt placement: no retainer stated, and a context, tooling or kit part."""
        return self.retained_by is None and self.role in EXEMPT_ROLES


def _placement(step: StepState, context: _Context, state: AssemblyState) -> Placement:
    op = step.operation
    ids = op.retained_by if isinstance(op.retained_by, tuple) else ()
    accepted = tuple(
        ident
        for ident in ids
        if (retainer := context.steps_by_id.get(ident)) is not None
        and accepts_retainer(step, retainer, context)
    )
    held = unit_base(state, step.part) if op.names_unit else step.part
    facts = context.facts
    role = None if facts is None or op.names_unit else facts.roles.get(step.part)
    return Placement(op.retained_by, accepted, held, role)


def placements(
    assembly: Mapping[str, Any], inventory: Inventory, facts: BuildFacts | None = None
) -> Mapping[str, Placement]:
    """Each `place` step id -> its Placement (spec 006 FR-020), as the build state resolves it. `facts` gives the
    roles and the existing occurrences, as validate gives them to `sequence`.

    Fails closed: a refused or over-budget inventory, steps that can't be normalized, and a place step whose
    references don't resolve give no entry, so no retainer is accepted and no part is held."""
    if inventory.refused:
        return {}
    try:
        operations = normalize(assembly)
        state = sequence(operations, inventory, facts.existing if facts is not None else frozenset())
    except OperationsError:
        return {}
    context = _context(operations, state, facts)
    return {
        step.operation.id: _placement(step, context, state)
        for step in state.steps
        if step.operation.kind == "place" and _holds_something(step, state, inventory)
    }


def _holds_something(step: StepState, state: AssemblyState, inventory: Inventory) -> bool:
    """Whether a place step resolves and, when it places a unit, the unit's base is an inventoried occurrence: a
    place naming a sub-build that doesn't exist holds nothing, so it gets no entry (FR-021)."""
    op = step.operation
    if op.id in state.unresolved:
        return False
    return not op.names_unit or unit_base(state, step.part) in inventory.occurrences


# --------------------------------------------------------------------------- tool envelopes (FR-053, FR-054)

ENVELOPE_PART_UNKNOWN = "assembly.envelope_part_unknown"


ENVELOPE_CONFLICT = "assembly.envelope_conflict"


Unplaced = Literal["incomplete_ancestry", "unresolved_part", "ambiguous_part", "unknown_unit"]


@dataclass(frozen=True)
class EnvelopePlacement:
    """One `tool_access` entry's envelope placement: the step and the entry's index in that step's `tool_access`,
    the operated occurrence's id, and its composed placement (outermost first; an empty chain is the identity).
    `placement` is None, and `unplaced` says why, when the entry can't be placed: None means unknown, never the
    identity. `occurrence` is empty then, unless the occurrence is known (an incomplete ancestry)."""

    step: str
    entry: int
    tool: str
    occurrence: str
    placement: ComposedPlacement | None
    unplaced: Unplaced | None = None


def _envelope_entry_findings(op: AssemblyOperation, inventory: Inventory) -> list[Finding]:
    """FR-053 on one step: each `tool_access` entry that cites a part the record doesn't hold, or both an
    `envelope` and an `envelope_part`. Fixed text: the part number and the tool name stay out of it."""
    found: list[Finding] = []
    for number, tool in enumerate(tool for tool in op.tools if tool.declared):
        if tool.envelope_part is not None and tool.envelope_part not in inventory.part_numbers:
            at = pointer("operations", op.index, "tool_access", number, "envelope_part")
            message = "the tool_access entry's envelope_part names no part of the record"
            action = "name a part number the record holds, or use envelope"
            found.append(
                error(ENVELOPE_PART_UNKNOWN, ASSEMBLY, message, pointer=at, subject=op.id, action=action)
            )
        if tool.envelope_part is not None and tool.envelope is not None:
            at = pointer("operations", op.index, "tool_access", number)
            message = "the tool_access entry has both envelope and envelope_part"
            action = "keep one of envelope and envelope_part"
            found.append(
                error(ENVELOPE_CONFLICT, ASSEMBLY, message, pointer=at, subject=op.id, action=action)
            )
    return found


def envelope_findings(assembly: Mapping[str, Any], inventory: Inventory) -> list[Finding]:
    """`assembly.envelope_part_unknown` and `assembly.envelope_conflict` (FR-053), in step order. Steps that can't
    be normalized, or an inventory past the size budget, give none here: `validator_findings` reports them."""
    if inventory.too_large:
        return []
    try:
        operations = normalize(assembly)
    except OperationsError:
        return []
    return [found for op in operations.items for found in _envelope_entry_findings(op, inventory)]


def _operated(op: AssemblyOperation, state: AssemblyState, inventory: Inventory) -> Occurrence | Unplaced:
    """The occurrence the step operates (FR-054); else why none.

    A step that installs a unit operates the unit's base as `_unit_base` resolves it: a bench part that is a bare id
    such as `mag-a` gives no base. Any other part is an occurrence reference."""
    if op.installs_unit:
        if op.part not in state.builds:
            return "unknown_unit"
        base_id = unit_base(state, op.part)
        base = None if base_id is None else inventory.occurrences.get(base_id)
        return "unresolved_part" if base is None else base
    found = inventory.resolve(op.part)
    if isinstance(found, Occurrence):
        return found
    several = not op.part.startswith("@") and len(inventory.of(op.part)) > 1
    return "ambiguous_part" if several else "unresolved_part"


def _placed_entry(
    op: AssemblyOperation, number: int, tool: Tool, operated: Occurrence | Unplaced, inventory: Inventory
) -> EnvelopePlacement:
    if isinstance(operated, str):
        return EnvelopePlacement(op.id, number, tool.name, "", None, operated)
    chain = inventory.placements.get(operated.id)
    if chain is None or operated.id in inventory.incomplete_ancestry:
        return EnvelopePlacement(op.id, number, tool.name, operated.id, None, "incomplete_ancestry")
    return EnvelopePlacement(op.id, number, tool.name, operated.id, chain)


def envelope_placements(assembly: Mapping[str, Any], inventory: Inventory) -> tuple[EnvelopePlacement, ...]:
    """Each `tool_access` entry's operated occurrence and its placement in the assembly frame (FR-054).

    Frame contract. A tool envelope's geometry is in the model frame of the step's operated part, its `part` or a
    sub-build's base occurrence, at the engaged pose; a project-part envelope (`envelope_part`) is that part's
    geometry in its own model frame, placed the same way. The engaged pose is where the geometry is authored
    relative to the operated part, so it adds no transform. The placement returned is exactly the operated
    occurrence's composed placement (FR-012) at its installed pose, taken from the inventory unchanged: a step's
    `path` offsets and its `approach` (in the receiving part's model frame, as `direction` is) don't change it.
    This function only returns it; the Phase 4 access check applies it to the geometry.

    Fail closed: a refused inventory, or one past the size budget, gives no entries (`()`); so do steps that can't
    be normalized; validate blocks those. Otherwise every declared `tool_access` entry comes back exactly once, and
    `placement` None means unknown for any consumer, with `unplaced` the reason: `incomplete_ancestry` (a
    subassembly above the operated occurrence names a missing parent, so its chain is partial), `unresolved_part`,
    `ambiguous_part` (a bare PN placed several times) or `unknown_unit` (a sub-build id no step builds). An
    unknown unit fails `assembly.sub_build_unknown`. The part-number and occurrence cases usually fail
    `assembly.step_reference`; where a kind has its own part rule, that rule reports instead, as
    `assembly.sub_build_part_kind` does for an `adjust` whose part names nothing and for a unit whose bench part is a
    bare id."""
    if inventory.refused:
        return ()
    try:
        operations = normalize(assembly)
        state = sequence(operations, inventory)
    except OperationsError:
        return ()
    found: list[EnvelopePlacement] = []
    for op in operations.items:
        declared = [tool for tool in op.tools if tool.declared]
        operated = _operated(op, state, inventory) if declared else "unresolved_part"
        found += (_placed_entry(op, n, tool, operated, inventory) for n, tool in enumerate(declared))
    return tuple(found)
