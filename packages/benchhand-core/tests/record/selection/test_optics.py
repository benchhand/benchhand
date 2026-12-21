# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The see-through constraint (spec 013 FR-012): 0.3.0 has no transparency threshold and no route is ruled out
for it. A part declared transparent gets a `see_through` result that is not assessed (an unknown, never a pass)
and not mandatory, with a reason that says the user verifies transparency and recommends checking the supplier's
transmission and haze data or picking a clear grade. A part that only names an optical function and states no
transparency stays a mandatory unknown.

Supersedes the prototype's `opaque_processes_are_eliminated_and_identified_stock_is_recommended` and
`recorded_purchase_criteria_make_a_purchased_window_feasible`, and IR-067's first acceptance case, by the owner's
decision of 2026-12-20 (bead bhn-h0b4.speckit.implement.3). The stock is machined (`cnc`): a laser step's approval
needs the stock's coating, which the record cannot state (STUB(bhn-h0b4.speckit.implement.2)), so it is never
credited, which `test_constraints` covers."""

from __future__ import annotations

from collections.abc import Callable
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
    datasheet,
    decision,
    entry,
    evaluation,
    grade_material,
    judgement,
    known,
    material,
    prop,
    quantity,
    requirement,
    results,
    set_part,
    step,
    write_record,
)

WEAR = criterion("wear_depth", "<=", 0.1, "mm")
NEW_PART = "LMP-0099"
USER_VERIFIES = "see-through is not assessed: the user verifies transparency"
RECOMMENDATION = (
    "Check the supplier's light transmission and haze data, or pick a clear grade such as PMMA or PC"
)
PURCHASE = {
    "identity": known("TST window 1"),
    "specification": known("TST clear grade"),
    "ratings": {"status": "not_applicable", "reason": "no rating applies"},
    "optical": known("TST optical grade A"),
    "supplier_evidence": [datasheet()],
}


def window_candidates(stock: list[dict[str, Any]] | None = None) -> Fixture:
    """A window as an FDM and a resin print, machined from clear bar, and bought. Each candidate carries an
    authored pass for its one requirement, so the part's transparency is the only thing under test."""
    passing = [evaluation("REQ-001", "pass", WEAR)]
    return Fixture(
        requirements=[requirement("REQ-001", subjects=[{"PN": FIRST_PART}], acceptance=[WEAR])],
        materials=[
            grade_material("tst_polymer_j"),
            grade_material("tst_resin_l"),
            grade_material("tst_clear_bar", "wrought", stock or []),
        ],
        capabilities=[
            capability("tst_printer", "fdm", [approval("tst_polymer_j", operations=["print"])]),
            capability("tst_resin_printer", "resin", [approval("tst_resin_l", operations=["print"])]),
            capability("tst_mill", "cnc", [approval("tst_clear_bar", operations=["machine"])], "outsourced"),
        ],
        candidates=[
            candidate(
                "fdm_window",
                [cpart(FIRST_PART, "tst_polymer_j", step("fdm", "tst_printer", "local"))],
                evaluations=passing,
            ),
            candidate(
                "resin_window",
                [cpart(FIRST_PART, "tst_resin_l", step("resin", "tst_resin_printer", "local"))],
                evaluations=passing,
            ),
            candidate(
                "machined_window",
                [cpart(FIRST_PART, "tst_clear_bar", step("cnc", "tst_mill", "outsourced"))],
                evaluations=passing,
            ),
            candidate(
                "purchased_window",
                [cpart(FIRST_PART, "tst_clear_bar", step("purchased"))],
                evaluations=passing,
            ),
        ],
    )


def make_transparent(
    change: Callable[[dict[str, Any]], None] | None = None,
) -> Callable[[dict[str, Any]], None]:
    def edit(data: dict[str, Any]) -> None:
        data["transparency"] = "transparent"
        data["intent"]["functions"] = [{"function": "optical"}, {"function": "cosmetic"}]
        if change is not None:
            change(data)

    return edit


def buy_window(purchase: dict[str, Any]) -> Callable[[dict[str, Any]], None]:
    def edit(data: dict[str, Any]) -> None:
        data["intent"]["material_profile"] = "tst_clear_bar"
        data["intent"]["route"] = [
            {"id": "buy", "kind": "purchased", "title": "Buy the window", "purchase": purchase}
        ]

    return edit


ROUTES = ["fdm_window", "resin_window", "machined_window", "purchased_window"]


@pytest.mark.parametrize("name", ROUTES)
def test_a_see_through_part_is_not_assessed_on_any_route_and_never_blocks_it(
    lamp_arm: Path, name: str
) -> None:
    write_record(lamp_arm, window_candidates())
    set_part(lamp_arm, FIRST_PART, make_transparent())

    found = entry(judgement(lamp_arm), FIRST_PART, name)

    [window] = results(found, "see_through")
    assert window.outcome is Outcome.unknown
    assert window.reason is not None
    assert USER_VERIFIES in window.reason
    assert found.status is Status13.final


def test_the_not_assessed_see_through_result_recommends_supplier_data_or_a_clear_grade(
    lamp_arm: Path,
) -> None:
    write_record(lamp_arm, window_candidates())
    set_part(lamp_arm, FIRST_PART, make_transparent())

    [window] = results(entry(judgement(lamp_arm), FIRST_PART, "purchased_window"), "see_through")

    assert window.reason == f"{FIRST_PART} is declared transparent; {USER_VERIFIES}. {RECOMMENDATION}"


@pytest.mark.parametrize(
    "stock",
    [
        [],
        [prop("light_transmission", quantity(0, "percent"), temperature=None)],
        [
            prop("light_transmission", quantity(92, "percent"), temperature=None),
            prop("haze", quantity(40, "percent"), temperature=None),
        ],
        [
            prop("light_transmission", quantity(92, "percent"), temperature=None),
            prop("haze", quantity(2, "percent"), temperature=None),
        ],
    ],
)
def test_sourced_transmission_and_haze_neither_pass_nor_fail_a_see_through_part(
    lamp_arm: Path, stock: list[dict[str, Any]]
) -> None:
    """Even stock with 0 % light transmission, or with 92 % and a 2 % haze, gives the same not-assessed result."""
    write_record(lamp_arm, window_candidates(stock))
    set_part(lamp_arm, FIRST_PART, make_transparent())

    machined = entry(judgement(lamp_arm), FIRST_PART, "machined_window")

    [window] = results(machined, "see_through")
    assert window.outcome is Outcome.unknown
    assert window.reason is not None
    assert USER_VERIFIES in window.reason
    assert machined.status is Status13.final


def test_stock_that_is_not_an_identified_grade_does_not_hold_a_see_through_part_back(lamp_arm: Path) -> None:
    fixture = window_candidates()
    fixture.materials[2] = material("tst_clear_bar", "wrought") | {"level": "family"}
    write_record(lamp_arm, fixture)
    set_part(lamp_arm, FIRST_PART, make_transparent())

    [window] = results(entry(judgement(lamp_arm), FIRST_PART, "machined_window"), "see_through")

    assert window.reason is not None
    assert USER_VERIFIES in window.reason


@pytest.mark.parametrize(
    "purchase",
    [
        PURCHASE,
        PURCHASE | {"optical": {"status": "unknown", "reason": "no grade stated"}},
        {k: v for k, v in PURCHASE.items() if k != "supplier_evidence"},
    ],
)
def test_a_purchased_see_through_part_is_not_judged_on_its_optical_grade(
    lamp_arm: Path, purchase: dict[str, Any]
) -> None:
    write_record(lamp_arm, window_candidates())
    set_part(lamp_arm, FIRST_PART, make_transparent(buy_window(purchase)))

    bought = entry(judgement(lamp_arm), FIRST_PART, "purchased_window")

    [window] = results(bought, "see_through")
    assert window.outcome is Outcome.unknown
    assert window.reason is not None
    assert USER_VERIFIES in window.reason
    assert bought.status is Status13.final


def test_a_see_through_window_does_not_lose_the_recommendation_to_its_transparency(lamp_arm: Path) -> None:
    write_record(lamp_arm, window_candidates())
    set_part(lamp_arm, FIRST_PART, make_transparent())

    recommendation = decision(judgement(lamp_arm), FIRST_PART).recommendation

    assert recommendation.primary is not None
    assert recommendation.conditional is False


def printed_window(**override: object) -> Fixture:
    """One printed candidate with an authored pass, so the part's transparency is the only thing under test."""
    fixture = Fixture(
        requirements=[requirement("REQ-001", subjects=[{"PN": FIRST_PART}], acceptance=[WEAR])],
        materials=[material("tst_polymer_j")],
        capabilities=[capability("tst_printer", "fdm", [approval("tst_polymer_j", operations=["print"])])],
        candidates=[
            candidate(
                "printed",
                [cpart(FIRST_PART, "tst_polymer_j", step("fdm", "tst_printer", "local"))],
                evaluations=[evaluation("REQ-001", "pass", WEAR)],
            )
        ],
    )
    for name, value in override.items():
        setattr(fixture, name, value)
    return fixture


OPTICAL = [{"function": "optical"}]


OPTICAL = [{"function": "optical"}]


@pytest.mark.parametrize(
    "transparency, functions, expected, status",
    [
        ("translucent", OPTICAL, None, Status13.final),
        ("translucent", None, None, Status13.final),
        ("opaque", OPTICAL, None, Status13.final),
        (None, None, None, Status13.final),
        ("transparent", OPTICAL, Outcome.unknown, Status13.final),
        ("transparent", None, Outcome.unknown, Status13.final),
        (None, OPTICAL, Outcome.unknown, Status13.conditional),
    ],
)
def test_a_printed_see_through_window_is_not_failed_and_a_translucent_diffuser_has_no_result(
    lamp_arm: Path,
    transparency: str | None,
    functions: list[dict[str, str]] | None,
    expected: Outcome | None,
    status: Status13,
) -> None:
    write_record(lamp_arm, printed_window())

    def declare(data: dict[str, Any]) -> None:
        if transparency is not None:
            data["transparency"] = transparency
        if functions is not None:
            data["intent"]["functions"] = functions

    set_part(lamp_arm, FIRST_PART, declare)

    printed = entry(judgement(lamp_arm), FIRST_PART, "printed")

    assert [e.outcome for e in results(printed, "see_through")] == ([] if expected is None else [expected])
    assert printed.status is status


def test_a_proposed_see_through_part_on_an_additive_route_is_not_ruled_out(lamp_arm: Path) -> None:
    proposed = {
        "title": "TST lens",
        "sourcing": "make",
        "reason": "the candidate needs it",
        "transparency": "transparent",
    }
    translucent = proposed | {"transparency": "translucent"}
    fixture = printed_window(
        candidates=[
            candidate(
                name,
                [cpart(NEW_PART, "tst_polymer_j", step("fdm", "tst_printer", "local"), proposed=declared)],
                evaluations=[evaluation("REQ-001", "pass", WEAR)],
            )
            for name, declared in (("lens", proposed), ("diffuser", translucent))
        ],
        requirements=[requirement("REQ-001", subjects=[{"PN": NEW_PART}], acceptance=[WEAR])],
    )
    write_record(lamp_arm, fixture)

    found = judgement(lamp_arm)

    lens = entry(found, NEW_PART, "lens")
    [window] = results(lens, "see_through")
    assert window.outcome is Outcome.unknown
    assert window.reason is not None
    assert USER_VERIFIES in window.reason
    assert lens.status is Status13.final
    assert results(entry(found, NEW_PART, "diffuser"), "see_through") == []
