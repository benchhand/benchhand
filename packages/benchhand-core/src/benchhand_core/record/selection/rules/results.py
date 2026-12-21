# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""One candidate part's result for one hard constraint or requirement (spec 013 FR-007), as the contract
`record/selection-assessment` states it, and whether the result is mandatory (RULE-34).

A result is `pass`, `fail`, `unknown` or `not_applicable`. An unknown always carries its reason. The contract has
no `not_assessed` outcome, so a result that no producer assessed is an unknown here, never a pass. One that
the user judges instead (the see-through constraint) is not mandatory, so it holds no candidate back.
"""

from __future__ import annotations

from dataclasses import dataclass

from benchhand_contracts.models.record import selection_assessment_schema as assessment

CANDIDATE_PART = "part"
MATERIAL_FORM = "material_form"
CAPABILITY = "capability"
MATERIAL_APPROVAL = "material_approval"
PROCESS_COVERAGE = "process_coverage"
PURCHASE = "purchase"
SEE_THROUGH = "see_through"

Outcome = assessment.Outcome


@dataclass(frozen=True)
class Judged:
    """A result and whether it is mandatory: a hard constraint and a `must` requirement are, a `should` or
    `could` requirement is not. Only a mandatory result eliminates a candidate or keeps it conditional."""

    result: assessment.SelectionEvaluation
    mandatory: bool = True


def constraint_result(ident: str, outcome: Outcome, reason: str, *, mandatory: bool = True) -> Judged:
    """A hard constraint's result. A constraint is mandatory unless the rule says it only informs the user."""
    subject = assessment.EvaluationSubject(kind=assessment.Kind.constraint, id=ident)
    return Judged(assessment.SelectionEvaluation(subject=subject, outcome=outcome, reason=reason), mandatory)


def requirement_subject(ident: str) -> assessment.EvaluationSubject:
    return assessment.EvaluationSubject(kind=assessment.Kind.requirement, id=ident)
