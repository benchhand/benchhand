# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""Selection coverage (spec 013 FR-013; IR-070): what the record's selection settles counts only from the chosen
alternative of each decision. The chosen candidate is the one a confirmed `selection.yaml` records as primary when
it is a candidate of the decision, else the decision's recommended primary. A part only a rejected alternative
names is not selected, and a requirement that only a rejected alternative's evidence covers is open: another
alternative's evidence never counts toward the chosen one."""

from __future__ import annotations

from collections.abc import Sequence

from benchhand_contracts.models.record import manufacturing_selection_schema as selection_schema
from benchhand_contracts.models.record import part_schema
from benchhand_contracts.models.record import selection_assessment_schema as assessment

from benchhand_core.record.selection.rules.context import Context, SelectionDocument

Decision = assessment.SelectionDecision
OPEN_OUTCOMES = frozenset({assessment.Outcome.fail, assessment.Outcome.unknown})


def confirmed_primary(ctx: Context) -> str | None:
    """The primary a confirmed `selection.yaml` records; None while the selection is not confirmed."""
    document = ctx.record.manufacturing.get("selection")
    if (
        not isinstance(document, SelectionDocument)
        or document.status is not selection_schema.Status.confirmed
    ):
        return None
    return document.recommendation.primary if document.recommendation is not None else None


def chosen(ctx: Context, decision: Decision) -> assessment.SelectionCandidate | None:
    """The decision's chosen candidate, or None when every candidate is eliminated and none is confirmed."""
    candidates = {c.id: c for c in decision.candidates}
    confirmed = confirmed_primary(ctx)
    wanted = confirmed if confirmed in candidates else decision.recommendation.primary
    return candidates.get(wanted) if wanted is not None else None


def unselected(ctx: Context, decisions: Sequence[Decision]) -> list[str]:
    """The record's made parts that no decision's chosen candidate covers, sorted. Such a part's material and
    process choice is unknown."""
    selected = {d.part for d in decisions if chosen(ctx, d) is not None}
    made = {pn for pn, part in ctx.record.parts.items() if part.make_buy is part_schema.MakeBuy.make}
    return sorted(made - selected)


def open_requirements(ctx: Context, decision: Decision) -> list[str]:
    """The requirements the chosen candidate does not meet or has no evidence for, sorted. Only its own results
    count: a rejected alternative's pass leaves the requirement open. With no candidate chosen, every requirement a
    candidate of the decision is judged against is open."""
    found = chosen(ctx, decision)
    if found is None:
        return sorted(
            {
                e.subject.id
                for candidate in decision.candidates
                for e in candidate.evaluations
                if e.subject.kind is assessment.Kind.requirement
            }
        )
    return sorted(
        {
            e.subject.id
            for e in found.evaluations
            if e.subject.kind is assessment.Kind.requirement and e.outcome in OPEN_OUTCOMES
        }
    )
