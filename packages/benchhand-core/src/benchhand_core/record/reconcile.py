# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The BOM's reconciliation with the assembly and each made part's manufacturing outputs: the two record facts the
shipped flow reads at the `bom` edge and the design freeze (spec 001, data-model.md, RecordFacts `bom.reconciled`
and `made_parts`; FR-072, "every applicable output is sealed in the version").

`bom_reconciled(record)` holds only when the BOM and assembly.yaml agree in full, by the rules validate reports
them with (spec 006, FR-016 to FR-018 and FR-048): the inventory builds and is not refused, with no error of its own
(an occurrence of an unknown part included); every part number a product or kit occurrence places has a BOM row
(`completeness`, `bom.missing_part`); every BOM row names a part or an assembly, states what its part record states
and counts what assembly.yaml places (`bom.check`); and every BOM row that names a part record is placed by a product
or kit occurrence. Any other outcome, a check that couldn't run included, is not reconciled (fail closed).

`made_part_outputs(record, parts)` judges each made part of the record (`make_buy: make`) on the parts of a sealed
version, as spec 003's sealed-version reader lists them (`storage.parts.read_version_parts`): its outputs are complete
only when the version lists the part at the record's revision with every file a build stages for it
(`kernel.staging.part_output_paths`: its STEP, GLB and build record, and its manufacturing STEP when its record
declares a different manufacturing state), each one present and verified in this clone. No version, a prototype
version (whose parts list no outputs), a part the version doesn't list, a revision that differs, or an output whose
bytes aren't here reads incomplete. The prototype's STL and 3MF are exports (spec 016, FR-030), which no seal holds,
so they aren't asked for here.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence

from benchhand_contracts.models.record.part_schema import Relationship
from benchhand_contracts.models.version.parts_schema import SealedPart

from benchhand_core.kernel.staging import part_output_paths
from benchhand_core.record.finding import Severity
from benchhand_core.record.model import Part, Record
from benchhand_core.record.rules import bom, completeness, roles
from benchhand_core.record.rules.assembly import Inventory, inventory
from benchhand_core.record.store import RecordRead

__all__ = ["bom_reconciled", "made_part_outputs", "made_parts", "required_outputs"]

_BUILD = "build/"


def _unplaced_rows(
    record: Record, placed: Inventory, resolved: Mapping[str, roles.ResolvedOccurrence]
) -> bool:
    """Whether a BOM row names a part record that no product or kit occurrence places."""
    in_bom = {
        occurrence.pn
        for ident, occurrence in placed.occurrences.items()
        if ident in resolved and resolved[ident].role in roles.BOM_ROLES
    }
    return any(row.pn in record.parts and row.pn not in in_bom for row in record.bom)


def bom_reconciled(record: Record) -> bool:
    """Whether the BOM of `record` reconciles with its assembly (module docstring)."""
    placed, problems = inventory(record.assembly, record.parts)
    if placed.refused or any(found.severity is Severity.error for found in problems):
        return False
    resolved = roles.resolve_occurrences(record.assembly, record.parts, placed)
    read = RecordRead(assembly=record.assembly, bom=record.bom, parts=record.parts)
    if completeness.completeness(read, placed, resolved).missing_bom_rows != frozenset():
        return False
    findings = bom.check(record.bom, record.parts, placed, frozenset(), resolved)
    if any(found.severity is Severity.error for found in findings):
        return False
    return not _unplaced_rows(record, placed, resolved)


def made_parts(record: Record) -> list[str]:
    """The part numbers of `record`'s made parts, in order."""
    return sorted(pn for pn, part in record.parts.items() if part.make_buy.value == "make")


def required_outputs(pn: str, part: Part) -> tuple[str, ...]:
    """The version manifest's `files` keys a sealed version must hold for made part `pn`, whose record is `part`."""
    different = part.manufacture is not None and part.manufacture.relationship is Relationship.different
    return tuple(_BUILD + path for path in part_output_paths(pn, manufacture=different))


def _complete(pn: str, part: Part, sealed: SealedPart | None) -> bool:
    if sealed is None or sealed.rev != part.rev:
        return False
    present = {output.path for output in sealed.outputs if output.present}
    return all(path in present for path in required_outputs(pn, part))


def made_part_outputs(record: Record, parts: Sequence[SealedPart] | None) -> dict[str, bool]:
    """Each made part of `record`, in order, with whether its manufacturing outputs are complete in the sealed version
    whose parts are `parts`; None, no version read, leaves every one incomplete."""
    sealed = {part.pn: part for part in parts or ()}
    return {pn: _complete(pn, record.parts[pn], sealed.get(pn)) for pn in made_parts(record)}
