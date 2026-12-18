# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The guide's stage argument: any stage is served, and a stage that isn't the project's current one is reference
guidance with no live gate advice (bhn-tu5g8; spec 014 T015's ``guide://stage/<stage>``).

The calls run through ``guide``, the body of ``flow.guide``, against the shipped flow and its fragments, with the
fixture engine of ``test_guide_service``. STUB(bhn-zpzs): spec 001's engine replaces it. Every payload is checked
against the contract's ``GuidePayload`` schema by ``call``."""

from __future__ import annotations

import pytest
from benchhand_contracts import violations
from benchhand_contracts.models.envelope.envelope_schema import EnvelopeStatus
from benchhand_contracts.models.record.common_schema import Stage
from benchhand_core.guide.service import FlowState, NoProject, RecordItem, render_fragment
from benchhand_core.record.finding import Finding, Severity

from .test_guide_service import OPEN_GATE, STAGE_GUIDES, STAGES, action, call, listed_by_fragment, stage_state

REQUEST_SCHEMA = "https://benchhand.github.io/benchhand/contracts/flow/guide.schema.json"


@pytest.mark.parametrize("stage", STAGES)
def test_stage_argument_returns_that_stage(stage: Stage) -> None:
    """With a project at ``concept``, every stage gets its own guidance."""
    result = call(stage_state(Stage.concept), stage=stage.value)
    assert result.envelope.status is EnvelopeStatus.ok
    payload = result.payload
    assert payload["stage"] == stage.value
    assert payload["fragment"] == STAGE_GUIDES[stage.value]["lead"]
    assert payload["steps"] == render_fragment(stage, "lead")
    assert payload["goal"] != ""
    assert payload["role"] == "lead"


def test_stage_argument_honours_a_role() -> None:
    payload = call(stage_state(Stage.ground), stage="concept", role="cad-concept-designer").payload
    assert payload["stage"] == "concept"
    assert payload["fragment"] == "guides/concept.md#variant-unit"
    assert payload["steps"] == render_fragment(Stage.concept, "cad-concept-designer")


def test_non_current_stage_carries_reference_marker() -> None:
    assert call(stage_state(Stage.concept), stage="layout").payload["reference"] is True


def test_current_stage_is_live_guidance_without_marker() -> None:
    state = stage_state(Stage.layout)
    named = call(state, stage="layout")
    assert "reference" not in named.payload
    assert named.payload == call(state).payload
    assert named.payload["open_gates"] == [{"gate": "layout_freeze", "state": "open"}]
    assert [item.tool for item in named.envelope.next_actions] == ["flow.transition", "record.read"]


def test_non_current_stage_has_no_gate_advice() -> None:
    state = stage_state(Stage.concept)
    assert OPEN_GATE[Stage.concept] == "variant"
    result = call(state, stage="layout")
    assert result.payload["open_gates"] == []
    assert result.envelope.next_actions == []
    tools = [tool["tool"] for tool in result.payload["tools"]]
    assert tools == listed_by_fragment(result.payload["steps"])
    assert "record.validate" not in tools


def test_non_current_stage_carries_no_finding_of_the_project() -> None:
    finding = Finding(code="record.stale", severity=Severity.warning, path="design/parts", message="stale")
    result = call(stage_state(Stage.concept, findings=[finding]), stage="layout")
    assert result.envelope.findings == []


def test_reference_tools_are_the_fragments_listed_tools() -> None:
    payload = call(stage_state(Stage.concept), stage="concept", role="cad-concept-designer").payload
    reference = call(stage_state(Stage.ground), stage="concept", role="cad-concept-designer").payload
    live = [tool["tool"] for tool in payload["tools"]]
    listed = [tool["tool"] for tool in reference["tools"]]
    assert listed == [
        "concept.add_variant",
        "concept.set_primitive",
        "concept.check",
    ]
    assert live == ["record.validate", *listed, "flow.transition", "record.read"]


def test_stage_with_no_project_is_reference_guidance() -> None:
    result = call(NoProject(next_actions=[action("project.open")]), stage="layout")
    assert result.envelope.status is EnvelopeStatus.ok
    assert result.payload["stage"] == "layout"
    assert result.payload["reference"] is True
    assert result.payload["steps"] == render_fragment(Stage.layout, "lead")
    assert result.payload["open_gates"] == []
    assert result.envelope.next_actions == []


def test_no_stage_with_no_project_is_still_the_open_project_guide() -> None:
    result = call(NoProject(next_actions=[action("project.open")]))
    assert "stage" not in result.payload
    assert result.payload["fragment"] == "guides/open-project.md"
    assert [item.tool for item in result.envelope.next_actions] == ["project.open"]


def test_stage_with_unit_checks_the_unit_and_echoes_it() -> None:
    part = RecordItem("part", "PN-0001")
    state = stage_state(Stage.parts, items=[part])
    payload = call(state, stage="layout", unit="PN-0001").payload
    assert payload["unit"] == "PN-0001"
    assert payload["reference"] is True
    assert payload["open_gates"] == []
    refused = call(state, stage="layout", unit="PN-9999")
    assert refused.envelope.status is EnvelopeStatus.refused
    assert [finding.code for finding in refused.envelope.findings] == ["guide.unit_unknown"]


def test_unknown_role_is_still_refused_with_a_stage() -> None:
    result = call(stage_state(Stage.concept), stage="layout", role="cad-wizard")
    assert result.envelope.status is EnvelopeStatus.refused
    assert [finding.code for finding in result.envelope.findings] == ["guide.role_unknown"]
    assert [(item.tool, item.arguments) for item in result.envelope.next_actions] == [
        ("flow.guide", {"stage": "layout"})
    ]


def test_request_contract_takes_a_stage_and_refuses_an_unknown_one() -> None:
    assert violations(REQUEST_SCHEMA, {"stage": "layout"}) == []
    assert violations(REQUEST_SCHEMA, {"stage": "assembly"}) != []


def test_reference_flag_is_never_false() -> None:
    payload = {
        "stage": "layout",
        "goal": "g",
        "role": "lead",
        "fragment": "guides/layout.md",
        "reference": False,
        "steps": "s",
        "tools": [],
        "open_gates": [],
    }
    assert violations(f"{REQUEST_SCHEMA}#/$defs/GuidePayload", payload) != []


def test_flow_state_type_is_what_the_guide_reads() -> None:
    assert isinstance(stage_state(Stage.layout), FlowState)
