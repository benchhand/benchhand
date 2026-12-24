# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The dry run on a bench unit whose install the conversion keys but can't make valid (bead bhn-9avse, the px53.3
gate's G2): a `place` of the unit that cites an interface without the unit's base (`assembly.place_interface_end`),
and a joining step of the unit with no joint whose child is the base (`assembly.sub_build_joint_end`). Each is a
typed hand-edit refusal, and a unit install the validator accepts passes. The project is the lamp-arm prototype
record with its arm built apart on the bench, as the lamp-arm record of `test_record_validate.py` US4 does."""

from __future__ import annotations

import json
import shutil
from collections.abc import Callable
from pathlib import Path
from typing import Any

import yaml
from benchhand_core.record.migrate import MigrationStatus, migrate

from .conftest import LAMP_ARM_HW

UNIT_MEMBERS = (
    "heat_set_head_bushing",
    "heat_set_socket_insert",
    "press_elbow_pin",
    "ring_elbow",
    "press_head_pin",
    "ring_head",
)
ARM_STEP = "install_arm"
MOUNT = {"direction": [0, 0, -1], "acceptance": {"kind": "engaged", "features": ["base_pin"]}}
PLACE = {"id": ARM_STEP, "kind": "place", "part": "LMP-0002", "into": "LMP-0001", **MOUNT}
FASTEN = {
    "id": ARM_STEP,
    "kind": "fasten",
    "part": "LMP-0002",
    "into": "LMP-0001",
    "direction": [0, 0, -1],
    "acceptance": {"kind": "torqued", "features": ["screw_head"]},
}
RETAINED = ["press_base_pin"]


def _edit(root: Path, name: str, change: Callable[[Any], None]) -> None:
    file = root / "hw" / name
    document = yaml.safe_load(file.read_text(encoding="utf-8"))
    change(document)
    # a value used twice is written out in full: the conversion refuses a file with a YAML alias
    file.write_text(
        yaml.safe_dump(json.loads(json.dumps(document)), sort_keys=False, allow_unicode=True),
        encoding="utf-8",
    )


def _unit_project(tmp_path: Path, install: dict[str, Any]) -> Path:
    """The lamp-arm prototype record with the arm built on the bench (no sub_build anywhere, as the prototype wrote
    it) and installed onto the base plate by `install`."""
    root = tmp_path / "project"
    shutil.copytree(LAMP_ARM_HW, root / "hw")

    def operations(assembly: dict[str, Any]) -> None:
        steps = {step["id"]: step for step in assembly["operations"]}
        arm = [
            {"id": "bench_arm", "kind": "bench", "part": "LMP-0002"},
            *(
                {**MOUNT, "id": i, "kind": "place", "part": p, "into": into, "retained_by": [r]}
                for i, p, into, r in (
                    ("place_upper_link", "LMP-0003", "LMP-0002", "press_elbow_pin"),
                    ("place_head", "LMP-0004", "LMP-0003", "press_head_pin"),
                )
            ),
            *(steps[ident] for ident in UNIT_MEMBERS),
        ]
        main = [steps["heat_set_base_bushing"], install, steps["press_base_pin"], steps["ring_base"]]
        assembly["operations"] = [*arm, *main]
        base_sub, arm_sub = assembly["subassemblies"]
        base_sub["parts"].append("LMP-0005")
        base_sub["occurrences"] = ["@ring-base"]
        arm_sub["parts"].remove("LMP-0005")
        arm_sub["occurrences"].remove("@ring-base")

    _edit(root, "assembly.yaml", operations)
    return root


def _interface(ident: str, from_: str, to: str) -> Callable[[Any], None]:
    entry = {"id": ident, "from": from_, "to": to, "type": "mounting", "description": "Synthetic"}
    return lambda document: document["interfaces"].append(entry)


def _refusals(root: Path) -> list[tuple[str, str | None, str | None]]:
    result = migrate(root)
    return [(f.code, f.pointer, f.subject) for f in result.refusals if f.code.startswith("migrate.")]


def test_a_unit_place_with_no_interface_migrates_clean(tmp_path: Path) -> None:
    root = _unit_project(tmp_path, {**PLACE, "retained_by": RETAINED})
    result = migrate(root)
    assert (result.status, result.refusals) == (MigrationStatus.ready, ())


def test_a_unit_place_citing_an_interface_at_the_base_migrates_clean(tmp_path: Path) -> None:
    root = _unit_project(tmp_path, {**PLACE, "retained_by": RETAINED, "interface": "IF-901"})
    _edit(root, "interfaces.yaml", _interface("IF-901", "LMP-0001", "LMP-0002"))
    result = migrate(root)
    assert (result.status, result.refusals) == (MigrationStatus.ready, ())


def test_a_unit_place_citing_an_interface_without_the_base_is_a_typed_hand_edit_refusal(
    tmp_path: Path,
) -> None:
    root = _unit_project(tmp_path, {**PLACE, "retained_by": RETAINED, "interface": "IF-901"})
    _edit(root, "interfaces.yaml", _interface("IF-901", "LMP-0001", "LMP-0006"))
    result = migrate(root)
    assert result.status == MigrationStatus.refused
    [refusal] = [f for f in result.refusals if f.code.startswith("migrate.")]
    assert (refusal.code, refusal.path, refusal.pointer, refusal.subject) == (
        "migrate.place_interface_end",
        "hw/assembly.yaml",
        "/operations/10",
        ARM_STEP,
    )
    assert refusal.message == (
        "the interface that the place step install_arm cites has neither end at the placed part; for a unit, "
        "the placed part is its base, the occurrence that the unit's bench step names"
    )
    assert (refusal.action or "").startswith(
        "Cite an interface with the placed occurrence at one end (for a unit, its base)"
    )
    assert [f.code for f in result.remaining] == ["assembly.place_interface_end"]


def test_the_interface_refusal_clears_when_the_interface_ends_are_corrected(tmp_path: Path) -> None:
    root = _unit_project(tmp_path, {**PLACE, "retained_by": RETAINED, "interface": "IF-901"})
    _edit(root, "interfaces.yaml", _interface("IF-901", "LMP-0001", "LMP-0006"))
    assert _refusals(root) == [("migrate.place_interface_end", "/operations/10", ARM_STEP)]
    _edit(root, "interfaces.yaml", lambda d: d["interfaces"][-1].update(to="LMP-0002"))
    assert _refusals(root) == []


def test_a_joining_install_with_no_verify_joint_is_a_typed_hand_edit_refusal(tmp_path: Path) -> None:
    root = _unit_project(tmp_path, dict(FASTEN))
    result = migrate(root)
    assert result.status == MigrationStatus.refused
    [refusal] = [f for f in result.refusals if f.code.startswith("migrate.")]
    assert (refusal.code, refusal.path, refusal.pointer, refusal.subject) == (
        "migrate.sub_build_joint_end",
        "hw/assembly.yaml",
        "/operations/10",
        ARM_STEP,
    )
    assert refusal.message == (
        "the step install_arm joins a unit, and its verify_joint names no joint of the record whose child is "
        "the unit's base, the occurrence that the unit's bench step names"
    )
    assert (refusal.action or "").startswith(
        "Add a joint to the joints of assembly.yaml whose child is the unit's base"
    )
    assert [f.code for f in result.remaining] == ["assembly.sub_build_joint_end"]


def test_a_joining_install_through_a_joint_that_is_not_at_the_base_is_refused(tmp_path: Path) -> None:
    root = _unit_project(
        tmp_path, {**FASTEN, "verify_joint": "J-004"}
    )  # J-004's child is the base pin LMP-0005
    assert _refusals(root) == [("migrate.sub_build_joint_end", "/operations/10", ARM_STEP)]


def test_a_joining_install_through_a_joint_with_a_parent_inside_the_unit_keeps_the_validators_text(
    tmp_path: Path,
) -> None:
    """J-001's child is the base, so the "no base child" advice would send the user back to it: the refusal keeps the
    validator's own text, which names the parent, and its remedy."""
    root = _unit_project(tmp_path, {**FASTEN, "verify_joint": "J-001"})
    _edit(
        root, "assembly.yaml", lambda doc: doc["joints"][0].update(parent="LMP-0003")
    )  # a member of the arm
    result = migrate(root)
    assert result.status == MigrationStatus.refused
    [refusal] = [f for f in result.refusals if f.code.startswith("migrate.")]
    assert (refusal.code, refusal.pointer, refusal.subject) == (
        "migrate.sub_build_joint_end",
        "/operations/10",
        ARM_STEP,
    )
    assert refusal.message == (
        f"the step {ARM_STEP} joins a unit: the joint the step verifies has a member of its own unit as its "
        "receiver end"
    )
    assert refusal.action == (
        "Name as the joint's parent an occurrence outside the unit, on the side that receives it. Edit the joint in "
        "the joints of assembly.yaml. Then migrate again."
    )
    assert "no joint" not in refusal.message
    assert "assembly.sub_build_joint_end" in [f.code for f in result.remaining]


def test_a_joining_install_through_a_joint_whose_child_is_the_base_migrates_clean(tmp_path: Path) -> None:
    root = _unit_project(tmp_path, {**FASTEN, "verify_joint": "J-001"})  # J-001's child is LMP-0002, the base
    result = migrate(root)
    assert (result.status, result.refusals) == (MigrationStatus.ready, ())
