# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""Chain failure isolation (spec 011, FR-031 to FR-034, FR-061, SC-007; quickstart.md scenario 9).

Each row of FR-061's table is made to fail on each kind of call in its "Reached on" column, through stand-in
steps that raise with a seeded value in the exception message. Every case checks the Body column and that the
envelope carries neither a traceback nor the exception's message, the behaviour of the prototype's "refuses the
part with a named finding and no traceback" (``reference/skills/cad-model/tests/test_cad_model.py:2859``)."""

from __future__ import annotations

import json
import os
import threading
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path

import platformdirs
import pytest
from benchhand_contracts.models.envelope.envelope_schema import EnvelopeNextAction, EnvelopeStatus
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
    Envelope,
    InputOutsideRoots,
    JsonObject,
    Surface,
)
from benchhand_core.middleware import findings as codes
from benchhand_core.middleware.chain import ChainSteps
from benchhand_core.middleware.chain_log import CHAIN_LOG
from benchhand_core.middleware.step import NO_PROVIDER_RAN
from benchhand_core.providers.residency import ProviderUse
from benchhand_core.record.finding import Finding, Severity
from pydantic import BaseModel

from .conftest import assert_findings_match_contract, encoded

TOOL = "example.tool"
SEED = "seed-5c1e"
RAW: JsonObject = {"value": "argument"}
STAMP = "stand-in stamp"
KINDS = ["body", "refused", "cached"]
"""The kinds of call an outbound or commit row is reached on: a body that ran, a refused call, a cache answer."""


class StepBroke(RuntimeError):
    """What a stand-in step raises, with the seed in its message."""


def descriptor() -> ToolDescriptor:
    return ToolDescriptor(
        name=TOOL,
        title="Example",
        description="An example tool.",
        access=Access.read,
        stage_gate_class=StageGateClass.none,
        execution_mode=ExecutionMode.sync,
        phase=2,
        annotations=ToolAnnotations(read_only=True, destructive=False, idempotent=True, open_world=False),
    )


def context(project_root: Path | None) -> CallContext:
    return CallContext(
        project_root=project_root,
        session_id="session",
        call_id="call",
        benchhand_version="0.0.0",
        surface=Surface.mcp,
    )


REFUSAL = Envelope(
    status=EnvelopeStatus.refused,
    warm=True,
    warm_reason=NO_PROVIDER_RAN,
    reason="Out of stage.",
    findings=[Finding(code="example.refused", severity=Severity.error, path="benchhand.toml", message="m")],
    next_actions=[EnvelopeNextAction(tool="flow.guide", reason="See what comes first.", needs_user=False)],
)
CACHE_ANSWER = Envelope(
    status=EnvelopeStatus.ok,
    warm=True,
    warm_reason=NO_PROVIDER_RAN,
    payload={"value": "cached"},
    findings=[],
    next_actions=[],
)
BODY_RESULT = Envelope(
    status=EnvelopeStatus.ok,
    warm=True,
    warm_reason=NO_PROVIDER_RAN,
    payload={"value": "from the body"},
    findings=[],
    next_actions=[],
)


@dataclass
class StandIn:
    """A step that acts like the real one in what a test can see, and raises on the pass ``fails_on``."""

    name: str
    fails_on: str | None = None
    answer: Envelope | None = None

    def _fail(self, chain_pass: str) -> None:
        if self.fails_on == chain_pass:
            raise StepBroke(f"{self.name} broke on {SEED}")

    def inbound(self, call: CallState) -> Envelope | None:
        self._fail("inbound")
        return self.answer

    def outbound(self, call: CallState) -> None:
        self._fail("outbound")

    def commit(self, call: CallState) -> None:
        self._fail("commit")


@dataclass
class StandInValidation(StandIn):
    def check(self, raw: JsonObject, call: CallState) -> Envelope | None:
        call.arguments = raw
        self._fail("inbound")
        return None


@dataclass
class StandInProvenance(StandIn):
    """Stamps the envelope's warm reason, standing in for the stamp, before it can fail, so a failure must undo it."""

    def outbound(self, call: CallState) -> None:
        assert call.envelope is not None
        call.envelope = call.envelope.model_copy(update={"warm_reason": STAMP})
        self._fail("outbound")


@dataclass
class StandInCache(StandIn):
    """Stores each result it didn't answer; a failing store stores nothing."""

    stored: list[Envelope] = field(default_factory=list)

    def outbound(self, call: CallState) -> None:
        self._fail("outbound")
        if self.answer is None and call.envelope is not None:
            self.stored.append(call.envelope)


@dataclass
class StandInAudit(StandIn):
    written: list[EnvelopeStatus] = field(default_factory=list)

    def commit(self, call: CallState) -> None:
        self._fail("commit")
        assert call.envelope is not None
        self.written.append(call.envelope.status)


@dataclass
class StandInTelemetry(StandIn):
    """Changes the envelope before it can fail, so a failure must undo the change."""

    def _touch_then_fail(self, call: CallState, chain_pass: str) -> None:
        if self.fails_on == chain_pass:
            call.add_finding(Finding(code="standin.telemetry", severity=Severity.info, path="x", message="m"))
            assert call.envelope is not None
            call.envelope = call.envelope.model_copy(update={"warm_reason": "telemetry"})
        self._fail(chain_pass)

    def outbound(self, call: CallState) -> None:
        self._touch_then_fail(call, "outbound")

    def commit(self, call: CallState) -> None:
        self._touch_then_fail(call, "commit")


@dataclass
class Scenario:
    """One call through stand-in steps: which step fails on which pass, and what kind of call it is."""

    kind: str = "body"
    failing: str | None = None
    fails_on: str | None = None
    body_runs: int = 0
    steps: ChainSteps = field(init=False)

    def __post_init__(self) -> None:
        def fails(name: str) -> str | None:
            return self.fails_on if name == self.failing else None

        self.steps = ChainSteps(
            validation=StandInValidation("validation", fails("validation")),
            policy=StandIn("policy", fails("policy"), REFUSAL if self.kind == "refused" else None),
            audit=StandInAudit("audit", fails("audit")),
            provenance=StandInProvenance("provenance", fails("provenance")),
            cache=StandInCache("cache", fails("cache"), CACHE_ANSWER if self.kind == "cached" else None),
            telemetry=StandInTelemetry("telemetry", fails("telemetry")),
        )

    def body(self, call: CallState) -> Envelope:
        self.body_runs += 1
        return BODY_RESULT

    def call(self, project_root: Path | None) -> Envelope:
        return call_with_body(self, self.body, project_root)

    def cache(self) -> StandInCache:
        assert isinstance(self.steps.cache, StandInCache)
        return self.steps.cache

    def audit(self) -> StandInAudit:
        assert isinstance(self.steps.audit, StandInAudit)
        return self.steps.audit


def call_with_body(
    scenario: Scenario, body: Callable[[CallState], Envelope], project_root: Path | None = None
) -> Envelope:
    """One call through the scenario's steps to ``body``, on a fresh copy of the arguments."""
    chain = Chain._with_steps({TOOL: BoundTool(descriptor(), body)}, scenario.steps)
    return chain.call(TOOL, encoded(RAW), context(project_root))


def mutate_then_raise(mutate: Callable[[CallState], None]) -> Callable[[CallState], None]:
    """A step pass that changes the call in place, then raises."""

    def act(call: CallState) -> None:
        mutate(call)
        raise StepBroke(f"broke on {SEED}")

    return act


def fresh_body_result(*found: Finding) -> Envelope:
    return Envelope(
        status=EnvelopeStatus.ok,
        warm=True,
        warm_reason=NO_PROVIDER_RAN,
        payload={"value": "from the body"},
        findings=list(found),
        next_actions=[],
    )


def baseline(kind: str, tmp_path: Path) -> Envelope:
    """The envelope of the same kind of call with no step failing."""
    return Scenario(kind).call(tmp_path / "baseline")


AFTER_CUT = ("policy", "audit")
"""The steps whose outbound or commit pass comes after the cut, so the warning they add is appended."""


def without_guidance(result: Envelope) -> Envelope:
    """``result`` with no guidance, which the cut call site re-derives from the findings present at the cut."""
    return result.model_copy(update={"guidance": None})


def without_warning(result: Envelope, code: str) -> Envelope:
    """``result`` with no guidance and none of the findings coded ``code``, in the order the rest came."""
    kept = [item for item in result.findings if item.code != code]
    return without_guidance(result.model_copy(update={"findings": kept}))


def chain_log_lines(project_root: Path) -> list[dict[str, str]]:
    path = project_root / CHAIN_LOG
    if not path.exists():
        return []
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines()]


def assert_named_and_no_traceback(result: Envelope, step: str) -> None:
    """No traceback and no exception message in the envelope; each chain finding's code names the step, and every
    finding matches the finding contract."""
    sent = result.model_dump_json()
    assert "Traceback" not in sent
    assert SEED not in sent
    assert_findings_match_contract(result.findings)
    for added in result.findings:
        if added.code.startswith("chain."):
            assert added.code.startswith(f"chain.{step}."), added.code
            assert added.subject == f"chain.{step}"


def chain_codes(result: Envelope) -> list[tuple[str, Severity]]:
    return [(item.code, item.severity) for item in result.findings if item.code.startswith("chain.")]


# Inbound: 6 cases, one for each row, on the kind of call that reaches it.


@pytest.mark.parametrize(
    ("step", "code"), [("validation", codes.VALIDATION_FAILED), ("policy", codes.POLICY_FAILED)]
)
def test_an_inbound_validation_or_policy_failure_stops_the_body_with_error(
    tmp_path: Path, step: str, code: str
) -> None:
    scenario = Scenario(failing=step, fails_on="inbound")

    result = scenario.call(tmp_path)

    assert scenario.body_runs == 0
    assert result.status is EnvelopeStatus.error
    assert result.payload is None
    assert chain_codes(result) == [(code, Severity.error)]
    assert_named_and_no_traceback(result, step)
    assert scenario.audit().written == [EnvelopeStatus.error]


@pytest.mark.parametrize(
    ("step", "code"),
    [
        ("audit", codes.AUDIT_NOT_WRITTEN),
        ("provenance", codes.PROVENANCE_NOT_STAMPED),
        ("cache", codes.CACHE_FAILED),
    ],
)
def test_an_inbound_audit_provenance_or_cache_failure_runs_the_body_and_warns(
    tmp_path: Path, step: str, code: str
) -> None:
    scenario = Scenario(failing=step, fails_on="inbound")

    result = scenario.call(tmp_path)

    assert scenario.body_runs == 1
    expected = baseline("body", tmp_path)
    if step == "provenance":
        assert expected.warm_reason == STAMP
        expected = expected.model_copy(update={"warm_reason": NO_PROVIDER_RAN})
    assert without_warning(result, code).model_dump() == without_guidance(expected).model_dump()
    assert chain_codes(result) == [(code, Severity.warning)]
    assert_named_and_no_traceback(result, step)
    if step == "cache":
        assert scenario.cache().stored == [], "the cache acts in no later pass of the call"


def test_an_inbound_telemetry_failure_on_a_cache_miss_leaves_the_envelope_unchanged(tmp_path: Path) -> None:
    scenario = Scenario(failing="telemetry", fails_on="inbound")

    result = scenario.call(tmp_path)

    assert scenario.body_runs == 1
    assert result == baseline("body", tmp_path)
    assert_telemetry_line(tmp_path, "inbound")


# Outbound and commit: 24 cases, 8 step passes on each of the 3 kinds of call.


def body_runs_for(kind: str) -> int:
    return 1 if kind == "body" else 0


@pytest.mark.parametrize("kind", ["body", "cached"])
def test_a_withheld_payload_is_left_off_the_wire_never_sent_as_null(tmp_path: Path, kind: str) -> None:
    """PR #32 review (bhn-6t0): the schema-backed envelope keeps explicit keys, so a null payload is refused."""
    scenario = Scenario(kind, "validation", "outbound")

    result = scenario.call(tmp_path)

    assert "payload" not in result.to_wire()
    assert '"payload"' not in result.to_wire_json()


@pytest.mark.parametrize("kind", KINDS)
def test_an_outbound_validation_failure_keeps_the_status_and_withholds_the_payload(
    tmp_path: Path, kind: str
) -> None:
    scenario = Scenario(kind, "validation", "outbound")

    result = scenario.call(tmp_path)

    assert scenario.body_runs == body_runs_for(kind)
    expected = baseline(kind, tmp_path)
    assert result.status is expected.status
    assert result.payload is None
    assert [item for item in result.findings if item.code != codes.VALIDATION_FAILED] == expected.findings
    assert chain_codes(result) == [(codes.VALIDATION_FAILED, Severity.error)]
    message = next(item.message for item in result.findings if item.code == codes.VALIDATION_FAILED)
    assert ("the tool ran" if kind == "body" else "the tool did not run") in message
    assert_named_and_no_traceback(result, "validation")


@pytest.mark.parametrize("kind", KINDS)
@pytest.mark.parametrize(
    ("step", "chain_pass", "code"),
    [
        ("policy", "outbound", codes.POLICY_FAILED),
        ("audit", "outbound", codes.AUDIT_NOT_WRITTEN),
        ("audit", "commit", codes.AUDIT_NOT_WRITTEN),
        ("provenance", "outbound", codes.PROVENANCE_NOT_STAMPED),
        ("cache", "outbound", codes.CACHE_FAILED),
    ],
)
def test_an_outbound_or_commit_failure_keeps_the_outcome_and_warns_after_its_findings(
    tmp_path: Path, kind: str, step: str, chain_pass: str, code: str
) -> None:
    scenario = Scenario(kind, step, chain_pass)

    result = scenario.call(tmp_path)

    assert scenario.body_runs == body_runs_for(kind)
    expected = baseline(kind, tmp_path)
    if step == "provenance":
        expected = expected.model_copy(update={"warm_reason": NO_PROVIDER_RAN})
    warnings = [item for item in result.findings if item.code == code]
    assert [(item.code, item.severity) for item in warnings] == [(code, Severity.warning)]
    assert without_warning(result, code).model_dump() == without_guidance(expected).model_dump()
    if step in AFTER_CUT:
        assert result.findings[-1] == warnings[0], "a step after the cut appends its warning"
        assert result.guidance == expected.guidance, "a warning added after the cut leaves the guidance alone"
    assert result.status is expected.status
    assert_named_and_no_traceback(result, step)
    if step == "cache":
        assert scenario.cache().stored == []
    if step == "audit":
        assert scenario.audit().written == []


@pytest.mark.parametrize("kind", KINDS)
@pytest.mark.parametrize("chain_pass", ["outbound", "commit"])
def test_a_telemetry_failure_leaves_the_envelope_unchanged_and_writes_a_chain_log_line(
    tmp_path: Path, kind: str, chain_pass: str
) -> None:
    scenario = Scenario(kind, "telemetry", chain_pass)

    result = scenario.call(tmp_path)

    assert scenario.body_runs == body_runs_for(kind)
    assert result == baseline(kind, tmp_path)
    assert_telemetry_line(tmp_path, chain_pass)


def assert_telemetry_line(project_root: Path, chain_pass: str) -> None:
    lines = chain_log_lines(project_root)
    assert [(line["code"], line["where"], line["error"]) for line in lines] == [
        (codes.TELEMETRY_FAILED, f"telemetry.{chain_pass}", "StepBroke")
    ]
    assert (lines[0]["tool"], lines[0]["call_id"], lines[0]["session_id"]) == (TOOL, "call", "session")
    assert SEED not in (project_root / CHAIN_LOG).read_text(encoding="utf-8")


# The rules around the table.


def test_a_step_that_fails_inbound_acts_in_no_later_pass_so_audit_never_writes() -> None:
    scenario = Scenario(failing="audit", fails_on="inbound")

    result = scenario.call(None)

    assert scenario.audit().written == []
    assert [item.code for item in result.findings] == [codes.AUDIT_NOT_WRITTEN]
    assert_findings_match_contract(result.findings)


def test_a_successful_audit_write_is_not_reported_as_failed_when_a_later_step_fails(tmp_path: Path) -> None:
    scenario = Scenario(failing="telemetry", fails_on="commit")

    result = scenario.call(tmp_path)

    assert scenario.audit().written == [EnvelopeStatus.ok]
    assert result.status is EnvelopeStatus.ok
    assert chain_codes(result) == []


def test_a_step_that_removes_the_envelope_fails_and_the_envelope_stays(tmp_path: Path) -> None:
    scenario = Scenario()

    def remove(call: CallState) -> None:
        call.envelope = None

    scenario.steps.provenance.outbound = remove  # type: ignore[method-assign]
    result = scenario.call(tmp_path)

    assert result.payload == BODY_RESULT.payload
    assert chain_codes(result) == [(codes.PROVENANCE_NOT_STAMPED, Severity.warning)]


def test_a_failed_chain_log_write_is_dropped_and_the_call_still_returns(tmp_path: Path) -> None:
    (tmp_path / ".benchhand").mkdir()
    (tmp_path / ".benchhand" / "logs").write_text("a file where the logs folder goes", encoding="utf-8")
    scenario = Scenario(failing="telemetry", fails_on="outbound")

    result = scenario.call(tmp_path)

    assert result == baseline("body", tmp_path)


@pytest.mark.skipif(not hasattr(os, "mkfifo"), reason="needs FIFOs")
def test_a_fifo_in_the_chain_logs_place_receives_nothing_and_the_call_still_returns(tmp_path: Path) -> None:
    logs = tmp_path / ".benchhand" / "logs"
    logs.mkdir(parents=True)
    os.mkfifo(logs / "chain.log")
    reader = os.open(logs / "chain.log", os.O_RDONLY | os.O_NONBLOCK)  # a reader, so the log's open succeeds
    results: list[Envelope] = []
    call = threading.Thread(
        target=lambda: results.append(Scenario(failing="telemetry", fails_on="outbound").call(tmp_path))
    )
    try:
        call.start()
        call.join(timeout=5)  # a call that waits on the pipe fails the test instead of hanging it
        assert not call.is_alive()
        assert os.read(reader, 4096) == b""  # no writer is left and nothing was written
    finally:
        os.close(reader)
    assert results == [baseline("body", tmp_path)]


def test_a_call_with_no_project_writes_its_chain_log_line_under_the_user_state_folder(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # The autouse fixture points HOME and XDG_STATE_HOME at a folder of this test's own.
    monkeypatch.chdir(tmp_path)
    scenario = Scenario(failing="telemetry", fails_on="outbound")

    result = scenario.call(None)

    assert result == Scenario().call(None)
    assert list(tmp_path.iterdir()) == []
    [line] = (platformdirs.user_state_path("benchhand") / "logs" / "chain.log").read_text().splitlines()
    assert json.loads(line)["code"] == codes.TELEMETRY_FAILED


# A step that changes the call in place and then raises leaves no change behind (PR #10 review).


def test_arguments_a_failing_step_changed_in_place_are_restored() -> None:
    scenario = Scenario()
    seen: list[JsonObject | None] = []

    def change(call: CallState) -> None:
        assert call.arguments is not None
        call.arguments["value"] = "changed"

    def body(call: CallState) -> Envelope:
        seen.append(call.arguments)
        return fresh_body_result()

    scenario.steps.audit.inbound = mutate_then_raise(change)  # type: ignore[method-assign]
    call_with_body(scenario, body)

    assert seen == [RAW]


def test_an_envelope_a_failing_step_changed_in_place_is_restored() -> None:
    scenario = Scenario()
    kept = Finding(code="example.kept", severity=Severity.info, path="benchhand.toml", message="m")

    def change(call: CallState) -> None:
        assert call.envelope is not None
        payload = call.envelope.payload
        assert isinstance(payload, dict)
        payload["value"] = "changed"
        call.envelope.findings.clear()

    scenario.steps.provenance.outbound = mutate_then_raise(change)  # type: ignore[method-assign]
    result = call_with_body(scenario, lambda call: fresh_body_result(kept))

    assert result.payload == {"value": "from the body"}
    assert [item.code for item in result.findings] == [codes.PROVENANCE_NOT_STAMPED, "example.kept"]


def test_a_report_a_failing_step_changed_in_place_is_restored() -> None:
    scenario = Scenario()
    seen: list[tuple[int, int]] = []

    def change(call: CallState) -> None:
        call.report.refusals.append(note("example.refused", Severity.error))

    def body(call: CallState) -> Envelope:
        seen.append((len(call.report.inputs), len(call.report.refusals)))
        return fresh_body_result()

    scenario.steps.audit.inbound = mutate_then_raise(change)  # type: ignore[method-assign]
    call_with_body(scenario, body)

    assert seen == [(0, 0)]


def test_a_descriptor_a_failing_step_changed_in_place_is_restored() -> None:
    scenario = Scenario()
    seen: list[str] = []

    def change(call: CallState) -> None:
        assert call.descriptor is not None
        call.descriptor.title = "changed"

    def body(call: CallState) -> Envelope:
        assert call.descriptor is not None
        seen.append(call.descriptor.title)
        return fresh_body_result()

    scenario.steps.audit.inbound = mutate_then_raise(change)  # type: ignore[method-assign]
    call_with_body(scenario, body)

    assert seen == [descriptor().title]


class CountedArguments(dict[str, str]):
    """Arguments that count each deep copy of themselves, so a test sees how often the chain copies them."""

    copies = 0

    def __deepcopy__(self, memo: dict[int, object]) -> CountedArguments:
        type(self).copies += 1
        return CountedArguments(self)


def test_the_arguments_are_copied_once_per_call_not_once_per_step() -> None:
    """bhn-gs4g4: the chain's snapshot before each step once copied the arguments, 16 times a call."""
    CountedArguments.copies = 0
    scenario = Scenario()

    def check(raw: JsonObject, call: CallState) -> None:
        call.arguments = CountedArguments(value="argument")

    scenario.steps.validation.check = check  # type: ignore[attr-defined,method-assign]
    result = call_with_body(scenario, lambda call: fresh_body_result())

    assert result.status is EnvelopeStatus.ok
    assert CountedArguments.copies == 1


def test_arguments_two_failing_steps_and_a_failing_body_changed_in_place_are_each_restored() -> None:
    scenario = Scenario()
    seen: list[tuple[str, JsonObject | None]] = []

    def change(call: CallState) -> None:
        assert call.arguments is not None
        call.arguments["value"] = "changed"

    def body(call: CallState) -> Envelope:
        seen.append(("body", dict(call.arguments or {})))
        change(call)
        raise StepBroke(f"body broke on {SEED}")

    def telemetry_commit(call: CallState) -> None:
        seen.append(("after the body", dict(call.arguments or {})))

    scenario.steps.audit.inbound = mutate_then_raise(change)  # type: ignore[method-assign]
    scenario.steps.provenance.inbound = mutate_then_raise(change)  # type: ignore[method-assign]
    scenario.steps.telemetry.commit = telemetry_commit  # type: ignore[method-assign]
    call_with_body(scenario, body)

    assert seen == [("body", RAW), ("after the body", RAW)]


def test_arguments_a_step_replaced_are_what_a_later_failing_step_is_restored_to() -> None:
    scenario = Scenario()
    seen: list[JsonObject | None] = []
    replacement: JsonObject = {"value": "replaced"}

    def replace(call: CallState) -> None:
        call.arguments = dict(replacement)

    def change(call: CallState) -> None:
        assert call.arguments is not None
        call.arguments["value"] = "changed"

    def body(call: CallState) -> Envelope:
        seen.append(call.arguments)
        return fresh_body_result()

    scenario.steps.policy.inbound = lambda call: replace(call)  # type: ignore[method-assign,assignment,return-value]
    scenario.steps.audit.inbound = mutate_then_raise(change)  # type: ignore[method-assign]
    call_with_body(scenario, body)

    assert seen == [replacement]


LISTED: JsonObject = {"points": ["p0", "p1", "p2"]}
"""Validated arguments that hold an ordered list, so a step can reverse it in place."""


class ListedInput(BaseModel):
    points: list[str]


def validated_as_listed(raw: JsonObject, call: CallState) -> None:
    """A validation stand-in that sets the arguments and the input model, as ``ContractValidation`` does."""
    call.arguments = json.loads(json.dumps(LISTED))
    call.input = ListedInput.model_validate(LISTED)


def reverse_arguments(call: CallState) -> None:
    assert call.arguments is not None
    points = call.arguments["points"]
    assert isinstance(points, list)
    points.reverse()


def reverse_input(call: CallState) -> None:
    assert isinstance(call.input, ListedInput)
    call.input.points.reverse()


@pytest.mark.parametrize("step", ["policy", "audit", "provenance", "cache", "telemetry"])
@pytest.mark.parametrize("change", [reverse_arguments, reverse_input], ids=["arguments", "input"])
def test_an_inbound_step_that_changes_the_validated_value_in_place_refuses_the_call(
    step: str, change: Callable[[CallState], None]
) -> None:
    """bhn-gs4g4, lead ruling on FR-067: the change is refused, not passed to the body, and nothing credits it."""
    scenario = Scenario()
    scenario.steps.validation.check = validated_as_listed  # type: ignore[attr-defined,method-assign]

    changing: StandIn = getattr(scenario.steps, step)
    changing.inbound = change  # type: ignore[method-assign,assignment]
    result = scenario.call(None)

    assert result.status is EnvelopeStatus.error
    assert [(item.code, item.subject) for item in result.findings] == [
        (codes.ARGUMENTS_CHANGED, f"chain.{step}")
    ]
    assert_findings_match_contract(result.findings)
    assert scenario.body_runs == 0
    assert EnvelopeStatus.ok not in [stored.status for stored in scenario.cache().stored]
    assert scenario.audit().written == [EnvelopeStatus.error]


@pytest.mark.parametrize("change", [reverse_arguments, reverse_input], ids=["arguments", "input"])
def test_a_change_the_body_or_an_outbound_step_makes_is_undone_before_the_later_steps(
    change: Callable[[CallState], None],
) -> None:
    """The stamp, the audit and the cache see the validated value, not the body's or a step's own edit."""
    scenario = Scenario()
    scenario.steps.validation.check = validated_as_listed  # type: ignore[attr-defined,method-assign]
    seen: list[tuple[str, JsonObject | None, BaseModel | None]] = []

    def record(name: str) -> Callable[[CallState], None]:
        def act(call: CallState) -> None:
            seen.append(
                (
                    name,
                    json.loads(json.dumps(call.arguments)),
                    call.input and call.input.model_copy(deep=True),
                )
            )
            change(call)

        return act

    def body(call: CallState) -> Envelope:
        change(call)
        return fresh_body_result()

    for name in ("telemetry", "cache", "provenance"):
        recording: StandIn = getattr(scenario.steps, name)
        recording.outbound = record(name)  # type: ignore[method-assign]
    scenario.steps.audit.commit = record("audit")  # type: ignore[method-assign]
    result = call_with_body(scenario, body)

    assert result.status is EnvelopeStatus.ok
    validated = ListedInput.model_validate(LISTED)
    assert seen == [(name, LISTED, validated) for name in ("telemetry", "cache", "provenance", "audit")]


def test_the_report_counts_its_inputs_and_gives_only_those_opened_after_a_count(tmp_path: Path) -> None:
    """A body that opens one more file reads back only that file's entry, never every entry of the call."""
    project = tmp_path / "project"
    project.mkdir()
    for name in ("a.txt", "b.txt", "c.txt"):
        (project / name).write_text(name, encoding="utf-8")
    seen: list[object] = []

    def body(call: CallState) -> Envelope:
        for name in ("a.txt", "b.txt"):
            call.report.open_input(project / name).close()
        before = call.report.input_count
        call.report.open_input(project / "c.txt").close()
        seen.append((before, call.report.input_count, call.report.inputs_from(before), call.report.inputs))
        return fresh_body_result()

    call_with_body(Scenario(), body, project)

    before, count, added, everything = seen[0]  # type: ignore[misc]
    assert (before, count) == (2, 3)
    assert added == everything[2:]
    assert [item.path for item in added] == ["c.txt"]


def test_the_report_keeps_its_own_copy_of_a_refused_inputs_finding(tmp_path: Path) -> None:
    project, outside = tmp_path / "project", tmp_path / "outside.txt"
    project.mkdir()
    outside.write_text("outside\n", encoding="utf-8")
    kept: list[str] = []

    def body(call: CallState) -> Envelope:
        with pytest.raises(InputOutsideRoots) as refused:
            call.report.open_input(outside)
        original = refused.value.finding.message
        refused.value.finding.message = "changed by the body"
        kept.extend([original, call.report.refusals[0].message])
        return fresh_body_result()

    call_with_body(Scenario(), body, project)

    assert kept[1] == kept[0]


def test_findings_a_failing_step_removed_from_the_added_list_are_restored() -> None:
    scenario = Scenario(failing="audit", fails_on="inbound")

    def change(call: CallState) -> None:
        call.added.clear()

    scenario.steps.provenance.inbound = mutate_then_raise(change)  # type: ignore[method-assign]
    result = scenario.call(None)

    assert [item.code for item in result.findings] == [codes.AUDIT_NOT_WRITTEN, codes.PROVENANCE_NOT_STAMPED]


def test_an_added_finding_a_failing_step_edited_in_place_is_restored() -> None:
    scenario = Scenario(failing="audit", fails_on="inbound")

    def change(call: CallState) -> None:
        call.added[0].message = f"edited with {SEED}"
        call.added[0].severity = Severity.info

    scenario.steps.provenance.inbound = mutate_then_raise(change)  # type: ignore[method-assign]
    result = scenario.call(None)
    unchanged = Scenario(failing="audit", fails_on="inbound").call(None)

    assert result.findings[0] == unchanged.findings[0]
    assert result.findings[0].severity is Severity.warning
    assert SEED not in result.model_dump_json()


# The chain owns what it works on: an object that crosses into or out of it is copied (PR #10 re-check).


def test_the_callers_arguments_stay_unchanged() -> None:
    scenario = Scenario()
    arguments: JsonObject = {"value": "argument", "nested": ["kept"]}

    def change(call: CallState) -> None:
        assert call.arguments is not None
        call.arguments["nested"].append("changed")

    scenario.steps.audit.inbound = mutate_then_raise(change)  # type: ignore[method-assign]
    chain = Chain._with_steps({TOOL: BoundTool(descriptor(), scenario.body)}, scenario.steps)
    chain.call(TOOL, encoded(arguments), context(None))

    assert arguments == {"value": "argument", "nested": ["kept"]}


def test_the_descriptor_in_the_registry_stays_unchanged() -> None:
    scenario = Scenario()
    registered = descriptor()

    def change(call: CallState) -> None:
        assert call.descriptor is not None
        call.descriptor.title = "changed"

    scenario.steps.audit.inbound = mutate_then_raise(change)  # type: ignore[method-assign]
    chain = Chain._with_steps({TOOL: BoundTool(registered, scenario.body)}, scenario.steps)
    chain.call(TOOL, encoded(RAW), context(None))

    assert registered == descriptor()


def test_the_envelope_the_body_returned_stays_unchanged() -> None:
    scenario = Scenario()
    kept = fresh_body_result()

    def change(call: CallState) -> None:
        assert call.envelope is not None
        assert isinstance(call.envelope.payload, dict)
        call.envelope.payload["value"] = "changed"

    scenario.steps.provenance.outbound = mutate_then_raise(change)  # type: ignore[method-assign]
    call_with_body(scenario, lambda call: kept)

    assert kept == fresh_body_result()


def test_a_cache_answer_stays_unchanged() -> None:
    scenario = Scenario("cached")
    stored = CACHE_ANSWER.model_copy(deep=True)

    def change(call: CallState) -> None:
        assert call.envelope is not None
        assert isinstance(call.envelope.payload, dict)
        call.envelope.payload["value"] = "changed"

    scenario.steps = scenario.steps._replace(cache=StandInCache("cache", answer=stored))
    scenario.steps.provenance.outbound = mutate_then_raise(change)  # type: ignore[method-assign]
    scenario.call(None)

    assert stored == CACHE_ANSWER


def test_a_finding_a_step_added_stays_unchanged() -> None:
    scenario = Scenario()
    added = note("example.added", Severity.warning)

    def add(call: CallState) -> None:
        call.add_finding(added)

    def change(call: CallState) -> None:
        call.added[0].message = "changed"

    scenario.steps.audit.inbound = add  # type: ignore[method-assign]
    scenario.steps.provenance.inbound = mutate_then_raise(change)  # type: ignore[method-assign]
    scenario.call(None)

    assert added == note("example.added", Severity.warning)


def test_the_returned_envelope_is_the_callers_own() -> None:
    scenario = Scenario()

    result = scenario.call(None)
    assert isinstance(result.payload, dict)
    result.payload["value"] = "changed by the caller"

    assert scenario.cache().stored == [fresh_body_result()]


# Where added findings go (FR-028, FR-061; PR #10 review).


def note(code: str, severity: Severity) -> Finding:
    return Finding(code=code, severity=severity, path="benchhand.toml", message="m")


def test_a_warning_on_a_refused_call_follows_all_the_refusals_findings(tmp_path: Path) -> None:
    refusal = REFUSAL.model_copy(
        update={"findings": [*REFUSAL.findings, note("example.hint", Severity.info)]}
    )
    scenario = Scenario("refused", "cache", "outbound")
    scenario.steps = scenario.steps._replace(policy=StandIn("policy", "outbound", refusal))

    result = scenario.call(tmp_path)

    assert result.status is EnvelopeStatus.refused
    assert [item.code for item in result.findings] == [
        "example.refused",
        codes.CACHE_FAILED,
        "example.hint",
        codes.POLICY_FAILED,
    ]


@dataclass
class StandInValidationRefusingResult(StandInValidation):
    """An outbound validation that finds the result invalid."""

    def outbound(self, call: CallState) -> None:
        call.add_finding(note(codes.VALIDATION_RESULT_INVALID, Severity.error))


@pytest.mark.parametrize("how", ["finds the result invalid", "fails"])
def test_outbound_validations_error_goes_first_and_the_rest_keep_their_order(
    tmp_path: Path, how: str
) -> None:
    scenario = Scenario("body", "cache", "outbound")
    validation = StandInValidationRefusingResult("validation")
    if how == "fails":
        validation = StandInValidation("validation", "outbound")
    scenario.steps = scenario.steps._replace(validation=validation)
    body_findings = [note("b.error", Severity.error), note("b.warning", Severity.warning)]
    body_findings.append(note("b.info", Severity.info))

    result = call_with_body(scenario, lambda call: fresh_body_result(*body_findings), tmp_path)

    first = codes.VALIDATION_RESULT_INVALID if how == "finds the result invalid" else codes.VALIDATION_FAILED
    assert [item.code for item in result.findings] == [
        first,
        "b.error",
        "b.warning",
        codes.CACHE_FAILED,
        "b.info",
    ]


# A tool body that raises (bhn-43ib, lead decision).


def test_a_body_that_raises_gives_a_named_error_and_every_later_pass_runs(tmp_path: Path) -> None:
    scenario = Scenario()

    def body(call: CallState) -> Envelope:
        raise StepBroke(f"the body broke on {SEED}")

    chain = Chain._with_steps({TOOL: BoundTool(descriptor(), body)}, scenario.steps)
    result = chain.call(TOOL, encoded(RAW), context(tmp_path))

    assert result.status is EnvelopeStatus.error
    assert result.payload is None
    assert [(item.code, item.severity, item.subject) for item in result.findings] == [
        (codes.TOOL_FAILED, Severity.error, TOOL)
    ]
    assert "StepBroke" in result.findings[0].message
    assert_findings_match_contract(result.findings)
    assert SEED not in result.model_dump_json()
    assert "Traceback" not in result.model_dump_json()
    assert result.warm_reason == STAMP, "provenance acted outbound on the error envelope"
    assert scenario.audit().written == [EnvelopeStatus.error]
    assert [(line["code"], line["where"]) for line in chain_log_lines(tmp_path)] == [
        (codes.TOOL_FAILED, "tool.body")
    ]


# The failure path takes warm from the host report that survives the failure (bhn-6t0, bhn-78259).


def provider_use(name: str, *, started: bool) -> ProviderUse:
    return ProviderUse(name=name, version="1.0.0", code_digest=None, started=started)


def raising_after_using(*uses: ProviderUse) -> Callable[[CallState], Envelope]:
    """A body that reports each of ``uses`` as the leases do, then raises."""

    def body(call: CallState) -> Envelope:
        for use in uses:
            call.report.used(use)
        raise StepBroke(f"the body broke on {SEED}")

    return body


def failed_after_using(tmp_path: Path, *uses: ProviderUse) -> Envelope:
    """The envelope of a body that reports ``uses`` and raises, through steps that leave warm as the failure set it."""
    scenario = Scenario()
    scenario.steps = ChainSteps(
        validation=scenario.steps.validation,
        policy=scenario.steps.policy,
        audit=scenario.steps.audit,
        provenance=StandIn("provenance"),
        cache=scenario.steps.cache,
        telemetry=scenario.steps.telemetry,
    )
    return call_with_body(scenario, raising_after_using(*uses), tmp_path)


def test_a_body_that_starts_a_cold_provider_and_raises_gives_a_cold_result_naming_it(tmp_path: Path) -> None:
    result = failed_after_using(tmp_path, provider_use("kernel-build123d", started=True))

    assert result.status is EnvelopeStatus.error
    assert result.warm is False
    assert result.warm_reason == "the kernel-build123d provider started cold"
    assert [item.code for item in result.findings] == [codes.TOOL_FAILED]


def test_a_body_that_raises_after_only_warm_providers_gives_a_warm_result(tmp_path: Path) -> None:
    result = failed_after_using(tmp_path, provider_use("kernel-build123d", started=False))

    assert result.warm is True
    assert result.warm_reason is None


def test_a_body_that_raises_before_using_a_provider_says_none_ran(tmp_path: Path) -> None:
    result = failed_after_using(tmp_path)

    assert result.warm is True
    assert result.warm_reason == NO_PROVIDER_RAN
