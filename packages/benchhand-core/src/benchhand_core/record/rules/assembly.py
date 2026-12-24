# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The assembly's occurrence inventory, and the joints whose parent and child reference it.

An occurrence is one placement of one part. `assembly.yaml` lists explicit occurrences under `occurrences`
and joins them to subassemblies by `@id`. A PN in a subassembly's `parts` list is one implicit occurrence
at the identity placement, whose id is the PN. A reference is `@id`, or a bare PN that has exactly one
occurrence.
"""

from __future__ import annotations

import graphlib
from collections.abc import Collection, Iterator, Mapping
from dataclasses import dataclass, field, fields
from typing import Any

from benchhand_contracts.models.record import assembly_schema
from benchhand_contracts.models.record.part_schema import ModelFrame

from benchhand_core.record import documents
from benchhand_core.record.errors import RecordError
from benchhand_core.record.finding import Finding, error, pointer
from benchhand_core.record.limits import ENTRIES
from benchhand_core.record.model import Assembly, Part, as_json
from benchhand_core.record.rules import run_limits
from benchhand_core.record.rules.pose import net_pose

ASSEMBLY = documents.ASSEMBLY.path
UNKNOWN_PART = "assembly.unknown_part"
SUBASSEMBLY_DUPLICATE = "assembly.subassembly_duplicate"
TOO_LARGE = "assembly.too_large"
TOO_LARGE_REASON = f"{ASSEMBLY} is past its size budget"
"""Why a check that needs the inventory is skipped for a record past the size budget."""

MAX_OCCURRENCES = 5000
MAX_SUBASSEMBLIES = 1000
MAX_STEPS = 2000
MAX_RETAINED_BY_IDS = 10000
"""FR-055's fixed bounds on what one assembly holds (ADR-0026). They are not settings: the order walk and the
inventory build cost more than the record file's own read bound limits, so these counts bound them."""

Joint = assembly_schema.Joints | assembly_schema.Joints1
Subassembly = assembly_schema.Subassemblies | assembly_schema.Subassemblies1
ComposedPlacement = tuple[assembly_schema.Placement, ...]
"""Placements applied outermost first: each enclosing subassembly's, then the occurrence's own. A subassembly or
occurrence with no placement adds none, so an empty chain is the identity placement."""


@dataclass(frozen=True)
class Occurrence:
    id: str
    pn: str
    explicit: bool  # listed under occurrences; False for a PN in a subassembly's parts list (id == PN)

    @property
    def ref(self) -> str:
        return f"@{self.id}" if self.explicit else self.pn


@dataclass(frozen=True)
class Inventory:
    """Every occurrence in the assembly, by id, and the PNs that have a part record, read or refused as too large."""

    occurrences: Mapping[str, Occurrence]
    part_numbers: frozenset[str]
    # Built despite an occurrence, subassembly or model-frame problem, so a ref may resolve to a guess; the pin
    # refuses such an inventory. An occurrence of a missing part alone does not refuse it.
    refused: bool = False
    # Past the size budget (FR-055): its `assembly.too_large`. Nothing is built, so the inventory holds no
    # occurrence and `refused` is set too.
    size_refusal: Finding | None = None
    # Each occurrence's id to the id of the one subassembly it belongs to; never a child subassembly's (FR-013).
    subassembly_of: Mapping[str, str] = field(default_factory=dict)
    # Each occurrence's id to its composed placement (FR-012). An occurrence of a subassembly on or below a cycle
    # has none: its chain never reaches the assembly frame.
    placements: Mapping[str, ComposedPlacement] = field(default_factory=dict)
    # The id of each subassembly the first definitions' walk from the roots reaches, each after its parent. One on
    # or below a cycle of parent links is never reached.
    subassembly_order: tuple[str, ...] = ()
    # The id of each occurrence whose `placements` chain is partial: a subassembly above it names a parent that no
    # subassembly defines, so the chain stops short of the assembly frame (FR-054). Nesting reports the parent.
    incomplete_ancestry: frozenset[str] = frozenset()
    # The ids of the occurrences that no build holds: a project's instance of a sub-build's unit that no step
    # installs, while another instance is (bhn-la0f7). Each is in place in no build, so never the main build's base,
    # and each that no main-build step installs is `assembly.never_installed`. A record leaves it empty.
    unbuilt: frozenset[str] = frozenset()

    @property
    def too_large(self) -> bool:
        return self.size_refusal is not None

    def of(self, pn: str) -> list[Occurrence]:
        return [occurrence for occurrence in self.occurrences.values() if occurrence.pn == pn]

    def resolve(self, ref: str) -> Occurrence | str:
        """The occurrence `ref` names, or why it names none."""
        if self.too_large:
            return f"{ref} doesn't resolve: {TOO_LARGE_REASON}"
        if ref.startswith("@"):
            occurrence = self.occurrences.get(ref[1:])
            return (
                occurrence if occurrence is not None and occurrence.explicit else f"{ref} names no occurrence"
            )
        found = self.of(ref)
        if len(found) == 1:
            return found[0]
        if found:
            refs = ", ".join(occurrence.ref for occurrence in found)
            return f"{ref} is placed {len(found)} times; name one of {refs}"
        if ref not in self.part_numbers:
            return f"part {ref} does not exist"
        return f"{ref} is not placed in any subassembly"

    def endpoint(self, pn: str, occurrence_ref: str | None) -> Occurrence | str:
        """A feature endpoint's occurrence: `occurrence_ref` if given, which must be an occurrence of `pn`."""
        found = self.resolve(occurrence_ref or pn)
        if isinstance(found, Occurrence) and found.pn != pn:
            return f"{occurrence_ref} is an occurrence of {found.pn}, not {pn}"
        return found


def _error(code: str, message: str, *parts: str | int, subject: str | None = None) -> Finding:
    return error(code, ASSEMBLY, message, pointer=pointer(*parts), subject=subject)


# --------------------------------------------------------------------------- size budget


@dataclass(frozen=True)
class SizeLimits:
    """FR-055's tunable size budget, the nesting depth only, counted from the parsed record before the inventory,
    the tree paths or the build state are built (research R20, R21). The value is an estimate that a project and
    the CLI tune, up to its ceiling (ADR-0024). The counts of occurrences, subassemblies, steps and retained-by
    ids are the fixed `MAX_*` bounds above, not settings. A field is the limit `assembly.<field>`."""

    max_depth: int = ENTRIES["assembly.max_depth"].default

    def __post_init__(self) -> None:
        for name in (item.name for item in fields(self)):
            value, ceiling = getattr(self, name), self.ceiling(name)
            if not 1 <= value <= ceiling:
                raise ValueError(f"assembly.{name} must be from 1 to {ceiling}")

    @classmethod
    def ceiling(cls, name: str) -> int:
        """The ceiling of the limit `assembly.<name>`, from its registry entry (ADR-0024, decision 7)."""
        return ENTRIES[f"assembly.{name}"].ceiling


def _mappings(items: Any) -> list[Mapping[str, Any]]:
    return [item for item in items if isinstance(item, Mapping)] if isinstance(items, list) else []


def _length(items: Any) -> int:
    return len(items) if isinstance(items, list) else 0


def _counts(assembly: Mapping[str, Any]) -> Iterator[tuple[str, int, int]]:
    """Each fixed bound's what-it-counts, its count and its value, from the parsed lists. An occurrence is an
    explicit one or a PN in a subassembly's parts list."""
    subassemblies = _mappings(assembly.get("subassemblies"))
    implicit = sum(_length(subassembly.get("parts")) for subassembly in subassemblies)
    yield "occurrences", _length(assembly.get("occurrences")) + implicit, MAX_OCCURRENCES
    yield "subassemblies", _length(assembly.get("subassemblies")), MAX_SUBASSEMBLIES
    steps = assembly.get("operations")
    yield "steps", _length(steps), MAX_STEPS
    retained = sum(_length(step.get("retained_by")) for step in _mappings(steps))
    yield "retained_by ids in total", retained, MAX_RETAINED_BY_IDS


def _parent_links(subassemblies: list[Mapping[str, Any]]) -> dict[str, set[str]]:
    """Each subassembly id's parents, among the ids the record defines. Every definition of a repeated id adds
    its parent, so a second definition never drops a link. An `id` or `parent` that isn't a string is the
    contract's to report (`record.schema`), so the budget takes it as no link and never hashes it."""
    links: dict[str, set[str]] = {}
    for subassembly in subassemblies:
        ident, above = subassembly.get("id"), subassembly.get("parent")
        if isinstance(ident, str):
            parents = links.setdefault(ident, set())
            if isinstance(above, str):
                parents.add(above)
    return {ident: parents & links.keys() for ident, parents in links.items()}


def _walk_from_roots(links: Mapping[str, set[str]]) -> tuple[dict[str, int], list[str]]:
    """The level of each id the walk reaches from the roots, the longest over all its parents, and the ids it
    walked, each after all its parents. An id is walked once all its parents are; an id in a cycle, or below
    one, never is, though it may have a level from a parent that was. The stack takes the roots, and each id's
    released children, in reverse, so roots and siblings are walked in record order."""
    children: dict[str, list[str]] = {}
    for ident, parents in links.items():
        for parent in parents:
            children.setdefault(parent, []).append(ident)
    waiting = {ident: len(parents) for ident, parents in links.items()}
    depth = {ident: 1 for ident, count in waiting.items() if count == 0}
    ready, walked = list(depth)[::-1], []
    while ready:
        ident = ready.pop()
        walked.append(ident)
        released: list[str] = []
        for child in children.get(ident, ()):
            depth[child] = max(depth.get(child, 0), depth[ident] + 1)
            waiting[child] -= 1
            if waiting[child] == 0:
                released.append(child)
        ready.extend(reversed(released))
    return depth, walked


def _nesting_depth(subassemblies: list[Mapping[str, Any]]) -> int:
    """The number of subassemblies on the longest chain of parent links; one with no parent is level 1. The
    walk is iterative and visits each link once. Without a cycle the count is exact. The ids a cycle leaves
    unwalked all count on top of the deepest chain walked, an upper bound, so a cycle or a repeated id never
    shortens a chain; such a record also fails the inventory's checks."""
    links = _parent_links(subassemblies)
    depth, walked = _walk_from_roots(links)
    return max(depth.values(), default=0) + len(links) - len(walked)


def too_large(assembly: Mapping[str, Any], limits: SizeLimits | None = None) -> Finding | None:
    """The one `assembly.too_large` of a parsed assembly.yaml past FR-055's budget, naming the first bound it
    passes and the count, else None. The nesting depth is walked only once the subassembly count is within its
    bound. The finding holds counts and limits, never record values."""
    limits = limits or SizeLimits(run_limits.max_depth(SizeLimits.max_depth))
    for what, count, bound in _counts(assembly):
        if count > bound:
            message = f"{ASSEMBLY} has {count:,} {what}, past the fixed bound of {bound:,}"
            return error(TOO_LARGE, ASSEMBLY, message)
    depth = _nesting_depth(_mappings(assembly.get("subassemblies")))
    if depth > limits.max_depth:
        message = (
            f"{ASSEMBLY} nests subassemblies {depth:,} levels deep, "
            f"past the limit of {limits.max_depth:,} (assembly.max_depth)"
        )
        return error(TOO_LARGE, ASSEMBLY, message)
    return None


class AssemblyTooLargeError(RecordError):
    """A record past FR-055's size budget, raised by a reader that would otherwise give a partial result: the
    evidence assessment, the built-version reader and the fingerprints. Its finding is the `assembly.too_large`."""

    code = TOO_LARGE

    def __init__(self, refusal: Finding) -> None:
        super().__init__(ASSEMBLY, refusal.message)


def refuse_too_large(assembly: Mapping[str, Any]) -> None:
    """AssemblyTooLargeError when the parsed assembly.yaml is past the size budget."""
    refusal = too_large(assembly)
    if refusal is not None:
        raise AssemblyTooLargeError(refusal)


def _explicit(
    assembly: Assembly, part_numbers: frozenset[str], findings: list[Finding]
) -> dict[str, Occurrence]:
    explicit: dict[str, Occurrence] = {}
    for index, raw in enumerate(assembly.occurrences or []):
        occurrence = Occurrence(raw.id, raw.pn, explicit=True)
        if occurrence.id in explicit:
            message = f"occurrence id {occurrence.id} is used twice"
            findings.append(_error("assembly.occurrence", message, "occurrences", index, "id"))
            continue
        if occurrence.pn not in part_numbers:
            message = f"occurrence {occurrence.ref}: part {occurrence.pn} does not exist"
            findings.append(_error(UNKNOWN_PART, message, "occurrences", index, "PN", subject=occurrence.pn))
        explicit[occurrence.id] = occurrence
    return explicit


Members = tuple[list[Occurrence], list[Finding]]


def _members(subassembly: Subassembly, index: int, explicit: dict[str, Occurrence]) -> Members:
    """The occurrences a subassembly holds. A PN in its parts list needs no part record yet: the project
    template's placeholder has none until the parts stage."""
    members: list[Occurrence] = []
    findings: list[Finding] = []
    explicit_pns = {occurrence.pn for occurrence in explicit.values()}
    for position, pn in enumerate(subassembly.parts or []):
        where = ("subassemblies", index, "parts", position)
        if pn in explicit_pns:
            message = f"{pn} has explicit occurrences; list them under occurrences instead of parts"
            findings.append(_error("assembly.occurrence", message, *where, subject=pn))
        else:
            members.append(Occurrence(pn, pn, explicit=False))
    for position, ref in enumerate(subassembly.occurrences or []):
        if ref[1:] in explicit:
            members.append(explicit[ref[1:]])
        else:
            where = ("subassemblies", index, "occurrences", position)
            findings.append(_error("assembly.occurrence", f"{ref} names no occurrence", *where))
    return members, findings


def first_definitions(assembly: Assembly) -> dict[str, Subassembly]:
    """Each subassembly id's first definition, the one the inventory and the nesting read. A repeated id is
    refused by the inventory (`assembly.subassembly_duplicate`, FR-011), so a reader of the first definitions
    reports nothing further on a repeat; the size budget alone counts every definition's link."""
    first: dict[str, Subassembly] = {}
    for item in assembly.subassemblies:
        first.setdefault(item.id, item)
    return first


def _duplicate_subassemblies(assembly: Assembly) -> list[Finding]:
    """One finding on each definition of a subassembly id after the first. The message quotes no id."""
    seen: set[str] = set()
    findings: list[Finding] = []
    for index, item in enumerate(assembly.subassemblies):
        if item.id in seen:
            message = "a subassembly id is defined more than once; each id may be defined only once"
            findings.append(_error(SUBASSEMBLY_DUPLICATE, message, "subassemblies", index, "id"))
        seen.add(item.id)
    return findings


def parent_graph(definitions: Mapping[str, Subassembly]) -> dict[str, set[str]]:
    """Each subassembly's parent link among `definitions`, as `_walk_from_roots` reads it."""
    return _parent_links([{"id": ident, "parent": item.parent} for ident, item in definitions.items()])


def _subassembly_chains(definitions: Mapping[str, Subassembly]) -> dict[str, ComposedPlacement]:
    """The composed placement of each subassembly the walk from the roots reaches, in the walk's order. The walk
    takes each id after its parent, so a parent's chain is composed before its children's; a subassembly on or
    below a cycle has none."""
    _, walked = _walk_from_roots(parent_graph(definitions))
    chains: dict[str, ComposedPlacement] = {}
    for ident in walked:
        item = definitions[ident]
        parent = item.parent
        above = chains[parent] if parent is not None and parent in definitions else ()
        chains[ident] = (*above, item.placement) if item.placement is not None else above
    return chains


def _incomplete_subassemblies(
    definitions: Mapping[str, Subassembly], chains: Mapping[str, ComposedPlacement]
) -> frozenset[str]:
    """The id of each subassembly whose chain stops short of the assembly frame: its parent names no subassembly,
    or its parent's own chain is incomplete. `chains` is in the walk's order, so a parent is settled first."""
    incomplete: set[str] = set()
    for ident in chains:
        parent = definitions[ident].parent
        if parent is not None and (parent not in definitions or parent in incomplete):
            incomplete.add(ident)
    return frozenset(incomplete)


def _occurrence_placements(
    assembly: Assembly, subassembly_of: Mapping[str, str], chains: Mapping[str, ComposedPlacement]
) -> dict[str, ComposedPlacement]:
    """Each occurrence's composed placement: its subassembly's chain, then its own placement. An implicit
    occurrence has none of its own."""
    own: dict[str, assembly_schema.Placement | None] = {}
    for raw in assembly.occurrences or []:
        own.setdefault(raw.id, raw.placement)
    placements: dict[str, ComposedPlacement] = {}
    for ident, subassembly in subassembly_of.items():
        if subassembly in chains:
            placement = own.get(ident)
            above = chains[subassembly]
            placements[ident] = (*above, placement) if placement is not None else above
    return placements


def _frame_problem(occurrence: Occurrence, pn: str, placed: Inventory) -> str | None:
    """Why the one occurrence of an assembly_zero part isn't at the identity placement, read from its composed
    placement; a placement that can't be composed fails. An occurrence with no chain is on or below a cycle of
    parent links, which `assembly.subassembly_cycle` already reports, so it gets no second finding (FR-026)."""
    chain = placed.placements.get(occurrence.id)
    if chain is None:
        return None
    pose = net_pose(chain)
    if pose is None:
        return (
            f"{occurrence.ref}'s composed placement can't be worked out, so it can't be the identity placement "
            f"that {pn}'s model_frame assembly_zero needs"
        )
    if not pose.identity:
        return (
            f"{occurrence.ref} has a non-identity composed placement but {pn}'s model_frame is assembly_zero; "
            "a placed part is modelled part_local"
        )
    return None


def _frames(placed: Inventory, parts: Mapping[str, Part]) -> list[Finding]:
    """A part modelled in assembly_zero (the default) is already in assembly coordinates, so it is placed
    once, at the identity placement once its subassemblies' placements are composed; a placed or repeated part
    is modelled part_local."""
    findings: list[Finding] = []
    for pn, part in parts.items():
        occurrences = placed.of(pn)
        if part.model_frame is ModelFrame.part_local or not occurrences:
            continue
        path = documents.part(pn).path
        if len(occurrences) > 1:
            message = (
                f"{pn} is placed {len(occurrences)} times but its model_frame is assembly_zero; "
                "a repeated part is modelled part_local"
            )
            findings.append(error("assembly.model_frame", path, message, subject=pn))
        elif (problem := _frame_problem(occurrences[0], pn, placed)) is not None:
            findings.append(error("assembly.model_frame", path, problem, subject=pn))
    return findings


def inventory(
    assembly: Assembly, parts: Mapping[str, Part], refused: Collection[str] = frozenset()
) -> tuple[Inventory, list[Finding]]:
    """The inventory of a contract-valid assembly.yaml, and each problem that leaves a reference open or
    places a part its model frame does not allow. A record past the size budget gives an empty refused
    inventory and its one `assembly.too_large`, and nothing is built (FR-055). A part number in `refused`, whose
    part.yaml the reader refused as too large, has a part record: its occurrences are no `assembly.unknown_part`
    (FR-026)."""
    known = frozenset(parts) | frozenset(refused)
    refusal = too_large(as_json(assembly))
    if refusal is not None:
        return Inventory({}, known, refused=True, size_refusal=refusal), [refusal]
    return _build_inventory(assembly, parts, known)


def _build_inventory(
    assembly: Assembly, parts: Mapping[str, Part], known: frozenset[str]
) -> tuple[Inventory, list[Finding]]:
    findings: list[Finding] = _duplicate_subassemblies(assembly)
    explicit = _explicit(assembly, known, findings)
    occurrences: dict[str, Occurrence] = {}
    group_of: dict[str, str] = {}
    for index, subassembly in enumerate(assembly.subassemblies):
        members, problems = _members(subassembly, index, explicit)
        findings.extend(problems)
        for occurrence in members:
            if occurrence.explicit and occurrence.id in group_of:
                message = f"{occurrence.ref} belongs to both {group_of[occurrence.id]} and {subassembly.id}"
                findings.append(_error("assembly.occurrence", message, "subassemblies", index, "occurrences"))
            group_of.setdefault(occurrence.id, subassembly.id)
            occurrences.setdefault(occurrence.id, occurrence)
    for index, raw in enumerate(assembly.occurrences or []):
        if raw.id not in group_of:
            message = f"@{raw.id} belongs to no subassembly"
            findings.append(_error("assembly.occurrence", message, "occurrences", index))
    chains = _subassembly_chains(first_definitions(assembly))
    truncated = _incomplete_subassemblies(first_definitions(assembly), chains)
    placements = _occurrence_placements(assembly, group_of, chains)
    frames = _frames(Inventory(occurrences, known, placements=placements), parts)
    findings += frames
    # An occurrence with no composed placement sits on or below a cycle of parent links: refused, though the
    # cycle's own finding comes from the nesting check.
    unplaced = placements.keys() != occurrences.keys()
    refused = unplaced or any(finding.code != UNKNOWN_PART for finding in findings)
    built = Inventory(
        occurrences,
        known,
        refused=refused,
        subassembly_of=group_of,
        placements=placements,
        incomplete_ancestry=frozenset(o for o, s in group_of.items() if s in truncated and o in placements),
        subassembly_order=tuple(chains),
    )
    return built, findings


def _ends(joint: Joint, index: int, placed: Inventory) -> tuple[list[Finding], tuple[str, str] | None]:
    findings: list[Finding] = []
    ends: list[Occurrence] = []
    for end in ("parent", "child"):
        found = placed.resolve(getattr(joint, end))
        if isinstance(found, str):
            findings.append(
                _error("assembly.joint_reference", f"{joint.id} {end}: {found}", "joints", index, end)
            )
        else:
            ends.append(found)
    if len(ends) == 2 and ends[0] == ends[1]:
        message = f"{joint.id}: parent and child are both {ends[0].ref}"
        findings.append(_error("assembly.joint_reference", message, "joints", index, "child"))
    return findings, (ends[0].id, ends[1].id) if len(ends) == 2 else None


def _limits(joint: Joint, index: int) -> list[Finding]:
    if joint.min > joint.max:
        message = f"{joint.id}: minimum {joint.min} exceeds maximum {joint.max}"
        return [_error("assembly.joint_limits", message, "joints", index, "min")]
    if joint.nominal is not None and not joint.min <= joint.nominal <= joint.max:
        message = f"{joint.id}: nominal {joint.nominal} is outside [{joint.min}, {joint.max}]"
        return [_error("assembly.joint_limits", message, "joints", index, "nominal")]
    return []


def _coupling(joint: Joint, index: int, assembly: Assembly) -> list[Finding]:
    """A coupled joint's driver is another joint, and the profile or mechanism it names exists."""
    coupling = joint.coupling
    where = ("joints", index, "coupling")
    problems: list[tuple[str, str]] = []
    if isinstance(coupling, assembly_schema.Coupling1 | assembly_schema.Coupling2):
        if coupling.driver == joint.id:
            problems.append(("driver", f"{joint.id} is coupled to itself"))
        elif coupling.driver not in {other.id for other in assembly.joints}:
            problems.append(("driver", f"driver {coupling.driver} is not a joint of this assembly"))
    if isinstance(coupling, assembly_schema.Coupling2) and coupling.profile not in (assembly.profiles or {}):
        problems.append(("profile", f"profile {coupling.profile!r} is not in `profiles`"))
    if isinstance(coupling, assembly_schema.Coupling3) and coupling.mechanism not in {
        mechanism.id for mechanism in assembly.mechanisms or []
    }:
        problems.append(("mechanism", f"mechanism {coupling.mechanism!r} is not in `mechanisms`"))
    return [
        _error("assembly.coupling", f"{joint.id} coupling: {message}", *where, key)
        for key, message in problems
    ]


def _coupling_cycle(assembly: Assembly) -> list[Finding]:
    """A coupling cycle: following each joint's driver leads back to it. A self-coupling is reported by
    `_coupling` instead."""
    mechanisms = {mechanism.id: mechanism.driver for mechanism in assembly.mechanisms or []}
    joint_ids = {joint.id for joint in assembly.joints}
    drivers: dict[str, set[str]] = {}
    for joint in assembly.joints:
        coupling = joint.coupling
        if isinstance(coupling, assembly_schema.Coupling1 | assembly_schema.Coupling2):
            driver = coupling.driver
        elif isinstance(coupling, assembly_schema.Coupling3):
            driver = mechanisms.get(coupling.mechanism)
        else:
            continue
        if driver in joint_ids and driver != joint.id:
            drivers[joint.id] = {driver}
    try:
        tuple(graphlib.TopologicalSorter(drivers).static_order())
    except graphlib.CycleError as error:
        cycle = error.args[1]
        index = next(index for index, joint in enumerate(assembly.joints) if joint.id == cycle[0])
        message = f"coupling cycle: {' -> '.join(cycle)} (each joint drives the next)"
        return [_error("assembly.coupling", message, "joints", index, "coupling")]
    return []


def _cycle_joints(parent_joint: Mapping[str, int], parent_of: Mapping[str, str]) -> list[int]:
    """The first joint, in record order, of each parent/child cycle. Every node has one parent at most, so each
    node's chain of parents is followed once, iteratively, and a chain that meets itself holds a cycle."""
    done: set[str] = set()
    firsts: list[int] = []
    for start in parent_of:
        path: dict[str, int] = {}
        node: str | None = start
        while node is not None and node not in done and node not in path:
            path[node] = len(path)
            node = parent_of.get(node)
        if node is not None and node in path:
            cycle = list(path)[path[node] :]
            firsts.append(min(parent_joint[member] for member in cycle))
        done.update(path)
    return sorted(firsts)


def _joint_tree(assembly: Assembly, placed: Inventory, edges: list[tuple[str, str]] | None) -> list[Finding]:
    """`assembly.joint_tree`: a part that is the child of a second joint, or a parent/child cycle (FR-058). A self
    joint is `assembly.joint_reference` and, as in the pin, any such fault ends the check before the cycles. A
    refused inventory, or a joint with an unresolved end (`edges` is None), gives no tree finding."""
    if placed.refused or edges is None:
        return []
    findings: list[Finding] = []
    parent_joint: dict[str, int] = {}
    parent_of: dict[str, str] = {}
    faulted = False
    for index, (parent, child) in enumerate(edges):
        if parent == child:
            faulted = True
        elif child in parent_joint:
            faulted = True
            message = f"{assembly.joints[index].id}: its child is already the child of another joint"
            findings.append(_error("assembly.joint_tree", message, "joints", index, "child"))
        else:
            parent_joint[child] = index
            parent_of[child] = parent
    if faulted:
        return findings
    return [
        _error(
            "assembly.joint_tree",
            f"{assembly.joints[index].id}: the joints form a parent/child cycle",
            "joints",
            index,
        )
        for index in _cycle_joints(parent_joint, parent_of)
    ]


def joints(assembly: Assembly, placed: Inventory) -> list[Finding]:
    """Each joint's parent and child resolve to two occurrences, its nominal lies within its limits, and a
    coupling names a driver, profile or mechanism the assembly has, in no cycle of drivers. Resolved joints form
    a tree: one parent each, no cycle."""
    findings: list[Finding] = []
    edges: list[tuple[str, str]] | None = []
    for index, joint in enumerate(assembly.joints):
        end_findings, ends = _ends(joint, index, placed)
        findings.extend([*end_findings, *_limits(joint, index), *_coupling(joint, index, assembly)])
        if ends is None:
            edges = None
        elif edges is not None:
            edges.append(ends)
    return findings + _coupling_cycle(assembly) + _joint_tree(assembly, placed, edges)
