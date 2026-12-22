# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The planned core outputs and ``outputs_present`` over a build tree (design-v8.7 §2 Required outputs, §14 M3.2).
Ports the made-part cases of flow/test_record_reconcile.py: every output present is complete, a missing one is not."""

from __future__ import annotations

from pathlib import Path

from benchhand_core.checks.outputs import PlannedOutput, core_outputs, outputs_present
from checks_support import lamp_parts

LAMP_ROLES = [
    "step/LMP-0001.step",
    "step/LMP-0004.step",
    "step/product.step",
    "viewer/index.html",
    "viewer/product.glb",
    "report/report.json",
    "report/index.html",
    "report/report.pdf",
    "env/lock.txt",
]


def tree(root: Path, plan: tuple[PlannedOutput, ...]) -> Path:
    for output in plan:
        target = root / output.role
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(f"bytes of {output.role}".encode())
    return root


def test_the_plan_holds_a_step_per_made_part_and_the_products_files() -> None:
    plan = core_outputs(lamp_parts())
    assert [output.role for output in plan] == LAMP_ROLES
    assert [(output.role, output.subject) for output in plan[:3]] == [
        ("step/LMP-0001.step", "LMP-0001"),
        ("step/LMP-0004.step", "LMP-0004"),
        ("step/product.step", "project"),
    ]


def test_a_build_with_every_planned_output_passes_and_records_each_sha256_and_size(tmp_path: Path) -> None:
    plan = core_outputs(lamp_parts())
    checked = outputs_present(plan, tree(tmp_path, plan))
    assert (
        checked.milestone.value,
        checked.check,
        checked.subject,
        checked.status.value,
        checked.reason,
    ) == (
        "release",
        "outputs_present",
        "project",
        "pass",
        None,
    )
    assert checked.report is not None
    first = checked.report["outputs"][0]
    assert first == {
        "role": "step/LMP-0001.step",
        "subject": "LMP-0001",
        "sha256": "e391d634d7ad01f9f8a3c8f47d679caeafb9bef230106665a8de371a3425554e",
        "size": 27,
    }


def test_a_build_whose_step_for_one_part_is_removed_fails_outputs_present_with_output_missing(
    tmp_path: Path,
) -> None:
    plan = core_outputs(lamp_parts())
    root = tree(tmp_path, plan)
    (root / "step" / "LMP-0004.step").unlink()
    checked = outputs_present(plan, root)
    assert (checked.check, checked.subject, checked.status.value, checked.reason) == (
        "outputs_present",
        "project",
        "fail",
        "output.missing",
    )
    assert checked.report == {"missing": ["step/LMP-0004.step"]}


def test_an_empty_file_and_a_folder_in_place_of_a_file_are_not_bytes(tmp_path: Path) -> None:
    plan = core_outputs(lamp_parts())
    root = tree(tmp_path, plan)
    (root / "report" / "report.pdf").write_bytes(b"")
    (root / "env" / "lock.txt").unlink()
    (root / "env" / "lock.txt").mkdir()
    checked = outputs_present(plan, root)
    assert checked.reason == "output.missing"
    assert checked.report == {"missing": ["report/report.pdf", "env/lock.txt"]}
