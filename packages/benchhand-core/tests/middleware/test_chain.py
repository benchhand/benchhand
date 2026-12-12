# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The chain core of spec 011 (FR-020, FR-021, FR-024, FR-025, FR-028, FR-029, FR-063): recording steps show
the fixed order, the end of the inbound pass on a refusal or a cache answer, the cut's call site, who sees the
arguments, and the order of added findings."""

from __future__ import annotations

import subprocess
import sys
from pathlib import Path

import pytest
from benchhand_contracts.models.envelope.envelope_schema import EnvelopeStatus
from benchhand_contracts.models.tool.descriptor_schema import (
    Access,
    BenchhandToolDescriptorProvisional,
    ExecutionMode,
    StageGateClass,
    ToolAnnotations,
)
from benchhand_core.envelope import refresh_guidance
from benchhand_core.middleware import (
    BoundTool,
    CallContext,
    CallState,
    Chain,
    ChainSlots,
    Envelope,
    JsonObject,
    RefusedArgument,
    Surface,
    findings,
)
from benchhand_core.middleware.chain import ChainSteps
from benchhand_core.middleware.provenance import without_stamp
from benchhand_core.middleware.step import NO_PROVIDER_RAN
from benchhand_core.record.finding import Finding, Severity

from .conftest import encoded, no_argument_schemas
from .recording import (
    VALIDATED,
    Log,
    Recorders,
    RecordingValidation,
    recorders,
    recording_steps,
    spy_on_cut,
    spy_on_refresh,
)

TOOL = "example.tool"
SEED = "seed-7f3a"
RAW: JsonObject = {"value": SEED}
INBOUND = ["validation.check", "policy.inbound", "audit.inbound", "provenance.inbound", "cache.inbound"]
INBOUND += ["telemetry.inbound"]
OUTBOUND_BEFORE_CUT = ["telemetry.outbound", "cache.outbound", "provenance.outbound"]
OUTBOUND_AFTER_CUT = ["audit.outbound", "policy.outbound", "validation.outbound"]
COMMIT = ["audit.commit", "cache.commit", "telemetry.commit"]


def descriptor() -> BenchhandToolDescriptorProvisional:
    return BenchhandToolDescriptorProvisional(
        name=TOOL,
        title="Example",
        description="An example tool.",
        access=Access.read,
        stage_gate_class=StageGateClass.none,
        execution_mode=ExecutionMode.sync,
        phase=2,
        annotations=ToolAnnotations(read_only=True, destructive=False, idempotent=True, open_world=False),
    )


def context(surface: Surface = Surface.mcp) -> CallContext:
    return CallContext(
        project_root=None, session_id="session", call_id="call", benchhand_version="0.0.0", surface=surface
    )


def finding(code: str, severity: Severity) -> Finding:
    return Finding(code=code, severity=severity, path="benchhand.toml", message=code)


def envelope(status: EnvelopeStatus = EnvelopeStatus.ok, *found: Finding) -> Envelope:
    return Envelope(
        status=status, warm=True, warm_reason=NO_PROVIDER_RAN, findings=list(found), next_actions=[]
    )


def recording_chain(log: Log, steps: ChainSteps) -> Chain:
    def body(call: CallState) -> Envelope:
        log.record("body", call)
        return envelope()

    return Chain._with_steps({TOOL: BoundTool(descriptor(), body)}, steps)


@pytest.fixture
def cut_log(monkeypatch: pytest.MonkeyPatch) -> Log:
    """A log that also records each call of the cut."""
    return spy_on_cut(Log(), monkeypatch)


def test_steps_act_inbound_in_order_outbound_in_reverse_then_commit(cut_log: Log) -> None:
    chain = recording_chain(cut_log, recording_steps(cut_log))

    result = chain.call(TOOL, encoded(RAW), context())

    assert cut_log.events == [*INBOUND, "body", *OUTBOUND_BEFORE_CUT, "cut", *OUTBOUND_AFTER_CUT, *COMMIT]
    assert result == envelope()


@pytest.mark.parametrize("surface", [Surface.debug, Surface.cli])
def test_only_the_mcp_surface_is_cut(cut_log: Log, surface: Surface) -> None:
    recording_chain(cut_log, recording_steps(cut_log)).call(TOOL, encoded(RAW), context(surface))

    assert cut_log.events == [*INBOUND, "body", *OUTBOUND_BEFORE_CUT, *OUTBOUND_AFTER_CUT, *COMMIT]


def test_a_refusal_ends_the_inbound_pass_and_every_step_acts_outbound(cut_log: Log) -> None:
    refusal = envelope(EnvelopeStatus.error, finding("example.refused", Severity.error))
    chain = recording_chain(cut_log, recording_steps(cut_log, {"policy": refusal}))

    result = chain.call(TOOL, encoded(RAW), context())

    assert cut_log.events == [
        "validation.check",
        "policy.inbound",
        *OUTBOUND_BEFORE_CUT,
        "cut",
        *OUTBOUND_AFTER_CUT,
        *COMMIT,
    ]
    assert result == refresh_guidance(refusal)


def test_a_cache_answer_ends_the_inbound_pass_and_every_step_acts_outbound(cut_log: Log) -> None:
    answer = envelope(EnvelopeStatus.ok, finding("example.cached", Severity.info))
    chain = recording_chain(cut_log, recording_steps(cut_log, {"cache": answer}))

    result = chain.call(TOOL, encoded(RAW), context())

    assert cut_log.events == [*INBOUND[:-1], *OUTBOUND_BEFORE_CUT, "cut", *OUTBOUND_AFTER_CUT, *COMMIT]
    assert result == refresh_guidance(answer)


def test_only_validation_sees_the_raw_arguments() -> None:
    log = Log()
    steps = recorders(log)
    recording_chain(log, steps.steps()).call(TOOL, encoded(RAW), context())

    assert steps.validation.raw_seen == [RAW]
    later = [event for event in log.events if event != "validation.check"]
    assert "body" in later
    for event in later:
        arguments, refusal, state = log.seen[event]
        assert (arguments, refusal) == (VALIDATED, None), event
        assert SEED not in state, event


def test_after_a_validation_refusal_later_steps_see_only_codes_and_pointers() -> None:
    log = Log()
    refused = (RefusedArgument(findings.VALIDATION_ARGUMENT_INVALID, "/value"),)
    refusal = envelope(EnvelopeStatus.error, finding(findings.VALIDATION_ARGUMENT_INVALID, Severity.error))
    steps = recorders(log)
    steps.validation = RecordingValidation(log, "validation", refusal, refusal=refused)

    recording_chain(log, steps.steps()).call(TOOL, encoded(RAW), context())

    later = [event for event in log.events if event != "validation.check"]
    assert later == [*OUTBOUND_BEFORE_CUT, *OUTBOUND_AFTER_CUT, *COMMIT]
    for event in later:
        arguments, seen_refusal, state = log.seen[event]
        assert (arguments, seen_refusal) == (None, refused), event
        assert SEED not in state, event


def test_added_findings_keep_the_present_order_errors_before_the_cut_and_append_after_it() -> None:
    log = Log()
    steps = recorders(log).later
    steps["telemetry"].adds["outbound"] = [finding("t.warning", Severity.warning)]
    steps["provenance"].adds["outbound"] = [
        finding("p.info", Severity.info),
        finding("p.error", Severity.error),
    ]
    steps["audit"].adds["commit"] = [finding("a.warning", Severity.warning)]
    steps["policy"].adds["outbound"] = [finding("o.error", Severity.error)]
    validation = RecordingValidation(log, "validation")

    def body(call: CallState) -> Envelope:
        return envelope(
            EnvelopeStatus.ok, finding("b.warning", Severity.warning), finding("b.info", Severity.info)
        )

    chain = Chain._with_steps({TOOL: BoundTool(descriptor(), body)}, Recorders(validation, steps).steps())
    result = chain.call(TOOL, encoded(RAW), context())

    codes = [item.code for item in result.findings]
    # The cut call site orders by severity (spec 008 FR-008) with the producer's order kept within one.
    before_cut = ["p.error", "b.warning", "t.warning", "b.info", "p.info"]
    assert codes == [*before_cut, "o.error", "a.warning"]


def refresh_log(monkeypatch: pytest.MonkeyPatch) -> Log:
    return spy_on_refresh(Log(), monkeypatch)


def test_the_cli_surface_refreshes_guidance_once_after_provenance_and_before_audit(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    log = refresh_log(monkeypatch)

    recording_chain(log, recording_steps(log)).call(TOOL, encoded(RAW), context(Surface.cli))

    assert log.events == [*INBOUND, "body", *OUTBOUND_BEFORE_CUT, "refresh", *OUTBOUND_AFTER_CUT, *COMMIT]


@pytest.mark.parametrize("surface", [Surface.mcp, Surface.debug])
def test_the_chain_refreshes_guidance_on_no_other_surface(
    monkeypatch: pytest.MonkeyPatch, surface: Surface
) -> None:
    log = refresh_log(monkeypatch)

    recording_chain(log, recording_steps(log)).call(TOOL, encoded(RAW), context(surface))

    assert "refresh" not in log.events


def test_on_cli_a_finding_added_after_the_refresh_follows_those_present_and_validation_errors_go_first() -> (
    None
):
    log = Log()
    steps = recorders(log)
    steps.later["provenance"].adds["outbound"] = [finding("p.error", Severity.error)]
    steps.later["audit"].adds["outbound"] = [finding("a.warning", Severity.warning)]
    steps.later["policy"].adds["outbound"] = [finding("o.info", Severity.info)]
    steps.validation = RecordingValidation(
        log, "validation", adds={"outbound": [finding("v.error", Severity.error)]}
    )

    def body(call: CallState) -> Envelope:
        return envelope(EnvelopeStatus.ok, finding("b.info", Severity.info))

    chain = Chain._with_steps({TOOL: BoundTool(descriptor(), body)}, steps.steps())
    result = chain.call(TOOL, encoded(RAW), context(Surface.cli))

    # The refresh sorted the findings present, the error first. The warning audit adds after it follows the
    # information finding present, and only outbound validation's error goes before them all.
    assert [item.code for item in result.findings] == ["v.error", "p.error", "b.info", "a.warning", "o.info"]


def test_the_debug_surface_orders_findings_through_the_builder_with_no_refresh(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    log = refresh_log(monkeypatch)
    steps = recorders(log)
    steps.later["telemetry"].adds["outbound"] = [finding("t.warning", Severity.warning)]
    steps.later["provenance"].adds["outbound"] = [finding("p.error", Severity.error)]

    def body(call: CallState) -> Envelope:
        return envelope(EnvelopeStatus.ok, finding("b.info", Severity.info))

    chain = Chain._with_steps({TOOL: BoundTool(descriptor(), body)}, steps.steps())
    result = chain.call(TOOL, encoded(RAW), context(Surface.debug))

    assert [item.code for item in result.findings] == ["p.error", "t.warning", "b.info"]
    assert "refresh" not in log.events


def test_empty_slots_pass_the_call_through_to_the_body_and_add_nothing() -> None:
    seen: list[JsonObject | None] = []
    result_of_body = envelope(EnvelopeStatus.ok, finding("b.info", Severity.info))
    slots = ChainSlots()

    def body(call: CallState) -> Envelope:
        seen.append(call.arguments)
        return result_of_body

    result = Chain(
        {TOOL: BoundTool(descriptor(), body)}, slots, schemas={TOOL: no_argument_schemas(TOOL)}
    ).call(TOOL, encoded({}), context())

    assert (slots.cache, slots.telemetry) == (None, None)
    # The stamp is the provenance step's, not a slot's; the empty slots add nothing beside it.
    assert result.provenance is not None
    assert without_stamp(result).model_dump() == refresh_guidance(result_of_body).model_dump()
    assert seen == [{}]


def test_every_step_and_the_body_see_the_context_the_edge_built(tmp_path: Path) -> None:
    log = Log()
    built = CallContext(
        project_root=tmp_path / "project",
        session_id="session-1",
        call_id="call-1",
        benchhand_version="1.2.3",
        surface=Surface.cli,
        user_config_root=tmp_path / "config",
        package_root=tmp_path / "package",
        provider_root=tmp_path / "provider",
    )

    recording_chain(log, recording_steps(log)).call(TOOL, encoded(RAW), built)

    assert set(log.contexts) == {*INBOUND, "body", *OUTBOUND_BEFORE_CUT, *OUTBOUND_AFTER_CUT, *COMMIT}
    for event, seen in log.contexts.items():
        values = (seen.project_root, seen.session_id, seen.call_id, seen.benchhand_version, seen.surface)
        roots = (seen.user_config_root, seen.package_root, seen.provider_root)
        assert values == (tmp_path / "project", "session-1", "call-1", "1.2.3", Surface.cli), event
        assert roots == (tmp_path / "config", tmp_path / "package", tmp_path / "provider"), event


def test_every_chain_code_matches_the_finding_code_pattern() -> None:
    codes = [
        findings.DISPATCH_UNKNOWN_TOOL,
        findings.DISPATCH_ADMIN_REFUSED,
        findings.VALIDATION_ARGUMENT_INVALID,
        findings.VALIDATION_ARGUMENT_NOT_JSON,
        findings.VALIDATION_ARGUMENTS_TOO_LARGE,
        findings.VALIDATION_RESULT_INVALID,
        findings.RESULT_OVER_BOUND,
        findings.PROVENANCE_INPUT_OUTSIDE_ROOTS,
        findings.POLICY_STAGE_UNKNOWN,
        findings.AUDIT_NOT_WRITTEN,
        findings.PROVENANCE_NOT_STAMPED,
        findings.VALIDATION_FAILED,
        findings.POLICY_FAILED,
        findings.AUDIT_FAILED,
        findings.PROVENANCE_FAILED,
        findings.CACHE_FAILED,
        findings.TELEMETRY_FAILED,
    ]

    assert len(set(codes)) == len(codes)
    for code in codes:
        Finding(code=code, severity=Severity.info, path="benchhand.toml", message="m")


def test_the_middleware_imports_neither_the_mcp_sdk_nor_typer() -> None:
    probe = (
        "import sys, benchhand_core.middleware\n"
        "print(sorted(m for m in sys.modules if m.split('.')[0] in {'mcp', 'typer'}))"
    )
    loaded = subprocess.run([sys.executable, "-c", probe], capture_output=True, text=True, check=True)

    assert loaded.stdout.strip() == "[]"
