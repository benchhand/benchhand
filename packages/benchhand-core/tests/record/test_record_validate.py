# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""validate(): the findings on a record, ported from the prototype's validator cases that still hold."""

from __future__ import annotations

import csv
import dataclasses
import json
import shutil
import sys
from collections.abc import Callable
from datetime import date
from importlib.resources import files
from pathlib import Path
from typing import Any

import pytest
import yaml
from benchhand_contracts import validate as validate_contract
from benchhand_contracts.models.flow.flow_schema import (
    Flow as FlowDefinition,
)
from benchhand_contracts.models.record.assembly_schema import Role
from benchhand_contracts.models.record.common_schema import Stage
from benchhand_core.record import documents
from benchhand_core.record.errors import (
    RecordColumnError,
    RecordError,
    RecordRowWidthError,
    RecordSchemaError,
)
from benchhand_core.record.evidence.assess import assess
from benchhand_core.record.evidence.reader import read_built_version
from benchhand_core.record.finding import Finding, Severity
from benchhand_core.record.formats import MAX_TEXT_BYTES
from benchhand_core.record.rules import roles
from benchhand_core.record.rules.assembly import Inventory, inventory, joints
from benchhand_core.record.rules.completeness import BOM_ROW_CHECK, UNUSED_CHECK, completeness
from benchhand_core.record.rules.stage_documents import shipped_stage_outputs, stage_outputs
from benchhand_core.record.store import load_record, read_record
from benchhand_core.record.validate import validate

from .evidence.conftest import build
from .test_existing_parts import interface

FINDING_ID = "https://benchhand.github.io/benchhand/contracts/common/finding.schema.json"
FLOW_ID = "https://benchhand.github.io/benchhand/contracts/flow/flow.schema.json"


def edit(root: Path, path: str, change: Callable[[Any], None]) -> None:
    """Load design/<path> as YAML, apply `change` in place, and write it back."""
    file = root / "design" / path
    document = yaml.safe_load(file.read_text(encoding="utf-8"))
    change(document)
    file.write_text(yaml.safe_dump(document, sort_keys=False, allow_unicode=True), encoding="utf-8")


def edit_csv(root: Path, name: str, change: Callable[[list[str]], None]) -> None:
    file = root / "design" / name
    lines = file.read_text(encoding="utf-8").splitlines()
    change(lines)
    file.write_text("\n".join(lines) + "\n", encoding="utf-8")


def write_decision(root: Path, front: dict[str, Any], slug: str = "test") -> None:
    text = f"---\n{yaml.safe_dump(front, sort_keys=False)}---\n\n# {front['title']}\n"
    (root / "design/decisions" / f"{front['id']}-{slug}.md").write_text(text, encoding="utf-8")


def found(findings: list[Finding]) -> set[tuple[str, str | None, str | None]]:
    """The code, path and pointer of each finding but the warning of a gate decision in the 2.0.0 shape, which has no
    transition (FR-063): these tests give their decisions that shape and judge other rules, and the warning has its
    own tests in `test_decision_transitions.py`."""
    return {
        (finding.code, finding.path, finding.pointer)
        for finding in findings
        if finding.code != "decision.transition_missing"
    }


def test_the_lamp_arm_record_validates_with_no_findings(lamp_arm: Path) -> None:
    assert validate(lamp_arm) == []


def test_the_empty_template_validates_at_ground_but_needs_parts_from_layout(template: Path) -> None:
    assert validate(template, stage_outputs=SHIPPED_OUTPUTS) == []
    edit(template, "product.yaml", lambda product: product["flow"].update(stage="layout"))
    assert found(validate(template)) == {("record.no_parts", "design/parts", None)}


def test_a_project_without_design_is_one_missing_finding(tmp_path: Path) -> None:
    assert found(validate(tmp_path)) == {("record.missing", "design", None)}


# data-model.md, "Stage outputs": the outputs spec 007 expects the shipped flow.yaml to list.
DATA_MODEL_STAGE_OUTPUTS = {
    "product.yaml": Stage.ground,
    "requirements.yaml": Stage.specify,
    "interfaces.yaml": Stage.specify,
    "verification.csv": Stage.specify,
    "assembly.yaml": Stage.layout,
    "bom.csv": Stage.layout,
    "parts/": Stage.layout,
}
NO_PARTS = ("record.no_parts", "design/parts", None)
SHIPPED_OUTPUTS = shipped_stage_outputs()


def test_the_shipped_flow_gives_the_data_model_stage_outputs() -> None:
    assert SHIPPED_OUTPUTS == DATA_MODEL_STAGE_OUTPUTS


@pytest.mark.parametrize(
    "stage",
    [
        Stage.ground,
        Stage.intent,
        Stage.specify,
        Stage.concept,
        Stage.layout,
        Stage.parts,
        Stage.detail,
        Stage.bom,
        Stage.analysis,
        Stage.critique,
        Stage.reconcile,
        Stage.design_freeze,
        Stage.release,
    ],
)
def test_the_lamp_arm_record_gives_no_finding_at_any_stage_on_the_shipped_flow(
    lamp_arm: Path, stage: Stage
) -> None:
    assert validate(at_stage(lamp_arm, stage), stage_outputs=SHIPPED_OUTPUTS) == []


def at_stage(root: Path, stage: Stage) -> Path:
    edit(root, "product.yaml", lambda product: product["flow"].update(stage=stage.value))
    return root


def test_a_missing_layout_document_is_a_finding_only_from_the_layout_stage(template: Path) -> None:
    (template / "design/assembly.yaml").unlink()
    assert validate(at_stage(template, Stage.intent), stage_outputs=SHIPPED_OUTPUTS) == []
    findings = validate(at_stage(template, Stage.layout), stage_outputs=SHIPPED_OUTPUTS)
    assert found(findings) == {("record.missing", "design/assembly.yaml", None), NO_PARTS}
    assert [finding.code for finding in findings].count("record.missing") == 1


def test_a_specify_stage_record_without_its_layout_outputs_has_no_finding(template: Path) -> None:
    (template / "design/assembly.yaml").unlink()
    (template / "design/bom.csv").unlink()
    shutil.rmtree(template / "design/parts")
    assert validate(at_stage(template, Stage.specify), stage_outputs=SHIPPED_OUTPUTS) == []
    assert found(validate(at_stage(template, Stage.layout), stage_outputs=SHIPPED_OUTPUTS)) == {
        ("record.missing", "design/assembly.yaml", None),
        ("record.missing", "design/bom.csv", None),
        ("record.missing", "design/parts", None),
    }


def dangle_part(root: Path) -> str:
    """Give parts/PN-1 a part.yaml that is a link to a missing file, so it is listed and required; its path."""
    folder = root / "design/parts/PN-1"
    folder.mkdir(parents=True)
    (folder / "part.yaml").symlink_to("gone.yaml")
    return "design/parts/PN-1/part.yaml"


@pytest.mark.skipif(sys.platform == "win32", reason="a symbolic link needs a privilege on Windows")
@pytest.mark.parametrize("stage", [Stage.ground, Stage.specify])
def test_a_dangling_part_link_is_no_finding_before_the_layout_stage(template: Path, stage: Stage) -> None:
    dangle_part(template)
    assert validate(at_stage(template, stage), stage_outputs=SHIPPED_OUTPUTS) == []


@pytest.mark.skipif(sys.platform == "win32", reason="a symbolic link needs a privilege on Windows")
@pytest.mark.parametrize("stage", [Stage.layout, Stage.release])
def test_a_dangling_part_link_is_a_missing_finding_from_the_layout_stage(
    template: Path, stage: Stage
) -> None:
    path = dangle_part(template)
    findings = validate(at_stage(template, stage), stage_outputs=SHIPPED_OUTPUTS)
    assert found(findings) == {("record.missing", path, None)}


@pytest.mark.skipif(sys.platform == "win32", reason="a symbolic link needs a privilege on Windows")
def test_a_dangling_part_link_is_reported_at_every_stage_with_no_stage_output_map(template: Path) -> None:
    path = dangle_part(template)
    assert found(validate(at_stage(template, Stage.specify))) == {("record.missing", path, None)}


def test_an_unreadable_document_at_its_producing_stage_is_the_readers_finding_not_a_missing_one(
    template: Path,
) -> None:
    (template / "design/assembly.yaml").write_text("occurrences: [unclosed\n", encoding="utf-8")
    findings = validate(at_stage(template, Stage.layout), stage_outputs=SHIPPED_OUTPUTS)
    assert {finding.code for finding in findings if finding.path == "design/assembly.yaml"} == {
        "record.unreadable"
    }


@pytest.mark.parametrize(
    ("stage", "expected"),
    [(Stage.ground, set()), (Stage.specify, set()), (Stage.layout, {NO_PARTS}), (Stage.release, {NO_PARTS})],
)
def test_the_part_records_rule_takes_its_stage_from_the_parts_output(
    template: Path, stage: Stage, expected: set[tuple[str, str, None]]
) -> None:
    assert found(validate(at_stage(template, stage), stage_outputs=SHIPPED_OUTPUTS)) == expected


def test_a_stage_output_map_without_parts_reports_part_records_at_every_stage(template: Path) -> None:
    # A map that doesn't name parts/ is treated as no map for it (FR-015): the shipped flow names it.
    without_parts = {name: stage for name, stage in SHIPPED_OUTPUTS.items() if name != "parts/"}
    assert found(validate(at_stage(template, Stage.ground), stage_outputs=without_parts)) == {NO_PARTS}
    shutil.rmtree(template / "design/parts")
    assert found(validate(at_stage(template, Stage.specify), stage_outputs=without_parts)) == {
        ("record.missing", "design/parts", None)
    }


def test_the_producing_stage_comes_from_the_stage_output_map_not_from_validate(template: Path) -> None:
    (template / "design/assembly.yaml").unlink()
    late = {**SHIPPED_OUTPUTS, "assembly.yaml": Stage.release, "parts/": Stage.release}
    assert validate(at_stage(template, Stage.layout), stage_outputs=late) == []
    assert found(validate(at_stage(template, Stage.release), stage_outputs=late)) == {
        ("record.missing", "design/assembly.yaml", None),
        ("record.check_skipped", "design/assembly.yaml", None),  # the torque-path check, named once (FR-027)
        NO_PARTS,
    }


STAGE_CHECK_SKIPPED = ("record.check_skipped", "design/product.yaml", None)


@pytest.mark.parametrize(
    ("break_product", "product_finding"),
    [
        (lambda file: file.write_text("flow: [unclosed\n", encoding="utf-8"), "record.unreadable"),
        (Path.unlink, "record.missing"),
    ],
    ids=["malformed", "deleted"],
)
def test_with_no_readable_product_the_stage_document_check_is_named_as_skipped(
    template: Path, break_product: Callable[[Path], Any], product_finding: str
) -> None:
    break_product(template / "design/product.yaml")
    (template / "design/assembly.yaml").unlink()
    findings = validate(template, stage_outputs=SHIPPED_OUTPUTS)
    assert found(findings) == {(product_finding, "design/product.yaml", None), STAGE_CHECK_SKIPPED}
    skipped = next(finding for finding in findings if finding.code == "record.check_skipped")
    assert skipped.severity == Severity.info
    assert "stage-document check" in skipped.message


def test_with_no_map_and_no_readable_product_every_missing_document_is_reported(template: Path) -> None:
    (template / "design/product.yaml").write_text("flow: [unclosed\n", encoding="utf-8")
    (template / "design/assembly.yaml").unlink()
    assert found(validate(template)) == {
        ("record.unreadable", "design/product.yaml", None),
        ("record.missing", "design/assembly.yaml", None),
    }


def flow_example() -> dict[str, Any]:
    """The published flow/flow contract's first valid example, which lists each stage's outputs."""
    examples = files("benchhand_contracts") / "examples" / "flow" / "flow.examples.json"
    cases = json.loads(examples.read_text(encoding="utf-8"))["cases"]
    return next(case for case in cases if case["schema_id"] == FLOW_ID)["valid"][0]


def test_a_contract_valid_flow_gives_the_data_model_stage_outputs_and_they_reach_validate(
    template: Path,
) -> None:
    example = flow_example()
    validate_contract(FLOW_ID, example)
    outputs = stage_outputs(FlowDefinition.model_validate(example))
    assert outputs == DATA_MODEL_STAGE_OUTPUTS
    assert validate(at_stage(template, Stage.specify), stage_outputs=outputs) == []
    assert found(validate(at_stage(template, Stage.layout), stage_outputs=outputs)) == {NO_PARTS}


def test_a_flow_that_moves_a_document_to_another_stage_moves_it_in_the_stage_outputs() -> None:
    example = flow_example()
    stages = example["stages"]
    source = next(name for name, stage in stages.items() if stage.get("outputs"))
    target = next(name for name in stages if name != source)
    moved = stages[source]["outputs"].pop(0)
    if not stages[source]["outputs"]:
        stages[source].pop("outputs")  # the schema wants a stage's outputs non-empty, or absent
    stages[target]["outputs"] = [*(stages[target].get("outputs") or []), moved]
    validate_contract(FLOW_ID, example)
    assert DATA_MODEL_STAGE_OUTPUTS[moved] != target
    assert stage_outputs(FlowDefinition.model_validate(example)) == {
        **DATA_MODEL_STAGE_OUTPUTS,
        moved: target,
    }


def test_with_no_stage_output_map_every_missing_document_is_reported_at_every_stage(template: Path) -> None:
    assert found(validate(at_stage(template, Stage.ground))) == {NO_PARTS}
    (template / "design/assembly.yaml").unlink()
    assert found(validate(at_stage(template, Stage.ground))) == {
        ("record.missing", "design/assembly.yaml", None),
        NO_PARTS,
    }
    shutil.rmtree(template / "design/parts")
    assert found(validate(at_stage(template, Stage.intent))) == {
        ("record.missing", "design/assembly.yaml", None),
        ("record.missing", "design/parts", None),
    }


@pytest.mark.parametrize("version", [1, 2, 4, None])
def test_an_unsupported_record_version_is_named_with_the_other_findings_and_nothing_changes(
    lamp_arm: Path, version: int | None
) -> None:
    def set_version(product: dict[str, Any]) -> None:
        product.pop("record_version")
        if version is not None:
            product["record_version"] = version

    edit(lamp_arm, "product.yaml", set_version)
    edit_csv(lamp_arm, "verification.csv", lambda lines: lines.append("REQ-099,T,x,planned,"))
    before = {path: path.read_bytes() for path in lamp_arm.rglob("*") if path.is_file()}

    findings = validate(lamp_arm)

    assert ("record.version_unsupported", "design/product.yaml", "/record_version") in found(findings)
    assert ("verification.unknown_requirement", "design/verification.csv", "/7/requirement") in found(
        findings
    )
    version_finding = next(f for f in findings if f.code == "record.version_unsupported")
    assert version_finding.action is not None and "nothing was changed" in version_finding.action
    assert {path: path.read_bytes() for path in lamp_arm.rglob("*") if path.is_file()} == before


def test_every_finding_meets_the_finding_contract(prototype_lamp_arm: Path, lamp_arm: Path) -> None:
    (lamp_arm / "design/parts/LMP-0011").rename(lamp_arm / "design/parts/LMP-0099")
    edit_csv(lamp_arm, "bom.csv", lambda lines: lines.append(lines[1].replace("LMP-0001", "LMP-0098")))
    edit(lamp_arm, "parts/LMP-0001/part.yaml", lambda part: part["decisions"].append("DR-099"))
    edit(lamp_arm, "assembly.yaml", lambda assembly: assembly["joints"][0].update(parent="LMP-0097"))
    findings = validate(prototype_lamp_arm) + validate(lamp_arm)
    codes = {finding.code for finding in findings}
    assert {
        "record.version_unsupported",
        "record.schema",
        "record.unreadable",
        "part.directory_mismatch",
    } <= codes
    assert {
        "bom.unknown_part",
        "assembly.unknown_part",
        "assembly.joint_reference",
        "decision.reference",
    } <= codes
    for finding in findings:
        validate_contract(FINDING_ID, finding.model_dump(mode="json", exclude_unset=True))
        # a skipped check is named, never blocking; every other finding here blocks
        expected = Severity.info if finding.code == "record.check_skipped" else Severity.error
        assert finding.severity is expected


# --- decisions -----------------------------------------------------------------------------------------


def test_a_part_citing_a_decision_without_a_record_is_rejected(lamp_arm: Path) -> None:
    edit(lamp_arm, "parts/LMP-0001/part.yaml", lambda part: part["decisions"].append("DR-099"))
    assert found(validate(lamp_arm)) == {
        ("decision.reference", "design/parts/LMP-0001/part.yaml", "/decisions/2")
    }


def test_citing_a_decision_the_reader_refuses_names_the_file_and_the_citation(lamp_arm: Path) -> None:
    dr_010 = next((lamp_arm / "design/decisions").glob("DR-010-*.md"))
    dr_010.write_text(dr_010.read_text(encoding="utf-8").replace("status: accepted", "status: APPROVED"))
    assert {(code, path) for code, path, _ in found(validate(lamp_arm))} == {
        ("record.schema", dr_010.relative_to(lamp_arm).as_posix()),
        ("decision.reference", "design/product.yaml"),
    }


@pytest.mark.parametrize(
    ("front", "approves"),
    [
        ({"kind": "design", "status": "accepted"}, True),
        ({"kind": "design", "status": "proposed"}, False),
        ({"kind": "design", "status": "rejected"}, False),
        ({"kind": "gate", "status": "provisional", "gate": "design_freeze", "stage": "design_freeze"}, False),
        ({"kind": "gate", "status": "void", "gate": "design_freeze", "stage": "design_freeze"}, False),
        (
            {
                "kind": "gate",
                "status": "approved",
                "gate": "design_freeze",
                "stage": "design_freeze",
                "approval": {"channel": "chat", "by": "the user", "quote": "Freeze v1."},
            },
            True,
        ),
    ],
)
def test_only_a_gate_approved_or_a_design_accepted_freezes_a_version(
    lamp_arm: Path, front: dict[str, Any], approves: bool
) -> None:
    write_decision(lamp_arm, {"id": "DR-020", "title": "Freeze v1", "date": "2026-11-20", **front})
    frozen = {"version": "v1", "manifest_sha256": "a" * 64, "decision": "DR-020"}
    edit(lamp_arm, "product.yaml", lambda product: product["flow"].update(frozen=frozen))

    expected = (
        set() if approves else {("decision.not_approving", "design/product.yaml", "/flow/frozen/decision")}
    )
    assert found(validate(lamp_arm)) == expected


def test_a_superseded_decision_no_longer_approves_the_flow_profile(lamp_arm: Path) -> None:
    edit(lamp_arm, "product.yaml", lambda product: product["flow"]["profile"].update(decision="DR-003"))
    assert found(validate(lamp_arm)) == {
        ("decision.not_approving", "design/product.yaml", "/flow/profile/decision")
    }


@pytest.mark.parametrize(
    ("policy", "blocks"),
    [
        (None, True),
        ({"policy_version": 1, "default": "chat", "decision": "DR-010"}, True),
        ({"policy_version": 1, "gates": {"parts": {"mode": "auto", "decision": "DR-010"}}}, False),
        ({"policy_version": 1, "default": "auto", "decision": "DR-010"}, False),
        (
            {
                "policy_version": 1,
                "default": "auto",
                "decision": "DR-010",
                "gates": {"parts": {"mode": "ask"}},
            },
            True,
        ),
    ],
)
def test_an_approved_gate_records_its_approval_unless_its_policy_mode_is_auto(
    lamp_arm: Path, policy: dict[str, Any] | None, blocks: bool
) -> None:
    if policy is not None:
        (lamp_arm / "design/policy.yaml").write_text(yaml.safe_dump(policy), encoding="utf-8")
    # parts, not a commitment gate: record/policy 2.0.0 refuses auto on the four commitments (FR-027).
    gate = {"kind": "gate", "status": "approved", "gate": "parts", "stage": "parts"}
    write_decision(lamp_arm, {"id": "DR-021", "title": "Parts", "date": "2026-11-21", **gate})

    expected = (
        {("decision.approval_missing", "design/decisions/DR-021-test.md", "/approval")} if blocks else set()
    )
    # the loaded flow declares `parts`: a policy entry for a gate it doesn't declare exempts nothing
    assert found(validate(lamp_arm, asks_user={"parts": True})) == expected


@pytest.mark.parametrize("policy", [None, {"policy_version": 1, "default": "chat", "decision": "DR-010"}])
def test_an_automatic_approval_does_not_pass_a_gate_that_asks(
    lamp_arm: Path, policy: dict[str, Any] | None
) -> None:
    if policy is not None:
        (lamp_arm / "design/policy.yaml").write_text(yaml.safe_dump(policy), encoding="utf-8")
    gate = {"kind": "gate", "status": "approved", "gate": "layout_freeze", "stage": "layout"}
    approval = {"approval": {"channel": "auto"}}
    write_decision(
        lamp_arm, {"id": "DR-021", "title": "Layout freeze", "date": "2026-11-21", **gate, **approval}
    )
    assert found(validate(lamp_arm)) == {
        ("decision.approval_channel", "design/decisions/DR-021-test.md", "/approval/channel")
    }


@pytest.mark.parametrize("gate", ["design_freeze", "release"])
@pytest.mark.parametrize("policy", [None, {"policy_version": 1, "default": "auto", "decision": "DR-010"}])
def test_a_key_gate_decision_through_channel_auto_is_a_finding_whatever_the_policy_says(
    lamp_arm: Path, gate: str, policy: dict[str, Any] | None
) -> None:
    if policy is not None:
        (lamp_arm / "design/policy.yaml").write_text(yaml.safe_dump(policy), encoding="utf-8")
    front = {"kind": "gate", "status": "approved", "gate": gate, "stage": gate}
    approval = {"approval": {"channel": "auto"}}
    write_decision(lamp_arm, {"id": "DR-021", "title": "Key gate", "date": "2026-11-21", **front, **approval})
    findings = [item for item in validate(lamp_arm) if item.code == "decision.key_gate_auto"]
    assert found(validate(lamp_arm)) == {
        ("decision.key_gate_auto", "design/decisions/DR-021-test.md", "/approval/channel")
    }
    (finding,) = findings
    assert gate in finding.message
    assert "DR-021" not in finding.message
    assert finding.subject == "DR-021"


@pytest.mark.parametrize("gate", ["layout_freeze", "design_freeze"])
def test_a_void_with_an_approval_through_channel_auto_is_one_finding(lamp_arm: Path, gate: str) -> None:
    """FR-047: a VOID the user names carries the user's approval, and the engine's own VOID carries none."""
    front = {
        "kind": "gate",
        "status": "void",
        "gate": gate,
        "stage": "layout",
        "approval": {"channel": "auto"},
    }
    write_decision(lamp_arm, {"id": "DR-021", "title": "Withdrawn", "date": "2026-11-21", **front})

    findings = [item for item in validate(lamp_arm) if item.code == "decision.void_auto"]

    assert [(item.path, item.pointer) for item in findings] == [
        ("design/decisions/DR-021-test.md", "/approval/channel")
    ]


@pytest.mark.parametrize("gate", ["layout_freeze", "design_freeze"])
def test_a_void_through_channel_auto_is_one_void_auto_finding_with_the_policy_past_a_work_bound(
    lamp_arm: Path, gate: str
) -> None:
    """FR-047 holds whatever the policy says, or whether it could be read; a key gate adds no second finding."""
    (lamp_arm / "design/policy.yaml").write_bytes(b"#" * (MAX_TEXT_BYTES + 1))
    front = {
        "kind": "gate",
        "status": "void",
        "gate": gate,
        "stage": "layout",
        "approval": {"channel": "auto"},
    }
    write_decision(lamp_arm, {"id": "DR-021", "title": "Withdrawn", "date": "2026-11-21", **front})

    findings = [item for item in validate(lamp_arm) if item.code == "decision.void_auto"]

    assert [(item.path, item.pointer) for item in findings] == [
        ("design/decisions/DR-021-test.md", "/approval/channel")
    ]


def test_a_void_with_a_person_approval_or_none_is_no_finding(lamp_arm: Path) -> None:
    person = {"channel": "chat", "by": "the user", "quote": "Withdraw the freeze."}
    front = {"kind": "gate", "status": "void", "gate": "layout_freeze", "stage": "layout"}
    write_decision(lamp_arm, {"id": "DR-021", "title": "Withdrawn", "date": "2026-11-21", **front})
    write_decision(
        lamp_arm,
        {"id": "DR-022", "title": "Withdrawn too", "date": "2026-11-21", **front, "approval": person},
    )

    assert found(validate(lamp_arm)) == set()


def test_a_middle_gate_decision_through_channel_auto_is_fine_under_a_cited_auto_policy(
    lamp_arm: Path,
) -> None:
    policy = {"policy_version": 1, "default": "auto", "decision": "DR-010"}
    (lamp_arm / "design/policy.yaml").write_text(yaml.safe_dump(policy), encoding="utf-8")
    front = {"kind": "gate", "status": "approved", "gate": "parts", "stage": "parts"}
    approval = {"approval": {"channel": "auto"}}
    write_decision(lamp_arm, {"id": "DR-021", "title": "Parts", "date": "2026-11-21", **front, **approval})
    assert found(validate(lamp_arm)) == set()


def test_supersedes_must_name_another_existing_decision(lamp_arm: Path) -> None:
    gate = {"kind": "gate", "status": "void", "gate": "layout_freeze", "stage": "layout"}
    write_decision(
        lamp_arm,
        {
            "id": "DR-022",
            "title": "Void layout freeze",
            "date": "2026-11-22",
            **gate,
            "supersedes": ["DR-022", "DR-098"],
        },
    )
    assert found(validate(lamp_arm)) == {
        ("decision.reference", "design/decisions/DR-022-test.md", "/supersedes/0"),
        ("decision.reference", "design/decisions/DR-022-test.md", "/supersedes/1"),
    }


# --- parts ----------------------------------------------------------------------------------------------


@pytest.mark.parametrize("render", ["shown", "ghost", "hidden"])
def test_a_part_names_how_a_render_draws_it(lamp_arm: Path, render: str) -> None:
    edit(lamp_arm, "parts/LMP-0003/part.yaml", lambda part: part.update(render=render))
    assert validate(lamp_arm) == []


def test_a_render_default_other_than_shown_ghost_or_hidden_is_refused(lamp_arm: Path) -> None:
    edit(lamp_arm, "parts/LMP-0003/part.yaml", lambda part: part.update(render="transparent"))
    part_findings = {
        item for item in found(validate(lamp_arm)) if item[1] == "design/parts/LMP-0003/part.yaml"
    }
    assert part_findings == {("record.schema", "design/parts/LMP-0003/part.yaml", "/render")}


REJECTED = "example-value"
GENERATED_STEP = {
    "origin": "generated",
    "sha256": "9e4d1a7c3f0b6e2d8a5c1f4b7e0d3a6c9f2b5e8d1a4c7f0b3e6d9a2c5f8b1e4d",
    "artifact": "parts/LMP-0005/sources/head.step",
    "verified": {
        "kind": "test",
        "reference": "Overlay test report",
        "url": REJECTED,
        "accessed": "2026-11-28",
    },
}


@pytest.mark.parametrize(
    ("part_number", "change", "pointer"),
    [pytest.param("LMP-0003", lambda part: part.update(rev=REJECTED), "/rev", id="legacy-revision")],
)
def test_a_record_schema_refusal_names_the_pointer_and_quotes_the_rejected_scalar(
    lamp_arm: Path, part_number: str, change: Callable[[Any], None], pointer: str
) -> None:
    """FR-082: a pattern refusal names the field by its pointer and the rule by its location, and quotes the
    rejected scalar."""
    path = f"design/parts/{part_number}/part.yaml"
    edit(lamp_arm, path.removeprefix("design/"), change)
    findings = [finding for finding in validate(lamp_arm) if finding.path == path]
    assert {(finding.code, finding.pointer) for finding in findings} == {("record.schema", pointer)}
    with pytest.raises(RecordError) as raised:
        load_record(lamp_arm)
    assert pointer in str(raised.value)
    for text in (findings[0].message, str(raised.value)):
        assert f"the value doesn't match the field's rule: \"{REJECTED}\" (record/" in text, text


def test_a_record_url_refusal_names_the_pointer_and_quotes_nothing(lamp_arm: Path) -> None:
    """A URL's value can hold userinfo, so no finding of a URL field quotes it, whichever rule refuses it."""
    path = "design/parts/LMP-0005/part.yaml"
    pointer = "/bought_geometry/step/verified/url"
    edit(
        lamp_arm,
        "parts/LMP-0005/part.yaml",
        lambda part: part.update(bought_geometry={"step": GENERATED_STEP}),
    )
    findings = [finding for finding in validate(lamp_arm) if finding.path == path]
    assert {(finding.code, finding.pointer) for finding in findings} == {("record.schema", pointer)}
    with pytest.raises(RecordError) as raised:
        load_record(lamp_arm)
    assert pointer in str(raised.value)
    assert REJECTED not in str(raised.value) + "".join(finding.message for finding in findings)


# --- BOM ------------------------------------------------------------------------------------------------


def test_a_bom_row_must_name_a_part_record_unless_it_is_an_assembly(lamp_arm: Path) -> None:
    def add_rows(lines: list[str]) -> None:
        lines.insert(1, "0,LMP-0100,X1,1,Lamp arm,,,,,,pcs,,,,,,")
        lines.append("1,LMP-0098,X1,1,Ghost,PETG,fdm,make,,1,pcs,,,,,,")

    edit_csv(lamp_arm, "bom.csv", add_rows)
    assert found(validate(lamp_arm)) == {("bom.unknown_part", "design/bom.csv", "/12/PN")}


def test_a_bom_row_states_what_its_part_record_states(lamp_arm: Path) -> None:
    edit(lamp_arm, "parts/LMP-0002/part.yaml", lambda part: part.update(title="Lower arm", mass_target=150))
    assert found(validate(lamp_arm)) == {
        ("bom.mismatch", "design/bom.csv", "/1/title"),
        ("bom.mismatch", "design/bom.csv", "/1/mass"),
    }


def test_bom_procurement_columns_follow_the_part_procurement(lamp_arm: Path) -> None:
    edit(lamp_arm, "parts/LMP-0008/part.yaml", lambda part: part["procurement"].update(designation="other"))
    assert found(validate(lamp_arm)) == {("bom.mismatch", "design/bom.csv", "/2/designation")}


RING = {
    "kind": "standard_designation",
    "standard": "DIN 471",
    "size": "5",
    "length": 0.6,
    "property_class": "spring steel C60S",
    "finish": "phosphated and oiled",
}
RING_LINE = "DIN 471 5x0.6, spring steel C60S, phosphated and oiled"


def ring_purchase(part: dict[str, Any]) -> dict[str, Any]:
    return part["intent"]["route"][0]["purchase"]


def designate(root: Path, designation: dict[str, Any], **procurement: Any) -> None:
    """Make LMP-0011 a commodity item bought by `designation` alone: no designation text, manufacturer or
    identity, and `procurement` added to its procurement."""

    def change(part: dict[str, Any]) -> None:
        for key in ("designation", "manufacturer"):
            part["procurement"].pop(key)
        part["procurement"].update(procurement)
        purchase = ring_purchase(part)
        purchase.pop("identity")
        purchase["designation"] = designation

    edit(root, "parts/LMP-0011/part.yaml", change)


def edit_bom_row(root: Path, pn: str, **cells: str) -> None:
    file = root / "design/bom.csv"
    rows = list(csv.DictReader(file.read_text(encoding="utf-8").splitlines()))
    for row in rows:
        if row["PN"] == pn:
            row.update(cells)
    with file.open("w", encoding="utf-8", newline="") as out:
        writer = csv.DictWriter(out, fieldnames=list(rows[0]), lineterminator="\n")
        writer.writeheader()
        writer.writerows(rows)


def test_a_designation_only_part_states_its_order_line_in_the_bom(lamp_arm: Path) -> None:
    designate(lamp_arm, RING)
    edit_bom_row(lamp_arm, "LMP-0011", designation=RING_LINE, manufacturer="")
    assert validate(lamp_arm) == []
    edit_bom_row(lamp_arm, "LMP-0011", designation="")
    assert found(validate(lamp_arm)) == {("bom.mismatch", "design/bom.csv", "/8/designation")}


@pytest.mark.parametrize(
    ("designation", "procurement"),
    [
        pytest.param({**RING, "length": "not_applicable"}, {}, id="ineligible"),
        pytest.param(RING, {"open": {"manufacturer_part_number": "not chosen"}}, id="unresolved"),
    ],
)
def test_an_ineligible_or_unresolved_designation_leaves_the_bom_designation_empty(
    lamp_arm: Path, designation: dict[str, Any], procurement: dict[str, Any]
) -> None:
    designate(lamp_arm, designation, **procurement)
    edit_bom_row(lamp_arm, "LMP-0011", designation="", manufacturer="")
    assert validate(lamp_arm) == []


def test_the_designation_text_of_the_part_wins_over_its_order_line(lamp_arm: Path) -> None:
    edit(lamp_arm, "parts/LMP-0011/part.yaml", lambda part: ring_purchase(part).update(designation=RING))
    assert validate(lamp_arm) == []


def test_a_purchase_without_an_identity_or_a_designation_is_refused(lamp_arm: Path) -> None:
    edit(lamp_arm, "parts/LMP-0011/part.yaml", lambda part: ring_purchase(part).pop("identity"))
    part_findings = {
        item for item in found(validate(lamp_arm)) if item[1] == "design/parts/LMP-0011/part.yaml"
    }
    assert part_findings == {("record.schema", "design/parts/LMP-0011/part.yaml", "/intent/route/0/purchase")}


def test_bom_levels_start_at_0_or_1_and_never_skip_a_depth(lamp_arm: Path) -> None:
    edit_csv(lamp_arm, "bom.csv", lambda lines: lines.__setitem__(2, "3" + lines[2][1:]))
    assert found(validate(lamp_arm)) == {("bom.level", "design/bom.csv", "/1/level")}


def test_the_bom_quantity_matches_the_number_of_occurrences(lamp_arm: Path) -> None:
    edit_csv(lamp_arm, "bom.csv", lambda lines: lines.__setitem__(9, lines[9].replace(",X1,3,", ",X1,2,")))
    [finding] = validate(lamp_arm)
    assert (finding.code, finding.pointer, finding.subject) == ("bom.quantity", "/8/qty", "LMP-0011")
    assert "@ring-base, @ring-elbow, @ring-head" in finding.message


# --- completeness (FR-016 to FR-018, FR-043) ------------------------------------------------------------

COMPLETENESS_CHECKS = (UNUSED_CHECK, BOM_ROW_CHECK)
UNUSED_PART = "record.unused_part"
MISSING_PART = "bom.missing_part"
COMPLETENESS_CODES = {UNUSED_PART, MISSING_PART}


def add_part_folder(root: Path, pn: str, text: str | None = None) -> None:
    """A part folder `pn`, a copy of LMP-0001 under its own PN, or holding the part.yaml `text`."""
    folder = root / "design/parts" / pn
    shutil.copytree(root / "design/parts/LMP-0001", folder)
    part = folder / "part.yaml"
    if text is None:
        text = part.read_text(encoding="utf-8").replace("PN: LMP-0001\n", f"PN: {pn}\n")
    part.write_text(text, encoding="utf-8")


def delete_bom_rows(root: Path, *pns: str) -> None:
    edit_csv(
        root,
        "bom.csv",
        lambda lines: lines.__setitem__(
            slice(None), [line for line in lines if line.split(",")[1] not in pns]
        ),
    )


def completeness_skips(findings: list[Finding]) -> list[tuple[str | None, str]]:
    """(path, check) of each `record.check_skipped` that names a completeness check."""
    return [
        (finding.path, check)
        for finding in findings
        if finding.code == "record.check_skipped"
        for check in COMPLETENESS_CHECKS
        if finding.message.startswith(f"{check} skipped")
    ]


def test_an_unused_part_folder_and_a_placed_part_without_a_bom_row_each_give_one_finding(
    lamp_arm: Path,
) -> None:
    bom = (lamp_arm / "design/bom.csv").read_text(encoding="utf-8")
    add_part_folder(lamp_arm, "LMP-0012")
    place_with_role(lamp_arm, "LMP-0013", "context")  # context and tooling place no part number needing a row
    place_with_role(lamp_arm, "LMP-0014", "tooling")
    delete_bom_rows(
        lamp_arm, "LMP-0011", "LMP-0001"
    )  # LMP-0011 placed by three explicit occurrences, LMP-0001 by none
    findings = validate(lamp_arm)
    assert [(finding.code, finding.path, finding.subject, finding.message) for finding in findings] == [
        (
            UNUSED_PART,
            "design/parts/LMP-0012",
            "LMP-0012",
            "part folder design/parts/LMP-0012 is used by no occurrence in design/assembly.yaml",
        ),
        (
            MISSING_PART,
            "design/bom.csv",
            "LMP-0001",
            "LMP-0001 is placed in design/assembly.yaml but has no row in design/bom.csv",
        ),
        (
            MISSING_PART,
            "design/bom.csv",
            "LMP-0011",
            "LMP-0011 is placed in design/assembly.yaml but has no row in design/bom.csv",
        ),
    ]

    shutil.rmtree(lamp_arm / "design/parts/LMP-0012")
    (lamp_arm / "design/bom.csv").write_text(bom, encoding="utf-8")
    assert validate(lamp_arm) == []


def place_with_role(root: Path, pn: str, role: str) -> None:
    """A part folder `pn` placed by one explicit occurrence of `role`, in the arm subassembly."""
    add_part_folder(root, pn)

    def place(assembly: dict[str, Any]) -> None:
        assembly["occurrences"].append({"id": f"{role}-one", "PN": pn, "role": role})
        assembly["subassemblies"][1]["occurrences"].append(f"@{role}-one")

    edit(root, "assembly.yaml", place)


def test_only_a_product_or_kit_occurrence_places_a_part_number_needing_a_bom_row(lamp_arm: Path) -> None:
    for pn, role in (
        ("LMP-0013", "context"),
        ("LMP-0014", "tooling"),
        ("LMP-0015", "product"),
        ("LMP-0016", "kit"),
    ):
        place_with_role(lamp_arm, pn, role)
    findings = validate(lamp_arm)
    assert [(f.code, f.subject) for f in findings if f.code == MISSING_PART] == [
        (MISSING_PART, "LMP-0015"),
        (MISSING_PART, "LMP-0016"),
    ]
    assert UNUSED_PART not in {f.code for f in findings}


def test_completeness_takes_each_role_from_the_role_resolver(
    lamp_arm: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    place_with_role(lamp_arm, "LMP-0013", "context")
    read = read_record(lamp_arm)
    assert read.assembly is not None
    placed, _ = inventory(read.assembly, read.parts)
    assert completeness(read, placed).missing_bom_rows == frozenset()
    real = roles.resolve_occurrences
    calls: list[str] = []

    def as_product(*args: Any) -> Any:
        calls.append("resolved")
        return {ident: dataclasses.replace(found, role=Role.product) for ident, found in real(*args).items()}

    monkeypatch.setattr(roles, "resolve_occurrences", as_product)
    assert completeness(read, placed).missing_bom_rows == {"LMP-0013"}
    assert calls == ["resolved"]


def test_validate_gives_the_completeness_sets_of_the_shared_function(lamp_arm: Path) -> None:
    add_part_folder(lamp_arm, "LMP-0012")
    add_part_folder(lamp_arm, "LMP-0013")
    delete_bom_rows(lamp_arm, "LMP-0011", "LMP-0004")
    place_with_role(lamp_arm, "LMP-0014", "context")
    read = read_record(lamp_arm)
    assert read.assembly is not None
    placed, _ = inventory(read.assembly, read.parts)
    shared = completeness(read, placed)
    findings = validate(lamp_arm)
    unused = {finding.subject for finding in findings if finding.code == UNUSED_PART}
    missing = {finding.subject for finding in findings if finding.code == MISSING_PART}
    assert unused == shared.unused_parts == {"LMP-0012", "LMP-0013"}
    assert missing == shared.missing_bom_rows == {"LMP-0004", "LMP-0011"}


def repeat_an_occurrence_id(root: Path) -> None:
    edit(
        root,
        "assembly.yaml",
        lambda assembly: assembly["occurrences"].append(dict(assembly["occurrences"][0])),
    )


def make_assembly_unreadable(root: Path) -> None:
    (root / "design/assembly.yaml").write_text("joints: [\n", encoding="utf-8")


ASSEMBLY_UNAVAILABLE = {
    "unreadable": (make_assembly_unreadable, "record.unreadable"),
    "refused": (repeat_an_occurrence_id, "assembly.occurrence"),
}


def test_completeness_with_assembly_yaml_missing_names_both_checks_as_skipped_and_no_part_unused(
    lamp_arm: Path,
) -> None:
    (lamp_arm / "design/assembly.yaml").unlink()
    findings = validate(at_stage(lamp_arm, Stage.layout), stage_outputs=SHIPPED_OUTPUTS)
    assert ("record.missing", "design/assembly.yaml", None) in found(findings)
    assert completeness_skips(findings) == [("design/assembly.yaml", check) for check in COMPLETENESS_CHECKS]
    assert COMPLETENESS_CODES.isdisjoint(finding.code for finding in findings)


@pytest.mark.parametrize(("spoil", "cause"), ASSEMBLY_UNAVAILABLE.values(), ids=ASSEMBLY_UNAVAILABLE.keys())
def test_completeness_with_assembly_yaml_unreadable_or_refused_keeps_its_finding_and_names_both_skips(
    lamp_arm: Path, spoil: Callable[[Path], None], cause: str
) -> None:
    add_part_folder(lamp_arm, "LMP-0012")
    delete_bom_rows(lamp_arm, "LMP-0011")
    spoil(lamp_arm)
    findings = validate(lamp_arm)
    assert cause in {finding.code for finding in findings if finding.path == "design/assembly.yaml"}
    assert completeness_skips(findings) == [("design/assembly.yaml", check) for check in COMPLETENESS_CHECKS]
    assert COMPLETENESS_CODES.isdisjoint(finding.code for finding in findings)


@pytest.mark.parametrize("bom", [None, "level,PN,qty\n1,LMP-0001,one\n"], ids=["missing", "unreadable"])
def test_completeness_with_bom_csv_missing_or_unreadable_skips_only_the_bom_row_check(
    lamp_arm: Path, bom: str | None
) -> None:
    add_part_folder(lamp_arm, "LMP-0012")
    if bom is None:
        (lamp_arm / "design/bom.csv").unlink()
    else:
        (lamp_arm / "design/bom.csv").write_text(bom, encoding="utf-8")
    findings = validate(lamp_arm)
    assert any(
        finding.path == "design/bom.csv" and finding.severity is Severity.error for finding in findings
    )
    assert completeness_skips(findings) == [("design/bom.csv", BOM_ROW_CHECK)]
    assert [
        (finding.code, finding.subject) for finding in findings if finding.code in COMPLETENESS_CODES
    ] == [(UNUSED_PART, "LMP-0012")]


@pytest.mark.parametrize("role", ["context", "tooling"])
def test_bom_csv_missing_still_names_the_skip_when_every_occurrence_is_context_or_tooling(
    lamp_arm: Path, role: str
) -> None:
    def only_unbilled(assembly: dict[str, Any]) -> None:
        for occurrence in assembly["occurrences"]:
            occurrence["role"] = role
        for sub in assembly["subassemblies"]:
            for pn in sub.pop("parts"):
                ident = f"{role}-{pn.lower()}"
                assembly["occurrences"].append({"id": ident, "PN": pn, "role": role})
                sub.setdefault("occurrences", []).append(f"@{ident}")

    edit(lamp_arm, "assembly.yaml", only_unbilled)
    (lamp_arm / "design/bom.csv").unlink()
    findings = validate(lamp_arm)
    assert completeness_skips(findings) == [("design/bom.csv", BOM_ROW_CHECK)]
    assert MISSING_PART not in {finding.code for finding in findings}


def test_completeness_leaves_a_part_folder_whose_part_yaml_does_not_read_to_the_reader(
    lamp_arm: Path,
) -> None:
    add_part_folder(lamp_arm, "LMP-0012", text="PN: [\n")
    findings = validate(lamp_arm)
    assert [finding.path for finding in findings] == ["design/parts/LMP-0012/part.yaml"]
    assert findings[0].severity is Severity.error


def place_implicitly(pn: str) -> Callable[[Any], None]:
    return lambda assembly: assembly["subassemblies"][1]["parts"].append(pn)


def test_a_part_number_placed_in_a_parts_list_with_no_part_record_and_no_bom_row_is_one_missing_part(
    lamp_arm: Path,
) -> None:
    edit(lamp_arm, "assembly.yaml", place_implicitly("LMP-0099"))
    findings = validate(lamp_arm)
    assert [(finding.code, finding.path, finding.subject, finding.message) for finding in findings] == [
        (
            MISSING_PART,
            "design/bom.csv",
            "LMP-0099",
            "LMP-0099 is placed in design/assembly.yaml but has no row in design/bom.csv",
        )
    ]


def test_an_explicit_occurrence_of_a_part_with_no_record_is_the_assembly_rules_finding_only(
    lamp_arm: Path,
) -> None:
    def place(assembly: dict[str, Any]) -> None:
        assembly["occurrences"].append({"id": "ghost", "PN": "LMP-0099"})
        assembly["subassemblies"][1]["occurrences"].append("@ghost")

    edit(lamp_arm, "assembly.yaml", place)
    findings = validate(lamp_arm)
    assert [(finding.code, finding.subject) for finding in findings] == [
        ("assembly.unknown_part", "LMP-0099")
    ]


def test_a_placed_part_whose_part_yaml_does_not_read_is_the_readers_finding_only(lamp_arm: Path) -> None:
    (lamp_arm / "design/parts/LMP-0004/part.yaml").write_text("PN: [\n", encoding="utf-8")
    delete_bom_rows(lamp_arm, "LMP-0004")
    findings = validate(lamp_arm)
    assert "design/parts/LMP-0004/part.yaml" in {finding.path for finding in findings}
    assert COMPLETENESS_CODES.isdisjoint(finding.code for finding in findings)


@pytest.mark.parametrize("stage", [Stage.ground, Stage.layout])
def test_the_template_placeholder_prt_0001_needs_no_bom_row(template: Path, stage: Stage) -> None:
    findings = validate(at_stage(template, stage), stage_outputs=SHIPPED_OUTPUTS)
    assert [finding.code for finding in findings] == ([] if stage is Stage.ground else ["record.no_parts"])


def test_completeness_names_no_skip_when_no_part_could_be_placed(template: Path) -> None:
    """The template places PRT-0001, a placeholder with no part record yet, so it needs no BOM row."""
    (template / "design/bom.csv").unlink()
    assert found(validate(template)) == {("record.missing", "design/bom.csv", None), NO_PARTS}
    (template / "design/assembly.yaml").unlink()
    assert completeness_skips(validate(template)) == []


# --- verification ---------------------------------------------------------------------------------------


def test_each_requirement_has_one_verification_row_and_each_row_a_requirement(lamp_arm: Path) -> None:
    def rows(lines: list[str]) -> None:
        lines.append(lines[1])
        lines.append(lines[1].replace("REQ-001", "REQ-099"))
        del lines[2]  # REQ-002

    edit_csv(lamp_arm, "verification.csv", rows)
    assert found(validate(lamp_arm)) == {
        ("verification.duplicate", "design/verification.csv", "/6/requirement"),
        ("verification.unknown_requirement", "design/verification.csv", "/7/requirement"),
        ("verification.missing", "design/verification.csv", None),
    }


def test_a_requirement_id_given_twice_is_reported_at_the_later_requirement(lamp_arm: Path) -> None:
    def duplicate(requirements: dict[str, Any]) -> None:
        requirements["requirements"][1]["id"] = requirements["requirements"][0]["id"]

    edit(lamp_arm, "requirements.yaml", duplicate)
    assert found(validate(lamp_arm)) >= {
        ("requirements.duplicate", "design/requirements.yaml", "/requirements/1/id"),
    }


# --- the verification matrix by header name (IR-056; spec 007 FR-001 to FR-003) --------------------------

MATRIX = "design/verification.csv"


def matrix_rows(root: Path) -> list[dict[str, str]]:
    with (root / MATRIX).open(encoding="utf-8", newline="") as stream:
        return list(csv.DictReader(stream))


def write_matrix(root: Path, header: list[str], rows: list[list[str]], *, bom: bool = False) -> None:
    with (root / MATRIX).open("w", encoding="utf-8-sig" if bom else "utf-8", newline="") as stream:
        writer = csv.writer(stream, lineterminator="\n")
        writer.writerow(header)
        writer.writerows(rows)


def in_order(rows: list[dict[str, str]], header: list[str]) -> list[list[str]]:
    return [[row[name] for name in header] for row in rows]


def shown(finding: Finding) -> tuple[str, str, str | None, int | None, str | None, str | None]:
    return (
        finding.code,
        finding.severity.value,
        finding.path,
        finding.line,
        finding.pointer,
        finding.subject,
    )


def test_shuffled_columns_and_a_byte_order_mark_read_every_row_and_a_missing_column_is_one_named_finding(
    lamp_arm: Path,
) -> None:
    rows = matrix_rows(lamp_arm)
    shuffled = ["evidence", "result", "criteria", "requirement", "method"]
    write_matrix(lamp_arm, shuffled, in_order(rows, shuffled), bom=True)
    assert (lamp_arm / MATRIX).read_bytes().startswith(b"\xef\xbb\xbfevidence,")
    assert validate(lamp_arm) == []
    assert [row.requirement for row in load_record(lamp_arm).verification] == [r["requirement"] for r in rows]

    without_method = ["evidence", "result", "criteria", "requirement"]
    extra = {"requirement": "REQ-099", "method": "T", "criteria": "x", "result": "planned", "evidence": ""}
    write_matrix(lamp_arm, without_method, in_order([*rows, extra], without_method), bom=True)
    findings = validate(lamp_arm)

    assert [shown(finding) for finding in findings] == [
        ("record.csv_columns", "error", MATRIX, 1, None, "method"),
        ("record.check_skipped", "info", MATRIX, 1, None, "method"),  # the row contract
        # every row is still read: the requirement ids are still checked
        ("verification.unknown_requirement", "error", MATRIX, None, "/7/requirement", None),
        # no row is contract-valid, so coverage names its skip instead of calling every requirement missing
        ("record.check_skipped", "info", MATRIX, 1, None, "method"),
    ]
    assert "method" in findings[0].message
    assert "row contract" in findings[1].message
    assert "verification coverage" in findings[3].message
    for finding in findings:
        validate_contract(FINDING_ID, finding.model_dump(mode="json", exclude_unset=True))


@pytest.mark.parametrize(
    "optional", [["reason"], ["decision"], ["reason", "decision"], ["decision", "reason"]], ids="+".join
)
def test_csv_header_with_reason_or_decision_reports_neither_as_extra(
    lamp_arm: Path, optional: list[str]
) -> None:
    header = [*optional, "requirement", "method", "criteria", "result", "evidence"]
    rows = [{**row, "reason": "", "decision": ""} for row in matrix_rows(lamp_arm)]
    write_matrix(lamp_arm, header, in_order(rows, header))
    assert validate(lamp_arm) == []


def test_csv_header_naming_an_unknown_column_is_one_named_finding_and_every_row_still_counts(
    lamp_arm: Path,
) -> None:
    rows = [{**row, "notes": "n"} for row in matrix_rows(lamp_arm)]
    header = ["requirement", "notes", "method", "criteria", "result", "evidence"]
    write_matrix(lamp_arm, header, in_order(rows, header))
    findings = validate(lamp_arm)
    assert [shown(finding) for finding in findings] == [
        ("record.csv_columns", "error", MATRIX, 1, None, "notes")
    ]
    assert findings[0].message.startswith("notes is no verification matrix column")


@pytest.mark.parametrize(
    "name",
    ["/private/example", "x" * 200, "notes\\x", "~notes", "notes\x07"],
    ids=["path", "200-characters", "backslash", "tilde", "control"],
)
def test_csv_header_naming_an_unknown_column_that_is_not_plain_names_it_by_position(
    lamp_arm: Path, name: str
) -> None:
    header = ["requirement", "method", "criteria", name, "result", "evidence"]
    rows = [
        [*cells[:3], "", *cells[3:]] for cells in in_order(matrix_rows(lamp_arm), [*header[:3], *header[4:]])
    ]
    write_matrix(lamp_arm, header, rows)
    findings = validate(lamp_arm)
    assert [shown(finding) for finding in findings] == [
        ("record.csv_columns", "error", MATRIX, 1, None, "column 4")
    ]
    assert findings[0].message.startswith("column 4 is no verification matrix column")
    assert name not in findings[0].model_dump_json()


def test_csv_header_naming_an_unknown_column_of_forty_plain_characters_echoes_it(lamp_arm: Path) -> None:
    name = "Test notes v2.1_draft - " + "x" * 16
    header = ["requirement", "method", "criteria", "result", "evidence", name]
    rows = [[*cells, ""] for cells in in_order(matrix_rows(lamp_arm), header[:5])]
    write_matrix(lamp_arm, header, rows)
    [finding] = validate(lamp_arm)
    assert (len(name), finding.subject) == (40, name)
    assert finding.message.startswith(f"{name} is no verification matrix column")


def test_csv_header_naming_result_twice_skips_each_check_that_needs_it_and_counts_no_row(
    lamp_arm: Path,
) -> None:
    header = ["requirement", "method", "criteria", "result", "evidence", "result"]
    rows = [[*cells, "pass"] for cells in in_order(matrix_rows(lamp_arm), header[:5])]
    write_matrix(lamp_arm, header, rows)
    findings = validate(lamp_arm)

    assert [shown(finding) for finding in findings] == [
        ("record.csv_columns", "error", MATRIX, 1, None, "result"),
        ("record.check_skipped", "info", MATRIX, 1, None, "result"),  # the row contract
        ("record.check_skipped", "info", MATRIX, 1, None, "result"),  # coverage
        ("record.check_skipped", "info", MATRIX, 1, None, "result"),  # is an empty evidence cell's row pass?
    ]
    assert ["row contract" in findings[1].message, "coverage" in findings[2].message] == [True, True]
    assert "verification evidence" in findings[3].message
    matrix = read_record(lamp_arm).matrix
    assert matrix is not None and len(matrix.rows) == 7
    # no row counts toward coverage, and the strict record the assessment takes is refused
    assert [row.model for row in matrix.rows] == [None] * 7
    assert all("result" not in row.cells for row in matrix.rows)
    with pytest.raises(RecordColumnError):
        load_record(lamp_arm)


def test_csv_header_naming_reason_twice_still_reports_the_waived_row_lacking_its_decision(
    lamp_arm: Path,
) -> None:
    header = ["requirement", "method", "criteria", "result", "evidence", "reason", "reason"]
    rows = [[*cells, "", ""] for cells in in_order(matrix_rows(lamp_arm), header[:5])]
    rows[3][3:] = ["waived", "", "Too short a run.", "Another reason."]  # REQ-004: which reason?
    write_matrix(lamp_arm, header, rows)
    findings = validate(lamp_arm)

    # the ambiguous reason is no schema finding and the row contract names its skip, but the decision the
    # waived row lacks has nothing to do with the reason column, so it is still reported
    assert [shown(finding) for finding in findings] == [
        ("record.csv_columns", "error", MATRIX, 1, None, "reason"),
        ("record.schema", "error", MATRIX, None, "/3", None),
        ("record.check_skipped", "info", MATRIX, 1, None, "reason"),
        ("verification.missing", "error", MATRIX, None, None, "REQ-004"),
    ]
    assert findings[1].message.startswith(
        "'decision' is a required property (record/verification-row.schema.json#/"
    )
    assert findings[3].message == "requirement REQ-004 has no verification row that meets its contract"


def test_csv_header_naming_reason_twice_reports_no_fault_of_a_waived_row_that_states_its_decision(
    lamp_arm: Path,
) -> None:
    header = ["requirement", "method", "criteria", "result", "evidence", "reason", "decision", "reason"]
    rows = [[*cells, "", "", ""] for cells in in_order(matrix_rows(lamp_arm), header[:5])]
    rows[3][3:] = ["waived", "", "Too short a run.", "DR-004", "Another reason."]
    write_matrix(lamp_arm, header, rows)
    codes = [(finding.code, finding.pointer) for finding in validate(lamp_arm)]
    assert ("record.schema", "/3") not in codes
    assert ("verification.missing", None) in codes  # an ambiguous row still counts toward no coverage


def test_csv_header_missing_result_names_the_row_contract_skip_and_the_coverage_skip(lamp_arm: Path) -> None:
    header = ["requirement", "method", "criteria", "evidence"]
    write_matrix(lamp_arm, header, in_order(matrix_rows(lamp_arm), header))
    findings = validate(lamp_arm)
    assert [shown(finding) for finding in findings] == [
        ("record.csv_columns", "error", MATRIX, 1, None, "result"),
        ("record.check_skipped", "info", MATRIX, 1, None, "result"),
        ("record.check_skipped", "info", MATRIX, 1, None, "result"),
        ("record.check_skipped", "info", MATRIX, 1, None, "result"),
    ]
    # without result, a waived or not_applicable row's reason and decision rules can't run: that is named
    assert "row contract" in findings[1].message and "missing" in findings[1].message
    assert "coverage" in findings[2].message
    # nor can an empty evidence cell be judged, since whether its row states pass is unknown
    assert "verification evidence" in findings[3].message


def test_csv_header_with_a_trailing_comma_names_its_empty_column_by_position(lamp_arm: Path) -> None:
    rows = matrix_rows(lamp_arm)
    header = ["requirement", "method", "criteria", "result", "evidence"]
    write_matrix(lamp_arm, [*header, ""], [[*cells, ""] for cells in in_order(rows, header)])
    findings = validate(lamp_arm)
    assert [shown(finding) for finding in findings] == [
        ("record.csv_columns", "error", MATRIX, 1, None, "column 6")
    ]
    validate_contract(FINDING_ID, findings[0].model_dump(mode="json", exclude_unset=True))


@pytest.mark.parametrize("text", ["", "\ufeff", "\n\n"], ids=["empty", "only-a-bom", "blank-lines"])
def test_csv_header_missing_from_an_empty_matrix_names_each_required_column_and_raises_nothing(
    lamp_arm: Path, text: str
) -> None:
    (lamp_arm / MATRIX).write_text(text, encoding="utf-8")
    findings = validate(lamp_arm)
    required = ["requirement", "method", "criteria", "result", "evidence"]
    columns = [("record.csv_columns", "error", MATRIX, 1, None, column) for column in required]
    skips = [
        ("record.check_skipped", "info", MATRIX, 1, None, column)
        # the row contract, requirement ids, coverage, criteria drift
        for column in [*required, "requirement", *required, "requirement", "criteria"]
    ]
    assert [shown(finding) for finding in findings] == columns + skips


def test_csv_row_width_of_a_short_and_a_long_row_is_one_finding_each_and_neither_row_counts(
    lamp_arm: Path,
) -> None:
    header = ["requirement", "method", "criteria", "result", "evidence"]
    rows = in_order(matrix_rows(lamp_arm), header)
    rows[0] = rows[0][:4]  # REQ-001 without its evidence field
    rows[1] = [*rows[1][:4], "photos/elbow.jpg", "surplus"]  # REQ-002 with one field too many
    write_matrix(lamp_arm, header, rows)
    findings = validate(lamp_arm)

    assert [shown(finding) for finding in findings] == [
        ("record.csv_row_width", "error", MATRIX, 2, "/0", "0"),
        ("record.csv_row_width", "error", MATRIX, 3, "/1", "1"),
        ("verification.missing", "error", MATRIX, None, None, "REQ-001"),
        ("verification.missing", "error", MATRIX, None, None, "REQ-002"),
    ]
    assert findings[0].message == "row 0 (line 2) has 4 fields; the header has 5"
    matrix = read_record(lamp_arm).matrix
    assert matrix is not None
    short, long = matrix.rows[0], matrix.rows[1]
    assert (short.model, long.model) == (None, None)
    # which field is which is unknown, so neither row shows a rule any cell
    assert (short.cells, long.cells) == ({}, {})
    with pytest.raises(RecordRowWidthError):
        load_record(lamp_arm)


def test_a_matrix_row_that_breaks_its_contract_counts_toward_no_coverage_and_the_other_rows_are_checked(
    lamp_arm: Path,
) -> None:
    def rows(lines: list[str]) -> None:
        lines[3] = lines[3].replace(",I,", ",X,")  # REQ-003: no such method
        lines.append(lines[1].replace("REQ-001", "REQ-099"))
        lines.append("REQ-1,T,x,planned,")  # an id the contract refuses is not also an unknown requirement

    edit_csv(lamp_arm, "verification.csv", rows)
    findings = validate(lamp_arm)
    assert [shown(finding) for finding in findings] == [
        ("record.schema", "error", MATRIX, None, "/2/method", None),
        ("record.schema", "error", MATRIX, None, "/8/requirement", None),
        ("verification.unknown_requirement", "error", MATRIX, None, "/7/requirement", None),
        ("verification.missing", "error", MATRIX, None, None, "REQ-003"),
    ]
    assert findings[0].message.startswith(
        "the value doesn't match the field's rule: \"X\" (record/verification-row"
    )


SEEDED_PATH = "/private/example"
SECRET_MARKER = "SEEDED-MARKER-7f3a"


def test_a_matrix_finding_quotes_only_the_rejected_cell(lamp_arm: Path) -> None:
    seeded = f"{SEEDED_PATH}/{SECRET_MARKER}"
    header = ["requirement", "method", "criteria", "result", "evidence", "reason", "reason"]
    rows = [[*cells, "", ""] for cells in in_order(matrix_rows(lamp_arm), header[:5])]
    rows[0] = [seeded, "T"]  # too short: which field is which is unknown
    rows[1] = [*rows[1], seeded]  # too long
    rows[2][0] = seeded  # a requirement id the contract refuses
    rows[3][1] = seeded  # a method the contract refuses
    rows[4][3:] = ["not_applicable", seeded, seeded, seeded]  # no reason or decision it can use
    rows[5][3] = seeded  # a result the contract refuses
    rows.append([seeded, "T", "x", "planned", "", "", ""])
    write_matrix(lamp_arm, header, rows)

    findings = validate(lamp_arm)

    assert {"record.csv_row_width", "record.schema", "record.csv_columns"} <= {f.code for f in findings}
    cells = {"/2/requirement", "/3/method", "/5/result", "/7/requirement"}
    for finding in findings:
        if finding.code == "record.schema" and finding.pointer in cells:
            assert f'"{seeded}"' in finding.message, finding
        else:
            assert SECRET_MARKER not in finding.model_dump_json(), finding
    assert cells <= {finding.pointer for finding in findings}


def test_a_not_applicable_row_without_reason_or_decision_names_the_rule_and_quotes_no_cell(
    lamp_arm: Path,
) -> None:
    def rows(lines: list[str]) -> None:
        lines[1] = f"REQ-001,T,x,not_applicable,{SEEDED_PATH}/{SECRET_MARKER}"

    edit_csv(lamp_arm, "verification.csv", rows)
    [finding] = [finding for finding in validate(lamp_arm) if finding.code == "record.schema"]
    assert finding.pointer == "/0"
    # the rule judges the whole row, an object, so no cell is quoted
    assert finding.message.startswith(
        "the value doesn't match the field's rule (record/verification-row.schema.json#/allOf/0"
    )
    assert SEEDED_PATH not in finding.model_dump_json()
    assert SECRET_MARKER not in finding.model_dump_json()


def assessed(root: Path) -> list[dict[str, Any]]:
    """The evidence assessment's findings on `root`'s record, built and sealed as v1 after its edits."""
    build(root)
    record = load_record(root)
    result = assess(
        record,
        read_built_version(root, record, "v1", shipped_guidelines=None, legacy_record=True),
        date(2026, 6, 1),
    )
    return result.model_dump(mode="json", exclude_none=True)["findings"]


def on_matrix(findings: list[dict[str, Any]]) -> list[tuple[str, str | None, str | None]]:
    return [(f["code"], f.get("pointer"), f.get("subject")) for f in findings if f["path"] == MATRIX]


def set_row(root: Path, index: int, result: str, reason: str, decision: str) -> None:
    """Give data row `index` the result, reason and decision, with a reason and a decision column on every
    row."""
    header = ["requirement", "method", "criteria", "result", "evidence", "reason", "decision"]
    rows = [{**row, "reason": "", "decision": ""} for row in matrix_rows(root)]
    rows[index] |= {"result": result, "reason": reason, "decision": decision}
    write_matrix(root, header, in_order(rows, header))


@pytest.mark.parametrize(
    ("reason", "decision"),
    [("The lamp has no mains inlet.", ""), ("", "DR-004"), ("The lamp has no mains inlet.", "DR-004")],
    ids=["reason", "decision", "both"],
)
def test_a_justified_not_applicable_row_is_accepted_by_the_evidence_assessment_and_an_unexplained_one_is_a_finding(
    lamp_arm: Path, reason: str, decision: str
) -> None:
    """IR-055 (FR-005 to FR-007): a not_applicable row with its reason or an existing decision covers REQ-003
    and the assessment states no fault of it; one with neither is no row of REQ-003 and reaches no assessment."""
    set_row(lamp_arm, 2, "not_applicable", reason, decision)
    assert validate(lamp_arm) == []
    assert on_matrix(assessed(lamp_arm)) == []

    set_row(lamp_arm, 2, "not_applicable", "", "")
    findings = validate(lamp_arm)
    assert [shown(finding) for finding in findings] == [
        ("record.schema", "error", MATRIX, None, "/2", None),
        ("verification.missing", "error", MATRIX, None, None, "REQ-003"),
    ]
    # blank reason and decision cells count as absent, so the finding names the row's rule, not a cell
    assert findings[0].message.startswith(
        "the value doesn't match the field's rule (record/verification-row.schema.json#/allOf/0"
    )
    # the assessment takes only a complete record, so the row is never a stated result
    with pytest.raises(RecordSchemaError):
        load_record(lamp_arm)


@pytest.mark.parametrize(
    ("result", "assessment_also"),
    [
        ("not_applicable", []),
        # a waived row's evidence must also show it waived or passed: a separate fault, on the result cell
        ("waived", [("evidence.csv_unsupported", "/2/result", None)]),
    ],
)
def test_a_not_applicable_or_waived_row_citing_an_unknown_decision_is_one_finding_in_validate_and_the_assessment(
    lamp_arm: Path, result: str, assessment_also: list[tuple[str, str | None, str | None]]
) -> None:
    """FR-008: both callers report it through rules/decisions.unknown_decision, once, naming the id."""
    set_row(lamp_arm, 2, result, "The lamp has no mains inlet.", "DR-099")
    findings = validate(lamp_arm)
    unknown = ("verification.unknown_decision", "error", MATRIX, None, "/2/decision", "DR-099")
    assert [shown(finding) for finding in findings] == [unknown]
    assert findings[0].message == "DR-099 has no readable record design/decisions/DR-099-<slug>.md"
    validate_contract(FINDING_ID, findings[0].model_dump(mode="json", exclude_unset=True))

    from_assessment = assessed(lamp_arm)
    assert on_matrix(from_assessment) == [
        *assessment_also,
        ("verification.unknown_decision", "/2/decision", "DR-099"),
    ]
    assert from_assessment[-1] == findings[0].model_dump(mode="json", exclude_none=True)


@pytest.mark.parametrize(
    ("result", "reason", "decision", "expected"),
    [
        ("not_applicable", "The lamp has no mains inlet.", "", []),
        ("pass", "", "", [("evidence.csv_unsupported", "/2/result", None)]),
        ("waived", "Too short a run.", "DR-004", [("evidence.csv_unsupported", "/2/result", None)]),
        ("not_assessed", "", "", [("evidence.csv_unsupported", "/2/result", None)]),
    ],
)
def test_the_assessment_accepts_a_not_applicable_row_as_stated_and_no_unsupported_pass_waived_or_not_assessed(
    lamp_arm: Path, result: str, reason: str, decision: str, expected: list[tuple[str, str, None]]
) -> None:
    """FR-007: with no evidence behind REQ-003, only the not_applicable row stands as stated."""
    set_row(lamp_arm, 2, result, reason, decision)
    assert on_matrix(assessed(lamp_arm)) == expected


def test_a_waived_row_with_blank_reason_and_decision_cells_lacks_each_by_name(lamp_arm: Path) -> None:
    """FR-031: a blank cell counts as absent, so each finding names the column the waived row lacks."""
    set_row(lamp_arm, 2, "waived", "", "")
    findings = [finding for finding in validate(lamp_arm) if finding.code == "record.schema"]
    assert [(finding.pointer, finding.message.split(" (")[0]) for finding in findings] == [
        ("/2", "'reason' is a required property"),
        ("/2", "'decision' is a required property"),
    ]


@pytest.mark.parametrize("result", ["planned", "pass", "fail", "not_assessed"])
def test_a_row_of_another_result_citing_an_unknown_decision_is_no_finding(
    lamp_arm: Path, result: str
) -> None:
    """FR-008 names not_applicable and waived rows only, in validate and in the assessment."""
    set_row(lamp_arm, 0, result, "", "DR-099")
    assert [f for f in validate(lamp_arm) if f.code == "verification.unknown_decision"] == []
    assert "verification.unknown_decision" not in {code for code, _, _ in on_matrix(assessed(lamp_arm))}


def test_rows_citing_an_unreadable_decision_keep_its_reader_error_and_name_one_skip_for_its_id(
    lamp_arm: Path,
) -> None:
    """FR-026, FR-027: the decision record's reader error is the one finding for the cause, so no
    verification.unknown_decision follows, and the id is named as skipped once, not once per row."""
    (lamp_arm / "design/decisions/DR-099-test.md").write_text("# no front matter\n", encoding="utf-8")
    header = ["requirement", "method", "criteria", "result", "evidence", "reason", "decision"]
    rows = [{**row, "reason": "", "decision": ""} for row in matrix_rows(lamp_arm)]
    rows[2] |= {"result": "not_applicable", "decision": "DR-099"}
    rows[3] |= {"result": "waived", "reason": "Too short a run.", "decision": "DR-099"}
    write_matrix(lamp_arm, header, in_order(rows, header))
    findings = validate(lamp_arm)

    on_decision = [shown(f) for f in findings if f.subject == "DR-099" or "DR-099" in (f.path or "")]
    reader_error = next(f for f in findings if f.path == "design/decisions/DR-099-test.md")
    assert [(code, path) for code, _, path, *_ in on_decision] == [
        (reader_error.code, "design/decisions/DR-099-test.md"),  # the reader's error, kept
        ("record.check_skipped", MATRIX),
    ]
    assert on_decision[1] == ("record.check_skipped", "info", MATRIX, None, None, "DR-099")
    assert "verification.unknown_decision" not in {f.code for f in findings}


def test_a_row_citing_an_unknown_decision_with_a_broken_result_cell_names_one_skip(lamp_arm: Path) -> None:
    """FR-027: whether the row needs its decision is unknown, so the check names its skip for the result."""
    header = ["requirement", "method", "criteria", "result", "evidence", "reason", "decision"]
    rows = [{**row, "reason": "", "decision": ""} for row in matrix_rows(lamp_arm)]
    rows[2] |= {"result": "maybe", "decision": "DR-099"}
    rows[3] |= {"result": "maybe", "decision": "DR-098"}
    write_matrix(lamp_arm, header, in_order(rows, header))
    findings = validate(lamp_arm)
    assert [
        shown(f) for f in findings if f.code in ("record.check_skipped", "verification.unknown_decision")
    ] == [("record.check_skipped", "info", MATRIX, None, None, "result")]


def test_a_not_applicable_row_with_a_malformed_decision_id_is_the_reader_s_named_finding_and_raises_nothing(
    lamp_arm: Path,
) -> None:
    """SC-004: the reader names the decision cell and quotes it, and the unknown-decision rule never sees it."""
    set_row(lamp_arm, 2, "not_applicable", "", f"DR-4 {SECRET_MARKER}")
    findings = validate(lamp_arm)
    assert [shown(finding) for finding in findings] == [
        ("record.schema", "error", MATRIX, None, "/2/decision", None),
        ("verification.missing", "error", MATRIX, None, None, "REQ-003"),
    ]
    assert f'"DR-4 {SECRET_MARKER}"' in findings[0].message
    assert SECRET_MARKER not in findings[1].model_dump_json()


def test_csv_header_naming_decision_twice_names_the_decision_reference_check_as_skipped(
    lamp_arm: Path,
) -> None:
    """FR-027: which decision a row cites is ambiguous, so the check is named once as skipped, not per row,
    when a row needs its decision: a not_applicable or waived row, or one whose result is unknown."""
    header = ["requirement", "method", "criteria", "result", "evidence", "decision", "decision"]
    rows = [[*cells, "DR-004", "DR-099"] for cells in in_order(matrix_rows(lamp_arm), header[:5])]
    write_matrix(lamp_arm, header, rows)  # every row planned: no row needs its decision
    assert "decision references" not in " ".join(finding.message for finding in validate(lamp_arm))

    rows[2][3] = rows[3][3] = "not_applicable"
    write_matrix(lamp_arm, header, rows)
    skips = [shown(f) for f in validate(lamp_arm) if "decision references" in f.message]
    assert skips == [("record.check_skipped", "info", MATRIX, 1, None, "decision")]

    rows[2][3] = rows[3][3] = "maybe"  # a result the contract refuses: the row may need its decision
    write_matrix(lamp_arm, header, rows)
    skips = [shown(f) for f in validate(lamp_arm) if "decision references" in f.message]
    assert skips == [("record.check_skipped", "info", MATRIX, 1, None, "decision")]

    write_matrix(lamp_arm, header, [])  # no row cites anything: nothing is skipped
    assert "decision references" not in " ".join(finding.message for finding in validate(lamp_arm))


def test_a_trailing_colon_placeholder_text_and_a_missing_file_each_give_a_finding_before_release(
    lamp_arm: Path,
) -> None:
    """IR-063: a pass row must name a current artifact, so validate reports its evidence cell's fault when the
    row is edited, not at release."""
    (lamp_arm / "design/checks").mkdir()
    (lamp_arm / "design/checks/sweep.json").write_text("{}\n", encoding="utf-8")
    header = ["requirement", "method", "criteria", "result", "evidence"]
    rows = in_order(matrix_rows(lamp_arm), header)
    rows[0][3:] = ["pass", "design/checks/sweep.json:"]  # the file exists; the colon is the fault
    rows[1][3:] = ["pass", "TBD"]
    rows[2][3:] = ["pass", "design/checks/absent.json"]
    rows[3][3:] = ["pass", "design/checks/sweep.json"]
    write_matrix(lamp_arm, header, rows)
    findings = validate(lamp_arm)

    assert [shown(finding) for finding in findings] == [
        ("verification.evidence_form", "error", MATRIX, None, "/0/evidence", None),
        ("verification.evidence_form", "error", MATRIX, None, "/1/evidence", None),
        ("verification.evidence_missing", "error", MATRIX, None, "/2/evidence", None),
    ]
    assert [finding.message for finding in findings] == [
        "row 0 (line 2): evidence design/checks/sweep.json ends in a colon",
        "row 1 (line 3): evidence TBD is a placeholder, not a path",
        "row 2 (line 4): evidence design/checks/absent.json does not exist",
    ]
    for finding in findings:
        validate_contract(FINDING_ID, finding.model_dump(mode="json", exclude_unset=True))


# --- criteria drift (IR-226; spec 007 FR-004, research R5) ---------------------------------------------

REQUIREMENTS = "design/requirements.yaml"


def set_criteria(root: Path, index: int, criteria: str) -> None:
    """Give requirement `index` of requirements.yaml the criteria `criteria`."""

    def change(requirements: dict[str, Any]) -> None:
        requirements["requirements"][index]["verification"]["criteria"] = criteria

    edit(root, "requirements.yaml", change)


def set_row_criteria(root: Path, index: int, criteria: str) -> None:
    rows = matrix_rows(root)
    rows[index]["criteria"] = criteria
    header = list(rows[0])
    write_matrix(root, header, in_order(rows, header))


@pytest.mark.parametrize(
    "edited",
    [
        "Measure head travel on both sides of nominal; each direction is at least 50 degrees.",
        "MEASURE head travel on both sides of nominal; each direction is at least 45 degrees.",
        "Measure head travel on both sides of nominal;  each direction is at least 45 degrees.",
    ],
    ids=["new-text", "case", "inner-space"],
)
def test_criteria_drifted_from_an_edited_requirement_is_one_finding_and_the_re_based_row_is_clean(
    lamp_arm: Path, edited: str
) -> None:
    stale = matrix_rows(lamp_arm)[0]
    assert stale["requirement"] == "REQ-001"
    set_criteria(lamp_arm, 0, edited)
    findings = validate(lamp_arm)

    assert [shown(finding) for finding in findings] == [
        ("verification.criteria_drift", "error", MATRIX, None, "/0/criteria", "REQ-001")
    ]
    assert "REQ-001" in findings[0].message
    validate_contract(FINDING_ID, findings[0].model_dump(mode="json", exclude_unset=True))

    set_row_criteria(lamp_arm, 0, edited + " Record both readings.")  # re-based, and extended
    assert validate(lamp_arm) == []


def test_criteria_drifted_quotes_neither_text_until_the_safe_text_helper_lands(lamp_arm: Path) -> None:
    """Fail closed (bhn-i1k9 owns FR-040's safe text): no record text reaches the message, masked or not."""
    stale = matrix_rows(lamp_arm)[0]["criteria"]
    set_criteria(lamp_arm, 0, "Check ~/secrets/key.txt with ghp_abcdefghijklmnopqrstuvwxyz0123456789")
    (finding,) = validate(lamp_arm)

    assert finding.code == "verification.criteria_drift"
    for text in (stale, "Check", "~/secrets", "ghp_", "Measure"):
        assert text not in finding.message


@pytest.mark.parametrize(
    ("requirement", "row"),
    [
        ("  Sweep the elbow joint and verify both endpoints.\n", None),
        (None, "Sweep the elbow joint and verify both endpoints.\n  "),
        (
            "\tSweep the elbow joint and verify both endpoints. ",
            " Sweep the elbow joint and verify both endpoints.",
        ),
    ],
    ids=["requirement", "row", "both"],
)
def test_criteria_drifted_only_by_surrounding_whitespace_is_clean(
    lamp_arm: Path, requirement: str | None, row: str | None
) -> None:
    assert matrix_rows(lamp_arm)[1]["requirement"] == "REQ-002"
    if requirement is not None:
        set_criteria(lamp_arm, 1, requirement)
    if row is not None:
        set_row_criteria(lamp_arm, 1, row)
    assert validate(lamp_arm) == []


def test_criteria_drifted_from_a_blank_requirement_criteria_is_clean(lamp_arm: Path) -> None:
    """A requirement criteria of only whitespace meets its contract and, stripped, is a prefix of any row's."""
    set_criteria(lamp_arm, 0, "   ")
    assert validate(lamp_arm) == []


@pytest.mark.parametrize(
    "broken",
    ["requirements: [\n", "schema_version: 1\nrequirements: not-a-list\n"],
    ids=["yaml", "contract"],
)
def test_criteria_drifted_is_not_judged_when_requirements_yaml_does_not_read(
    lamp_arm: Path, broken: str
) -> None:
    set_row_criteria(lamp_arm, 0, "A text no requirement states.")
    (lamp_arm / REQUIREMENTS).write_text(broken, encoding="utf-8")
    findings = validate(lamp_arm)

    assert findings and {finding.path for finding in findings} == {REQUIREMENTS}  # only the reader's findings
    assert "verification.criteria_drift" not in {finding.code for finding in findings}


def test_criteria_drifted_row_naming_an_unknown_requirement_is_only_the_unknown_requirement_finding(
    lamp_arm: Path,
) -> None:
    edit_csv(lamp_arm, "verification.csv", lambda lines: lines.append("REQ-099,T,Anything at all.,planned,"))
    findings = validate(lamp_arm)

    assert [shown(finding) for finding in findings] == [
        ("verification.unknown_requirement", "error", MATRIX, None, "/7/requirement", None)
    ]


def test_criteria_drifted_against_a_requirement_given_twice_compares_its_first_entry(lamp_arm: Path) -> None:
    def duplicate(requirements: dict[str, Any]) -> None:
        first, second = requirements["requirements"][:2]
        second["id"] = first["id"]

    edit(lamp_arm, "requirements.yaml", duplicate)
    drift = [finding for finding in validate(lamp_arm) if finding.code == "verification.criteria_drift"]

    # REQ-001's row matches its first entry; REQ-002's row now names no requirement and is not compared
    assert drift == []
    set_criteria(lamp_arm, 0, "A new first text.")
    drift = [finding for finding in validate(lamp_arm) if finding.code == "verification.criteria_drift"]
    assert [(finding.pointer, finding.subject) for finding in drift] == [("/0/criteria", "REQ-001")]


@pytest.mark.parametrize("column", ["requirement", "criteria"])
def test_criteria_drifted_with_a_compared_column_named_twice_is_one_named_skip(
    lamp_arm: Path, column: str
) -> None:
    set_criteria(lamp_arm, 0, "A new first text.")
    rows = matrix_rows(lamp_arm)
    header = ["requirement", "method", "criteria", "result", "evidence"]
    write_matrix(
        lamp_arm,
        [*header, column],
        [[*cells, cells[header.index(column)]] for cells in in_order(rows, header)],
    )
    findings = validate(lamp_arm)

    drift = [finding for finding in findings if "criteria drift" in finding.message]
    assert [shown(finding) for finding in drift] == [
        ("record.check_skipped", "info", MATRIX, 1, None, column)
    ]
    assert "verification.criteria_drift" not in {finding.code for finding in findings}


# --- assembly -------------------------------------------------------------------------------------------


def test_joint_ends_resolve_to_one_placed_occurrence_each(lamp_arm: Path) -> None:
    def joints(assembly: dict[str, Any]) -> None:
        assembly["joints"][0]["parent"] = "LMP-0099"  # no part record
        assembly["joints"][1]["child"] = "LMP-0011"  # placed three times
        assembly["joints"][2]["child"] = "@ring-nowhere"
        assembly["subassemblies"][1]["parts"].remove("LMP-0010")
        assembly["joints"][3]["child"] = "LMP-0010"  # a part record, placed nowhere

    edit(lamp_arm, "assembly.yaml", joints)
    findings = validate(lamp_arm)
    assert found(findings) >= {
        ("assembly.joint_reference", "design/assembly.yaml", "/joints/0/parent"),
        ("assembly.joint_reference", "design/assembly.yaml", "/joints/1/child"),
        ("assembly.joint_reference", "design/assembly.yaml", "/joints/2/child"),
        ("assembly.joint_reference", "design/assembly.yaml", "/joints/3/child"),
    }
    messages = [finding.message for finding in findings if finding.code == "assembly.joint_reference"]
    assert any("is placed 3 times" in message for message in messages)
    assert any("LMP-0010 is not placed in any subassembly" in message for message in messages)


def rewire_joints(root: Path, *pairs: tuple[str, str]) -> None:
    """Replace the lamp-arm joints with one per (parent, child) pair, each with a distinctive id."""

    def rewire(assembly: dict[str, Any]) -> None:
        kept = assembly["joints"][: len(pairs)]
        assert len(kept) == len(pairs)
        for index, (joint, (parent, child)) in enumerate(zip(kept, pairs, strict=True)):
            joint.update(id=f"J-9{index:02d}", parent=parent, child=child)
            joint.pop("coupling", None)
        assembly["joints"] = kept

    edit(root, "assembly.yaml", rewire)


def tree_findings(root: Path) -> list[Finding]:
    """The `assembly.joint_tree` findings; the inventory is not refused whatever they say."""
    read = read_record(root)
    assert read.assembly is not None
    placed, _ = inventory(read.assembly, read.parts, read.refused_parts)
    assert not placed.refused
    return [finding for finding in validate(root) if finding.code == "assembly.joint_tree"]


A, B, C, D = "LMP-0001", "LMP-0002", "LMP-0003", "LMP-0004"


def test_a_part_that_is_the_child_of_two_joints_is_one_joint_tree_finding_at_the_second(
    lamp_arm: Path,
) -> None:
    """No pin test exists for this check (412b5d9); written from `joint_tree`'s docstring and code (FR-058)."""
    rewire_joints(lamp_arm, (A, B), (C, B))
    findings = tree_findings(lamp_arm)
    assert [(f.severity, f.path, f.pointer) for f in findings] == [
        (Severity.error, documents.ASSEMBLY.path, "/joints/1/child")
    ]
    assert findings[0].message == "J-901: its child is already the child of another joint"


def test_a_part_that_is_the_child_of_three_joints_gives_a_finding_at_the_second_and_the_third(
    lamp_arm: Path,
) -> None:
    """No pin test exists for this check (412b5d9); written from `joint_tree`'s docstring and code (FR-058)."""
    rewire_joints(lamp_arm, (A, B), (C, B), (D, B))
    assert [f.pointer for f in tree_findings(lamp_arm)] == ["/joints/1/child", "/joints/2/child"]


@pytest.mark.parametrize(
    ("pairs", "first"),
    [
        # a joint below the cycle comes first in record order but is not in it
        (((C, D), (B, C), (C, B)), 1),
        (((A, D), (A, B), (B, C), (C, A)), 1),
    ],
    ids=["two-joint", "three-joint"],
)
def test_joints_forming_a_parent_child_cycle_give_one_finding_at_its_first_joint(
    lamp_arm: Path, pairs: tuple[tuple[str, str], ...], first: int
) -> None:
    """No pin test exists for this check (412b5d9); written from `joint_tree`'s docstring and code (FR-058)."""
    rewire_joints(lamp_arm, *pairs)
    findings = tree_findings(lamp_arm)
    assert [(f.path, f.pointer) for f in findings] == [(documents.ASSEMBLY.path, f"/joints/{first}")]
    assert findings[0].message == f"J-9{first:02d}: the joints form a parent/child cycle"


def test_a_valid_joint_tree_gives_no_joint_tree_finding(lamp_arm: Path) -> None:
    """No pin test exists for this check (412b5d9); written from `joint_tree`'s docstring and code (FR-058)."""
    rewire_joints(lamp_arm, (A, B), (B, C), (B, D))
    assert tree_findings(lamp_arm) == []


def test_a_self_joint_is_only_a_joint_reference_finding(lamp_arm: Path) -> None:
    """No pin test exists for this check (412b5d9); written from `joint_tree`'s docstring and code (FR-058)."""
    rewire_joints(lamp_arm, (A, A), (B, C))
    assert tree_findings(lamp_arm) == []
    assert ("assembly.joint_reference", documents.ASSEMBLY.path, "/joints/0/child") in found(
        validate(lamp_arm)
    )


def test_a_second_parent_or_a_self_joint_ends_the_check_before_the_cycles(lamp_arm: Path) -> None:
    """FR-058: the duplicate-parent finding is given and the cycle check doesn't run, though A and B form a cycle;
    a self joint gives no tree finding at all, though B and C form one."""
    rewire_joints(lamp_arm, (A, B), (B, A), (C, A))
    assert [f.pointer for f in tree_findings(lamp_arm)] == ["/joints/2/child"]
    rewire_joints(lamp_arm, (A, A), (B, C), (C, B))
    assert tree_findings(lamp_arm) == []
    assert ("assembly.joint_reference", documents.ASSEMBLY.path, "/joints/0/child") in found(
        validate(lamp_arm)
    )


def test_a_joint_with_an_unresolved_end_gives_no_joint_tree_finding(lamp_arm: Path) -> None:
    """No pin test exists for this check (412b5d9): `check_joints` returns before `joint_tree` when an end
    doesn't resolve (FR-058)."""
    rewire_joints(lamp_arm, (A, B), (C, B), ("LMP-0099", D))
    assert tree_findings(lamp_arm) == []
    assert ("assembly.joint_reference", documents.ASSEMBLY.path, "/joints/2/parent") in found(
        validate(lamp_arm)
    )


def test_a_refused_inventory_gives_no_joint_tree_finding_but_keeps_the_joint_diagnostics(
    lamp_arm: Path,
) -> None:
    """FR-058 and the round-0 ruling: a refused inventory gives no tree finding, though its joints still resolve."""
    rewire_joints(lamp_arm, (A, B), (C, B))

    def duplicate_subassembly(assembly: dict[str, Any]) -> None:
        assembly["subassemblies"].append(dict(assembly["subassemblies"][0]))
        assembly["joints"][0]["min"] = assembly["joints"][0]["max"] + 1

    edit(lamp_arm, "assembly.yaml", duplicate_subassembly)
    read = read_record(lamp_arm)
    assert read.assembly is not None
    placed, _ = inventory(read.assembly, read.parts, read.refused_parts)
    assert placed.refused
    findings = validate(lamp_arm)
    assert [f for f in findings if f.code == "assembly.joint_tree"] == []
    assert "assembly.subassembly_duplicate" in {f.code for f in findings}
    assert "assembly.joint_limits" in {f.code for f in findings}


def test_the_joint_tree_check_resolves_each_joint_end_once(
    lamp_arm: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Work counter: `joints()` resolves every end once, so a chain of N joints makes 2N `resolve` calls."""
    rewire_joints(lamp_arm, (A, B), (B, C), (C, D))
    read = read_record(lamp_arm)
    assert read.assembly is not None
    placed, _ = inventory(read.assembly, read.parts, read.refused_parts)
    calls: list[str] = []
    original = Inventory.resolve

    def counting(self: Inventory, ref: str) -> Any:
        calls.append(ref)
        return original(self, ref)

    monkeypatch.setattr(Inventory, "resolve", counting)
    assert joints(read.assembly, placed) == []
    assert len(calls) == 2 * len(read.assembly.joints) == 6


def test_a_joint_tree_finding_quotes_only_the_joint_id(lamp_arm: Path) -> None:
    """No pin test exists for this check (412b5d9); written from `joint_tree`'s docstring and code (FR-058)."""
    rewire_joints(lamp_arm, (A, B), (C, B))
    message = tree_findings(lamp_arm)[0].message
    assert message.startswith("J-901: ")
    assert not any(token in message for token in ("LMP-", "@", "ring"))


def test_joint_limits_are_ordered_and_hold_the_nominal(lamp_arm: Path) -> None:
    def limits(assembly: dict[str, Any]) -> None:
        assembly["joints"][0].update(min=90, max=80)
        assembly["joints"][1].update(nominal=10)

    edit(lamp_arm, "assembly.yaml", limits)
    assert found(validate(lamp_arm)) == {
        ("assembly.joint_limits", "design/assembly.yaml", "/joints/0/min"),
        ("assembly.joint_limits", "design/assembly.yaml", "/joints/1/nominal"),
    }


def test_every_explicit_occurrence_has_a_part_and_one_subassembly(lamp_arm: Path) -> None:
    def occurrences(assembly: dict[str, Any]) -> None:
        assembly["occurrences"].append({"id": "ring-spare", "PN": "LMP-0098"})
        assembly["subassemblies"][0]["occurrences"] = ["@ring-base", "@ring-gone"]

    edit(lamp_arm, "assembly.yaml", occurrences)
    assert found(validate(lamp_arm)) >= {
        ("assembly.unknown_part", "design/assembly.yaml", "/occurrences/3/PN"),
        ("assembly.occurrence", "design/assembly.yaml", "/occurrences/3"),
        ("assembly.occurrence", "design/assembly.yaml", "/subassemblies/0/occurrences/1"),
        ("assembly.occurrence", "design/assembly.yaml", "/subassemblies/1/occurrences"),
    }


@pytest.mark.parametrize(
    ("instructions", "refused_at"),
    [
        pytest.param(["hold the collar"], None, id="written-guidance"),
        pytest.param([" "], "/operations/0/instructions/0", id="blank"),
        pytest.param([], "/operations/0/instructions", id="empty"),
    ],
)
def test_a_steps_instructions_give_no_finding_and_a_blank_one_is_refused(
    lamp_arm: Path, instructions: list[str], refused_at: str | None
) -> None:
    """Spec 006 US8 scenario 1 (FR-027): no check reads a step's written guidance. A refused assembly gives its
    one schema finding and, once each, completeness's two skips (spec 007 FR-027), and nothing else."""

    def guide(assembly: dict[str, Any]) -> None:
        assembly["operations"][0]["instructions"] = instructions

    edit(lamp_arm, "assembly.yaml", guide)
    findings = validate(lamp_arm)
    others = [(f.code, f.path, f.pointer) for f in findings if f.code != "record.check_skipped"]
    skips = [f for f in findings if f.code == "record.check_skipped"]
    if refused_at is None:
        assert findings == []
        return
    assert others == [("record.schema", "design/assembly.yaml", refused_at)]
    assert completeness_skips(skips) == [("design/assembly.yaml", check) for check in COMPLETENESS_CHECKS]
    assert len(skips) == len(COMPLETENESS_CHECKS)


DATASHEET_SOURCE = {
    "kind": "datasheet",
    "reference": "Loctite EA 9466 TDS, cure schedule",
    "url": "https://example.com/ea9466.pdf",
    "accessed": "2026-11-24",
}


def cure_fact(value: float, units: str, source: dict[str, Any]) -> dict[str, Any]:
    return {
        "status": "known",
        "value": {"value": value, "units": units},
        "basis": "supplier_typical",
        "sources": [source],
    }


def cure_hold(temperature_source: dict[str, Any]) -> Callable[[dict[str, Any]], None]:
    """Append a cure hold of the base plate, whose cure temperature comes from `temperature_source`."""

    def append(assembly: dict[str, Any]) -> None:
        assembly["operations"].append(
            {
                "id": "cure_base",
                "kind": "hold",
                "part": "LMP-0001",
                "duration": cure_fact(24, "h", DATASHEET_SOURCE),
                "fixture": "bench cure jig",
                "orientation": [0, 0, 1],
                "cure": {
                    "time": cure_fact(24, "h", DATASHEET_SOURCE),
                    "temperature": cure_fact(23, "deg_C", temperature_source),
                },
            }
        )

    return append


def test_us4_a_hold_whose_cure_temperature_has_a_datasheet_source_validates_clean(lamp_arm: Path) -> None:
    """Spec 006 US4 scenario 4 (FR-025), the sourced half: a hold with a datasheet-sourced cure gives no finding."""
    edit(lamp_arm, "assembly.yaml", cure_hold(DATASHEET_SOURCE))
    assert validate(lamp_arm) == []


def test_us4_a_hold_whose_cure_temperature_has_no_datasheet_source_is_cure_unsourced(lamp_arm: Path) -> None:
    """Spec 006 US4 scenario 4 (FR-025): a hold with a cure temperature that has no datasheet source gives
    `assembly.cure_unsourced`, an error at the hold, naming no record value."""
    user = {"kind": "user", "reference": "the user", "origin": "TST"}
    edit(lamp_arm, "assembly.yaml", cure_hold(user))
    operations = len(
        yaml.safe_load((lamp_arm / "design/assembly.yaml").read_text(encoding="utf-8"))["operations"]
    )
    [finding] = validate(lamp_arm)
    assert (finding.code, finding.severity, finding.path) == (
        "assembly.cure_unsourced",
        Severity.error,
        "design/assembly.yaml",
    )
    assert (finding.pointer, finding.subject) == (f"/operations/{operations - 1}", "cure_base")
    assert "temperature" in finding.message
    assert "23" not in finding.message


def test_a_hold_duration_in_no_time_unit_is_refused_by_validate(lamp_arm: Path) -> None:
    """FR-025 (fail closed): a known duration that is no time, here a temperature, isn't left unknown for validate to
    pass. The contract refuses it first (FR-053): validate gives the one `record.unit_dimension_mismatch` error at
    assembly.yaml, which names the duration, the unit and the dimension that the field takes."""

    def wrong(assembly: dict[str, Any]) -> None:
        cure_hold(DATASHEET_SOURCE)(assembly)
        assembly["operations"][-1]["duration"] = cure_fact(24, "deg_C", DATASHEET_SOURCE)

    edit(lamp_arm, "assembly.yaml", wrong)
    findings = [finding for finding in validate(lamp_arm) if finding.code != "record.check_skipped"]
    assert [(finding.code, finding.severity, finding.path) for finding in findings] == [
        ("record.unit_dimension_mismatch", Severity.error, "design/assembly.yaml")
    ]
    assert findings[0].message.endswith(
        "/duration: unit 'deg_C' is a temperature unit, and the field takes time"
    )


def test_a_hold_with_a_reversed_duration_interval_is_a_blocking_finding(lamp_arm: Path) -> None:
    """FR-025 (fail closed): a reversed duration interval isn't read as known; validate gives the one `intent.schema`
    error at assembly.yaml, naming the duration and quoting no value."""

    def reversed_duration(assembly: dict[str, Any]) -> None:
        cure_hold(DATASHEET_SOURCE)(assembly)
        fact = cure_fact(1, "s", DATASHEET_SOURCE)
        fact["value"] = {"lower": 10, "upper": 5, "units": "s"}
        assembly["operations"][-1]["duration"] = fact

    edit(lamp_arm, "assembly.yaml", reversed_duration)
    findings = [finding for finding in validate(lamp_arm) if finding.code != "record.check_skipped"]
    assert [(finding.code, finding.severity, finding.path) for finding in findings] == [
        ("intent.schema", Severity.error, "design/assembly.yaml")
    ]
    assert "duration" in findings[0].message
    assert "10" not in findings[0].message


def test_an_assembly_frame_direction_of_a_rotated_receiver_gives_no_warning(lamp_arm: Path) -> None:
    """Spec 006 US8 scenario 3 (FR-028): base_sub turns the base plate LMP-0001 90 degrees about a diagonal, so
    the bushing step's direction, -Z, is an assembly axis and none of the plate's. FR-028 as amended: the record
    can't tell that from a correct model-frame direction, so there is no direction-frame finding; IR-220's access
    check is the replacement."""
    for pn in ("LMP-0001", "LMP-0008"):
        part = lamp_arm / "design/parts" / pn / "part.yaml"
        part.write_text(part.read_text(encoding="utf-8") + "model_frame: part_local\n", encoding="utf-8")
    assert validate(lamp_arm) == []

    def rotate_base(assembly: dict[str, Any]) -> None:
        assembly["subassemblies"][0]["placement"] = {"rotation": {"axis": [1, 1, 0], "angle_deg": 90}}

    edit(lamp_arm, "assembly.yaml", rotate_base)
    assert validate(lamp_arm) == []


def test_a_part_modelled_in_assembly_coordinates_is_placed_once_at_the_identity(lamp_arm: Path) -> None:
    ring = lamp_arm / "design/parts/LMP-0011/part.yaml"
    ring.write_text(
        ring.read_text(encoding="utf-8").replace("model_frame: part_local\n", ""), encoding="utf-8"
    )

    def place_insert(assembly: dict[str, Any]) -> None:
        assembly["subassemblies"][1]["parts"].remove("LMP-0010")
        assembly["subassemblies"][1]["occurrences"].append("@insert")
        assembly["occurrences"].append(
            {"id": "insert", "PN": "LMP-0010", "placement": {"translation_mm": [0, 0, 0]}}
        )
        assembly["joints"][8]["child"] = "@insert"

    edit(lamp_arm, "assembly.yaml", place_insert)
    # A model-frame problem refuses the inventory, so the completeness checks are named as skipped (FR-043).
    skipped = ("record.check_skipped", "design/assembly.yaml", None)
    assert found(validate(lamp_arm)) == {
        ("assembly.model_frame", "design/parts/LMP-0011/part.yaml", None),
        skipped,
    }
    assert "LMP-0011 is placed 3 times but its model_frame is assembly_zero" in validate(lamp_arm)[0].message

    edit(
        lamp_arm,
        "assembly.yaml",
        lambda assembly: assembly["occurrences"][3]["placement"].update(
            rotation={"axis": [0, 0, 1], "angle_deg": 90}
        ),
    )
    assert found(validate(lamp_arm)) == {
        ("assembly.model_frame", "design/parts/LMP-0011/part.yaml", None),
        ("assembly.model_frame", "design/parts/LMP-0010/part.yaml", None),
        skipped,
    }


@pytest.mark.parametrize(
    ("coupling", "key", "message"),
    [
        (
            {"type": "linear", "driver": "J-099", "ratio": 1},
            "driver",
            "driver J-099 is not a joint of this assembly",
        ),
        ({"type": "linear", "driver": "J-003", "ratio": 1}, "driver", "J-003 is coupled to itself"),
        (
            {"type": "periodic_table", "driver": "J-002", "profile": "tilt"},
            "profile",
            "profile 'tilt' is not in",
        ),
        (
            {"type": "slider_crank", "mechanism": "crank", "output": "rod_angle"},
            "mechanism",
            "mechanism 'crank'",
        ),
    ],
)
def test_a_coupling_names_a_driver_profile_or_mechanism_the_assembly_has(
    lamp_arm: Path, coupling: dict[str, Any], key: str, message: str
) -> None:
    def couple_head(assembly: dict[str, Any]) -> None:
        del assembly["joints"][2]["nominal"]
        assembly["joints"][2]["coupling"] = coupling

    edit(lamp_arm, "assembly.yaml", couple_head)
    findings = validate(lamp_arm)
    assert found(findings) == {("assembly.coupling", "design/assembly.yaml", f"/joints/2/coupling/{key}")}
    assert message in findings[0].message


def test_a_coupling_cycle_is_rejected_by_name(lamp_arm: Path) -> None:
    def couple_elbow_and_head(assembly: dict[str, Any]) -> None:
        elbow, head = assembly["joints"][1:3]
        for joint, driver in ((elbow, head["id"]), (head, elbow["id"])):
            del joint["nominal"]
            joint["coupling"] = {"type": "linear", "driver": driver, "ratio": 1}

    edit(lamp_arm, "assembly.yaml", couple_elbow_and_head)
    [finding] = [finding for finding in validate(lamp_arm) if finding.code == "assembly.coupling"]
    assert finding.message.startswith("coupling cycle: J-00")
    assert finding.message.endswith("(each joint drives the next)")


# --- interfaces -----------------------------------------------------------------------------------------


def clearance(identifier: str, pair: list[str]) -> dict[str, Any]:
    return {
        "id": identifier,
        "from": "head",
        "to": "lower_link",
        "type": "clearance",
        "description": "keep the head clear of the lower link",
        "pair": pair,
        "min_clearance_mm": 1.0,
    }


def test_a_clearance_pair_resolves_to_two_occurrences_and_takes_one_requirement(lamp_arm: Path) -> None:
    def insert_occurrence(assembly: dict[str, Any]) -> None:
        assembly["occurrences"].append({"id": "insert", "PN": "LMP-0010"})
        arm = assembly["subassemblies"][1]
        arm["parts"].remove("LMP-0010")
        arm["occurrences"].append("@insert")

    def interfaces(document: dict[str, Any]) -> None:
        document["interfaces"] += [
            clearance("IF-010", ["LMP-0004", "LMP-0002"]),
            clearance("IF-011", ["LMP-0002", "LMP-0004"]),
            clearance("IF-012", ["LMP-0099", "@ring-gone"]),
            clearance("IF-013", ["LMP-0010", "@insert"]),
        ]

    edit(lamp_arm, "assembly.yaml", insert_occurrence)
    edit(lamp_arm, "interfaces.yaml", interfaces)
    findings = validate(lamp_arm)
    assert found(findings) == {
        ("interface.pair", "design/interfaces.yaml", "/interfaces/6/pair"),
        ("interface.reference", "design/interfaces.yaml", "/interfaces/7/pair/0"),
        ("interface.reference", "design/interfaces.yaml", "/interfaces/7/pair/1"),
        ("interface.pair", "design/interfaces.yaml", "/interfaces/8/pair"),
    }
    assert "already has a clearance at interfaces/5" in findings[0].message
    assert "the same occurrence @insert" in findings[-1].message


def test_fit_and_heat_set_ends_and_at_references_resolve(lamp_arm: Path) -> None:
    def interfaces(document: dict[str, Any]) -> None:
        first = document["interfaces"][0]
        first["from"] = "@ring-gone"
        first["limits"]["running_fit"]["hole"] = {"PN": "LMP-0005", "feature": "bore"}
        first["limits"]["press_fit"]["shaft"] = {"PN": "LMP-0005", "occurrence": "@ring-base", "feature": "x"}
        first["limits"]["heat_set"][0]["pair"] = ["LMP-0001", "LMP-0011"]

    edit(lamp_arm, "interfaces.yaml", interfaces)
    assert found(validate(lamp_arm)) == {
        ("interface.reference", "design/interfaces.yaml", "/interfaces/0/from"),
        ("interface.pair", "design/interfaces.yaml", "/interfaces/0/limits/running_fit"),
        ("interface.reference", "design/interfaces.yaml", "/interfaces/0/limits/press_fit/shaft"),
        ("interface.reference", "design/interfaces.yaml", "/interfaces/0/limits/heat_set/0/pair/1"),
    }


# --- drawing --------------------------------------------------------------------------------------------


def test_the_general_tolerance_policy_is_a_declared_policy(lamp_arm: Path) -> None:
    edit(
        lamp_arm,
        "product.yaml",
        lambda product: product["drawing"].update(general_tolerance_policy="casting"),
    )
    assert found(validate(lamp_arm)) == {
        ("drawing.policy", "design/product.yaml", "/drawing/general_tolerance_policy")
    }


def test_the_general_tolerance_states_its_policy(lamp_arm: Path) -> None:
    edit(lamp_arm, "product.yaml", lambda product: product.update(general_tolerance="ISO 2768-f"))
    assert found(validate(lamp_arm)) == {
        ("drawing.general_tolerance", "design/product.yaml", "/general_tolerance")
    }


def test_an_unknown_general_tolerance_validates_but_no_detail_drawing_can_state_it(lamp_arm: Path) -> None:
    unknown = {"status": "unknown", "reason": "not asked yet", "question": "Q-001"}
    edit(lamp_arm, "product.yaml", lambda product: product.update(general_tolerance=unknown))
    findings = found(validate(lamp_arm))
    assert ("drawing.general_tolerance", "design/product.yaml", "/general_tolerance") in findings
    assert ("drawing.general_tolerance", "design/parts/LMP-0001/part.yaml", "/drawing") in findings
    assert not any(path == "design/parts/LMP-0008/part.yaml" for _, path, _ in findings)  # a vendor sheet


def test_part_drawing_datums_and_tolerance_policies_are_declared(lamp_arm: Path) -> None:
    def drawing(part: dict[str, Any]) -> None:
        part["drawing"]["coordinate_frame"]["origin"] = {"intersection": ["A", "D"]}
        part["drawing"]["views"][1]["through"] = "E"
        part["drawing"]["tolerance_policy"] = "machining"

    edit(lamp_arm, "parts/LMP-0001/part.yaml", drawing)
    assert found(validate(lamp_arm)) == {
        (
            "drawing.datum",
            "design/parts/LMP-0001/part.yaml",
            "/drawing/coordinate_frame/origin/intersection/1",
        ),
        ("drawing.datum", "design/parts/LMP-0001/part.yaml", "/drawing/views/1/through"),
        ("drawing.policy", "design/parts/LMP-0001/part.yaml", "/drawing/tolerance_policy"),
    }


@pytest.mark.parametrize(
    "junk",
    [
        ".DS_Store",
        "._part.yaml",
        "Thumbs.db",
        "desktop.ini",
        "Desktop.ini",
        "__pycache__/model.cpython-312.pyc",
    ],
)
def test_os_and_tool_junk_anywhere_in_design_changes_nothing(lamp_arm: Path, junk: str) -> None:
    # A file browser writes these into every folder it opens (test-project issue 10). The reader
    # reads only the documents the layout names, so junk must neither break a read nor add a finding.
    before = validate(lamp_arm)
    hw = lamp_arm / "design"
    folders = [hw, *(path for path in hw.rglob("*") if path.is_dir())]
    for folder in folders:
        target = folder / junk
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(b"\x00\x00\x00\x01Bud1")
    assert validate(lamp_arm) == before


# --- roles, context groups and categories (spec 006 FR-003, FR-042, FR-048, FR-051; US1) ---------------------

ROLE_CODES = {
    "assembly.role_conflict",
    "assembly.context_group_without_context",
    "assembly.customer_group",
    "assembly.category_ambiguous",
}
EXISTING_PN, TOOLING_PN, KIT_PN = "LMP-0013", "LMP-0014", "LMP-0016"


def add_existing_part(root: Path, pn: str) -> None:
    """A part folder `pn` holding an existing part: a dimension range with its basis and sources, nothing else."""
    folder = root / "design/parts" / pn
    folder.mkdir()
    part = {
        "PN": pn,
        "rev": "A",
        "title": "Customer desk",
        "material": "Oak",
        "process": "other",
        "finish": "As found",
        "mass_target": None,
        "make_buy": "existing",
        "existing": {
            "dimensions": {
                "status": "known",
                "value": {"lower": 18, "upper": 40, "units": "mm"},
                "basis": "user_declared",
                "sources": [{"kind": "user", "reference": "Desk thickness", "origin": "product owner"}],
            }
        },
    }
    (folder / "part.yaml").write_text(yaml.safe_dump(part, sort_keys=False), encoding="utf-8")


def place_existing(root: Path, pn: str, ident: str = "existing-one", **fields: Any) -> None:
    """One explicit occurrence `ident` of the existing part `pn`, in the arm subassembly."""
    add_existing_part(root, pn)

    def place(assembly: dict[str, Any]) -> None:
        assembly["occurrences"].append({"id": ident, "PN": pn, **fields})
        assembly["subassemblies"][1]["occurrences"].append(f"@{ident}")

    edit(root, "assembly.yaml", place)


def add_bom_row(root: Path, pn: str) -> None:
    """A BOM row for `pn`, a copy of LMP-0001's row."""
    edit_csv(root, "bom.csv", lambda lines: lines.append(lines[1].replace("LMP-0001", pn)))


def us1_record(root: Path) -> Path:
    """US1: one existing part, mounted to a product part by one interface (FR-009), one tooling occurrence and
    one kit occurrence beside the product."""
    place_existing(root, EXISTING_PN)
    edit(
        root,
        "interfaces.yaml",
        lambda document: document["interfaces"].append(interface("IF-900", "@existing-one", "LMP-0001")),
    )
    place_with_role(root, TOOLING_PN, "tooling")
    place_with_role(root, KIT_PN, "kit")
    add_bom_row(root, KIT_PN)
    return root


def role_findings(root: Path) -> list[tuple[str, str | None, str | None]]:
    return [(f.code, f.pointer, f.subject) for f in validate(root) if f.code in ROLE_CODES]


def test_us1_a_record_with_an_existing_part_a_tooling_and_a_kit_occurrence_validates_clean(
    lamp_arm: Path,
) -> None:
    assert validate(us1_record(lamp_arm)) == []


@pytest.mark.parametrize("role", ["product", "kit"])
def test_us1_an_existing_occurrence_with_role_product_or_kit_is_a_role_conflict(
    lamp_arm: Path, role: str
) -> None:
    place_existing(us1_record(lamp_arm), "LMP-0017", "extra", role=role)
    conflicts = [item for item in role_findings(lamp_arm) if item[0] == "assembly.role_conflict"]
    assert [(pointer, subject) for _, pointer, subject in conflicts] == [
        (f"/occurrences/{len(yaml_occurrences(lamp_arm)) - 1}/role", "LMP-0017@extra")
    ]


def yaml_occurrences(root: Path) -> list[Any]:
    return yaml.safe_load((root / "design/assembly.yaml").read_text(encoding="utf-8"))["occurrences"]


def test_us1_a_context_group_on_a_product_occurrence_is_a_finding_without_the_value(lamp_arm: Path) -> None:
    edit(
        us1_record(lamp_arm),
        "assembly.yaml",
        lambda assembly: assembly["occurrences"][0].update(context_group="neighbours"),
    )
    findings = [f for f in validate(lamp_arm) if f.code == "assembly.context_group_without_context"]
    assert [(f.pointer, f.subject) for f in findings] == [
        ("/occurrences/0/context_group", "LMP-0011@ring-base")
    ]
    assert "neighbours" not in findings[0].message


@pytest.mark.parametrize("group", ["mounting", "neighbours"])
def test_us1_an_existing_part_in_a_scene_group_is_a_customer_group_finding(
    lamp_arm: Path, group: str
) -> None:
    place_existing(us1_record(lamp_arm), "LMP-0017", "extra", context_group=group)
    assert [item[0] for item in role_findings(lamp_arm)] == ["assembly.customer_group"]


def test_us1_a_placed_existing_part_with_no_bom_row_is_no_quantity_or_missing_part_finding(
    lamp_arm: Path,
) -> None:
    codes = {finding.code for finding in validate(us1_record(lamp_arm))}
    assert not codes & {"bom.quantity", "bom.missing_part"}


def bom_quantity_subjects(root: Path) -> list[str | None]:
    return [finding.subject for finding in validate(root) if finding.code == "bom.quantity"]


@pytest.mark.parametrize("role", ["product", "kit"])
def test_the_bom_quantity_counts_a_product_and_a_kit_occurrence(lamp_arm: Path, role: str) -> None:
    """LMP-0011's BOM row says 3 and three occurrences place it."""
    edit(lamp_arm, "assembly.yaml", lambda assembly: assembly["occurrences"][2].update(role=role))
    assert bom_quantity_subjects(lamp_arm) == []


@pytest.mark.parametrize("role", ["context", "tooling"])
def test_the_bom_quantity_leaves_out_a_context_and_a_tooling_occurrence(lamp_arm: Path, role: str) -> None:
    edit(lamp_arm, "assembly.yaml", lambda assembly: assembly["occurrences"][2].update(role=role))
    assert bom_quantity_subjects(lamp_arm) == ["LMP-0011"]


def add_duplicate_occurrence_id(root: Path) -> None:
    """A second occurrence with an id already used: the inventory is refused."""
    edit(
        root,
        "assembly.yaml",
        lambda assembly: assembly["occurrences"].append(dict(assembly["occurrences"][0])),
    )


def test_with_a_refused_inventory_no_role_rule_runs_and_the_bom_quantity_counts_every_occurrence(
    lamp_arm: Path,
) -> None:
    place_existing(lamp_arm, "LMP-0017", "extra", role="product", context_group="mounting")
    add_duplicate_occurrence_id(lamp_arm)
    edit(lamp_arm, "assembly.yaml", lambda assembly: assembly["occurrences"][2].update(role="tooling"))
    findings = validate(lamp_arm)
    assert any(finding.code == "assembly.occurrence" for finding in findings)
    assert not {finding.code for finding in findings} & ROLE_CODES
    # the tooling occurrence still counts, as it did before roles: three occurrences, a BOM row of three
    assert bom_quantity_subjects(lamp_arm) == []


def test_a_bom_quantity_with_every_occurrence_resolving_to_tooling_is_a_finding(lamp_arm: Path) -> None:
    def retool(assembly: dict[str, Any]) -> None:
        for occurrence in assembly["occurrences"]:
            if occurrence["PN"] == "LMP-0011":
                occurrence["role"] = "tooling"

    edit(lamp_arm, "assembly.yaml", retool)
    assert bom_quantity_subjects(lamp_arm) == ["LMP-0011"]


UNKNOWN_PN = "LMP-0099"


def place_unrecorded(root: Path) -> None:
    def place(assembly: dict[str, Any]) -> None:
        assembly["occurrences"].append({"id": "ghost", "PN": UNKNOWN_PN})
        assembly["subassemblies"][1]["occurrences"].append("@ghost")

    edit(root, "assembly.yaml", place)


def test_an_explicit_occurrence_of_a_part_with_no_record_is_unknown_and_not_categorised(
    lamp_arm: Path,
) -> None:
    place_unrecorded(lamp_arm)
    codes = [finding.code for finding in validate(lamp_arm)]
    assert codes == ["assembly.unknown_part"]


@pytest.mark.parametrize(
    ("stage", "codes"),
    [
        (Stage.ground, []),
        (Stage.intent, []),
        (Stage.specify, []),
        (Stage.concept, []),
        (Stage.layout, ["record.no_parts"]),
        (Stage.parts, ["record.no_parts"]),
        (Stage.detail, ["record.no_parts"]),
        (Stage.bom, ["record.no_parts"]),
        (Stage.analysis, ["record.no_parts"]),
        (Stage.critique, ["record.no_parts"]),
        (Stage.reconcile, ["record.no_parts"]),
        (Stage.design_freeze, ["record.no_parts"]),
        (Stage.release, ["record.no_parts"]),
    ],
)
def test_the_template_placeholder_is_covered_by_no_parts_from_the_layout_stage_on(
    template: Path, stage: Stage, codes: list[str]
) -> None:
    """The expected findings are listed by stage, not derived from the shipped flow or the stage order."""
    findings = validate(at_stage(template, stage), stage_outputs=SHIPPED_OUTPUTS)
    assert [finding.code for finding in findings] == codes


PART_BREAKS = {
    "unreadable": lambda part: "PN: [\n",
    "invalid": lambda part: yaml.safe_dump({**part, "make_buy": "nonsense"}, sort_keys=False),
}


@pytest.mark.parametrize("how", list(PART_BREAKS))
def test_a_placed_part_whose_part_yaml_is_refused_gives_the_readers_error_and_no_category(
    lamp_arm: Path, how: str
) -> None:
    path = lamp_arm / documents.part("LMP-0004").path
    part = yaml.safe_load(path.read_text(encoding="utf-8"))
    path.write_text(PART_BREAKS[how](part), encoding="utf-8")
    findings = validate(lamp_arm)
    refusals = [finding for finding in findings if finding.path == documents.part("LMP-0004").path]
    assert refusals
    assert {finding.severity for finding in refusals} == {Severity.error}
    assert "assembly.category_ambiguous" not in {finding.code for finding in findings}


LOOSE_PN = "LMP-0018"


def _place_loose(root: Path, role: str) -> None:
    """One explicit occurrence `loose` of LOOSE_PN with `role`, in the arm subassembly."""

    def place(assembly: dict[str, Any]) -> None:
        assembly["occurrences"].append({"id": "loose", "PN": LOOSE_PN, "role": role})
        assembly["subassemblies"][1]["occurrences"].append("@loose")

    edit(root, "assembly.yaml", place)


def _summary(findings: list[Finding]) -> list[tuple[str, str | None, str | None, str | None]]:
    return [(f.code, f.path, f.pointer, f.subject) for f in findings]


@pytest.mark.parametrize("role", ["kit", "tooling", "context"])
def test_a_non_product_occurrence_with_no_part_record_gives_unknown_part_and_no_category_finding(
    lamp_arm: Path, role: str
) -> None:
    """FR-051: the occurrence gets no category, so validate adds no `assembly.category_ambiguous`; the inventory's
    finding names the fault."""
    _place_loose(lamp_arm, role)
    assert _summary(validate(lamp_arm)) == [
        ("assembly.unknown_part", "design/assembly.yaml", "/occurrences/3/PN", LOOSE_PN)
    ]


@pytest.mark.parametrize("role", ["kit", "tooling", "context"])
def test_a_non_product_occurrence_of_an_unread_part_gives_the_readers_error_and_no_category_finding(
    lamp_arm: Path, role: str
) -> None:
    """FR-051: the part.yaml exists but doesn't read, so the occurrence gets no category; the reader's error
    blocks, beside the inventory's finding."""
    folder = lamp_arm / "design/parts" / LOOSE_PN
    folder.mkdir()
    (folder / "part.yaml").write_text("PN: [\n", encoding="utf-8")
    _place_loose(lamp_arm, role)
    assert _summary(validate(lamp_arm)) == [
        ("record.unreadable", f"design/parts/{LOOSE_PN}/part.yaml", None, None),
        ("assembly.unknown_part", "design/assembly.yaml", "/occurrences/3/PN", LOOSE_PN),
    ]


def test_the_role_findings_quote_no_identity(lamp_arm: Path) -> None:
    place_existing(lamp_arm, "LMP-0017", "extra", role="product", context_group="mounting")
    edit(lamp_arm, "assembly.yaml", lambda a: a["occurrences"][0].update(context_group="neighbours"))
    findings = [f for f in validate(lamp_arm) if f.code in ROLE_CODES]
    assert len(findings) >= 3
    assert all("LMP-" not in f.message and "extra" not in f.message for f in findings)
    assert all(f.subject is not None for f in findings)


def test_validate_gives_the_tool_envelope_findings_at_the_entry_quoting_no_value(lamp_arm: Path) -> None:
    """FR-053 through validate: a part the record holds is clean, an unknown one and an entry with both fields are
    each one error at the entry."""
    unknown_part, held = "LMP-9999", "LMP-0001"

    def change(assembly: dict[str, Any]) -> None:
        assembly["operations"][0]["tool_access"] = [
            {"tool": "zq-driver", "envelope_part": held},
            {"tool": "zq-driver", "envelope_part": unknown_part},
            {
                "tool": "zq-driver",
                "envelope_part": held,
                "envelope": {"status": "unknown", "reason": "not measured"},
            },
        ]

    edit(lamp_arm, "assembly.yaml", change)
    findings = validate(lamp_arm)
    assert [(f.code, f.severity, f.pointer, f.subject) for f in findings] == [
        (
            "assembly.envelope_part_unknown",
            Severity.error,
            "/operations/0/tool_access/1/envelope_part",
            "heat_set_base_bushing",
        ),
        (
            "assembly.envelope_conflict",
            Severity.error,
            "/operations/0/tool_access/2",
            "heat_set_base_bushing",
        ),
    ]
    for finding in findings:
        assert not {unknown_part, held, "zq-driver"} & set(finding.message.split())
        assert unknown_part not in finding.message + (finding.action or "")


# --------------------------------------------------------------------------- US4: a bench-built unit (spec 006)

UNIT_STEPS = (
    "heat_set_head_bushing",
    "heat_set_socket_insert",
    "press_elbow_pin",
    "ring_elbow",
    "press_head_pin",
    "ring_head",
)
BENCH_ARM = {"id": "bench_arm", "kind": "bench", "part": "LMP-0002", "sub_build": "arm_sub"}


def arm_place(ident: str, part: str, into: str, retained_by: str) -> dict[str, Any]:
    return {
        "id": ident,
        "kind": "place",
        "part": part,
        "into": into,
        "direction": [0, 0, -1],
        "acceptance": {"kind": "engaged", "features": ["seat"]},
        "sub_build": "arm_sub",
        "retained_by": [retained_by],
    }


# The arm unit's places of its upper link and head, which no lamp-arm step installs: without them both float beside
# the unit's base (FR-023). The elbow pin and the head pin, pressed later in the unit, retain them (FR-018).
ARM_PLACES = (
    arm_place("place_upper_link", "LMP-0003", "LMP-0002", "press_elbow_pin"),
    arm_place("place_head", "LMP-0004", "LMP-0003", "press_head_pin"),
)


def us4_record(root: Path) -> Path:
    """US4 scenario 1 on the lamp arm: the arm built on the bench as the arm_sub unit on its lower link, its upper
    link and head placed first, placed onto
    the base, then the base pin pressed into the placed unit's lower link and ringed, which retains it. The base pin
    and its ring move to base_sub, as the main build installs them."""

    def change(assembly: dict[str, Any]) -> None:
        steps = {step["id"]: step for step in assembly["operations"]}
        unit = [{**steps[ident], "sub_build": "arm_sub"} for ident in UNIT_STEPS]
        place = {
            "id": "place_arm",
            "kind": "place",
            "part": "arm_sub",
            "into": "LMP-0001",
            "direction": [0, 0, -1],
            "acceptance": {"kind": "engaged", "features": ["base_pin"]},
            "retained_by": ["press_base_pin"],
        }
        main = [steps["heat_set_base_bushing"], place, steps["press_base_pin"], steps["ring_base"]]
        assembly["operations"] = [dict(BENCH_ARM), *ARM_PLACES, *unit, *main]
        base_sub, arm_sub = assembly["subassemblies"]
        base_sub["parts"].append("LMP-0005")
        base_sub["occurrences"] = ["@ring-base"]
        arm_sub["parts"].remove("LMP-0005")
        arm_sub["occurrences"].remove("@ring-base")

    edit(root, "assembly.yaml", change)
    return root


def second_bench(assembly: dict[str, Any]) -> None:
    assembly["operations"].insert(2, {**BENCH_ARM, "id": "bench_arm_again"})


def never_placed(assembly: dict[str, Any]) -> None:
    """No step installs the unit: the place and the main steps into it are gone."""
    gone = {"place_arm", "press_base_pin", "ring_base"}
    assembly["operations"] = [step for step in assembly["operations"] if step["id"] not in gone]


def existing_on_the_bench(assembly: dict[str, Any]) -> None:
    assembly["operations"][0]["part"] = "@existing-one"


def existing_fastened(assembly: dict[str, Any]) -> None:
    assembly["operations"].append(
        {
            "id": "fasten_desk",
            "kind": "fasten",
            "part": "@existing-one",
            "into": "LMP-0001",
            "direction": [0, 0, -1],
            "acceptance": {"kind": "torqued", "features": ["screw_head"]},
        }
    )


def with_existing(root: Path) -> None:
    """US1's existing desk, mounted to the base plate by one interface."""
    place_existing(root, EXISTING_PN)
    edit(
        root,
        "interfaces.yaml",
        lambda document: document["interfaces"].append(interface("IF-900", "@existing-one", "LMP-0001")),
    )


@pytest.mark.parametrize(
    ("change", "existing", "expected"),
    [
        pytest.param(None, False, set(), id="1: bench, unit, place, retaining press: clean"),
        pytest.param(
            second_bench,
            False,
            {("assembly.bench_misplaced", "/operations/2", "bench_arm_again")},
            id="2: a second bench",
        ),
        pytest.param(
            never_placed,
            False,
            {("assembly.sub_build_not_installed", "/operations/8", "ring_head")},
            id="3: a unit no step installs",
        ),
        pytest.param(
            existing_on_the_bench,
            True,
            {
                ("existing.installed", "/operations/0", "bench_arm"),
                ("existing.base", "/operations/0", "bench_arm"),
                ("assembly.bench_misplaced", "/operations/0", "bench_arm"),
                # The lower link, no longer the base, floats in the unit (FR-023).
                ("assembly.never_installed", "/subassemblies/1/parts/0", "arm_sub"),
            },
            id="5: existing equipment as a bench's part",
        ),
        pytest.param(
            existing_fastened,
            True,
            {("existing.installed", "/operations/13", "fasten_desk")},
            id="5: existing equipment as a joining step's part",
        ),
    ],
)
def test_us4_validate_on_a_bench_built_unit(
    lamp_arm: Path, change: Callable[[Any], None] | None, existing: bool, expected: set[Any]
) -> None:
    """US4 scenarios 1, 2, 3 and 5 through validate on a copy of the lamp-arm record. Scenario 1's press into the
    placed unit's lower link finds it in place, because the place moved the unit into the main build. Scenario 5's
    bench on existing equipment is also `existing.base` (FR-007), and its part isn't a product occurrence
    (`assembly.bench_misplaced`, FR-021)."""
    us4_record(lamp_arm)
    if existing:
        with_existing(lamp_arm)
    if change is not None:
        edit(lamp_arm, "assembly.yaml", change)
    assert {(item.code, item.pointer, item.subject) for item in validate(lamp_arm)} == expected


# --------------------------------------------------------------------------- US2: a placed part names what holds it


def step_edit(ident: str, **fields: Any) -> Callable[[Path], None]:
    """A change to the US4 record that sets `fields` on step `ident`; a None field drops it."""

    def change(assembly: dict[str, Any]) -> None:
        [step] = [step for step in assembly["operations"] if step["id"] == ident]
        for key, value in fields.items():
            if value is None:
                step.pop(key, None)
            else:
                step[key] = value

    return lambda root: edit(root, "assembly.yaml", change)


def retained_by_an_inspection(root: Path) -> None:
    """The base plate is inspected last, and the unit's place names that inspection as its retainer."""

    def change(assembly: dict[str, Any]) -> None:
        look = {
            "id": "inspect_base",
            "kind": "inspect",
            "part": "LMP-0001",
            "acceptance": {"kind": "inspected", "features": ["top_face"]},
        }
        assembly["operations"].append(look)

    edit(root, "assembly.yaml", change)
    step_edit("place_arm", retained_by=["inspect_base"])(root)


def context_placed(root: Path) -> None:
    """A context occurrence in the arm unit, placed onto the lower link with no `retained_by`."""
    place_with_role(root, "LMP-0013", "context")
    place = arm_place("place_context", "@context-one", "LMP-0002", "")
    place.pop("retained_by")
    edit(root, "assembly.yaml", lambda assembly: assembly["operations"].insert(3, place))


def interface_without_the_upper_link(root: Path) -> None:
    """The upper link's place cites a new interface between the base plate and the lower link."""
    edit(
        root,
        "interfaces.yaml",
        lambda document: document["interfaces"].append(interface("IF-901", "LMP-0001", "LMP-0002")),
    )
    step_edit("place_upper_link", interface="IF-901")(root)


UPPER_LINK, ARM = ("/operations/1", "place_upper_link"), ("/operations/10", "place_arm")


@pytest.mark.parametrize(
    ("change", "expected"),
    [
        pytest.param(
            step_edit("place_upper_link", retained_by=None),
            {("assembly.place_unretained", *UPPER_LINK)},
            id="1: a product part with no retained_by",
        ),
        pytest.param(
            step_edit("place_arm", retained_by=None),
            {("assembly.place_unretained", *ARM)},
            id="1: a unit with no retained_by",
        ),
        pytest.param(None, set(), id="2: retained by a later joining step: clean"),
        pytest.param(
            step_edit("place_arm", retained_by=["heat_set_base_bushing"]),
            {("assembly.retained_by_not_joining", *ARM)},
            id="3: an earlier step",
        ),
        pytest.param(
            step_edit("place_upper_link", retained_by=["press_base_pin"]),
            {("assembly.retained_by_not_joining", *UPPER_LINK)},
            id="3: a step of another build",
        ),
        pytest.param(
            retained_by_an_inspection,
            {("assembly.retained_by_not_joining", *ARM)},
            id="3: an inspect step",
        ),
        pytest.param(
            step_edit("place_arm", retained_by=["press_nothing"]),
            {("assembly.retained_by_unknown", *ARM)},
            id="3: a name that matches no step",
        ),
        pytest.param(context_placed, set(), id="4: a context part with no retained_by"),
        pytest.param(
            interface_without_the_upper_link,
            {("assembly.place_interface_end", *UPPER_LINK)},
            id="FR-016: a cited interface without the placed part",
        ),
        pytest.param(
            step_edit("place_upper_link", interface="IF-002"),
            set(),
            id="FR-016: the lamp arm's descriptive interface leaves the place unknown, no error",
        ),
        pytest.param(
            step_edit("place_arm", interface="IF-999"),
            {("assembly.place_interface_unknown", *ARM)},
            id="FR-016: a cited interface id that interfaces.yaml doesn't list",
        ),
    ],
)
def test_us2_validate_on_placed_parts(
    lamp_arm: Path, change: Callable[[Path], None] | None, expected: set[Any]
) -> None:
    """US2 scenarios 1 to 4 and FR-016 through validate on a copy of the lamp-arm record built as US4's: each finding
    is an error at assembly.yaml and the place step's pointer, the step its subject, with fixed text naming no step."""
    us4_record(lamp_arm)
    if change is not None:
        change(lamp_arm)
    found = validate(lamp_arm)
    assert {(item.code, item.pointer, item.subject) for item in found} == expected
    for item in found:
        assert (item.severity, item.path) == (Severity.error, documents.ASSEMBLY.path)
        for value in ("place_", "press_", "heat_set_", "inspect_base", "IF-"):
            assert value not in item.message + (item.action or "")


def head_floats(assembly: dict[str, Any]) -> None:
    """The unit no longer places its head, which stays a member of arm_sub that no step installs."""
    assembly["operations"] = [step for step in assembly["operations"] if step["id"] != "place_head"]


def test_validate_gives_an_installed_units_floating_member_with_the_sub_build_as_subject(
    lamp_arm: Path,
) -> None:
    """FR-023: US4's unit is installed, but its head is neither its base nor installed by any of its steps, so it
    floats beside the base. Validate gives `assembly.never_installed` with the sub-build as its subject, at the
    head's entry in the sub-build's `parts` list, and fixed text that names no record value."""
    us4_record(lamp_arm)
    edit(lamp_arm, "assembly.yaml", head_floats)
    [found] = [item for item in validate(lamp_arm) if item.code == "assembly.never_installed"]
    assert (found.severity, found.path, found.pointer, found.subject) == (
        Severity.error,
        documents.ASSEMBLY.path,
        "/subassemblies/1/parts/2",
        "arm_sub",
    )
    for value in ("arm_sub", "LMP-", "place_", "bench_arm"):
        assert value not in found.message
        assert value not in (found.action or "")


def upper_and_head_float_as_occurrences(assembly: dict[str, Any]) -> None:
    """The unit's upper link and head become explicit occurrences with distinctive ids, and the unit no longer
    places either, so both are members of arm_sub that no step installs."""
    assembly["operations"] = [
        step for step in assembly["operations"] if step["id"] not in {"place_upper_link", "place_head"}
    ]
    arm_sub = assembly["subassemblies"][1]
    for ident, pn in (("zq-upper", "LMP-0003"), ("zq-head", "LMP-0004")):
        assembly["occurrences"].append({"id": ident, "PN": pn})
        arm_sub["parts"].remove(pn)
        arm_sub["occurrences"].append(f"@{ident}")


def test_validate_gives_each_floating_member_of_a_sub_build_its_own_never_installed(lamp_arm: Path) -> None:
    """FR-023: a sub-build with two floating members gives one `assembly.never_installed` per member, in record
    order, each with the sub-build as its subject and at that member's own entry under `occurrences`, so neither
    member passes silently. The fixed text names neither member nor any PN."""
    us4_record(lamp_arm)
    edit(lamp_arm, "assembly.yaml", upper_and_head_float_as_occurrences)
    found = [item for item in validate(lamp_arm) if item.code == "assembly.never_installed"]
    assert [(item.severity, item.path, item.pointer, item.subject) for item in found] == [
        (Severity.error, documents.ASSEMBLY.path, "/occurrences/3", "arm_sub"),
        (Severity.error, documents.ASSEMBLY.path, "/occurrences/4", "arm_sub"),
    ]
    for item in found:
        for value in ("zq-upper", "zq-head", "LMP-", "arm_sub"):
            assert value not in item.message
            assert value not in (item.action or "")
