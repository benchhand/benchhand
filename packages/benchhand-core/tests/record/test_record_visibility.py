# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""Visibility bindings (FR-023), ported from the prototype's oracle `reference/skills/cad-record/tests/
test_design_rules.py:331-353` and `:364-370`, on a copy of the migrated lamp-arm record.

The prototype's code `visibility.binding` is the data model's `requirements.visibility_binding`; a finding's oracle
location `requirements.yaml#<pointer>` is its path and pointer. The prototype's `visibility_bindings()` defaults are
the contract model's, read through the record reader. A message names the requirement id and part refs only (FR-040).
"""

from __future__ import annotations

from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest
import yaml
from benchhand_contracts.models.record.common_schema import Pn, Stage
from benchhand_contracts.models.record.requirements_schema import VisibilityItem
from benchhand_contracts.validation import schema_at
from benchhand_core.record.finding import Finding, Severity
from benchhand_core.record.store import read_record
from benchhand_core.record.validate import validate

REQUIREMENTS = "design/requirements.yaml"
BINDING = "requirements.visibility_binding"
REQUIREMENTS_SCHEMA = "https://benchhand.github.io/benchhand/contracts/record/requirements.schema.json"


def bind(root: Path, **binding: Any) -> None:
    """Give REQ-003 one iso binding, LMP-0004 as window over LMP-0009, with `binding`'s fields over it."""
    file = root / "design" / "requirements.yaml"
    document = yaml.safe_load(file.read_text(encoding="utf-8"))
    document["requirements"][2]["visibility"] = [
        {"view": "iso", "window": ["LMP-0004"], "targets": ["LMP-0009"], **binding}
    ]
    file.write_text(yaml.safe_dump(document, sort_keys=False, allow_unicode=True), encoding="utf-8")


def stage(root: Path, name: str) -> None:
    file = root / "design" / "product.yaml"
    product = yaml.safe_load(file.read_text(encoding="utf-8"))
    product["flow"]["stage"] = name
    file.write_text(yaml.safe_dump(product, sort_keys=False, allow_unicode=True), encoding="utf-8")


def coded(root: Path) -> dict[str, Finding]:
    """The visibility-binding findings, by `<path>#<pointer>`."""
    return {f"{item.path}#{item.pointer}": item for item in validate(root) if item.code == BINDING}


def test_bindings_resolve_and_carry_their_defaults(lamp_arm: Path) -> None:
    bind(lamp_arm)
    assert coded(lamp_arm) == {}
    requirements = read_record(lamp_arm).requirements
    assert requirements is not None
    requirement = requirements.requirements[2]
    assert (requirement.id, requirement.visibility) == (
        "REQ-003",
        [
            VisibilityItem(
                view="iso", window=[Pn("LMP-0004")], targets=[Pn("LMP-0009")], min_visible_fraction=0.5
            )
        ],
    )


def test_the_visibility_fraction_default_is_the_one_a_binding_gets(lamp_arm: Path) -> None:
    bind(lamp_arm)
    field = "#/properties/requirements/items/properties/visibility/items/properties/min_visible_fraction"
    published = schema_at(f"{REQUIREMENTS_SCHEMA}{field}")
    requirements = read_record(lamp_arm).requirements
    assert requirements is not None
    visibility = requirements.requirements[2].visibility
    assert visibility is not None
    assert (published["default"], visibility[0].min_visible_fraction) == (0.5, 0.5)


CASES = {
    "unknown target": ({"targets": ["LMP-0099"]}, f"{REQUIREMENTS}#/requirements/2/visibility/0/targets"),
    "ambiguous PN": ({"window": ["LMP-0011"]}, f"{REQUIREMENTS}#/requirements/2/visibility/0/window"),
    "window is a target": (
        {"targets": ["LMP-0009", "LMP-0004"]},
        f"{REQUIREMENTS}#/requirements/2/visibility/0",
    ),
}


@pytest.mark.parametrize("stage_name", [Stage.ground.value, Stage.release.value])
@pytest.mark.parametrize(("binding", "location"), CASES.values(), ids=CASES.keys())
def test_unresolved_and_overlapping_parts_are_errors_at_every_stage(
    lamp_arm: Path, stage_name: str, binding: dict[str, Any], location: str
) -> None:
    stage(lamp_arm, stage_name)
    bind(lamp_arm, **binding)
    every = validate(lamp_arm)
    assert [item for item in every if item.code == "record.schema"] == []
    findings = [item for item in every if item.code == BINDING]
    assert [f"{item.path}#{item.pointer}" for item in findings] == [location]
    item = findings[0]
    assert (item.code, item.severity, item.subject) == (BINDING, Severity.error, "REQ-003")


def pairs(root: Path) -> list[tuple[str | None, str]]:
    """The visibility-binding findings' (pointer, message) pairs, in report order."""
    return [(item.pointer, item.message) for item in validate(root) if item.code == BINDING]


def test_an_unresolved_message_names_the_requirement_and_the_refs_only(lamp_arm: Path) -> None:
    bind(lamp_arm, window=["LMP-0011"], targets=["LMP-0099", "@gone"])
    assert pairs(lamp_arm) == [
        (
            "/requirements/2/visibility/0/window",
            "REQ-003 visibility window parts LMP-0011 do not resolve to one modelled occurrence each",
        ),
        (
            "/requirements/2/visibility/0/targets",
            "REQ-003 visibility targets parts LMP-0099, @gone do not resolve to one modelled occurrence each",
        ),
    ]


def test_an_overlap_message_names_the_requirement_and_the_occurrence_only(lamp_arm: Path) -> None:
    bind(lamp_arm, window=["LMP-0004"], targets=["LMP-0004"])
    assert pairs(lamp_arm) == [
        ("/requirements/2/visibility/0", "REQ-003 visibility names LMP-0004 as both window and target")
    ]


def edit_assembly(root: Path, change: Callable[[dict[str, Any]], None]) -> None:
    file = root / "design" / "assembly.yaml"
    assembly = yaml.safe_load(file.read_text(encoding="utf-8"))
    change(assembly)
    file.write_text(yaml.safe_dump(assembly, sort_keys=False, allow_unicode=True), encoding="utf-8")


def repeat_pivot(assembly: dict[str, Any]) -> None:
    """Two `pivot` declarations, the first naming LMP-0004: a partial inventory resolves @pivot and LMP-0004 to
    one occurrence."""
    assembly["occurrences"] += [{"id": "pivot", "PN": "LMP-0004"}, {"id": "pivot", "PN": "LMP-0005"}]
    assembly["subassemblies"][1]["occurrences"].append("@pivot")


def name_a_missing_occurrence(assembly: dict[str, Any]) -> None:
    assembly["subassemblies"][1]["occurrences"].append("@gone")


def couple_elbow_and_head(assembly: dict[str, Any]) -> None:
    elbow, head = assembly["joints"][1:3]
    for joint, driver in ((elbow, head["id"]), (head, elbow["id"])):
        del joint["nominal"]
        joint["coupling"] = {"type": "linear", "driver": driver, "ratio": 1}


def place_a_missing_part(assembly: dict[str, Any]) -> None:
    assembly["occurrences"].append({"id": "extra", "PN": "LMP-0098"})
    assembly["subassemblies"][1]["occurrences"].append("@extra")


def assembly_findings(findings: list[Finding]) -> list[tuple[str, str | None, str]]:
    return [
        (item.code, item.pointer, item.message) for item in findings if item.path == "design/assembly.yaml"
    ]


REFUSED = {
    "repeated occurrence id": (repeat_pivot, ("assembly.occurrence", "/occurrences/4/id")),
    "subassembly names a missing occurrence": (
        name_a_missing_occurrence,
        ("assembly.occurrence", "/subassemblies/1/occurrences/3"),
    ),
}


@pytest.mark.parametrize(("change", "problem"), REFUSED.values(), ids=REFUSED.keys())
def test_a_refused_inventory_skips_the_check_and_reports_no_false_overlap(
    lamp_arm: Path, change: Callable[[dict[str, Any]], None], problem: tuple[str, str]
) -> None:
    edit_assembly(lamp_arm, change)
    before = validate(lamp_arm)
    unbound = [item for item in assembly_findings(before) if item[0] != "record.check_skipped"]
    assert problem in {(code, where) for code, where, _ in unbound}
    bind(lamp_arm, window=["@pivot"], targets=["LMP-0004"])
    findings = validate(lamp_arm)
    assert [item for item in findings if item.code == BINDING] == []
    assert [item for item in assembly_findings(findings) if item[0] != "record.check_skipped"] == unbound
    skipped = [item for item in findings if item.code == "record.check_skipped" and item not in before]
    assert [(item.path, item.severity) for item in skipped] == [("design/assembly.yaml", Severity.info)]
    assert "visibility-binding check" in skipped[0].message


CHECKED = {
    "coupling cycle": (couple_elbow_and_head, ("assembly.coupling", "/joints/1/coupling")),
    "occurrence of a missing part": (place_a_missing_part, ("assembly.unknown_part", "/occurrences/3/PN")),
}


@pytest.mark.parametrize(("change", "problem"), CHECKED.values(), ids=CHECKED.keys())
def test_a_joint_or_part_problem_keeps_the_check_running(
    lamp_arm: Path, change: Callable[[dict[str, Any]], None], problem: tuple[str, str]
) -> None:
    """The pin refuses the inventory only when its occurrences don't normalize (its validate.py:512); a joint
    problem or a missing part record is a finding beside a usable inventory."""
    edit_assembly(lamp_arm, change)
    unbound = assembly_findings(validate(lamp_arm))
    assert problem in {(code, where) for code, where, _ in unbound}
    bind(lamp_arm, window=["LMP-0004"], targets=["LMP-0004"])
    findings = validate(lamp_arm)
    assert [(item.code, item.pointer) for item in findings if item.code == BINDING] == [
        (BINDING, "/requirements/2/visibility/0")
    ]
    assert assembly_findings(findings) == unbound
    assert [item for item in findings if item.code == "record.check_skipped"] == []


@pytest.mark.parametrize("fraction", ["half", 0, 1.5, None])
def test_a_malformed_fraction_is_the_readers_schema_finding_and_the_rule_stays_silent(
    lamp_arm: Path, fraction: object
) -> None:
    bind(lamp_arm, min_visible_fraction=fraction)
    findings = validate(lamp_arm)
    assert [item for item in findings if item.code == BINDING] == []
    blocking = {(item.code, item.path) for item in findings if item.severity is Severity.error}
    assert blocking == {("record.schema", REQUIREMENTS)}


def test_an_unreadable_assembly_names_the_binding_check_as_skipped(lamp_arm: Path) -> None:
    bind(lamp_arm, targets=["LMP-0099"])
    (lamp_arm / "design/assembly.yaml").write_text("joints: [\n", encoding="utf-8")
    findings = validate(lamp_arm)
    assert [item for item in findings if item.code == BINDING] == []
    skipped = [
        item for item in findings if item.code == "record.check_skipped" and "visibility" in item.message
    ]
    assert [(item.path, item.severity) for item in skipped] == [("design/assembly.yaml", Severity.info)]


def test_an_unreadable_assembly_with_no_binding_names_no_skip(lamp_arm: Path) -> None:
    (lamp_arm / "design/assembly.yaml").write_text("joints: [\n", encoding="utf-8")
    findings = validate(lamp_arm)
    assert [item for item in findings if "visibility" in item.message] == []
