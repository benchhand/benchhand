# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""Planning, measurement and matching together over lamp-fdm: the expected set from the fixture's parts, its
assembly and a flow file, ``outputs_present`` measured over a build tree, and the matched aggregate (design-v8.7 §2, §14 M3.2; C-01;
constitution V). Neither a deferred check nor a pair a list leaves out lets the aggregate pass."""

from __future__ import annotations

from pathlib import Path

import pytest
from benchhand_contracts.models.process.check_result_schema import CheckResult, CheckResultStatus
from benchhand_contracts.models.project.flow_schema import FlowFile
from benchhand_core.checks.expected import CheckRegistry, ExpectedSet, expected_set
from benchhand_core.checks.matching import aggregate, match, passed
from benchhand_core.checks.outputs import core_outputs, outputs_present
from checks_support import build_list, fdm_registry, lamp_flow, lamp_parts, lamp_record

# The checks lamp-fdm's flow lists, or the design applies to every build, that no bead has built yet.
LAMP_DEFERRED = {
    "features_present",
    "no_interference",
    "joint_sweep",
    "drawing.sheet",
    "fea.strength",
    "fea.stiffness",
    "cad.document",
    "save_checks",
    "build_checks",
    "requirements_met",
    "drift_accepted",
    "machine_resolved",
}


def built_tree(root: Path) -> Path:
    for output in core_outputs(lamp_parts()):
        target = root / output.role
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(f"bytes of {output.role}".encode())
    return root


def results(expected: ExpectedSet, root: Path, *, leave: str | None = None) -> list[CheckResult]:
    """A pass for every pair whose check exists or stands in for one, but ``leave``; outputs_present measured."""
    found = [outputs_present(core_outputs(lamp_parts()), root)]
    found.extend(
        passed(pair, "stub pass") for pair in expected.pairs if pair.check not in {"outputs_present", leave}
    )
    return found


def settle(
    registry: CheckRegistry, flow: FlowFile, found: list[CheckResult]
) -> dict[tuple[str, str], CheckResult]:
    matched = match(expected_set(registry, lamp_record(), flow), found)
    return {(each.check, each.subject): each for each in matched.results}


def test_with_every_pair_passing_lamp_fdm_s_flow_aggregates_to_pass(tmp_path: Path) -> None:
    expected = expected_set(fdm_registry(), lamp_record(), lamp_flow())
    settled = settle(fdm_registry(), lamp_flow(), results(expected, built_tree(tmp_path)))
    assert {check for check, _ in settled} >= LAMP_DEFERRED
    assert aggregate(each.status for each in settled.values()) == "pass"


def test_implemented_checks_passing_beside_one_deferred_listed_check_is_not_a_pass(tmp_path: Path) -> None:
    expected = expected_set(fdm_registry(), lamp_record(), lamp_flow())
    settled = settle(
        fdm_registry(), lamp_flow(), results(expected, built_tree(tmp_path), leave="joint_sweep")
    )
    sweep = settled[("joint_sweep", "j-003/high")]
    assert (sweep.status.value, sweep.reason) == ("unknown", "check.not_built")
    assert aggregate(each.status for each in settled.values()) == "not_assessed"


def test_lamp_fdm_s_flow_without_joint_sweep_still_reads_the_sweep_unknown_and_does_not_pass(
    tmp_path: Path,
) -> None:
    flow = lamp_flow(leave="joint_sweep")
    expected = expected_set(fdm_registry(), lamp_record(), flow)
    settled = settle(fdm_registry(), flow, results(expected, built_tree(tmp_path)))
    sweep = settled[("joint_sweep", "j-003/low")]
    assert (sweep.status.value, sweep.reason) == ("unknown", "check.excluded")
    assert aggregate(each.status for each in settled.values()) == "not_assessed"


def test_cad_document_is_expected_once_per_build_even_when_no_list_names_it(tmp_path: Path) -> None:
    flow = build_list("readback", "mass_target", "fdm.*")
    expected = expected_set(fdm_registry(), lamp_record(), flow)
    settled = settle(fdm_registry(), flow, results(expected, built_tree(tmp_path), leave="cad.document"))
    document = settled[("cad.document", "project")]
    assert (document.status.value, document.reason) == ("unknown", "check.excluded")
    assert aggregate(each.status for each in settled.values()) == "not_assessed"


def test_a_part_whose_process_has_no_plugin_keeps_the_aggregate_from_passing(tmp_path: Path) -> None:
    expected = expected_set(CheckRegistry(), lamp_record(), lamp_flow())
    found = [each for each in results(expected, built_tree(tmp_path)) if each.check != "fdm"]
    settled = settle(CheckRegistry(), lamp_flow(), found)
    assert [(key, each.reason) for key, each in settled.items() if each.check == "fdm"] == [
        (("fdm", "LMP-0001"), "process.unsupported"),
        (("fdm", "LMP-0004"), "process.unsupported"),
    ]
    assert aggregate(each.status for each in settled.values()) == "not_assessed"


@pytest.mark.parametrize("release", [(), ("outputs_present.*",)], ids=["empty", "a wildcard of the bare id"])
def test_a_complete_build_tree_s_passing_outputs_present_is_excluded_when_the_release_list_does_not_name_it(
    tmp_path: Path, release: tuple[str, ...]
) -> None:
    flow = build_list("readback", "mass_target", "fdm.*", release=release)
    measured = outputs_present(core_outputs(lamp_parts()), built_tree(tmp_path))
    assert measured.status is CheckResultStatus.pass_
    settled = settle(fdm_registry(), flow, [measured])
    outputs = settled[("outputs_present", "project")]
    assert (outputs.status.value, outputs.reason) == ("unknown", "check.excluded")
