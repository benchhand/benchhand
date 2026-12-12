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

Three step rows are decided the same way (spec 006 FR-020, FR-021, FR-026, research R7):

- a `place` step's `assembly.joint` is `not_applicable`, with one of FR-020's three reasons: the retaining step ids,
  the open fact with its authored reason, or an exempt placement (a context, tooling or kit part) with no retainer.
  A place with none of the three, such as a product part with no `retained_by`, gets no row and stays unknown;
- a `bench` step's `assembly.access` is `not_applicable`: it moves nothing;
- a `hold` that names no tool, in neither `tools` nor `tool_access`, has a `not_applicable` `assembly.access`. One that
  names a tool either way gets no row here: it stays open for the access check (Phase 4, spec 31), which gives the uncited-tool advisory row and measures a cited
  tool.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any

from benchhand_core.record.evidence.view import RecordView, items, mapping
from benchhand_core.record.rules.assembly import Inventory
from benchhand_core.record.rules.assembly_steps import Placement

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
BENCH_REASON = "a bench step moves nothing"
EXEMPT_REASON = "an exempt placement: the part is a context, tooling or kit part, which needs no retainer"
HOLD_REASON = "the hold names no tool, so nothing reaches the part"


@dataclass(frozen=True)
class Decided:
    """One outcome the record decides: its result and the reason it gives."""

    result: str
    reason: str


def existing_parts(record: RecordView) -> tuple[str, ...]:
    """The part numbers of the record's existing parts, sorted."""
    return tuple(pn for pn, part in sorted(record.parts.items()) if part.get("make_buy") == "existing")


def _place_reason(place: Placement) -> str | None:
    """FR-020's reason for a place step's joint, None when the step has none of its three forms."""
    stated = place.retained_by
    if isinstance(stated, tuple):
        return f"retained by {', '.join(stated)}"
    if isinstance(stated, Mapping):
        return f"retained_by is {stated.get('status')}: {stated.get('reason')}"
    if place.exempt and place.role is not None:
        return EXEMPT_REASON
    return None


def _step_row(step: Mapping[str, Any], places: Mapping[str, Placement]) -> tuple[str, Decided] | None:
    """The obligation id and outcome the record decides for one step, None when it decides none."""
    ident, kind = step.get("id"), step.get("kind")
    if kind == "bench":
        return f"assembly.access@op:{ident}", Decided(NOT_APPLICABLE, BENCH_REASON)
    if kind == "hold" and not (step.get("tools") or step.get("tool_access")):
        return f"assembly.access@op:{ident}", Decided(NOT_APPLICABLE, HOLD_REASON)
    place = places.get(ident) if kind == "place" and isinstance(ident, str) else None
    reason = None if place is None else _place_reason(place)
    return None if reason is None else (f"assembly.joint@op:{ident}", Decided(NOT_APPLICABLE, reason))


def _step_rows(record: RecordView, places: Mapping[str, Placement]) -> dict[str, Decided]:
    rows = (_step_row(mapping(step), places) for step in items(record.operations))
    return dict(row for row in rows if row is not None)


def record_decided(record: RecordView, places: Mapping[str, Placement] | None = None) -> dict[str, Decided]:
    """Every obligation id the record decides as not applicable, with its reason. `places` is each place step's
    Placement (`assembly_steps.placements`); without it no place step's joint is decided."""
    rows = {
        f"{family}@{pn}": Decided(NOT_APPLICABLE, EXISTING_REASON)
        for pn in existing_parts(record)
        for family in EXISTING_FAMILIES
    }
    return {**rows, **_step_rows(record, places or {})}


def held_parts(places: Mapping[str, Placement], placed: Inventory) -> dict[str, tuple[str, ...]]:
    """Each retaining step id -> the part numbers of the parts its place steps hold, sorted (FR-020). Only an id
    FR-018 accepts counts, so an open fact or an invalid id gives no coverage."""
    held: dict[str, set[str]] = {}
    for place in places.values():
        occurrence = placed.occurrences.get(place.held) if place.held is not None else None
        if occurrence is None:
            continue
        for retainer in place.retainers:
            held.setdefault(retainer, set()).add(occurrence.pn)
    return {retainer: tuple(sorted(pns)) for retainer, pns in held.items()}
