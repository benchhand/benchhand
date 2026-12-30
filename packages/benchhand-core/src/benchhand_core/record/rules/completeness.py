# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""Completeness (FR-016 to FR-018): the part folders no occurrence uses, and the placed part numbers with no BOM
row. `completeness` is the one definition that validate and the build call, so both give one verdict, and the two
message functions are the words both use. `check` gives validate's findings.

A check runs only on inputs that read (FR-043). When assembly.yaml doesn't read or its inventory is refused,
neither check runs; when bom.csv doesn't read, the BOM-row check doesn't run. Each check that doesn't run, with
something to check, is named by one `record.check_skipped` (FR-027). A missing input never counts as empty. A part
folder whose part.yaml doesn't read has the reader's finding, so neither check sees it (FR-026). A placed part
number with no part record needs a BOM row like any other, unless another finding already names it: an explicit
occurrence's `assembly.unknown_part`, the reader's finding on its part.yaml, or, in a record with no part record
yet, the template's placeholder. A finding names part numbers and record paths only (FR-040).

The pin's build refuses "parts not connected to the ground" (cad-record `assembly_data.py`): a part placed but
joined to nothing. That is a different condition from an unused part folder, which no occurrence places at all, and
this rule doesn't judge it.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass

from benchhand_core.record import documents
from benchhand_core.record.finding import Finding, error, info
from benchhand_core.record.rules import roles
from benchhand_core.record.rules.assembly import TOO_LARGE_REASON, Inventory
from benchhand_core.record.store import RecordRead

ASSEMBLY = documents.ASSEMBLY.path
BOM = documents.BOM.path
UNUSED_PART = "record.unused_part"
MISSING_PART = "bom.missing_part"
UNUSED_CHECK = "unused-part-folder check"
BOM_ROW_CHECK = "BOM-row check"
BOM_REFUSED_REASON = (
    f"{BOM} is past a work limit, so it was not read"  # the one skip of each check that needs it
)


@dataclass(frozen=True)
class Completeness:
    """The part numbers each check reports, or None for a check that didn't run because an input didn't read."""

    unused_parts: frozenset[str] | None
    missing_bom_rows: frozenset[str] | None


def part_folder(pn: str) -> str:
    return f"{documents.PARTS_DIR}/{pn}"


def unused_part_message(pn: str) -> str:
    return f"part folder {part_folder(pn)} is used by no occurrence in {ASSEMBLY}"


def missing_bom_row_message(pn: str) -> str:
    return f"{pn} is placed in {ASSEMBLY} but has no row in {BOM}"


def _covered(read: RecordRead, placed: Inventory) -> frozenset[str]:
    """The placed part numbers with no part record whose fault another finding already names (FR-026): an explicit
    occurrence's `assembly.unknown_part`, or the reader's finding on a part.yaml that doesn't read. A record with no
    part record at all is the project template's placeholder, which the stage-document check's `record.check_skipped`
    names on parts/."""
    unrecorded = {
        occurrence.pn for occurrence in placed.occurrences.values() if occurrence.pn not in read.parts
    }
    if not read.parts:
        return frozenset(unrecorded)
    unread = {error.path for error in read.errors}
    return frozenset(
        pn
        for pn in unrecorded
        if any(occurrence.explicit for occurrence in placed.of(pn)) or documents.part(pn).path in unread
    )


def unread_parts(read: RecordRead, resolved: Mapping[str, roles.ResolvedOccurrence]) -> frozenset[str]:
    """The placed part numbers whose part.yaml exists but didn't read: each has no part record, and the reader's
    finding names its path. Such a part is refused, never absent (FR-026)."""
    unread = {error.path for error in read.errors}
    return frozenset(
        found.pn
        for found in resolved.values()
        if found.pn not in read.parts and documents.part(found.pn).path in unread
    )


def _placed_parts(
    read: RecordRead, placed: Inventory, resolved: Mapping[str, roles.ResolvedOccurrence]
) -> frozenset[str]:
    """The placed part numbers that need a BOM row: each one a product or kit occurrence places, unless another
    finding already names it. A context or tooling occurrence places none (spec 006 FR-002, FR-048); each role is
    the role resolver's."""
    placed_pns = frozenset(
        occurrence.pn
        for ident, occurrence in placed.occurrences.items()
        if resolved[ident].role in roles.BOM_ROLES
    )
    return placed_pns - _covered(read, placed)


def resolution(read: RecordRead, placed: Inventory | None) -> dict[str, roles.ResolvedOccurrence] | None:
    """The role resolution of `placed`'s occurrences, or None where it can't run: no assembly.yaml, or an
    inventory that is refused or past the size budget."""
    if read.assembly is None or placed is None or placed.refused:
        return None
    return roles.resolve_occurrences(read.assembly, read.parts, placed)


def completeness(
    read: RecordRead,
    placed: Inventory | None,
    resolved: Mapping[str, roles.ResolvedOccurrence] | None = None,
) -> Completeness:
    """The unused part folders and the placed part numbers with no BOM row of the record `read`; `placed` is its
    assembly's inventory, or None when assembly.yaml did not read. `resolved` is the role resolution of `placed`,
    resolved here when not given."""
    if placed is None or placed.refused:
        return Completeness(unused_parts=None, missing_bom_rows=None)
    if resolved is None:
        resolved = resolution(read, placed) or {}
    used = {occurrence.pn for occurrence in placed.occurrences.values()}
    unused = frozenset(pn for pn in read.parts if pn not in used)
    if read.bom is None:
        return Completeness(unused_parts=unused, missing_bom_rows=None)
    rows = {row.pn for row in read.bom}
    return Completeness(unused_parts=unused, missing_bom_rows=_placed_parts(read, placed, resolved) - rows)


def _skipped(check: str, path: str, why: str) -> Finding:
    return info("record.check_skipped", path, f"{check} skipped: {why}")


def _unchecked_reason(placed: Inventory | None) -> str:
    if placed is None:
        return f"{ASSEMBLY} doesn't read"
    return TOO_LARGE_REASON if placed.too_large else f"{ASSEMBLY}'s occurrences don't normalize"


def _skips(read: RecordRead, placed: Inventory | None) -> list[Finding]:
    """The checks `completeness` didn't run that had something to check: a part record, or a placed part."""
    if placed is None or placed.refused:
        if read.parts:
            why = _unchecked_reason(placed)
            return [_skipped(UNUSED_CHECK, ASSEMBLY, why), _skipped(BOM_ROW_CHECK, ASSEMBLY, why)]
        if BOM in read.refused_paths:  # no part record to judge, but the refused BOM is still a named skip
            return [_skipped(BOM_ROW_CHECK, BOM, BOM_REFUSED_REASON)]
        return []
    if read.bom is not None:
        return []
    if BOM in read.refused_paths:
        return [_skipped(BOM_ROW_CHECK, BOM, BOM_REFUSED_REASON)]
    # The skip follows BOM availability, not the roles: a context or tooling-only assembly still has a check that
    # didn't run (FR-043), so any placed part number no other finding names counts.
    if {occurrence.pn for occurrence in placed.occurrences.values()} - _covered(read, placed):
        return [_skipped(BOM_ROW_CHECK, BOM, f"{BOM} doesn't read")]
    return []


def check(
    read: RecordRead,
    placed: Inventory | None,
    resolved: Mapping[str, roles.ResolvedOccurrence] | None = None,
) -> list[Finding]:
    """Validate's completeness findings: one per unused part folder and per placed part number with no BOM row,
    and one skip per check that didn't run."""
    result = completeness(read, placed, resolved)
    findings = _skips(read, placed)
    for pn in sorted(result.unused_parts or ()):
        findings.append(error(UNUSED_PART, part_folder(pn), unused_part_message(pn), subject=pn))
    for pn in sorted(result.missing_bom_rows or ()):
        findings.append(error(MISSING_PART, BOM, missing_bom_row_message(pn), subject=pn))
    return findings
