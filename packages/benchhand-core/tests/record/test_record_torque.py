# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""Torque paths (FR-019), ported from the prototype's oracle `reference/skills/cad-record/tests/
test_design_rules.py:127-202`, on a copy of the migrated lamp-arm record.

The prototype's one code, `retention.torque_path`, is split into the three codes of the data model; a finding's
oracle location `assembly.yaml#/joints/J-001` is its path and the joint's index in the pointer. The decision case
at `:198` is `test_torque_and_retainer_decisions_exist` in test_record_retention.py.

The lamp's joints: J-001 (LMP-0001 to LMP-0002), J-002 (to LMP-0003) and J-003 (to LMP-0004) are revolutes, all
declared `none`. LMP-0002 carries fixed J-004 and J-005, which carry the rings J-010 and J-011. LMP-0004 carries
J-008 and J-009; LMP-0003 carries J-006, which carries J-012.
"""

from __future__ import annotations

from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest
import yaml
from benchhand_core.record.finding import Finding, Severity
from benchhand_core.record.rules.torque import CHECK
from benchhand_core.record.validate import validate

ASSEMBLY = "design/assembly.yaml"
TORQUE = "assembly.torque"
UNDECLARED = "assembly.torque_undeclared"


def edit(root: Path, path: str, change: Callable[[Any], None]) -> None:
    file = root / "design" / path
    document = yaml.safe_load(file.read_text(encoding="utf-8"))
    change(document)
    file.write_text(yaml.safe_dump(document, sort_keys=False, allow_unicode=True), encoding="utf-8")


def stage(root: Path, name: str) -> None:
    edit(root, "product.yaml", lambda product: product["flow"].update(stage=name))


def joint(root: Path, joint_id: str, **fields: Any) -> None:
    def change(assembly: dict[str, Any]) -> None:
        target = next(item for item in assembly["joints"] if item["id"] == joint_id)
        for key, value in fields.items():
            if value is None:
                target.pop(key, None)
            else:
                target[key] = value

    edit(root, "assembly.yaml", change)


def blocking(findings: list[Finding]) -> list[Finding]:
    return [finding for finding in findings if finding.severity is Severity.error]


def torque_findings(root: Path) -> list[Finding]:
    return [item for item in validate(root) if item.code.startswith(TORQUE)]


def joints_reported(findings: list[Finding]) -> list[str]:
    """The joint ids of `findings`, in report order."""
    return [str(item.subject) for item in findings]


def test_the_lamp_example_declares_every_torque(lamp_arm: Path) -> None:
    stage(lamp_arm, "parts")
    assert torque_findings(lamp_arm) == []


def test_an_undeclared_revolute_and_the_fixed_joints_on_its_child_are_reported_in_one_run(
    lamp_arm: Path,
) -> None:
    for joint_id in ("J-001", "J-003"):
        joint(lamp_arm, joint_id, torque=None)
    assert torque_findings(lamp_arm) == [], "not reported before stage parts"
    stage(lamp_arm, "parts")
    found = torque_findings(lamp_arm)
    # J-001 and J-003 themselves, the lower link's J-004, J-005, J-010 and J-011, and the head's J-008 and J-009.
    # J-002 is declared none, so the upper link's J-006 and J-012 stay quiet.
    assert {(item.pointer, item.subject) for item in found} == {
        ("/joints/0", "J-001"),
        ("/joints/2", "J-003"),
        ("/joints/3", "J-004"),
        ("/joints/4", "J-005"),
        ("/joints/7", "J-008"),
        ("/joints/8", "J-009"),
        ("/joints/9", "J-010"),
        ("/joints/10", "J-011"),
    }
    assert {(item.code, item.path, item.severity) for item in found} == {
        (UNDECLARED, ASSEMBLY, Severity.error)
    }
    by_joint = {item.subject: item.message for item in found}
    assert "J-001 turns LMP-0002 but declares no torque" in by_joint["J-001"]
    assert "J-004 is fixed inside a drive train but declares no torque" in by_joint["J-004"]


def test_an_undeclared_revolute_gives_one_finding_and_seeds_the_walk(lamp_arm: Path) -> None:
    stage(lamp_arm, "parts")
    joint(lamp_arm, "J-001", torque=None)
    found = torque_findings(lamp_arm)
    assert joints_reported(found) == ["J-001", "J-004", "J-005", "J-010", "J-011"]
    assert [item.code for item in found] == [UNDECLARED] * 5


def test_an_uncoupled_drive_shaft_flags_every_undeclared_fixed_joint_on_it(lamp_arm: Path) -> None:
    stage(lamp_arm, "parts")
    joint(lamp_arm, "J-001", torque="transmitted")
    found = torque_findings(lamp_arm)
    # J-001's child, the lower link, holds J-004 and J-005 and their rings J-010 and J-011. J-002 (torque: none)
    # starts no drive train, and the revolute itself needs no torque_path.
    assert joints_reported(found) == ["J-004", "J-005", "J-010", "J-011"]
    assert all(item.severity is Severity.error for item in found)


def test_a_revolute_declared_none_seeds_no_drive_train(lamp_arm: Path) -> None:
    stage(lamp_arm, "parts")
    joint(lamp_arm, "J-004", torque=None)
    assert torque_findings(lamp_arm) == [], "J-004 is on the lower link, whose revolute J-001 is none"


def test_a_revolute_declared_transmitted_starts_a_drive_train(lamp_arm: Path) -> None:
    stage(lamp_arm, "parts")
    joint(lamp_arm, "J-003", torque="transmitted", torque_path={"type": "clamp"})
    assert joints_reported(torque_findings(lamp_arm)) == ["J-008", "J-009"]


def test_the_engine_crank_reports_its_web_and_flywheel_on_the_first_run(lamp_arm: Path) -> None:
    """The crank J-001 (block to web set) with a shaft J-004 and a flywheel J-005 fixed to the web set, none with a
    torque or torque path; the block's own fixed joint J-007 does not rotate."""
    stage(lamp_arm, "parts")
    edit(
        lamp_arm,
        "assembly.yaml",
        lambda assembly: assembly.update(
            joints=[item for item in assembly["joints"] if item["id"] in ("J-001", "J-004", "J-005", "J-007")]
        ),
    )
    joint(lamp_arm, "J-001", torque=None)
    assert [(item.code, item.pointer) for item in torque_findings(lamp_arm)] == [
        (UNDECLARED, "/joints/0"),
        (UNDECLARED, "/joints/1"),
        (UNDECLARED, "/joints/2"),
    ]


@pytest.mark.parametrize(
    ("fields", "code", "pointer", "why"),
    [
        ({"torque": "transmitted"}, "assembly.torque_path_missing", "/joints/3", "without a `torque_path`"),
        (
            {"torque": "transmitted", "torque_path": {"type": "set_screw"}},
            "assembly.torque_path_part",
            "/joints/3/torque_path",
            "needs `parts`",
        ),
        (
            {"torque": "transmitted", "torque_path": {"type": "key", "parts": ["@no-key"]}},
            "assembly.torque_path_part",
            "/joints/3/torque_path",
            "@no-key do not resolve",
        ),
    ],
)
def test_a_transmitting_fixed_joint_names_its_torque_path(
    lamp_arm: Path, fields: dict[str, Any], code: str, pointer: str, why: str
) -> None:
    stage(lamp_arm, "parts")
    joint(lamp_arm, "J-001", torque="transmitted")
    for joint_id in ("J-005", "J-010", "J-011"):
        joint(lamp_arm, joint_id, torque="none")
    joint(lamp_arm, "J-004", **fields)
    found = torque_findings(lamp_arm)
    assert [(item.code, item.pointer, item.subject) for item in found] == [(code, pointer, "J-004")]
    assert why in found[0].message


@pytest.mark.parametrize(
    "fields",
    [
        {"torque": "transmitted", "torque_path": {"type": "press_fit", "decision": "DR-004"}},
        {"torque": "transmitted", "torque_path": {"type": "pin", "parts": ["LMP-0005"]}},
        {"torque": "none", "torque_path": None},
    ],
)
def test_a_declared_torque_path_is_accepted(lamp_arm: Path, fields: dict[str, Any]) -> None:
    stage(lamp_arm, "parts")
    joint(lamp_arm, "J-001", torque="transmitted")
    for joint_id in ("J-005", "J-010", "J-011"):
        joint(lamp_arm, joint_id, torque="none")
    joint(lamp_arm, "J-004", **fields)
    assert torque_findings(lamp_arm) == []


def test_a_loop_of_fixed_joints_ends_and_reports_each_joint_once(lamp_arm: Path) -> None:
    stage(lamp_arm, "parts")
    joint(lamp_arm, "J-001", torque="transmitted")
    joint(lamp_arm, "J-010", parent="@ring-base", child="LMP-0002", torque=None)
    joint(lamp_arm, "J-004", child="@ring-base")
    found = torque_findings(lamp_arm)
    assert joints_reported(found) == ["J-004", "J-005", "J-010", "J-011"]


def test_a_joint_whose_end_does_not_resolve_gets_no_torque_finding(lamp_arm: Path) -> None:
    stage(lamp_arm, "parts")
    joint(lamp_arm, "J-001", torque=None)
    joint(lamp_arm, "J-004", child="LMP-0099")
    findings = validate(lamp_arm)
    reference = [item for item in findings if item.code == "assembly.joint_reference"]
    assert [item.pointer for item in reference] == ["/joints/3/child"]
    # J-004 is skipped, so the ring J-010 on its child is never reached; J-005 and its ring J-011 still are.
    assert joints_reported([item for item in findings if item.code.startswith(TORQUE)]) == [
        "J-001",
        "J-005",
        "J-011",
    ]


@pytest.mark.parametrize(
    "fields",
    [
        {"torque": "sometimes"},
        {"torque": "transmitted", "torque_path": "key"},
        {"torque": "transmitted", "torque_path": {"type": "bolt"}},
        {"torque": "transmitted", "torque_path": {"type": "key", "parts": []}},
    ],
)
def test_a_malformed_torque_is_the_readers_schema_finding_and_the_rule_stays_silent(
    lamp_arm: Path, fields: dict[str, Any]
) -> None:
    stage(lamp_arm, "parts")
    joint(lamp_arm, "J-004", **fields)
    findings = validate(lamp_arm)
    assert [item for item in findings if item.code.startswith(TORQUE)] == []
    assert {(item.code, item.path) for item in blocking(findings)} == {("record.schema", ASSEMBLY)}


def test_an_unreadable_product_names_the_torque_check_as_skipped(lamp_arm: Path) -> None:
    joint(lamp_arm, "J-001", torque=None)
    (lamp_arm / "design/product.yaml").write_text("flow: [\n", encoding="utf-8")
    findings = validate(lamp_arm)
    assert [item for item in findings if item.code.startswith(TORQUE)] == []
    skipped = [
        item for item in findings if item.code == "record.check_skipped" and item.message.startswith(CHECK)
    ]
    assert [(item.path, item.severity) for item in skipped] == [("design/product.yaml", Severity.info)]
