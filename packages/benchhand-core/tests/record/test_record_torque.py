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
from benchhand_core.record.rules import run_limits
from benchhand_core.record.validate import validate

ASSEMBLY = "design/assembly.yaml"
UNDECLARED = "assembly.torque_undeclared"
MISSING = "assembly.torque_path_missing"
PART = "assembly.torque_path_part"
JOINING = "assembly.torque_path_joining"
TORQUE_CODES = (UNDECLARED, MISSING, PART, JOINING)
CHECK = "torque-path check"
SKIPPED = "record.check_skipped"
ERROR = Severity.error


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
    return [item for item in validate(root) if item.code in TORQUE_CODES]


def torque_skips(root: Path) -> list[Finding]:
    return [item for item in validate(root) if item.code == SKIPPED and item.message.startswith(CHECK)]


def summary(findings: list[Finding]) -> list[tuple[str, Severity, str | None]]:
    """(code, severity, subject) of each finding, in report order."""
    return [(item.code, item.severity, item.subject) for item in findings]


def undeclared(*joint_ids: str) -> list[tuple[str, Severity, str | None]]:
    return [(UNDECLARED, ERROR, joint_id) for joint_id in joint_ids]


def test_the_lamp_example_declares_every_torque(lamp_arm: Path) -> None:
    stage(lamp_arm, "parts")
    assert summary(torque_findings(lamp_arm)) == []
    assert summary(blocking(validate(lamp_arm))) == []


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
    assert summary(found) == undeclared(
        "J-001", "J-003", "J-004", "J-005", "J-008", "J-009", "J-010", "J-011"
    )
    assert [(item.path, item.pointer) for item in found] == [
        (ASSEMBLY, f"/joints/{index}") for index in (0, 2, 3, 4, 7, 8, 9, 10)
    ]
    by_joint = {item.subject: item.message for item in found}
    assert "J-001 turns LMP-0002 but declares no torque" in by_joint["J-001"]
    assert "J-004 is fixed inside a drive train but declares no torque" in by_joint["J-004"]


def test_an_undeclared_revolute_gives_one_finding_and_seeds_the_walk(lamp_arm: Path) -> None:
    stage(lamp_arm, "parts")
    joint(lamp_arm, "J-001", torque=None)
    assert summary(torque_findings(lamp_arm)) == undeclared("J-001", "J-004", "J-005", "J-010", "J-011")


def test_an_uncoupled_drive_shaft_flags_every_undeclared_fixed_joint_on_it(lamp_arm: Path) -> None:
    stage(lamp_arm, "parts")
    joint(lamp_arm, "J-001", torque="transmitted")
    # J-001's child, the lower link, holds J-004 and J-005 and their rings J-010 and J-011. J-002 (torque: none)
    # starts no drive train, and the revolute itself needs no torque_path.
    assert summary(torque_findings(lamp_arm)) == undeclared("J-004", "J-005", "J-010", "J-011")


def test_a_revolute_declared_none_seeds_no_drive_train(lamp_arm: Path) -> None:
    stage(lamp_arm, "parts")
    joint(lamp_arm, "J-004", torque=None)
    assert summary(torque_findings(lamp_arm)) == [], (
        "J-004 is on the lower link, whose revolute J-001 is none"
    )


def test_a_revolute_declared_transmitted_starts_a_drive_train(lamp_arm: Path) -> None:
    stage(lamp_arm, "parts")
    joint(lamp_arm, "J-003", torque="transmitted", torque_path={"type": "clamp"})
    assert summary(torque_findings(lamp_arm)) == undeclared("J-008", "J-009")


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
    found = torque_findings(lamp_arm)
    assert summary(found) == undeclared("J-001", "J-004", "J-005")
    assert [item.pointer for item in found] == ["/joints/0", "/joints/1", "/joints/2"]


@pytest.mark.parametrize(
    ("fields", "code", "pointer", "why"),
    [
        ({"torque": "transmitted"}, MISSING, "/joints/3", "without a `torque_path`"),
        (
            {"torque": "transmitted", "torque_path": {"type": "set_screw"}},
            PART,
            "/joints/3/torque_path",
            "needs `parts`",
        ),
        (
            {"torque": "transmitted", "torque_path": {"type": "key", "parts": ["@no-key"]}},
            PART,
            "/joints/3/torque_path",
            '"@no-key" does not resolve to a modelled occurrence',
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
    assert summary(found) == [(code, ERROR, "J-004")]
    assert (found[0].path, found[0].pointer) == (ASSEMBLY, pointer)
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
    assert summary(torque_findings(lamp_arm)) == []


def test_a_part_number_listed_in_two_subassemblies_is_not_one_occurrence(lamp_arm: Path) -> None:
    stage(lamp_arm, "parts")
    joint(lamp_arm, "J-001", torque="transmitted")
    for joint_id in ("J-005", "J-010", "J-011"):
        joint(lamp_arm, joint_id, torque="none")
    joint(lamp_arm, "J-004", torque="transmitted", torque_path={"type": "pin", "parts": ["LMP-0005"]})
    assert summary(torque_findings(lamp_arm)) == [], "one listing resolves"
    edit(
        lamp_arm,
        "assembly.yaml",
        lambda assembly: assembly["subassemblies"][0]["parts"].append("LMP-0005"),
    )
    found = torque_findings(lamp_arm)
    assert summary(found) == [(PART, ERROR, "J-004")]
    assert found[0].message == 'J-004 torque_path: parts "LMP-0005" names more than one occurrence'


def test_an_unresolved_reference_is_quoted_once_within_the_bound(lamp_arm: Path) -> None:
    stage(lamp_arm, "parts")
    joint(lamp_arm, "J-001", torque="transmitted")
    for joint_id in ("J-005", "J-010", "J-011"):
        joint(lamp_arm, joint_id, torque="none")
    long_ref = "@" + "a" * 499
    joint(
        lamp_arm,
        "J-004",
        torque="transmitted",
        torque_path={"type": "key", "parts": [long_ref, "@" + "b" * 499, "LMP-0005"]},
    )
    found = torque_findings(lamp_arm)
    assert summary(found) == [(PART, ERROR, "J-004")]
    assert (
        found[0].message
        == f'J-004 torque_path: parts "@{"a" * 117}… does not resolve to a modelled occurrence (and 1 more)'
    )


def test_a_loop_of_fixed_joints_ends_and_reports_each_joint_once(lamp_arm: Path) -> None:
    stage(lamp_arm, "parts")
    joint(lamp_arm, "J-001", torque="transmitted")
    joint(lamp_arm, "J-010", parent="@ring-base", child="LMP-0002", torque=None)
    joint(lamp_arm, "J-004", child="@ring-base")
    assert summary(torque_findings(lamp_arm)) == undeclared("J-004", "J-005", "J-010", "J-011")


def test_a_joint_whose_end_does_not_resolve_gets_no_torque_finding(lamp_arm: Path) -> None:
    stage(lamp_arm, "parts")
    joint(lamp_arm, "J-001", torque=None)
    joint(lamp_arm, "J-004", child="LMP-0099")
    findings = validate(lamp_arm)
    reference = [item for item in findings if item.code == "assembly.joint_reference"]
    assert summary(reference) == [("assembly.joint_reference", ERROR, None)]
    assert [item.pointer for item in reference] == ["/joints/3/child"]
    # J-004 is skipped, so the ring J-010 on its child is never reached; J-005 and its ring J-011 still are.
    assert summary([item for item in findings if item.code in TORQUE_CODES]) == undeclared(
        "J-001", "J-005", "J-011"
    )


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
    assert summary([item for item in findings if item.code in TORQUE_CODES]) == []
    assert [(item.code, item.severity, item.path) for item in blocking(findings)] == [
        ("record.schema", ERROR, ASSEMBLY)
    ]
    assert summary(torque_skips(lamp_arm)) == [(SKIPPED, Severity.info, None)]
    assert [item.path for item in torque_skips(lamp_arm)] == [ASSEMBLY]


def test_an_unreadable_product_names_the_torque_check_as_skipped(lamp_arm: Path) -> None:
    joint(lamp_arm, "J-001", torque=None)
    (lamp_arm / "design/product.yaml").write_text("flow: [\n", encoding="utf-8")
    assert summary(torque_findings(lamp_arm)) == []
    skipped = torque_skips(lamp_arm)
    assert summary(skipped) == [(SKIPPED, Severity.info, None)]
    assert [item.path for item in skipped] == ["design/product.yaml"]


def test_an_unreadable_assembly_at_parts_gives_one_skip_and_keeps_the_readers_finding(lamp_arm: Path) -> None:
    stage(lamp_arm, "parts")
    (lamp_arm / "design/assembly.yaml").write_text("joints: [\n", encoding="utf-8")
    findings = validate(lamp_arm)
    assert summary([item for item in findings if item.code in TORQUE_CODES]) == []
    assert summary(torque_skips(lamp_arm)) == [(SKIPPED, Severity.info, None)]
    assert [item.path for item in torque_skips(lamp_arm)] == [ASSEMBLY]
    assert [(item.code, item.severity) for item in blocking(findings) if item.path == ASSEMBLY] == [
        ("record.unreadable", ERROR)
    ]


def test_an_unreadable_assembly_before_parts_gives_no_skip(lamp_arm: Path) -> None:
    (lamp_arm / "design/assembly.yaml").write_text("joints: [\n", encoding="utf-8")
    assert torque_skips(lamp_arm) == []


def too_deep(root: Path) -> None:
    """Nest 33 subassemblies, one past the depth limit, so the assembly is refused as too large."""
    chain = [
        {
            "id": f"deep{index}",
            "title": "deep",
            "parts": ["LMP-0001"],
            **({"parent": f"deep{index - 1}"} if index else {}),
        }
        for index in range(33)
    ]
    edit(root, "assembly.yaml", lambda assembly: assembly["subassemblies"].extend(chain))


def test_an_oversize_assembly_at_parts_gives_one_skip_and_no_torque_finding(lamp_arm: Path) -> None:
    stage(lamp_arm, "parts")
    joint(lamp_arm, "J-001", torque=None)
    too_deep(lamp_arm)
    findings = validate(lamp_arm)
    assert summary([item for item in findings if item.code in TORQUE_CODES]) == []
    assert summary(torque_skips(lamp_arm)) == [(SKIPPED, Severity.info, None)]
    assert [item.path for item in torque_skips(lamp_arm)] == [ASSEMBLY]
    assert "past its size budget" in torque_skips(lamp_arm)[0].message


def test_an_oversize_assembly_at_layout_gives_no_skip(lamp_arm: Path) -> None:
    stage(lamp_arm, "layout")
    joint(lamp_arm, "J-001", torque=None)
    too_deep(lamp_arm)
    assert torque_skips(lamp_arm) == []
    assert summary(torque_findings(lamp_arm)) == []


def test_a_refused_inventory_at_parts_gives_one_skip_and_no_torque_finding(lamp_arm: Path) -> None:
    stage(lamp_arm, "parts")
    joint(lamp_arm, "J-001", torque=None)
    edit(
        lamp_arm,
        "assembly.yaml",
        lambda assembly: assembly.setdefault("occurrences", []).append({"id": "stray", "PN": "LMP-0001"}),
    )
    findings = validate(lamp_arm)
    # The stray occurrence belongs to no subassembly, and LMP-0001 now has an explicit occurrence but is also listed
    # under parts: two faults, so the inventory is refused.
    occurrences = [item for item in findings if item.code == "assembly.occurrence"]
    assert summary(occurrences) == [
        ("assembly.occurrence", ERROR, "LMP-0001"),
        ("assembly.occurrence", ERROR, None),
    ]
    assert summary([item for item in findings if item.code in TORQUE_CODES]) == []
    assert summary(torque_skips(lamp_arm)) == [(SKIPPED, Severity.info, None)]
    assert [item.path for item in torque_skips(lamp_arm)] == [ASSEMBLY]


def test_a_quote_is_cut_to_the_bound_in_force(lamp_arm: Path) -> None:
    stage(lamp_arm, "parts")
    joint(lamp_arm, "J-001", torque="transmitted")
    for joint_id in ("J-005", "J-010", "J-011"):
        joint(lamp_arm, joint_id, torque="none")
    joint(lamp_arm, "J-004", torque="transmitted", torque_path={"type": "key", "parts": ["@no-key"]})
    with run_limits.in_force(quote=5):
        found = torque_findings(lamp_arm)
    assert summary(found) == [(PART, ERROR, "J-004")]
    assert found[0].message == 'J-004 torque_path: parts "@no… does not resolve to a modelled occurrence'


def joined_by(root: Path, kind: str) -> None:
    """J-004 (LMP-0002 to LMP-0005) is the only joint that transmits, through a `kind` torque path."""
    stage(root, "parts")
    joint(root, "J-001", torque="transmitted")
    for joint_id in ("J-005", "J-010", "J-011"):
        joint(root, joint_id, torque="none")
    joint(root, "J-004", torque="transmitted", torque_path={"type": kind})


def route(root: Path, pn: str, change: Callable[[Any], None]) -> None:
    edit(root, f"parts/{pn}/part.yaml", lambda part: change(part["intent"]))


def add_operation(root: Path, pn: str, kind: str) -> None:
    capability = {"status": "unknown", "reason": "no capability profile is recorded", "question": "Q-010"}
    operation = {"id": "join", "kind": kind, "capability": capability}
    route(root, pn, lambda intent: intent["route"].append(operation))


@pytest.mark.parametrize("kind", ["weld", "braze", "solder"])
def test_a_joining_path_with_no_matching_operation_on_either_part_gives_one_finding(
    lamp_arm: Path, kind: str
) -> None:
    joined_by(lamp_arm, kind)
    found = torque_findings(lamp_arm)
    assert summary(found) == [(JOINING, ERROR, "J-004")]
    assert (found[0].path, found[0].pointer) == (ASSEMBLY, "/joints/3/torque_path")
    assert found[0].message == (
        f"J-004 torque_path: a {kind} needs a {kind} operation on the route of LMP-0002 or LMP-0005"
    )


@pytest.mark.parametrize("pn", ["LMP-0002", "LMP-0005"])
@pytest.mark.parametrize("kind", ["weld", "braze", "solder"])
def test_a_joining_path_is_clean_with_a_matching_operation_on_either_joined_part(
    lamp_arm: Path, kind: str, pn: str
) -> None:
    joined_by(lamp_arm, kind)
    add_operation(lamp_arm, pn, kind)
    assert summary(torque_findings(lamp_arm)) == []
    assert summary(blocking(validate(lamp_arm))) == [], "the part with the added operation reads"


def test_a_joining_operation_of_another_kind_does_not_match(lamp_arm: Path) -> None:
    joined_by(lamp_arm, "braze")
    add_operation(lamp_arm, "LMP-0002", "weld")
    add_operation(lamp_arm, "LMP-0005", "solder")
    assert summary(torque_findings(lamp_arm)) == [(JOINING, ERROR, "J-004")]


def test_a_joining_path_with_an_unknown_route_has_no_joining_operation(lamp_arm: Path) -> None:
    joined_by(lamp_arm, "weld")
    unknown = {"status": "unknown", "reason": "no route is recorded", "question": "Q-013"}
    for pn in ("LMP-0002", "LMP-0005"):
        route(lamp_arm, pn, lambda intent: intent.update(route=unknown))
    assert summary(torque_findings(lamp_arm)) == [(JOINING, ERROR, "J-004")]


def test_a_part_that_does_not_read_gives_a_schema_finding_and_no_joining_finding_or_exception(
    lamp_arm: Path,
) -> None:
    joined_by(lamp_arm, "weld")
    route(lamp_arm, "LMP-0002", lambda intent: intent.update(route="weld"))
    findings = validate(lamp_arm)
    assert summary([item for item in findings if item.code in TORQUE_CODES]) == []
    assert ("record.schema", ERROR, "design/parts/LMP-0002/part.yaml") in [
        (item.code, item.severity, item.path) for item in blocking(findings)
    ]


def test_a_joining_operation_on_the_readable_part_still_clears_a_path_whose_other_part_does_not_read(
    lamp_arm: Path,
) -> None:
    joined_by(lamp_arm, "weld")
    add_operation(lamp_arm, "LMP-0005", "weld")
    route(lamp_arm, "LMP-0002", lambda intent: intent.update(route="weld"))
    assert summary(torque_findings(lamp_arm)) == []
    assert "design/parts/LMP-0005/part.yaml" not in [item.path for item in blocking(validate(lamp_arm))]


def test_a_non_joining_path_needs_no_joining_operation(lamp_arm: Path) -> None:
    joined_by(lamp_arm, "press_fit")
    assert summary(torque_findings(lamp_arm)) == []
