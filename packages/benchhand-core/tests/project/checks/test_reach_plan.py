# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The tool reaches a project's steps ask of the kernel (design-v8.8 §14 M6.7b; bead bhn-bn3w.9.21).

``blocked-socket`` is ported from ``reference/skills/cad-motion/tests/test_access.py`` (``GeometricAccessTests``): a
housing with a bearing and a cover, a screw driven into the cover, and a bracket over the screw whose hole passes the
screw's head but not a socket. The plan names the state each step's tool reaches in; whether the socket clears it is the
kernel's (``providers/kernel/tests/kernel/test_tool_reach.py``, the same geometry). The screw of the valid order is
driven before the bracket is mounted, so the bracket is no obstacle, and in the order that mounts it first it is one."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest
from benchhand_core.checks.reach import ENVELOPE_MISSING, UNPLACED, Doubt, Reach, StepReach, ask
from benchhand_core.project.checks.loaded import load_project
from benchhand_core.project.checks.reach_plan import reach_plan

from .test_assembly_order import (
    BENCH,
    BRACKET,
    COVER,
    MOUNT_A,
    MOUNT_B,
    MOUNT_UNIT,
    PLACED_UNIT,
    SCREW,
    SEAT,
    SEAT_IN_UNIT,
    TWO_UNITS,
    UNIT,
    project,
    steps,
)

DATASHEET = {
    "kind": "datasheet",
    "reference": "socket TDS",
    "url": "https://example.com/socket.pdf",
    "accessed": "2026-11-24",
}


def known(value: float, units: str = "mm") -> dict[str, Any]:
    return {
        "status": "known",
        "value": {"value": value, "units": units},
        "basis": "supplier_typical",
        "sources": [DATASHEET],
    }


SOCKET: dict[str, Any] = {
    "tool": "3 mm hex socket on a ratchet",
    "approach": [0, 0, -1],
    "reach": known(50),
    "envelope_part": "TST-0101",
}
BLOCKED_ORDER = [SEAT, COVER, BRACKET, {**SCREW, "tool_access": [SOCKET]}]
VALID_ORDER = [SEAT, COVER, {**SCREW, "tool_access": [SOCKET]}, BRACKET]


def plan(root: Path) -> tuple[StepReach, ...] | str:
    return reach_plan(load_project(root))


def only(root: Path) -> StepReach:
    """The one step of the project's plan."""
    found = plan(root)
    assert not isinstance(found, str), found
    [step] = found
    return step


def reach(**fields: Any) -> Reach:
    """The socket's reach at ``fasten-cover`` in the blocked-socket state, with ``fields`` changed."""
    found: dict[str, Any] = {
        "tool": "3 mm hex socket on a ratchet",
        "base": "screw",
        "unit": ("screw",),
        "in_place": ("bearing", "bracket", "cover", "housing", "screw"),
        "receiving": "cover",
        "approach": (0.0, 0.0, -1.0),
        "reach_mm": 50.0,
        "envelope_pn": "TST-0101",
    }
    return Reach(**{**found, **fields})


def test_the_bracket_is_in_place_around_the_screw_when_it_is_mounted_first(tmp_path: Path) -> None:
    found = plan(project(tmp_path, steps(*BLOCKED_ORDER)))

    assert found == (StepReach("fasten-cover", (reach(),)),)


def test_the_bracket_is_no_obstacle_when_the_screw_is_driven_before_it(tmp_path: Path) -> None:
    found = plan(project(tmp_path, steps(*VALID_ORDER)))

    assert found == (StepReach("fasten-cover", (reach(in_place=("bearing", "cover", "housing", "screw")),)),)


def test_a_step_without_tool_access_has_no_plan_and_a_plain_tools_name_is_display_text(
    tmp_path: Path,
) -> None:
    items = steps(SEAT, COVER, {**SCREW, "tools": ["3 mm hex key"]}, BRACKET)

    assert plan(project(tmp_path, items)) == ()


def test_a_receiver_not_yet_in_place_is_unplaced_and_never_asked(tmp_path: Path) -> None:
    """PR #1441 review r1, P0: ``fasten-cover`` comes before ``fit-cover``, so the cover it drives the screw into isn't
    in place at its state, though the nominal scene holds it. The kernel would back the socket out along the cover's
    frame with no cover among the obstacles, so the step is unplaced and no reach is sent for it."""
    items = steps(SEAT, {**SCREW, "tool_access": [SOCKET]}, COVER, BRACKET)

    step = only(project(tmp_path, items))

    assert step == StepReach(
        "fasten-cover",
        (Doubt(SOCKET["tool"], UNPLACED, "its receiving part cover isn't in place at fasten-cover's state"),),
    )
    assert ask([step], [], {}).request is None


@pytest.mark.parametrize(
    ("figure", "expected"),
    [
        (known(50000, "um"), 50.0),
        (known(50.0), 50.0),
        ({**known(0), "value": {"lower": 40, "upper": 50, "units": "mm"}}, 50.0),
    ],
)
def test_the_reach_is_the_greatest_figure_of_the_tools_known_length_in_mm(
    tmp_path: Path, figure: dict[str, Any], expected: float
) -> None:
    items = steps(SEAT, COVER, {**SCREW, "tool_access": [{**SOCKET, "reach": figure}]}, BRACKET)

    step = only(project(tmp_path, items))

    assert [each.reach_mm for each in step.accesses if isinstance(each, Reach)] == [pytest.approx(expected)]


def _without(key: str) -> dict[str, Any]:
    return {k: v for k, v in SOCKET.items() if k != key}


@pytest.mark.parametrize(
    ("access", "why"),
    [
        (
            {"tool": "3 mm hex key"},
            "it is known by name only: it has no envelope_part, so its envelope is unknown",
        ),
        (
            {**_without("envelope_part"), "envelope": {"status": "unknown", "reason": "not measured"}},
            "it is known by name only: it has no envelope_part, so its envelope is unknown",
        ),
        (_without("approach"), "it has no approach direction, so its envelope can't be placed"),
        (
            {**SOCKET, "reach": {"status": "unknown", "reason": "not measured"}},
            "its reach isn't a known length, so how far its envelope backs out is unknown",
        ),
        (
            {**SOCKET, "reach": known(10001)},
            "its reach of 10001 mm is outside 0 to 10000 mm, which the kernel takes",
        ),
        ({**SOCKET, "reach": known(0)}, "its reach of 0 mm is outside 0 to 10000 mm, which the kernel takes"),
    ],
)
def test_a_tool_the_kernel_cant_place_is_envelope_missing_and_never_asked(
    tmp_path: Path, access: dict[str, Any], why: str
) -> None:
    items = steps(SEAT, COVER, {**SCREW, "tool_access": [access]}, BRACKET)

    found = plan(project(tmp_path, items))

    assert found == (StepReach("fasten-cover", (Doubt(access["tool"], ENVELOPE_MISSING, why),)),)


def test_a_tool_whose_envelope_is_a_sourced_file_is_envelope_missing_since_no_build_stages_it(
    tmp_path: Path,
) -> None:
    cad = {
        "kind": "supplier",
        "reference": "TST socket CAD",
        "artifact": "manufacturing/sources/socket.step",
        "sha256": "a" * 64,
    }
    envelope = {"status": "known", "value": "TST socket", "basis": "supplier_typical", "sources": [cad]}
    access = {**_without("envelope_part"), "envelope": envelope}
    items = steps(SEAT, COVER, {**SCREW, "tool_access": [access]}, BRACKET)

    step = only(project(tmp_path, items))

    [doubt] = step.accesses
    assert isinstance(doubt, Doubt)
    assert (doubt.code, doubt.why) == (
        ENVELOPE_MISSING,
        "its envelope is a sourced file, which no build stages: name a project part as its envelope_part",
    )


def test_one_good_tool_and_one_known_by_name_only_are_two_accesses_of_the_one_step(tmp_path: Path) -> None:
    items = steps(SEAT, COVER, {**SCREW, "tool_access": [SOCKET, {"tool": "torque driver"}]}, BRACKET)

    step = only(project(tmp_path, items))

    assert [type(each) for each in step.accesses] == [Reach, Doubt]


def test_a_unit_is_operated_at_its_base_and_moves_as_a_whole(tmp_path: Path) -> None:
    """The tool engages the unit's base, the carrier its bench step names, and the bearing moves with it, so neither
    is an obstacle; the housing the unit is mounted into is."""
    mount = {**MOUNT_UNIT, "tool_access": [{**SOCKET, "approach": [0, 0, -1]}]}

    found = plan(project(tmp_path, steps(BENCH, SEAT_IN_UNIT, mount), UNIT))

    assert found == (
        StepReach(
            "mount-unit",
            (
                reach(
                    base="carrier",
                    unit=("bearing", "carrier"),
                    in_place=("bearing", "carrier", "housing"),
                    receiving="housing",
                ),
            ),
        ),
    )


@pytest.mark.parametrize("part", ["unit@housing", "unit@nowhere"])
def test_a_unit_named_by_no_placement_of_it_is_unplaced(tmp_path: Path, part: str) -> None:
    mount = {**MOUNT_UNIT, "part": part, "tool_access": [SOCKET]}

    step = only(project(tmp_path, steps(BENCH, SEAT_IN_UNIT, mount), PLACED_UNIT))

    [doubt] = step.accesses
    assert isinstance(doubt, Doubt)
    assert doubt.code == UNPLACED


def test_a_step_in_a_unit_placed_twice_is_asked_once_for_each_instance_in_its_own_state(
    tmp_path: Path,
) -> None:
    seat = {**SEAT_IN_UNIT, "tool_access": [SOCKET]}

    step = only(project(tmp_path, steps(BENCH, seat, MOUNT_A, MOUNT_B), TWO_UNITS))

    assert [
        (each.base, each.receiving, each.in_place) for each in step.accesses if isinstance(each, Reach)
    ] == [
        ("unit-a/bearing", "unit-a/carrier", ("unit-a/bearing", "unit-a/carrier")),
        ("unit-b/bearing", "unit-b/carrier", ("unit-b/bearing", "unit-b/carrier")),
    ]


def test_a_sequence_that_isnt_read_gives_no_plan_and_says_why(tmp_path: Path) -> None:
    items = steps(SEAT, {**COVER, "kind": "no-such-kind"})

    found = plan(project(tmp_path, items))

    assert isinstance(found, str)
    assert found.startswith("the sequence isn't read as a whole, so no step's order is judged: fit-cover")
