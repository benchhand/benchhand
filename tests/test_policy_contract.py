# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""record/policy.schema.json's rigor and commitment gates."""

from __future__ import annotations

import pytest
from ajv_support import VALIDATORS, ajv_verdicts, needs_ajv
from benchhand_contracts import schema_at, violations

CONTRACTS = "https://benchhand.dev/contracts/"
POLICY_ID = f"{CONTRACTS}record/policy.schema.json"


@pytest.mark.parametrize("rigor", ["standard", "regulated"])
def test_a_policy_names_its_rigor(rigor: str) -> None:
    assert violations(POLICY_ID, {"policy_version": 1, "rigor": rigor}) == []


def test_a_rigor_outside_standard_and_regulated_is_refused() -> None:
    found = violations(POLICY_ID, {"policy_version": 1, "rigor": "pro"})
    assert [violation.pointer for violation in found] == ["/rigor"]


# The four commitments of spec 001 FR-068 always need the user's explicit approval (FR-027, as amended).
COMMITMENT_GATES = ["brief", "layout_freeze", "design_freeze", "release"]


@pytest.mark.parametrize("gate", COMMITMENT_GATES)
def test_a_commitment_gate_set_to_auto_is_refused(gate: str) -> None:
    policy = {"policy_version": 1, "gates": {gate: {"mode": "auto", "decision": "DR-001"}}}
    found = violations(POLICY_ID, policy)
    assert [violation.pointer for violation in found] == [f"/gates/{gate}/mode"]


@pytest.mark.parametrize("gate", COMMITMENT_GATES)
@pytest.mark.parametrize("gate_mode", [{"mode": "ask"}, {"mode": "chat", "decision": "DR-014"}])
def test_a_commitment_gate_may_ask_or_chat(gate: str, gate_mode: dict[str, str]) -> None:
    assert violations(POLICY_ID, {"policy_version": 1, "gates": {gate: gate_mode}}) == []


@pytest.mark.parametrize("gate", ["intent", "variant", "parts"])
def test_another_gate_may_be_auto_with_its_decision(gate: str) -> None:
    policy = {"policy_version": 1, "gates": {gate: {"mode": "auto", "decision": "DR-001"}}}
    assert violations(POLICY_ID, policy) == []


def test_a_default_of_auto_with_its_decision_is_accepted() -> None:
    # The policy service reads it as ask on the commitment gates (FR-027); the schema keeps it valid.
    assert violations(POLICY_ID, {"policy_version": 1, "default": "auto", "decision": "DR-001"}) == []


def test_a_default_of_auto_without_its_decision_is_refused() -> None:
    found = violations(POLICY_ID, {"policy_version": 1, "default": "auto"})
    assert [violation.missing for violation in found] == ["decision"]


def test_the_policy_has_no_test_only_mode_field() -> None:
    # FR-028: a test sets a gate mode through an override the engine's caller passes in, never the policy file.
    policy = schema_at(POLICY_ID)
    gate = schema_at(f"{POLICY_ID}#/$defs/gate")
    assert sorted(policy["properties"]) == ["decision", "default", "gates", "policy_version", "rigor"]
    assert sorted(gate["properties"]) == ["decision", "mode"]
    assert policy["additionalProperties"] is False
    assert gate["additionalProperties"] is False


# The generated Ajv validator is standalone, so node alone runs it.
POLICY_VALIDATOR = VALIDATORS / "record" / "policy.validate.js"


@needs_ajv
def test_the_ajv_validator_refuses_auto_on_each_commitment_gate_and_accepts_a_cited_default() -> None:
    # The generated fixtures hold no such case: contracts can't declare authored invalid examples.
    refused = [
        {"policy_version": 1, "gates": {gate: {"mode": "auto", "decision": "DR-001"}}}
        for gate in COMMITMENT_GATES
    ]
    accepted = [{"policy_version": 1, "default": "auto", "decision": "DR-001"}]
    assert ajv_verdicts(POLICY_VALIDATOR, refused + accepted) == [False] * len(refused) + [True]
