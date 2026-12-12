# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The flow/gate-state contract: the state of one flow gate (spec 001, FR-053; data-model.md, "Transition tool
contracts"; lead decision 001-Q7)."""

from __future__ import annotations

import json
from importlib.resources import files
from typing import Any

import pytest
from benchhand_contracts import violations
from benchhand_contracts.models.flow.gate_state_schema import BenchhandGateStateProvisional as GateState
from pydantic import ValidationError

GATE_STATE_ID = "https://benchhand.github.io/benchhand/contracts/flow/gate-state.schema.json"
STATES = ["open", "provisional", "full_passed", "approved", "void"]


def _schema() -> dict[str, Any]:
    return json.loads((files("benchhand_contracts") / "schemas/flow/gate-state.schema.json").read_text())


def test_the_gate_state_contract_is_provisional_at_0_1_0() -> None:
    schema = _schema()

    assert (schema["$id"], schema["x-version"], schema["x-status"]) == (GATE_STATE_ID, "0.1.0", "provisional")


@pytest.mark.parametrize("state", STATES)
def test_a_gate_state_on_a_version_validates(state: str) -> None:
    instance = {"gate": "layout_freeze", "state": state, "version": "v3"}

    assert violations(GATE_STATE_ID, instance) == []
    gate_state = GateState.model_validate(instance)
    assert (gate_state.gate, gate_state.state.value, gate_state.version) == ("layout_freeze", state, "v3")


def test_a_gate_state_without_a_version_validates() -> None:
    # data-model.md: version is the version the state is on, "when there is one".
    instance = {"gate": "intent", "state": "open"}

    assert violations(GATE_STATE_ID, instance) == []
    assert GateState.model_validate(instance).version is None


@pytest.mark.parametrize("field", ["gate", "state"])
def test_a_gate_state_refuses_a_missing_required_field(field: str) -> None:
    instance = {"gate": "intent", "state": "open"}
    del instance[field]

    assert [found.pointer for found in violations(GATE_STATE_ID, instance)] == [""]
    with pytest.raises(ValidationError):
        GateState.model_validate(instance)


@pytest.mark.parametrize(
    ("instance", "pointer"),
    [
        ({"gate": "intent", "state": "pending"}, "/state"),
        ({"gate": "intent", "state": "Open"}, "/state"),
        ({"gate": "intent", "state": "open", "stage": "brief"}, ""),
        ({"gate": "Layout Freeze", "state": "open"}, "/gate"),
        ({"gate": "intent", "state": "open", "version": "v0"}, "/version"),
    ],
    ids=["unknown-state", "state-case", "extra-property", "gate-not-a-gate-id", "version-not-a-version"],
)
def test_a_gate_state_refuses_a_bad_field_or_an_extra_property(
    instance: dict[str, Any], pointer: str
) -> None:
    assert [found.pointer for found in violations(GATE_STATE_ID, instance)] == [pointer]
    with pytest.raises(ValidationError):
        GateState.model_validate(instance)


def test_the_published_schema_refuses_a_null_version() -> None:
    # An omitted field and an explicit null differ on the wire. The generated model admits null, but
    # the middleware checks the published schema first (middleware/validation.py).
    assert [
        found.pointer
        for found in violations(GATE_STATE_ID, {"gate": "intent", "state": "open", "version": None})
    ] == ["/version"]
