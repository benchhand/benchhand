# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The policy step of spec 011 (FR-023, FR-032, FR-039 to FR-041; research R8; quickstart.md, scenario 8; SC-004),
run through the real chain: with a stand-in that follows spec 001, FR-043, FR-046 and FR-057 at every stage of the
shipped flow, and with the default ``StageCheckUnavailable``."""

from __future__ import annotations

from dataclasses import dataclass, field

import pytest
from benchhand_contracts import ContractRefusal
from benchhand_contracts.models.envelope.envelope_schema import EnvelopeNextAction, EnvelopeStatus
from benchhand_contracts.models.record.common_schema import Stage
from benchhand_contracts.models.tool.descriptor_schema import (
    Access,
    ExecutionMode,
    StageGateClass,
    ToolAnnotations,
    ToolDescriptor,
)
from benchhand_core.middleware import (
    BoundTool,
    CallContext,
    CallState,
    Chain,
    ChainSlots,
    Envelope,
    JsonObject,
    PolicyStep,
    StageAllowed,
    StageCheckUnavailable,
    StageDecision,
    StageRefused,
    Surface,
    findings,
)
from benchhand_core.middleware.step import NO_PROVIDER_RAN

from .conftest import assert_findings_match_contract, encoded, no_argument_schemas

STAGES = list(Stage)
CHECKED = [StageGateClass.seal, StageGateClass.freeze, StageGateClass.release]
STAND_IN_CODE = "flow.stage_check.out_of_stage"
"""The stand-in's refusal code; spec 001's engine names its own."""


def descriptor(
    stage_gate_class: StageGateClass, execution_mode: ExecutionMode = ExecutionMode.sync
) -> ToolDescriptor:
    access = Access.read if stage_gate_class is StageGateClass.none else Access.write
    return ToolDescriptor(
        name=f"example.{stage_gate_class.value}",
        title="Example",
        description="An example tool.",
        access=access,
        stage_gate_class=stage_gate_class,
        execution_mode=execution_mode,
        phase=2,
        annotations=ToolAnnotations(
            read_only=access is Access.read, destructive=False, idempotent=True, open_world=False
        ),
    )


def context(surface: Surface = Surface.mcp, session_id: str = "session") -> CallContext:
    return CallContext(
        project_root=None, session_id=session_id, call_id="call", benchhand_version="0.0.0", surface=surface
    )


def ok() -> Envelope:
    return Envelope(
        status=EnvelopeStatus.ok, warm=True, warm_reason=NO_PROVIDER_RAN, findings=[], next_actions=[]
    )


def allowed_by_shipped_flow(
    stage: Stage, stage_gate_class: StageGateClass, *, release_approved: bool
) -> bool:
    """Spec 001, FR-046 and FR-057: ``seal`` at ``layout`` and later, ``freeze`` only at ``design_freeze``,
    ``release`` only at ``release`` with the release gate approved."""
    if stage_gate_class is StageGateClass.seal:
        return STAGES.index(stage) >= STAGES.index(Stage.layout)
    if stage_gate_class is StageGateClass.freeze:
        return stage is Stage.design_freeze
    return stage is Stage.release and release_approved


def first_stage_for(stage_gate_class: StageGateClass) -> Stage:
    return {
        StageGateClass.seal: Stage.layout,
        StageGateClass.freeze: Stage.design_freeze,
        StageGateClass.release: Stage.release,
    }[stage_gate_class]


@dataclass
class ShippedFlowStandIn:
    """A test-only stage check that follows spec 001, FR-043: allowed, or refused with a reason and a next action
    toward the first stage where the class runs. It records every ask."""

    stage: Stage
    release_approved: bool = True
    asks: list[tuple[CallContext, StageGateClass]] = field(default_factory=list)

    def check(self, context: CallContext, stage_gate_class: StageGateClass) -> StageDecision:
        self.asks.append((context, stage_gate_class))
        if allowed_by_shipped_flow(self.stage, stage_gate_class, release_approved=self.release_approved):
            return StageAllowed()
        target = first_stage_for(stage_gate_class)
        action = EnvelopeNextAction(
            tool="flow.transition",
            arguments={"to": target.value},
            reason=f"A {stage_gate_class.value} runs from stage {target.value}.",
            needs_user=target is Stage.release,
        )
        reason = f"A {stage_gate_class.value} can't run at stage {self.stage.value}."
        return StageRefused(code=STAND_IN_CODE, reason=reason, next_actions=(action,))


@dataclass
class Tool:
    """A tool whose body records each run, and which, for a ``sync-or-job`` tool, starts its job from the body."""

    descriptor: ToolDescriptor
    runs: list[JsonObject | None] = field(default_factory=list)
    jobs_started: list[str] = field(default_factory=list)

    def body(self, call: CallState) -> Envelope:
        self.runs.append(call.arguments)
        assert call.descriptor is not None
        if call.descriptor.execution_mode is ExecutionMode.sync_or_job:
            self.jobs_started.append(call.descriptor.name)
        return ok()

    def call(self, slots: ChainSlots, calling: CallContext | None = None) -> Envelope:
        name = self.descriptor.name
        chain = Chain(
            {name: BoundTool(self.descriptor, self.body)}, slots, schemas={name: no_argument_schemas(name)}
        )
        return chain.call(name, encoded({}), calling or context())


@pytest.mark.parametrize("stage", STAGES)
def test_a_class_none_tool_runs_at_every_stage_and_the_stage_check_is_never_asked(stage: Stage) -> None:
    stand_in = ShippedFlowStandIn(stage, release_approved=False)
    tool = Tool(descriptor(StageGateClass.none))

    result = tool.call(ChainSlots(stage_check=stand_in))

    assert result.status is EnvelopeStatus.ok
    assert tool.runs == [{}]
    assert stand_in.asks == []


def test_a_class_none_tool_runs_with_the_default_stage_check() -> None:
    tool = Tool(descriptor(StageGateClass.none))

    result = tool.call(ChainSlots())

    assert result.status is EnvelopeStatus.ok
    assert tool.runs == [{}]


@pytest.mark.parametrize("stage", STAGES)
@pytest.mark.parametrize("stage_gate_class", CHECKED)
def test_a_checked_tool_runs_only_where_the_stage_check_allows_it(
    stage: Stage, stage_gate_class: StageGateClass
) -> None:
    stand_in = ShippedFlowStandIn(stage)
    tool = Tool(descriptor(stage_gate_class))
    calling = context()

    result = tool.call(ChainSlots(stage_check=stand_in), calling)

    assert stand_in.asks == [(calling, stage_gate_class)]
    if allowed_by_shipped_flow(stage, stage_gate_class, release_approved=True):
        assert (result.status, len(tool.runs)) == (EnvelopeStatus.ok, 1)
        return
    assert result.status is EnvelopeStatus.refused
    assert result.reason == f"A {stage_gate_class.value} can't run at stage {stage.value}."
    assert [(item.code, item.subject) for item in result.findings] == [(STAND_IN_CODE, tool.descriptor.name)]
    assert_findings_match_contract(result.findings)
    assert [action.tool for action in result.next_actions] == ["flow.transition"]
    assert tool.runs == []


def test_a_release_at_release_without_the_gate_approval_is_refused_with_the_user_named() -> None:
    tool = Tool(descriptor(StageGateClass.release))

    result = tool.call(ChainSlots(stage_check=ShippedFlowStandIn(Stage.release, release_approved=False)))

    assert result.status is EnvelopeStatus.refused
    assert result.next_actions[0].needs_user is True
    assert_findings_match_contract(result.findings)
    assert tool.runs == []


def test_a_stage_refusal_ran_no_provider_so_it_is_warm_with_that_reason() -> None:
    tool = Tool(descriptor(StageGateClass.release))

    result = tool.call(ChainSlots(stage_check=ShippedFlowStandIn(Stage.release, release_approved=False)))

    assert result.status is EnvelopeStatus.refused
    assert (result.warm, result.warm_reason) == (True, "no provider ran")


@pytest.mark.parametrize("stage", [stage for stage in STAGES if stage is not Stage.release])
def test_a_sync_or_job_release_started_as_a_job_out_of_stage_is_refused_and_no_job_runs(stage: Stage) -> None:
    tool = Tool(descriptor(StageGateClass.release, ExecutionMode.sync_or_job))

    result = tool.call(ChainSlots(stage_check=ShippedFlowStandIn(stage)))

    assert result.status is EnvelopeStatus.refused
    assert [item.code for item in result.findings] == [STAND_IN_CODE]
    assert_findings_match_contract(result.findings)
    assert result.next_actions
    assert tool.jobs_started == []


def test_a_sync_or_job_release_in_stage_starts_its_job() -> None:
    tool = Tool(descriptor(StageGateClass.release, ExecutionMode.sync_or_job))

    result = tool.call(ChainSlots(stage_check=ShippedFlowStandIn(Stage.release)))

    assert result.status is EnvelopeStatus.ok
    assert tool.jobs_started == [tool.descriptor.name]


@pytest.mark.parametrize(
    ("stage_gate_class", "execution_mode"),
    [*((gate, ExecutionMode.sync) for gate in CHECKED), (StageGateClass.release, ExecutionMode.sync_or_job)],
)
def test_the_default_refuses_every_checked_call_with_stage_unknown_and_flow_guide(
    stage_gate_class: StageGateClass, execution_mode: ExecutionMode
) -> None:
    tool = Tool(descriptor(stage_gate_class, execution_mode))

    result = tool.call(ChainSlots())

    assert result.status is EnvelopeStatus.refused
    assert result.reason
    assert [item.code for item in result.findings] == [findings.POLICY_STAGE_UNKNOWN]
    assert_findings_match_contract(result.findings)
    assert [(action.tool, action.needs_user) for action in result.next_actions] == [("flow.guide", False)]
    assert (tool.runs, tool.jobs_started) == ([], [])


def test_the_default_is_unavailable_until_spec_001s_stage_check_lands() -> None:
    assert isinstance(ChainSlots().stage_check, StageCheckUnavailable)


class Raising:
    def check(self, context: CallContext, stage_gate_class: StageGateClass) -> StageDecision:
        raise LookupError("the record can't be read")


class Answerless:
    def check(self, context: CallContext, stage_gate_class: StageGateClass) -> StageDecision:
        return None  # type: ignore[return-value]  # a check that breaks its protocol


@pytest.mark.parametrize("stage_check", [Raising(), Answerless()], ids=["raises", "answers-nothing"])
def test_a_stage_check_that_reaches_no_answer_stops_the_call(stage_check: Raising | Answerless) -> None:
    tool = Tool(descriptor(StageGateClass.seal))

    result = tool.call(ChainSlots(stage_check=stage_check))

    assert result.status is EnvelopeStatus.error
    assert [item.code for item in result.findings] == [findings.POLICY_FAILED]
    assert_findings_match_contract(result.findings)
    assert tool.runs == []


@pytest.mark.parametrize("surface", list(Surface))
def test_the_policy_step_checks_no_caller_identity(surface: Surface) -> None:
    tool = Tool(descriptor(StageGateClass.seal))
    stand_in = ShippedFlowStandIn(Stage.layout)

    calls = [context(surface, session_id) for session_id in ("session-a", "session-b")]
    results = [tool.call(ChainSlots(stage_check=stand_in), calling) for calling in calls]

    assert [result.status for result in results] == [EnvelopeStatus.ok, EnvelopeStatus.ok]
    assert [ask[0] for ask in stand_in.asks] == calls


@dataclass
class Kept:
    """A stage check that answers with one refusal it keeps."""

    refusal: StageRefused

    def check(self, context: CallContext, stage_gate_class: StageGateClass) -> StageDecision:
        return self.refusal


def test_a_refusal_and_the_envelope_built_from_it_share_no_next_action() -> None:
    given = EnvelopeNextAction(tool="flow.guide", arguments={"to": "layout"}, reason="Ask.", needs_user=False)
    refusal = StageRefused(code=STAND_IN_CODE, reason="Not now.", next_actions=(given,))
    assert given.arguments is not None
    given.arguments["to"] = "changed by the caller"
    step = PolicyStep(Kept(refusal))
    call = CallState(descriptor=descriptor(StageGateClass.seal), context=context())

    first = step.inbound(call)
    assert first is not None
    assert first.next_actions[0].arguments is not None
    first.next_actions[0].arguments["to"] = "changed by the client"
    second = step.inbound(call)

    assert refusal.next_actions[0].arguments == {"to": "layout"}
    assert second is not None
    assert second.next_actions[0].arguments == {"to": "layout"}


@dataclass
class Spoiling:
    """A stage check that keeps the refusal it returns, and breaks the refusal's next action after returning."""

    refusal: StageRefused

    def check(self, context: CallContext, stage_gate_class: StageGateClass) -> StageDecision:
        return self.refusal

    def spoil(self) -> None:
        self.refusal.next_actions[0].tool = ""


def test_a_next_action_the_check_broke_after_returning_stops_the_call() -> None:
    action = EnvelopeNextAction(tool="flow.guide", reason="Ask.", needs_user=False)
    stage_check = Spoiling(StageRefused(code=STAND_IN_CODE, reason="Not now.", next_actions=(action,)))
    tool = Tool(descriptor(StageGateClass.seal))
    slots = ChainSlots(stage_check=stage_check)

    first = tool.call(slots)
    stage_check.spoil()
    second = tool.call(slots)

    assert [item.tool for item in first.next_actions] == ["flow.guide"]
    assert second.status is EnvelopeStatus.error
    assert [item.code for item in second.findings] == [findings.POLICY_FAILED]
    assert_findings_match_contract(second.findings)
    assert second.next_actions == []
    assert tool.runs == []


def test_a_refusal_needs_a_next_action() -> None:
    with pytest.raises(ValueError, match="next action"):
        StageRefused(code=STAND_IN_CODE, reason="Not now.", next_actions=())


def test_a_refusal_code_must_match_the_finding_code_pattern() -> None:
    action = EnvelopeNextAction(tool="flow.guide", reason="Ask.", needs_user=False)

    with pytest.raises(ContractRefusal):
        StageRefused(code="Not A Code", reason="Not now.", next_actions=(action,))
