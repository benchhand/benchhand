# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""Final-primary eligibility (spec 013 FR-009, FR-054, FR-065; RULE-34). Hard constraints eliminate before any
preference ranks: a candidate with a mandatory fail is eliminated, one with a mandatory unknown is conditional,
and the rest are final. Results combine in the order fail, unknown, pass, so a pass never offsets a fail or an
unknown. No score compensates a mandatory failure, a conditional candidate is never a final primary, and a
recorded final choice of an eliminated candidate is the finding `selection.choice_eliminated`."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass

from benchhand_contracts.models.record import selection_assessment_schema as assessment

from benchhand_core.record import documents
from benchhand_core.record.finding import Finding, error, pointer
from benchhand_core.record.selection.rules.context import Candidate, Context, SelectionDocument
from benchhand_core.record.selection.rules.results import Judged, Outcome

CHOICE_ELIMINATED = "selection.choice_eliminated"
SELECTION = documents.manufacturing("selection").path
Status = assessment.Status13
# The recorded roles that are the final choice. A fallback and a prototype are alternatives to it.
CHOICE_ROLES = ("primary", "end_use")


@dataclass(frozen=True)
class Assessed:
    """A candidate's results for one part, and the status they give."""

    candidate: Candidate
    results: tuple[Judged, ...]
    status: Status


def candidate_status(results: Sequence[Judged]) -> Status:
    """Eliminated by any mandatory fail, else conditional while any mandatory result is unknown, else final."""
    outcomes = {judged.result.outcome for judged in results if judged.mandatory}
    if Outcome.fail in outcomes:
        return Status.eliminated
    return Status.conditional if Outcome.unknown in outcomes else Status.final


def _scores(candidate: Candidate, weights: Mapping[str, float]) -> dict[str, float]:
    return {s.preference: s.score for s in candidate.preference_scores or [] if s.preference in weights}


def _tier(members: list[Assessed], weights: Mapping[str, float]) -> list[Assessed]:
    """The members of one status, best first: by the weighted score over the preferences that every member was
    scored on, then by id. Members with no common preference score by id alone."""
    scored = {a.candidate.id: _scores(a.candidate, weights) for a in members}
    common = set.intersection(*(set(s) for s in scored.values())) if members else set()

    def key(member: Assessed) -> tuple[float, str]:
        own = scored[member.candidate.id]
        return -sum(weights[name] * own[name] for name in common), member.candidate.id

    return sorted(members, key=key)


def ranked(group: Sequence[Assessed], weights: Mapping[str, float]) -> list[Assessed]:
    """The final candidates best first, then the conditional ones. An eliminated candidate is never ranked."""
    final = [a for a in group if a.status is Status.final]
    conditional = [a for a in group if a.status is Status.conditional]
    return _tier(final, weights) + _tier(conditional, weights)


def _reason(primary: Assessed | None, *, ready: bool) -> str:
    if primary is None:
        return "every candidate is eliminated by a mandatory constraint"
    if not ready:
        return "the use case is incomplete: only a conditional recommendation is possible"
    if primary.status is Status.conditional:
        open_ids = sorted(
            {
                j.result.subject.id
                for j in primary.results
                if j.mandatory and j.result.outcome is Outcome.unknown
            }
        )
        return f"{primary.candidate.id} is conditional: {', '.join(open_ids)} unknown"
    return f"{primary.candidate.id} meets every mandatory constraint it was assessed against"


def recommend(
    order: Sequence[Assessed],
    *,
    ready: bool,
    families_not_considered: Sequence[assessment.RouteFamily] = (),
) -> assessment.SelectionRecommendation:
    """The recommendation among the ranked candidates of one decision. It names the best-ranked candidate as
    primary and is final only when the use case is ready and that candidate is final; otherwise it is
    conditional. With every candidate eliminated there is no primary."""
    primary = order[0] if order else None
    final = ready and primary is not None and primary.status is Status.final
    return assessment.SelectionRecommendation(
        primary=primary.candidate.id if primary is not None else None,
        conditional=not final,
        reason=_reason(primary, ready=ready),
        families_not_considered=list(families_not_considered),
    )


def _recorded_roles(ctx: Context) -> dict[str, str]:
    """The candidate id that each final-choice role of a recorded final recommendation names."""
    document = ctx.record.manufacturing.get("selection")
    recommendation = document.recommendation if isinstance(document, SelectionDocument) else None
    if recommendation is None or recommendation.status.value != "final":
        return {}
    named = {role: getattr(recommendation, role) for role in CHOICE_ROLES}
    return {role: ident for role, ident in named.items() if ident is not None}


def choice_eliminated(ctx: Context, decisions: Sequence[assessment.SelectionDecision]) -> list[Finding]:
    """`selection.choice_eliminated` (error) for each recorded final choice whose candidate is eliminated in
    some decision of the current report (FR-054), or was dropped before assessment because it names only
    existing equipment, so no decision holds it (prototype #333)."""
    eliminated = {
        c.id for decision in decisions for c in decision.candidates if c.status is Status.eliminated
    }
    return [
        error(
            CHOICE_ELIMINATED,
            SELECTION,
            f"the recorded final {role.replace('_', ' ')} {ident} is {_why(ident, ctx)}",
            pointer=pointer("recommendation", role),
            subject=ident,
            action="record a candidate that no mandatory constraint eliminates, then confirm it",
        )
        for role, ident in _recorded_roles(ctx).items()
        if ident in eliminated or ident in ctx.dropped
    ]


def _why(ident: str, ctx: Context) -> str:
    if ident in ctx.dropped:
        return "dropped from the assessment: it names only existing equipment, which the product neither makes nor buys"
    return "eliminated by a mandatory constraint"
