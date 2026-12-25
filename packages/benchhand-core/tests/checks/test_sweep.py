# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The ``joint_sweep`` results of a build, from the kernel's sweep reply (design-v8.7 §2, §6 Motion sweeps, §14
M3.12; C-23). The joint tables are the ``hinge-sweep`` and ``hinge-sweep-clear`` fixtures' and lamp-fdm's, through
the production loader. The replies are the shapes and values that M3.11's kernel suite records for those fixtures
(``docs/phases/m3-11-joint-sweep.md``), parsed by the generated contract: a sweep of a fixture takes seconds in OCCT,
so none runs here."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest
from benchhand_contracts.models.process.check_result_schema import CheckResult
from benchhand_contracts.models.project.assembly_schema import ProjectJoint, ProjectRole
from benchhand_contracts.models.project.interfaces_schema import ProjectInterface
from benchhand_contracts.models.provider.protocol_schema import (
    KernelJointSweepInput,
    KernelJointSweepOutput,
    KernelSweepFit,
)
from benchhand_core.checks.expected import CheckRegistry, ExpectedSet, Record, expected_set
from benchhand_core.checks.matching import aggregate, match
from benchhand_core.checks.sweep import MAX_FITS, authored_travel, sweep_input, sweep_results
from benchhand_core.kernel.scene import Instance
from benchhand_core.project.assembly import load_assembly
from checks_support import build_list
from pydantic import ValidationError

FIXTURES = Path(__file__).resolve().parents[4] / "tests" / "fixtures"
FIT = {
    "id": "IF-001",
    "kind": "fit",
    "a": "moving",
    "b": "fixed",
    "a_region": {"min": [-15, -4.5, -4.5], "max": [15, 4.5, 4.5]},
}


def joints(fixture: str) -> dict[str, ProjectJoint]:
    loaded = load_assembly(FIXTURES / fixture)
    assert loaded.model is not None, loaded.findings
    return loaded.model.joint or {}


def run(joint: str, side: str, **fields: Any) -> dict[str, Any]:
    return {
        "joint": joint,
        "side": side,
        "unit": "deg",
        "deflection_mm": 0.05,
        "samples": 91,
        "left_out": [FIT],
        **fields,
    }


def passes(joint: str, side: str, measured: float) -> dict[str, Any]:
    return run(joint, side, status="pass", measured=measured)


def collides(pose: float = 60.015625, measured: float = 59.96875) -> dict[str, Any]:
    collision = {"pose": pose, "a": "moving", "b": "stop-block", "overlap_mm3": 12.5}
    return run(
        "j-001", "high", status="fail", reason="sweep.collision", measured=measured, collision=collision
    )


def reply(*subjects: dict[str, Any]) -> list[Any]:
    """The subjects of a ``joint_sweep`` reply, parsed by the generated contract as the host parses the provider's."""
    output = KernelJointSweepOutput.model_validate(
        {
            "operation": "joint_sweep",
            "kernel": {"name": "build123d", "version": "0.14.0"},
            "values": {"subjects": list(subjects)},
        }
    )
    return list(output.values.subjects)


def swept(table: dict[str, ProjectJoint], subjects: list[Any]) -> list[CheckResult]:
    """The results of ``subjects`` of a request that sent the one fit row ``FIT``."""
    return sweep_results(table, subjects, [KernelSweepFit.model_validate(FIT)])


def results_by_subject(fixture: str, *subjects: dict[str, Any]) -> dict[str, CheckResult]:
    return {each.subject: each for each in swept(joints(fixture), reply(*subjects))}


def travel(result: CheckResult) -> tuple[str, float, str] | None:
    measured = result.measured
    return None if measured is None else (measured.quantity, measured.value, measured.unit.value)


def test_hinge_sweep_clear_s_two_sides_pass_with_the_travel_each_certified() -> None:
    found = results_by_subject("hinge-sweep-clear", passes("j-001", "low", 45), passes("j-001", "high", 90))
    assert {key: (each.status.value, each.reason, travel(each)) for key, each in found.items()} == {
        "j-001/low": ("pass", None, ("travel", 45.0, "deg")),
        "j-001/high": ("pass", None, ("travel", 90.0, "deg")),
    }
    assert found["j-001/high"].check == "joint_sweep"
    assert found["j-001/high"].milestone.value == "build"


def test_hinge_sweep_s_high_side_fails_naming_the_pose_and_the_block_with_the_travel_clear_of_it() -> None:
    found = results_by_subject("hinge-sweep", passes("j-001", "low", 45), collides())
    high = found["j-001/high"]
    assert (high.status.value, high.reason, travel(high)) == (
        "fail",
        "sweep.collision",
        ("travel", 59.96875, "deg"),
    )
    assert "stop-block" in high.message
    assert "60.015625" in high.message
    assert (high.report or {})["collision"] == {
        "pose": 60.015625,
        "a": "moving",
        "b": "stop-block",
        "overlap_mm3": 12.5,
    }
    assert found["j-001/low"].status.value == "pass"


def test_a_side_whose_halving_reached_its_floor_is_unknown_with_no_travel() -> None:
    unbounded = [{"a": "moving", "b": "stop-block", "from": 59.984375, "to": 60.0}]
    found = results_by_subject(
        "hinge-sweep",
        passes("j-001", "low", 45),
        run("j-001", "high", status="unknown", reason="sweep.clearance_unbounded", unbounded=unbounded),
    )
    high = found["j-001/high"]
    assert (high.status.value, high.reason, high.measured) == ("unknown", "sweep.clearance_unbounded", None)
    assert (high.report or {})["unbounded"] == [
        {"a": "moving", "b": "stop-block", "from": 59.984375, "to": 60.0}
    ]


def test_a_side_with_an_overlap_on_a_fit_region_s_boundary_is_unknown_with_no_travel() -> None:
    boundary = [{"pose": 0.0, "a": "moving", "b": "fixed", "interface": "IF-001"}]
    found = results_by_subject(
        "hinge-sweep-clear",
        run("j-001", "low", status="unknown", reason="sweep.fit_boundary", boundary=boundary),
        passes("j-001", "high", 90),
    )
    low = found["j-001/low"]
    assert (low.status.value, low.reason, low.measured) == ("unknown", "sweep.fit_boundary", None)
    assert "IF-001" in low.message
    assert (low.report or {})["boundary"] == [
        {"pose": 0.0, "a": "moving", "b": "fixed", "interface": "IF-001"}
    ]


def test_every_result_names_the_fit_regions_the_kernel_left_out_of_the_bound() -> None:
    found = results_by_subject("hinge-sweep-clear", passes("j-001", "low", 45), passes("j-001", "high", 90))
    assert [(each.report or {})["left_out"] for each in found.values()] == [["IF-001"], ["IF-001"]]


def test_a_fixed_joint_is_not_applicable_with_its_declared_reason() -> None:
    subject = {"joint": "j-007", "status": "not_applicable", "reason": "fixed_joint"}
    found = {each.subject: each for each in swept(joints("lamp-fdm"), reply(subject))}
    assert (found["j-007"].status.value, found["j-007"].reason) == ("not_applicable", "joint.fixed")


def test_a_side_with_no_travel_to_sweep_passes_with_a_travel_of_zero_on_its_one_pose_at_nominal() -> None:
    """The boundary of the sample count: a side with no travel takes one pose, at nominal, and passes on it."""
    table = {"j-001": joints("hinge-sweep-clear")["j-001"].model_copy(update={"range": [0.0, 90.0]})}
    found = swept(table, reply(passes("j-001", "low", 0) | {"samples": 1}))
    assert [(each.status.value, travel(each)) for each in found] == [("pass", ("travel", 0.0, "deg"))]


def test_the_authored_travel_of_each_side_is_the_distance_from_nominal_to_that_end_of_the_range() -> None:
    hinge = joints("hinge-sweep")["j-001"]
    assert (authored_travel(hinge, "low"), authored_travel(hinge, "high")) == (45.0, 90.0)
    moved = hinge.model_copy(update={"nominal": 10.0})
    assert (authored_travel(moved, "low"), authored_travel(moved, "high")) == (55.0, 80.0)


INCONSISTENT = {
    "a pass with less travel than the side's authored travel": passes("j-001", "low", 44.0),
    "a pass with more travel than the side's authored travel": passes("j-001", "low", 46.0),
    "a pass on the other side's travel": passes("j-001", "low", 90.0),
    "a travel in the wrong unit": run("j-001", "low", status="pass", measured=45, unit="mm"),
    "a subject for a joint the record doesn't have": passes("j-099", "low", 45),
    "a fixed joint reported for a revolute one": {
        "joint": "j-001",
        "status": "not_applicable",
        "reason": "fixed_joint",
    },
    "a collision beyond the authored travel": collides(pose=46.0, measured=45.0) | {"side": "low"},
    "a clear travel past the collision": collides(pose=60.0, measured=61.0),
    "a pass a nanodegree past the side's authored travel": passes("j-001", "low", 45.0000000005),
    "a pass a nanodegree short of the side's authored travel": passes("j-001", "low", 44.9999999995),
    "a collision a nanodegree beyond the authored travel": collides(pose=45.0000000005, measured=45.0)
    | {"side": "low"},
    "a clear travel a nanodegree past the collision": collides(pose=60.0, measured=60.0000000005),
}


@pytest.mark.parametrize("subject", INCONSISTENT.values(), ids=INCONSISTENT.keys())
def test_a_reply_that_contradicts_the_joint_table_is_unknown_with_no_credit(subject: dict[str, Any]) -> None:
    (found,) = swept(joints("hinge-sweep"), reply(subject))
    assert (found.status.value, found.reason, found.measured) == ("unknown", "sweep.reply_inconsistent", None)


def test_a_fixed_joint_of_the_record_that_the_kernel_swept_is_unknown() -> None:
    subject = passes("j-007", "low", 0)
    (found,) = swept(joints("lamp-fdm"), reply(subject))
    assert (found.status.value, found.reason) == ("unknown", "sweep.reply_inconsistent")


def test_matched_with_the_expected_set_a_fully_certified_hinge_passes_and_a_missing_side_is_not_run() -> None:
    assembly = load_assembly(FIXTURES / "hinge-sweep-clear").model
    assert assembly is not None
    expected = expected_set(CheckRegistry(), Record({}, assembly), build_list("joint_sweep"))
    both = swept(joints("hinge-sweep-clear"), reply(passes("j-001", "low", 45), passes("j-001", "high", 90)))
    only_low = both[:1]

    ran = expected.built("joint_sweep")

    def sweep_status(
        found: list[CheckResult], against: ExpectedSet = ran
    ) -> list[tuple[str, str, str | None]]:
        matched = match(against, found)
        return [
            (each.subject, each.status.value, each.reason)
            for each in matched.results
            if each.check == "joint_sweep"
        ]

    assert sweep_status(both) == [("j-001/low", "pass", None), ("j-001/high", "pass", None)]
    assert sweep_status(only_low) == [
        ("j-001/low", "pass", None),
        ("j-001/high", "unknown", "check.not_run"),
    ]
    # A build that dispatched no sweep has no reply to have omitted a side from: nothing built it.
    assert sweep_status([], expected) == [
        ("j-001/low", "unknown", "check.not_built"),
        ("j-001/high", "unknown", "check.not_built"),
    ]


def test_a_failing_side_beside_a_passing_one_aggregates_to_fail_and_an_unknown_one_to_not_assessed() -> None:
    low = passes("j-001", "low", 45)
    failing = swept(joints("hinge-sweep"), reply(low, collides()))
    unbounded = run(
        "j-001",
        "high",
        status="unknown",
        reason="sweep.clearance_unbounded",
        unbounded=[{"a": "moving", "b": "stop-block", "from": 59.984375, "to": 60.0}],
    )
    unknown = swept(joints("hinge-sweep"), reply(low, unbounded))
    assert aggregate(each.status for each in failing) == "fail"
    assert aggregate(each.status for each in unknown) == "not_assessed"


def test_a_zero_travel_pass_for_a_side_authored_at_half_a_nanodegree_is_unknown_through_matching_and_json() -> (
    None
):
    """The kernel proves a 5e-10 side can be unknown where its zero-travel counterpart passes, so a pass that is
    only within a tolerance of the authored travel is a reply for a different travel: it is credited as nothing."""
    hinge = joints("hinge-sweep-clear")["j-001"].model_copy(update={"range": [-5e-10, 90.0]})
    assembly = load_assembly(FIXTURES / "hinge-sweep-clear").model
    assert assembly is not None
    swapped = assembly.model_copy(update={"joint": {"j-001": hinge}})
    expected = expected_set(CheckRegistry(), Record({}, swapped), build_list("joint_sweep"))
    found = swept({"j-001": hinge}, reply(passes("j-001", "low", 0), passes("j-001", "high", 90)))

    matched = {each.subject: each for each in match(expected, found).results if each.check == "joint_sweep"}

    assert [(each.status.value, each.reason) for each in matched.values()] == [
        ("unknown", "sweep.reply_inconsistent"),
        ("pass", None),
    ]
    low = json.loads(matched["j-001/low"].model_dump_json(by_alias=True, exclude_none=True))
    assert (low["status"], low["reason"], "measured" in low) == ("unknown", "sweep.reply_inconsistent", False)


def test_an_interface_between_two_parts_placed_2500_times_each_stops_one_past_the_fit_cap() -> None:
    """Two part numbers placed 2,500 times each make 6.25 million pairs of one interface: the request stops one
    past the contract's cap of fit rows, so its validation refuses it instead of the build filling its memory."""
    place = (1.0, 0.0, 0.0, 0.0, 0.0, 1.0, 0.0, 0.0, 0.0, 0.0, 1.0, 0.0, 0.0, 0.0, 0.0, 1.0)
    instances = [
        Instance(f"{pn.lower()}-{n}", pn, ProjectRole.product, place)
        for pn in ("PN-A", "PN-B")
        for n in range(2500)
    ]
    fit = ProjectInterface.model_validate(
        {"kind": "fit", "a": {"occ": "PN-A", "feature": "pin"}, "b": {"occ": "PN-B", "feature": "bore"}}
    )

    asked = sweep_input({}, instances, {"IF-001": fit}, [])

    assert MAX_FITS == 10_000
    assert len(asked["fits"]) == MAX_FITS + 1
    assert (asked["fits"][0]["a"], asked["fits"][0]["b"]) == ("pn-a-0", "pn-b-0")
    assert (asked["fits"][-1]["a"], asked["fits"][-1]["b"]) == ("pn-a-4", "pn-b-0")
    with pytest.raises(ValidationError) as refused:
        KernelJointSweepInput.model_validate(asked)
    assert "fits" in {each["loc"][0] for each in refused.value.errors()}


def _geometry(pn: str) -> dict[str, Any]:
    """A ``PartGeometry`` whose files no test reads."""
    ref = {"path": f"/work/{pn}.step", "sha256": "0" * 64}
    return {"pn": pn, "step": ref, "glb": ref | {"path": f"/work/{pn}.glb"}, "source": "built"}


@pytest.mark.parametrize("field", ["nominal", "placement"])
def test_a_scene_placed_or_jointed_beyond_1e6_is_refused_by_the_contract_before_it_is_swept(
    field: str,
) -> None:
    """At 2**48 mm or deg the poses the kinematic model evaluates round by more than the 1/64 a sweep resolves, so
    the contract bounds every number that places the scene at 1e6: the host never sends such a request, and its
    sweep is ``unknown`` with ``sweep.not_run`` instead of a pass."""
    far = 2.0**48
    hinge = joints("hinge-sweep-clear")["j-001"]
    if field == "nominal":
        hinge = hinge.model_copy(update={"nominal": far, "range": [far, far + 1]})
    place = [1.0, 0.0, 0.0, far if field == "placement" else 0.0, 0.0, 1.0, 0.0, 0.0]
    place += [0.0, 0.0, 1.0, 0.0, 0.0, 0.0, 0.0, 1.0]
    instances = [
        Instance("fixed", "HSW-0001", ProjectRole.product, tuple(place)),
        Instance("moving", "HSW-0002", ProjectRole.product, tuple(place)),
    ]

    asked = sweep_input({"j-001": hinge}, instances, {}, [_geometry("HSW-0001"), _geometry("HSW-0002")])

    with pytest.raises(ValidationError) as refused:
        KernelJointSweepInput.model_validate(asked)
    assert {each["loc"][0] for each in refused.value.errors()} == {
        "joints" if field == "nominal" else "occurrences"
    }
    assert {each["type"] for each in refused.value.errors()} == {"less_than_equal"}
    asked["joints"][0] |= {"nominal": 1e6, "range": [1e6 - 1, 1e6]}
    asked["occurrences"] = [
        each | {"placement": [*place[:3], 1e6, *place[4:]]} for each in asked["occurrences"]
    ]
    assert KernelJointSweepInput.model_validate(asked).joints[0].nominal == 1e6
