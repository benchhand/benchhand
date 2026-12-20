# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""What the selection rules read: the typed record's profiles and candidates, indexed once, and the parts each
requirement is on (spec 013 FR-014, FR-025). The record is read by `selection.reader`, and requirements resolve to
parts through `selection.occurrences`; this module opens no file and walks no assembly of its own."""

from __future__ import annotations

from dataclasses import dataclass

from benchhand_contracts.models.record import (
    manufacturing_capabilities_schema as capabilities_schema,
)
from benchhand_contracts.models.record import (
    manufacturing_materials_schema as materials_schema,
)
from benchhand_contracts.models.record import (
    manufacturing_selection_schema as selection_schema,
)
from benchhand_contracts.models.record import part_schema, product_schema

from benchhand_core.record import documents
from benchhand_core.record.finding import pointer
from benchhand_core.record.model import Record
from benchhand_core.record.rules.assembly import Occurrence
from benchhand_core.record.selection.occurrences import (
    Placement,
    RequirementParts,
    occurrence_of,
    placement,
    requirement_parts,
)
from benchhand_core.record.selection.rules.links import (
    interface_ends,
    interface_links,
    load_links,
    part_links,
)

MaterialProfile = materials_schema.Profile
CapabilityProfile = capabilities_schema.Profile
Candidate = selection_schema.Candidate
CandidatePart = selection_schema.CandidatePart
Step = selection_schema.Step
Part = part_schema.Part
SelectionDocument = selection_schema.ManufacturingSelection
MaterialsDocument = materials_schema.ManufacturingMaterials
CapabilitiesDocument = capabilities_schema.ManufacturingCapabilities


@dataclass(frozen=True)
class PartView:
    """One part of one candidate, with the part record it names. `part` is None when the record holds none,
    which is the case for a part the candidate proposes."""

    candidate: Candidate
    cpart: CandidatePart
    part: Part | None


@dataclass(frozen=True)
class Context:
    """The record as the rules read it. `equipment` is the capability ids the use case lists as available, or None
    when it states no list (unknown or not applicable). `requirement_parts` carries the occurrence resolver's
    findings. `part_requirements` is the requirement ids each record part's intent names, or an interface that
    ends at it, and `interface_requirements` those each interface's functional contract names. `linked` is
    every requirement id a part or an interface with every end resolved names; a candidate's own proposed parts
    are not in it, as they belong to that candidate alone. `candidates` are the candidates the rules assess: a part
    entry that names existing equipment is dropped from each, and a candidate left with none is in `dropped`
    (ids) instead, as it makes and buys nothing (prototype #333)."""

    record: Record
    materials: dict[str, MaterialProfile]
    capabilities: dict[str, CapabilityProfile]
    equipment: frozenset[str] | None
    requirement_parts: RequirementParts
    part_requirements: dict[str, frozenset[str]]
    interface_requirements: dict[str, frozenset[str]]
    linked: frozenset[str]
    candidates: list[Candidate]
    dropped: frozenset[str]


def _assessed_candidates(record: Record) -> tuple[list[Candidate], frozenset[str]]:
    """The recorded candidates with every part entry that names existing equipment removed, and the ids of the
    candidates that held nothing else. Existing equipment is outside the product: it is never assessed, ranked
    or given a material, route or make_buy."""
    document = record.manufacturing.get("selection")
    if not isinstance(document, SelectionDocument):
        return [], frozenset()
    existing = {pn for pn, part in record.parts.items() if part.make_buy is part_schema.MakeBuy.existing}
    kept: list[Candidate] = []
    dropped: set[str] = set()
    for candidate in document.candidates:
        parts = [cpart for cpart in candidate.parts if cpart.pn not in existing]
        if not parts:
            dropped.add(candidate.id)
        elif len(parts) < len(candidate.parts):
            kept.append(candidate.model_copy(update={"parts": parts}))
        else:
            kept.append(candidate)
    return kept, frozenset(dropped)


def _materials(record: Record) -> dict[str, MaterialProfile]:
    document = record.manufacturing.get("materials")
    return {} if not isinstance(document, MaterialsDocument) else {p.id: p for p in document.profiles}


def _capabilities(record: Record) -> dict[str, CapabilityProfile]:
    document = record.manufacturing.get("capabilities")
    return {} if not isinstance(document, CapabilitiesDocument) else {p.id: p for p in document.profiles}


def _equipment(record: Record) -> frozenset[str] | None:
    listed = record.product.use_case.capability.equipment
    return frozenset(listed.root) if isinstance(listed, product_schema.Equipment) else None


def _interface_requirements(record: Record) -> dict[str, frozenset[str]]:
    return {i.id: frozenset(interface_links(i)) for i in record.interfaces.interfaces}


def _end_part(record: Record, placed: Placement, ref: str) -> str | None:
    """The part an interface end names: a part number the record holds, an `@occurrence` through the placement.
    None when the end establishes no part: an occurrence that resolves to none, or a bare name that is no part of
    the record, such as a stale part number or an assembly name."""
    if not ref.startswith("@"):
        return ref if ref in record.parts else None
    found = occurrence_of(placed, ref, pointer("interfaces"), path=documents.INTERFACES.path)
    return found.pn if isinstance(found, Occurrence) else None


def _part_requirements(record: Record, placed: Placement) -> tuple[dict[str, frozenset[str]], frozenset[str]]:
    """The requirement ids each part is named by, and every id something links to a part. An interface's
    requirements are on the parts its ends resolve to; they count as linked only when every end resolves, so
    that an end that names no part never takes a requirement off the product."""
    loads = load_links(record.product.use_case.loads)
    found = {pn: part_links(part, loads) for pn, part in record.parts.items()}
    linked: set[str] = set().union(*found.values())
    for interface in record.interfaces.interfaces:
        ends = [_end_part(record, placed, ref) for ref in interface_ends(interface)]
        links = interface_links(interface)
        for pn in ends:
            if pn is not None:
                found.setdefault(pn, set()).update(links)
        if None not in ends:
            linked |= links
    return {pn: frozenset(ids) for pn, ids in found.items()}, frozenset(linked)


def context(record: Record) -> Context:
    """The rules' view of `record`."""
    placed = placement(record)
    parts = requirement_parts(record.requirements, record.interfaces, placed)
    by_part, linked = _part_requirements(record, placed)
    by_interface = _interface_requirements(record)
    candidates, dropped = _assessed_candidates(record)
    return Context(
        record,
        _materials(record),
        _capabilities(record),
        _equipment(record),
        parts,
        by_part,
        by_interface,
        linked,
        candidates,
        dropped,
    )
