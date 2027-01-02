# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The guide's stage argument: any stage is served, and a stage that isn't the project's current one is reference
guidance with no live gate advice (bhn-tu5g8; spec 014 T015's ``guide://stage/<stage>``).

The calls run through ``guide``, the body of ``flow.guide``, against the shipped flow and its fragments, with the
fixture engine of ``test_guide_service``. STUB(bhn-zpzs): spec 001's engine replaces it. Every payload is checked
against the contract's ``GuidePayload`` schema by ``call``."""

from __future__ import annotations

import tomllib
from collections.abc import Mapping
from dataclasses import dataclass, field
from pathlib import Path

import pytest
from benchhand_contracts import violations
from benchhand_contracts.models.config.benchhand_schema import BenchhandConfig
from benchhand_contracts.models.envelope.envelope_schema import EnvelopeStatus
from benchhand_contracts.models.flow.guide_schema import GuideRequest
from benchhand_contracts.models.record.common_schema import Stage
from benchhand_core.codes import CODES
from benchhand_core.config.limits import ResolvedLimits, resolve_limits
from benchhand_core.config.load import ConfigRead
from benchhand_core.guide.fragments import GuidePackage, GuideReader
from benchhand_core.guide.service import NoProject, RecordItem, guide, render_fragment
from benchhand_core.middleware import (
    CallContext,
    CallState,
    Envelope,
    JobServicePort,
    NoJobService,
    OneShotSession,
    ProjectSession,
    Surface,
    ToolRegistry,
)
from benchhand_core.middleware.descriptors import defined_flags
from benchhand_core.middleware.findings import VALIDATION_ARGUMENT_INVALID
from benchhand_core.middleware.registry import v8_tool_names
from benchhand_core.record.finding import Finding, Severity
from benchhand_core.tools import wiring
from repo_support import CHECKOUT

from .test_guide_service import (
    LIVE_CHECK,
    OPEN_GATE,
    STAGE_GUIDES,
    STAGES,
    FixtureEngine,
    action,
    call,
    listed_by_fragment,
    stage_state,
)

REQUEST_SCHEMA = "https://benchhand.dev/contracts/flow/guide.schema.json"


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


def test_the_served_parts_guide_shows_a_part_toml_its_contract_accepts() -> None:
    """The parts steps that flow.guide serves the part designer show one part.toml, in TOML, which project/part
    accepts (bead bhn-fbxmp)."""
    steps = call(stage_state(Stage.concept), stage="parts", role="cad-part-designer").payload["steps"]
    part = "https://benchhand.dev/contracts/project/part.schema.json"
    opening = f"```toml {part}\n"
    assert steps.count(opening) == 1
    body, closing, _ = steps.partition(opening)[2].partition("\n```\n")
    assert closing, "the example has no closing fence"
    assert violations(part, tomllib.loads(body)) == []


def test_current_stage_is_live_guidance_without_marker() -> None:
    state = stage_state(Stage.layout)
    named = call(state, stage="layout")
    assert "reference" not in named.payload
    assert named.payload == call(state).payload
    assert named.payload["open_gates"] == [{"gate": "layout_freeze", "state": "open"}]
    assert [item.tool for item in named.envelope.next_actions] == ["flow.advance", "record.read"]


def test_non_current_stage_has_no_gate_advice() -> None:
    state = stage_state(Stage.concept)
    assert OPEN_GATE[Stage.concept] == "variant"
    result = call(state, stage="layout")
    assert result.payload["open_gates"] == []
    assert result.envelope.next_actions == []
    tools = [tool["tool"] for tool in result.payload["tools"]]
    assert tools == listed_by_fragment(result.payload["steps"])
    assert LIVE_CHECK not in tools


def test_non_current_stage_carries_no_finding_of_the_project() -> None:
    finding = Finding(code="record.stale", severity=Severity.warning, path="design/parts", message="stale")
    result = call(stage_state(Stage.concept, findings=[finding]), stage="layout")
    assert result.envelope.findings == []


def test_reference_tools_are_the_fragments_listed_tools() -> None:
    payload = call(stage_state(Stage.concept), stage="concept", role="cad-concept-designer").payload
    reference = call(stage_state(Stage.ground), stage="concept", role="cad-concept-designer").payload
    live = [tool["tool"] for tool in payload["tools"]]
    listed = [tool["tool"] for tool in reference["tools"]]
    assert listed == ["record.read"]
    assert live == list(dict.fromkeys([LIVE_CHECK, *listed, "flow.advance", "record.read"]))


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


@dataclass(frozen=True)
class _Inputs:
    """A run's inputs as the body factories of the wiring see them, with no configuration file."""

    project_root: Path | None = None
    config_files: tuple[ConfigRead, ...] = ()
    session: ProjectSession = field(default_factory=lambda: OneShotSession(None))
    jobs: JobServicePort = field(default_factory=NoJobService)
    home: Path | None = None
    config_findings: tuple[Finding, ...] = ()
    environ: Mapping[str, str] = field(default_factory=dict)

    @property
    def limits(self) -> ResolvedLimits:
        return resolve_limits(())

    def config(self) -> BenchhandConfig:
        return BenchhandConfig()

    def report_config(self, call: CallState) -> None:
        return None


def _registry_with_the_guide_body() -> ToolRegistry:
    """The shipped registry with a stand-in body for ``flow.guide`` bound in place of its placeholder: the body
    runs ``guide`` over the fixture engine. STUB(bhn-itwi): the binding replaces it, and this test then runs
    through the shipped wiring."""

    def body(state: CallState) -> Envelope:
        assert isinstance(state.input, GuideRequest)
        reader = GuideReader(GuidePackage.shipped(), lambda _read: None, v8_tool_names())
        return guide(state.input, FixtureEngine(stage_state(Stage.concept)), reader)

    inputs = _Inputs()
    bodies = {name: factory(inputs) for name, factory in wiring.BODIES.items()} | {"flow.guide": body}
    flags = defined_flags(CHECKOUT / "packages/benchhand/src/benchhand/flags.json")
    return ToolRegistry.load(bodies, defined_flags=flags, enabled_flags=flags)


def _context(tmp_path: Path) -> CallContext:
    return CallContext(
        project_root=tmp_path, session_id="s", call_id="c", benchhand_version="0.0.0", surface=Surface.cli
    )


def test_request_contract_takes_a_stage(tmp_path: Path) -> None:
    chain = _registry_with_the_guide_body().chain()
    result = chain.call("flow.guide", b'{"stage": "layout"}', _context(tmp_path))
    assert result.status is EnvelopeStatus.ok
    assert result.payload is not None
    assert result.payload["stage"] == "layout"


def test_unknown_stage_is_refused_by_the_chain_with_the_registered_validation_code(tmp_path: Path) -> None:
    """``assembly`` is not a stage, so the chain's validation step, which every ``flow.guide`` call passes before
    its body, refuses it at ``/stage`` with ``chain.validation.argument_invalid``, and the body never runs."""
    chain = _registry_with_the_guide_body().chain()
    result = chain.call("flow.guide", b'{"stage": "assembly"}', _context(tmp_path))
    assert result.status is EnvelopeStatus.error
    assert result.payload is None
    assert [(f.code, f.argument.pointer) for f in result.findings if f.argument is not None] == [
        (VALIDATION_ARGUMENT_INVALID, "/stage")
    ]
    assert VALIDATION_ARGUMENT_INVALID in CODES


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
