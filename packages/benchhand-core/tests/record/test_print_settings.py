# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""Print-setting and cosmetic-face rules in validate(), and `print_settings(part)` (spec 005, FR-073, FR-075 and
FR-076; SC-016). The fixture is the lamp arm's base plate, LMP-0001, whose first operation prints it: it gets
print settings with one modifier region, one cosmetic face, an approved pose, and supports that stay off the face."""

from __future__ import annotations

import copy
from pathlib import Path
from typing import Any

import yaml
from benchhand_core.record.finding import Finding, Severity
from benchhand_core.record.print_settings import OperationPrintSettings, print_settings
from benchhand_core.record.store import read_record
from benchhand_core.record.validate import validate

PLATE = "design/parts/LMP-0001/part.yaml"
CODES = (
    "part.print_setting_out_of_range",
    "part.support_on_cosmetic_face",
    "part.tradeoff_dangling",
    "part.tradeoff_duplicate",
    "part.print_modifier_duplicate",
    "record.unit_dimension_mismatch",
    "record.unit_overflow",
    "record.schema",
)
RIM = {"feature": "rim"}
LIP = {"feature": "rim", "region": "lip"}
EDGE = {"feature": "rim", "region": "edge"}
UNDERSIDE = {"feature": "base", "region": "underside"}
COSMETIC = {
    "id": "top",
    "feature": "rim",
    "role": "cosmetic",
    "marked_by": "user",
    "dimension_state": "as_manufactured",
}
SEAT = {"id": "pivot_seat", "feature": "seat", "role": "seat", "dimension_state": "as_manufactured"}
SETTINGS = {
    "infill": {"pattern": "gyroid", "percentage": {"value": 20, "units": "percent"}},
    "walls": 3,
    "top_layers": 4,
    "bottom_layers": 3,
    "basis": "recommended",
    "rationale": {"loads": ["arm_weight"], "text": "the plate carries the arm"},
    "modifiers": [
        {
            "id": "boss_solid",
            "target": {"feature": "boss"},
            "reason": "the boss carries the pivot",
            "walls": 5,
            "infill": {"pattern": "cubic", "percentage": {"value": 60, "units": "percent"}},
        }
    ],
}
APPROVED = {
    "status": "approved",
    "decision": "DR-001",
    "rotation": {"quaternion": [1, 0, 0, 0]},
}
REMOVAL = {"tools": ["flush cutters"], "access": "from below"}
SUPPORTS = {"strategy": "reachable_noncritical", "contact_regions": [UNDERSIDE], "removal": REMOVAL}


def tradeoff(region: dict[str, str], surface: str = "top") -> dict[str, Any]:
    return {"surface": surface, "region": region, "reason": "the lip overhangs in the only pose"}


def edit(root: Path, *, surfaces: list[dict[str, Any]] | None = None, **operation: Any) -> None:
    """The plate's print operation with `operation` set, and the critical surfaces `surfaces` when given."""
    file = root / PLATE
    document = yaml.safe_load(file.read_text(encoding="utf-8"))
    if surfaces is not None:
        document["intent"]["critical_surfaces"] = copy.deepcopy(surfaces)
    document["intent"]["route"][0].update(copy.deepcopy(operation))
    file.write_text(yaml.safe_dump(document, sort_keys=False), encoding="utf-8")


def found(root: Path) -> list[Finding]:
    return [item for item in validate(root) if item.code in CODES]


def summary(root: Path) -> list[tuple[str, str | None]]:
    return [(item.code, item.pointer) for item in found(root)]


def fixture(root: Path, **operation: Any) -> None:
    """SC-016's part: settings, one modifier, one cosmetic face, an approved pose, supports off the face."""
    edit(
        root,
        surfaces=[COSMETIC, SEAT],
        print_settings=SETTINGS,
        orientation=APPROVED,
        supports=SUPPORTS,
        **operation,
    )


def plate(root: Path) -> Any:
    return read_record(root).parts["LMP-0001"]


def test_sc016_a_part_with_settings_a_modifier_a_cosmetic_face_and_an_approved_pose_has_no_finding(
    lamp_arm: Path,
) -> None:
    fixture(lamp_arm)
    assert found(lamp_arm) == []


def test_a_support_contact_moved_onto_the_cosmetic_face_gives_one_finding_naming_operation_surface_and_target(
    lamp_arm: Path,
) -> None:
    fixture(lamp_arm)
    edit(lamp_arm, supports=SUPPORTS | {"contact_regions": [LIP]})
    [finding] = found(lamp_arm)
    assert (finding.code, finding.severity, finding.path, finding.pointer, finding.subject) == (
        "part.support_on_cosmetic_face",
        Severity.error,
        PLATE,
        "/intent/route/0/supports/contact_regions/0",
        "LMP-0001",
    )
    for named in ("LMP-0001", "operation print", "surface top", "feature rim, region lip"):
        assert named in finding.message


def test_a_trade_off_that_names_that_surface_and_region_clears_the_finding(lamp_arm: Path) -> None:
    fixture(lamp_arm)
    edit(lamp_arm, supports=SUPPORTS | {"contact_regions": [LIP], "tradeoffs": [tradeoff(LIP)]})
    assert found(lamp_arm) == []


def test_two_contact_regions_on_one_face_with_a_trade_off_for_one_give_one_finding_naming_the_other(
    lamp_arm: Path,
) -> None:
    fixture(lamp_arm)
    both = SUPPORTS | {"contact_regions": [LIP, EDGE]}
    edit(lamp_arm, supports=both | {"tradeoffs": [tradeoff(LIP)]})
    [finding] = found(lamp_arm)
    assert (finding.code, finding.pointer) == (
        "part.support_on_cosmetic_face",
        "/intent/route/0/supports/contact_regions/1",
    )
    assert "feature rim, region edge" in finding.message
    assert "region lip" not in finding.message
    edit(lamp_arm, supports=both | {"tradeoffs": [tradeoff(LIP), tradeoff(EDGE)]})
    assert found(lamp_arm) == []


def test_a_whole_feature_trade_off_does_not_clear_a_region_of_it(lamp_arm: Path) -> None:
    """A trade-off clears only the region it names (FR-075)."""
    fixture(lamp_arm)
    edit(lamp_arm, supports=SUPPORTS | {"contact_regions": [LIP], "tradeoffs": [tradeoff(RIM)]})
    assert summary(lamp_arm) == [
        ("part.support_on_cosmetic_face", "/intent/route/0/supports/contact_regions/0"),
        ("part.tradeoff_dangling", "/intent/route/0/supports/tradeoffs/0"),
    ]


def test_a_contact_region_that_names_the_whole_feature_lies_on_a_face_of_that_feature(lamp_arm: Path) -> None:
    """The same feature is enough where one side names no region."""
    fixture(lamp_arm)
    edit(
        lamp_arm,
        surfaces=[COSMETIC | {"region": "lip"}, SEAT],
        supports=SUPPORTS | {"contact_regions": [RIM]},
    )
    assert summary(lamp_arm) == [
        ("part.support_on_cosmetic_face", "/intent/route/0/supports/contact_regions/0")
    ]


def test_a_contact_region_of_another_region_of_the_feature_does_not_lie_on_the_face(lamp_arm: Path) -> None:
    fixture(lamp_arm)
    edit(
        lamp_arm,
        surfaces=[COSMETIC | {"region": "lip"}, SEAT],
        supports=SUPPORTS | {"contact_regions": [EDGE]},
    )
    assert found(lamp_arm) == []


def test_the_same_contact_on_a_proposed_orientation_gives_no_finding(lamp_arm: Path) -> None:
    fixture(lamp_arm)
    proposed = APPROVED | {"status": "proposed"}
    proposed.pop("decision")
    edit(
        lamp_arm,
        orientation=proposed,
        supports=SUPPORTS | {"contact_regions": [LIP], "tradeoffs": [tradeoff(LIP, "pivot_seat")]},
    )
    assert found(lamp_arm) == []


def test_a_trade_off_naming_a_seat_surface_gives_one_dangling_finding(lamp_arm: Path) -> None:
    fixture(lamp_arm)
    edit(lamp_arm, supports=SUPPORTS | {"tradeoffs": [tradeoff(UNDERSIDE, "pivot_seat")]})
    [finding] = found(lamp_arm)
    assert (finding.code, finding.severity, finding.pointer) == (
        "part.tradeoff_dangling",
        Severity.error,
        "/intent/route/0/supports/tradeoffs/0",
    )
    assert "surface pivot_seat" in finding.message
    assert "no cosmetic critical surface" in finding.message


def test_a_trade_off_naming_no_surface_of_the_part_gives_one_dangling_finding(lamp_arm: Path) -> None:
    fixture(lamp_arm)
    edit(lamp_arm, supports=SUPPORTS | {"tradeoffs": [tradeoff(LIP, "missing")]})
    assert summary(lamp_arm) == [("part.tradeoff_dangling", "/intent/route/0/supports/tradeoffs/0")]


def test_a_trade_off_for_a_region_that_is_no_contact_region_of_the_operation_gives_one_dangling_finding(
    lamp_arm: Path,
) -> None:
    fixture(lamp_arm)
    edit(
        lamp_arm, supports=SUPPORTS | {"contact_regions": [LIP], "tradeoffs": [tradeoff(LIP), tradeoff(EDGE)]}
    )
    [finding] = found(lamp_arm)
    assert (finding.code, finding.pointer) == (
        "part.tradeoff_dangling",
        "/intent/route/0/supports/tradeoffs/1",
    )
    assert "feature rim, region edge" in finding.message


def test_a_dangling_trade_off_of_a_proposed_orientation_gives_no_finding(lamp_arm: Path) -> None:
    fixture(lamp_arm)
    proposed = {"status": "proposed", "rotation": {"quaternion": [1, 0, 0, 0]}}
    edit(lamp_arm, orientation=proposed, supports=SUPPORTS | {"tradeoffs": [tradeoff(LIP, "missing")]})
    assert found(lamp_arm) == []


def test_an_infill_of_120_percent_gives_exactly_one_finding(lamp_arm: Path) -> None:
    fixture(lamp_arm)
    settings = copy.deepcopy(SETTINGS)
    settings["infill"]["percentage"] = {"value": 120, "units": "percent"}
    edit(lamp_arm, print_settings=settings)
    [finding] = found(lamp_arm)
    assert (finding.code, finding.severity, finding.path, finding.pointer, finding.subject) == (
        "part.print_setting_out_of_range",
        Severity.error,
        PLATE,
        "/intent/route/0/print_settings/infill/percentage",
        "LMP-0001",
    )
    for named in (
        "LMP-0001",
        "operation print",
        "/intent/route/0/print_settings/infill/percentage",
        "120 percent",
    ):
        assert named in finding.message


def test_a_modifiers_infill_of_120_percent_gives_one_finding_at_the_modifier(lamp_arm: Path) -> None:
    settings = copy.deepcopy(SETTINGS)
    settings["modifiers"][0]["infill"]["percentage"] = {"value": 120, "units": "percent"}
    fixture(lamp_arm)
    edit(lamp_arm, print_settings=settings)
    assert summary(lamp_arm) == [
        ("part.print_setting_out_of_range", "/intent/route/0/print_settings/modifiers/0/infill/percentage")
    ]


def test_an_infill_below_zero_gives_one_finding(lamp_arm: Path) -> None:
    settings = copy.deepcopy(SETTINGS)
    settings["infill"]["percentage"] = {"value": -1, "units": "percent"}
    fixture(lamp_arm)
    edit(lamp_arm, print_settings=settings)
    assert [code for code, _ in summary(lamp_arm)] == ["part.print_setting_out_of_range"]


def test_an_infill_of_half_as_a_dimensionless_ratio_gives_none_and_one_of_two_gives_one(
    lamp_arm: Path,
) -> None:
    for value, expected in ((0.5, []), (1.0, []), (0.0, []), (2, ["part.print_setting_out_of_range"])):
        settings = copy.deepcopy(SETTINGS)
        settings["infill"]["percentage"] = {"value": value, "units": "dimensionless"}
        fixture(lamp_arm)
        edit(lamp_arm, print_settings=settings)
        assert [code for code, _ in summary(lamp_arm)] == expected


def test_an_infill_of_exactly_100_percent_is_in_range(lamp_arm: Path) -> None:
    settings = copy.deepcopy(SETTINGS)
    settings["infill"]["percentage"] = {"value": 100, "units": "percent"}
    fixture(lamp_arm)
    edit(lamp_arm, print_settings=settings)
    assert found(lamp_arm) == []


def test_an_infill_in_a_unit_of_another_dimension_gives_the_dimension_finding_and_no_range_finding(
    lamp_arm: Path,
) -> None:
    settings = copy.deepcopy(SETTINGS)
    settings["infill"]["percentage"] = {"value": 120, "units": "mm"}
    fixture(lamp_arm)
    edit(lamp_arm, print_settings=settings)
    [finding] = found(lamp_arm)
    assert (finding.code, finding.pointer) == (
        "record.unit_dimension_mismatch",
        "/intent/route/0/print_settings/infill/percentage",
    )
    # the schema's x-dimension check reports it (FR-053), so the part never reaches the range rule
    for named in ("mm", "length", "ratio"):
        assert named in finding.message


def test_print_settings_returns_one_entry_for_the_one_fdm_operation_with_its_modifier(lamp_arm: Path) -> None:
    fixture(lamp_arm)
    [entry] = print_settings(plate(lamp_arm))
    assert isinstance(entry, OperationPrintSettings)
    assert entry.operation == "print"
    assert entry.basis == "recommended"
    assert entry.settings is not None
    assert (entry.settings.walls, entry.settings.top_layers, entry.settings.bottom_layers) == (3, 4, 3)
    assert (entry.settings.infill.pattern.value, entry.settings.infill.percentage.root.value) == (
        "gyroid",
        20,
    )  # type: ignore[union-attr]
    assert [modifier.id for modifier in entry.modifiers] == ["boss_solid"]  # type: ignore[attr-defined]


def test_print_settings_gives_an_fdm_operation_that_states_none_an_entry_with_no_settings(
    lamp_arm: Path,
) -> None:
    [entry] = print_settings(plate(lamp_arm))
    assert (entry.operation, entry.settings, entry.modifiers, entry.basis) == ("print", None, (), None)


def test_print_settings_of_a_part_with_no_fdm_operation_is_empty(lamp_arm: Path) -> None:
    parts = read_record(lamp_arm).parts
    others = [
        part
        for part in parts.values()
        if not any(operation.kind.root == "fdm" for operation in part.intent.route.root)  # type: ignore[union-attr]
    ]
    assert others
    assert [print_settings(part) for part in others] == [[] for _ in others]


def test_a_part_with_none_of_the_fields_gives_no_finding(lamp_arm: Path) -> None:
    operation = plate(lamp_arm).intent.route.root[0]
    assert (operation.print_settings, operation.supports.status) == (None, "unknown")  # type: ignore[union-attr]
    assert found(lamp_arm) == []
