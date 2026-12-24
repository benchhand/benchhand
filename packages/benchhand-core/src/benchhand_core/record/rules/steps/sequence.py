# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""Assembly steps: the sequence, the build state before each step and the build facts (see `record.rules.assembly_steps`)."""

from __future__ import annotations

import types
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field

from benchhand_contracts.models.record.assembly_schema import Role
from benchhand_contracts.models.record.part_schema import MakeBuy

from benchhand_core.record.model import Assembly, Interfaces, Part
from benchhand_core.record.rules.assembly import (
    TOO_LARGE,
    Inventory,
    Occurrence,
)
from benchhand_core.record.rules.roles import resolve_occurrences
from benchhand_core.record.rules.steps.model import (
    ASSEMBLY,
    AssemblyOperation,
    AssemblyState,
    Build,
    Operations,
    OperationsError,
    Present,
    Resolved,
    StepState,
)
from benchhand_core.record.rules.steps.normalize import _inventory_within_budget


def resolve_reference(inventory: Inventory, ref: str) -> Occurrence | str:
    """The occurrence `ref` names (`@id`, or a PN placed once), or the pin's reason it names none, which lists
    the occurrences it could have named (assembly_data.py:130-146 at 412b5d9)."""
    found = inventory.resolve(ref)
    if isinstance(found, Occurrence) or inventory.too_large:
        return found
    occurrences = list(inventory.occurrences.values())
    if ref.startswith("@"):
        known = ", ".join(o.ref for o in occurrences if o.explicit) or "none"
        return f"{ref} names no occurrence; explicit occurrences: {known}"
    placed = inventory.of(ref)
    if not placed:
        return f"{ref} names no occurrence; occurrences: {', '.join(o.ref for o in occurrences)}"
    refs = ", ".join(o.ref for o in placed)
    return f"{ref} is ambiguous: it is placed {len(placed)} times; name one of {refs}"


def _resolved(
    operations: Operations, inventory: Inventory | None, unresolved: dict[str, str], unplaced: set[str]
) -> list[Resolved]:
    """Each step with its part, receiver and closed parts as occurrence ids; a reference the inventory cannot
    resolve stands for itself, and its step's reason is kept in `unresolved`, and a step whose part is such a
    reference in `unplaced`."""

    def resolve(ref: str, op: AssemblyOperation) -> str:
        if inventory is None:
            return ref
        found = resolve_reference(inventory, ref)
        if isinstance(found, Occurrence):
            return found.id
        unresolved.setdefault(op.id, found)
        return ref

    def part(op: AssemblyOperation) -> str:
        if op.names_unit or inventory is None:
            return op.part
        found = resolve_reference(inventory, op.part)
        if isinstance(found, Occurrence):
            return found.id
        unresolved.setdefault(op.id, found)
        unplaced.add(op.id)
        return op.part

    return [
        (
            op,
            part(op),
            None if op.into is None else resolve(op.into, op),
            tuple(resolve(ref, op) for ref in op.closes),
        )
        for op in operations.items
    ]


def _refs(op: AssemblyOperation, part: str, into: str | None, closes: tuple[str, ...]) -> tuple[str, ...]:
    """The occurrence references a step names: its part (not a unit's id), its receiver and what it closes."""
    head = () if op.names_unit else (part,)
    return tuple(ref for ref in (*head, into, *closes) if ref is not None)


def _claimed(op: AssemblyOperation, part: str, into: str | None, closes: tuple[str, ...]) -> tuple[str, ...]:
    """What a step claims for its build (#334 `_claimed`): every occurrence it names in a sub-build, the part it
    installs in the main build."""
    if op.sub_build is not None:
        return _refs(op, part, into, closes)
    return (part,) if op.installs and not op.names_unit else ()


def _groups(inventory: Inventory | None, keys: Sequence[str]) -> dict[str, list[str]]:
    """Each sub-build key that is a subassembly id -> that subassembly's occurrences, in inventory order."""
    wanted = set(keys)
    groups: dict[str, list[str]] = {}
    for ident, subassembly in (inventory.subassembly_of if inventory is not None else {}).items():
        if subassembly in wanted:
            groups.setdefault(subassembly, []).append(ident)
    return groups


def _claims(
    resolved: list[Resolved],
    groups: Mapping[str, list[str]],
    inventory: Inventory | None,
    existing: frozenset[str] = frozenset(),
) -> dict[str, tuple[str | None, ...]]:
    """Each occurrence -> the builds that claim it, in claim order (#334 `_claims`). With an inventory, a
    reference that names no occurrence claims nothing: its step stays unknown, and validate refuses it. An existing
    occurrence is no build's (FR-007): a sub-build step that names one gives `existing.sub_build_member`."""
    claims: dict[str, dict[str | None, None]] = {}

    def claim(ref: str, key: str | None) -> None:
        # An insertion-ordered set: a repeat claim keeps its first place.
        claims.setdefault(ref, {})[key] = None

    for key, occurrences in groups.items():
        for ident in occurrences:
            claim(ident, key)
    for op, part, into, closes in resolved:
        for ref in _claimed(op, part, into, closes):
            claim(ref, op.sub_build)
    known = inventory.occurrences if inventory is not None else None
    return {
        ref: tuple(owners)
        for ref, owners in claims.items()
        if (known is None or ref in known) and ref not in existing
    }


def _members(
    claims: Mapping[str, tuple[str | None, ...]], keys: Sequence[str]
) -> dict[str | None, frozenset[str]]:
    """Each sub-build -> the occurrences it owns, in one pass over the claims."""
    owned: dict[str, set[str]] = {key: set() for key in keys}
    for ref, owners in claims.items():
        for key in owners:
            if key is not None:
                owned[key].add(ref)
    return {key: frozenset(refs) for key, refs in owned.items()}


@dataclass
class _Owned:
    """One build's own steps, its bench steps, the occurrences they name in order, and those they install; filled
    by `_by_build` in one pass over the steps."""

    steps: list[Resolved] = field(default_factory=list)
    benches: list[Resolved] = field(default_factory=list)
    named: list[str] = field(default_factory=list)
    installed: set[str] = field(default_factory=set)


def _by_build(resolved: list[Resolved]) -> dict[str | None, _Owned]:
    """The main build (None), then each sub-build in the order its first step comes, with its own steps."""
    owned: dict[str | None, _Owned] = {None: _Owned()}
    for item in resolved:
        op, part, into, closes = item
        mine = owned.setdefault(op.sub_build, _Owned())
        mine.steps.append(item)
        if op.kind == "bench":
            mine.benches.append(item)
        mine.named.extend(_refs(op, part, into, closes))
        if op.installs and not op.names_unit:
            mine.installed.add(part)
    for mine in owned.values():
        mine.named[:] = dict.fromkeys(mine.named)
    return owned


def _main_base(
    owned: Mapping[str | None, _Owned],
    members: frozenset[str],
    inventory: Inventory | None,
    existing: frozenset[str],
) -> tuple[Present, str | None, frozenset[str]]:
    """The main build's starting occurrences, its base and the rest that float: the pin's rule over its own steps
    (assembly_operations.py:400 at 412b5d9, FR-022). With an inventory every occurrence no sub-build owns counts;
    without one, every reference no sub-build claims. An existing occurrence starts in place even when a step places
    it, and is never the base nor floats (FR-007, #334). An occurrence the inventory holds in no build (`unbuilt`)
    never starts in place, so it is never the base, and floats unless a main-build step installs it."""
    main = owned[None]
    if inventory is not None:
        everyone = set(inventory.occurrences)
    else:
        everyone = {ref for mine in owned.values() for ref in mine.named}
    unbuilt = (
        inventory.unbuilt - members - main.installed - existing if inventory is not None else frozenset()
    )
    uninstalled = frozenset(everyone - members - main.installed - existing - unbuilt)
    if inventory is None:
        return Present(uninstalled, existing), None, frozenset()
    # The record names no base. The first uninstalled occurrence the build names is the base, or the first
    # occurrence of the inventory when it names none (an empty known sequence). The rest float.
    ground = next((ref for ref in (*main.named, *inventory.occurrences) if ref in uninstalled), None)
    return Present(uninstalled, existing), ground, frozenset(uninstalled - {ground}) | unbuilt


def _sub_base(mine: _Owned, members: frozenset[str], group: Sequence[str]) -> str | None:
    """A sub-build's base: its first bench step's part (FR-021), else #334's inference, the first uninstalled
    occurrence it names, then its subassembly's, then its other members. A bench part that names no occurrence
    stands for itself, and the bench step fails `assembly.bench_misplaced`."""
    if mine.benches:
        return mine.benches[0][1]
    starting = members - mine.installed
    return next((ref for ref in (*mine.named, *group, *sorted(members)) if ref in starting), None)


MAX_STEP_STATE = 1_000_000


"""The occurrence and closure references the per-step snapshots of one order walk may hold in total (CWE-400). A
step that changes nothing shares the snapshot before it, so only a step after a change adds one. The caps on
occurrences and steps alone still let a walk keep millions; past this bound the walk stops with
`assembly.too_large` before it makes the snapshot that would pass it."""


@dataclass
class _Run:
    """The walk's state of every build: its own occurrences in place and the existing ones it removed, beside the
    one shared view of the existing ones (`Present`); what is enclosed; each unit's installing steps; and what each
    unit's first install moved into its receiving build. `taken` holds each build's last snapshot until the build
    changes, and `retained` the references every snapshot taken holds."""

    own: dict[str | None, set[str]]
    removed: dict[str | None, set[str]]
    closed: dict[str | None, dict[str, str]]
    existing: frozenset[str]
    units: dict[str, list[str]] = field(default_factory=dict)
    moved: dict[str, frozenset[str]] = field(default_factory=dict)
    taken: dict[str | None, tuple[Present, Mapping[str, str]]] = field(default_factory=dict)
    retained: int = 0

    def present(self, key: str | None) -> Present:
        """A snapshot of the build's occurrences in place: its own and its removals are copied, never the existing."""
        return Present(self.own[key], self.existing, frozenset(self.removed[key]))

    def snapshot(self, key: str | None) -> tuple[Present, Mapping[str, str]]:
        """The build's occurrences in place and its closures, shared with the last snapshot while the build hasn't
        changed since. OperationsError `assembly.too_large` when a new one would take the walk's snapshots past
        `MAX_STEP_STATE`, before it is made."""
        kept = self.taken.get(key)
        if kept is not None:
            return kept
        self.retained += len(self.own[key]) + len(self.removed[key]) + len(self.closed[key])
        if self.retained > MAX_STEP_STATE:
            message = (
                f"{ASSEMBLY} needs more than {MAX_STEP_STATE:,} occurrence references in its per-step build "
                "states, past the fixed bound"
            )
            raise OperationsError(message, TOO_LARGE)
        kept = (self.present(key), types.MappingProxyType(dict(self.closed[key])))
        self.taken[key] = kept
        return kept

    def changed(self, key: str | None) -> None:
        """The build `key` changed: its next step takes a new snapshot."""
        self.taken.pop(key, None)

    def put(self, key: str | None, ref: str) -> None:
        """Put `ref` in place in the build: an existing occurrence is no longer removed."""
        self.changed(key)
        if ref in self.existing:
            self.removed[key].discard(ref)
        else:
            self.own[key].add(ref)

    def take(self, key: str | None, ref: str) -> None:
        """Take `ref` out of the build: an existing occurrence is recorded as removed."""
        self.changed(key)
        if ref in self.existing:
            self.removed[key].add(ref)
        else:
            self.own[key].discard(ref)


def _install_unit(op: AssemblyOperation, unit: str, run: _Run) -> None:
    """A unit install (FR-023, #334 `_walk`): its first install moves the unit's present members and its closures
    into the step's own build, the receiving one. A repeat install moves nothing (`assembly.installed_twice`), so each
    unit's members move once; an unknown unit has no state (`assembly.sub_build_unknown`). An existing occurrence
    stays where it is: it is in place in every build from the start, and the receiving build may have removed it, so
    only the unit's own occurrences move."""
    first = unit not in run.units
    run.units.setdefault(unit, []).append(op.id)
    if not first or unit not in run.own:
        return
    moved = frozenset(run.own[unit])
    run.moved[unit] = moved
    run.changed(op.sub_build)
    run.own[op.sub_build] |= moved
    for ref, closer in run.closed[unit].items():
        run.closed[op.sub_build].setdefault(ref, closer)


def _advance(resolved: Resolved, run: _Run) -> None:
    """One step's change to its own build's state. A part that is a unit's id is no occurrence: only a unit install
    moves it, and a step of another kind that names one is `assembly.sub_build_part_kind`. Every kind that may carry
    `closes` encloses what it names, a joining step's as a close's: no later step of the build reaches it."""
    op, part, _into, closes = resolved
    if op.installs_unit:
        _install_unit(op, part, run)
    else:
        if op.installs and not op.names_unit:
            run.put(op.sub_build, part)
        if op.removes:
            run.take(op.sub_build, part)
    if closes:
        run.changed(op.sub_build)
        closed = run.closed[op.sub_build]
        for ref in closes:
            closed.setdefault(ref, op.id)


@dataclass(frozen=True)
class _Walked:
    steps: tuple[StepState, ...]
    run: _Run


def _walk(
    resolved: list[Resolved],
    starting: Mapping[str | None, Present],
    existing: frozenset[str],
    unplaced: frozenset[str] = frozenset(),
) -> _Walked:
    """Each step with its own build's state just before it, in record order, and each build's final state. Each
    build starts from its own occurrences; the existing ones stay the one shared view, and a step shares the state of
    the step before it in its build while that build hasn't changed. A step of `unplaced`, whose part names no single
    occurrence, changes no state: what it would put in place, take out or enclose isn't known, so it moves and
    encloses nothing. OperationsError `assembly.too_large` past `MAX_STEP_STATE`."""
    run = _Run(
        {key: set(parts.own) for key, parts in starting.items()},
        {key: set(parts.removed) for key, parts in starting.items()},
        {key: {} for key in starting},
        existing,
    )
    steps = []
    for item in resolved:
        op, part, into, closes = item
        key = op.sub_build
        present, closed = run.snapshot(key)
        steps.append(StepState(op, part, into, closes, present, closed, key))
        if op.id not in unplaced:
            _advance(item, run)
    return _Walked(tuple(steps), run)


@dataclass(frozen=True)
class _Starts:
    """Each build's members, base and starting occurrences, by key."""

    members: Mapping[str | None, frozenset[str]]
    bases: Mapping[str | None, str | None]
    starting: Mapping[str | None, Present]


def _builds(owned: Mapping[str | None, _Owned], starts: _Starts, walked: _Walked) -> dict[str | None, Build]:
    run = walked.run
    return {
        key: Build(
            key,
            starts.bases[key],
            tuple(op for op, _part, _into, _closes in mine.steps),
            starts.members[key],
            starts.starting[key],
            frozenset(mine.installed),
            run.present(key),
            types.MappingProxyType(dict(run.closed[key])),
            tuple(run.units.get(key, ())) if key is not None else (),
            tuple(op for op, _part, _into, _closes in mine.benches),
            run.moved.get(key, frozenset()) if key is not None else frozenset(),
        )
        for key, mine in owned.items()
    }


def sequence(
    operations: Operations, inventory: Inventory | None = None, existing: frozenset[str] = frozenset()
) -> AssemblyState:
    """The state of each step's build before it, in record order (assembly_operations.py:400; #334's per-build
    `sequence`). With an inventory, references resolve to occurrence ids and every occurrence counts; without one,
    the raw references stand for themselves and a build's starting set is every reference it owns that none of its
    steps installs. `existing` names the existing occurrences, in place from the start of every build and no build's
    base or member (FR-007, #334's `existing`). A record without sub-builds is the pin's one build. OperationsError
    `assembly.too_large` for an inventory past the size budget, before any step state is made, and for steps whose
    states would pass `MAX_STEP_STATE`, before the state that would pass it is made."""
    _inventory_within_budget(inventory)
    unresolved: dict[str, str] = {}
    unplaced: set[str] = set()
    resolved = _resolved(operations, inventory, unresolved, unplaced)
    owned = _by_build(resolved)
    keys = [key for key in owned if key is not None]
    groups = _groups(inventory, keys)
    claims = _claims(resolved, groups, inventory, existing)
    members = _members(claims, keys)
    base, ground, floating = _main_base(owned, frozenset().union(*members.values()), inventory, existing)
    members[None] = frozenset()
    starting: dict[str | None, Present] = {
        key: Present(frozenset(members[key] - owned[key].installed), existing) for key in keys
    }
    starting[None] = base
    bases: dict[str | None, str | None] = {
        key: _sub_base(owned[key], members[key], groups.get(key, ())) for key in keys
    }
    bases[None] = ground
    walked = _walk(resolved, starting, existing, frozenset(unplaced))
    builds = _builds(owned, _Starts(members, bases, starting), walked)
    return AssemblyState(
        walked.steps,
        base,
        types.MappingProxyType(unresolved),
        ground,
        floating,
        types.MappingProxyType(builds),
        types.MappingProxyType(claims),
        existing,
        frozenset(unplaced),
    )


@dataclass(frozen=True)
class BuildFacts:
    """What the build rules read from the rest of the record: its subassembly ids, and each occurrence's role as
    `roles.resolve_occurrences` resolves it (FR-021); the existing occurrences, whose part is `make_buy: existing`
    (FR-007, FR-008); and each joint's child occurrence, the part end of the joint a step's `verify_joint` names
    (FR-024), and each joint's parent, which must lie outside a joined unit. An occurrence whose part record didn't read has no sourcing and isn't existing here: the reader's own
    error on that part blocks the record. A joint whose child names no single occurrence has no child entry: the joints
    check's own error blocks it."""

    subassemblies: frozenset[str]
    roles: Mapping[str, Role]
    existing: frozenset[str] = frozenset()
    joint_children: Mapping[str, str] = field(default_factory=dict)
    # The ids of the record's joints: a unit-joining step's `verify_joint` that names none shows no part end (FR-024).
    joints: frozenset[str] = frozenset()
    # Each interface id -> the occurrences and part numbers its `from`, `to` and `pair` ends name (FR-016). None when
    # interfaces.yaml wasn't read, so no end is judged.
    interface_ends: Mapping[str, InterfaceEnds] | None = None
    # Each placed occurrence -> its part number, which a part number end of an interface names (FR-016).
    part_numbers: Mapping[str, str] = field(default_factory=dict)
    # The joints with an end, parent or child, known to name no occurrence: a unit-joining step that verifies one
    # shows no joint between placed parts (FR-024). A record leaves it empty, as its joints check blocks such a
    # joint; a project's TOML has no such backstop, so its order check names them.
    dangling_joints: frozenset[str] = frozenset()
    # Each joint's parent occurrence, the receiver end of the joint (FR-024): a unit-joining step's joint holds the
    # unit to its receiver only when this end is outside the unit. A joint whose parent names no single occurrence has
    # no entry, as for `joint_children`.
    joint_parents: Mapping[str, str] = field(default_factory=dict)

    def at_interface_end(self, ends: InterfaceEnds, occurrence: str) -> bool:
        """Whether `occurrence` is at one of the ends: an `@` end resolves to it, or a part number end is its PN."""
        return occurrence in ends.occurrences or self.part_numbers.get(occurrence) in ends.part_numbers


@dataclass(frozen=True)
class InterfaceEnds:
    """What an interface's ends name: the occurrence of each `@` end that resolves, and each part number end that
    some placed occurrence has, kept as the PN, not its occurrences, so the table grows with the ends, not with the
    occurrences. `resolved` is False when some end names neither, such as a descriptive word, so the interface may
    join a part this can't name."""

    occurrences: frozenset[str]
    part_numbers: frozenset[str]
    resolved: bool


def _interface_ends(interfaces: Interfaces, placed: Inventory) -> Mapping[str, InterfaceEnds]:
    """Each interface id -> what its ends name; the first interface of a repeated id counts."""
    placed_pns = {occurrence.pn for occurrence in placed.occurrences.values()}
    ends: dict[str, InterfaceEnds] = {}
    for interface in interfaces.interfaces:
        if interface.id in ends:
            continue
        occurrences: set[str] = set()
        part_numbers: set[str] = set()
        resolved = True
        for ref in (interface.from_, interface.to, *(end.root for end in interface.pair or ())):
            found = placed.resolve(ref) if ref.startswith("@") else None
            if isinstance(found, Occurrence):
                occurrences.add(found.id)
            elif ref in placed_pns:
                part_numbers.add(ref)
            else:
                resolved = False
        ends[interface.id] = InterfaceEnds(frozenset(occurrences), frozenset(part_numbers), resolved)
    return types.MappingProxyType(ends)


def build_facts(
    assembly: Assembly, parts: Mapping[str, Part], placed: Inventory, interfaces: Interfaces | None = None
) -> BuildFacts:
    """The BuildFacts of a record whose inventory isn't refused. AssemblyTooLargeError past the size budget."""
    resolved = resolve_occurrences(assembly, parts, placed)
    roles = {ident: found.role for ident, found in resolved.items()}
    existing = frozenset(ident for ident, found in resolved.items() if found.sourcing is MakeBuy.existing)
    subassemblies = frozenset(item.id for item in assembly.subassemblies)
    children: dict[str, str] = {}
    parents: dict[str, str] = {}
    for joint in assembly.joints:
        child = placed.resolve(joint.child)
        if isinstance(child, Occurrence):
            children.setdefault(joint.id, child.id)
        parent = placed.resolve(joint.parent)
        if isinstance(parent, Occurrence):
            parents.setdefault(joint.id, parent.id)
    return BuildFacts(
        subassemblies,
        types.MappingProxyType(roles),
        existing,
        types.MappingProxyType(children),
        frozenset(joint.id for joint in assembly.joints),
        None if interfaces is None else _interface_ends(interfaces, placed),
        types.MappingProxyType({ident: occurrence.pn for ident, occurrence in placed.occurrences.items()}),
        joint_parents=types.MappingProxyType(parents),
    )
