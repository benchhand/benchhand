# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The print-bed layout of M6.6a (design-v8.8 §14 M6.6a): FDM parts packed in their hinted orientation onto the bed
less a 5 mm margin, 5 mm apart, in part-number order, a plate per material, onto as many plates as they need, and
the plate's readback in each part's ``fdm.print_readback`` (:mod:`benchhand_core.process.fdm.plates`)."""

from __future__ import annotations

from benchhand_contracts.models.process.check_result_schema import (
    CheckResult,
    CheckResultMilestone,
    CheckResultStatus,
)
from benchhand_contracts.models.project.shared_schema import ProjectRotation
from benchhand_core.process.fdm.plates import (
    Footprint,
    PlateItem,
    PlateLayout,
    layout,
    on_plate,
    plate_roles,
    short_of,
)

BED = [100.0, 80.0, 50.0]


def box(x: float, y: float, z: float = 10.0) -> tuple[tuple[float, float, float], tuple[float, float, float]]:
    """A box off the origin, so only its extent counts."""
    return (-7.0, 3.0, 2.0), (x - 7.0, y + 3.0, z + 2.0)


def part(pn: str, x: float, y: float, material: str = "petg", **turned: object) -> Footprint:
    orientation = ProjectRotation(**turned) if turned else "as-modelled"  # type: ignore[arg-type]
    return Footprint(pn, material, box(x, y), orientation)


def test_parts_go_in_part_number_order_along_x_from_the_margin_with_gaps_then_in_rows_then_onto_new_plates() -> (
    None
):
    parts = [
        part("P-4", 60, 30),
        part("P-1", 40, 20),
        part("P-3", 30, 30),
        part("P-2", 40, 30),
        part("P-5", 85, 40),
    ]

    found = layout("mk4", BED, parts)

    assert found.plates == (
        PlateLayout(
            "mk4-1",
            "petg",
            (
                PlateItem("P-1", (5.0, 5.0)),
                PlateItem("P-2", (50.0, 5.0)),  # 5 + 40 + 5
                PlateItem("P-3", (5.0, 40.0)),  # 30 mm past P-1's 40 doesn't fit 95; next row 5 + 30 + 5
            ),
        ),
        PlateLayout("mk4-2", "petg", (PlateItem("P-4", (5.0, 5.0)),)),  # past 95 beside P-3, past 75 below it
        PlateLayout("mk4-3", "petg", (PlateItem("P-5", (5.0, 5.0)),)),  # past 95 beside P-4, past 75 below it
    )
    assert found.unplaced == ()


def test_each_material_starts_a_plate_of_its_own_in_the_order_of_its_name_and_plates_number_on() -> None:
    found = layout(
        "mk4", BED, [part("P-1", 10, 10, "petg"), part("P-2", 10, 10, "asa"), part("P-3", 10, 10, "petg")]
    )

    assert [(each.name, each.material, [item.pn for item in each.items]) for each in found.plates] == [
        ("mk4-1", "asa", ["P-2"]),
        ("mk4-2", "petg", ["P-1", "P-3"]),
    ]


def test_a_part_lies_in_its_hinted_orientation_a_quarter_turn_swapping_its_sides() -> None:
    first = part("P-1", 50, 30)
    turned = part("P-2", 60, 30, axis=[0, 0, 1], deg=90)  # lies 30 by 60: fits at X 60 to 90
    upright = part("P-2", 60, 30)  # 60 wide doesn't fit beside P-1, nor 30 deep below it

    assert [item.at_mm for item in layout("mk4", BED, [first, turned]).plates[0].items] == [
        (5.0, 5.0),
        (60.0, 5.0),
    ]
    assert [item.at_mm for item in layout("mk4", BED, [first, upright]).plates[0].items] == [
        (5.0, 5.0),
        (5.0, 40.0),
    ]


def test_a_part_past_the_bed_less_its_margins_or_taller_than_the_machine_is_on_no_plate() -> None:
    parts = [
        part("P-1", 91, 10),  # 100 - 2 x 5 = 90
        part("P-2", 90, 70),  # exactly the free bed
        Footprint("P-3", "petg", box(10, 10, 51), "as-modelled"),
    ]

    found = layout("mk4", BED, parts)

    assert [[item.pn for item in each.items] for each in found.plates] == [["P-2"]]
    assert found.unplaced == ("P-1", "P-3")


def test_a_plate_holds_at_most_64_parts() -> None:
    parts = [part(f"P-{index:03}", 1, 1) for index in range(65)]

    found = layout("big", [1000.0, 1000.0, 100.0], parts)

    assert [len(each.items) for each in found.plates] == [64, 1]


def test_a_plate_s_roles_are_its_3mf_and_step_under_print_plates() -> None:
    assert plate_roles("h2d-1") == ("print/plates/h2d-1.3mf", "print/plates/h2d-1.step")


def result(status: CheckResultStatus, reason: str | None = None) -> CheckResult:
    return CheckResult(
        milestone=CheckResultMilestone.build,
        check="fdm.print_readback",
        subject="P-1",
        status=status,
        reason=reason,
        message="lib3mf and trimesh read the print files back as asked for",
        report={"files": {"3mf": "a" * 64}},
    )


PASS = {"status": "pass", "failures": []}
FILES = {"3mf": "b" * 64, "step": "c" * 64}


def test_a_part_is_placed_as_many_times_as_its_quantity_its_copies_one_after_another() -> None:
    """bhn-tbmso: the plate held one of each part while the BOM needed two of some."""
    twice = Footprint("P-1", "petg", box(40, 20), "as-modelled", quantity=2)

    found = layout("mk4", BED, [part("P-2", 30, 30), twice])

    assert found.plates == (
        PlateLayout(
            "mk4-1",
            "petg",
            (
                PlateItem("P-1", (5.0, 5.0)),
                PlateItem("P-1", (50.0, 5.0)),  # 5 + 40 + 5
                PlateItem("P-2", (5.0, 30.0)),  # past 95 beside the copies: the next row, 5 + 20 + 5
            ),
        ),
    )


def test_a_quantity_past_the_plates_a_request_holds_fills_them_and_places_no_more() -> None:
    """bhn-tbmso review: a kit quantity had no bound and was expanded before the request's plate cap. Placing stops
    at the last plate, so the work is bounded by the plates, whatever the quantity; the copies past them are on no
    plate and ``short_of`` fails the part on them."""
    many = Footprint("P-1", "petg", box(80, 60), "as-modelled", quantity=10**12)

    found = layout("mk4", BED, [many, part("P-2", 80, 60, material="pla")], max_plates=3)

    assert [plate.name for plate in found.plates] == ["mk4-1", "mk4-2", "mk4-3"]
    assert {item.pn for plate in found.plates for item in plate.items} == {
        "P-1"
    }  # P-2's plate would be a fourth
    assert found.unplaced == ()


def test_plates_that_hold_fewer_copies_than_the_bom_counts_fail_the_part_and_enough_change_nothing() -> None:
    passed = result(CheckResultStatus.pass_)

    short = short_of(passed, 1, 2)

    assert short.status is CheckResultStatus.fail
    assert "1 of the 2 copies of P-1" in (short.message or "")
    assert short_of(passed, 2, 2) is passed


def test_a_part_s_pass_stays_a_pass_only_when_its_plate_reads_back_as_a_pass() -> None:
    found = on_plate(result(CheckResultStatus.pass_), "mk4-1", PASS, FILES)

    assert (found.status, found.reason) == (CheckResultStatus.pass_, None)
    assert found.report == {"files": {"3mf": "a" * 64}, "plate": {"name": "mk4-1", "files": FILES}}


def test_a_plate_failure_on_the_part_s_item_or_the_whole_plate_fails_the_part_naming_the_field() -> None:
    own = {"field": "plate.bed", "pn": "P-1", "message": "P-1's item spans X 95 to 105 mm, off the bed"}
    other = {"field": "plate.bed", "pn": "P-2", "message": "P-2's item spans X 95 to 105 mm, off the bed"}
    whole = {"field": "plate.step", "message": "the plate's STEP holds 1 solids, its items 2"}

    named = on_plate(result(CheckResultStatus.pass_), "mk4-1", {"status": "fail", "failures": [own]}, FILES)
    spared = on_plate(
        result(CheckResultStatus.pass_), "mk4-1", {"status": "fail", "failures": [other]}, FILES
    )
    plate = on_plate(result(CheckResultStatus.pass_), "mk4-1", {"status": "fail", "failures": [whole]}, FILES)

    assert named.status is CheckResultStatus.fail
    assert "plate.bed: P-1's item spans X 95 to 105 mm, off the bed" in (named.message or "")
    assert spared.status is CheckResultStatus.unknown  # the plate's readback is a fail with no word on P-1
    assert plate.status is CheckResultStatus.fail


def test_no_plate_or_no_readback_of_it_leaves_no_pass() -> None:
    nowhere = on_plate(result(CheckResultStatus.pass_), None, None, {})
    unread = on_plate(result(CheckResultStatus.pass_), "mk4-1", None, FILES)
    no_oracle = on_plate(
        result(CheckResultStatus.pass_),
        "mk4-1",
        {"status": "unknown", "failures": [], "reason": "readback.oracle_missing"},
        FILES,
    )

    assert [(each.status, each.reason) for each in (nowhere, unread, no_oracle)] == [
        (CheckResultStatus.unknown, "readback.missing"),
        (CheckResultStatus.unknown, "readback.missing"),
        (CheckResultStatus.unknown, "readback.oracle_missing"),
    ]


def test_a_part_s_own_failure_stays_a_failure_whatever_its_plate_says() -> None:
    found = on_plate(result(CheckResultStatus.fail), "mk4-1", PASS, FILES)

    assert found.status is CheckResultStatus.fail


def test_a_part_s_own_unknown_keeps_its_reason_when_its_plate_passes() -> None:
    found = on_plate(result(CheckResultStatus.unknown, "readback.not_compared"), "mk4-1", PASS, FILES)

    assert (found.status, found.reason) == (CheckResultStatus.unknown, "readback.not_compared")


def test_a_plate_with_an_item_it_couldn_t_judge_leaves_every_part_on_it_with_no_pass_and_no_failure() -> None:
    unjudged = {
        "field": "plate.read",
        "pn": "P-2",
        "message": "P-2's item reaches 65546 mm, past lib3mf's reach",
    }
    row = {"status": "unknown", "failures": [unjudged], "reason": "readback.not_compared"}

    found = [on_plate(result(CheckResultStatus.pass_), "mk4-1", row, FILES) for _ in ("P-1", "P-2")]

    assert [(each.status, each.reason) for each in found] == [
        (CheckResultStatus.unknown, "readback.not_compared")
    ] * 2
    assert "P-2's item reaches 65546 mm" in (found[0].message or "")
