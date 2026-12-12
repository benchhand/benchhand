# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The outcomes the record itself decides as `not_applicable`, keyed by obligation id, each with its reason
(spec 006 FR-005, research R7).

An existing part (`make_buy: existing`) is equipment the customer provides: nothing is bought, routed, processed,
formed or manufactured for it. Its `existing.purchase`, `.route`, `.process`, `.form` and `.manufacture`
obligations are therefore decided here, one per group at its PN, rather than left for a producer. Its interface,
clearance, sweep and access obligations are not: they come from the interfaces and the steps as before.

The `existing.` prefix is a record family (`fingerprints.RECORD_FAMILIES`): a decided row is recomputed on every
read, so it is never stale, and a producer naming one is unexpected.
"""

from __future__ import annotations

from dataclasses import dataclass

from benchhand_core.record.evidence.view import RecordView

NOT_APPLICABLE = "not_applicable"
EXISTING_FAMILIES = (
    "existing.purchase",
    "existing.route",
    "existing.process",
    "existing.form",
    "existing.manufacture",
)
# The role an existing part resolves to unless an occurrence or its subassembly states another (research R4).
EXISTING_ROLE = "context"
EXISTING_REASON = f"existing equipment (role `{EXISTING_ROLE}`): the customer provides it"


@dataclass(frozen=True)
class Decided:
    """One outcome the record decides: its result and the reason it gives."""

    result: str
    reason: str


def existing_parts(record: RecordView) -> tuple[str, ...]:
    """The part numbers of the record's existing parts, sorted."""
    return tuple(pn for pn, part in sorted(record.parts.items()) if part.get("make_buy") == "existing")


def record_decided(record: RecordView) -> dict[str, Decided]:
    """Every obligation id the record decides as not applicable, with its reason."""
    return {
        f"{family}@{pn}": Decided(NOT_APPLICABLE, EXISTING_REASON)
        for pn in existing_parts(record)
        for family in EXISTING_FAMILIES
    }
