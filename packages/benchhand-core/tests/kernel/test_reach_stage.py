# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""How the host accounts for a ``kernel/inspect`` ``tool_reach`` reply (design-v8.8 §14 M6.7b; bead bhn-bn3w.9.21).

The kernel's hook coverage is ``pass`` only when every reach is certified or failed. A reach it couldn't bound makes the
coverage ``unknown``, and its subject still says which reach and why: the host keeps that output and judges each reach,
where any other inspection's ``unknown`` coverage is no output."""

from __future__ import annotations

from typing import Any

from benchhand_core.kernel.mount_stage import mount_of
from benchhand_core.kernel.reach_stage import reach_of
from benchhand_core.providers.calls import HookOutcome

KERNEL = {"name": "build123d", "version": "0.13.0"}
UNBOUNDED = {
    "id": "fasten#0",
    "base_placement": [1.0, 0.0, 0.0, 0.0, 0.0, 1.0, 0.0, 0.0, 0.0, 0.0, 1.0, 0.0, 0.0, 0.0, 0.0, 1.0],
    "envelope_mm": {"min": [0.0, 0.0, 0.0], "max": [1.0, 1.0, 1.0]},
    "samples": 9,
    "intervals": [{"from": 0, "to": 3.0, "status": "unbounded", "obstacles": ["cover"]}],
    "status": "unknown",
    "reason": "reach.clearance_unbounded",
}


def _outcome(coverage: str, *subjects: dict[str, Any], reason: str | None = None) -> HookOutcome:
    values = {"reaches": list(subjects), "obstacle_sets": 1, "samples": 9, "budget": 20000}
    output = {"operation": "tool_reach", "kernel": KERNEL, "values": values}
    return HookOutcome(coverage, reason, {"coverage": coverage, "output": output})


def test_a_reply_whose_coverage_is_unknown_keeps_its_subjects_to_be_judged_one_by_one() -> None:
    found = reach_of("kernel-build123d", _outcome("unknown", UNBOUNDED, reason="1 reach left unknown"))

    assert found.finding is None
    assert found.output is not None
    [only] = found.output.values.reaches
    assert (only.id, only.model_dump(mode="json")["reason"]) == ("fasten#0", "reach.clearance_unbounded")


def test_a_reply_that_breaks_its_contract_gives_no_output_whatever_its_coverage() -> None:
    broken = {**UNBOUNDED, "status": "pass"}

    found = reach_of("kernel-build123d", _outcome("pass", broken))

    assert found.output is None
    assert found.finding is not None
    assert (
        found.finding.message
        == "the kernel/inspect reply of kernel-build123d has no tool_reach output its contract accepts"
    )


def test_another_inspection_whose_coverage_is_unknown_is_still_no_output() -> None:
    outcome = HookOutcome(
        "unknown",
        "no mount measured",
        {
            "coverage": "unknown",
            "output": {"operation": "mount_distance", "kernel": KERNEL, "values": {"mounts": []}},
        },
    )

    found = mount_of("kernel-build123d", outcome)

    assert found.output is None
    assert found.finding is not None
