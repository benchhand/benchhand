# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The flow/guide contract: the flow.guide request and payload (spec 008, FR-014 to FR-016, FR-020, FR-032;
data-model.md, "Guide request and guide payload"; lead decisions 001-Q2 / 008-Q1 and bhn-c1dt)."""

from __future__ import annotations

import json
from importlib.resources import files
from typing import Any
from urllib.parse import urljoin

import pytest
from benchhand_contracts import violations
from benchhand_contracts.models.flow import guide_schema
from benchhand_contracts.models.flow.guide_schema import GuideRequest, GuideTool
from pydantic import ValidationError

CONTRACTS = "https://benchhand.dev/contracts/"
GUIDE_ID = f"{CONTRACTS}flow/guide.schema.json"
GUIDE_TOOL_ID = f"{GUIDE_ID}#/$defs/GuideTool"
TOOL_NAME_ID = f"{CONTRACTS}tool/descriptor.schema.json#/$defs/ToolName"
GUIDE_PAYLOAD_ID = f"{GUIDE_ID}#/$defs/GuidePayload"
GATE_STATE_ID = f"{CONTRACTS}flow/gate-state.schema.json"
FLOW_GUIDE_FRAGMENT_ID = f"{CONTRACTS}flow/flow.schema.json#/$defs/FlowGuideFragment"

NO_PROJECT_PAYLOAD: dict[str, Any] = {
    "goal": "Open or start a project.",
    "role": "lead",
    "fragment": "guides/open-project.md",
    "steps": "1. Open the project.",
    "tools": [],
}
PROJECT_PAYLOAD: dict[str, Any] = {
    "stage": "layout",
    "goal": "Fix the layout of the parts.",
    "role": "cad-part-designer",
    "fragment": "guides/layout.md#part-designer",
    "unit": "PN-0001",
    "steps": "1. Place the part.",
    "tools": [{"tool": "env.doctor", "note": "Run it first when a provider or FreeCAD is missing."}],
    "open_gates": [
        {"gate": "layout_freeze", "state": "open"},
        {"gate": "intent", "state": "approved", "version": "v3"},
    ],
}


def _schema() -> dict[str, Any]:
    return json.loads((files("benchhand_contracts") / "schemas/flow/guide.schema.json").read_text())


def test_the_guide_contract_is_provisional_at_0_6_0() -> None:
    # 0.2.0 added the flowGuideTool descriptor (B7); the generator lifts it out of the published schema. 0.3.0 adds
    # the request's stage and the payload's reference marker, and 0.3.1 changes descriptions only (bhn-tu5g8). 0.5.0
    # adds the advisory engine's conditions and fidelity (bhn-ni4ib.38). 0.6.0 adds the stage's phase (M6.2c,
    # bhn-bn3w.9.7).
    schema = _schema()

    assert (schema["$id"], schema["x-status"]) == (GUIDE_ID, "provisional")
    assert not {"x-tool", "x-tool-payload"} & set(schema)


@pytest.mark.parametrize(
    "instance",
    [{}, {"role": "cad-part-designer", "unit": "PN-0001"}],
    ids=["empty", "role-and-unit"],
)
def test_a_guide_request_validates(instance: dict[str, Any]) -> None:
    assert violations(GUIDE_ID, instance) == []
    request = GuideRequest.model_validate(instance)
    assert (request.role, request.unit) == (instance.get("role"), instance.get("unit"))


def test_a_guide_request_holds_no_role_pattern() -> None:
    # The flow's role names are data in flow.yaml; a copy of the FlowGuides key pattern would be a second source.
    instance = {"role": "Not A Flow Role!"}

    assert violations(GUIDE_ID, instance) == []
    assert GuideRequest.model_validate(instance).role == "Not A Flow Role!"


@pytest.mark.parametrize(
    ("instance", "pointer"),
    [({"role": ""}, "/role"), ({"unit": ""}, "/unit"), ({"role": "lead", "depth": 1}, "")],
    ids=["empty-role", "empty-unit", "extra-property"],
)
def test_a_guide_request_refuses_an_empty_field_or_an_extra_property(
    instance: dict[str, Any], pointer: str
) -> None:
    assert [found.pointer for found in violations(GUIDE_ID, instance)] == [pointer]
    with pytest.raises(ValidationError):
        GuideRequest.model_validate(instance)


@pytest.mark.parametrize("field", ["role", "unit"])
def test_the_published_schema_refuses_a_null_field(field: str) -> None:
    # An omitted field and an explicit null differ on the wire. The generated model admits null, but
    # the middleware checks the published schema first (middleware/validation.py).
    assert [found.pointer for found in violations(GUIDE_ID, {field: None})] == [f"/{field}"]


def test_a_guide_tool_validates() -> None:
    instance = {"tool": "env.doctor", "note": "Run it first when a provider or FreeCAD is missing."}

    assert violations(GUIDE_TOOL_ID, instance) == []
    assert GuideTool.model_validate(instance).note == instance["note"]


@pytest.mark.parametrize("name", ["Env.Doctor", "env..doctor", "1env", "env-doctor", ""])
def test_a_guide_tool_refuses_a_name_outside_the_tool_name_pattern(name: str) -> None:
    instance = {"tool": name, "note": "A note."}

    found = violations(GUIDE_TOOL_ID, instance)

    assert [violation.pointer for violation in found] == ["/tool"]
    assert all(violation.schema_path.startswith(f"{TOOL_NAME_ID}/") for violation in found)
    with pytest.raises(ValidationError):
        GuideTool.model_validate(instance)


@pytest.mark.parametrize(
    ("instance", "pointer"),
    [({"tool": "env.doctor", "note": ""}, "/note"), ({"tool": "env.doctor"}, "")],
    ids=["empty-note", "no-note"],
)
def test_a_guide_tool_refuses_an_empty_or_missing_note(instance: dict[str, Any], pointer: str) -> None:
    assert [found.pointer for found in violations(GUIDE_TOOL_ID, instance)] == [pointer]
    with pytest.raises(ValidationError):
        GuideTool.model_validate(instance)


def test_the_guide_payload_refers_to_gate_state_and_the_flow_guide_fragment() -> None:
    defs = _schema()["$defs"]
    project = defs["GuideProjectPayload"]["properties"]
    no_project = defs["GuideNoProjectPayload"]["properties"]

    assert [variant["$ref"] for variant in defs["GuidePayload"]["oneOf"]] == [
        "#/$defs/GuideProjectPayload",
        "#/$defs/GuideNoProjectPayload",
        "#/$defs/GuideOverviewPayload",
        "#/$defs/GuideTopicPayload",
    ]
    assert urljoin(GUIDE_ID, project["open_gates"]["items"]["$ref"]) == GATE_STATE_ID
    assert urljoin(GUIDE_ID, project["fragment"]["$ref"]) == FLOW_GUIDE_FRAGMENT_ID
    assert urljoin(GUIDE_ID, no_project["fragment"]["$ref"]) == FLOW_GUIDE_FRAGMENT_ID


@pytest.mark.parametrize(
    ("instance", "variant"),
    [(PROJECT_PAYLOAD, "GuideProjectPayload"), (NO_PROJECT_PAYLOAD, "GuideNoProjectPayload")],
    ids=["open-project", "no-project"],
)
def test_a_guide_payload_validates(instance: dict[str, Any], variant: str) -> None:
    assert violations(GUIDE_PAYLOAD_ID, instance) == []
    payload = guide_schema.GuidePayload.model_validate(instance).root
    assert type(payload).__name__ == variant
    assert payload.model_dump(mode="json", exclude_none=True) == instance


@pytest.mark.parametrize(
    "extra",
    [{"open_gates": []}, {"open_gates": [{"gate": "intent", "state": "open"}]}, {"unit": "PN-0001"}],
    ids=["empty-open-gates", "open-gates", "unit"],
)
def test_a_guide_payload_without_a_stage_refuses_the_project_parts(extra: dict[str, Any]) -> None:
    instance = {**NO_PROJECT_PAYLOAD, **extra}

    assert [found.pointer for found in violations(GUIDE_PAYLOAD_ID, instance)] == [""]
    with pytest.raises(ValidationError):
        guide_schema.GuidePayload.model_validate(instance)


@pytest.mark.parametrize(
    "instance",
    [
        {**PROJECT_PAYLOAD, "unit": None},
        {**PROJECT_PAYLOAD, "open_gates": [{"gate": "intent", "state": "open", "version": None}]},
    ],
    ids=["null-unit", "null-gate-version"],
)
def test_the_published_schema_refuses_an_explicit_null_in_a_payload(instance: dict[str, Any]) -> None:
    # The generated models admit an explicit null for an optional field, but the middleware checks the
    # published schema first (middleware/validation.py), so null never passes on the wire.
    assert violations(GUIDE_PAYLOAD_ID, instance) != []


def test_a_guide_payload_refuses_a_gate_entry_without_a_state() -> None:
    instance = {**PROJECT_PAYLOAD, "open_gates": [{"gate": "layout_freeze"}]}

    found = violations(GUIDE_PAYLOAD_ID, instance)

    assert [violation.pointer for violation in found] == ["/open_gates/0"]
    assert all(violation.schema_path.startswith(f"{GATE_STATE_ID}#") for violation in found)
    with pytest.raises(ValidationError):
        guide_schema.GuidePayload.model_validate(instance)
