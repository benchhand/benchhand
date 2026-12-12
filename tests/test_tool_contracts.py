# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The tool/descriptor, tool/registry and tool/provenance contracts (spec 011, plan Contracts 1 to 3)."""

from __future__ import annotations

import copy
import json
import shutil
import subprocess
import sys
from collections.abc import Callable
from importlib.resources import files
from pathlib import Path
from typing import Any, cast, get_args

import pytest
from benchhand_contracts import AuditEntry, ContractRefusal, ProvenanceStamp, violations
from benchhand_contracts.models.tool import provenance_schema
from benchhand_contracts.models.tool.audit_schema import AuditSettings, BenchhandAuditEntryProvisional
from benchhand_contracts.models.tool.descriptor_schema import BenchhandToolDescriptorProvisional
from benchhand_contracts.provenance import PROVENANCE_BRANCH_NAMES, ProvenanceStampBranch
from pydantic import TypeAdapter, ValidationError

BASE = "https://benchhand.github.io/benchhand/contracts"
DESCRIPTOR_ID = f"{BASE}/tool/descriptor.schema.json"
REGISTRY_ID = f"{BASE}/tool/registry.schema.json"
PROVENANCE_ID = f"{BASE}/tool/provenance.schema.json"
AUDIT_ID = f"{BASE}/tool/audit.schema.json"
AUDIT_SETTINGS_ID = f"{AUDIT_ID}#/$defs/AuditSettings"
REPO_ROOT = Path(__file__).resolve().parents[1]
PROVENANCE_AJV_VALIDATOR = REPO_ROOT / "ui" / "shared" / "contracts" / "tool" / "provenance.validate.js"
AUDIT_AJV_VALIDATOR = REPO_ROOT / "ui" / "shared" / "contracts" / "tool" / "audit.validate.js"
AJV_READY = (
    shutil.which("node") is not None and (REPO_ROOT / "ui" / "shared" / "node_modules" / "ajv").is_dir()
)


def _schema(path: str) -> dict[str, Any]:
    return json.loads((files("benchhand_contracts") / f"schemas/{path}.schema.json").read_text())


def _descriptor(access: str) -> dict[str, Any]:
    examples = _schema("tool/descriptor")["examples"]
    return copy.deepcopy(next(example for example in examples if example["access"] == access))


def _registry() -> dict[str, Any]:
    return copy.deepcopy(_schema("tool/registry")["examples"][0])


def _stamp(*, known: bool = True) -> dict[str, Any]:
    examples = _schema("tool/provenance")["examples"]
    return copy.deepcopy(next(example for example in examples if ("tool" in example) == known))


def _pointers(schema_id: str, instance: Any) -> list[str]:
    return [violation.pointer for violation in violations(schema_id, instance)]


@pytest.mark.parametrize("access", ["read", "write", "admin"])
def test_each_access_has_a_valid_descriptor_example(access: str) -> None:
    assert violations(DESCRIPTOR_ID, _descriptor(access)) == []


def test_the_registry_example_is_valid() -> None:
    assert violations(REGISTRY_ID, _registry()) == []


def test_the_registry_example_names_the_tools_own_input_model() -> None:
    entry = _registry()["tools"][0]
    assert entry["descriptor"]["name"] == "policy.get"
    assert entry["input"]["id"].endswith("/contracts/policy/effective.schema.json#/$defs/PolicyGetInput")


@pytest.mark.parametrize(
    ("field", "value"),
    [("access", "dev"), ("stage_gate_class", "build"), ("execution_mode", "async")],
)
def test_a_value_outside_a_union_is_refused(field: str, value: str) -> None:
    descriptor = {**_descriptor("write"), field: value}
    assert _pointers(DESCRIPTOR_ID, descriptor) == [f"/{field}"]


@pytest.mark.parametrize("pointer", ["", "/annotations"])
def test_a_descriptor_is_closed(pointer: str) -> None:
    descriptor = _descriptor("read")
    target = descriptor["annotations"] if pointer else descriptor
    target["when_to_use"] = "before a seal"
    assert _pointers(DESCRIPTOR_ID, descriptor) == [pointer]


@pytest.mark.parametrize("name", ["Flow.guide", "flow..guide", "flow.guide.", "policy set", "1flow.guide"])
def test_a_name_outside_the_tool_name_pattern_is_refused(name: str) -> None:
    assert _pointers(DESCRIPTOR_ID, {**_descriptor("read"), "name": name}) == ["/name"]


@pytest.mark.parametrize("phase", [-1, 8])
def test_a_phase_outside_the_design_plan_is_refused(phase: int) -> None:
    assert _pointers(DESCRIPTOR_ID, {**_descriptor("read"), "phase": phase}) == ["/phase"]


def test_an_admin_descriptor_may_name_its_command_line() -> None:
    # bhn-mol-rk7c.11: tool/descriptor 0.2.0 adds the optional cli_command.
    descriptor = {**_descriptor("admin"), "cli_command": "benchhand <provider> <admin-cmd>"}

    assert _schema("tool/descriptor")["x-version"] == "0.2.0"
    assert violations(DESCRIPTOR_ID, descriptor) == []
    model = BenchhandToolDescriptorProvisional.model_validate(descriptor)
    assert model.cli_command == "benchhand <provider> <admin-cmd>"
    assert BenchhandToolDescriptorProvisional.model_validate(_descriptor("admin")).cli_command is None


@pytest.mark.parametrize(
    "command",
    [
        "provider cli_admin",
        "benchhand",
        "benchhand ",
        "benchhand  setup",
        "benchhand \t",
        "benchhand \n",
        "benchhand setup\nrm",
        "benchhand setup ",
    ],
)
def test_a_command_line_that_is_not_a_benchhand_command_is_refused(command: str) -> None:
    descriptor = {**_descriptor("admin"), "cli_command": command}

    assert _pointers(DESCRIPTOR_ID, descriptor) == ["/cli_command"]
    with pytest.raises(ValidationError):
        BenchhandToolDescriptorProvisional.model_validate(descriptor)


@pytest.mark.parametrize("definition", ["NoArguments", "NoPayload"])
def test_no_arguments_and_no_payload_accept_only_an_empty_object(definition: str) -> None:
    schema_id = f"{DESCRIPTOR_ID}#/$defs/{definition}"
    assert violations(schema_id, {}) == []
    assert _pointers(schema_id, {"part": "LMP-0003"}) == [""]


@pytest.mark.parametrize("field", ["input_schema", "output_schema"])
@pytest.mark.parametrize(
    "path",
    [
        "../policy.get.input.schema.json",
        "tools\\policy.get.input.schema.json",
        "\\\\server\\share\\policy.get.input.schema.json",
        "C:/tools/policy.get.input.schema.json",
        "c:policy.get.input.schema.json",
        "/tools/policy.get.input.schema.json",
    ],
)
def test_a_generated_schema_path_stays_under_the_registry(field: str, path: str) -> None:
    registry = _registry()
    registry["tools"][0][field] = path
    assert _pointers(REGISTRY_ID, registry) == [f"/tools/0/{field}"]


def test_a_generated_schema_path_may_name_a_subdirectory() -> None:
    registry = _registry()
    registry["tools"][0]["input_schema"] = "policy/get:input.schema.json"
    assert violations(REGISTRY_ID, registry) == []


@pytest.mark.parametrize(
    ("field", "value"),
    [
        ("id", "https://example.com/contracts/record/policy.schema.json"),
        ("id", f"{BASE}/record/policy.schema.json#/properties/rigor"),
        ("version", "1.1"),
    ],
)
def test_a_contract_reference_names_a_published_contract_and_its_version(field: str, value: str) -> None:
    registry = _registry()
    registry["tools"][0]["payload"][field] = value
    assert _pointers(REGISTRY_ID, registry) == [f"/tools/0/payload/{field}"]


@pytest.mark.parametrize("known", [True, False])
def test_each_provenance_example_is_valid(known: bool) -> None:
    assert violations(PROVENANCE_ID, _stamp(known=known)) == []


@pytest.mark.parametrize("field", ["time", "call_id"])
def test_a_stamp_refuses_a_time_or_a_call_id(field: str) -> None:
    stamp = {**_stamp(), field: "2026-11-28T10:00:00Z"}
    assert _pointers(PROVENANCE_ID, stamp) == [""]


@pytest.mark.parametrize(
    "path",
    [
        "/home/sjors/lamp/hw/product.yaml",
        "\\\\server\\share\\product.yaml",
        "../lamp/hw/product.yaml",
        "",
        "C:/Users/sjors/lamp/hw/product.yaml",
        "c:product.yaml",
    ],
)
@pytest.mark.parametrize("root", [None, "user-config"])
def test_an_input_path_outside_its_root_is_refused(path: str, root: str | None) -> None:
    stamp = _stamp()
    stamp["inputs"][0]["path"] = path
    if root:
        stamp["inputs"][0]["root"] = root
    assert set(_pointers(PROVENANCE_ID, stamp)) == {"/inputs/0/path"}


def test_an_input_under_the_user_config_root_has_a_relative_path() -> None:
    stamp = _stamp()
    stamp["inputs"] = [{"root": "user-config", "path": "benchhand.toml", "sha256": "0" * 64}]
    assert violations(PROVENANCE_ID, stamp) == []


@pytest.mark.parametrize("root", ["home", "project", "User-Config"])
def test_an_unknown_input_root_is_refused(root: str) -> None:
    stamp = _stamp()
    stamp["inputs"][0]["root"] = root
    assert _pointers(PROVENANCE_ID, stamp) == ["/inputs/0/root"]


def test_the_input_path_is_the_findings_project_path() -> None:
    project_path = "../common/finding.schema.json#/$defs/ProjectPath"
    stamp_path = _schema("tool/provenance")["$defs"]["ProvenanceInput"]["properties"]["path"]
    assert stamp_path == {"$ref": project_path}
    assert _schema("common/finding")["properties"]["path"]["$ref"] == "#/$defs/ProjectPath"


def test_the_arguments_digest_is_optional() -> None:
    stamp = _stamp()
    del stamp["arguments_sha256"]
    assert violations(PROVENANCE_ID, stamp) == []


def test_the_arguments_digest_is_sha256_hex() -> None:
    stamp = {**_stamp(), "arguments_sha256": "A" * 64}
    assert _pointers(PROVENANCE_ID, stamp) == ["/arguments_sha256"]


def test_an_unknown_tool_stamp_holds_neither_a_name_nor_a_hash_of_one() -> None:
    stamp = _stamp(known=False)
    assert stamp["unknown_tool"] is True
    assert {"tool", "tool_sha256"} & set(stamp) == set()
    assert _pointers(PROVENANCE_ID, {**stamp, "tool_sha256": "0" * 64}) == [""]
    assert _pointers(PROVENANCE_ID, {**stamp, "unknown_tool": False}) == ["/unknown_tool"]


def test_a_stamp_names_a_tool_or_its_digest_but_not_both() -> None:
    both = {**_stamp(), "unknown_tool": True}
    neither = _stamp()
    del neither["tool"], neither["contracts"]
    assert _pointers(PROVENANCE_ID, both) == [""]
    assert _pointers(PROVENANCE_ID, neither) == [""]


def test_a_known_tool_carries_its_contracts_and_an_unknown_one_none() -> None:
    known = _stamp()
    del known["contracts"]
    unknown = {**_stamp(known=False), "contracts": _stamp()["contracts"]}
    assert _pointers(PROVENANCE_ID, known) == [""]
    assert _pointers(PROVENANCE_ID, unknown) == [""]


@pytest.mark.parametrize("field", ["inputs", "providers", "cached", "benchhand_version"])
def test_a_stamp_always_holds_its_inputs_providers_cache_flag_and_version(field: str) -> None:
    stamp = _stamp(known=False)
    del stamp[field]
    assert _pointers(PROVENANCE_ID, stamp) == [""]


def test_a_provider_digest_is_optional() -> None:
    stamp = _stamp()
    del stamp["providers"][0]["code_sha256"]
    assert violations(PROVENANCE_ID, stamp) == []


@pytest.mark.parametrize("field", ["name", "version"])
def test_a_provider_without_its_name_or_version_is_refused(field: str) -> None:
    stamp = _stamp()
    del stamp["providers"][0][field]
    assert _pointers(PROVENANCE_ID, stamp) == ["/providers/0"]


@pytest.mark.parametrize("field", ["name", "version"])
def test_a_provider_with_an_empty_name_or_version_is_refused(field: str) -> None:
    stamp = _stamp()
    stamp["providers"][0][field] = ""
    assert _pointers(PROVENANCE_ID, stamp) == [f"/providers/0/{field}"]


def _identity_cases() -> dict[str, tuple[dict[str, Any], bool]]:
    """Each stamp the oneOf of tool and unknown_tool, or the dependentRequired of tool and contracts, decides,
    and whether the contract accepts it."""
    both = {**_stamp(), "unknown_tool": True}
    neither = _stamp()
    del neither["tool"], neither["contracts"]
    known_without_contracts = _stamp()
    del known_without_contracts["contracts"]
    drive_path = _stamp()
    drive_path["inputs"][0]["path"] = "C:/lamp/hw/product.yaml"
    named_root_drive_path = _stamp()
    named_root_drive_path["inputs"][2]["path"] = "C:/Users/sjors/.config/benchhand/benchhand.toml"
    return {
        "a known tool": (_stamp(), True),
        "an unknown tool": (_stamp(known=False), True),
        "both a tool and unknown_tool": (both, False),
        "neither a tool nor unknown_tool": (neither, False),
        "a known tool without contracts": (known_without_contracts, False),
        "an unknown tool with contracts": (
            {**_stamp(known=False), "contracts": _stamp()["contracts"]},
            False,
        ),
        "a drive path": (drive_path, False),
        "a drive path under a named root": (named_root_drive_path, False),
        "a known tool with a null unknown_tool": ({**_stamp(), "unknown_tool": None}, False),
        "an unknown tool with a null tool": ({**_stamp(known=False), "tool": None}, False),
    }


def _schema_accepts(instances: list[dict[str, Any]]) -> list[bool]:
    return [violations(PROVENANCE_ID, instance) == [] for instance in instances]


def _pydantic_accepts(instances: list[dict[str, Any]]) -> list[bool]:
    accepted = []
    for instance in instances:
        try:
            ProvenanceStamp.model_validate(instance)
        except ContractRefusal:
            accepted.append(False)
        else:
            accepted.append(True)
    return accepted


def _ajv_accepts(instances: list[dict[str, Any]]) -> list[bool]:
    return _ajv_results(PROVENANCE_AJV_VALIDATOR, instances)


def _ajv_results(validator: Path, instances: list[dict[str, Any]]) -> list[bool]:
    if not AJV_READY:
        pytest.skip("needs node and `pnpm install` in ui/")
    script = (
        f"const {{ validate }} = await import({json.dumps(validator.as_uri())});\n"
        f"console.log(JSON.stringify({json.dumps(instances)}.map((instance) => validate(instance))));\n"
    )
    command = ["node", "--input-type=module", "-e", script]
    return json.loads(subprocess.run(command, capture_output=True, text=True, check=True).stdout)


STAMP_VALIDATORS: dict[str, Callable[[list[dict[str, Any]]], list[bool]]] = {
    "json schema": _schema_accepts,
    "pydantic ProvenanceStamp": _pydantic_accepts,
    "ajv": _ajv_accepts,
}


@pytest.mark.parametrize("validator", STAMP_VALIDATORS.keys())
def test_every_validator_holds_a_stamp_to_one_identity_and_a_project_relative_path(validator: str) -> None:
    cases = _identity_cases()
    accepted = STAMP_VALIDATORS[validator]([instance for instance, _ in cases.values()])
    assert dict(zip(cases, accepted, strict=True)) == {
        name: expected for name, (_, expected) in cases.items()
    }


def test_the_generated_branches_alone_accept_both_a_tool_and_a_tool_digest() -> None:
    # datamodel-codegen makes the oneOf an ordinary union, which is why benchhand_contracts.ProvenanceStamp runs
    # the schema.
    both, _ = _identity_cases()["both a tool and unknown_tool"]
    TypeAdapter(ProvenanceStampBranch).validate_python(both)
    with pytest.raises(ContractRefusal, match="oneOf|valid under each"):
        ProvenanceStamp.model_validate(both)


def test_the_stamp_union_names_each_generated_branch_of_the_published_one_of() -> None:
    """STUB(bhn-dtth): ProvenanceStamp names the generated branches itself, so a rename or a new branch in the
    generated module fails here, not at an import in production."""
    missing = [name for name in PROVENANCE_BRANCH_NAMES if getattr(provenance_schema, name, None) is None]
    assert missing == [], f"contracts_gen no longer generates {missing}: update PROVENANCE_BRANCH_NAMES"
    branches = get_args(ProvenanceStampBranch)
    assert len(branches) == len(_schema("tool/provenance")["oneOf"])
    assert [getattr(provenance_schema, name) for name in PROVENANCE_BRANCH_NAMES] == list(branches)
    imported = subprocess.run(
        [sys.executable, "-c", "import benchhand_contracts"], capture_output=True, text=True, check=False
    )
    assert imported.returncode == 0, imported.stderr


def test_the_stamp_root_keeps_the_published_title_and_examples() -> None:
    published = _schema("tool/provenance")
    root = ProvenanceStamp.model_json_schema()
    assert (root["title"], root["examples"]) == (published["title"], published["examples"])


def _audit_examples() -> list[dict[str, Any]]:
    return copy.deepcopy(_schema("tool/audit")["examples"])


def _entry(status: str = "ok", *, known: bool = True, job: bool = False) -> dict[str, Any]:
    """The first audit example with this status, a tool name or its digest, and a job id or none."""
    return next(
        example
        for example in _audit_examples()
        if example["status"] == status and ("tool" in example) == known and ("job_id" in example) == job
    )


def test_each_audit_example_is_valid() -> None:
    examples = _audit_examples()
    assert {example["status"] for example in examples} == {"ok", "refused", "error", "pending"}
    assert [violations(AUDIT_ID, example) for example in examples] == [[] for _ in examples]
    for example in examples:
        AuditEntry.model_validate(example)


def test_each_audit_settings_example_is_valid() -> None:
    examples = _schema("tool/audit")["$defs"]["AuditSettings"]["examples"]
    assert [violations(AUDIT_SETTINGS_ID, example) for example in examples] == [[] for _ in examples]


@pytest.mark.parametrize(
    ("field", "value"),
    [
        ("arguments", {"version": "LMP-0003"}),
        ("argument_values", ["LMP-0003"]),
        ("reason", "the stage gate is closed"),
        ("message", "the stage gate is closed"),
        ("host_path", "~/.config/benchhand/benchhand.toml"),
    ],
)
def test_an_entry_refuses_an_argument_value_or_free_text(field: str, value: Any) -> None:
    assert _pointers(AUDIT_ID, {**_entry("refused"), field: value}) == [""]


def test_a_reason_code_is_a_finding_code_never_free_text() -> None:
    entry = {**_entry("refused"), "reason_code": "The stage gate is closed"}
    assert _pointers(AUDIT_ID, entry) == ["/reason_code"]


def test_a_finding_code_in_the_list_is_a_finding_code_never_free_text() -> None:
    entry = {**_entry("refused"), "finding_codes": ["flow.stage.gate_closed", "gate closed"]}
    assert _pointers(AUDIT_ID, entry) == ["/finding_codes/1"]


@pytest.mark.parametrize("status", ["ok", "error", "pending"])
def test_a_reason_code_appears_only_on_a_refused_entry(status: str) -> None:
    entry = {
        **_entry("pending", job=True),
        "status": status,
        "finding_codes": ["flow.stage.gate_closed"],
        "reason_code": "flow.stage.gate_closed",
    }
    assert _pointers(AUDIT_ID, entry) == [""]


def test_a_refused_entry_with_findings_has_a_reason_code() -> None:
    entry = _entry("refused")
    del entry["reason_code"]
    assert _pointers(AUDIT_ID, entry) == [""]


def test_a_reason_code_needs_a_finding() -> None:
    entry = {**_entry("refused"), "finding_codes": []}
    assert _pointers(AUDIT_ID, entry) == ["/finding_codes"]


def test_a_reason_code_other_than_the_first_finding_code_is_refused() -> None:
    # The schema can't compare two fields, so only AuditEntry holds the producer rule, and its message names no
    # value.
    entry = {**_entry("refused"), "reason_code": "record.version_unsupported"}
    assert violations(AUDIT_ID, entry) == []
    with pytest.raises(ContractRefusal) as refused:
        AuditEntry.model_validate(entry)
    assert refused.value.errors() == [
        {
            "pointer": "/reason_code",
            "schema_path": "",
            "rule": "first of finding_codes",
            "missing": None,
            "quote": None,
        }
    ]


def test_a_refused_entry_may_have_no_reason_code() -> None:
    # An envelope may be refused without findings, so there is no first finding code to copy.
    entry = {**_entry("refused"), "finding_codes": []}
    del entry["reason_code"]
    assert violations(AUDIT_ID, entry) == []


def test_a_pending_entry_without_its_job_is_refused() -> None:
    entry = _entry("pending", job=True)
    del entry["job_id"]
    assert _pointers(AUDIT_ID, entry) == [""]


@pytest.mark.parametrize("status", ["pending", "ok", "error", "refused"])
def test_a_job_id_is_valid_on_a_pending_start_and_on_a_finalised_jobs_final_status(status: str) -> None:
    entry = {**_entry("ok", job=True), "status": status}
    if status == "refused":
        entry["reason_code"] = entry["finding_codes"][0]
    assert violations(AUDIT_ID, entry) == []


@pytest.mark.parametrize("status", ["ok", "refused", "pending"])
def test_an_unknown_tool_has_status_error(status: str) -> None:
    entry = {**_entry("error", known=False), "status": status, "job_id": "3f9c1a7b02de"}
    if status == "refused":
        entry["reason_code"] = entry["finding_codes"][0]
    assert _pointers(AUDIT_ID, entry) == ["/status"]


def test_an_unknown_tools_stamp_names_it_only_by_its_digest() -> None:
    # FR-043: the name the caller sent is hashed in the stamp too, and the stamp holds no arguments digest.
    known_stamp = {**_entry("error", known=False), "provenance": _entry()["provenance"]}
    stamp_with_digest = _entry("error", known=False)
    stamp_with_digest["provenance"]["arguments_sha256"] = "0" * 64
    # The known tool's stamp has both the raw name and an arguments digest, so both nested rules refuse it.
    assert _pointers(AUDIT_ID, known_stamp) == ["/provenance", "/provenance"]
    assert _pointers(AUDIT_ID, stamp_with_digest) == ["/provenance"]


@pytest.mark.parametrize("field", ["access", "stage_gate_class", "arguments_sha256"])
def test_an_unknown_tool_has_no_access_class_or_arguments_digest(field: str) -> None:
    entry = {**_entry("error", known=False), field: _entry()[field]}
    if field != "arguments_sha256":
        # access and stage_gate_class come together, so the rule under test is the only refusal.
        entry.update(access="read", stage_gate_class="none")
    assert _pointers(AUDIT_ID, entry) == [""]


@pytest.mark.parametrize("field", ["access", "stage_gate_class"])
def test_access_and_stage_gate_class_come_together(field: str) -> None:
    entry = _entry()
    del entry[field]
    assert _pointers(AUDIT_ID, entry) == [""]


def test_a_dispatch_refusal_of_a_known_tool_has_no_access_or_class() -> None:
    # An admin descriptor on surface mcp is refused at dispatch, before the descriptor's fields are copied.
    entry = {**_entry("refused"), "status": "error", "finding_codes": ["chain.dispatch.admin_refused"]}
    for field in ("access", "stage_gate_class", "arguments_sha256", "reason_code"):
        del entry[field]
    assert violations(AUDIT_ID, entry) == []


@pytest.mark.parametrize(("field", "value"), [("duration_ms", -1), ("call_id", ""), ("time", "2026-03-02")])
def test_an_entry_field_outside_its_rule_is_refused(field: str, value: Any) -> None:
    assert _pointers(AUDIT_ID, {**_entry(), field: value}) == [f"/{field}"]


def test_the_entry_refers_to_the_shared_scalars() -> None:
    properties = _schema("tool/audit")["properties"]
    refs = {name: spec.get("$ref", spec.get("items", {}).get("$ref")) for name, spec in properties.items()}
    assert refs == {
        "time": "../jobs/job.schema.json#/$defs/Timestamp",
        "call_id": None,
        "tool": "descriptor.schema.json#/$defs/ToolName",
        "unknown_tool": None,
        "access": "descriptor.schema.json#/$defs/Access",
        "stage_gate_class": "descriptor.schema.json#/$defs/StageGateClass",
        "arguments_sha256": "../provider/protocol.schema.json#/$defs/Sha256",
        "status": "../envelope/envelope.schema.json#/$defs/EnvelopeStatus",
        "reason_code": "../common/finding.schema.json#/$defs/FindingCode",
        "finding_codes": "../common/finding.schema.json#/$defs/FindingCode",
        "duration_ms": None,
        "job_id": "../jobs/job.schema.json#/$defs/JobId",
        "provenance": "provenance.schema.json",
    }


def test_a_finding_code_and_an_audit_reason_code_share_one_scalar() -> None:
    assert _schema("common/finding")["properties"]["code"] == {"$ref": "#/$defs/FindingCode"}


def test_audit_settings_take_their_defaults_when_unset() -> None:
    assert AuditSettings().model_dump() == {"retention_days": 30, "rotate_bytes": 8 * 1024 * 1024}


@pytest.mark.parametrize("field", ["retention_days", "rotate_bytes"])
def test_an_audit_setting_below_one_is_refused(field: str) -> None:
    assert _pointers(AUDIT_SETTINGS_ID, {field: 0}) == [f"/{field}"]
    with pytest.raises(ValidationError, match=field):
        AuditSettings.model_validate({field: 0})


def test_an_audit_settings_table_is_closed() -> None:
    assert _pointers(AUDIT_SETTINGS_ID, {"retention": 30}) == [""]


@pytest.mark.parametrize("field", ["budget_bytes", "lock_wait_ms"])
def test_a_retired_audit_setting_is_no_longer_in_the_table(field: str) -> None:
    assert _pointers(AUDIT_SETTINGS_ID, {field: 1}) == [""]


def _audit_cases() -> dict[str, tuple[dict[str, Any], bool]]:
    """Each entry a rule the generated model drops decides, and whether the contract accepts it."""
    neither = _entry()
    for field in ("tool", "access", "stage_gate_class", "arguments_sha256", "provenance"):
        del neither[field]
    pending_without_job = _entry("pending", job=True)
    del pending_without_job["job_id"]
    bad_stamp = {**_entry()["provenance"], "unknown_tool": True}
    refused_without_reason = _entry("refused")
    del refused_without_reason["reason_code"]
    unknown_stamp_with_digest = _entry("error", known=False)
    unknown_stamp_with_digest["provenance"]["arguments_sha256"] = "0" * 64
    raw_name_stamp = _entry()["provenance"]
    del raw_name_stamp["arguments_sha256"]
    return {
        "a known tool": (_entry(), True),
        "an unknown tool": (_entry("error", known=False), True),
        "a pending start": (_entry("pending", job=True), True),
        "a finalised job": (_entry("ok", job=True), True),
        "both a tool and unknown_tool": ({**_entry(), "unknown_tool": True}, False),
        "neither a tool nor unknown_tool": (neither, False),
        "a reason code on an ok entry": (
            {
                **_entry(),
                "finding_codes": ["flow.stage.gate_closed"],
                "reason_code": "flow.stage.gate_closed",
            },
            False,
        ),
        "a refused entry with findings and no reason code": (refused_without_reason, False),
        "a reason code without a finding": ({**_entry("refused"), "finding_codes": []}, False),
        "an unknown tool with status ok": ({**_entry("error", known=False), "status": "ok"}, False),
        "an unknown tool with a stamp that names the tool": (
            {**_entry("error", known=False), "provenance": raw_name_stamp},
            False,
        ),
        "an unknown tool's stamp with an arguments digest": (unknown_stamp_with_digest, False),
        "a pending start without its job": (pending_without_job, False),
        "an unknown tool with an arguments digest": (
            {**_entry("error", known=False), "arguments_sha256": "0" * 64},
            False,
        ),
        "access without a class": ({**_entry("error", known=False), "access": "read"}, False),
        "a free-text reason": ({**_entry("refused"), "reason": "the stage gate is closed"}, False),
        "a known tool with a null unknown_tool": ({**_entry(), "unknown_tool": None}, False),
        # Pydantic alone would coerce "1" to 1; the wrapper checks the wire form first.
        "a duration given as a string": ({**_entry(), "duration_ms": "1"}, False),
        "a stamp with both a tool and unknown_tool": ({**_entry(), "provenance": bad_stamp}, False),
    }


def _audit_pydantic_accepts(instances: list[dict[str, Any]]) -> list[bool]:
    accepted = []
    for instance in instances:
        try:
            AuditEntry.model_validate(instance)
        except ContractRefusal:
            accepted.append(False)
        else:
            accepted.append(True)
    return accepted


AUDIT_VALIDATORS: dict[str, Callable[[list[dict[str, Any]]], list[bool]]] = {
    "json schema": lambda instances: [violations(AUDIT_ID, instance) == [] for instance in instances],
    "pydantic AuditEntry": _audit_pydantic_accepts,
    "ajv": lambda instances: _ajv_results(AUDIT_AJV_VALIDATOR, instances),
}


@pytest.mark.parametrize("validator", AUDIT_VALIDATORS.keys())
def test_every_validator_holds_an_entry_to_the_audit_rules(validator: str) -> None:
    cases = _audit_cases()
    accepted = AUDIT_VALIDATORS[validator]([instance for instance, _ in cases.values()])
    assert dict(zip(cases, accepted, strict=True)) == {
        name: expected for name, (_, expected) in cases.items()
    }


def test_the_generated_audit_model_alone_accepts_both_a_tool_and_unknown_tool() -> None:
    # datamodel-codegen makes the oneOf an ordinary union, which is why benchhand_contracts.AuditEntry runs the
    # schema.
    both, _ = _audit_cases()["both a tool and unknown_tool"]
    BenchhandAuditEntryProvisional.model_validate(both)
    with pytest.raises(ContractRefusal, match="oneOf"):
        AuditEntry.model_validate(both)


SEEDED_MARKER = "seeded-marker-5e2c91"


def _seeded_refusals() -> dict[str, Callable[[], object]]:
    """Each way to build an entry, given an entry that carries the marker in an arguments object. The schema
    validator's own message for a broken oneOf or not quotes the whole object, marker included."""
    seeded = {"token": SEEDED_MARKER}
    at_root = {**_entry("refused"), "arguments": seeded}
    quoted = {**_entry(), "unknown_tool": True, "arguments": seeded}
    reason_on_ok = {
        **_entry(),
        "finding_codes": ["flow.stage.gate_closed"],
        "reason_code": "flow.stage.gate_closed",
    }
    reason_on_ok["arguments"] = seeded
    in_stamp = _entry()
    in_stamp["provenance"].update(arguments=seeded, unknown_tool=True)
    with_a_type_error = {**quoted, "duration_ms": "1"}
    return {
        "an unknown field": lambda: AuditEntry.model_validate(at_root),
        "both identities": lambda: AuditEntry.model_validate(quoted),
        "a reason code on an ok entry": lambda: AuditEntry.model_validate(reason_on_ok),
        "both identities in the stamp": lambda: AuditEntry.model_validate(in_stamp),
        "a type error": lambda: AuditEntry.model_validate(with_a_type_error),
        # The root is typed as the generated branches; the wrapper takes the wire form, a dict, at runtime.
        "the constructor": lambda: AuditEntry(cast(Any, quoted)),
        "model_validate_json": lambda: AuditEntry.model_validate_json(json.dumps(quoted)),
    }


@pytest.mark.parametrize("build", _seeded_refusals().keys())
def test_no_refusal_carries_a_value_from_the_arguments(build: str) -> None:
    with pytest.raises(ContractRefusal) as refused:
        _seeded_refusals()[build]()
    refusal = refused.value
    shown = [str(refusal), repr(refusal), json.dumps(refusal.errors()), refusal.json()]
    assert [SEEDED_MARKER in text for text in shown] == [False] * len(shown)
    assert refusal.__cause__ is None and refusal.__suppress_context__


def test_the_schema_validators_own_messages_would_carry_the_marker() -> None:
    # The control for the test above: unredacted, a broken oneOf quotes the entry, arguments and all.
    quoted = {**_entry(), "unknown_tool": True, "arguments": {"token": SEEDED_MARKER}}
    assert any(SEEDED_MARKER in str(violation) for violation in violations(AUDIT_ID, quoted))
