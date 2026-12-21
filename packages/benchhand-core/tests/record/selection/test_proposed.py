# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""Proposed candidates (spec 013 FR-011; IR-066): a part the candidate introduces, with no part record yet, is judged
on its own declared evidence and is never reported as a missing part record."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest
from benchhand_contracts.models.record import selection_assessment_schema as assessment
from benchhand_contracts.models.record.selection_assessment_schema import Outcome, Status13

from .support import (
    FIRST_PART,
    SECOND_PART,
    Fixture,
    approval,
    candidate,
    capability,
    cpart,
    criterion,
    entry,
    evaluation,
    judgement,
    known,
    material,
    requirement,
    results,
    step,
    write_record,
)

NEW_PART = "LMP-0099"
RATING = criterion("rated_load", ">=", 50, "N")
NOT_APPLICABLE = {"status": "not_applicable", "reason": "a catalogue part has no material profile of its own"}


def proposed(sourcing: str, **extra: Any) -> dict[str, Any]:
    return {"title": "TST new part", "sourcing": sourcing, "reason": "the candidate needs it"} | extra


IDENTIFIED = {
    "identity": known("TST maker 1234"),
    "specification": known("TST bearing grade"),
    "ratings": known("TST rated 80 N"),
}


def catalogue_bearing(**purchase: Any) -> dict[str, Any]:
    """A proposed catalogue part: its route is the purchase, whose criteria identify the item. `purchase` replaces
    those facts."""
    return cpart(
        NEW_PART,
        NOT_APPLICABLE,
        {"kind": "purchased", "capability": NOT_APPLICABLE, "purchase": IDENTIFIED | purchase},
        proposed=proposed("catalogue"),
    )


def bearing_fixture(**override: Any) -> Fixture:
    fixture = Fixture(
        requirements=[requirement("REQ-001", subjects=[{"PN": NEW_PART}], acceptance=[RATING])],
        materials=[],
        capabilities=[],
        candidates=[
            candidate(
                "bought_bearing", [catalogue_bearing()], evaluations=[evaluation("REQ-001", "pass", RATING)]
            )
        ],
    )
    for name, value in override.items():
        setattr(fixture, name, value)
    return fixture


def test_a_proposed_catalogue_candidate_is_judged_on_its_own_evidence_and_not_reported_missing(
    lamp_arm: Path,
) -> None:
    """IR-066: LMP-0099 has no part record, and the candidate says why."""
    write_record(lamp_arm, bearing_fixture())

    found = judgement(lamp_arm)

    bearing = entry(found, NEW_PART, "bought_bearing")
    assert bearing.status is Status13.final
    [part] = results(bearing, "part")
    assert part.outcome is Outcome.not_applicable
    assert part.reason is not None
    assert "proposed by the candidate, with no part record" in part.reason
    assert [e.outcome for e in results(bearing, "REQ-001")] == [Outcome.pass_]
    assert [e.outcome for e in results(bearing, "purchase")] == [Outcome.pass_]
    assert found.decisions[0].recommendation.primary == "bought_bearing"


def test_a_part_with_no_record_that_the_candidate_does_not_propose_is_reported_missing(
    lamp_arm: Path,
) -> None:
    unproposed = catalogue_bearing()
    del unproposed["proposed"]
    fixture = bearing_fixture(candidates=[candidate("bought_bearing", [unproposed])])
    write_record(lamp_arm, fixture)

    bearing = entry(judgement(lamp_arm), NEW_PART, "bought_bearing")

    [part] = results(bearing, "part")
    assert part.outcome is Outcome.unknown
    assert part.reason == f"{NEW_PART} has no design/parts/{NEW_PART}/part.yaml"
    assert bearing.status is Status13.conditional


def test_a_part_the_candidate_proposes_and_the_record_declares_is_unknown(lamp_arm: Path) -> None:
    declared = cpart(
        FIRST_PART, NOT_APPLICABLE, catalogue_bearing()["route"][0], proposed=proposed("catalogue")
    )
    fixture = bearing_fixture(candidates=[candidate("bought_bearing", [declared])])
    write_record(lamp_arm, fixture)

    [part] = results(entry(judgement(lamp_arm), FIRST_PART, "bought_bearing"), "part")

    assert part.outcome is Outcome.unknown
    assert part.reason is not None
    assert "already declares it" in part.reason


def test_a_proposed_part_is_judged_by_its_own_route_and_capability(lamp_arm: Path) -> None:
    made = cpart(NEW_PART, "tst_polymer_c", step("fdm", "tst_printer", "local"), proposed=proposed("make"))
    fixture = bearing_fixture(
        materials=[material("tst_polymer_c")],
        capabilities=[
            capability("tst_printer", "fdm", [approval("tst_polymer_c", status="forbidden", reason="TST")])
        ],
        candidates=[candidate("printed_part", [made], evaluations=[evaluation("REQ-001", "pass", RATING)])],
    )
    write_record(lamp_arm, fixture)

    printed = entry(judgement(lamp_arm), NEW_PART, "printed_part")

    assert printed.status is Status13.eliminated
    assert [e.outcome for e in results(printed, "material_approval")] == [Outcome.fail]


def test_a_proposed_part_meets_the_requirements_its_declared_functions_name(lamp_arm: Path) -> None:
    """REQ-002 is on the second part, but the proposed part declares a function that serves it."""
    functions = [{"function": "structural", "requirements": ["REQ-002"]}]
    new_part = catalogue_bearing() | {"proposed": proposed("catalogue", functions=functions)}
    fixture = bearing_fixture(candidates=[candidate("bought_bearing", [new_part])])
    fixture.requirements = [requirement("REQ-002", subjects=[{"PN": SECOND_PART}], acceptance=[RATING])]
    write_record(lamp_arm, fixture)

    bearing = entry(judgement(lamp_arm), NEW_PART, "bought_bearing")

    [unknown] = results(bearing, "REQ-002")
    assert unknown.outcome is Outcome.unknown
    assert bearing.status is Status13.conditional


UNKNOWN = {"status": "unknown", "reason": "TST: not looked up"}
DESIGNATION = {
    "kind": "standard_designation",
    "standard": "ISO 4762",
    "size": "M3",
    "length": 8,
    "property_class": "8.8",
}


def bought_bearing(lamp_arm: Path, bearing: dict[str, Any]) -> assessment.SelectionCandidate:
    fixture = bearing_fixture(
        candidates=[
            candidate("bought_bearing", [bearing], evaluations=[evaluation("REQ-001", "pass", RATING)])
        ]
    )
    write_record(lamp_arm, fixture)
    return entry(judgement(lamp_arm), NEW_PART, "bought_bearing")


@pytest.mark.parametrize(
    "facts, gap",
    [
        ({"identity": UNKNOWN}, "names neither an identity nor a designation"),
        ({"specification": UNKNOWN}, "specification is unknown"),
        ({"ratings": UNKNOWN}, "ratings is unknown"),
    ],
)
def test_a_catalogue_proposal_whose_purchase_does_not_identify_the_item_is_unknown(
    lamp_arm: Path, facts: dict[str, Any], gap: str
) -> None:
    """Only the purchase facts change: the proposal still has its authored pass, its route and its part."""
    bearing = bought_bearing(lamp_arm, catalogue_bearing(**facts))

    [purchase] = results(bearing, "purchase")
    assert purchase.outcome is Outcome.unknown
    assert purchase.reason is not None
    assert gap in purchase.reason
    assert bearing.status is Status13.conditional


def test_a_designation_identifies_a_catalogue_proposal_without_an_identity(lamp_arm: Path) -> None:
    bearing = bought_bearing(lamp_arm, catalogue_bearing(identity=UNKNOWN, designation=DESIGNATION))

    assert [e.outcome for e in results(bearing, "purchase")] == [Outcome.pass_]
    assert bearing.status is Status13.final


@pytest.mark.parametrize("optical", [None, NOT_APPLICABLE, known("TST clear")])
def test_a_see_through_catalogue_proposal_needs_no_optical_grade(
    lamp_arm: Path, optical: dict[str, Any] | None
) -> None:
    """The user verifies transparency (spec 013 FR-012), so the purchase's optical grade is not asked for."""
    bearing = catalogue_bearing(**({"optical": optical} if optical is not None else {}))
    bearing["proposed"] = proposed("catalogue", transparency="transparent")

    found = bought_bearing(lamp_arm, bearing)

    assert [e.outcome for e in results(found, "purchase")] == [Outcome.pass_]
    assert [e.outcome for e in results(found, "see_through")] == [Outcome.unknown]
    assert found.status is Status13.final


def test_a_proposal_does_not_take_a_mandatory_requirement_from_a_rival(lamp_arm: Path) -> None:
    """REQ-001 is on the product, and a proposal's declared function names it. The proposal's candidate is
    the one it belongs to: the rival that never evaluated REQ-001 is held back whether or not it exists."""
    functions = [{"function": "structural", "requirements": ["REQ-001"]}]
    proposal = catalogue_bearing() | {"proposed": proposed("catalogue", functions=functions)}
    printed = cpart(FIRST_PART, "tst_polymer_c", step("fdm", "tst_printer", "local"))
    rival = candidate("rival", [printed])
    fixture = bearing_fixture(
        requirements=[requirement("REQ-001", acceptance=[RATING])],
        materials=[material("tst_polymer_c")],
        capabilities=[capability("tst_printer", "fdm", [approval("tst_polymer_c", operations=["print"])])],
        candidates=[rival],
    )
    write_record(lamp_arm, fixture)
    alone = entry(judgement(lamp_arm), FIRST_PART, "rival")

    fixture.candidates = [rival, candidate("with_proposal", [printed, proposal])]
    write_record(lamp_arm, fixture)
    found = judgement(lamp_arm)
    beside = entry(found, FIRST_PART, "rival")

    assert alone.status is Status13.conditional
    assert beside == alone
    assert [e.outcome for e in results(beside, "REQ-001")] == [Outcome.unknown]
    assert [e.outcome for e in results(entry(found, NEW_PART, "with_proposal"), "REQ-001")] == [
        Outcome.unknown
    ]
