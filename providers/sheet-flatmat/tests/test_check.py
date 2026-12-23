# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The ``check`` block of ``cad-app/unfold``: flatmat's findings, the bend plan and the rules that didn't run.

Each expected value is flatmat 0.2.1's own answer for a part of ``parts.py``, whose flanges and forces are worked out
by hand beside it.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest
from conftest import calls
from parts import Part, folded, write_step

STEEL = {
    "name": "steel",
    "rmMpa": 400.0,
    "airRadiusPct": 0.16,
    "minROverT": 0.5,
    "minROverTAlongGrain": 1.0,
    "hemAllowed": True,
    "hemMaxT": 1.9,
}
TOOLING = {"punch": "straight_88", "die": "V12"}
SHORT_FLANGE = Part(t=2.0, width=20.0, flats=(31.0, 2.0), bends=((90.0, 2.0),))
"""The outer flange is 2 + 4 = 6 mm, under the 8.4 mm that V12 asks for (0.7 V)."""
U_CHANNEL = Part(t=2.0, width=40.0, flats=(20.0, 40.0, 20.0), bends=((90.0, 2.0), (90.0, 2.0)))
SPIRAL = Part(t=1.5, width=40.0, flats=(15.0,) * 4, bends=((90.0, 1.5),) * 3)
"""Three right-angle bends the same way round: each one's flange hits the punch in every order."""
HEM = Part(t=1.0, width=20.0, flats=(30.0, 15.0), bends=((180.0, 1.0),))
PLAIN = Part(t=2.0, width=20.0, flats=(31.0, 31.0), bends=((90.0, 2.0),))
CASES: dict[str, tuple[Part, dict[str, Any]]] = {
    "short": (
        SHORT_FLANGE,
        {"material": STEEL, "tooling": TOOLING, "maxForceKn": 100.0, "disabledRules": ["DFM_U_CHANNEL"]},
    ),
    "short-relaxed": (
        SHORT_FLANGE,
        {
            "material": STEEL,
            "tooling": TOOLING,
            "maxForceKn": 100.0,
            "disabledRules": ["DFM_U_CHANNEL"],
            "ruleOverrides": {"minFlangeV": 0.1, "minFlangeT": 0.5},
        },
    ),
    "tonnage": (
        U_CHANNEL,
        {"material": STEEL, "tooling": TOOLING, "maxForceKn": 5.0, "sequence": True},
    ),
    "spiral": (SPIRAL, {"material": STEEL, "tooling": TOOLING, "sequence": True}),
    "spiral-without-tooling": (SPIRAL, {"material": STEEL, "sequence": True}),
    "hem": (HEM, {"material": STEEL, "tooling": TOOLING, "sequence": True}),
    "bare": (PLAIN, {"material": STEEL}),
}


@pytest.fixture(scope="module")
def results(module_kit, tmp_path_factory: pytest.TempPathFactory) -> dict[str, dict[str, Any]]:
    """The output of each case, from one provider process; ``no-check`` is the L bracket with no check block."""
    folder = tmp_path_factory.mktemp("steps")
    inputs = [
        {"step": str(write_step(folded(part), folder / f"{name}.step")), "check": check}
        for name, (part, check) in CASES.items()
    ]
    inputs.append({"step": str(write_step(folded(PLAIN), folder / "no-check.step"))})
    replies = calls(module_kit, inputs)
    assert all("error" not in reply for reply in replies), replies
    return {name: reply["result"] for name, reply in zip([*CASES, "no-check"], replies, strict=True)}


def test_findings_come_with_flatmats_code_and_the_bend_and_place_they_are_about(results) -> None:
    check = results["short"]["output"]["check"]
    assert check["findings"] == [
        {
            "code": "DFM_FLANGE_TOO_SHORT",
            "severity": "warning",
            "message": "bend 1: flange 6.00 mm < 8.40 mm (V=12)",
            "bend": 1,
            "at": [33.2619, 1.0],
        }
    ]
    assert check["bends"] == [
        {
            "id": 1,
            "dieV": 12.0,
            "airRadius": 1.92,
            "forceKn": 3.786667,
            "minFlange": 8.4,
            "flanges": [35.0, 6.0],
        }
    ]


def test_a_check_leaves_the_unfolds_own_coverage_alone(results) -> None:
    assert results["short"]["coverage"] == {"status": "pass"}
    assert results["tonnage"]["coverage"] == {"status": "pass"}


def test_a_rule_figure_override_is_applied(results) -> None:
    assert results["short-relaxed"]["output"]["check"]["findings"] == []


def test_the_tonnage_rule_reports_each_bend_over_the_presses_force(results) -> None:
    findings = results["tonnage"]["output"]["check"]["findings"]
    assert [(f["code"], f["bend"], f["at"], f["message"]) for f in findings] == [
        ("DFM_TONNAGE", 1, [22.2619, 0.0], "bend 1: 8 kN > machine 5 kN"),
        ("DFM_TONNAGE", 2, [66.7858, 0.0], "bend 2: 8 kN > machine 5 kN"),
    ]


def test_a_feasible_bend_plan_has_its_order_steps_and_node_count(results) -> None:
    assert results["tonnage"]["output"]["check"]["sequence"] == {
        "feasible": True,
        "order": [2, 1],
        "steps": [
            {"bend": 2, "flip": False, "turned": False},
            {"bend": 1, "flip": False, "turned": False},
        ],
        "collisions": [],
        "unchecked": [],
        "nodes": 2,
    }


def test_a_blocked_bend_plan_names_each_collisions_bend_tool_and_angle(results) -> None:
    sequence = results["spiral"]["output"]["check"]["sequence"]
    assert sequence == {
        "feasible": False,
        "order": [],
        "steps": [],
        "collisions": [
            {"bend": 1, "tool": "punch", "angleDeg": 90.0, "at": [44.286, 20.0], "done": [2, 3]},
            {"bend": 2, "tool": "punch", "angleDeg": 90.0, "at": [7.5, 20.0], "done": [1, 3]},
            {"bend": 3, "tool": "punch", "angleDeg": 90.0, "at": [7.5, 20.0], "done": [1, 2]},
        ],
        "unchecked": [],
        "nodes": 3,
    }
    assert [f["code"] for f in results["spiral"]["output"]["check"]["findings"]].count(
        "DFM_TOOL_COLLISION"
    ) == 3


def test_a_bend_order_is_not_searched_against_tools_the_request_didnt_name(results) -> None:
    """Without the press brake's tooling, flatmat would fold the part against generic tools of its own: a plan or a
    collision found that way is no evidence about the machine, so the collision rule is listed as not run."""
    check = results["spiral-without-tooling"]["output"]["check"]
    assert "sequence" not in check
    assert "DFM_TOOL_COLLISION" not in [f["code"] for f in check["findings"]]
    assert check["notRun"] == [
        {"code": "DFM_TONNAGE", "needs": "check.maxForceKn"},
        {"code": "DFM_TOOL_ANGLE", "needs": "check.tooling"},
        {"code": "DFM_TOOL_LENGTH", "needs": "check.tooling"},
        {"code": "DFM_TOOL_COLLISION", "needs": "check.tooling"},
    ]


def test_a_hem_is_listed_as_unchecked_not_as_a_bend_that_was_planned(results) -> None:
    sequence = results["hem"]["output"]["check"]["sequence"]
    assert (sequence["feasible"], sequence["order"], sequence["unchecked"], sequence["nodes"]) == (
        True,
        [],
        [1],
        0,
    )


def test_a_rule_that_lacks_its_input_is_listed_as_not_run(results) -> None:
    check = results["bare"]["output"]["check"]
    assert check["findings"] == []
    assert "sequence" not in check
    assert check["notRun"] == [
        {"code": "DFM_TONNAGE", "needs": "check.maxForceKn"},
        {"code": "DFM_TOOL_ANGLE", "needs": "check.tooling"},
        {"code": "DFM_TOOL_LENGTH", "needs": "check.tooling"},
        {"code": "DFM_TOOL_COLLISION", "needs": "check.sequence"},
    ]


def test_a_rule_the_request_switched_off_is_listed_as_not_run(results) -> None:
    assert results["short"]["output"]["check"]["notRun"] == [
        {"code": "DFM_TOOL_COLLISION", "needs": "check.sequence"},
        {"code": "DFM_U_CHANNEL", "needs": "check.disabledRules not naming it"},
    ]


def test_a_request_without_a_check_gets_no_check_in_its_output(results) -> None:
    assert "check" not in results["no-check"]["output"]


@pytest.mark.parametrize(
    ("check", "refusal"),
    [
        (
            {"material": STEEL, "tooling": {"punch": "no-such-punch", "die": "V12"}},
            "the check's tooling is unknown: unknown punch 'no-such-punch'; "
            "built in: straight_88, gooseneck_88, acute_30, bendfm",
        ),
        (
            {"material": STEEL, "ruleOverrides": {"minFlangeX": 1.0}},
            "the check's ruleOverrides names 'minFlangeX', which is no rule figure of flatmat",
        ),
        (
            {"material": STEEL, "disabledRules": ["DFM_NOT_A_RULE"]},
            "the check's disabledRules names DFM_NOT_A_RULE, which flatmat doesn't have",
        ),
    ],
    ids=["tooling", "rule-figure", "rule-code"],
)
def test_a_check_that_names_what_flatmat_lacks_is_refused_before_the_part_is_read(
    module_kit, tmp_path: Path, check: dict[str, Any], refusal: str
) -> None:
    step = write_step(folded(PLAIN), tmp_path / "l.step")
    [reply] = calls(module_kit, [{"step": str(step), "check": check}])
    assert reply["error"]["data"]["code"] == "invalid-params"
    assert reply["error"]["message"] == refusal
