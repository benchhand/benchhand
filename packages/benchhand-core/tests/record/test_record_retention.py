# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""Axial retainers (FR-021), ported from the prototype's oracle `reference/skills/cad-record/tests/
test_design_rules.py:87-125` and `:189-196`, on a copy of the migrated lamp-arm record.

The prototype's one code, `retention.axial_retainer`, is split into the three codes of the data model; a finding's
oracle location `interfaces.yaml#<pointer>` is its path and pointer. A message names the interface id and the fit
key, not the fit designation (FR-040).
"""

from __future__ import annotations

from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest
import yaml
from benchhand_core.record.finding import Finding, Severity
from benchhand_core.record.rules.retention import CHECK
from benchhand_core.record.validate import validate

INTERFACES = "design/interfaces.yaml"
AXIAL = "interfaces.axial_retainer"


def edit(root: Path, path: str, change: Callable[[Any], None]) -> None:
    file = root / "design" / path
    document = yaml.safe_load(file.read_text(encoding="utf-8"))
    change(document)
    file.write_text(yaml.safe_dump(document, sort_keys=False, allow_unicode=True), encoding="utf-8")


def stage(root: Path, name: str) -> None:
    edit(root, "product.yaml", lambda product: product["flow"].update(stage=name))


def set_fields(target: dict[str, Any], fields: dict[str, Any]) -> None:
    for key, value in fields.items():
        if value is None:
            target.pop(key, None)
        else:
            target[key] = value


def fit(root: Path, interface: int, kind: str, **fields: Any) -> None:
    edit(
        root, "interfaces.yaml", lambda doc: set_fields(doc["interfaces"][interface]["limits"][kind], fields)
    )


def joint(root: Path, joint_id: str, **fields: Any) -> None:
    def change(assembly: dict[str, Any]) -> None:
        set_fields(next(item for item in assembly["joints"] if item["id"] == joint_id), fields)

    edit(root, "assembly.yaml", change)


def blocking(findings: list[Finding]) -> list[Finding]:
    return [finding for finding in findings if finding.severity is Severity.error]


def coded(root: Path, prefix: str) -> dict[str, Finding]:
    """The findings whose code starts with `prefix`, by `<path>#<pointer>`."""
    return {f"{item.path}#{item.pointer}": item for item in validate(root) if item.code.startswith(prefix)}


def test_the_lamp_example_is_clean_at_parts(lamp_arm: Path) -> None:
    stage(lamp_arm, "parts")
    assert blocking(validate(lamp_arm)) == []


def test_a_fit_without_an_axial_retainer_is_an_error_from_parts_on(lamp_arm: Path) -> None:
    fit(lamp_arm, 1, "locating_fit", axial_retainer=None)
    assert coded(lamp_arm, AXIAL) == {}, "not reported before stage parts"
    stage(lamp_arm, "parts")
    found = coded(lamp_arm, AXIAL)
    location = f"{INTERFACES}#/interfaces/1/limits/locating_fit"
    assert list(found) == [location]
    item = found[location]
    assert (item.code, item.severity, item.subject) == (f"{AXIAL}_missing", Severity.error, "IF-002")
    assert "IF-002 locating_fit has no `axial_retainer`" in item.message
    assert "H7/f7" not in item.message


def test_a_fit_without_an_axial_retainer_is_an_error_at_a_later_stage(lamp_arm: Path) -> None:
    stage(lamp_arm, "detail")
    fit(lamp_arm, 1, "locating_fit", axial_retainer=None)
    assert list(coded(lamp_arm, AXIAL)) == [f"{INTERFACES}#/interfaces/1/limits/locating_fit"]


def test_a_press_fit_without_an_axial_retainer_is_an_error_too(lamp_arm: Path) -> None:
    stage(lamp_arm, "parts")
    fit(lamp_arm, 0, "press_fit", axial_retainer=None)
    found = coded(lamp_arm, AXIAL)
    assert [(location, item.code) for location, item in found.items()] == [
        (f"{INTERFACES}#/interfaces/0/limits/press_fit", f"{AXIAL}_missing")
    ]


def test_a_running_fit_needs_no_axial_retainer(lamp_arm: Path) -> None:
    stage(lamp_arm, "parts")
    fit(lamp_arm, 0, "running_fit", axial_retainer={"type": "shoulder"})
    fit(lamp_arm, 1, "running_fit", axial_retainer=None)
    assert coded(lamp_arm, AXIAL) == {}


def test_a_clearance_fit_cannot_be_held_by_its_own_press_fit(lamp_arm: Path) -> None:
    stage(lamp_arm, "parts")
    fit(lamp_arm, 2, "locating_fit", axial_retainer={"type": "press_fit"})
    found = coded(lamp_arm, AXIAL)
    assert list(found) == [f"{INTERFACES}#/interfaces/2/limits/locating_fit/axial_retainer"]
    assert next(iter(found.values())).code == f"{AXIAL}_self"


@pytest.mark.parametrize(
    ("retainer", "why"),
    [
        ({"type": "circlip"}, "needs `parts`"),
        ({"type": "circlip", "parts": ["@ring-gone"]}, "@ring-gone do not resolve"),
        ({"type": "circlip", "parts": ["LMP-0011"]}, "LMP-0011 do not resolve"),
    ],
)
def test_a_hardware_retainer_names_modelled_occurrences(
    lamp_arm: Path, retainer: dict[str, Any], why: str
) -> None:
    stage(lamp_arm, "parts")
    fit(lamp_arm, 1, "locating_fit", axial_retainer=retainer)
    found = coded(lamp_arm, AXIAL)
    assert list(found) == [f"{INTERFACES}#/interfaces/1/limits/locating_fit/axial_retainer"]
    item = next(iter(found.values()))
    assert item.code == f"{AXIAL}_part"
    assert why in item.message


def test_a_feature_retainer_names_no_hardware(lamp_arm: Path) -> None:
    stage(lamp_arm, "parts")
    fit(lamp_arm, 1, "locating_fit", axial_retainer={"type": "shoulder"})
    assert coded(lamp_arm, AXIAL) == {}


def test_torque_and_retainer_decisions_exist(lamp_arm: Path) -> None:
    joint(lamp_arm, "J-004", torque="transmitted", torque_path={"type": "press_fit", "decision": "DR-099"})
    fit(lamp_arm, 0, "press_fit", axial_retainer={"type": "press_fit", "decision": "DR-098"})
    found = {
        (item.path, item.pointer, item.subject): item.message
        for item in blocking(validate(lamp_arm))
        if item.code == "decision.reference"
    }
    torque = ("design/assembly.yaml", "/joints/3/torque_path/decision", "DR-099")
    retainer = (INTERFACES, "/interfaces/0/limits/press_fit/axial_retainer/decision", "DR-098")
    assert found == {
        torque: "DR-099 has no readable record design/decisions/DR-099-<slug>.md",
        retainer: "DR-098 has no readable record design/decisions/DR-098-<slug>.md",
    }


@pytest.mark.parametrize("retainer", ["circlip", {"type": "glue"}, {"type": "circlip", "parts": []}])
def test_a_malformed_retainer_is_the_readers_schema_finding_and_the_rule_stays_silent(
    lamp_arm: Path, retainer: object
) -> None:
    stage(lamp_arm, "parts")
    fit(lamp_arm, 1, "locating_fit", axial_retainer=retainer)
    findings = validate(lamp_arm)
    assert [item for item in findings if item.code.startswith(AXIAL)] == []
    assert {(item.code, item.path) for item in blocking(findings)} == {("record.schema", INTERFACES)}


def test_a_malformed_fit_is_the_readers_schema_finding_and_the_rule_stays_silent(lamp_arm: Path) -> None:
    stage(lamp_arm, "parts")
    edit(
        lamp_arm, "interfaces.yaml", lambda doc: doc["interfaces"][1]["limits"].update(locating_fit="5 H7/f7")
    )
    findings = validate(lamp_arm)
    assert [item for item in findings if item.code.startswith(AXIAL)] == []
    assert {(item.code, item.path) for item in blocking(findings)} == {("record.schema", INTERFACES)}


def test_an_unreadable_product_names_the_retainer_check_as_skipped(lamp_arm: Path) -> None:
    fit(lamp_arm, 1, "locating_fit", axial_retainer=None)
    (lamp_arm / "design/product.yaml").write_text("flow: [\n", encoding="utf-8")
    findings = validate(lamp_arm)
    assert [item for item in findings if item.code.startswith(AXIAL)] == []
    skipped = [item for item in findings if item.code == "record.check_skipped"]
    assert [(item.path, item.severity) for item in skipped] == [("design/product.yaml", Severity.info)]
    assert "axial-retainer check" in skipped[0].message


def test_an_unreadable_assembly_still_checks_retainers_and_names_the_part_check_as_skipped(
    lamp_arm: Path,
) -> None:
    stage(lamp_arm, "parts")
    fit(lamp_arm, 2, "locating_fit", axial_retainer=None)
    (lamp_arm / "design/assembly.yaml").write_text("joints: [\n", encoding="utf-8")
    findings = validate(lamp_arm)
    retainers = [(item.code, item.pointer) for item in findings if item.code.startswith(AXIAL)]
    assert retainers == [(f"{AXIAL}_missing", "/interfaces/2/limits/locating_fit")]
    skipped = [
        item for item in findings if item.code == "record.check_skipped" and item.message.startswith(CHECK)
    ]
    assert [(item.path, item.severity) for item in skipped] == [("design/assembly.yaml", Severity.info)]


def test_an_unreadable_assembly_with_only_a_self_retaining_fit_names_no_skip(lamp_arm: Path) -> None:
    stage(lamp_arm, "parts")
    fit(lamp_arm, 1, "locating_fit", axial_retainer={"type": "shoulder"})
    fit(lamp_arm, 2, "locating_fit", axial_retainer={"type": "press_fit", "parts": ["LMP-0011"]})
    (lamp_arm / "design/assembly.yaml").write_text("joints: [\n", encoding="utf-8")
    findings = validate(lamp_arm)
    retainers = [(item.code, item.pointer) for item in findings if item.code.startswith(AXIAL)]
    assert retainers == [(f"{AXIAL}_self", "/interfaces/2/limits/locating_fit/axial_retainer")]
    assert [
        item for item in findings if item.code == "record.check_skipped" and item.message.startswith(CHECK)
    ] == []
