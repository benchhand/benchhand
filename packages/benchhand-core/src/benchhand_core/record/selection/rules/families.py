# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The route families (spec 013 FR-017, FR-066). The list is closed and held once: `additive`, `hybrid`,
`machined`, `purchased` and `sheet`. A candidate's families come from the route kind that shapes each of its
parts, and it is `hybrid` when its parts reach more than one family. When no candidate of a decision is feasible,
the recommendation names the families no candidate has considered. A route kind that belongs to no family
(casting, moulding, extrusion) names none, but counts as a different family for `hybrid`."""

from __future__ import annotations

from collections.abc import Iterable

from benchhand_contracts.models.record import selection_assessment_schema as assessment

from benchhand_core.record.selection.rules.constraints import shaping_kind
from benchhand_core.record.selection.rules.context import Candidate, PartView

Family = assessment.RouteFamily
ROUTE_FAMILIES: tuple[Family, ...] = (
    Family.additive,
    Family.hybrid,
    Family.machined,
    Family.purchased,
    Family.sheet,
)
FAMILY_OF_KIND: dict[str, Family] = {
    "fdm": Family.additive,
    "resin": Family.additive,
    "cnc": Family.machined,
    "laser": Family.sheet,
    "waterjet": Family.sheet,
    "plasma": Family.sheet,
    "sheet_forming": Family.sheet,
    "purchased": Family.purchased,
}


def candidate_families(candidate: Candidate) -> frozenset[Family]:
    """The route families `candidate` covers: one per shaping route kind of its parts, and `hybrid` when its parts
    do not all share one."""
    per_part = {
        FAMILY_OF_KIND.get(shaping_kind(PartView(candidate, cpart, None)) or "") for cpart in candidate.parts
    }
    named = {family for family in per_part if family is not None}
    return frozenset(named | {Family.hybrid}) if len(per_part) > 1 else frozenset(named)


def not_considered(candidates: Iterable[Candidate]) -> list[Family]:
    """The families no candidate covers, in the order of `ROUTE_FAMILIES`."""
    considered = set().union(*(candidate_families(candidate) for candidate in candidates))
    return [family for family in ROUTE_FAMILIES if family not in considered]
