# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The insertion paths a project's steps ask of the kernel for ``assembly.insertion_access`` (bead bhn-i1lhf).

The steps are ``test_assembly_order``'s: a housing with a bearing seated in it, a cover closed over it, a screw driven
into the cover and a bracket. The plan names, for each step that installs a part, what travels and what it must pass;
whether it passes is the kernel's (``providers/kernel/tests/kernel/test_insertion_access.py``)."""

from __future__ import annotations

from pathlib import Path

import pytest
from benchhand_contracts.models.project.assembly_schema import ProjectRole
from benchhand_core.checks.insertion import DIRECTION_MISSING, UNASSESSED, with_travel
from benchhand_core.checks.reach import Asked, Doubt, Reach, StepReach, reach_results
from benchhand_core.kernel.scene import Instance
from benchhand_core.project.checks import insertion_plan as planning
from benchhand_core.project.checks.insertion_plan import insertion_plan
from benchhand_core.project.checks.loaded import load_project

from .test_assembly_order import (
    BENCH,
    BRACKET,
    COVER,
    MOUNT_UNIT,
    SCREW,
    SEAT,
    SEAT_IN_UNIT,
    UNIT,
    project,
    steps,
)


def _plan(root: Path) -> dict[str, StepReach]:
    found = insertion_plan(load_project(root))
    assert not isinstance(found, str), found
    return {each.step: each for each in found}


def _rows(step: StepReach) -> list[tuple[str, tuple[str, ...], tuple[str, ...], str]]:
    return [
        (each.base, each.unit, each.in_place, each.receiving)
        for each in step.accesses
        if isinstance(each, Reach)
    ]


def test_each_installing_step_sweeps_its_part_past_what_is_in_place_its_receiver_too(tmp_path: Path) -> None:
    """The screw is driven into the cover with the housing and bearing in place: they are its obstacles, and so is
    the cover it goes into, whose wall it must not cross (PR #1778 review r1, P1). The bracket, mounted last, passes
    the screw. A step that installs nothing has none."""
    plan = _plan(project(tmp_path, steps(SEAT, COVER, SCREW, BRACKET)))

    assert list(plan) == ["seat-bearing", "fit-cover", "fasten-cover", "mount-bracket"]
    assert _rows(plan["seat-bearing"]) == [("bearing", ("bearing",), ("housing",), "housing")]
    assert _rows(plan["fasten-cover"]) == [("screw", ("screw",), ("bearing", "cover", "housing"), "cover")]
    assert _rows(plan["mount-bracket"]) == [
        ("bracket", ("bracket",), ("bearing", "cover", "housing", "screw"), "housing")
    ]
    [screw] = plan["fasten-cover"].accesses
    assert isinstance(screw, Reach)
    assert (screw.travels, screw.approach, screw.envelope_pn) == (True, (0.0, 0.0, -1.0), "TST-0104")


def test_a_close_that_gives_no_direction_is_direction_missing_never_swept(tmp_path: Path) -> None:
    """A close needs no direction (project/assembly.tsp), so its path is unknown: a doubt, never a reach."""
    bare = {key: value for key, value in COVER.items() if key != "direction"}
    plan = _plan(project(tmp_path, steps(SEAT, bare)))

    [doubt] = plan["fit-cover"].accesses
    assert isinstance(doubt, Doubt)
    assert doubt.code == DIRECTION_MISSING
    asked = Asked(None, (plan["fit-cover"],))
    [result] = reach_results(asked, (None, "never asked"), (), insertion=True)
    assert (result.check, result.status.value, result.reason) == (
        "assembly.insertion_access",
        "unknown",
        DIRECTION_MISSING,
    )


def test_a_declared_insertion_path_is_unassessed(tmp_path: Path) -> None:
    """The straight sweep along direction doesn't follow a declared multi-leg path, so the step is never swept."""
    legged = {**SEAT, "path": {"start": [0, 0, 30], "via": [[0, 0, 10]]}}
    plan = _plan(project(tmp_path, steps(legged)))

    [doubt] = plan["seat-bearing"].accesses
    assert isinstance(doubt, Doubt)
    assert doubt.code == UNASSESSED


def test_a_bench_step_meets_the_sub_builds_own_parts_but_no_existing_one(tmp_path: Path) -> None:
    """The housing is existing, in place from the start of every build. The bearing is seated into the carrier on the
    bench, away from it, so the housing is no obstacle there; the unit's mount into the main build, where the housing
    is its receiver, carries the carrier and the bearing together."""
    plan = _plan(project(tmp_path, steps(BENCH, SEAT_IN_UNIT, MOUNT_UNIT), UNIT, existing=("TST-0101",)))

    assert _rows(plan["seat-bearing"]) == [("bearing", ("bearing",), ("carrier",), "carrier")]
    assert _rows(plan["mount-unit"]) == [
        ("bearing", ("bearing", "carrier"), ("housing",), "housing"),
        ("carrier", ("bearing", "carrier"), ("housing",), "housing"),
    ]
    assert "bench-unit" not in plan


FITTED = """
[IF-001]
kind = "fit"
a = { occ = "housing", feature = "seat", region = { min = [-5.0, -5.0, 0.0], max = [5.0, 5.0, 12.0] } }
b = { occ = "bearing", feature = "outer_face" }
"""


def test_the_steps_fit_region_is_the_receivers_intended_engagement_region(tmp_path: Path) -> None:
    """The bearing is pressed into the housing at IF-001, which states a region on the housing: the reach carries it,
    between the bearing and its receiver, so the kernel lets the bearing meet the housing only inside it. The screw's
    step names no interface and carries none."""
    plan = _plan(project(tmp_path, steps(SEAT, COVER, SCREW), {"interfaces": FITTED}))

    [bearing] = plan["seat-bearing"].accesses
    assert isinstance(bearing, Reach)
    assert [dict(each) for each in bearing.fits] == [
        {
            "id": "IF-001",
            "a": "housing",
            "b": "bearing",
            "a_region": {"min": [-5.0, -5.0, 0.0], "max": [5.0, 5.0, 12.0]},
        }
    ]
    [screw] = plan["fasten-cover"].accesses
    assert isinstance(screw, Reach)
    assert screw.fits == ()


def test_a_press_fit_that_states_no_region_gives_the_kernel_none(tmp_path: Path) -> None:
    """A fit without a region explains nothing in a sweep, so the reach carries no fit and the kernel reads any
    overlap with the housing at the installed pose as unknown."""
    bare = FITTED.replace(", region = { min = [-5.0, -5.0, 0.0], max = [5.0, 5.0, 12.0] }", "")
    plan = _plan(project(tmp_path, steps(SEAT), {"interfaces": bare}))

    [bearing] = plan["seat-bearing"].accesses
    assert isinstance(bearing, Reach)
    assert bearing.fits == ()


IDENTITY = (1.0, 0.0, 0.0, 0.0, 0.0, 1.0, 0.0, 0.0, 0.0, 0.0, 1.0, 0.0, 0.0, 0.0, 0.0, 1.0)


def _instance(path: str, pn: str, x: float = 0.0) -> Instance:
    placement = list(IDENTITY)
    placement[3] = x
    return Instance(path, pn, ProjectRole.product, tuple(placement))


def _reach(base: str, in_place: tuple[str, ...]) -> StepReach:
    return StepReach(
        "seat", (Reach(base, base, (base,), in_place, "housing", (0.0, 0.0, -1.0), 1.0, "P-2", True),)
    )


def test_the_travel_is_the_diagonal_of_what_the_part_passes_and_one_mm_more() -> None:
    """The part's box and its obstacles' boxes, placed in the world: 10 mm cubes 30 mm apart along x hold a 40 by
    10 by 10 box. Only what the reach lists counts: here the housing, far off, isn't in place."""
    instances = [
        _instance("bearing", "P-2"),
        _instance("cover", "P-3", 30.0),
        _instance("housing", "P-1", 500.0),
    ]
    cube = {"min": [0.0, 0.0, 0.0], "max": [10.0, 10.0, 10.0]}
    [step] = with_travel([_reach("bearing", ("cover",))], instances, {"P-1": cube, "P-2": cube, "P-3": cube})

    [reach] = step.accesses
    assert isinstance(reach, Reach)
    assert reach.reach_mm == (40**2 + 10**2 + 10**2) ** 0.5 + 1


def test_an_obstacle_without_bounds_leaves_the_step_unassessed() -> None:
    instances = [_instance("bearing", "P-2"), _instance("cover", "P-3", 30.0)]
    cube = {"min": [0.0, 0.0, 0.0], "max": [10.0, 10.0, 10.0]}
    [step] = with_travel([_reach("bearing", ("cover",))], instances, {"P-2": cube})

    [doubt] = step.accesses
    assert isinstance(doubt, Doubt)
    assert (doubt.code, doubt.why) == (
        UNASSESSED,
        "P-3 has no bounds in its build record, so how far bearing must travel is unknown",
    )


def test_reaches_past_one_requests_room_are_declined_and_those_before_are_kept(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The plan counts its reaches against the request's bound as it makes them (PR #1778 review r1, P2): with room
    for two, the bearing and the cover keep theirs, and the screw's, past it, is unassessed, so one oversized request
    never takes every step's result with it."""
    monkeypatch.setattr(planning, "MAX_REACHES", 2)
    plan = _plan(project(tmp_path, steps(SEAT, COVER, SCREW)))

    assert [type(each) for step in ("seat-bearing", "fit-cover") for each in plan[step].accesses] == [
        Reach,
        Reach,
    ]
    [doubt] = plan["fasten-cover"].accesses
    assert isinstance(doubt, Doubt)
    assert (doubt.code, doubt.why) == (
        UNASSESSED,
        "its 1 travelling occurrence(s) are past the 2 reaches one request sweeps, with the steps before it",
    )
