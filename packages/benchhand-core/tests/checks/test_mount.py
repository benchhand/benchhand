# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The ``mount`` result of a fixed joint from the kernel's exact distances (design-v8.7 §2 Assembly operations, §14
M4.22a; O28). The distances are literal values of the kernel's ``mount_distance`` reply: the kernel suite
(``providers/kernel/tests/kernel/test_mount_distance.py``) proves the reply itself."""

from __future__ import annotations

import math
from pathlib import Path
from typing import Any

import pytest
from benchhand_contracts.models.process.check_result_schema import CheckResultStatus
from benchhand_contracts.models.provider.protocol_schema import KernelMountDistanceInput, KernelMountMeasure
from benchhand_core.checks.mount import (
    OFF_CONTACT,
    TOLERANCE_MM,
    UNMEASURED,
    Mount,
    mount_input,
    mount_results,
    mounts_of,
)
from benchhand_core.kernel.scene import Built, load_scene
from benchhand_core.project.assembly import load_assembly

LAMP = Path(__file__).resolve().parents[3].parent / "tests" / "fixtures" / "lamp-fdm"
POINT = (3.935, 0.0, 21.5)
MOUNT = Mount("j-007", "base", "base-bushing", POINT)
SCENE = load_scene(LAMP, "lamp-fdm")
assert isinstance(SCENE, Built)
INSTANCES = SCENE.instances


def measure(parent_mm: float, child_mm: float, **more: Any) -> KernelMountMeasure:
    """The kernel's row for ``j-007``, with ``parent_mm`` and ``child_mm`` as the distances of the point."""
    row = {
        "joint": "j-007",
        "world_mm": list(POINT),
        "parent": {"occurrence": "base", "pn": "LMP-0001", "distance_mm": parent_mm},
        "child": {"occurrence": "base-bushing", "pn": "LMP-0008", "distance_mm": child_mm},
    }
    return KernelMountMeasure.model_validate({**row, **more})


def judged(row: KernelMountMeasure | None) -> Any:
    (result,) = mount_results([MOUNT], [] if row is None else [row], INSTANCES)
    return result


def test_a_point_on_both_solids_passes() -> None:
    result = judged(measure(0.0, 0.0))
    assert (result.check, result.subject, result.status, result.reason) == (
        "mount",
        "j-007",
        CheckResultStatus.pass_,
        None,
    )
    assert result.message == (
        "j-007: the mount point lies on LMP-0001 (0 mm) and LMP-0008 (0 mm), within 0.01 mm."
    )
    assert result.measured is None
    assert result.report == {
        "joint": "j-007",
        "point_mm": [3.935, 0.0, 21.5],
        "tolerance_mm": 0.01,
        "world_mm": [3.935, 0.0, 21.5],
        "parent": {"occurrence": "base", "pn": "LMP-0001", "distance_mm": 0.0},
        "child": {"occurrence": "base-bushing", "pn": "LMP-0008", "distance_mm": 0.0},
    }


def test_a_point_exactly_the_tolerance_away_is_within_it() -> None:
    assert TOLERANCE_MM == 0.01
    assert judged(measure(0.01, 0.01)).status is CheckResultStatus.pass_


def test_a_point_a_hair_past_the_tolerance_on_the_parent_fails_naming_the_parent_only() -> None:
    result = judged(measure(math.nextafter(0.01, 1.0), 0.0))
    assert (result.status, result.reason) == (CheckResultStatus.fail, OFF_CONTACT)
    assert result.report is not None
    assert result.report["missed"] == ["LMP-0001"]
    assert result.message == (
        "j-007: the mount point misses LMP-0001 by 0.01 mm, where 0.01 mm puts it on a part."
    )


def test_a_point_moved_0_1_mm_off_the_seat_fails_naming_each_part_it_misses() -> None:
    result = judged(measure(0.1, 0.1))
    assert (result.status, result.reason) == (CheckResultStatus.fail, OFF_CONTACT)
    assert result.report is not None
    assert result.report["missed"] == ["LMP-0001", "LMP-0008"]
    assert "LMP-0001 by 0.1 mm; LMP-0008 by 0.1 mm" in result.message


def test_a_miss_of_the_child_alone_names_the_child() -> None:
    result = judged(measure(0.0, 1.0))
    assert result.status is CheckResultStatus.fail
    assert result.report is not None
    assert result.report["missed"] == ["LMP-0008"]


@pytest.mark.parametrize(
    "row",
    [
        None,
        measure(0.0, 0.0, joint="j-008"),
        measure(0.0, 0.0, parent={"occurrence": "base", "pn": "LMP-0003", "distance_mm": 0.0}),
        measure(0.0, 0.0, child={"occurrence": "head", "pn": "LMP-0008", "distance_mm": 0.0}),
        measure(math.inf, 0.0),
    ],
    ids=["no row", "another joint", "another part", "another occurrence", "infinite"],
)
def test_a_mount_the_reply_doesnt_measure_is_unknown_never_a_pass(row: KernelMountMeasure | None) -> None:
    result = judged(row)
    assert (result.status, result.reason) == (CheckResultStatus.unknown, UNMEASURED)
    assert "isn't measured" in result.message


def test_a_joint_the_reply_measures_twice_is_unknown_never_the_last_row() -> None:
    """Two rows for one joint: the second would pass, and the first fails. Neither is the one to trust."""
    rows = [measure(1.0, 0.0), measure(0.0, 0.0)]
    for ordered in (rows, rows[::-1]):
        (result,) = mount_results([MOUNT], ordered, INSTANCES)
        assert (result.status, result.reason) == (CheckResultStatus.unknown, UNMEASURED)
        assert "measures it twice" in result.message


def test_a_row_of_another_point_is_unknown_though_its_joint_and_distances_match() -> None:
    row = measure(0.0, 0.0, world_mm=[3.935, 0.0, 22.5])
    (result,) = mount_results([MOUNT], [row], INSTANCES)
    assert (result.status, result.reason) == (CheckResultStatus.unknown, UNMEASURED)
    assert "another point" in result.message


def test_a_row_whose_world_point_is_the_mount_point_to_rounding_is_read() -> None:
    row = measure(0.0, 0.0, world_mm=[3.935 + 1e-9, 0.0, 21.5])
    assert judged(row).status is CheckResultStatus.pass_


def test_each_mount_gets_its_own_result_in_order() -> None:
    other = Mount("j-008", "head", "head-bushing", (360.0, 0.0, 40.0))
    row = measure(0.0, 0.0)
    results = mount_results([other, MOUNT], [row], INSTANCES)
    assert [(each.subject, each.status) for each in results] == [
        ("j-008", CheckResultStatus.unknown),
        ("j-007", CheckResultStatus.pass_),
    ]


def test_the_mounts_of_a_record_are_those_of_fixed_joints_that_declare_a_point(tmp_path: Path) -> None:
    """j-007 declares one. j-003 is revolute, and its mount is the save check's ``joint.mount_not_fixed``. j-008 is
    fixed with a mount that has no point, the save check's ``joint.mount_point_missing``. j-009 declares none."""
    text = (LAMP / "assembly.toml").read_text(encoding="utf-8")
    edits = {
        'child = "base-bushing"\n': 'child = "base-bushing"\nmount = { point = [3.935, 0, 21.5] }\n',
        'child = "head"\n': 'child = "head"\nmount = { point = [0, 0, 0] }\n',
        'child = "head-bushing"\n': 'child = "head-bushing"\nmount = {}\n',
    }
    for old, new in edits.items():
        assert old in text
        text = text.replace(old, new, 1)
    (tmp_path / "assembly.toml").write_text(text, encoding="utf-8")
    loaded = load_assembly(tmp_path)
    assert loaded.model is not None, loaded.findings
    assert mounts_of(loaded.model.joint) == [MOUNT]
    assert mounts_of(None) == []


def test_a_record_with_no_mount_has_no_mounts() -> None:
    loaded = load_assembly(LAMP)
    assert loaded.model is not None
    assert mounts_of(loaded.model.joint) == []


def test_the_request_names_the_mounts_sides_once_and_validates_against_the_contract() -> None:
    request = mount_input([MOUNT], INSTANCES, [])
    assert request is not None
    assert request["occurrences"] == [
        {"occurrence": "base", "pn": "LMP-0001", "placement": list(INSTANCES[0].placement)},
        {"occurrence": "base-bushing", "pn": "LMP-0008", "placement": list(INSTANCES[1].placement)},
    ]
    assert request["mounts"] == [
        {"joint": "j-007", "parent": "base", "child": "base-bushing", "point": [3.935, 0.0, 21.5]}
    ]
    geometry = [
        {
            "pn": pn,
            "step": {"path": f"/work/{pn}.step", "sha256": "a" * 64},
            "glb": {"path": f"/work/{pn}.glb", "sha256": "b" * 64},
            "source": "built",
        }
        for pn in ("LMP-0001", "LMP-0008")
    ]
    full = mount_input([MOUNT], INSTANCES, geometry)
    assert full is not None
    assert KernelMountDistanceInput.model_validate(full).mounts[0].joint == "j-007"


def test_a_mount_whose_side_is_not_in_the_scene_is_not_asked_and_reads_unknown() -> None:
    lost = Mount("j-009", "head", "nowhere", (0.0, 0.0, 0.0))
    assert mount_input([lost], INSTANCES, []) is None
    request = mount_input([lost, MOUNT], INSTANCES, [])
    assert request is not None
    assert [each["joint"] for each in request["mounts"]] == ["j-007"]
    (result,) = mount_results([lost], [], INSTANCES)
    assert (result.status, result.reason) == (CheckResultStatus.unknown, UNMEASURED)
