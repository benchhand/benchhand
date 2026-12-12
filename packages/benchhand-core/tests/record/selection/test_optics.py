# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The see-through constraint (spec 013 FR-012; IR-067): only a see-through part rules out an additive route, and a
translucent one does not. A see-through part is met by a purchased transparent part or identified transparent stock.

Ported from the prototype's `test_selection.py`: `opaque_processes_are_eliminated_and_identified_stock_is_recommended`
and `recorded_purchase_criteria_make_a_purchased_window_feasible`. The prototype eliminated a part that is
translucent or only names an optical function; IR-067's acceptance case (a printed translucent diffuser stays a
candidate and a printed see-through window does not) is new. The stock is machined (`cnc`): a laser step's approval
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
    source,
    step,
    write_record,
)

TRANSMISSION = criterion("light_transmission", ">=", 85, "percent")
WEAR = criterion("wear_depth", "<=", 0.1, "mm")
NEW_PART = "LMP-0099"
PURCHASE = {
    "identity": known("TST window 1"),
    "specification": known("TST clear grade"),
    "ratings": {"status": "not_applicable", "reason": "no rating applies"},
    "optical": known("TST optical grade A"),
    "supplier_evidence": [datasheet()],
}


def transmission(value: float) -> list[dict[str, Any]]:
    return [prop("light_transmission", quantity(value, "percent"), temperature=None)]


def unsourced(found: dict[str, Any]) -> dict[str, Any]:
    """`found`, a property, with a user-declared source: not a datasheet, supplier or test one."""
    return found | {"value": found["value"] | {"sources": [source()]}}


def window_candidates() -> Fixture:
    """A window that must pass light, as an FDM and a resin print, machined from identified clear bar, and bought.
    Every route meets the transmission figure the profiles state, but the print routes are opaque."""
    return Fixture(
        requirements=[requirement("REQ-001", subjects=[{"PN": FIRST_PART}], acceptance=[TRANSMISSION])],
        materials=[
            grade_material("tst_polymer_j", properties=transmission(80)),
            grade_material("tst_resin_l", properties=transmission(88)),
            grade_material("tst_clear_bar", "wrought", transmission(92)),
        ],
        capabilities=[
            capability("tst_printer", "fdm", [approval("tst_polymer_j", operations=["print"])]),
            capability("tst_resin_printer", "resin", [approval("tst_resin_l", operations=["print"])]),
            capability("tst_mill", "cnc", [approval("tst_clear_bar", operations=["machine"])], "outsourced"),
        ],
        candidates=[
            candidate(
                "fdm_window", [cpart(FIRST_PART, "tst_polymer_j", step("fdm", "tst_printer", "local"))]
            ),
            candidate(
                "resin_window",
                [cpart(FIRST_PART, "tst_resin_l", step("resin", "tst_resin_printer", "local"))],
            ),
            candidate(
                "machined_window", [cpart(FIRST_PART, "tst_clear_bar", step("cnc", "tst_mill", "outsourced"))]
            ),
            candidate("purchased_window", [cpart(FIRST_PART, "tst_clear_bar", step("purchased"))]),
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


def buy_window(purchase: dict[str, Any], provider: str | None = None) -> Callable[[dict[str, Any]], None]:
    def edit(data: dict[str, Any]) -> None:
        data["intent"]["material_profile"] = "tst_clear_bar"
        bought = {"id": "buy", "kind": "purchased", "title": "Buy the window", "purchase": purchase}
        data["intent"]["route"] = [bought | ({"provider": provider} if provider is not None else {})]

    return edit


def test_opaque_processes_are_eliminated_and_identified_stock_is_recommended(lamp_arm: Path) -> None:
    write_record(lamp_arm, window_candidates())
    set_part(lamp_arm, FIRST_PART, make_transparent())

    found = judgement(lamp_arm)

    statuses = {c.id: c.status for c in decision(found, FIRST_PART).candidates}
    assert statuses == {
        "fdm_window": Status13.eliminated,
        "resin_window": Status13.eliminated,
        "machined_window": Status13.final,
        "purchased_window": Status13.conditional,
    }
    resin = entry(found, FIRST_PART, "resin_window")
    assert [e.outcome for e in results(resin, "see_through")] == [Outcome.fail]
    assert [e.outcome for e in results(resin, "REQ-001")] == [Outcome.pass_], (
        "a passing transmission figure does not make an opaque process a transparent route"
    )
    [opaque] = results(resin, "see_through")
    assert opaque.reason is not None
    assert "resin is an opaque process" in opaque.reason
    assert [e.outcome for e in results(entry(found, FIRST_PART, "machined_window"), "see_through")] == [
        Outcome.pass_
    ]
    [bought] = results(entry(found, FIRST_PART, "purchased_window"), "see_through")
    assert bought.outcome is Outcome.unknown
    assert bought.reason is not None
    assert "holds no purchase criteria" in bought.reason
    recommendation = decision(found, FIRST_PART).recommendation
    assert recommendation.primary == "machined_window"
    assert recommendation.conditional is False


def test_stock_whose_grade_or_optical_source_is_not_recorded_is_not_identified_transparent_stock(
    lamp_arm: Path,
) -> None:
    fixture = window_candidates()
    fixture.materials[2] = material("tst_clear_bar", "wrought") | {
        "properties": transmission(92),
        "level": "family",
    }
    write_record(lamp_arm, fixture)
    set_part(lamp_arm, FIRST_PART, make_transparent())

    machined = entry(judgement(lamp_arm), FIRST_PART, "machined_window")

    [clear] = results(machined, "see_through")
    assert clear.outcome is Outcome.unknown
    assert clear.reason is not None
    assert "the stock's grade profile is not identified" in clear.reason
    assert machined.status is Status13.conditional


@pytest.mark.parametrize(
    "purchase, expected",
    [
        (PURCHASE, Outcome.pass_),
        (PURCHASE | {"optical": {"status": "unknown", "reason": "no grade stated"}}, Outcome.unknown),
        (PURCHASE | {"supplier_evidence": None}, Outcome.unknown),
    ],
)
def test_recorded_purchase_criteria_make_a_purchased_window_feasible(
    lamp_arm: Path, purchase: dict[str, Any], expected: Outcome
) -> None:
    write_record(lamp_arm, window_candidates())
    set_part(
        lamp_arm,
        FIRST_PART,
        make_transparent(buy_window({k: v for k, v in purchase.items() if v is not None})),
    )

    bought = entry(judgement(lamp_arm), FIRST_PART, "purchased_window")

    assert [e.outcome for e in results(bought, "see_through")] == [expected]
    assert bought.status is (Status13.final if expected is Outcome.pass_ else Status13.conditional)


@pytest.mark.parametrize(
    "stock, expected, said",
    [
        ([prop("light_transmission", quantity(92, "percent"), temperature=None)], Outcome.pass_, ""),
        (
            [prop("light_transmission", quantity(0, "percent"), temperature=None)],
            Outcome.unknown,
            "contradicts",
        ),
        (
            [prop("light_transmission", quantity(50, "percent"), temperature=None)],
            Outcome.unknown,
            "contradicts",
        ),
        (
            [prop("light_transmission", {"lower": 70, "upper": 90, "units": "percent"}, temperature=None)],
            Outcome.unknown,
            "light_transmission of the stock does not establish transparency",
        ),
        ([prop("haze", quantity(2, "percent"), temperature=None)], Outcome.pass_, ""),
        ([prop("haze", quantity(40, "percent"), temperature=None)], Outcome.unknown, "contradicts"),
        (
            [
                prop("light_transmission", quantity(92, "percent"), temperature=None),
                prop("haze", quantity(40, "percent"), temperature=None),
            ],
            Outcome.unknown,
            "contradicts",
        ),
        # A passing haze does not make up for a transmission that straddles its bound.
        (
            [
                prop("haze", quantity(2, "percent"), temperature=None),
                prop("light_transmission", {"lower": 70, "upper": 90, "units": "percent"}, temperature=None),
            ],
            Outcome.unknown,
            "light_transmission of the stock does not establish transparency",
        ),
        # Nor does it make up for a stated reading that no datasheet, supplier or test source backs.
        (
            [
                prop("haze", quantity(2, "percent"), temperature=None),
                unsourced(prop("light_transmission", quantity(92, "percent"), temperature=None)),
            ],
            Outcome.unknown,
            "light_transmission of the stock does not establish transparency",
        ),
        # Nor for a reading recorded with its value unknown: a recorded unknown is not an absent reading.
        (
            [
                prop("haze", quantity(2, "percent"), temperature=None),
                prop("light_transmission", quantity(92, "percent"), temperature=None)
                | {"value": {"status": "unknown", "reason": "TST: the datasheet does not give it"}},
            ],
            Outcome.unknown,
            "light_transmission of the stock does not establish transparency",
        ),
        (
            [
                prop("haze", quantity(2, "percent"), temperature=None),
                prop("light_transmission", quantity(92, "percent"), temperature=None),
            ],
            Outcome.pass_,
            "",
        ),
        ([prop("density", quantity(1.2, "g_cm3"), temperature=None)], Outcome.unknown, "no datasheet"),
    ],
)
def test_sourced_optical_values_support_see_through_only_when_they_establish_transparency(
    lamp_arm: Path, stock: list[dict[str, Any]], expected: Outcome, said: str
) -> None:
    """A sourced number is not proof: stock with 0 % light transmission is not transparent stock."""
    fixture = window_candidates()
    fixture.materials[2] = grade_material("tst_clear_bar", "wrought", stock)
    write_record(lamp_arm, fixture)
    set_part(lamp_arm, FIRST_PART, make_transparent())

    machined = entry(judgement(lamp_arm), FIRST_PART, "machined_window")

    [clear] = results(machined, "see_through")
    assert clear.outcome is expected
    assert said in (clear.reason or "")


def purchased_alternatives() -> Fixture:
    """A part whose record buys item A with a known grade, and four purchased alternatives: one on the recorded
    route that states nothing of its own, one with its own known grade, one whose own grade is unknown, and one of
    another material that states nothing."""
    fixture = window_candidates()
    unknown_grade = PURCHASE | {"optical": {"status": "unknown", "reason": "no grade stated"}}
    fixture.materials.append(grade_material("tst_other_bar", "wrought", transmission(92)))
    fixture.candidates = [
        candidate("recorded_item", [cpart(FIRST_PART, "tst_clear_bar", step("purchased"))]),
        candidate(
            "own_grade", [cpart(FIRST_PART, "tst_clear_bar", step("purchased") | {"purchase": PURCHASE})]
        ),
        candidate(
            "unknown_grade",
            [cpart(FIRST_PART, "tst_clear_bar", step("purchased") | {"purchase": unknown_grade})],
        ),
        candidate("another_item", [cpart(FIRST_PART, "tst_other_bar", step("purchased"))]),
    ]
    return fixture


@pytest.mark.parametrize(
    "name, expected",
    [
        ("recorded_item", Outcome.pass_),
        ("own_grade", Outcome.pass_),
        ("unknown_grade", Outcome.unknown),
        ("another_item", Outcome.unknown),
    ],
)
def test_a_purchased_alternative_is_judged_on_its_own_criteria_not_the_recorded_items(
    lamp_arm: Path, name: str, expected: Outcome
) -> None:
    write_record(lamp_arm, purchased_alternatives())
    set_part(lamp_arm, FIRST_PART, make_transparent(buy_window(PURCHASE)))

    bought = entry(judgement(lamp_arm), FIRST_PART, name)

    assert [e.outcome for e in results(bought, "see_through")] == [expected]


@pytest.mark.parametrize(
    "recorded, stated, expected",
    [
        (None, None, Outcome.pass_),
        ("local", "local", Outcome.pass_),
        ("local", "outsourced", Outcome.unknown),
        ("local", None, Outcome.unknown),
        (None, "outsourced", Outcome.unknown),
    ],
)
def test_a_purchased_step_borrows_the_recorded_grade_only_from_the_same_provider(
    lamp_arm: Path, recorded: str | None, stated: str | None, expected: Outcome
) -> None:
    """The step states no criteria of its own. Another stated provider, or one side naming a provider and the
    other not, is another supplier's item: it does not borrow the recorded item's grade."""
    fixture = window_candidates()
    fixture.candidates = [
        candidate("bought", [cpart(FIRST_PART, "tst_clear_bar", step("purchased", None, stated))])
    ]
    write_record(lamp_arm, fixture)
    set_part(lamp_arm, FIRST_PART, make_transparent(buy_window(PURCHASE, recorded)))

    bought = entry(judgement(lamp_arm), FIRST_PART, "bought")

    assert [e.outcome for e in results(bought, "see_through")] == [expected]


@pytest.mark.parametrize("graded_first", [False, True])
def test_a_purchased_step_borrows_no_recorded_grade_when_the_purchase_is_ambiguous(
    lamp_arm: Path, graded_first: bool
) -> None:
    """The record buys twice: an outsourced blank whose grade is unknown, and a local window with the grade,
    after the blank or before it. The candidate buys locally and then outsourced, so with the blank first its
    providers are the record's reversed. Either way, which bought item has the grade is ambiguous, so none is
    lent."""
    blank = {
        "id": "buy_blank",
        "kind": "purchased",
        "title": "Buy the blank",
        "provider": "outsourced",
        "purchase": PURCHASE | {"optical": {"status": "unknown", "reason": "no grade stated"}},
    }
    window = {
        "id": "buy",
        "kind": "purchased",
        "title": "Buy the window",
        "provider": "local",
        "purchase": PURCHASE,
    }

    def buy_twice(data: dict[str, Any]) -> None:
        data["intent"]["material_profile"] = "tst_clear_bar"
        data["intent"]["route"] = [window, blank] if graded_first else [blank, window]

    fixture = window_candidates()
    fixture.candidates = [
        candidate(
            "bought",
            [
                cpart(
                    FIRST_PART,
                    "tst_clear_bar",
                    step("purchased", None, "local"),
                    step("purchased", None, "outsourced"),
                )
            ],
        )
    ]
    write_record(lamp_arm, fixture)
    set_part(lamp_arm, FIRST_PART, make_transparent(buy_twice))

    bought = entry(judgement(lamp_arm), FIRST_PART, "bought")

    assert [e.outcome for e in results(bought, "see_through")] == [Outcome.unknown]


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


@pytest.mark.parametrize(
    "transparency, functions, expected, status",
    [
        ("translucent", OPTICAL, None, Status13.final),
        ("translucent", None, None, Status13.final),
        ("opaque", OPTICAL, None, Status13.final),
        (None, None, None, Status13.final),
        ("transparent", OPTICAL, Outcome.fail, Status13.eliminated),
        ("transparent", None, Outcome.fail, Status13.eliminated),
        (None, OPTICAL, Outcome.unknown, Status13.conditional),
    ],
)
def test_a_printed_translucent_diffuser_stays_a_candidate_and_a_printed_see_through_window_does_not(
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


def test_a_proposed_see_through_part_on_an_additive_route_is_ruled_out(lamp_arm: Path) -> None:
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
            )
            for name, declared in (("lens", proposed), ("diffuser", translucent))
        ],
        requirements=[requirement("REQ-001", subjects=[{"PN": NEW_PART}], acceptance=[WEAR])],
    )
    write_record(lamp_arm, fixture)

    found = judgement(lamp_arm)

    lens = entry(found, NEW_PART, "lens")
    assert [e.outcome for e in results(lens, "see_through")] == [Outcome.fail]
    assert lens.status is Status13.eliminated
    assert results(entry(found, NEW_PART, "diffuser"), "see_through") == []
