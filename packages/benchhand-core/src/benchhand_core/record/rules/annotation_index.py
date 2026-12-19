# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The record ids an annotation edit may name (spec 005, FR-035, FR-036, FR-040; data-model.md, Annotation set):
the parts and what each declares, the assembly's occurrences, subassemblies, joints and steps, and the interfaces.

A document that didn't read, or is past a work bound, already has its own error finding, so its ids are unknown
(None here) and no reference to them is reported (FR-026). A document that is absent holds no id, so every
reference to it is dangling. A part whose part.yaml didn't read resolves by its number, and nothing it would
declare is checked.

A feature is declared by its part: a `drawing.features` name, a datum feature, a critical surface, or an
interfaces.yaml target `{PN, feature}`. The record states a feature's kind in three ways: a drawing feature with a
`thread` is a thread, the hole or shaft of an interface fit is a fit, and its hole a hole, and a critical surface of
role `seal` is a sealing face. The record has no way to state a slot, so a callout on a slot can't be confirmed.
STUB(bhn-0hfs): references resolve against the assembly contract as it is now, by operation id; spec 006's step
ids and stable identity replace that (spec 005 T027).
"""

from __future__ import annotations

from collections.abc import Iterator, Mapping
from dataclasses import dataclass
from typing import Any

from benchhand_contracts.models.record.assembly_schema import ContextGroup, Role

from benchhand_core.record import documents
from benchhand_core.record.model import as_json
from benchhand_core.record.rules.roles import ResolvedOccurrence
from benchhand_core.record.store import RecordRead

JsonMap = Mapping[str, Any]
# A feature of a part: its part number and the feature's name.
Feature = tuple[str, str]


@dataclass(frozen=True)
class RecordIndex:
    """The ids of one record that annotation references resolve against."""

    parts: Mapping[str, JsonMap]  # each part record that read, by its number, as its file states it
    unread_parts: frozenset[str]  # the part numbers whose part.yaml didn't read: they resolve, unchecked
    features: frozenset[Feature]
    regions: frozenset[tuple[str, str, str]]  # a part number, a feature and a region of it
    kinds: Mapping[Feature, frozenset[str]]  # each feature the record gives a callout kind
    occurrences: Mapping[str, str] | None  # each explicit occurrence's part number, by its id without the `@`
    subassemblies: frozenset[str] | None
    joints: frozenset[str] | None
    steps: Mapping[str, JsonMap] | None  # each assembly step by its id
    interfaces: frozenset[str] | None
    # each occurrence's resolved role and context group, by its id; empty when the roles can't resolve
    roles: Mapping[str, tuple[Role, ContextGroup | None]]

    def has_part(self, pn: str) -> bool:
        return pn in self.parts or pn in self.unread_parts

    def role(self, ref: str) -> tuple[Role, ContextGroup | None] | None:
        """The role and context group of the occurrence `ref` names (a PN for an implicit one), or its part's
        default (rules/roles.py): an existing part is context in the existing group, any other a product."""
        ident = ref[1:] if ref.startswith("@") else ref
        if ident in self.roles:
            return self.roles[ident]
        part = self.parts.get(ref)
        if part is None:
            return None
        return (
            (Role.context, ContextGroup.existing)
            if part.get("make_buy") == "existing"
            else (Role.product, None)
        )

    def sourcing(self, ref: str) -> str | None:
        """The make_buy of the part `ref` names, directly or through its occurrence; None when unknown."""
        pn = (self.occurrences or {}).get(ref[1:]) if ref.startswith("@") else ref
        part = self.parts.get(pn) if pn is not None else None
        return None if part is None else part.get("make_buy")


def _unavailable(read: RecordRead, path: str) -> bool:
    """Whether the document at `path` exists but didn't read: its own finding names it."""
    return path in read.refused_paths or any(found.path == path for found in read.errors)


def _unread_parts(read: RecordRead) -> frozenset[str]:
    unread = set(read.refused_parts)
    prefix, suffix = f"{documents.PARTS_DIR}/", "/part.yaml"
    for found in read.errors:
        if found.path.startswith(prefix) and found.path.endswith(suffix):
            unread.add(found.path[len(prefix) : -len(suffix)])
    return frozenset(unread - read.parts.keys())


def _targets(node: Any) -> Iterator[JsonMap]:
    """Every object in `node` that names a part's feature: a `{PN, feature}` with both as text."""
    if isinstance(node, Mapping):
        if isinstance(node.get("PN"), str) and isinstance(node.get("feature"), str):
            yield node
        for value in node.values():
            yield from _targets(value)
    elif isinstance(node, list):
        for value in node:
            yield from _targets(value)


def _fits(node: Any) -> Iterator[tuple[JsonMap, JsonMap]]:
    """The hole and shaft of every fit in `node`: an object that holds both as targets."""
    if isinstance(node, Mapping):
        hole, shaft = node.get("hole"), node.get("shaft")
        if isinstance(hole, Mapping) and isinstance(shaft, Mapping):
            yield hole, shaft
        for value in node.values():
            yield from _fits(value)
    elif isinstance(node, list):
        for value in node:
            yield from _fits(value)


def _surfaces(part: JsonMap) -> list[JsonMap]:
    surfaces = (part.get("intent") or {}).get("critical_surfaces")
    return (
        [surface for surface in surfaces if isinstance(surface, Mapping)]
        if isinstance(surfaces, list)
        else []
    )


def _part_features(pn: str, part: JsonMap) -> Iterator[tuple[str, str | None, str | None]]:
    """Each feature `part` declares, with the region and the callout kind the declaration gives, if any."""
    drawing = part.get("drawing") or {}
    for name, intent in (drawing.get("features") or {}).items():
        yield name, None, "thread" if isinstance(intent, Mapping) and "thread" in intent else None
    for datum in (drawing.get("datum_features") or {}).values():
        if isinstance(datum, Mapping) and isinstance(datum.get("feature"), str):
            yield datum["feature"], None, None
    for surface in _surfaces(part):
        yield (
            surface["feature"],
            surface.get("region"),
            "sealing_face" if surface.get("role") == "seal" else None,
        )


class _Declared:
    """The features, regions and kinds the record declares, gathered across its documents."""

    def __init__(self) -> None:
        self.features: set[Feature] = set()
        self.regions: set[tuple[str, str, str]] = set()
        self.kinds: dict[Feature, set[str]] = {}

    def add(self, pn: str, feature: str, region: str | None = None, kind: str | None = None) -> None:
        self.features.add((pn, feature))
        if isinstance(region, str):
            self.regions.add((pn, feature, region))
        if kind is not None:
            self.kinds.setdefault((pn, feature), set()).add(kind)

    def add_target(self, target: JsonMap, *kinds: str) -> None:
        if isinstance(target.get("PN"), str) and isinstance(target.get("feature"), str):
            for kind in kinds or (None,):
                self.add(target["PN"], target["feature"], target.get("region"), kind)


def _declared(read: RecordRead, parts: Mapping[str, JsonMap]) -> _Declared:
    declared = _Declared()
    for pn, part in parts.items():
        for feature, region, kind in _part_features(pn, part):
            declared.add(pn, feature, region, kind)
    if read.interfaces is not None:
        document = as_json(read.interfaces)
        for target in _targets(document):
            declared.add_target(target)
        for hole, shaft in _fits(document):
            declared.add_target(hole, "fit", "hole")
            declared.add_target(shaft, "fit")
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


def _interface_ids(read: RecordRead) -> frozenset[str] | None:
    if read.interfaces is not None:
        return frozenset(interface.id for interface in read.interfaces.interfaces)
    return None if _unavailable(read, documents.INTERFACES.path) else frozenset()


def index(read: RecordRead, resolved: Mapping[str, ResolvedOccurrence] | None) -> RecordIndex:
    """The ids of the record `read`; `resolved` is its role resolution, None where that can't run."""
    parts = {pn: as_json(part) for pn, part in read.parts.items()}
    declared = _declared(read, parts)
    assembly = _assembly_ids(read)
    return RecordIndex(
        parts=parts,
        unread_parts=_unread_parts(read),
        features=frozenset(declared.features),
        regions=frozenset(declared.regions),
        kinds={feature: frozenset(kinds) for feature, kinds in declared.kinds.items()},
        occurrences=assembly.occurrences,
        subassemblies=assembly.subassemblies,
        joints=assembly.joints,
        steps=assembly.steps,
        interfaces=_interface_ids(read),
        roles={ident: (found.role, found.context_group) for ident, found in (resolved or {}).items()},
    )
