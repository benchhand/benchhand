# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""part.print_modifier_duplicate and part.tradeoff_duplicate (rules/print_settings.py; spec 005, FR-071 and FR-075):
the two keys of an FDM operation's lists that record/part's schema can't hold unique, since JSON Schema compares
whole items only. Each case edits the lamp arm's base plate, whose first operation prints it, and runs validate()."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import yaml
from benchhand_core.record.finding import Severity
from benchhand_core.record.validate import validate

PLATE = "design/parts/LMP-0001/part.yaml"
CODES = ("part.print_modifier_duplicate", "part.tradeoff_duplicate")
MODIFIER = {
    "id": "boss_solid",
    "target": {"feature": "boss"},
    "reason": "the boss carries the pivot",
    "walls": 5,
}
SETTINGS = {
    "infill": {"pattern": "gyroid", "percentage": {"value": 20, "units": "percent"}},
    "walls": 3,
    "top_layers": 4,
    "bottom_layers": 3,
    "basis": "recommended",
    "rationale": {"loads": ["arm_weight"], "text": "the plate carries the arm"},
}
LIP = {"feature": "rim", "region": "lip"}
TRADEOFF = {"surface": "top", "region": LIP, "reason": "the lip overhangs in the only pose"}
SUPPORTS = {
    "strategy": "reachable_noncritical",
    "contact_regions": [LIP, {"feature": "rim", "region": "edge"}],
    "removal": {"tools": ["flush cutters"], "access": "from below"},
}


def print_with(root: Path, **fields: Any) -> None:
    """The base plate's print operation with `fields` set."""
    file = root / PLATE
    document = yaml.safe_load(file.read_text(encoding="utf-8"))
    document["intent"]["route"][0].update(fields)
    file.write_text(yaml.safe_dump(document, sort_keys=False), encoding="utf-8")


def found(root: Path) -> list[tuple[str, Severity, str | None, str | None, str | None]]:
    return [
        (item.code, item.severity, item.path, item.pointer, item.subject)
        for item in validate(root)
        if item.code in CODES or item.code == "record.schema"
    ]


def test_modifiers_with_distinct_ids_and_tradeoffs_with_distinct_regions_pass(lamp_arm: Path) -> None:
    other = MODIFIER | {"id": "rim_dense", "target": {"feature": "rim"}}
    print_with(
        lamp_arm,
        print_settings=SETTINGS | {"modifiers": [MODIFIER, other]},
        supports=SUPPORTS
        | {"tradeoffs": [TRADEOFF, TRADEOFF | {"region": {"feature": "rim", "region": "edge"}}]},
    )
    assert found(lamp_arm) == []


def test_two_modifiers_with_one_id_are_refused_at_the_second(lamp_arm: Path) -> None:
    repeated = MODIFIER | {"target": {"feature": "rim"}, "reason": "another reason"}
    print_with(lamp_arm, print_settings=SETTINGS | {"modifiers": [MODIFIER, repeated, repeated]})
    assert found(lamp_arm) == [
        (
            "part.print_modifier_duplicate",
            Severity.error,
            PLATE,
            f"/intent/route/0/print_settings/modifiers/{index}",
            "LMP-0001",
        )
        for index in (1, 2)
    ]


def test_two_tradeoffs_with_one_surface_and_one_region_are_refused_at_the_second(lamp_arm: Path) -> None:
    again = {"region": {"region": "lip", "feature": "rim"}, "reason": "a second reason", "surface": "top"}
    print_with(lamp_arm, supports=SUPPORTS | {"tradeoffs": [TRADEOFF, again]})
    assert found(lamp_arm) == [
        ("part.tradeoff_duplicate", Severity.error, PLATE, "/intent/route/0/supports/tradeoffs/1", "LMP-0001")
    ]


def test_one_surface_with_two_regions_needs_two_tradeoffs_and_takes_them(lamp_arm: Path) -> None:
    """FR-075: a trade-off clears only the region it names, so the key is the surface and the region together."""
    whole_rim = TRADEOFF | {"region": {"feature": "rim"}}
    print_with(lamp_arm, supports=SUPPORTS | {"tradeoffs": [TRADEOFF, whole_rim]})
    assert found(lamp_arm) == []
