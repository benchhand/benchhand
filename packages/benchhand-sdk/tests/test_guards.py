# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The opt-in guard of ``safe_cut`` and ``safe_fuse`` (spec 016, FR-045, SC-007; beads bhn-0ml, bhn-96l).

The controls follow the prototype's study B1 (cuts) and B2 (fuses): each family holds correct edits and wrong ones
that the generic contract accepts, such as a cut whose tool misses the body or a fuse that keeps its tool as a second
solid. A wrong control fails its guard with a finding that names the broken condition, a correct one passes it, and
every one passes unguarded.

They need OCP, so they run in a kernel environment: ``task kernel-test -- cadquery|build123d
packages/benchhand-sdk/tests/test_guards.py``. The workspace environment, which holds no kernel, skips this module.

Boxes: BODY is 10 mm cubed (1000 mm³) at the origin.
"""

# OCP, CadQuery and build123d come from the kernel environment the code runs in; the workspace one holds none.
# pyright: reportMissingImports=false

from __future__ import annotations

import os
from collections.abc import Callable
from typing import Any

import pytest

SUITE = os.environ.get("BENCHHAND_KERNEL_SUITE", "")
if SUITE not in ("cadquery", "build123d"):
    pytest.skip("needs a kernel: run it with task kernel-test -- cadquery|build123d", allow_module_level=True)

from benchhand_sdk import _occ  # noqa: E402
from benchhand_sdk.guards import Guard  # noqa: E402
from benchhand_sdk.safe import SafeEditError, safe_cut, safe_fuse  # noqa: E402
from OCP.BRepPrimAPI import BRepPrimAPI_MakeBox  # noqa: E402
from OCP.gp import gp_Pnt  # noqa: E402

TOLERANCE = 0.01


def box(*corners: float) -> Any:
    x0, y0, z0, x1, y1, z1 = corners
    return BRepPrimAPI_MakeBox(gp_Pnt(x0, y0, z0), gp_Pnt(x1, y1, z1)).Shape()


BODY = box(0, 0, 0, 10, 10, 10)


def volume(value: Any) -> float:
    shape = _occ.topods_shape(value)
    assert shape is not None
    return _occ.occupied(shape)[1]


def finding(call: Callable[[], Any]) -> str:
    with pytest.raises(SafeEditError) as raised:
        call()
    return str(raised.value)


# Study B1: cuts. The intended edit is a 4 x 4 mm channel through the body: 160 mm³ ---------------------

CHANNEL = box(3, 3, 0, 7, 7, 10)
CHANNELLED = _occ.run_boolean("cut", BODY, [CHANNEL])

# (body, tool, expected net removal, volume left); a None "broken" is a correct cut
CUTS = {
    "through_channel": (BODY, CHANNEL, 160.0, None, 840.0),
    "blind_pocket": (BODY, box(3, 3, 5, 7, 7, 10), 80.0, None, 920.0),
    "tool_misses_body": (BODY, box(20, 3, 0, 24, 7, 10), 160.0, "require_change", 1000.0),
    "tool_touches_a_face": (BODY, box(10, 3, 0, 14, 7, 10), 160.0, "require_change", 1000.0),
    "tool_already_cut": (CHANNELLED, CHANNEL, 160.0, "require_change", 840.0),
    "tool_half_outside": (BODY, box(8, 3, 0, 12, 7, 10), 160.0, "expected_net_mm3", 920.0),
    "tool_too_shallow": (BODY, box(3, 3, 8, 7, 7, 10), 160.0, "expected_net_mm3", 968.0),
}


@pytest.mark.parametrize("name", list(CUTS))
def test_every_control_cut_passes_unguarded(name: str) -> None:
    body, tool, _expected, _broken, left = CUTS[name]
    assert volume(safe_cut(body, tool)) == pytest.approx(left, abs=1e-6)


@pytest.mark.parametrize("name", [name for name, case in CUTS.items() if case[3] is not None])
def test_a_wrong_control_cut_fails_its_guard_naming_the_broken_condition(name: str) -> None:
    body, tool, expected, broken, _left = CUTS[name]
    message = finding(
        lambda: safe_cut(body, tool, require_change=True, expected_net_mm3=expected, tolerance_mm3=TOLERANCE)
    )
    assert message.startswith(f"safe_cut guard {broken} failed: ")
    assert message.endswith("; no result was accepted")


@pytest.mark.parametrize("name", [name for name, case in CUTS.items() if case[3] is None])
def test_a_correct_control_cut_passes_its_guard(name: str) -> None:
    body, tool, expected, _broken, left = CUTS[name]
    result = safe_cut(body, tool, require_change=True, expected_net_mm3=expected, tolerance_mm3=TOLERANCE)
    assert volume(result) == pytest.approx(left, abs=1e-6)


def test_the_cut_findings_state_the_numbers() -> None:
    assert finding(lambda: safe_cut(BODY, box(20, 3, 0, 24, 7, 10), require_change=True)) == (
        "safe_cut guard require_change failed: the result's volume 1000 mm^3 is the source's 1000 mm^3, "
        "so the edit changed nothing; no result was accepted"
    )
    assert finding(
        lambda: safe_cut(BODY, box(8, 3, 0, 12, 7, 10), expected_net_mm3=160, tolerance_mm3=TOLERANCE)
    ) == (
        "safe_cut guard expected_net_mm3 failed: the net removal 80 mm^3 is not within 0.01 mm^3 of the "
        "expected 160 mm^3; no result was accepted"
    )


def test_the_cut_net_is_checked_within_its_tolerance() -> None:
    assert volume(safe_cut(BODY, CHANNEL, expected_net_mm3=159.5, tolerance_mm3=0.5)) == pytest.approx(840.0)
    assert "expected_net_mm3 failed" in finding(
        lambda: safe_cut(BODY, CHANNEL, expected_net_mm3=159.0, tolerance_mm3=0.5)
    )


def test_each_cut_condition_is_on_only_when_the_caller_passes_it() -> None:
    miss = box(20, 3, 0, 24, 7, 10)
    assert volume(safe_cut(BODY, miss)) == pytest.approx(1000.0)
    assert volume(safe_cut(BODY, miss, require_change=False)) == pytest.approx(1000.0)
    assert volume(safe_cut(BODY, miss, expected_net_mm3=None, tolerance_mm3=None)) == pytest.approx(1000.0)
    assert "require_change failed" in finding(lambda: safe_cut(BODY, miss, require_change=True))
    assert "expected_net_mm3 failed" in finding(
        lambda: safe_cut(BODY, miss, expected_net_mm3=160, tolerance_mm3=TOLERANCE)
    )


# Study B2: fuses. The intended edit is a 10 x 10 x 5 mm boss on top of the body: 500 mm³ ---------------

BOSS = box(0, 0, 10, 10, 10, 15)
INSIDE = box(2, 2, 2, 8, 8, 8)

# (tool, expected net gain, broken condition, volume after, solids after)
FUSES = {
    "boss_on_top": (BOSS, 500.0, None, 1500.0, 1),
    "boss_overlapping_the_side": (box(5, 0, 0, 15, 10, 10), 500.0, None, 1500.0, 1),
    "boss_partly_sunk": (box(2, 2, 8, 8, 8, 14), 144.0, None, 1144.0, 1),
    "tool_inside_body": (INSIDE, 500.0, "require_change", 1000.0, 1),
    "tool_disjoint": (box(20, 0, 0, 30, 10, 10), 500.0, "single_solid", 2000.0, 2),
    "tool_short_of_body": (box(0, 0, 10.5, 10, 10, 15.5), 500.0, "single_solid", 1500.0, 2),
    "tool_touches_an_edge": (box(10, 10, 0, 20, 20, 10), 1000.0, "single_solid", 2000.0, 2),
    "boss_too_small": (box(5, 0, 0, 10, 10, 15), 500.0, "expected_net_mm3", 1250.0, 1),
}


def solid_count(value: Any) -> int:
    shape = _occ.topods_shape(value)
    assert shape is not None
    return len(_occ.solids(shape))


@pytest.mark.parametrize("name", list(FUSES))
def test_every_control_fuse_passes_unguarded(name: str) -> None:
    tool, _expected, _broken, after, solids = FUSES[name]
    result = safe_fuse(BODY, tool)
    assert volume(result) == pytest.approx(after, abs=1e-6)
    assert solid_count(result) == solids


@pytest.mark.parametrize("name", [name for name, case in FUSES.items() if case[2] is not None])
def test_a_wrong_control_fuse_fails_its_guard_naming_the_broken_condition(name: str) -> None:
    tool, expected, broken, _after, _solids = FUSES[name]
    message = finding(
        lambda: safe_fuse(
            BODY,
            tool,
            single_solid=True,
            require_change=True,
            expected_net_mm3=expected,
            tolerance_mm3=TOLERANCE,
        )
    )
    assert message.startswith(f"safe_fuse guard {broken} failed: ")
    assert message.endswith("; no result was accepted")


@pytest.mark.parametrize("name", [name for name, case in FUSES.items() if case[2] is None])
def test_a_correct_control_fuse_passes_its_guard(name: str) -> None:
    tool, expected, _broken, after, _solids = FUSES[name]
    result = safe_fuse(
        BODY, tool, single_solid=True, require_change=True, expected_net_mm3=expected, tolerance_mm3=TOLERANCE
    )
    assert volume(result) == pytest.approx(after, abs=1e-6)
    assert solid_count(result) == 1


def test_the_fuse_findings_state_the_numbers() -> None:
    assert finding(lambda: safe_fuse(BODY, box(20, 0, 0, 30, 10, 10), single_solid=True)) == (
        "safe_fuse guard single_solid failed: the result holds 2 solids, not one; no result was accepted"
    )
    assert finding(lambda: safe_fuse(BODY, INSIDE, require_change=True)) == (
        "safe_fuse guard require_change failed: the result's volume 1000 mm^3 is the source's 1000 mm^3, "
        "so the edit changed nothing; no result was accepted"
    )
    assert finding(
        lambda: safe_fuse(BODY, box(5, 0, 0, 10, 10, 15), expected_net_mm3=500, tolerance_mm3=TOLERANCE)
    ) == (
        "safe_fuse guard expected_net_mm3 failed: the net gain 250 mm^3 is not within 0.01 mm^3 of the "
        "expected 500 mm^3; no result was accepted"
    )


def test_each_fuse_condition_is_on_only_when_the_caller_passes_it() -> None:
    apart = box(20, 0, 0, 30, 10, 10)
    assert volume(safe_fuse(BODY, INSIDE)) == pytest.approx(1000.0)
    assert volume(safe_fuse(BODY, apart, single_solid=False)) == pytest.approx(2000.0)
    assert "single_solid failed" in finding(lambda: safe_fuse(BODY, apart, single_solid=True))
    assert "require_change failed" in finding(lambda: safe_fuse(BODY, INSIDE, require_change=True))
    assert volume(safe_fuse(BODY, BOSS, single_solid=True)) == pytest.approx(1500.0)


def test_a_fuse_of_a_single_solid_passes_when_its_members_overlap() -> None:
    """Overlapping members of an input are one solid once fused, so ``single_solid`` counts the result's solids."""
    lump = _occ.compound([box(0, 0, 10, 10, 10, 15), box(0, 0, 12, 10, 10, 17)])
    assert volume(
        safe_fuse(BODY, lump, single_solid=True, expected_net_mm3=700, tolerance_mm3=TOLERANCE)
    ) == (pytest.approx(1700.0, abs=1e-6))


# What is not a guard ---------------------------------------------------------------------------------


def test_a_guard_with_nothing_passed_checks_nothing() -> None:
    assert Guard() == Guard(False, False, None, None)
    assert Guard().broken("safe_fuse", solids=5, source=1.0, result=1.0) is None


@pytest.mark.parametrize(
    ("arguments", "message"),
    [
        ({"expected_net_mm3": 5.0}, "expected_net_mm3 and tolerance_mm3 go together: pass both or neither"),
        ({"tolerance_mm3": 0.1}, "expected_net_mm3 and tolerance_mm3 go together: pass both or neither"),
        (
            {"expected_net_mm3": float("nan"), "tolerance_mm3": 0.1},
            "expected_net_mm3 must be a finite number of mm^3, got nan",
        ),
        (
            {"expected_net_mm3": 5.0, "tolerance_mm3": 0.0},
            "tolerance_mm3 must be a finite number of mm^3 above 0, got 0.0",
        ),
        (
            {"expected_net_mm3": 5.0, "tolerance_mm3": float("inf")},
            "tolerance_mm3 must be a finite number of mm^3 above 0, got inf",
        ),
    ],
)
def test_a_guard_that_is_not_well_formed_is_a_plain_value_error_before_any_boolean(
    arguments: dict[str, Any], message: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(_occ, "boolean", lambda *_: pytest.fail("no Boolean may run"))
    for edit in (safe_cut, safe_fuse):
        with pytest.raises(ValueError) as raised:
            edit(BODY, INSIDE, **arguments)
        assert (type(raised.value), str(raised.value)) == (ValueError, message)


@pytest.mark.parametrize(
    ("arguments", "message"),
    [
        ({"require_change": ""}, "require_change must be True or False, got ''"),
        ({"require_change": 1}, "require_change must be True or False, got 1"),
        ({"require_change": None}, "require_change must be True or False, got None"),
        (
            {"expected_net_mm3": "5", "tolerance_mm3": 0.1},
            "expected_net_mm3 must be a number of mm^3, got '5'",
        ),
        (
            {"expected_net_mm3": 5.0, "tolerance_mm3": "0.1"},
            "tolerance_mm3 must be a number of mm^3, got '0.1'",
        ),
        (
            {"expected_net_mm3": True, "tolerance_mm3": 0.1},
            "expected_net_mm3 must be a number of mm^3, got True",
        ),
        ({"expected_net_mm3": 5.0, "tolerance_mm3": [1]}, "tolerance_mm3 must be a number of mm^3, got [1]"),
    ],
)
def test_a_guard_argument_of_the_wrong_type_is_refused_by_name_before_any_boolean(
    arguments: dict[str, Any], message: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    calls: list[str] = []
    monkeypatch.setattr(_occ, "boolean", lambda operation, *_: calls.append(operation))
    for edit in (safe_cut, safe_fuse):
        with pytest.raises(ValueError) as raised:
            edit(BODY, INSIDE, **arguments)
        assert (type(raised.value), str(raised.value)) == (ValueError, message)
    assert calls == []


@pytest.mark.parametrize("flag", [0, "yes", 1.0])
def test_single_solid_that_is_no_flag_is_refused_by_name_before_any_boolean(
    flag: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    calls: list[str] = []
    monkeypatch.setattr(_occ, "boolean", lambda operation, *_: calls.append(operation))
    with pytest.raises(ValueError) as raised:
        safe_fuse(BODY, INSIDE, single_solid=flag)
    assert str(raised.value) == f"single_solid must be True or False, got {flag!r}"
    assert calls == []


def test_whole_numbers_are_numbers_of_mm3_and_the_guard_still_reaches_the_kernel(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    calls: list[str] = []

    def counting(operation: str, argument: Any, tools: Any) -> Any:
        calls.append(operation)
        return real(operation, argument, tools)

    real = _occ.boolean
    monkeypatch.setattr(_occ, "boolean", counting)
    assert volume(safe_cut(BODY, CHANNEL, require_change=True, expected_net_mm3=160, tolerance_mm3=1)) == (
        pytest.approx(840.0, abs=1e-6)
    )
    assert calls == ["cut"]
