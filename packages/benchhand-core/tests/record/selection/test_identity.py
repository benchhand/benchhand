# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""Result identity (spec 013 FR-010; IR-065): a result or approval counts for a candidate only on its full
identity: provider, operation, capability, thickness, dimension state and test conditions. An unknown stock coating
stays unknown.

Ported from the prototype's `test_selection.py`: `an_authored_pass_at_a_non_strict_bound_does_not_satisfy_a_strict_requirement`.
IR-065's acceptance cases are new: two shops with the same operation and alloy, an engraving approval offered for
cutting, a result of another dimension state offered for the required one, and stock outside the approved
thickness, and coated stock offered against an approval for uncoated stock (bhn-h0b4.speckit.implement.2: the
record's `setup.stock.coating` states the coating, and an absent one stays unknown)."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest
from benchhand_contracts.models.record.selection_assessment_schema import Outcome, Status13

from .support import (
    FIRST_PART,
    Fixture,
    approval,
    candidate,
    capability,
    cpart,
    criterion,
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
    step,
    write_record,
)

WEAR = criterion("wear_depth", "<=", 0.1, "mm")


def machined(**override: object) -> Fixture:
    """A wrought alloy that two shops could cut, and candidates through each, with no requirement on the part
    (REQ-009 is on a part no candidate names)."""
    fixture = Fixture(
        requirements=[requirement("REQ-009", subjects=[{"PN": "LMP-0003"}], acceptance=[WEAR])],
        materials=[material("tst_alloy", "wrought")],
        capabilities=[
            capability(
                "tst_shop_a",
                "cnc",
                [approval("tst_alloy", status="forbidden", reason="TST: poor finish")],
                "outsourced",
            ),
            capability("tst_shop_b", "cnc", [approval("tst_alloy", operations=["machine"])], "outsourced"),
            capability("tst_shop_c", "cnc", [approval("tst_other", operations=["machine"])], "outsourced"),
        ],
        candidates=[
            candidate(
                "via_shop_a", [cpart(FIRST_PART, "tst_alloy", step("cnc", "tst_shop_a", "outsourced"))]
            ),
            candidate(
                "via_shop_b", [cpart(FIRST_PART, "tst_alloy", step("cnc", "tst_shop_b", "outsourced"))]
            ),
            candidate(
                "via_shop_c", [cpart(FIRST_PART, "tst_alloy", step("cnc", "tst_shop_c", "outsourced"))]
            ),
        ],
    )
    for name, value in override.items():
        setattr(fixture, name, value)
    return fixture


def test_a_rejected_shop_does_not_eliminate_the_shop_that_approves_the_same_alloy(lamp_arm: Path) -> None:
    """IR-065: two shops with the same operation and alloy; the approval is the named capability's own."""
    write_record(lamp_arm, machined())

    found = judgement(lamp_arm)

    assert entry(found, FIRST_PART, "via_shop_a").status is Status13.eliminated
    assert entry(found, FIRST_PART, "via_shop_b").status is Status13.final
    assert [e.outcome for e in results(entry(found, FIRST_PART, "via_shop_b"), "material_approval")] == [
        Outcome.pass_
    ]


def test_one_shops_approval_is_not_credited_to_another_shop(lamp_arm: Path) -> None:
    """IR-065: shop C lists another alloy, so the alloy that shop B approves is not approved for it."""
    write_record(lamp_arm, machined())

    [unknown] = results(entry(judgement(lamp_arm), FIRST_PART, "via_shop_c"), "material_approval")

    assert unknown.outcome is Outcome.unknown
    assert unknown.reason is not None
    assert "does not list tst_alloy" in unknown.reason


def test_a_capability_of_another_provider_is_not_credited(lamp_arm: Path) -> None:
    fixture = machined()
    fixture.candidates = [
        candidate("local_claim", [cpart(FIRST_PART, "tst_alloy", step("cnc", "tst_shop_b", "local"))])
    ]
    write_record(lamp_arm, fixture)

    [unknown] = results(entry(judgement(lamp_arm), FIRST_PART, "local_claim"), "capability")

    assert unknown.outcome is Outcome.unknown
    assert unknown.reason is not None
    assert "another provider's capability is never credited" in unknown.reason


def sheet_fixture(
    *,
    operations: list[str],
    thickness: dict[str, object] | None,
    coating: dict[str, object] | None = None,
) -> Fixture:
    extra = {"thickness": thickness} if thickness is not None else {}
    if coating is not None:
        extra["coating"] = coating
    sheet = approval("tst_sheet", operations=operations, extraction=known("TST extraction"), **extra)
    return Fixture(
        requirements=[requirement("REQ-009", subjects=[{"PN": "LMP-0003"}], acceptance=[WEAR])],
        materials=[material("tst_sheet", "sheet")],
        capabilities=[capability("tst_laser", "laser", [sheet])],
        candidates=[
            candidate("laser_cut", [cpart(FIRST_PART, "tst_sheet", step("laser", "tst_laser", "local"))])
        ],
    )


def approval_reason(lamp_arm: Path) -> str:
    [unknown] = results(entry(judgement(lamp_arm), FIRST_PART, "laser_cut"), "material_approval")
    assert unknown.outcome is Outcome.unknown
    assert unknown.reason is not None
    return unknown.reason


def test_an_engraving_approval_is_not_credited_for_cutting(lamp_arm: Path) -> None:
    """IR-065: the approval is for engraving; the step cuts."""
    write_record(lamp_arm, sheet_fixture(operations=["engrave"], thickness=known(quantity(3))))

    assert (
        "only for engrave, not cut: an approval for another operation is never credited"
        in approval_reason(lamp_arm)
    )


def test_a_cutting_approval_that_states_no_operation_is_not_known_to_cover_cutting(lamp_arm: Path) -> None:
    fixture = sheet_fixture(operations=["cut"], thickness=known(quantity(3)))
    del fixture.capabilities[0]["materials"][0]["operations"]
    write_record(lamp_arm, fixture)

    assert "states no operation scope" in approval_reason(lamp_arm)


def recorded_operation(kind: str, capability_id: str, provider: str | None) -> dict[str, object]:
    operation: dict[str, object] = {"id": "step", "kind": kind, "capability": capability_id}
    if provider is not None:
        operation["provider"] = provider
    return operation


def recorded_step(
    lamp_arm: Path,
    operation: dict[str, object],
    thickness_mm: float,
    material_id: str = "tst_sheet",
    *,
    stock_profile: str | bool = True,
) -> None:
    """The record's own route for the first part is the one operation, on stock of the given thickness. The stock
    names the part's material profile (True), no profile (False) or the profile given."""
    stock: dict[str, object] = {"thickness": known(quantity(thickness_mm))}
    if stock_profile:
        stock["material_profile"] = material_id if stock_profile is True else stock_profile
    operation = operation | {"setup": {"stock": stock}}

    def change(data: dict[str, object]) -> None:
        data["intent"]["material_profile"] = material_id  # type: ignore[index]
        data["intent"]["route"] = [operation]  # type: ignore[index]

    set_part(lamp_arm, FIRST_PART, change)


def recorded_cut(lamp_arm: Path, thickness_mm: float) -> None:
    """The record's own route for the first part is the laser cut, on stock of the given thickness."""
    recorded_step(lamp_arm, recorded_operation("laser", "tst_laser", "local"), thickness_mm)


def test_a_stock_thickness_outside_the_approved_range_is_not_credited(lamp_arm: Path) -> None:
    thickness = known({"lower": 1, "upper": 3, "units": "mm"})
    write_record(lamp_arm, sheet_fixture(operations=["cut"], thickness=thickness))
    recorded_cut(lamp_arm, 5)

    assert "the stock thickness 5 mm lies outside" in approval_reason(lamp_arm)


def test_a_stock_thickness_within_the_approved_range_is_not_a_gap(lamp_arm: Path) -> None:
    thickness = known({"lower": 1, "upper": 3, "units": "mm"})
    write_record(lamp_arm, sheet_fixture(operations=["cut"], thickness=thickness))
    recorded_cut(lamp_arm, 2)

    reason = approval_reason(lamp_arm)

    assert "thickness" not in reason
    assert "does not identify the coating" in reason


def test_a_candidate_on_another_route_states_no_stock_thickness(lamp_arm: Path) -> None:
    write_record(lamp_arm, sheet_fixture(operations=["cut"], thickness=known(quantity(3))))

    assert "the step states no stock thickness" in approval_reason(lamp_arm)


def test_an_approval_that_states_no_thickness_leaves_the_stock_unknown(lamp_arm: Path) -> None:
    write_record(lamp_arm, sheet_fixture(operations=["cut"], thickness=None))

    assert "states no thickness, so the stock it covers is unknown" in approval_reason(lamp_arm)


def coating_result(
    lamp_arm: Path, approved: str, stock_coating: dict[str, object] | None
) -> tuple[Outcome, str | None]:
    """The material approval of the laser cut, for an approval of `approved` coating, on recorded 3 mm stock that
    states `stock_coating`."""
    write_record(
        lamp_arm, sheet_fixture(operations=["cut"], thickness=known(quantity(3)), coating=known(approved))
    )
    recorded_cut(lamp_arm, 3)
    if stock_coating is not None:
        set_part(
            lamp_arm,
            FIRST_PART,
            lambda data: data["intent"]["route"][0]["setup"]["stock"].update(coating=stock_coating),
        )
    [found] = results(entry(judgement(lamp_arm), FIRST_PART, "laser_cut"), "material_approval")
    return found.outcome, found.reason


def test_coated_stock_is_not_credited_against_an_approval_for_uncoated_stock(lamp_arm: Path) -> None:
    """IR-065: the approval is for uncoated stock (`none`); the stock carries a film."""
    outcome, reason = coating_result(lamp_arm, "none", known("PE film"))

    assert outcome is Outcome.unknown
    assert reason is not None
    assert "the stock's coating PE film is not the none that" in reason


def test_uncoated_stock_is_credited_against_an_approval_for_uncoated_stock(lamp_arm: Path) -> None:
    outcome, reason = coating_result(lamp_arm, "none", known("none"))

    assert outcome is Outcome.pass_, reason


def test_a_coating_name_is_matched_without_case_or_spacing_differences(lamp_arm: Path) -> None:
    outcome, reason = coating_result(lamp_arm, "PE  film", known("pe film"))

    assert outcome is Outcome.pass_, reason


def test_stock_with_another_coating_is_not_credited_against_a_coated_approval(lamp_arm: Path) -> None:
    outcome, reason = coating_result(lamp_arm, "PE film", known("none"))

    assert outcome is Outcome.unknown
    assert reason is not None
    assert "the stock's coating none is not the PE film that" in reason


def test_a_stock_with_no_coating_stays_unknown(lamp_arm: Path) -> None:
    outcome, reason = coating_result(lamp_arm, "none", None)

    assert outcome is Outcome.unknown
    assert reason is not None
    assert "the step states no stock coating" in reason


def test_a_stock_coating_the_record_states_as_unknown_stays_unknown(lamp_arm: Path) -> None:
    outcome, reason = coating_result(lamp_arm, "none", {"status": "unknown", "reason": "TST: not looked up"})

    assert outcome is Outcome.unknown
    assert reason is not None
    assert "the step states no stock coating" in reason


def declared_coating_result(lamp_arm: Path, declared: dict[str, object]) -> tuple[Outcome, str | None]:
    """The material approval of the laser cut for an uncoated-stock approval, on recorded uncoated 3 mm stock,
    where the candidate's step declares `declared` as the stock it cuts."""
    write_record(
        lamp_arm, sheet_fixture(operations=["cut"], thickness=known(quantity(3)), coating=known("none"))
    )
    recorded_cut(lamp_arm, 3)
    set_part(
        lamp_arm,
        FIRST_PART,
        lambda data: data["intent"]["route"][0]["setup"]["stock"].update(coating=known("none")),
    )
    edit_yaml(
        lamp_arm / "design/manufacturing/selection.yaml",
        lambda data: data["candidates"][0]["parts"][0]["route"][0].update(stock=declared),
    )
    [found] = results(entry(judgement(lamp_arm), FIRST_PART, "laser_cut"), "material_approval")
    return found.outcome, found.reason


@pytest.mark.parametrize(
    "declared",
    [
        {"coating": known("PE film")},
        {"coating": {"status": "unknown", "reason": "TST: not looked up"}},
        {"thickness": known(quantity(5))},
        {"thickness": {"status": "unknown", "reason": "TST: not measured"}},
    ],
    ids=["coated", "coating-unknown", "thicker", "thickness-unknown"],
)
def test_a_step_that_declares_other_stock_than_the_record_is_not_credited(
    lamp_arm: Path, declared: dict[str, object]
) -> None:
    """IR-065: the record's uncoated 3 mm stock never stands in for stock the candidate's step declares otherwise."""
    outcome, reason = declared_coating_result(lamp_arm, declared)

    assert outcome is Outcome.unknown
    assert reason is not None
    assert "the step states no stock" in reason


def test_a_step_that_declares_the_recorded_stock_is_credited(lamp_arm: Path) -> None:
    outcome, reason = declared_coating_result(
        lamp_arm, {"thickness": known(quantity(3)), "coating": known("None")}
    )

    assert outcome is Outcome.pass_, reason


def requirement_fixture(
    required: dict[str, object],
    stated: dict[str, object],
    *others: dict[str, object],
    **requirement_fields: Any,
) -> Fixture:
    """One requirement of the `required` criterion, and the printed candidate's authored pass of `stated`,
    with any `others` as further evaluations of the requirement."""
    return Fixture(
        requirements=[
            requirement("REQ-001", subjects=[{"PN": FIRST_PART}], acceptance=[required], **requirement_fields)
        ],
        materials=[material("tst_polymer_c")],
        capabilities=[capability("tst_printer", "fdm", [approval("tst_polymer_c", operations=["print"])])],
        candidates=[
            candidate(
                "printed",
                [cpart(FIRST_PART, "tst_polymer_c", step("fdm", "tst_printer", "local"))],
                evaluations=[evaluation("REQ-001", "pass", stated), *others],
            )
        ],
    )


def requirement_result(lamp_arm: Path) -> tuple[Outcome, str | None]:
    [result] = results(entry(judgement(lamp_arm), FIRST_PART, "printed"), "REQ-001")
    return result.outcome, result.reason


def test_a_result_of_another_dimension_state_does_not_meet_the_requirement(lamp_arm: Path) -> None:
    """IR-065: a pre-coat result offered for the assembled state."""
    required = criterion("clearance", ">=", 0.2, "mm", state="assembled")
    stated = criterion("clearance", ">=", 0.2, "mm", state="as_manufactured")
    write_record(lamp_arm, requirement_fixture(required, stated))

    outcome, reason = requirement_result(lamp_arm)

    assert outcome is Outcome.unknown
    assert reason is not None
    assert "the authored pass states clearance >= 0.2 mm, which is another criterion" in reason


def test_a_result_of_the_same_dimension_state_meets_the_requirement(lamp_arm: Path) -> None:
    required = criterion("clearance", ">=", 0.2, "mm", state="assembled")
    write_record(lamp_arm, requirement_fixture(required, required))

    assert requirement_result(lamp_arm)[0] is Outcome.pass_


def test_a_result_under_other_test_conditions_does_not_meet_the_requirement(lamp_arm: Path) -> None:
    required = criterion("wear_depth", "<=", 0.1, "mm", conditions="dry, 23 deg_C")
    stated = criterion("wear_depth", "<=", 0.1, "mm", conditions="wet, 60 deg_C")
    write_record(lamp_arm, requirement_fixture(required, stated))

    assert requirement_result(lamp_arm)[0] is Outcome.unknown


def test_a_result_states_the_same_limit_in_another_unit(lamp_arm: Path) -> None:
    stated = criterion("wear_depth", "<=", 0.0001, "m")
    write_record(lamp_arm, requirement_fixture(WEAR, stated))

    assert requirement_result(lamp_arm)[0] is Outcome.pass_


def test_an_authored_pass_at_a_non_strict_bound_does_not_satisfy_a_strict_requirement(lamp_arm: Path) -> None:
    """The vendor's authored pass states `>= 100`; a requirement of `> 100` is a different criterion, so the
    claim is never credited."""
    required = criterion("yield_strength", ">", 100, "MPa")
    stated = criterion("yield_strength", ">=", 100, "MPa")
    write_record(lamp_arm, requirement_fixture(required, stated))

    outcome, reason = requirement_result(lamp_arm)

    assert outcome is Outcome.unknown
    assert reason is not None
    assert "yield_strength >= 100 MPa, which is another criterion" in reason
    assert entry(judgement(lamp_arm), FIRST_PART, "printed").status is Status13.conditional


def test_a_result_without_the_requirements_service_conditions_does_not_meet_it(lamp_arm: Path) -> None:
    """The conditions sit on the requirement, and neither criterion states them."""
    fixture = requirement_fixture(WEAR, WEAR, conditions="wet, 60 deg_C")
    write_record(lamp_arm, fixture)

    outcome, reason = requirement_result(lamp_arm)

    assert outcome is Outcome.unknown
    assert reason is not None
    assert "no evaluation states wear_depth <= 0.1 mm" in reason


def test_a_result_under_the_requirements_service_conditions_meets_it(lamp_arm: Path) -> None:
    stated = criterion("wear_depth", "<=", 0.1, "mm", conditions="wet, 60 deg_C")
    write_record(lamp_arm, requirement_fixture(WEAR, stated, conditions="wet, 60 deg_C"))

    assert requirement_result(lamp_arm)[0] is Outcome.pass_


def test_conditions_the_criterion_and_the_requirement_disagree_on_leave_the_result_unknown(
    lamp_arm: Path,
) -> None:
    """The criterion says dry and the requirement says wet: the dry authored pass is not credited."""
    dry = criterion("wear_depth", "<=", 0.1, "mm", conditions="dry, 20 deg_C")
    write_record(lamp_arm, requirement_fixture(dry, dry, conditions="wet, 60 deg_C"))

    outcome, reason = requirement_result(lamp_arm)

    assert outcome is Outcome.unknown
    assert reason is not None
    assert "which governs is unknown" in reason
    assert entry(judgement(lamp_arm), FIRST_PART, "printed").status is Status13.conditional


ASSEMBLED = criterion("clearance", ">=", 0.2, "mm", state="assembled")
AS_MANUFACTURED = criterion("clearance", ">=", 0.2, "mm", state="as_manufactured")


def test_a_failure_of_another_criterion_does_not_eliminate_a_candidate_that_meets_the_requirement(
    lamp_arm: Path,
) -> None:
    """IR-065 applies to a negative result too: the as-manufactured failure is not the assembled criterion."""
    fixture = requirement_fixture(ASSEMBLED, ASSEMBLED, evaluation("REQ-001", "fail", AS_MANUFACTURED))
    write_record(lamp_arm, fixture)

    found = judgement(lamp_arm)

    printed = entry(found, FIRST_PART, "printed")
    assert [e.outcome for e in results(printed, "REQ-001")] == [Outcome.pass_]
    assert printed.status is Status13.final


def test_a_failure_of_another_criterion_leaves_the_required_one_unknown(lamp_arm: Path) -> None:
    fixture = requirement_fixture(ASSEMBLED, AS_MANUFACTURED)
    fixture.candidates[0]["evaluations"] = [evaluation("REQ-001", "fail", AS_MANUFACTURED)]
    write_record(lamp_arm, fixture)

    found = judgement(lamp_arm)

    printed = entry(found, FIRST_PART, "printed")
    [unknown] = results(printed, "REQ-001")
    assert unknown.outcome is Outcome.unknown
    assert unknown.reason is not None
    assert "the authored fail states clearance >= 0.2 mm, which is another criterion" in unknown.reason
    assert printed.status is Status13.conditional
    assert "REQ-001" not in {e.subject.id for e in printed.evaluations if e.outcome is Outcome.fail}


def test_a_blanket_not_applicable_does_not_stand_in_for_an_unevaluated_criterion(lamp_arm: Path) -> None:
    """The only result that names a criterion is a failure in another state; a not_applicable that names none
    does not say the required criterion is out of scope, so the candidate is not final."""
    fixture = requirement_fixture(ASSEMBLED, AS_MANUFACTURED)
    fixture.candidates[0]["evaluations"] = [
        evaluation("REQ-001", "fail", AS_MANUFACTURED),
        evaluation("REQ-001", "not_applicable"),
    ]
    write_record(lamp_arm, fixture)

    printed = entry(judgement(lamp_arm), FIRST_PART, "printed")

    assert [e.outcome for e in results(printed, "REQ-001")] == [Outcome.unknown]
    assert printed.status is Status13.conditional


def test_a_not_applicable_that_names_the_criterion_is_credited(lamp_arm: Path) -> None:
    fixture = requirement_fixture(ASSEMBLED, ASSEMBLED)
    fixture.candidates[0]["evaluations"] = [evaluation("REQ-001", "not_applicable", ASSEMBLED)]
    write_record(lamp_arm, fixture)

    assert requirement_result(lamp_arm)[0] is Outcome.not_applicable


def test_a_blanket_not_applicable_counts_for_a_requirement_with_no_structured_criterion(
    lamp_arm: Path,
) -> None:
    fixture = requirement_fixture(ASSEMBLED, ASSEMBLED)
    fixture.requirements[0].pop("acceptance")
    fixture.candidates[0]["evaluations"] = [evaluation("REQ-001", "not_applicable")]
    write_record(lamp_arm, fixture)

    assert requirement_result(lamp_arm)[0] is Outcome.not_applicable


FORMING_RANGE = known({"lower": 1, "upper": 3, "units": "mm"})


def forming_fixture() -> Fixture:
    """A sheet-forming step whose approval covers 1 to 3 mm."""
    approved = approval("tst_sheet", operations=["form"], thickness=FORMING_RANGE)
    return Fixture(
        requirements=[requirement("REQ-009", subjects=[{"PN": "LMP-0003"}], acceptance=[WEAR])],
        materials=[material("tst_sheet", "sheet")],
        capabilities=[capability("tst_press", "sheet_forming", [approved])],
        candidates=[
            candidate(
                "pressed", [cpart(FIRST_PART, "tst_sheet", step("sheet_forming", "tst_press", "local"))]
            )
        ],
    )


def pressed_result(lamp_arm: Path) -> tuple[Outcome, str | None]:
    [result] = results(entry(judgement(lamp_arm), FIRST_PART, "pressed"), "material_approval")
    return result.outcome, result.reason


def test_a_thickness_an_approval_states_is_held_to_on_every_step(lamp_arm: Path) -> None:
    """IR-065: the approval's thickness is its scope for a sheet-forming step as much as for a cutting one."""
    write_record(lamp_arm, forming_fixture())

    outcome, reason = pressed_result(lamp_arm)

    assert outcome is Outcome.unknown
    assert reason is not None
    assert "the step states no stock thickness" in reason


def test_stock_outside_the_thickness_an_approval_states_is_not_credited_on_any_step(lamp_arm: Path) -> None:
    write_record(lamp_arm, forming_fixture())
    recorded_step(lamp_arm, recorded_operation("sheet_forming", "tst_press", "local"), 5)

    outcome, reason = pressed_result(lamp_arm)

    assert outcome is Outcome.unknown
    assert reason is not None
    assert "the stock thickness 5 mm lies outside" in reason


def test_stock_within_the_thickness_an_approval_states_is_credited_on_any_step(lamp_arm: Path) -> None:
    write_record(lamp_arm, forming_fixture())
    recorded_step(lamp_arm, recorded_operation("sheet_forming", "tst_press", "local"), 2)

    assert pressed_result(lamp_arm)[0] is Outcome.pass_


@pytest.mark.parametrize("stock_profile", [False, "tst_other_sheet"])
def test_a_stock_thickness_without_the_approved_material_is_not_credited(
    lamp_arm: Path, stock_profile: str | bool
) -> None:
    """A stock that names no material profile, or another one, has an unknown scope: its 2 mm, inside the approved
    range, is not credited to the approval of tst_sheet."""
    write_record(lamp_arm, forming_fixture())
    operation = recorded_operation("sheet_forming", "tst_press", "local")
    recorded_step(lamp_arm, operation, 2, stock_profile=stock_profile)

    outcome, reason = pressed_result(lamp_arm)

    assert outcome is Outcome.unknown
    assert reason is not None
    assert "the step states no stock thickness" in reason


@pytest.mark.parametrize(
    "capability_id, provider",
    [("tst_press_b", "outsourced"), ("tst_press", None)],
)
def test_the_stock_another_shops_operation_cuts_is_not_the_stock_of_this_step(
    lamp_arm: Path, capability_id: str, provider: str | None
) -> None:
    """The record's route is one shop's. Another capability, or a provider the step doesn't state, is another
    operation, so the recorded 5 mm stock is not the candidate step's stock."""
    fixture = forming_fixture()
    fixture.capabilities.append(
        capability(
            "tst_press_b",
            "sheet_forming",
            [approval("tst_sheet", operations=["form"], thickness=FORMING_RANGE)],
        )
        | {"provider": "outsourced"}
    )
    fixture.candidates = [
        candidate("pressed", [cpart(FIRST_PART, "tst_sheet", step("sheet_forming", capability_id, provider))])
    ]
    write_record(lamp_arm, fixture)
    recorded_step(lamp_arm, recorded_operation("sheet_forming", "tst_press", "local"), 5)

    outcome, reason = pressed_result(lamp_arm)

    assert outcome is Outcome.unknown
    assert reason is not None
    assert "the step states no stock thickness" in reason
    assert "lies outside" not in reason


def engraving_prohibition(**extra: object) -> Fixture:
    """A shop that forbids the alloy in the given scope and approves it for machining."""
    forbidden = approval("tst_alloy", status="forbidden", reason="TST: it crazes", **extra)
    shop = capability(
        "tst_shop_a", "cnc", [forbidden, approval("tst_alloy", operations=["machine"])], "outsourced"
    )
    return machined(
        capabilities=[shop],
        candidates=[
            candidate("via_shop_a", [cpart(FIRST_PART, "tst_alloy", step("cnc", "tst_shop_a", "outsourced"))])
        ],
    )


def machining_result(lamp_arm: Path) -> tuple[Status13, list[Outcome]]:
    shop = entry(judgement(lamp_arm), FIRST_PART, "via_shop_a")
    return shop.status, [e.outcome for e in results(shop, "material_approval")]


def test_a_prohibition_for_another_operation_does_not_eliminate_the_candidate(lamp_arm: Path) -> None:
    """The shop forbids the alloy for engraving; the step machines it, and the shop approves that."""
    write_record(lamp_arm, engraving_prohibition(operations=["engrave"]))

    assert machining_result(lamp_arm) == (Status13.final, [Outcome.pass_])


def test_a_prohibition_for_the_steps_operation_eliminates_the_candidate(lamp_arm: Path) -> None:
    write_record(lamp_arm, engraving_prohibition(operations=["machine"]))

    assert machining_result(lamp_arm) == (Status13.eliminated, [Outcome.fail])


def forbidden_range() -> dict[str, object]:
    return {"thickness": known({"lower": 1, "upper": 3, "units": "mm"})}


def test_a_prohibition_scoped_to_thickness_is_unknown_when_the_step_states_no_stock(lamp_arm: Path) -> None:
    write_record(lamp_arm, engraving_prohibition(**forbidden_range()))

    status, outcomes = machining_result(lamp_arm)

    assert (status, outcomes) == (Status13.conditional, [Outcome.unknown])


@pytest.mark.parametrize(
    "thickness_mm, expected",
    [(2, (Status13.eliminated, [Outcome.fail])), (5, (Status13.final, [Outcome.pass_]))],
)
def test_a_prohibition_scoped_to_thickness_applies_only_to_stock_within_it(
    lamp_arm: Path, thickness_mm: float, expected: tuple[Status13, list[Outcome]]
) -> None:
    write_record(lamp_arm, engraving_prohibition(**forbidden_range()))
    recorded_step(lamp_arm, recorded_operation("cnc", "tst_shop_a", "outsourced"), thickness_mm, "tst_alloy")

    assert machining_result(lamp_arm) == expected


def test_a_prohibition_scoped_to_thickness_is_unknown_for_stock_that_names_no_profile(lamp_arm: Path) -> None:
    write_record(lamp_arm, engraving_prohibition(**forbidden_range()))
    operation = recorded_operation("cnc", "tst_shop_a", "outsourced")
    recorded_step(lamp_arm, operation, 2, "tst_alloy", stock_profile=False)

    assert machining_result(lamp_arm) == (Status13.conditional, [Outcome.unknown])
