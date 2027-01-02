# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The ``assembly.tool_reach`` result of a step from the kernel's ``tool_reach`` reply (design-v8.8 §14 M6.7b; bead
bhn-bn3w.9.21): what the host asks, and what each reply, or none, makes of the step. The kernel's own reach runs in the
kernel suite; the replies here are the shapes its contract allows."""

from __future__ import annotations

from typing import Any

import pytest
from benchhand_contracts import violations
from benchhand_contracts.models.project.assembly_schema import AssemblyFile, ProjectRole
from benchhand_contracts.models.project.flow_schema import FlowFile
from benchhand_contracts.models.provider.protocol_schema import KernelToolReachOutput
from benchhand_core.checks.expected import CheckRegistry, Record, expected_set
from benchhand_core.checks.reach import (
    CHECK,
    CLEARANCE_UNBOUNDED,
    COLLISION,
    ENVELOPE_MISSING,
    NOT_RUN,
    REPLY_INCONSISTENT,
    UNPLACED,
    Doubt,
    Reach,
    StepReach,
    ask,
    not_run,
    reach_results,
)
from benchhand_core.kernel.scene import Instance

IDENTITY = (1.0, 0.0, 0.0, 0.0, 0.0, 1.0, 0.0, 0.0, 0.0, 0.0, 1.0, 0.0, 0.0, 0.0, 0.0, 1.0)
MOVED = (1.0, 0.0, 0.0, 20.0, 0.0, 1.0, 0.0, 0.0, 0.0, 0.0, 1.0, 12.0, 0.0, 0.0, 0.0, 1.0)
INSTANCES = [
    Instance("housing", "TST-0101", ProjectRole.product, IDENTITY),
    Instance("cover", "TST-0103", ProjectRole.product, IDENTITY),
    Instance("screw", "TST-0104", ProjectRole.product, MOVED),
    Instance("bracket", "TST-0105", ProjectRole.product, IDENTITY),
]
GEOMETRY = {
    pn: {
        "pn": pn,
        "step": {"path": f"/job/{pn}.step", "sha256": "a" * 64},
        "glb": {"path": f"/job/{pn}.glb", "sha256": "b" * 64},
        "source": "built",
    }
    for pn in ("TST-0101", "TST-0103", "TST-0104", "TST-0105", "TST-0199")
}
PROTOCOL = "https://benchhand.dev/contracts/provider/protocol.schema.json#/$defs/KernelToolReachInput"


def socket(**fields: Any) -> Reach:
    found: dict[str, Any] = {
        "tool": "socket",
        "base": "screw",
        "unit": ("screw",),
        "in_place": ("bracket", "cover", "housing", "screw"),
        "receiving": "cover",
        "approach": (0.0, 0.0, -1.0),
        "reach_mm": 50.0,
        "envelope_pn": "TST-0199",
    }
    return Reach(**{**found, **fields})


STEP = StepReach("fasten-cover", (socket(),))
ID = "fasten-cover#0"


def subject(status: str = "pass", **fields: Any) -> dict[str, Any]:
    """The kernel's subject of the reach ``ID``: a pass over its whole 50 mm unless ``fields`` says another."""
    run = {
        "id": ID,
        "base_placement": list(MOVED),
        "envelope_mm": {"min": [15.5, -4.5, 36.5], "max": [24.5, 4.5, 42.0]},
        "samples": 4,
    }
    shapes: dict[str, dict[str, Any]] = {
        "pass": {
            "intervals": [{"from": 0, "to": 50.0, "status": "clear", "obstacles": []}],
            "status": "pass",
            "measured": 50.0,
        },
        "fail": {
            "intervals": [
                {"from": 0, "to": 9.984375, "status": "clear", "obstacles": []},
                {"from": 10.015625, "to": 10.015625, "status": "collision", "obstacles": ["bracket"]},
            ],
            "status": "fail",
            "reason": "reach.collision",
            "measured": 9.984375,
            "collision": {"pose": 10.015625, "obstacle": "bracket", "overlap_mm3": 2.5},
        },
        "unknown": {
            "intervals": [{"from": 0, "to": 3.0, "status": "unbounded", "obstacles": ["cover"]}],
            "status": "unknown",
            "reason": "reach.clearance_unbounded",
        },
        "budget": {"intervals": [], "status": "unknown", "reason": "reach.budget_exceeded"},
    }
    return {**run, **shapes[status], **fields}


def reply(*subjects: dict[str, Any]) -> KernelToolReachOutput:
    values = {"reaches": list(subjects), "obstacle_sets": 1, "samples": 4, "budget": 20000}
    kernel = {"name": "build123d", "version": "0.13.0"}
    return KernelToolReachOutput.model_validate(
        {"operation": "tool_reach", "kernel": kernel, "values": values}
    )


def judged(
    output: KernelToolReachOutput | None, steps: tuple[StepReach, ...] = (STEP,), why: str = ""
) -> Any:
    asked = ask(steps, INSTANCES, GEOMETRY)
    return reach_results(asked, (output, why), INSTANCES)


def test_the_request_places_each_occurrence_a_reach_names_and_carries_the_geometry_it_needs() -> None:
    asked = ask((STEP,), INSTANCES, GEOMETRY)

    assert asked.request is not None
    assert violations(PROTOCOL, asked.request) == []
    assert asked.request["reaches"] == [
        {
            "id": ID,
            "base": "screw",
            "unit": ["screw"],
            "in_place": ["bracket", "cover", "housing", "screw"],
            "receiving": "cover",
            "approach": [0.0, 0.0, -1.0],
            "reach_mm": 50.0,
            "envelope": {"pn": "TST-0199"},
        }
    ]
    assert [(each["occurrence"], each["pn"]) for each in asked.request["occurrences"]] == [
        ("bracket", "TST-0105"),
        ("cover", "TST-0103"),
        ("housing", "TST-0101"),
        ("screw", "TST-0104"),
    ]
    assert asked.request["occurrences"][3]["placement"] == list(MOVED)
    assert [each["pn"] for each in asked.request["geometry"]] == [
        "TST-0101",
        "TST-0103",
        "TST-0104",
        "TST-0105",
        "TST-0199",
    ]


def test_a_reach_naming_an_occurrence_the_scene_doesnt_place_is_unplaced_and_not_asked() -> None:
    lost = StepReach("fasten-cover", (socket(in_place=("cover", "ghost", "screw")), socket(tool="other")))

    asked = ask((lost,), INSTANCES, GEOMETRY)

    assert asked.steps[0].accesses[0] == Doubt("socket", UNPLACED, "the scene places no occurrence ghost")
    assert asked.request is not None
    assert [each["id"] for each in asked.request["reaches"]] == ["fasten-cover#1"]


def test_a_part_with_no_verified_geometry_and_an_envelope_with_none_are_told_apart() -> None:
    bare = {pn: row for pn, row in GEOMETRY.items() if pn != "TST-0105"}
    no_envelope = {pn: row for pn, row in GEOMETRY.items() if pn != "TST-0199"}

    placed = ask((STEP,), INSTANCES, bare)
    enveloped = ask((STEP,), INSTANCES, no_envelope)

    assert placed.steps[0].accesses == (
        Doubt("socket", UNPLACED, "TST-0105 has no verified geometry in this build"),
    )
    assert enveloped.steps[0].accesses == (
        Doubt(
            "socket", ENVELOPE_MISSING, "the envelope part TST-0199 has no verified geometry in this build"
        ),
    )
    assert (placed.request, enveloped.request) == (None, None)


def test_a_clear_reach_passes_the_step_and_measures_no_quantity() -> None:
    [result] = judged(reply(subject()))

    assert (result.check, result.subject, result.status.value, result.reason, result.measured) == (
        CHECK,
        "fasten-cover",
        "pass",
        None,
        None,
    )
    assert result.message == "fasten-cover: socket backs out clear over 50 mm past 4 occurrence(s)"
    assert result.report == {
        "accesses": [{"tool": "socket", "reach_mm": 50.0, "samples": 4, "status": "pass"}]
    }


def test_a_collision_fails_the_step_naming_the_obstacle_and_the_distance_along_the_approach() -> None:
    [result] = judged(reply(subject("fail")))

    assert (result.status.value, result.reason, result.measured) == ("fail", COLLISION, None)
    assert (
        result.message
        == "fasten-cover: socket meets bracket 10.0156 mm along its approach (clear to 9.98438 mm)"
    )
    assert result.report["accesses"][0] == {
        "tool": "socket",
        "reach_mm": 50.0,
        "samples": 4,
        "status": "fail",
        "reason": COLLISION,
        "obstacle": "bracket",
        "travel_mm": 10.015625,
        "clear_mm": 9.984375,
        "overlap_mm3": 2.5,
    }


@pytest.mark.parametrize(
    ("shape", "kernel_reason"),
    [("unknown", "reach.clearance_unbounded"), ("budget", "reach.budget_exceeded")],
)
def test_a_reach_the_kernel_couldnt_certify_is_unknown_with_its_clearance_unbounded(
    shape: str, kernel_reason: str
) -> None:
    [result] = judged(reply(subject(shape)))

    assert (result.status.value, result.reason) == ("unknown", CLEARANCE_UNBOUNDED)
    assert result.report["accesses"][0]["kernel_reason"] == kernel_reason


def test_a_tool_the_kernel_cant_be_asked_keeps_the_step_unknown_beside_a_passing_one() -> None:
    step = StepReach(
        "fasten-cover", (socket(), Doubt("hex key", ENVELOPE_MISSING, "it is known by name only"))
    )

    [result] = judged(reply(subject()), (step,))

    assert (result.status.value, result.reason) == ("unknown", ENVELOPE_MISSING)
    assert (
        result.message
        == "fasten-cover's tool path isn't shown to be clear: hex key: it is known by name only"
    )


def test_a_failure_stays_one_whatever_else_is_open() -> None:
    step = StepReach("fasten-cover", (Doubt("hex key", ENVELOPE_MISSING, "name only"), socket()))

    [result] = judged(reply(subject("fail", id="fasten-cover#1")), (step,))

    assert (result.status.value, result.reason) == ("fail", COLLISION)


def test_a_step_nothing_can_be_asked_of_reads_each_doubt_with_its_own_code() -> None:
    step = StepReach("fasten-cover", (Doubt("hex key", UNPLACED, "the walk holds no state"),))

    asked = ask((step,), INSTANCES, GEOMETRY)
    [result] = reach_results(asked, (None, "no tool access of it can be asked"), INSTANCES)

    assert asked.request is None
    assert (result.status.value, result.reason) == ("unknown", UNPLACED)


def test_a_request_that_wasnt_sent_or_got_no_reply_leaves_each_reach_not_run() -> None:
    [result] = judged(None, why="kernel-build123d gave no tool reach: the kernel crashed")

    assert (result.status.value, result.reason) == ("unknown", NOT_RUN)
    assert result.message == (
        "fasten-cover's tool path isn't shown to be clear: socket: kernel-build123d gave no tool reach: the kernel crashed"
    )
    [again] = not_run((STEP,), "the build was cancelled before its tool reaches")
    assert (again.status.value, again.reason) == ("unknown", NOT_RUN)


@pytest.mark.parametrize(
    ("answer", "problem"),
    [
        (subject(base_placement=list(IDENTITY)), "its base is placed other than the request placed it"),
        (
            subject(intervals=[{"from": 0, "to": 30.0, "status": "clear", "obstacles": []}], measured=30.0),
            "its pass is certified over 30 mm, not the requested 50 mm",
        ),
        (
            subject(measured=30.0),
            "its pass measures 30 mm, not the requested 50 mm",
        ),
        (
            subject(intervals=[{"from": 0, "to": 50.0 - 1e-9, "status": "clear", "obstacles": []}]),
            "its pass is certified over 50 mm, not the requested 50 mm",
        ),
        (
            subject(measured=50.0 - 1e-9),
            "its pass measures 50 mm, not the requested 50 mm",
        ),
        (
            subject("fail", collision={"pose": 10.0, "obstacle": "ghost", "overlap_mm3": 1.0}),
            "its collision is with ghost, which is no obstacle of the reach",
        ),
        (
            subject("fail", collision={"pose": 51.0, "obstacle": "bracket", "overlap_mm3": 1.0}),
            "its collision is at 51 mm, past the requested 50 mm",
        ),
    ],
)
def test_a_reply_that_contradicts_the_request_is_never_credited(answer: dict[str, Any], problem: str) -> None:
    [result] = judged(reply(answer))

    assert (result.status.value, result.reason) == ("unknown", REPLY_INCONSISTENT)
    assert result.report["accesses"][0]["problem"] == problem


def test_a_pass_over_a_trace_of_a_tiny_reach_is_never_credited() -> None:
    """PR #1441 review r1, P2: a reach of 1e-6 mm answered as certified over 1e-12 mm is within 1e-6 mm of it, but
    the kernel echoes the requested travel, so only that exact figure is a pass."""
    step = StepReach("fasten-cover", (socket(reach_mm=1e-6),))
    clear = [{"from": 0, "to": 1e-12, "status": "clear", "obstacles": []}]

    [result] = judged(reply(subject(intervals=clear, measured=1e-12)), (step,))
    [exact] = judged(reply(subject(intervals=[{**clear[0], "to": 1e-6}], measured=1e-6)), (step,))

    assert (result.status.value, result.reason) == ("unknown", REPLY_INCONSISTENT)
    assert exact.status.value == "pass"


def test_a_collision_with_the_operated_part_past_the_engaged_pose_fails_the_step() -> None:
    """PR #1441 review r1, P0: the screw the socket drives is an obstacle of its own tool past the engaged pose, so
    the kernel's collision with it is a failure, not a reply that contradicts the request."""
    hit = {"pose": 25.015625, "obstacle": "screw", "overlap_mm3": 0.34}

    [result] = judged(reply(subject("fail", collision=hit, measured=24.984375)))

    assert (result.status.value, result.reason) == ("fail", COLLISION)
    assert result.message == (
        "fasten-cover: socket meets screw 25.0156 mm along its approach (clear to 24.9844 mm)"
    )


def test_a_reach_answered_twice_is_inconsistent() -> None:
    [result] = judged(reply(subject(), subject()))

    assert (result.status.value, result.reason) == ("unknown", REPLY_INCONSISTENT)
    assert "the CAD kernel's answer gives it twice" in result.message


def test_a_reach_the_reply_leaves_out_is_inconsistent() -> None:
    step = StepReach("fasten-cover", (socket(), socket(tool="again")))

    [result] = judged(reply(subject()), (step,))

    assert (result.status.value, result.reason) == ("unknown", REPLY_INCONSISTENT)
    assert (
        result.message
        == "fasten-cover's tool path isn't shown to be clear: again: the CAD kernel's answer has no result for it. Build again"
    )


def test_a_subject_no_reach_of_the_request_is_makes_every_reach_inconsistent() -> None:
    [result] = judged(reply(subject(), subject(id="elsewhere#0")))

    assert (result.status.value, result.reason) == ("unknown", REPLY_INCONSISTENT)
    assert "which wasn't asked" in result.message


def _expected(*operations: dict[str, Any]) -> list[tuple[str, str, str | None]]:
    """The ``assembly.tool_reach`` pairs a build expects of an assembly of ``operations``, as (check, subject, gap)."""
    assembly = AssemblyFile.model_validate(
        {
            "occurrence": {"housing": {"pn": "TST-0101"}, "screw": {"pn": "TST-0104"}},
            "operation": list(operations),
        }
    )
    flow = FlowFile.model_validate({"build": {"checks": ["assembly.tool_reach"]}})
    found = expected_set(CheckRegistry(), Record({}, assembly), flow)
    return [(each.check, each.subject, each.gap) for each in found.pairs if each.check == CHECK]


FASTEN = {
    "id": "fasten",
    "kind": "fasten",
    "part": "TST-0104",
    "into": "TST-0101",
    "direction": [0, 0, -1],
    "acceptance": {"kind": "seated", "features": ["head_face", "cover_top"]},
}


def test_a_build_expects_one_result_for_each_step_with_tool_access_and_none_for_the_rest() -> None:
    reached = {**FASTEN, "tool_access": [{"tool": "socket"}]}
    plain = {**FASTEN, "id": "plain", "tools": ["torque driver"]}
    other = {**FASTEN, "id": "other", "tool_access": [{"tool": "hex key"}, {"tool": "ratchet"}]}

    assert _expected(reached, plain, other) == [
        (CHECK, "fasten", "not_built"),
        (CHECK, "other", "not_built"),
    ]


def test_a_step_id_the_record_repeats_is_ambiguous_and_takes_no_result() -> None:
    reached = {**FASTEN, "tool_access": [{"tool": "socket"}]}

    assert _expected(reached, reached) == [(CHECK, "fasten", "ambiguous")]
