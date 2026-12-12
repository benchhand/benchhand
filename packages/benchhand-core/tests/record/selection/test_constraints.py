# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""Hard constraints and requirements (spec 013 FR-007), on synthetic TST records over the lamp-arm record.

Ported from the prototype's `test_selection.py`: `a_candidate_step_without_a_capability_is_conditional_never_a_crash`,
`a_missing_evaluation_keeps_an_alternative_conditional`, `a_laser_approval_without_extraction_is_not_assumed`
and `candidates_for_different_parts_are_separate_decisions`. The prototype's cases run on a computed result
and a ranking; these run on the same constraint through the typed record and the contract's statuses."""

from __future__ import annotations

from pathlib import Path

import pytest
from benchhand_contracts.models.record.selection_assessment_schema import Outcome, Status13

from .support import (
    DESIGN,
    FIRST_PART,
    SECOND_PART,
    Fixture,
    Judgement,
    approval,
    candidate,
    capability,
    cpart,
    criterion,
    decision,
    edit_yaml,
    entry,
    evaluation,
    judgement,
    known,
    material,
    quantity,
    requirement,
    results,
    set_part,
    source,
    step,
    write_record,
)

RING = "LMP-0011"
WEAR = criterion("wear_depth", "<=", 0.1, "mm")


def printed_cover(**override: object) -> Fixture:
    """One mandatory requirement on the first part, and a printed candidate that meets it with an authored pass."""
    fixture = Fixture(
        requirements=[requirement("REQ-001", subjects=[{"PN": FIRST_PART}], acceptance=[WEAR])],
        materials=[material("tst_polymer_c")],
        capabilities=[capability("tst_printer", "fdm", [approval("tst_polymer_c", operations=["print"])])],
        candidates=[
            candidate(
                "printed_cover",
                [cpart(FIRST_PART, "tst_polymer_c", step("fdm", "tst_printer", "local"))],
                evaluations=[evaluation("REQ-001", "pass", WEAR)],
            )
        ],
    )
    for name, value in override.items():
        setattr(fixture, name, value)
    return fixture


def outcomes(found: Judgement, ident: str, constraint: str) -> list[Outcome]:
    return [e.outcome for e in results(entry(found, FIRST_PART, ident), constraint)]


def test_a_candidate_that_meets_every_constraint_and_requirement_is_final(lamp_arm: Path) -> None:
    write_record(lamp_arm, printed_cover())

    found = judgement(lamp_arm)

    printed = entry(found, FIRST_PART, "printed_cover")
    assert printed.status is Status13.final
    assert {e.subject.id for e in printed.evaluations} == {
        "material_form",
        "capability",
        "material_approval",
        "REQ-001",
    }
    assert all(e.outcome is Outcome.pass_ for e in printed.evaluations)


def test_a_candidate_step_without_a_capability_is_conditional_never_a_crash(lamp_arm: Path) -> None:
    """A step that records no capability reads as capability unknown: the candidate stays conditional and the
    assessment still runs."""
    fixture = printed_cover(
        candidates=[
            candidate(
                "printed_cover",
                [cpart(FIRST_PART, "tst_polymer_c", step("fdm"))],
                evaluations=[evaluation("REQ-001", "pass", WEAR)],
            )
        ]
    )
    write_record(lamp_arm, fixture)

    found = judgement(lamp_arm)

    printed = entry(found, FIRST_PART, "printed_cover")
    assert printed.status is Status13.conditional
    [unknown] = results(printed, "capability")
    assert unknown.outcome is Outcome.unknown
    assert unknown.reason is not None
    assert "no capability profile" in unknown.reason
    [blocked] = results(printed, "material_approval")
    assert blocked.outcome is Outcome.unknown
    assert blocked.reason is not None
    assert "the step's capability is not established" in blocked.reason
    assert "no capability profile" in blocked.reason


def alternatives() -> Fixture:
    """The prototype's `wear_shaft_options` in small: a printed cover that scores higher and a machined one, each
    with an authored pass for the wear requirement."""
    fixture = printed_cover(
        preferences=[{"id": "PRF-001", "text": "Lower cost", "source": source(), "weight": 1}],
        materials=[material("tst_polymer_c"), material("tst_alloy", "wrought")],
        capabilities=[
            capability("tst_printer", "fdm", [approval("tst_polymer_c", operations=["print"])]),
            capability("tst_mill", "cnc", [approval("tst_alloy", operations=["machine"])], "outsourced"),
        ],
    )
    fixture.candidates[0]["preference_scores"] = [{"preference": "PRF-001", "score": 90}]
    fixture.candidates.append(
        candidate(
            "machined_cover",
            [cpart(FIRST_PART, "tst_alloy", step("cnc", "tst_mill", "outsourced"))],
            evaluations=[evaluation("REQ-001", "pass", WEAR)],
            preference_scores=[{"preference": "PRF-001", "score": 10}],
        )
    )
    return fixture


def test_a_missing_evaluation_keeps_an_alternative_conditional_and_hands_over_the_primary(
    lamp_arm: Path,
) -> None:
    """The prototype's `test_a_missing_evaluation_keeps_an_alternative_conditional`: the primary is the printed
    cover while it is evaluated, and the machined one once its evaluation is removed."""
    fixture = alternatives()
    write_record(lamp_arm, fixture)
    before = judgement(lamp_arm)
    assert decision(before, FIRST_PART).recommendation.primary == "printed_cover"

    fixture.candidates[0]["evaluations"] = []
    write_record(lamp_arm, fixture)
    after = judgement(lamp_arm)

    printed = entry(after, FIRST_PART, "printed_cover")
    assert printed.status is Status13.conditional
    [unknown] = results(printed, "REQ-001")
    assert unknown.outcome is Outcome.unknown
    assert unknown.reason is not None
    assert "no evaluation states wear_depth <= 0.1 mm" in unknown.reason
    assert entry(after, FIRST_PART, "machined_cover").status is Status13.final
    assert decision(after, FIRST_PART).recommendation.primary == "machined_cover"


def test_an_authored_fail_eliminates_the_candidate(lamp_arm: Path) -> None:
    fixture = printed_cover()
    fixture.candidates[0]["evaluations"] = [evaluation("REQ-001", "fail", WEAR)]
    write_record(lamp_arm, fixture)

    found = judgement(lamp_arm)

    assert entry(found, FIRST_PART, "printed_cover").status is Status13.eliminated


def test_a_requirement_that_is_not_mandatory_never_eliminates_or_holds_a_candidate_back(
    lamp_arm: Path,
) -> None:
    fixture = printed_cover()
    fixture.requirements = [
        requirement("REQ-001", priority="should", subjects=[{"PN": FIRST_PART}], acceptance=[WEAR])
    ]
    fixture.candidates[0]["evaluations"] = [evaluation("REQ-001", "fail", WEAR)]
    write_record(lamp_arm, fixture)

    found = judgement(lamp_arm)

    printed = entry(found, FIRST_PART, "printed_cover")
    assert printed.status is Status13.final
    assert outcomes(found, "printed_cover", "REQ-001") == [Outcome.fail]


def test_a_laser_approval_without_extraction_is_not_assumed(lamp_arm: Path) -> None:
    """The prototype's sheet case. Here the sheet candidate is also checked for its stock thickness and coating
    (IR-065), so each gap is named, and the missing extraction is one of them."""
    sheet = approval("tst_sheet", operations=["cut"], thickness=known_thickness(3))
    fixture = printed_cover(
        materials=[material("tst_sheet", "sheet")],
        capabilities=[capability("tst_laser", "laser", [sheet])],
        candidates=[
            candidate("sheet_cover", [cpart(FIRST_PART, "tst_sheet", step("laser", "tst_laser", "local"))])
        ],
    )
    fixture.requirements = [requirement("REQ-009", subjects=[{"PN": SECOND_PART}], acceptance=[WEAR])]
    write_record(lamp_arm, fixture)

    found = judgement(lamp_arm)

    sheet_cover = entry(found, FIRST_PART, "sheet_cover")
    assert sheet_cover.status is Status13.conditional
    [unknown] = results(sheet_cover, "material_approval")
    assert unknown.reason is not None
    assert "does not record the extraction approved for it" in unknown.reason


def known_thickness(value: float) -> dict[str, object]:
    return known(quantity(value))


def test_a_cutting_step_whose_approval_states_a_coating_is_unknown(lamp_arm: Path) -> None:
    """IR-065: a stock coating the record doesn't state stays unknown, so a cutting approval that names a coating is
    never a pass, even when everything else about it covers the step."""
    sheet = approval(
        "tst_sheet",
        operations=["cut"],
        thickness=known_thickness(3),
        coating=known("none"),
        extraction=known("TST extraction"),
    )
    fixture = printed_cover(
        materials=[material("tst_sheet", "sheet")],
        capabilities=[capability("tst_laser", "laser", [sheet])],
        candidates=[
            candidate("sheet_cover", [cpart(FIRST_PART, "tst_sheet", step("laser", "tst_laser", "local"))])
        ],
    )
    fixture.requirements = [requirement("REQ-009", subjects=[{"PN": SECOND_PART}], acceptance=[WEAR])]
    write_record(lamp_arm, fixture)
    set_part(lamp_arm, FIRST_PART, lambda data: None)

    found = judgement(lamp_arm)

    [unknown] = results(entry(found, FIRST_PART, "sheet_cover"), "material_approval")
    assert unknown.outcome is Outcome.unknown
    assert unknown.reason is not None
    assert "states no stock coating" in unknown.reason


def test_a_forbidden_material_eliminates_the_candidate(lamp_arm: Path) -> None:
    fixture = printed_cover(
        capabilities=[
            capability(
                "tst_printer", "fdm", [approval("tst_polymer_c", status="forbidden", reason="TST: it warps")]
            )
        ]
    )
    write_record(lamp_arm, fixture)

    found = judgement(lamp_arm)

    printed = entry(found, FIRST_PART, "printed_cover")
    assert printed.status is Status13.eliminated
    assert [e.outcome for e in results(printed, "material_approval")] == [Outcome.fail]


def test_a_capability_of_another_process_eliminates_the_candidate(lamp_arm: Path) -> None:
    fixture = printed_cover(capabilities=[capability("tst_printer", "resin", [approval("tst_polymer_c")])])
    write_record(lamp_arm, fixture)

    assert outcomes(judgement(lamp_arm), "printed_cover", "capability") == [Outcome.fail]


def test_a_template_is_never_a_capability(lamp_arm: Path) -> None:
    template = capability("tst_printer", "fdm", [approval("tst_polymer_c")]) | {
        "template": True,
        "guidance": ["TST"],
    }
    write_record(lamp_arm, printed_cover(capabilities=[template]))

    assert outcomes(judgement(lamp_arm), "printed_cover", "capability") == [Outcome.unknown]


def test_a_route_kind_with_no_check_contract_is_unknown_never_a_pass(lamp_arm: Path) -> None:
    fixture = printed_cover(
        candidates=[
            candidate("odd_cover", [cpart(FIRST_PART, "tst_polymer_c", step("telekinesis", "tst_printer"))])
        ]
    )
    write_record(lamp_arm, fixture)

    found = judgement(lamp_arm)

    assert entry(found, FIRST_PART, "odd_cover").status is Status13.conditional
    assert outcomes(found, "odd_cover", "process_coverage") == [Outcome.unknown]


def test_a_printed_material_profile_does_not_describe_stock(lamp_arm: Path) -> None:
    fixture = printed_cover(
        candidates=[
            candidate("machined_cover", [cpart(FIRST_PART, "tst_polymer_c", step("cnc", "tst_mill"))])
        ],
        capabilities=[capability("tst_mill", "cnc", [approval("tst_polymer_c", operations=["machine"])])],
    )
    write_record(lamp_arm, fixture)

    assert outcomes(judgement(lamp_arm), "machined_cover", "material_form") == [Outcome.unknown]


NO_EQUIPMENT = {"status": "unknown", "reason": "TST: not recorded"}
INAPPLICABLE_EQUIPMENT = {"status": "not_applicable", "reason": "TST: nothing is made locally"}


@pytest.mark.parametrize(
    "equipment, expected",
    [
        (["tst_printer"], Outcome.pass_),
        (["tst_other"], Outcome.unknown),
        (NO_EQUIPMENT, Outcome.unknown),
        (INAPPLICABLE_EQUIPMENT, Outcome.unknown),
    ],
)
def test_local_equipment_the_use_case_does_not_list_is_not_assumed(
    lamp_arm: Path, equipment: object, expected: Outcome
) -> None:
    """A local step needs its capability stated as available: an unknown or not-applicable equipment fact is as
    unavailable as a list without it."""
    write_record(lamp_arm, printed_cover())
    edit_yaml(
        lamp_arm / DESIGN / "product.yaml",
        lambda data: data["use_case"]["capability"].update(equipment=equipment),
    )

    found = judgement(lamp_arm)

    assert outcomes(found, "printed_cover", "capability") == [expected]
    assert (entry(found, FIRST_PART, "printed_cover").status is Status13.final) is (expected is Outcome.pass_)


def test_an_outsourced_step_does_not_need_the_use_case_equipment(lamp_arm: Path) -> None:
    write_record(lamp_arm, alternatives())
    edit_yaml(
        lamp_arm / DESIGN / "product.yaml",
        lambda data: data["use_case"]["capability"].update(equipment=NO_EQUIPMENT),
    )

    assert outcomes(judgement(lamp_arm), "machined_cover", "capability") == [Outcome.pass_]


def test_candidates_for_different_parts_are_separate_decisions(lamp_arm: Path) -> None:
    fixture = printed_cover()
    fixture.requirements = [
        requirement("REQ-001", subjects=[{"PN": FIRST_PART}], acceptance=[WEAR]),
        requirement("REQ-002", subjects=[{"PN": SECOND_PART}], acceptance=[WEAR]),
    ]
    fixture.candidates.append(
        candidate(
            "printed_cover_two",
            [cpart(SECOND_PART, "tst_polymer_c", step("fdm", "tst_printer", "local"))],
            evaluations=[evaluation("REQ-002", "pass", WEAR)],
        )
    )
    write_record(lamp_arm, fixture)

    found = judgement(lamp_arm)

    assert [d.part for d in found.decisions] == [FIRST_PART, SECOND_PART]
    assert [c.id for c in found.decisions[0].candidates] == ["printed_cover"]
    assert [c.id for c in found.decisions[1].candidates] == ["printed_cover_two"]
    assert [
        e.subject.id
        for e in entry(found, FIRST_PART, "printed_cover").evaluations
        if e.subject.kind.value == "requirement"
    ] == ["REQ-001"]
    assert found.decisions[1].recommendation.primary == "printed_cover_two"


def two_part_fixture() -> Fixture:
    fixture = printed_cover()
    fixture.candidates = [
        candidate(
            "printed_cover",
            [
                cpart(FIRST_PART, "tst_polymer_c", step("fdm", "tst_printer", "local")),
                cpart(SECOND_PART, "tst_polymer_c", step("fdm", "tst_printer", "local")),
            ],
            evaluations=[evaluation("REQ-001", "pass", WEAR)],
        )
    ]
    return fixture


def requirement_parts(lamp_arm: Path) -> list[str]:
    found = judgement(lamp_arm)
    return [d.part for d in found.decisions if results(entry(found, d.part, "printed_cover"), "REQ-001")]


def test_a_requirement_on_the_product_is_on_every_part_of_the_candidate(lamp_arm: Path) -> None:
    fixture = two_part_fixture()
    fixture.requirements = [requirement("REQ-001", acceptance=[WEAR])]
    write_record(lamp_arm, fixture)

    assert requirement_parts(lamp_arm) == [FIRST_PART, SECOND_PART]


def test_a_requirement_is_only_on_the_parts_its_subject_names(lamp_arm: Path) -> None:
    write_record(lamp_arm, two_part_fixture())

    assert requirement_parts(lamp_arm) == [FIRST_PART]


def test_a_requirement_a_part_intent_names_is_on_that_part(lamp_arm: Path) -> None:
    fixture = two_part_fixture()
    fixture.requirements = [requirement("REQ-001", subjects=[{"PN": FIRST_PART}], acceptance=[WEAR])]
    write_record(lamp_arm, fixture)
    set_part(
        lamp_arm,
        SECOND_PART,
        lambda data: data["intent"].update(
            functions=[{"function": "structural", "requirements": ["REQ-001"]}]
        ),
    )

    assert requirement_parts(lamp_arm) == [FIRST_PART, SECOND_PART]


def test_a_reference_that_names_no_occurrence_is_a_finding_of_the_judgement(lamp_arm: Path) -> None:
    fixture = printed_cover()
    fixture.requirements = [
        requirement("REQ-001", subjects=[{"PN": FIRST_PART, "occurrence": "@gone"}], acceptance=[WEAR])
    ]
    write_record(lamp_arm, fixture)

    [finding] = judgement(lamp_arm).findings

    assert finding.code == "selection.occurrence_unresolved"
    assert finding.subject == "@gone"


def second_part_cover(*requirements: dict[str, object]) -> Fixture:
    """A printed candidate for the second part with no evaluation of any requirement, and the given requirements,
    which name a part no candidate has so none is on the candidate by its subject."""
    fixture = printed_cover(
        requirements=list(requirements),
        candidates=[
            candidate(
                "printed_cover", [cpart(SECOND_PART, "tst_polymer_c", step("fdm", "tst_printer", "local"))]
            )
        ],
    )
    return fixture


ELSEWHERE = [{"PN": "LMP-0003"}]


def link_interface(lamp_arm: Path, ends: tuple[str, str], requirements: list[str]) -> None:
    """IF-001 joins the given parts and names the requirements in its functional contract."""

    def change(data: dict[str, object]) -> None:
        row = next(row for row in data["interfaces"] if row["id"] == "IF-001")  # type: ignore[attr-defined]
        row["from"], row["to"] = ends
        if requirements:
            row["functional"]["requirements"] = requirements

    edit_yaml(lamp_arm / DESIGN / "interfaces.yaml", change)


def assert_unevaluated_requirement_holds_the_candidate_back(lamp_arm: Path) -> None:
    printed = entry(judgement(lamp_arm), SECOND_PART, "printed_cover")
    [unknown] = results(printed, "REQ-001")
    assert unknown.outcome is Outcome.unknown
    assert printed.status is Status13.conditional


def test_a_requirement_a_components_function_names_is_on_that_part(lamp_arm: Path) -> None:
    write_record(lamp_arm, second_part_cover(requirement("REQ-001", subjects=ELSEWHERE, acceptance=[WEAR])))
    component = {
        "id": "main",
        "witness": [0, 0, 0],
        "functions": [{"function": "structural", "requirements": ["REQ-001"]}],
    }
    set_part(lamp_arm, SECOND_PART, lambda data: data["intent"].update(components=[component]))

    assert_unevaluated_requirement_holds_the_candidate_back(lamp_arm)


def test_a_requirement_a_load_of_the_parts_service_names_is_on_that_part(lamp_arm: Path) -> None:
    write_record(lamp_arm, second_part_cover(requirement("REQ-001", subjects=ELSEWHERE, acceptance=[WEAR])))
    load = {
        "id": "tst_load",
        "kind": "static",
        "magnitude": {"status": "unknown", "reason": "TST: not measured"},
        "direction": [0, 0, 1],
        "requirements": ["REQ-001"],
    }
    edit_yaml(lamp_arm / DESIGN / "product.yaml", lambda data: data["use_case"].update(loads=[load]))
    set_part(lamp_arm, SECOND_PART, lambda data: data["intent"].update(service={"loads": ["tst_load"]}))

    assert_unevaluated_requirement_holds_the_candidate_back(lamp_arm)


def test_a_requirement_an_interfaces_functional_contract_names_is_on_the_interfaces_ends(
    lamp_arm: Path,
) -> None:
    write_record(lamp_arm, second_part_cover(requirement("REQ-001", subjects=ELSEWHERE, acceptance=[WEAR])))
    link_interface(lamp_arm, (SECOND_PART, "LMP-0003"), ["REQ-001"])

    assert_unevaluated_requirement_holds_the_candidate_back(lamp_arm)


@pytest.mark.parametrize("by_subject", [True, False])
def test_a_requirement_of_an_interface_the_candidate_declares_is_on_the_candidate(
    lamp_arm: Path, *, by_subject: bool
) -> None:
    """The candidate changes IF-001 but names neither of its ends, so only the declaration puts the interface's
    requirement on it."""
    if by_subject:
        wanted = requirement("REQ-001", subjects=[{"interface": "IF-001"}], acceptance=[WEAR])
    else:
        wanted = requirement("REQ-001", subjects=ELSEWHERE, acceptance=[WEAR])
    fixture = second_part_cover(wanted)
    fixture.candidates[0]["interfaces"] = ["IF-001"]
    write_record(lamp_arm, fixture)
    link_interface(lamp_arm, ("LMP-0003", "LMP-0004"), [] if by_subject else ["REQ-001"])

    assert_unevaluated_requirement_holds_the_candidate_back(lamp_arm)


def test_a_requirement_of_an_interface_the_candidate_does_not_declare_is_not_on_the_candidate(
    lamp_arm: Path,
) -> None:
    fixture = second_part_cover(requirement("REQ-001", subjects=[{"interface": "IF-001"}], acceptance=[WEAR]))
    write_record(lamp_arm, fixture)
    link_interface(lamp_arm, ("LMP-0003", "LMP-0004"), [])

    printed = entry(judgement(lamp_arm), SECOND_PART, "printed_cover")

    assert results(printed, "REQ-001") == []
    assert printed.status is Status13.final


def ring_cover(requirement_row: dict[str, object]) -> Fixture:
    """A printed candidate for the ring, LMP-0011, which the record places three times, and one requirement."""
    return printed_cover(
        requirements=[requirement_row],
        candidates=[
            candidate("printed_ring", [cpart(RING, "tst_polymer_c", step("fdm", "tst_printer", "local"))])
        ],
    )


def ring_outcomes(lamp_arm: Path) -> tuple[list[Outcome], Status13]:
    printed = entry(judgement(lamp_arm), RING, "printed_ring")
    return [e.outcome for e in results(printed, "REQ-001")], printed.status


def test_a_requirement_of_an_interface_end_that_names_an_occurrence_is_on_that_occurrences_part(
    lamp_arm: Path,
) -> None:
    """IF-001 ends at @ring-elbow, an occurrence of the ring: the ring candidate meets the interface's
    requirement, though it names neither the interface nor the requirement."""
    write_record(lamp_arm, ring_cover(requirement("REQ-001", acceptance=[WEAR])))
    link_interface(lamp_arm, ("@ring-elbow", "LMP-0003"), ["REQ-001"])

    assert ring_outcomes(lamp_arm) == ([Outcome.unknown], Status13.conditional)


def test_an_interface_end_that_names_no_part_does_not_take_its_requirement_off_the_product(
    lamp_arm: Path,
) -> None:
    """IF-001 ends at an occurrence nothing resolves, so its requirement is on no part by that link. The
    ring candidate, which doesn't declare the interface, still has to evaluate it."""
    write_record(lamp_arm, ring_cover(requirement("REQ-001", acceptance=[WEAR])))
    link_interface(lamp_arm, ("@ring-gone", "LMP-0003"), ["REQ-001"])

    assert ring_outcomes(lamp_arm) == ([Outcome.unknown], Status13.conditional)


@pytest.mark.parametrize("end", ["LMP-9999", "base_sub"], ids=["stale part number", "assembly name"])
def test_a_bare_interface_end_that_is_no_part_does_not_take_its_requirement_off_the_product(
    lamp_arm: Path, end: str
) -> None:
    """IF-001 ends at a bare name the record holds no part for, a stale part number or an assembly name. That
    end establishes no part, so the requirement stays on the product and the ring candidate still evaluates it."""
    write_record(lamp_arm, ring_cover(requirement("REQ-001", acceptance=[WEAR])))
    link_interface(lamp_arm, (end, "LMP-0003"), ["REQ-001"])

    assert ring_outcomes(lamp_arm) == ([Outcome.unknown], Status13.conditional)
