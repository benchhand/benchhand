# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The descriptor contracts of spec 013's four tools: selection/assess, flow/impact, recheck/stamp and
recheck/verify (spec 013, FR-039, FR-042 and FR-064; research R12; data-model.md, "Recheck verdict" and "Tool
arguments"). The FR-064 refused and error envelopes are built here and checked against each tool's bundled output
schema, because no contract on main carries per-tool envelope examples (contracts_gen/tools.py drops the
envelope's own)."""

from __future__ import annotations

import copy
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
from capability_catalogue.cli import CATALOGUE_FILE
from referencing import Registry

CONTRACTS = "https://benchhand.dev/contracts/"
PACKAGE = files("benchhand_contracts")
TOOLS = PACKAGE / "tools"
REPO_ROOT = Path(__file__).resolve().parents[1]
FLAGS_FILE = REPO_ROOT / "packages" / "benchhand" / "src" / "benchhand" / "flags.yaml"
VERDICT_ID = f"{CONTRACTS}recheck/verify.schema.json"
# Each tool's input and payload, as the catalogue names them: a contract path under contracts/, with a $defs
# fragment for an input that isn't its contract's root.
CONTRACT_OF = {
    "selection.assess": ("selection/assess.schema.json", "record/selection-assessment.schema.json"),
    "flow.impact": ("flow/impact.schema.json", "record/change-impact.schema.json"),
    "recheck.stamp": ("recheck/stamp.schema.json", "record/recheck-stamp.schema.json"),
    "recheck.verify": (
        "recheck/verify.schema.json#/$defs/RecheckVerifyArguments",
        "recheck/verify.schema.json",
    ),
}
NAMES = list(CONTRACT_OF)
# recheck/stamp 0.3.0 and recheck/verify 0.3.0 drop their descriptors with the tools (design-v8.7 §14, M5.7b); the
# shapes stay until M5.7h.
DROPPED = ["recheck.stamp", "recheck.verify"]
REGISTERED = [name for name in NAMES if name not in DROPPED]
READ_HINTS = {"read_only": True, "destructive": False, "idempotent": True, "open_world": False}
NO_PROVIDER = {"warm": True, "warm_reason": "no provider ran"}


def _entries() -> dict[str, dict[str, Any]]:
    registry = json.loads((TOOLS / "registry.json").read_text())
    return {entry["descriptor"]["name"]: entry for entry in registry["tools"]}


def _published(contract: str) -> dict[str, Any]:
    """The published schema at ``contract``, or the $defs entry its fragment names."""
    path, _, fragment = contract.partition("#/$defs/")
    schema = json.loads((PACKAGE / "schemas" / path).read_text())
    return schema["$defs"][fragment] if fragment else schema


def _examples(contract: str) -> list[Any]:
    return copy.deepcopy(_published(contract)["examples"])


def _bundle(name: str, side: str) -> ContractValidator:
    """A validator for the tool's bundled ``input`` or ``output`` schema alone, as a host reads it."""
    bundle = json.loads((TOOLS / f"{name}.{side}.schema.json").read_text())
    return ContractValidator(bundle, registry=Registry())


def _finding(code: str, message: str, **about: str) -> dict[str, Any]:
    """A finding about ``about``: its path or its subject, one of which spec 008's finding needs."""
    return {"code": code, "severity": "error", "message": message, **about}


def _ok(payload: dict[str, Any], **extra: Any) -> dict[str, Any]:
    return {"status": "ok", **NO_PROVIDER, "payload": payload, "findings": [], "next_actions": [], **extra}


def _error(finding: dict[str, Any]) -> dict[str, Any]:
    return {"status": "error", **NO_PROVIDER, "findings": [finding], "next_actions": []}


def _refused(reason: str, finding: dict[str, Any], tool: str) -> dict[str, Any]:
    next_action = {"tool": tool, "reason": reason, "needs_user": False}
    return {
        "status": "refused",
        **NO_PROVIDER,
        "reason": reason,
        "findings": [finding],
        "next_actions": [next_action],
    }


# FR-064: the refused or error result of each tool, which carries no payload.
FAILED_RESULTS = {
    "selection.assess": _error(
        _finding(
            "record.version_unsupported",
            "record_version 2 is not supported; this release reads record_version 3",
            path="design/product.yaml",
        )
    ),
    "flow.impact": _refused(
        "since_version v7 names no sealed version",
        _finding("impact.version_unknown", "no sealed version v7 in this project", subject="v7"),
        "flow.guide",
    ),
}


# The version of each registered payload contract that isn't at 0.2.0: the 2026-12-21 $id move bumped it
# (docs/contract/versioning.md, Version bumps).
VERSION_OF = {"record/change-impact.schema.json": "0.3.0"}
# selection/assess and flow/impact 0.2.1 say the tools are unavailable until their bodies are built (bhn-1frvd).
INPUT_VERSION_OF = {"selection.assess": "0.2.1", "flow.impact": "0.2.1"}


def test_the_registry_holds_each_tool_with_its_input_and_payload_at_their_versions() -> None:
    entries = _entries()

    assert [name for name in DROPPED if name in entries] == []
    assert [name for name in DROPPED if (TOOLS / f"{name}.input.schema.json").is_file()] == []
    for name in REGISTERED:
        input_contract, payload_contract = CONTRACT_OF[name]
        entry = entries[name]
        assert entry["input"] == {
            "id": CONTRACTS + input_contract,
            "version": INPUT_VERSION_OF.get(name, "0.2.0"),
        }, name
        version = VERSION_OF.get(payload_contract, "0.2.0")
        assert entry["payload"] == {"id": CONTRACTS + payload_contract, "version": version}, name
        assert (entry["input_schema"], entry["output_schema"]) == (
            f"{name}.input.schema.json",
            f"{name}.output.schema.json",
        )


@pytest.mark.parametrize("name", REGISTERED)
def test_each_tool_is_sync_with_no_stage_gate_in_phase_3(name: str) -> None:
    # FR-039 and research R12: the read tools are sync, gate none, phase 3, no flag.
    descriptor = _entries()[name]["descriptor"]

    assert descriptor["access"] == "read"
    assert (descriptor["stage_gate_class"], descriptor["execution_mode"], descriptor["phase"]) == (
        "none",
        "sync",
        3,
    )
    assert "flag" not in descriptor
    assert "idempotency_key" not in descriptor
    assert descriptor["annotations"] == READ_HINTS


@pytest.mark.parametrize("name", REGISTERED)
def test_each_descriptor_passes_spec_011s_descriptor_check(name: str) -> None:
    entry = _entries()[name]
    input_schema = json.loads((TOOLS / entry["input_schema"]).read_text())
    declared = DeclaredTool(
        ToolDescriptor.model_validate(entry["descriptor"]),
        entry["input_schema"],
        list(input_schema.get("properties", {})),
        entry["payload"]["id"],
    )

    assert check_descriptors([declared], defined_flags(FLAGS_FILE)) == []


@pytest.mark.parametrize("name", NAMES)
def test_each_input_and_payload_example_validates_against_its_contract(name: str) -> None:
    input_contract, payload_contract = CONTRACT_OF[name]
    inputs, payloads = _examples(input_contract), _examples(payload_contract)

    assert inputs
    assert payloads
    for example in inputs:
        assert violations(CONTRACTS + input_contract, example) == [], example
        assert name in DROPPED or _bundle(name, "input").is_valid(example), example
    for example in payloads:
        assert violations(CONTRACTS + payload_contract, example) == [], example


@pytest.mark.parametrize("name", REGISTERED)
def test_an_ok_result_carrying_each_payload_example_fits_the_tools_output_schema(name: str) -> None:
    output = _bundle(name, "output")

    for payload in _examples(CONTRACT_OF[name][1]):
        assert output.is_valid(_ok(payload)), payload


@pytest.mark.parametrize("name", REGISTERED)
def test_the_output_schema_refuses_an_ok_result_with_another_tools_payload(name: str) -> None:
    # The bundle narrows payload to the tool's own contract, so a sibling's payload doesn't pass.
    other = NAMES[(NAMES.index(name) + 1) % len(NAMES)]
    foreign = _examples(CONTRACT_OF[other][1])[0]

    assert not _bundle(name, "output").is_valid(_ok(foreign))


@pytest.mark.parametrize("name", REGISTERED)
def test_each_tools_fr_064_refused_or_error_result_fits_its_output_schema(name: str) -> None:
    result = FAILED_RESULTS[name]

    assert _bundle(name, "output").is_valid(result)
    assert "payload" not in result


@pytest.mark.parametrize("name", NAMES)
def test_each_generated_malformed_input_is_refused_by_the_tools_input_schema(name: str) -> None:
    # FR-064: a malformed input is status error. The contract's invalid fixtures are such inputs.
    input_contract = CONTRACT_OF[name][0]
    path = input_contract.partition(".schema.json")[0]
    cases = json.loads((PACKAGE / "examples" / f"{path}.examples.json").read_text())["cases"]
    (case,) = [case for case in cases if case["schema_id"] == CONTRACTS + input_contract]

    assert case["invalid"]
    for fixture in case["invalid"]:
        assert violations(CONTRACTS + input_contract, fixture["instance"]) != [], fixture
        assert name in DROPPED or not _bundle(name, "input").is_valid(fixture["instance"]), fixture


def test_flow_impact_requires_a_since_version_that_is_a_version_label() -> None:
    schema_id = f"{CONTRACTS}flow/impact.schema.json"

    assert violations(schema_id, {"since_version": "v3"}) == []
    assert [found.pointer for found in violations(schema_id, {})] == [""]
    assert [found.pointer for found in violations(schema_id, {"since_version": "3"})] == ["/since_version"]


def test_recheck_verify_takes_committed_and_defaults_to_staged() -> None:
    schema_id = f"{VERDICT_ID}#/$defs/RecheckVerifyArguments"

    assert violations(schema_id, {}) == []
    assert violations(schema_id, {"committed": True}) == []
    assert (
        _published("recheck/verify.schema.json#/$defs/RecheckVerifyArguments")["properties"]["committed"][
            "default"
        ]
        is False
    )


def _verdict(**change: Any) -> dict[str, Any]:
    verdict = {
        "mode": "staged",
        "required": True,
        "status": "pass",
        "changed_inputs": [],
        "changed_inputs_omitted": 0,
        "findings": [],
    }
    return {**verdict, **change}


@pytest.mark.parametrize(
    ("change", "valid"),
    [
        ({}, True),
        ({"required": False, "status": "not_required"}, True),
        ({"required": False, "status": "pass"}, False),
        ({"required": True, "status": "not_required"}, False),
        ({"status": "fail"}, False),
        (
            {
                "required": False,
                "status": "fail",
                "findings": [
                    _finding(
                        "recheck.threshold_raised",
                        "recheck_from was raised past the baseline's",
                        path="design/product.yaml",
                    )
                ],
            },
            True,
        ),
        (
            {
                "status": "fail",
                "findings": [
                    _finding("recheck.stamp_missing", "no recheck stamp", path=".benchhand/recheck.json")
                ],
            },
            True,
        ),
        ({"status": "incomplete"}, False),
        ({"mode": "working_tree"}, False),
        ({"changed_inputs": ["../outside.yaml"]}, False),
        ({"changed_inputs_omitted": -1}, False),
        ({"record_sha256": "a" * 64}, False),
    ],
)
def test_the_recheck_verdict_ties_not_required_and_pass_to_required_and_a_fail_to_its_finding(
    change: dict[str, Any], valid: bool
) -> None:
    # data-model.md, "Recheck verdict"; FR-064 and FR-079: no incomplete status, and a fail carries its finding.
    assert (violations(VERDICT_ID, _verdict(**change)) == []) is valid


def test_the_catalogue_names_each_tools_input_and_payload_from_its_contract() -> None:
    catalogue = load_catalogue(REPO_ROOT / CATALOGUE_FILE)
    tools = {tool["name"]: tool for tool in catalogue.tools}

    for name, (input_contract, payload_contract) in CONTRACT_OF.items():
        tool = tools[name]
        assert (tool["input"], tool["output"]) == (input_contract, payload_contract), name
        status = "dropped" if name in DROPPED else "planned"
        assert (tool["status"], tool["source"]["kind"]) == (status, "contract"), name
    assert tools["recheck.diff"]["status"] == "dropped"
