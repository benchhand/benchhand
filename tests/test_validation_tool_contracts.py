# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""validation/tools 0.3.0: the inputs, the payload and the descriptor of spec 007's Phase 3 tools (spec 007, FR-028;
plan.md, Tools; data-model.md, "Phase 3 tool contracts"; research R15; task review T6). Only record.validate is
registered: 0.3.0 drops the evidence.assess and evidence.digest descriptors with their tools (design-v8.7 §14,
M5.7b), and their shapes stay until M5.7h. Each test reads the generated registry, the published schemas and the
committed catalogue, as the chain and the catalogue check read them."""

from __future__ import annotations

import json
from importlib.resources import files
from pathlib import Path
from typing import Any

import pytest
from benchhand_contracts import violations
from benchhand_contracts.validation import ContractValidator
from benchhand_core.middleware.descriptors import (
    DeclaredTool,
    ToolDescriptor,
    check_descriptors,
    defined_flags,
)
from capability_catalogue.catalogue import load_catalogue
from capability_catalogue.checks import check_registry
from capability_catalogue.cli import CATALOGUE_FILE
from referencing import Registry

CONTRACTS = "https://benchhand.dev/contracts/"
PACKAGE = files("benchhand_contracts")
TOOLS = PACKAGE / "tools"
REPO_ROOT = Path(__file__).resolve().parents[1]
FLAGS_FILE = REPO_ROOT / "packages" / "benchhand" / "src" / "benchhand" / "flags.yaml"
SCHEMA_ID = f"{CONTRACTS}validation/tools.schema.json"
NAMES = ["record.validate"]
DROPPED = ["evidence.assess", "evidence.digest"]
READ_HINTS = {"read_only": True, "destructive": False, "idempotent": True, "open_world": False}

# plan.md, Tools: each title and description, word for word.
TEXT = {
    "record.validate": (
        "Validate the record",
        "Checks the project's record against its contracts and the cross-document rules, and returns the"
        " findings. Needs a project with a record. Changes nothing.",
    ),
}

# data-model.md, "Phase 3 tool contracts": each tool's input and payload, as the registry names them. A payload
# another spec owns is registered at that contract's published version, which its owner bumps.
CONTRACT_OF = {
    "record.validate": (
        "validation/tools.schema.json#/$defs/RecordValidateInput",
        "tool/descriptor.schema.json#/$defs/NoPayload",
    ),
    "evidence.assess": (
        "validation/tools.schema.json#/$defs/EvidenceAssessInput",
        "record/evidence-assessment.schema.json",
    ),
    "evidence.digest": (
        "validation/tools.schema.json#/$defs/EvidenceDigestInput",
        "validation/tools.schema.json",
    ),
}

DIGEST = {
    "evidence_sha256": "c" * 64,
    "inventory": {"design/verification.csv": "d" * 64},
}


def _entries() -> dict[str, dict[str, Any]]:
    registry = json.loads((TOOLS / "registry.json").read_text())
    return {entry["descriptor"]["name"]: entry for entry in registry["tools"]}


def _published_version(contract: str) -> str:
    """The x-version of the published contract file that ``contract`` names."""
    path = contract.partition("#")[0]
    return json.loads((PACKAGE / "schemas" / path).read_text())["x-version"]


def _bundle(name: str, side: str) -> ContractValidator:
    """A validator for the tool's bundled ``input`` or ``output`` schema alone, as a host reads it."""
    bundle = json.loads((TOOLS / f"{name}.{side}.schema.json").read_text())
    return ContractValidator(bundle, registry=Registry())


def test_the_contract_is_published_at_0_3_0_provisional() -> None:
    schema = json.loads((PACKAGE / "schemas" / "validation" / "tools.schema.json").read_text())

    assert (schema["$id"], schema["x-version"], schema["x-status"]) == (SCHEMA_ID, "0.3.0", "provisional")
    assert sorted(schema["$defs"]) == ["EvidenceAssessInput", "EvidenceDigestInput", "RecordValidateInput"]


@pytest.mark.parametrize("name", NAMES)
def test_each_descriptor_validates_against_tool_descriptor_and_spec_011s_check(name: str) -> None:
    entry = _entries()[name]
    input_schema = json.loads((TOOLS / entry["input_schema"]).read_text())
    declared = DeclaredTool(
        ToolDescriptor.model_validate(entry["descriptor"]),
        entry["input_schema"],
        list(input_schema.get("properties", {})),
        entry["payload"]["id"],
    )

    assert violations(f"{CONTRACTS}tool/descriptor.schema.json", entry["descriptor"]) == []
    assert check_descriptors([declared], defined_flags(FLAGS_FILE)) == []


@pytest.mark.parametrize(
    ("name", "mode"),
    [("record.validate", "sync")],
)
def test_each_tool_is_read_with_class_none_and_its_execution_mode(name: str, mode: str) -> None:
    descriptor = _entries()[name]["descriptor"]

    assert (descriptor["access"], descriptor["stage_gate_class"], descriptor["execution_mode"]) == (
        "read",
        "none",
        mode,
    )


@pytest.mark.parametrize("name", NAMES)
def test_each_tool_has_the_plans_title_and_description(name: str) -> None:
    descriptor = _entries()[name]["descriptor"]

    assert (descriptor["title"], descriptor["description"]) == TEXT[name]


@pytest.mark.parametrize("name", NAMES)
def test_each_tool_is_a_closed_world_read_in_phase_3_with_no_flag_and_no_key(name: str) -> None:
    descriptor = _entries()[name]["descriptor"]

    assert descriptor["annotations"] == READ_HINTS
    assert descriptor["phase"] == 3
    assert "flag" not in descriptor
    assert "idempotency_key" not in descriptor


@pytest.mark.parametrize("name", NAMES)
def test_each_tool_registers_its_validation_tools_input_and_its_payload(name: str) -> None:
    entry = _entries()[name]
    input_contract, payload_contract = CONTRACT_OF[name]

    assert entry["input"] == {"id": CONTRACTS + input_contract, "version": "0.3.0"}
    assert entry["payload"] == {
        "id": CONTRACTS + payload_contract,
        "version": _published_version(payload_contract),
    }
    assert (entry["input_schema"], entry["output_schema"]) == (
        f"{name}.input.schema.json",
        f"{name}.output.schema.json",
    )


def test_the_registry_holds_no_evidence_tool_and_no_bundle_of_one() -> None:
    entries = _entries()

    assert [name for name in DROPPED if name in entries] == []
    assert [name for name in DROPPED if (TOOLS / f"{name}.input.schema.json").is_file()] == []


@pytest.mark.parametrize("definition", ["EvidenceAssessInput", "EvidenceDigestInput"])
@pytest.mark.parametrize(
    ("arguments", "valid"),
    [({}, True), ({"version": "v3"}, True), ({"version": "3"}, False), ({"version": "v3", "x": 1}, False)],
)
def test_an_evidence_input_takes_an_optional_version_label_and_nothing_else(
    definition: str, arguments: dict[str, Any], valid: bool
) -> None:
    assert (violations(f"{SCHEMA_ID}#/$defs/{definition}", arguments) == []) is valid


def test_record_validate_takes_only_an_empty_object() -> None:
    assert _bundle("record.validate", "input").is_valid({})
    assert not _bundle("record.validate", "input").is_valid({"version": "v3"})


@pytest.mark.parametrize(
    ("change", "valid"),
    [
        ({}, True),
        ({"inventory": {}}, True),
        ({"evidence_sha256": "C" * 64}, False),
        ({"inventory": {"design/verification.csv": "d" * 63}}, False),
        ({"status": "formed"}, False),
    ],
)
def test_the_evidence_digest_holds_a_sha256_and_a_path_to_sha256_inventory(
    change: dict[str, Any], valid: bool
) -> None:
    payload = {**DIGEST, **change}

    assert (violations(SCHEMA_ID, payload) == []) is valid


@pytest.mark.parametrize("key", ["evidence_sha256", "inventory"])
def test_the_evidence_digest_requires_both_fields(key: str) -> None:
    payload = {k: v for k, v in DIGEST.items() if k != key}

    assert [found.pointer for found in violations(SCHEMA_ID, payload)] == [""]


def test_spec_011s_catalogue_check_passes_and_the_evidence_tools_are_dropped() -> None:
    catalogue = load_catalogue(REPO_ROOT / CATALOGUE_FILE)
    entries = _entries()
    tools = {tool["name"]: tool for tool in catalogue.tools}

    assert set(NAMES) <= set(entries)
    registry = json.loads((TOOLS / "registry.json").read_text())
    assert check_registry(catalogue, registry) == []
    for name in NAMES:
        input_contract, payload_contract = CONTRACT_OF[name]
        tool = tools[name]
        assert (tool["input"], tool["output"]) == (input_contract, payload_contract), name
        assert (tool["status"], tool["source"]["kind"]) == ("planned", "contract"), name
    for name in DROPPED:
        input_contract, payload_contract = CONTRACT_OF[name]
        tool = tools[name]
        assert (tool["input"], tool["output"], tool["status"]) == (
            input_contract,
            payload_contract,
            "dropped",
        ), name


def test_versioning_lists_validation_tools_at_0_3_0_provisional() -> None:
    text = (REPO_ROOT / "docs" / "contract" / "generated" / "versions" / "validation" / "tools.md").read_text(
        encoding="utf-8"
    )

    assert "\n`validation/tools.schema.json` (version `0.2.0`) is provisional." in text
    assert "\n`validation/tools.schema.json` 0.3.0 removes the `evidenceAssessTool`" in text
