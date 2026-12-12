# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""Selection coverage (spec 013 FR-013; IR-070): only the chosen alternative's evidence counts. A requirement that
only a rejected alternative's evidence covers is open, and a made part no chosen candidate names is not selected.
The prototype's coverage cases are in its evidence tests; IR-070's acceptance case is new."""

from __future__ import annotations

from pathlib import Path

from benchhand_core.record.selection.rules.coverage import (
    chosen,
    confirmed_primary,
    open_requirements,
    unselected,
)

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
    evaluation,
    judgement,
    material,
    requirement,
    rules_context,
    step,
    write_record,
)

WEAR = criterion("wear_depth", "<=", 0.1, "mm")
FLATNESS = criterion("flatness", "<=", 0.2, "mm")
MADE_PARTS = ["LMP-0001", "LMP-0002", "LMP-0003", "LMP-0004"]


def alternatives(*, chosen_flatness: bool = False) -> Fixture:
    """Two alternatives for one part under two mandatory requirements. The rejected one fails REQ-001 but has the
    only evidence for REQ-002; the other has evidence for REQ-001 and, only when asked, for REQ-002."""
    on_part = [{"PN": FIRST_PART}]
    kept = [evaluation("REQ-001", "pass", WEAR)]
    if chosen_flatness:
        kept.append(evaluation("REQ-002", "pass", FLATNESS))
    return Fixture(
        requirements=[
            requirement("REQ-001", subjects=on_part, acceptance=[WEAR]),
            requirement("REQ-002", subjects=on_part, acceptance=[FLATNESS]),
        ],
        materials=[material("tst_polymer_c"), material("tst_polymer_d")],
        capabilities=[
            capability(
                "tst_printer",
                "fdm",
                [
                    approval("tst_polymer_c", operations=["print"]),
                    approval("tst_polymer_d", operations=["print"]),
                ],
            )
        ],
        candidates=[
            candidate(
                "rejected",
                [cpart(FIRST_PART, "tst_polymer_c", step("fdm", "tst_printer", "local"))],
                evaluations=[evaluation("REQ-001", "fail", WEAR), evaluation("REQ-002", "pass", FLATNESS)],
            ),
            candidate(
                "kept",
                [cpart(FIRST_PART, "tst_polymer_d", step("fdm", "tst_printer", "local"))],
                evaluations=kept,
            ),
        ],
    )


def test_a_requirement_covered_only_by_a_rejected_alternative_is_open(lamp_arm: Path) -> None:
    write_record(lamp_arm, alternatives())
    found = judgement(lamp_arm)

    assert chosen(rules_context(lamp_arm), decision(found, FIRST_PART)).id == "kept"  # type: ignore[union-attr]
    assert open_requirements(rules_context(lamp_arm), decision(found, FIRST_PART)) == ["REQ-002"]


def test_with_every_alternative_eliminated_every_requirement_is_open(lamp_arm: Path) -> None:
    """Both alternatives fail REQ-001, so none is chosen; REQ-002 passed only for a rejected alternative and is
    open too, not reported as closed."""
    fixture = alternatives()
    fixture.candidates[1]["evaluations"] = [evaluation("REQ-001", "fail", WEAR)]
    write_record(lamp_arm, fixture)
    found = judgement(lamp_arm)
    ctx = rules_context(lamp_arm)

    assert [c.status.value for c in decision(found, FIRST_PART).candidates] == ["eliminated"] * 2
    assert chosen(ctx, decision(found, FIRST_PART)) is None
    assert open_requirements(ctx, decision(found, FIRST_PART)) == ["REQ-001", "REQ-002"]


def test_a_requirement_the_chosen_alternative_has_evidence_for_is_not_open(lamp_arm: Path) -> None:
    write_record(lamp_arm, alternatives(chosen_flatness=True))
    found = judgement(lamp_arm)

    assert open_requirements(rules_context(lamp_arm), decision(found, FIRST_PART)) == []


def test_a_confirmed_primary_of_the_decision_is_the_chosen_alternative(lamp_arm: Path) -> None:
    fixture = alternatives()
    fixture.selection = confirmed("rejected")
    write_record(lamp_arm, fixture)
    found = judgement(lamp_arm)
    ctx = rules_context(lamp_arm)

    assert confirmed_primary(ctx) == "rejected"
    assert chosen(ctx, decision(found, FIRST_PART)).id == "rejected"  # type: ignore[union-attr]
    assert open_requirements(ctx, decision(found, FIRST_PART)) == ["REQ-001"]


def test_a_confirmed_primary_of_another_decision_does_not_choose(lamp_arm: Path) -> None:
    fixture = alternatives()
    fixture.selection = confirmed("elsewhere")
    write_record(lamp_arm, fixture)
    found = judgement(lamp_arm)

    assert chosen(rules_context(lamp_arm), decision(found, FIRST_PART)).id == "kept"  # type: ignore[union-attr]


def test_an_unconfirmed_selection_names_no_confirmed_primary(lamp_arm: Path) -> None:
    fixture = alternatives()
    fixture.selection = confirmed("rejected") | {"status": "assessed"}
    write_record(lamp_arm, fixture)

    assert confirmed_primary(rules_context(lamp_arm)) is None


def test_a_made_part_with_no_chosen_candidate_is_not_selected(lamp_arm: Path) -> None:
    """The first part has a chosen candidate; the second has only an eliminated one; the rest have none."""
    fixture = alternatives(chosen_flatness=True)
    fixture.candidates.append(
        candidate(
            "eliminated_only",
            [cpart(SECOND_PART, "tst_polymer_c", step("fdm", "tst_printer", "local"))],
            evaluations=[evaluation("REQ-001", "fail", WEAR)],
        )
    )
    fixture.requirements[0]["subjects"] = [{"PN": FIRST_PART}, {"PN": SECOND_PART}]
    write_record(lamp_arm, fixture)
    found = judgement(lamp_arm)

    assert unselected(rules_context(lamp_arm), found.decisions) == [p for p in MADE_PARTS if p != FIRST_PART]
    assert decision(found, SECOND_PART).recommendation.primary is None
