# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The insertion paths a project's steps ask of the kernel for ``assembly.insertion_access`` (bead bhn-i1lhf).

The steps are ``test_assembly_order``'s: a housing with a bearing seated in it, a cover closed over it, a screw driven
into the cover and a bracket. The plan names, for each step that installs a part, what travels and what it must pass;
whether it passes is the kernel's (``providers/kernel/tests/kernel/test_insertion_access.py``)."""

from __future__ import annotations

from pathlib import Path

from benchhand_contracts.models.project.assembly_schema import ProjectRole
from benchhand_core.checks.insertion import DIRECTION_MISSING, UNASSESSED, with_travel
from benchhand_core.checks.reach import Asked, Doubt, Reach, StepReach, reach_results
from benchhand_core.kernel.scene import Instance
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


def test_each_installing_step_sweeps_its_part_past_what_is_in_place_but_its_receiver(tmp_path: Path) -> None:
    """The screw is driven into the cover with the housing and bearing in place: they are its obstacles, and the
    cover it goes into is not. The bracket, mounted last, passes the screw. A step that installs nothing has none."""
    plan = _plan(project(tmp_path, steps(SEAT, COVER, SCREW, BRACKET)))

    assert list(plan) == ["seat-bearing", "fit-cover", "fasten-cover", "mount-bracket"]
    assert _rows(plan["seat-bearing"]) == [("bearing", ("bearing",), (), "housing")]
    assert _rows(plan["fasten-cover"]) == [("screw", ("screw",), ("bearing", "housing"), "cover")]
    assert _rows(plan["mount-bracket"]) == [
        ("bracket", ("bracket",), ("bearing", "cover", "screw"), "housing")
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

    assert _rows(plan["seat-bearing"]) == [("bearing", ("bearing",), (), "carrier")]
    assert _rows(plan["mount-unit"]) == [
        ("bearing", ("bearing", "carrier"), (), "housing"),
        ("carrier", ("bearing", "carrier"), (), "housing"),
    ]
    assert "bench-unit" not in plan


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
    10 by 10 box. The receiver isn't swept past, so it doesn't count."""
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
