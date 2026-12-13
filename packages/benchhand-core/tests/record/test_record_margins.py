# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""Clearance margins (FR-022), ported from the prototype's oracle `reference/skills/cad-record/tests/
test_design_rules.py:271-296` and `:369`, on a copy of the migrated lamp-arm record.

The oracle's `clearance_margins` raised ValueError on a malformed margin (`:288`). Here the contract rejects it
when the document is read, so validate gives one `record.schema` at the margin and no exception (FR-026). The
resolver's own `interfaces.margin_malformed` guard is tested on models the contract didn't check (research R11).
"""

from __future__ import annotations

import json
import math
import shutil
from collections.abc import Callable
from importlib.resources import files
from pathlib import Path
from typing import Any

import pytest
import yaml
from benchhand_contracts.models.record.common_schema import Stage
from benchhand_contracts.models.record.product_schema import Design
from benchhand_core.record.finding import Finding
from benchhand_core.record.model import Interfaces
from benchhand_core.record.rules.margins import (
    DEFAULT_CLEARANCE_MARGIN_MM,
    MALFORMED,
    clearance_margins,
    load_clearance_margins,
)
from benchhand_core.record.store import RecordRead, read_record
from benchhand_core.record.validate import validate
from benchhand_core.storage.layout import ProjectLayout

MALFORMED_VALUES = (-0.1, True, "0.2", math.nan, math.inf)  # the oracle's values at :289
# On a model the contract didn't check, also an int beyond the float range, where math.isfinite overflows.
UNCHECKED_VALUES = (*MALFORMED_VALUES, 10**400)
YAML_VALUES = {-0.1: "-0.1", True: "true", "0.2": "'0.2'", math.nan: ".nan", math.inf: ".inf"}
LATER_STAGE = list(Stage)[-1]
PLACEHOLDER = 12345.678


def edit(root: Path, path: str, change: Callable[[Any], None], value: str | None = None) -> None:
    """Change design/`path` as YAML; `value`, when given, is the YAML text written where the change put PLACEHOLDER."""
    file = root / "design" / path
    document = yaml.safe_load(file.read_text(encoding="utf-8"))
    change(document)
    text = yaml.safe_dump(document, sort_keys=False, allow_unicode=True)
    file.write_text(text.replace(str(PLACEHOLDER), value) if value is not None else text, encoding="utf-8")


def stage(root: Path, name: Stage) -> None:
    edit(root, "product.yaml", lambda product: product["flow"].update(stage=name.value))


def clearance(interface_id: str, **fields: Any) -> dict[str, Any]:
    """A clearance interface between two lamp-arm parts."""
    entry = {"id": interface_id, "from": "base_sub", "to": "lower_link", "type": "clearance"}
    entry |= {"description": "Clearance gap", "pair": ["LMP-0002", "LMP-0003"], "min_clearance_mm": 0.5}
    return entry | fields


def add_interfaces(root: Path, *entries: dict[str, Any], value: str | None = None) -> None:
    edit(root, "interfaces.yaml", lambda document: document["interfaces"].extend(entries), value)


def product_margin(root: Path, margin: float, value: str | None = None) -> None:
    edit(root, "product.yaml", lambda product: product.update(design={"clearance_margin_mm": margin}), value)


def coded(findings: list[Finding], *codes: str) -> list[tuple[str, str | None, str | None]]:
    return [(item.code, item.path, item.pointer) for item in findings if item.code in codes]


def read(root: Path) -> RecordRead:
    found = read_record(root)
    assert found.errors == []
    return found


def test_the_global_default_is_a_tenth_of_a_millimetre(lamp_arm: Path) -> None:
    product = read(lamp_arm).product
    assert product is not None
    assert product.design is None
    margins, findings = clearance_margins(product, None)
    assert (margins.default_mm, margins.for_interface(None), findings) == (0.1, 0.1, [])
    assert clearance_margins(None, None)[0].default_mm == 0.1


def test_an_interface_override_beats_the_product_margin(lamp_arm: Path) -> None:
    product_margin(lamp_arm, 0.25)
    mounting = {
        "id": "IF-008",
        "from": "base_sub",
        "to": "lower_link",
        "type": "mounting",
        "description": "Mount",
    }
    add_interfaces(lamp_arm, clearance("IF-006", margin_mm=0), clearance("IF-007"), mounting)
    found = read(lamp_arm)
    margins, findings = clearance_margins(found.product, found.interfaces)
    assert findings == []
    assert dict(margins.by_interface) == {"IF-006": 0.0, "IF-007": 0.25}
    assert (
        margins.for_interface("IF-006"),
        margins.for_interface("IF-007"),
        margins.for_interface(None),
    ) == (
        0.0,
        0.25,
        0.25,
    )
    with pytest.raises(KeyError):
        margins.for_interface("IF-008")  # not a clearance requirement


@pytest.mark.parametrize("value", UNCHECKED_VALUES, ids=lambda value: repr(value)[:12])
def test_a_malformed_product_margin_is_a_named_finding_and_no_default(lamp_arm: Path, value: object) -> None:
    product = read(lamp_arm).product
    assert product is not None
    unchecked = product.model_copy(update={"design": Design.model_construct(clearance_margin_mm=value)})
    margins, findings = clearance_margins(unchecked, None)
    assert coded(findings, MALFORMED) == [(MALFORMED, "design/product.yaml", "/design/clearance_margin_mm")]
    assert margins.for_interface(None) is None


@pytest.mark.parametrize("value", UNCHECKED_VALUES, ids=lambda value: repr(value)[:12])
def test_a_malformed_interface_margin_is_a_named_finding_and_no_default(
    lamp_arm: Path, value: object
) -> None:
    add_interfaces(lamp_arm, clearance("IF-006"))
    found = read(lamp_arm)
    assert found.interfaces is not None
    entries = list(found.interfaces.interfaces)
    entries[-1] = entries[-1].model_copy(update={"margin_mm": value})
    unchecked = Interfaces.model_construct(interfaces=entries)
    margins, findings = clearance_margins(found.product, unchecked)
    assert coded(findings, MALFORMED) == [(MALFORMED, "design/interfaces.yaml", "/interfaces/5/margin_mm")]
    assert margins.for_interface("IF-006") is None
    assert margins.for_interface(None) == 0.1
    assert [item.message for item in findings] == ["IF-006 margin_mm must be a finite number of at least 0"]
    assert [item.subject for item in findings] == ["IF-006"]


def test_an_unchecked_interface_id_is_not_echoed_in_a_margin_finding(lamp_arm: Path) -> None:
    add_interfaces(lamp_arm, clearance("IF-006"))
    found = read(lamp_arm)
    assert found.interfaces is not None
    entries = list(found.interfaces.interfaces)
    entries[-1] = entries[-1].model_copy(update={"id": "/Users/someone/secret", "margin_mm": -1.0})
    margins, findings = clearance_margins(found.product, Interfaces.model_construct(interfaces=entries))
    assert [(item.code, item.pointer, item.subject) for item in findings] == [
        (MALFORMED, "/interfaces/5/margin_mm", None)
    ]
    assert [item.message for item in findings] == [
        "interfaces/5 margin_mm must be a finite number of at least 0"
    ]
    assert margins.by_interface["/Users/someone/secret"] is None


@pytest.mark.parametrize("record_stage", [Stage.ground, LATER_STAGE])
@pytest.mark.parametrize("value", MALFORMED_VALUES, ids=repr)
def test_validate_reports_a_malformed_interface_margin_once_without_raising(
    lamp_arm: Path, value: object, record_stage: Stage
) -> None:
    stage(lamp_arm, record_stage)
    add_interfaces(lamp_arm, clearance("IF-006", margin_mm=PLACEHOLDER), value=YAML_VALUES[value])
    at_margin = [item for item in validate(lamp_arm) if item.pointer == "/interfaces/5/margin_mm"]
    assert coded(at_margin, "record.schema", MALFORMED) == [
        ("record.schema", "design/interfaces.yaml", "/interfaces/5/margin_mm")
    ]


@pytest.mark.parametrize("value", MALFORMED_VALUES, ids=repr)
def test_validate_reports_a_malformed_product_margin_once_without_raising(
    lamp_arm: Path, value: object
) -> None:
    product_margin(lamp_arm, PLACEHOLDER, YAML_VALUES[value])
    findings = validate(lamp_arm)
    assert coded(findings, "record.schema", MALFORMED) == [
        ("record.schema", "design/product.yaml", "/design/clearance_margin_mm")
    ]


def test_validate_reports_a_margin_without_a_minimum_clearance_as_a_schema_finding(lamp_arm: Path) -> None:
    add_interfaces(lamp_arm, clearance("IF-006", margin_mm=0.1, min_clearance_mm=None, pair=None))
    findings = [item for item in validate(lamp_arm) if item.code in ("record.schema", MALFORMED)]
    assert findings != []
    assert {(item.code, item.path) for item in findings} == {("record.schema", "design/interfaces.yaml")}


def test_a_product_that_is_no_mapping_fails_the_version_check_without_raising(lamp_arm: Path) -> None:
    (lamp_arm / "design" / "product.yaml").write_text("- not\n- a\n- product\n", encoding="utf-8")
    findings = validate(lamp_arm)
    assert coded(findings, MALFORMED) == []
    blocking = [item for item in findings if item.severity.value == "error"]
    product = [(item.code, item.pointer) for item in blocking if item.path == "design/product.yaml"]
    assert product == [("record.version_unsupported", "/record_version")]


def test_an_unread_product_skips_the_margin_of_an_interface_without_its_own(lamp_arm: Path) -> None:
    add_interfaces(lamp_arm, clearance("IF-006", margin_mm=0.2), clearance("IF-007"))
    (lamp_arm / "design" / "product.yaml").write_text("design: [\n", encoding="utf-8")
    skipped = [item for item in validate(lamp_arm) if "clearance-margin" in item.message]
    assert [(item.code, item.severity.value, item.path) for item in skipped] == [
        ("record.check_skipped", "info", "design/product.yaml")
    ]


def test_an_unread_product_skips_nothing_when_every_clearance_has_its_own_margin(lamp_arm: Path) -> None:
    add_interfaces(lamp_arm, clearance("IF-006", margin_mm=0.2))
    (lamp_arm / "design" / "product.yaml").write_text("design: [\n", encoding="utf-8")
    assert [item for item in validate(lamp_arm) if "clearance-margin" in item.message] == []


def test_a_well_formed_margin_gives_no_finding_at_a_later_stage(lamp_arm: Path) -> None:
    stage(lamp_arm, LATER_STAGE)
    product_margin(lamp_arm, 0.25)
    add_interfaces(lamp_arm, clearance("IF-006", margin_mm=0), clearance("IF-007"))
    findings = validate(lamp_arm)
    assert coded(findings, MALFORMED, "record.schema", "record.check_skipped") == []


def test_the_clearance_margin_default_is_the_one_the_rules_apply() -> None:
    schema = json.loads(
        (files("benchhand_contracts") / "schemas" / "record" / "product.schema.json").read_text()
    )
    field = schema["properties"]["design"]["properties"]["clearance_margin_mm"]
    applied = clearance_margins(None, None)[0].default_mm
    assert (field["default"], field["default"]) == (applied, DEFAULT_CLEARANCE_MARGIN_MM)


# --- a sealed version's record snapshot (FR-024, oracle :297) ------------------------------------------------------


def seal_snapshot(root: Path, label: str = "v3") -> ProjectLayout:
    """A synthetic sealed version `label` whose record/ is a copy of the project's design/."""
    version = root / ".benchhand" / "sealed" / "versions" / label
    shutil.copytree(root / "design", version / "record")
    return ProjectLayout(root)


def snapshot_file(root: Path, name: str, label: str = "v3") -> Path:
    return root / ".benchhand" / "sealed" / "versions" / label / "record" / name


def test_the_loader_reads_a_version_record_snapshot(lamp_arm: Path) -> None:
    """The oracle's test_the_loader_reads_a_version_record_snapshot (:297), over a sealed version."""
    layout = seal_snapshot(lamp_arm)
    margins, findings = load_clearance_margins(layout, "v3")
    assert (findings, margins.default_mm if margins else None) == ([], 0.1)  # no margin stated: the default

    product = snapshot_file(lamp_arm, "product.yaml")
    document = yaml.safe_load(product.read_text(encoding="utf-8"))
    document["design"] = {"clearance_margin_mm": 0.15}
    product.write_text(yaml.safe_dump(document, sort_keys=False), encoding="utf-8")
    interfaces = snapshot_file(lamp_arm, "interfaces.yaml")
    document = yaml.safe_load(interfaces.read_text(encoding="utf-8"))
    document["interfaces"].append(clearance("IF-007", margin_mm=0.3))
    interfaces.write_text(yaml.safe_dump(document, sort_keys=False), encoding="utf-8")
    margins, findings = load_clearance_margins(layout, "v3")
    assert findings == []
    assert margins is not None
    assert (margins.for_interface(None), margins.for_interface("IF-007")) == (0.15, 0.3)


def test_a_snapshot_that_does_not_read_is_a_named_finding_and_no_margins(lamp_arm: Path) -> None:
    layout = seal_snapshot(lamp_arm)
    snapshot_file(lamp_arm, "product.yaml").write_text("design: [\n", encoding="utf-8")
    margins, findings = load_clearance_margins(layout, "v3")
    assert margins is None
    assert [(item.code, item.path) for item in findings] == [
        ("record.unreadable", ".benchhand/sealed/versions/v3/record/product.yaml")
    ]


def test_a_snapshot_margin_the_contract_rejects_is_a_named_finding_and_no_margins(lamp_arm: Path) -> None:
    layout = seal_snapshot(lamp_arm)
    product = snapshot_file(lamp_arm, "product.yaml")
    document = yaml.safe_load(product.read_text(encoding="utf-8"))
    document["design"] = {"clearance_margin_mm": -1}
    product.write_text(yaml.safe_dump(document, sort_keys=False), encoding="utf-8")
    margins, findings = load_clearance_margins(layout, "v3")
    assert margins is None
    assert [(item.code, item.path, item.pointer) for item in findings] == [
        ("record.schema", ".benchhand/sealed/versions/v3/record/product.yaml", "/design/clearance_margin_mm")
    ]


@pytest.mark.parametrize("label", ["v9", "not a label"])
def test_a_version_that_is_not_sealed_is_a_named_finding_and_no_margins(lamp_arm: Path, label: str) -> None:
    margins, findings = load_clearance_margins(seal_snapshot(lamp_arm), label)
    assert margins is None
    assert [(item.code, item.path) for item in findings] == [("version.not_sealed", label)]
