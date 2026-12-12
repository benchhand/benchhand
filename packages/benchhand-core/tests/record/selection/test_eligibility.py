# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""Final-primary eligibility (spec 013 FR-009, FR-054, FR-065; RULE-34).

Ported from the prototype's `test_selection.py`: `a_score_never_compensates_a_mandatory_failure`,
`a_conditional_candidate_is_never_a_final_primary` and `a_recorded_final_choice_of_an_eliminated_candidate_blocks`.
The prototype's `mandatory_vs_score` scenario reaches its fail and its unknown through computed material
values; these cases reach them through authored evaluations and a missing evaluation, which the same statuses
read."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from benchhand_contracts.models.record.selection_assessment_schema import Outcome, Status13
from benchhand_core.record.finding import Severity
from benchhand_core.record.selection.rules.eligibility import CHOICE_ELIMINATED

from .support import (
    FIRST_PART,
    SECOND_PART,
    Fixture,
    approval,
    candidate,
    capability,
    confirmed,
    cpart,
    criterion,
    decision,
    entry,
    evaluation,
    judgement,
    material,
    requirement,
    source,
    step,
    write_record,
)

STRENGTH = criterion("yield_strength", ">=", 100, "MPa")


def score(preference: str, value: float) -> dict[str, Any]:
    return {"preference": preference, "score": value}


def lever(*, pn: str = FIRST_PART) -> Fixture:
    """Three candidates for one lever: a cheap one that fails the mandatory strength requirement, a compliant
    one, and a conditional one that nobody evaluated. The cheap one scores highest."""
    on_part = [{"PN": pn}]
    return Fixture(
        requirements=[requirement("REQ-001", subjects=on_part, acceptance=[STRENGTH])],
        preferences=[{"id": "PRF-001", "text": "Lower cost", "source": source(), "weight": 1}],
        materials=[material("tst_polymer_g"), material("tst_metal_h", "wrought")],
        capabilities=[
            capability("tst_printer", "fdm", [approval("tst_polymer_g", operations=["print"])]),
            capability("tst_mill", "cnc", [approval("tst_metal_h", operations=["machine"])], "outsourced"),
        ],
        candidates=[
            candidate(
                "cheap_unsafe",
                [cpart(pn, "tst_polymer_g", step("fdm", "tst_printer", "local"))],
                evaluations=[evaluation("REQ-001", "fail", STRENGTH)],
                preference_scores=[score("PRF-001", 100)],
            ),
            candidate(
                "compliant",
                [cpart(pn, "tst_metal_h", step("cnc", "tst_mill", "outsourced"))],
                evaluations=[evaluation("REQ-001", "pass", STRENGTH)],
                preference_scores=[score("PRF-001", 10)],
            ),
            candidate(
                "unproven",
                [cpart(pn, "tst_metal_h", step("cnc", "tst_mill", "outsourced"))],
                preference_scores=[score("PRF-001", 1000)],
            ),
        ],
    )


def test_a_score_never_compensates_a_mandatory_failure(lamp_arm: Path) -> None:
    write_record(lamp_arm, lever())

    found = judgement(lamp_arm)

    statuses = {c.id: c.status for c in decision(found, FIRST_PART).candidates}
    assert statuses == {
        "cheap_unsafe": Status13.eliminated,
        "compliant": Status13.final,
        "unproven": Status13.conditional,
    }
    recommendation = decision(found, FIRST_PART).recommendation
    assert recommendation.primary == "compliant"
    assert recommendation.conditional is False


def test_a_conditional_candidate_is_never_a_final_primary(lamp_arm: Path) -> None:
    fixture = lever()
    fixture.candidates = [c for c in fixture.candidates if c["id"] == "unproven"]
    write_record(lamp_arm, fixture)

    recommendation = decision(judgement(lamp_arm), FIRST_PART).recommendation

    assert recommendation.primary == "unproven"
    assert recommendation.conditional is True
    assert "unproven is conditional: REQ-001 unknown" in recommendation.reason


def test_an_unassessed_use_case_allows_only_a_conditional_recommendation(lamp_arm: Path) -> None:
    """Spec FR-008: even a final candidate is a conditional recommendation while the use case isn't ready."""
    write_record(lamp_arm, lever())

    recommendation = decision(judgement(lamp_arm, ready=False), FIRST_PART).recommendation

    assert (recommendation.primary, recommendation.conditional) == ("compliant", True)
    assert "the use case is incomplete" in recommendation.reason


def test_with_every_candidate_eliminated_there_is_no_primary(lamp_arm: Path) -> None:
    fixture = lever()
    fixture.candidates = [c for c in fixture.candidates if c["id"] == "cheap_unsafe"]
    write_record(lamp_arm, fixture)

    recommendation = decision(judgement(lamp_arm), FIRST_PART).recommendation

    assert (recommendation.primary, recommendation.conditional) == (None, True)
    assert "every candidate is eliminated" in recommendation.reason


def test_equal_scores_fall_back_to_the_candidate_id(lamp_arm: Path) -> None:
    fixture = lever()
    fixture.candidates = [c for c in fixture.candidates if c["id"] != "cheap_unsafe"]
    for chosen in fixture.candidates:
        chosen["evaluations"] = [evaluation("REQ-001", "pass", STRENGTH)]
        chosen["preference_scores"] = [score("PRF-001", 5)]
    write_record(lamp_arm, fixture)

    assert decision(judgement(lamp_arm), FIRST_PART).recommendation.primary == "compliant"


def test_a_result_no_one_assessed_is_never_a_pass(lamp_arm: Path) -> None:
    """RULE-34: the contract has no not_assessed outcome, so an authored not_assessed is an unknown."""
    fixture = lever()
    fixture.candidates = [c for c in fixture.candidates if c["id"] == "compliant"]
    fixture.candidates[0]["evaluations"] = [
        {
            "requirement": "REQ-001",
            "outcome": "not_assessed",
            "reason": "calibration_off",
            "method": "TST",
            "criterion": STRENGTH,
        }
    ]
    write_record(lamp_arm, fixture)

    compliant = entry(judgement(lamp_arm), FIRST_PART, "compliant")

    assert compliant.status is Status13.conditional
    [unknown] = [e for e in compliant.evaluations if e.subject.id == "REQ-001"]
    assert unknown.outcome is Outcome.unknown
    assert unknown.reason is not None
    assert unknown.reason.startswith("not assessed, so not a pass")


def test_a_recorded_final_choice_of_an_eliminated_candidate_blocks(lamp_arm: Path) -> None:
    fixture = lever()
    fixture.selection = confirmed("cheap_unsafe")
    write_record(lamp_arm, fixture)

    [finding] = judgement(lamp_arm).findings

    assert (finding.code, finding.severity) == (CHOICE_ELIMINATED, Severity.error)
    assert finding.path == "design/manufacturing/selection.yaml"
    assert finding.pointer == "/recommendation/primary"
    assert finding.subject == "cheap_unsafe"


def test_a_recorded_final_choice_that_no_constraint_eliminates_gives_no_finding(lamp_arm: Path) -> None:
    fixture = lever()
    fixture.selection = confirmed("compliant")
    write_record(lamp_arm, fixture)

    assert judgement(lamp_arm).findings == []


def test_a_recorded_end_use_choice_of_an_eliminated_candidate_blocks_too(lamp_arm: Path) -> None:
    fixture = lever()
    fixture.selection = confirmed("compliant", end_use="cheap_unsafe")
    write_record(lamp_arm, fixture)

    [finding] = judgement(lamp_arm).findings

    assert finding.pointer == "/recommendation/end_use"


def test_a_recorded_fallback_or_a_conditional_recommendation_is_not_a_final_choice(lamp_arm: Path) -> None:
    fixture = lever()
    fixture.selection = confirmed("compliant", fallback="cheap_unsafe")
    write_record(lamp_arm, fixture)
    assert judgement(lamp_arm).findings == []

    fixture.selection = {
        "status": "assessed",
        "recommendation": {
            "status": "conditional",
            "primary": "cheap_unsafe",
            "reasons": ["TST"],
            "limits": ["TST"],
            "what_would_change": ["TST"],
        },
    }
    write_record(lamp_arm, fixture)
    assert judgement(lamp_arm).findings == []


def test_a_candidate_eliminated_for_one_of_its_parts_is_eliminated_for_the_choice(lamp_arm: Path) -> None:
    """A candidate that names two parts is judged in each part's decision; one elimination blocks its choice."""
    fixture = lever()
    fixture.requirements.append(requirement("REQ-002", subjects=[{"PN": SECOND_PART}], acceptance=[STRENGTH]))
    two_parts = candidate(
        "both",
        [
            cpart(FIRST_PART, "tst_metal_h", step("cnc", "tst_mill", "outsourced")),
            cpart(SECOND_PART, "tst_metal_h", step("cnc", "tst_mill", "outsourced")),
        ],
        evaluations=[evaluation("REQ-001", "pass", STRENGTH), evaluation("REQ-002", "fail", STRENGTH)],
    )
    fixture.candidates = [two_parts]
    fixture.selection = confirmed("both")
    write_record(lamp_arm, fixture)

    found = judgement(lamp_arm)

    assert entry(found, FIRST_PART, "both").status is Status13.final
    assert entry(found, SECOND_PART, "both").status is Status13.eliminated
    [finding] = found.findings
    assert finding.code == CHOICE_ELIMINATED
