# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The decisions of a selection (spec 013 FR-007, FR-009): one per part, holding each candidate that names the
part, its result per hard constraint and requirement, and the recommendation among them. With no feasible
candidate the recommendation names the route families not yet considered (FR-017). Candidates for different
parts are separate decisions, each ranked on its own. Decisions are sorted by part, candidates by id and
evaluations by subject id (FR-018)."""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass

from benchhand_contracts.models.record import common_schema
from benchhand_contracts.models.record import selection_assessment_schema as assessment

from benchhand_core.record.finding import Finding
from benchhand_core.record.selection.rules.constraints import route_results
from benchhand_core.record.selection.rules.context import Context, PartView
from benchhand_core.record.selection.rules.eligibility import (
    Assessed,
    Status,
    candidate_status,
    choice_eliminated,
    ranked,
    recommend,
)
from benchhand_core.record.selection.rules.families import not_considered
from benchhand_core.record.selection.rules.optics import see_through
from benchhand_core.record.selection.rules.proposed import part_results
from benchhand_core.record.selection.rules.requirements import requirement_results
from benchhand_core.record.selection.rules.results import Judged


@dataclass(frozen=True)
class Judgement:
    """The decisions of a record and the findings the rules raised: the occurrence resolver's, and each recorded
    final choice that is eliminated."""

    decisions: list[assessment.SelectionDecision]
    findings: list[Finding]


def _views(ctx: Context) -> dict[str, list[PartView]]:
    """Each part with a candidate on it, and the candidate parts on it."""
    found: dict[str, list[PartView]] = {}
    for candidate in ctx.candidates:
        for cpart in candidate.parts:
            found.setdefault(cpart.pn, []).append(PartView(candidate, cpart, ctx.record.parts.get(cpart.pn)))
    return found


def _assess(ctx: Context, view: PartView) -> Assessed:
    results = [
        *part_results(view),
        *route_results(ctx, view),
        *see_through(ctx, view),
        *requirement_results(ctx, view),
    ]
    return Assessed(view.candidate, tuple(results), candidate_status(results))


def _evaluations(results: Sequence[Judged]) -> list[assessment.SelectionEvaluation]:
    return sorted((j.result for j in results), key=lambda result: result.subject.id)


def _candidate(view: PartView, assessed: Assessed) -> assessment.SelectionCandidate:
    return assessment.SelectionCandidate(
        id=view.candidate.id,
        route=[common_schema.RouteKind(step.kind.root) for step in view.cpart.route],
        material=view.cpart.material_profile,
        evaluations=_evaluations(assessed.results),
        status=assessed.status,
    )


def _decision(ctx: Context, pn: str, views: list[PartView], *, ready: bool) -> assessment.SelectionDecision:
    assessed = [(view, _assess(ctx, view)) for view in sorted(views, key=lambda v: v.candidate.id)]
    preferences = ctx.record.requirements.preferences or []
    order = ranked([a for _, a in assessed], {p.id: p.weight for p in preferences})
    feasible = any(a.status is Status.final for _, a in assessed)
    families = [] if feasible else not_considered(view.candidate for view, _ in assessed)
    return assessment.SelectionDecision(
        part=pn,
        candidates=[_candidate(view, a) for view, a in assessed],
        recommendation=recommend(order, ready=ready, families_not_considered=families),
    )


def judge(ctx: Context, *, ready: bool) -> Judgement:
    """The decision of every part a candidate names, and the findings. `ready` says whether the use case supports
    a final choice (FR-008); while it doesn't, no recommendation is final."""
    views = _views(ctx)
    decisions = [_decision(ctx, pn, views[pn], ready=ready) for pn in sorted(views)]
    findings = [*ctx.requirement_parts.findings, *choice_eliminated(ctx, decisions)]
    return Judgement(decisions, findings)
