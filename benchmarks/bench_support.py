# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""Builders for the benchmarks' inputs. Each runs in a fixture, outside the measured region.

The helpers are small copies of what the tests build (packages/benchhand-core/tests/flow/conftest.py,
tests/record/impact/test_compare.py, tests/record/evidence/conftest.py), so the benchmarks depend on no test module.
"""

from __future__ import annotations

import copy
import hashlib
import json
import re
import shutil
from collections.abc import Callable, Mapping
from pathlib import Path
from typing import Any

import yaml
from benchhand_contracts import schema_at
from benchhand_contracts.models.tool.descriptor_schema import (
    Access,
    ExecutionMode,
    StageGateClass,
    ToolAnnotations,
    ToolDescriptor,
)
from benchhand_contracts.models.tool.registry_schema import ContractReference
from benchhand_core.flow.cel import CelCheck, CelIssue, ScopeSlot
from benchhand_core.flow.definition import RuleListKind, RulesBundle, VerifiedRuleList
from benchhand_core.middleware.registry import ToolSchemas
from benchhand_core.record.evidence.paths import LEGACY_ROOT
from benchhand_core.record.migrate import MigrationStatus
from cel_expr_python import cel
from storage_run.convert import convert_prototype

REPOSITORY = Path(__file__).resolve().parents[1]
LAMP_ARM_HW = REPOSITORY / "reference" / "examples" / "lamp-arm" / "hw"
PROTOTYPE_FLOW = REPOSITORY / "tests" / "fixtures" / "flow" / "prototype-412b5d9"

_ACTIVATION = "https://benchhand.github.io/benchhand/contracts/flow/activation.schema.json"
_BUNDLE = "https://benchhand.github.io/benchhand/contracts/cel/bundle.schema.json"
_SLOT_MODELS = {
    ScopeSlot.gate_requirement: "GateActivation",
    ScopeSlot.edge_guard: "EdgeActivation",
    ScopeSlot.void_scope: "VoidScopeActivation",
    ScopeSlot.stage_check: "StageCheckActivation",
    ScopeSlot.approval_scope_selector: "ReapprovalScopeActivation",
}
_ERROR = re.compile(r"ERROR: <input>:(\d+):(\d+): ")

# The intent gate of the prototype flow asks for a selection decision the lamp-arm record doesn't hold yet. These two
# texts are the ones the flow tests swap (tests/flow/test_transition.py), so the flow loads and the benchmarks
# reach the stages past it.
_INTENT_HUMAN = "        - record.selection.decision.present\n        - answer.approved\n"
_OPEN_INTENT = '        - policy.mode == "auto" || answer.approved\n'


class SyntaxOnlyCel:
    """A `FlowCel` that checks syntax only, on cel-expr-python: every variable of the slot's activation model is
    declared dyn. It stands in for the host adapter the flow doesn't use yet, as the flow tests' stand-in does."""

    def check(self, scope: ScopeSlot, expression: str) -> CelCheck:
        model = schema_at(f"{_ACTIVATION}#/$defs/{_SLOT_MODELS[scope]}")
        env = cel.NewEnv(variables=dict.fromkeys(model["properties"], cel.Type.DYN))
        try:
            program = env.compile(expression)
        except RuntimeError as error:
            issues = {(int(line), int(column)) for line, column in _ERROR.findall(str(error))}
            return CelCheck(
                tuple(CelIssue(line, column, "a syntax error") for line, column in sorted(issues)), None, None
            )
        return CelCheck((), None, program)

    def eval(self, program: object, activation: Mapping[str, object]) -> object:
        assert isinstance(program, cel.Expression)
        return program.eval(data=dict(activation)).plain_value()

    def constant(self, scope: ScopeSlot, program: object) -> object | None:
        assert isinstance(program, cel.Expression)
        try:
            return program.eval(data={}).plain_value()
        except RuntimeError:
            return None


def verified_bundles() -> dict[RuleListKind, VerifiedRuleList]:
    """A verified rule list for each of the prototype flow's lists: the list's bytes, and a bundle from the bundle
    contract's example, bound to that file and those bytes."""
    example = schema_at(_BUNDLE)["examples"][0]
    output_types = {RuleListKind.checks_by_iteration: "list(string)", RuleListKind.rigor: "list(string)"}
    bundles = {}
    for kind in RuleListKind:
        file = f"{kind.value.replace('_', '-')}.celpolicy"
        source = (PROTOTYPE_FLOW / file).read_bytes()
        bundle = copy.deepcopy(example)
        bundle["rule_list"] |= {
            "file": file,
            "source_sha256": hashlib.sha256(source).hexdigest(),
            "scope": f"rule_list.{kind.value}",
            "kind": kind.value,
            "output_type": output_types.get(kind, "string"),
        }
        bundles[kind] = VerifiedRuleList(kind, source, RulesBundle.model_validate(bundle))
    return bundles


def prototype_flow_source() -> bytes:
    """The prototype flow's flow.yaml with the intent gate's selection requirement dropped."""
    text = (PROTOTYPE_FLOW / "flow.yaml").read_text(encoding="utf-8")
    assert _INTENT_HUMAN in text
    return text.replace(_INTENT_HUMAN, _OPEN_INTENT, 1).encode("utf-8")


def convert_lamp_arm(root: Path) -> Path:
    """The reference lamp-arm record, converted to the current record version into `root`/design. Returns `root`."""
    result = convert_prototype(LAMP_ARM_HW, root)
    assert result.status in (MigrationStatus.ready, MigrationStatus.current), result.refusals
    return root


def _edit_yaml(path: Path, change: Callable[[Any], None]) -> None:
    data = yaml.safe_load(path.read_text(encoding="utf-8"))
    change(data)
    path.write_text(yaml.safe_dump(data, sort_keys=False, allow_unicode=True), encoding="utf-8")


def grow_parts(root: Path, total: int) -> None:
    """The lamp arm grown to `total` parts: LMP-0012 up copy the base plate, each with its own model source."""
    folder = root / "design" / "parts"
    for number in range(12, total + 1):
        pn = f"LMP-{number:04d}"
        shutil.copytree(folder / "LMP-0001", folder / pn)
        _edit_yaml(folder / pn / "part.yaml", lambda data, pn=pn: data.update(PN=pn))
        (folder / pn / "model.py").write_text(f"# {pn}\n", encoding="utf-8")
    _edit_yaml(
        root / "design" / "assembly.yaml",
        lambda data: data["subassemblies"][0]["parts"].extend(f"LMP-{n:04d}" for n in range(12, total + 1)),
    )


def _sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


_SNAPSHOT_DOCUMENTS = (
    "product.yaml",
    "requirements.yaml",
    "interfaces.yaml",
    "assembly.yaml",
    "manufacturing/capabilities.yaml",
    "manufacturing/materials.yaml",
    "manufacturing/selection.yaml",
)


def seal_legacy_version(root: Path, version: str = "v1") -> None:
    """Snapshot design/ and seal it under the prototype's hw/versions/<version>/, where a legacy read finds it: the
    record documents, each part.yaml, and a manifest listing the sha256 of every file."""
    design = root / "design"
    folder = root / LEGACY_ROOT / "versions" / version
    record = folder / "record"
    for rel in _SNAPSHOT_DOCUMENTS:
        if (design / rel).is_file():
            (record / rel).parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(design / rel, record / rel)
    for part in sorted((design / "parts").glob("*/part.yaml")):
        target = record / "parts" / part.parent.name / "part.yaml"
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(part, target)
    parts = {
        path.parent.name: {"source_sha256": _sha256(path)}
        for path in sorted((design / "parts").glob("*/model.py"))
    }
    files = {
        path.relative_to(folder).as_posix(): _sha256(path)
        for path in sorted(folder.rglob("*"))
        if path.is_file() and path.name != "manifest.json"
    }
    manifest = {"files": files, "version": version, "parts": parts}
    (folder / "manifest.json").write_text(json.dumps(manifest, indent=1, sort_keys=True), encoding="utf-8")


def change_material_grade(root: Path) -> None:
    """A grade change of the first material profile, which LMP-0001 and LMP-0004 print in: the current record then
    differs from the sealed version."""
    _edit_yaml(
        root / "design" / "manufacturing" / "materials.yaml",
        lambda data: data["profiles"][0].update(
            grade={"status": "not_applicable", "reason": "benchmark grade"}
        ),
    )


def add_fastening_steps(root: Path, count: int) -> None:
    """`count` more occurrences of the retaining ring, each fastened into the base plate by a step of its own, so the
    assembly-order walk holds a build state that changes at every step (the one `MAX_STEP_STATE` bounds)."""
    extra = [f"extra{index}" for index in range(count)]

    def change(record: dict[str, Any]) -> None:
        record["occurrences"] += [{"id": name, "PN": "LMP-0011"} for name in extra]
        record["subassemblies"][1]["occurrences"] += [f"@{name}" for name in extra]
        record["operations"] += [
            {
                "id": f"fix{index}",
                "kind": "fasten",
                "part": f"@{name}",
                "into": "LMP-0001",
                "direction": [0, 0, -1],
                "acceptance": {"kind": "seated", "features": ["head", "face"]},
            }
            for index, name in enumerate(extra)
        ]

    _edit_yaml(root / "design" / "assembly.yaml", change)


_CONTRACTS = "https://benchhand.github.io/benchhand/contracts/"
_NO_ARGUMENTS = f"{_CONTRACTS}tool/descriptor.schema.json#/$defs/NoArguments"
_NO_PAYLOAD = f"{_CONTRACTS}tool/descriptor.schema.json#/$defs/NoPayload"


def read_tool_descriptor(name: str) -> ToolDescriptor:
    """The descriptor of a synchronous read tool `name` that passes the descriptor checks."""
    return ToolDescriptor(
        name=name,
        title=name,
        description=f"The tool {name}.",
        access=Access.read,
        stage_gate_class=StageGateClass.none,
        execution_mode=ExecutionMode.sync,
        phase=2,
        annotations=ToolAnnotations(read_only=True, destructive=False, idempotent=True, open_world=False),
    )


def no_argument_schemas(name: str) -> ToolSchemas:
    """The schemas of tool `name`, whose input contract is `NoArguments` (so `{}` passes validation) and whose
    output schema every envelope passes."""
    return ToolSchemas(
        input=ContractReference.model_validate({"id": _NO_ARGUMENTS, "version": "0.1.0"}),
        payload=ContractReference.model_validate({"id": _NO_PAYLOAD, "version": "0.1.0"}),
        input_schema=schema_at(_NO_ARGUMENTS),
        output_schema={"$id": f"{_CONTRACTS}tools/{name}.output.schema.json", "properties": {"payload": {}}},
    )
