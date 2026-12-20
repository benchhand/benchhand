# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The record ids an annotation edit may name (spec 005, FR-035, FR-036, FR-040; data-model.md, Annotation set):
the parts and what each declares, the assembly's occurrences, subassemblies, joints and steps, and the interfaces.

A document that didn't read, or is past a work bound, already has its own error finding, so its ids are unknown
(None here) and no reference to them is reported (FR-026). A document that is absent holds no id, so every
reference to it is dangling, whether or not the record's stage reports it missing. A part whose part.yaml didn't
read resolves by its number, and nothing it would declare is checked.

A feature is declared by its part: a `drawing.features` name, a datum feature or a critical surface; or by a
contract field of interfaces.yaml: a fit's hole or shaft, a heat-set bore on the host its pair names first, a
functional surface or a print-in-place gap face. A heat-set pair's host resolves through the assembly inventory
(rules/assembly.py), as the interface rule resolves it, so a host the inventory rejects (a PN placed more than once,
an occurrence in no subassembly) declares no bore. Extension data under `limits` declares nothing. A critical surface
or an interface face that names a component declares the feature on that component only, and once any
declaration does, a reference to the feature on a component resolves only on a component one names. The record states a
feature's kind in four ways: a drawing feature with a `thread` is a thread, the hole or shaft of an interface fit is
a fit, and its hole a hole, a heat-set bore is a hole, and a critical surface of role `seal` is a sealing face. The
record has no way to state a slot, so a callout on a slot can't be confirmed.

A step's occurrence reference resolves through the assembly inventory (rules/assembly.py), so a PN placed more
than once names no occurrence. A step resolves by spec 006's step id: the id of an assembly operation, whichever of
its 13 kinds (ADR-0021). An occurrence's role, context group, sourcing, purchased-part class and stable identity
(`PN@occurrence`, FR-052) are spec 006's resolution of it (rules/roles.py, ResolvedOccurrence). A part the
resolution doesn't reach, such as one no subassembly places, takes its sourcing from its part record by the same
rule (roles.sourcing_of).
"""

from __future__ import annotations

from collections.abc import Iterator, Mapping
from dataclasses import dataclass
from typing import Any

from benchhand_contracts.models.record.assembly_schema import ContextGroup, Role
from benchhand_contracts.models.record.interfaces_schema import Face, Interface, Surface
from benchhand_contracts.models.record.part_schema import MakeBuy, PurchasedClass

from benchhand_core.record import documents
from benchhand_core.record.errors import RecordMissingError
from benchhand_core.record.model import as_json
from benchhand_core.record.rules.assembly import Inventory, Occurrence, inventory
from benchhand_core.record.rules.roles import ResolvedOccurrence, sourcing_of
from benchhand_core.record.store import RecordRead

JsonMap = Mapping[str, Any]
# A feature of a part: its part number and the feature's name.
Feature = tuple[str, str]
# A feature declared on a component of its part, or on no component (None).
Scoped = tuple[str, str, str | None]
# A part's make_buy and, for a bought part, its purchased-part class.
Sourcing = tuple[MakeBuy, PurchasedClass | None]


@dataclass(frozen=True)
class RecordIndex:
    """The ids of one record that annotation references resolve against."""

    parts: Mapping[str, JsonMap]  # each part record that read, by its number, as its file states it
    unread_parts: frozenset[str]  # the part numbers whose part.yaml didn't read: they resolve, unchecked
    features: frozenset[Feature]
    scoped: frozenset[Scoped]  # each feature with the component a declaration puts it on
    located: frozenset[Feature]  # each feature some declaration puts on a named component
    regions: frozenset[tuple[str, str, str]]  # a part number, a feature and a region of it
    kinds: Mapping[Feature, frozenset[str]]  # each feature the record gives a callout kind
    occurrences: Mapping[str, str] | None  # each explicit occurrence's part number, by its id without the `@`
    inventory: Inventory | None  # the assembly's occurrences; None when assembly.yaml is unread or too large
    subassemblies: frozenset[str] | None
    joints: frozenset[str] | None
    steps: Mapping[str, JsonMap] | None  # each assembly step by its id
    interfaces: frozenset[str] | None
    # spec 006's resolution of each occurrence, by its id; empty when the roles can't resolve
    resolved: Mapping[str, ResolvedOccurrence]
    sourced: Mapping[
        str, Sourcing
    ]  # each part record's sourcing, by its number, for a part no occurrence resolves

    def has_part(self, pn: str) -> bool:
        return pn in self.parts or pn in self.unread_parts

    def has_feature(self, pn: str, feature: str, component: str | None) -> bool:
        """Whether `pn` declares `feature`, on `component` when one is named. A declaration that names no
        component holds for each component only while no declaration puts the feature on a named one."""
        if component is None:
            return (pn, feature) in self.features
        if (pn, feature) in self.located:
            return (pn, feature, component) in self.scoped
        return (pn, feature, None) in self.scoped

    def role(self, ref: str) -> tuple[Role, ContextGroup | None] | None:
        """The role and context group of the occurrence `ref` names (a PN for an implicit one), or its part's
        default (rules/roles.py): an existing part is context in the existing group, any other a product."""
        ident = ref[1:] if ref.startswith("@") else ref
        found = self.resolved.get(ident)
        if found is not None:
            return found.role, found.context_group
        part = self.parts.get(ref)
        if part is None:
            return None
        return (
            (Role.context, ContextGroup.existing)
            if part.get("make_buy") == "existing"
            else (Role.product, None)
        )

    def sourcing(self, ref: str) -> Sourcing | None:
        """The make_buy and purchased-part class of the part `ref` names, directly or through its occurrence, as
        spec 006 resolves them; None when unknown."""
        ident = ref[1:] if ref.startswith("@") else ref
        found = self.resolved.get(ident)
        if found is not None:
            return None if found.sourcing is None else (found.sourcing, found.purchased_class)
        pn = (self.occurrences or {}).get(ident) if ref.startswith("@") else ref
        return self.sourced.get(pn) if pn is not None else None

    def part_identity(self, pn: str) -> str | None:
        """The stable identity of the part `pn` (spec 006, FR-052): its part number; None for a part the record
        lacks."""
        return pn if self.has_part(pn) else None

    def occurrence_identity(self, ident: str) -> str | None:
        """The stable identity of the occurrence of id `ident` (spec 006, FR-052): spec 006's resolution's
        `PN@occurrence` for an explicit one, the part number for an implicit one; None for one the resolution
        doesn't hold."""
        found = self.resolved.get(ident)
        return None if found is None else found.identity


def _unavailable(read: RecordRead, path: str) -> bool:
    """Whether the document at `path` exists but didn't read: its own finding names it. An absent one is no
    unread one: it holds no id."""
    return path in read.refused_paths or any(
        found.path == path and not isinstance(found, RecordMissingError) for found in read.errors
    )


def _unread_parts(read: RecordRead) -> frozenset[str]:
    unread = set(read.refused_parts)
    prefix, suffix = f"{documents.PARTS_DIR}/", "/part.yaml"
    for found in read.errors:
        if found.path.startswith(prefix) and found.path.endswith(suffix):
            unread.add(found.path[len(prefix) : -len(suffix)])
    return frozenset(unread - read.parts.keys())


def _surfaces(part: JsonMap) -> list[JsonMap]:
    surfaces = (part.get("intent") or {}).get("critical_surfaces")
    return (
        [surface for surface in surfaces if isinstance(surface, Mapping)]
        if isinstance(surfaces, list)
        else []
    )


@dataclass(frozen=True)
class _Declaration:
    """One declaration of a feature of `pn`: the region and component it names and the callout kinds it gives."""

    pn: str
    feature: str
    region: str | None = None
    component: str | None = None
    kinds: tuple[str, ...] = ()


def _part_features(pn: str, part: JsonMap) -> Iterator[_Declaration]:
    """Each feature `part` declares."""
    drawing = part.get("drawing") or {}
    for name, intent in (drawing.get("features") or {}).items():
        yield _Declaration(
            pn, name, kinds=("thread",) if isinstance(intent, Mapping) and "thread" in intent else ()
        )
    for datum in (drawing.get("datum_features") or {}).values():
        if isinstance(datum, Mapping) and isinstance(datum.get("feature"), str):
            yield _Declaration(pn, datum["feature"])
    for surface in _surfaces(part):
        kinds = ("sealing_face",) if surface.get("role") == "seal" else ()
        yield _Declaration(pn, surface["feature"], surface.get("region"), surface.get("component"), kinds)


def _host(ref: str, placed: Inventory | None) -> str | None:
    """The part number of the one occurrence a heat-set pair's host `ref` resolves to in the inventory, or None
    when it resolves to none or the inventory is unknown."""
    found = placed.resolve(ref) if placed is not None else None
    return found.pn if isinstance(found, Occurrence) else None


def _limit_features(interface: Interface, placed: Inventory | None) -> Iterator[_Declaration]:
    """Each feature the typed `limits` of `interface` declares: its fits' holes and shafts and its heat-set bores."""
    limits = interface.limits
    if limits is None:
        return
    for fit in (limits.press_fit, limits.running_fit, limits.locating_fit):
        hole, shaft = getattr(fit, "hole", None), getattr(fit, "shaft", None)
        if hole is not None and shaft is not None:
            yield _Declaration(hole.pn, hole.feature, hole.region, kinds=("fit", "hole"))
            yield _Declaration(shaft.pn, shaft.feature, shaft.region, kinds=("fit",))
    for heat_set in limits.heat_set or ():
        host = _host(heat_set.pair[0].root, placed)
        if heat_set.feature is not None and host is not None:
            yield _Declaration(host, heat_set.feature, kinds=("hole",))


def _functional_features(interface: Interface) -> Iterator[_Declaration]:
    """Each feature the functional contract of `interface` declares: its surfaces and print-in-place gap faces."""
    functional = interface.functional
    if functional is None:
        return
    faces: list[Surface | Face] = [*(functional.surfaces or ())]
    for joint in functional.print_in_place or ():
        faces.extend(face for pair in joint.gap_features for face in pair.root)
    for face in faces:
        yield _Declaration(face.pn, face.feature, face.region, face.component)


class _Declared:
    """The features, regions and kinds the record declares, gathered across its documents."""

    def __init__(self) -> None:
        self.features: set[Feature] = set()
        self.scoped: set[Scoped] = set()
        self.located: set[Feature] = set()
        self.regions: set[tuple[str, str, str]] = set()
        self.kinds: dict[Feature, set[str]] = {}

    def add(self, found: _Declaration) -> None:
        feature = (found.pn, found.feature)
        self.features.add(feature)
        self.scoped.add((*feature, found.component))
        if found.component is not None:
            self.located.add(feature)
        if isinstance(found.region, str):
            self.regions.add((*feature, found.region))
        if found.kinds:
            self.kinds.setdefault(feature, set()).update(found.kinds)


def _declared(read: RecordRead, parts: Mapping[str, JsonMap], placed: Inventory | None) -> _Declared:
    declared = _Declared()
    for pn, part in parts.items():
        for found in _part_features(pn, part):
            declared.add(found)
    for interface in read.interfaces.interfaces if read.interfaces is not None else ():
        for found in (*_limit_features(interface, placed), *_functional_features(interface)):
            declared.add(found)
    return declared


def _ids(items: Any) -> frozenset[str]:
    if not isinstance(items, list):
        return frozenset()
    return frozenset(
        item["id"] for item in items if isinstance(item, Mapping) and isinstance(item.get("id"), str)
    )


def _occurrences(items: Any) -> dict[str, str]:
    if not isinstance(items, list):
        return {}
    return {
        item["id"]: item["PN"]
        for item in items
        if isinstance(item, Mapping) and "id" in item and "PN" in item
    }


def _steps(assembly: JsonMap) -> dict[str, JsonMap]:
    operations = assembly.get("operations")
    if not isinstance(operations, list):
        return {}
    return {op["id"]: op for op in operations if isinstance(op, Mapping) and isinstance(op.get("id"), str)}


@dataclass(frozen=True)
class _AssemblyIds:
    occurrences: Mapping[str, str] | None = None
    subassemblies: frozenset[str] | None = None
    joints: frozenset[str] | None = None
    steps: Mapping[str, JsonMap] | None = None


def _assembly_ids(read: RecordRead) -> _AssemblyIds:
    if read.assembly is None:
        if _unavailable(read, documents.ASSEMBLY.path):
            return _AssemblyIds()
        return _AssemblyIds({}, frozenset(), frozenset(), {})
    assembly = as_json(read.assembly)
    return _AssemblyIds(
        _occurrences(assembly.get("occurrences")),
        _ids(assembly.get("subassemblies")),
        _ids(assembly.get("joints")),
        _steps(assembly),
    )


def _inventory(read: RecordRead, placed: Inventory | None) -> Inventory | None:
    """The assembly's inventory, which resolves a step's occurrence reference; empty when assembly.yaml is absent,
    None when it didn't read or is past the size budget."""
    known = frozenset(read.parts) | frozenset(read.refused_parts)
    if read.assembly is None:
        return None if _unavailable(read, documents.ASSEMBLY.path) else Inventory({}, known)
    if placed is None:
        placed, _ = inventory(read.assembly, read.parts, read.refused_parts)
    return None if placed.too_large else placed


def _interface_ids(read: RecordRead) -> frozenset[str] | None:
    if read.interfaces is not None:
        return frozenset(interface.id for interface in read.interfaces.interfaces)
    return None if _unavailable(read, documents.INTERFACES.path) else frozenset()


def index(
    read: RecordRead,
    resolved: Mapping[str, ResolvedOccurrence] | None,
    placed: Inventory | None = None,
) -> RecordIndex:
    """The ids of the record `read`; `resolved` is its role resolution, None where that can't run, and `placed`
    its assembly's inventory, built here when not given."""
    parts = {pn: as_json(part) for pn, part in read.parts.items()}
    assembly = _assembly_ids(read)
    placed = _inventory(read, placed)
    declared = _declared(read, parts, placed)
    return RecordIndex(
        parts=parts,
        unread_parts=_unread_parts(read),
        features=frozenset(declared.features),
        scoped=frozenset(declared.scoped),
        located=frozenset(declared.located),
        regions=frozenset(declared.regions),
        kinds={feature: frozenset(kinds) for feature, kinds in declared.kinds.items()},
        occurrences=assembly.occurrences,
        inventory=placed,
        subassemblies=assembly.subassemblies,
        joints=assembly.joints,
        steps=assembly.steps,
        interfaces=_interface_ids(read),
        resolved=dict(resolved or {}),
        sourced=_sourced(read),
    )


def _sourced(read: RecordRead) -> dict[str, Sourcing]:
    sourced: dict[str, Sourcing] = {}
    for pn, part in read.parts.items():
        make_buy, purchased = sourcing_of(part)
        if make_buy is not None:
            sourced[pn] = (make_buy, purchased)
    return sourced
