# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The BOM's reconciliation with the assembly and each made part's manufacturing outputs: the two record facts the
shipped flow reads at the `bom` edge and the design freeze (spec 001, data-model.md, RecordFacts `bom.reconciled`
and `made_parts`; FR-072, "every applicable output is sealed in the version").

`bom_reconciled(record)` holds only when the BOM and assembly.yaml agree in full, by the rules validate reports
them with (spec 006, FR-011, FR-016 to FR-018 and FR-048), and with none of validate's allowances for an unfinished
record: the inventory builds and is not refused, with no error of its own; the nesting check finds no unknown parent,
cycle or repeated final-assembly marker, and no occurrence's chain stops short of the assembly frame; every
occurrence, the template's implicit placeholder included, names a part record (validate leaves a placeholder with no
part record to `record.no_parts`); the BOM has a row that names a part record; every part number a product or kit
occurrence places has a BOM row; every BOM row names a part or an assembly, states what its part record states and
counts what assembly.yaml places (`bom.check`); and every BOM row names a part record that a product or kit
occurrence places. A row's level proves no assembly: the record gives neither the assembly nor a subassembly a PN
(a subassembly's id is no PN), so a level-0 or header row whose PN has no part record resolves to nothing and the
BOM doesn't reconcile, though `bom.check` exempts it. An assembly that places nothing reconciles only for a product that is one bought part, which the BOM
lists alone. Any other outcome, a check that couldn't run included, is not reconciled (fail closed).

`made_part_outputs(record, parts, geometry)` judges each made part of the record (`make_buy: make`) on the parts of a
sealed version, as spec 003's sealed-version reader lists them (`storage.parts.read_version_parts`): its outputs are
complete only when the version lists the part at the record's revision, built from the model source the part has now
(`geometry`, by the approval's own comparison, `flow.snapshot.model_source_moved`), with every file a build stages
for it (`kernel.staging.part_output_paths`: its STEP, GLB and build record, and its manufacturing STEP when its record
declares a different manufacturing state), each one present and verified in this clone. No version, a prototype
version (whose parts list no outputs), a part the version doesn't list, a revision that differs, a model source
edited since the seal at the same revision, or an output whose bytes aren't here reads incomplete. The prototype's
STL and 3MF are exports (spec 016, FR-030), which no seal holds, so they aren't asked for here.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence

from benchhand_contracts.models.record.part_schema import Relationship
from benchhand_contracts.models.version.parts_schema import SealedPart

from benchhand_core.flow.snapshot import model_source_moved
from benchhand_core.kernel.staging import part_output_paths
from benchhand_core.record.finding import Finding, Severity
from benchhand_core.record.model import Part, Record
from benchhand_core.record.rules import bom, nesting, roles
from benchhand_core.record.rules.assembly import Inventory, inventory

__all__ = ["bom_reconciled", "made_part_outputs", "made_parts", "required_outputs"]

_BUILD = "build/"


def _errors(findings: Sequence[Finding]) -> bool:
    return any(found.severity is Severity.error for found in findings)


def _assembly_sound(record: Record, placed: Inventory, problems: Sequence[Finding]) -> bool:
    """Whether the inventory and the nesting of `record`'s assembly stand with no error, and every occurrence, an
    implicit one of a subassembly's parts list included, names a part record."""
    if placed.refused or placed.incomplete_ancestry or _errors(problems):
        return False
    if _errors(nesting.check(record.assembly, placed)):
        return False
    return all(occurrence.pn in record.parts for occurrence in placed.occurrences.values())


def _single_bought_part(record: Record) -> bool:
    """Whether `record`, whose assembly places nothing, is a product of one bought part that the BOM lists alone."""
    if len(record.parts) != 1 or [row.pn for row in record.bom] != list(record.parts):
        return False
    (part,) = record.parts.values()
    return part.make_buy.value == "buy"


def _rows_match(record: Record, placed: Inventory, resolved: Mapping[str, roles.ResolvedOccurrence]) -> bool:
    """Whether the BOM rows and the product and kit occurrences name the same part records, with `bom.check`'s
    states and counts. Every row must name a part record: no record field gives the assembly or a subassembly a PN,
    so a row that names none, at level 0 or as a header, resolves to no assembly and proves nothing (fail closed)."""
    in_bom = {
        occurrence.pn
        for ident, occurrence in placed.occurrences.items()
        if ident in resolved and resolved[ident].role in roles.BOM_ROLES
    }
    rows = {row.pn for row in record.bom}
    if not rows or not rows <= record.parts.keys() or not in_bom <= rows:
        return False
    if any(row.pn not in in_bom for row in record.bom):
        return False
    return not _errors(bom.check(record.bom, record.parts, placed, frozenset(), resolved))


def bom_reconciled(record: Record) -> bool:
    """Whether the BOM of `record` reconciles with its assembly (module docstring)."""
    placed, problems = inventory(record.assembly, record.parts)
    if not _assembly_sound(record, placed, problems):
        return False
    if not placed.occurrences:
        return _single_bought_part(record) and not _errors(
            bom.check(record.bom, record.parts, placed, frozenset(), {})
        )
    resolved = roles.resolve_occurrences(record.assembly, record.parts, placed)
    return _rows_match(record, placed, resolved)


def made_parts(record: Record) -> list[str]:
    """The part numbers of `record`'s made parts, in order."""
    return sorted(pn for pn, part in record.parts.items() if part.make_buy.value == "make")


def required_outputs(pn: str, part: Part) -> tuple[str, ...]:
    """The version manifest's `files` keys a sealed version must hold for made part `pn`, whose record is `part`."""
    different = part.manufacture is not None and part.manufacture.relationship is Relationship.different
    return tuple(_BUILD + path for path in part_output_paths(pn, manufacture=different))


def _complete(pn: str, part: Part, sealed: SealedPart | None, geometry: Mapping[str, str | None]) -> bool:
    if sealed is None or sealed.rev != part.rev:
        return False
    if model_source_moved(pn, geometry, {pn: sealed.source_sha256}):
        return False
    present = {output.path for output in sealed.outputs if output.present}
    return all(path in present for path in required_outputs(pn, part))


def made_part_outputs(
    record: Record, parts: Sequence[SealedPart] | None, geometry: Mapping[str, str | None]
) -> dict[str, bool]:
    """Each made part of `record`, in order, with whether its manufacturing outputs are complete in the sealed version
    whose parts are `parts`, against `geometry`, PN -> the sha256 of each part's model source as it reads now; None,
    no version read, leaves every one incomplete."""
    sealed = {part.pn: part for part in parts or ()}
    return {pn: _complete(pn, record.parts[pn], sealed.get(pn), geometry) for pn in made_parts(record)}
