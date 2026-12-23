# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""record/rules/assembly_steps.py's summary of a step, a hold included (FR-025)."""

from __future__ import annotations

from typing import Any

import pytest
from benchhand_core.record.rules import assembly_steps as ops

from .assembly_steps_support import (
    BENCH,
    CURE,
    DATASHEET,
    ENVELOPE_FILE,
    OPEN_FACT,
    PLACE,
    SUPPLIER,
    TOOL_NAME,
    TOOL_PART,
    USER,
    bond,
    codes,
    cure_steps,
    order,
    sourced,
    with_tools,
)

# --------------------------------------------------------------------------- summary of a hold (FR-025)

SUMMARY_DATASHEET = {
    "kind": "datasheet",
    "reference": "Loctite EA 9466 TDS, cure schedule",
    "url": "https://example.com/ea9466.pdf",
    "accessed": "2026-11-24",
}


def summary_of(*steps: dict[str, Any]) -> list[dict[str, Any]]:
    return ops.summary(ops.normalize({"operations": list(steps)}))


def test_a_hold_summary_row_holds_duration_fixture_orientation_and_cure() -> None:
    """Bhn-mol-592.3: a hold's row carries its duration, fixture and orientation, and its cure time and temperature,
    as the record states them. The orientation is the unit vector `normalize` reads."""
    row = summary_of({**CURE, "orientation": [0, 0, 2]})[0]
    assert row == {
        "id": "cure-hanger",
        "kind": "hold",
        "part": "TST-0102",
        "fixture": "bench cure jig",
        "orientation": [0.0, 0.0, 1.0],
        "duration": {
            "status": "known",
            "value": {"value": 24, "units": "h"},
            "basis": "supplier_typical",
            "sources": [SUMMARY_DATASHEET],
        },
        "cure": {
            "time": {
                "status": "known",
                "value": {"value": 24, "units": "h"},
                "basis": "supplier_typical",
                "sources": [SUMMARY_DATASHEET],
            },
            "temperature": {
                "status": "known",
                "value": {"value": 23, "units": "deg_C"},
                "basis": "supplier_typical",
                "sources": [SUMMARY_DATASHEET],
            },
        },
        "sub_build": "hanger",
    }


def test_a_hold_summary_row_without_cure_has_no_cure_key() -> None:
    """Bhn-mol-592.3: a hold with no cure block has no `cure` key, and an open duration shows as the record states
    it, not as a number."""
    open_duration = {"status": "unknown", "reason": "not looked up"}
    plain = {key: value for key, value in CURE.items() if key not in ("cure", "duration")}
    row = summary_of({**plain, "duration": open_duration})[0]
    assert row == {
        "id": "cure-hanger",
        "kind": "hold",
        "part": "TST-0102",
        "fixture": "bench cure jig",
        "orientation": [0.0, 0.0, 1.0],
        "duration": {"status": "unknown", "reason": "not looked up"},
        "sub_build": "hanger",
    }


def test_a_hold_summary_row_keys_follow_334() -> None:
    """Bhn-mol-592.3, R13: the hold keys are those of prototype #334's `summary` at merge 95999a32, in its order:
    `fixture` among the text fields, then `orientation`, `duration` and `cure`, then the lists."""
    row = summary_of({**CURE, "predecessors": ["bond-mag-a"]})[0]
    assert list(row) == [
        "id", "kind", "part", "fixture", "orientation", "duration", "cure", "predecessors", "sub_build"
    ]  # fmt: skip


def test_the_summary_rows_of_other_kinds_have_no_hold_keys() -> None:
    """Bhn-mol-592.3: a bench, a join and a place keep the rows they had: no `fixture`, `orientation`, `duration`
    or `cure` key."""
    rows = summary_of(dict(BENCH), bond("mag-a"), dict(PLACE))
    assert rows == [
        {"id": "bench-hanger", "kind": "bench", "part": "TST-0102", "sub_build": "hanger"},
        {
            "id": "bond-mag-a",
            "kind": "join",
            "part": "@mag-a",
            "into": "TST-0102",
            "acceptance": "flush",
            "direction": [0.0, 0.0, -1.0],
            "features": ["magnet_face", "pocket_rim"],
            "consumables": ["epoxy"],
            "sub_build": "hanger",
        },
        {
            "id": "install-hanger",
            "kind": "place",
            "part": "hanger",
            "into": "TST-0101",
            "acceptance": "engaged",
            "direction": [0.0, 0.0, -1.0],
            "features": ["hinge_pin"],
            "retained_by": {"status": "unknown", "reason": "the retaining joint isn't designed yet"},
        },
    ]


def test_a_summary_row_carries_its_sub_build_only_when_it_has_one() -> None:
    """Bhn-mol-592.11: a step of a sub-build shows its `sub_build` key, and a main-build step has none, so a guide
    consumer can tell the two apart."""
    rows = summary_of(dict(BENCH), dict(PLACE))
    assert [row.get("sub_build") for row in rows] == ["hanger", None]
    assert "sub_build" not in rows[1]


def test_a_summary_row_lists_the_retaining_step_ids_of_a_place() -> None:
    """Bhn-mol-592.11: a place's `retained_by` ids show as a list, in the record's order."""
    row = summary_of({**PLACE, "retained_by": ["screw-b", "screw-a"]})[0]
    assert row["retained_by"] == ["screw-b", "screw-a"]


def test_a_summary_row_shows_an_open_retention_fact_with_its_reason() -> None:
    """Bhn-mol-592.11: an open `retained_by` shows as the record's fact, status and reason, never as a missing key."""
    row = summary_of(dict(PLACE))[0]
    assert row["retained_by"] == {"status": "unknown", "reason": "the retaining joint isn't designed yet"}
    not_applicable = {"status": "not_applicable", "reason": "the part is captive"}
    assert summary_of({**PLACE, "retained_by": not_applicable})[0]["retained_by"] == not_applicable


def test_a_summary_row_carries_the_written_instructions() -> None:
    """Bhn-mol-592.11: a step's `instructions` show as the record's list of texts, and a step with none has no key."""
    texts = ["Wipe the pocket with isopropyl alcohol.", "Press the magnet in by hand."]
    rows = summary_of({**BENCH, "instructions": texts}, dict(PLACE))
    assert rows[0]["instructions"] == texts
    assert "instructions" not in rows[1]


def test_a_summary_tool_row_names_the_project_part_that_is_its_envelope() -> None:
    """Bhn-mol-592.11: a tool whose envelope is a project part shows `envelope_part` beside `envelope: null`; a tool
    without one has no such key."""
    step = with_tools(bond("mag-a"), {"envelope_part": TOOL_PART}, {"envelope": ENVELOPE_FILE})
    step["tool_access"][1]["tool"] = "clamp"
    first, second = summary_of(step)[0]["tools"]
    assert first == {
        "name": TOOL_NAME,
        "declared": True,
        "reach_known": False,
        "envelope": None,
        "envelope_part": TOOL_PART,
    }
    assert second == {"name": "clamp", "declared": True, "reach_known": False, "envelope": None}


@pytest.mark.parametrize(
    ("cure", "unsourced"),
    [
        pytest.param({"time": sourced(24, "h", SUPPLIER)}, ["time"], id="supplier time"),
        pytest.param(
            {"time": sourced(24, "h"), "temperature": OPEN_FACT}, ["temperature"], id="open temperature"
        ),
        pytest.param(
            {"time": sourced(24, "h"), "temperature": sourced(23, "deg_C", SUPPLIER)},
            ["temperature"],
            id="supplier temperature",
        ),
        pytest.param(
            {"time": sourced(24, "h"), "temperature": sourced(23, "deg_C", USER)},
            ["temperature"],
            id="user temperature",
        ),
        pytest.param(
            {"time": sourced(24, "h", USER), "temperature": sourced(23, "deg_C", SUPPLIER)},
            ["time", "temperature"],
            id="both",
        ),
        pytest.param({"time": sourced(24, "h"), "temperature": sourced(23, "deg_C")}, [], id="datasheet"),
        pytest.param({"time": sourced(24, "h")}, [], id="datasheet time alone"),
        pytest.param(
            {"time": sourced(24, "h", [*SUPPLIER, DATASHEET])}, [], id="datasheet among other sources"
        ),
    ],
)
def test_a_cure_figure_without_a_datasheet_source_is_unsourced(
    cure: dict[str, Any], unsourced: list[str]
) -> None:
    """#334 95999a32 SubBuildTests.test_a_cure_figure_without_a_datasheet_source_fails (its supplier time and open
    temperature) and US4 scenario 4 (FR-025): a cure time or temperature counts only as a known fact with a datasheet
    source, else one `assembly.cure_unsourced` per figure, on the hold, and the hold's order outcome fails."""
    report = order(cure_steps({**CURE, "cure": cure}))
    assert codes(report) == [ops.CURE_UNSOURCED] * len(unsourced)
    assert codes(report, "cure-hanger") == codes(report)
    assert len({item["id"] for item in report.findings}) == len(unsourced)
    assert report.outcome("assembly.order@op:cure-hanger")["outcome"] == ("fail" if unsourced else "pass")
    assert [item["severity"] for item in report.findings] == ["major"] * len(unsourced)
