# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""A tool body's result that already carries the cut's marks is withheld (spec 011, FR-063; bhn-3jgad).

Only the chain's own cut sets ``truncated`` and a ``synthetic`` finding. A body that calls ``bounding.bound`` on a
result whose verdict contradicts its payload returns the same wire shape as the chain's fallback, which outbound
validation accepts. The chain tells the two apart before its own cut: the body's result is withheld with
``chain.result.already_cut``."""

from __future__ import annotations

import json
from collections.abc import Callable
from importlib.resources import files
from pathlib import Path

from benchhand_contracts import schema_at
from benchhand_contracts.models.envelope.envelope_schema import (
    EnvelopeLeftOut,
    EnvelopeLeftOutFindings,
    EnvelopeNextAction,
    EnvelopeStatus,
    EnvelopeTruncation,
    Verdict,
)
from benchhand_contracts.models.tool.registry_schema import ContractReference
from benchhand_core.codes import CODES
from benchhand_core.envelope import ResultParts, build
from benchhand_core.envelope.bounded import RETRIEVE_TOOL
from benchhand_core.envelope.store import ResultStore
from benchhand_core.middleware import (
    BoundTool,
    CallContext,
    CallState,
    Chain,
    ContractValidation,
    Envelope,
    PolicyStep,
    ProvenanceStep,
    StageCheckUnavailable,
    Surface,
    ToolSchemas,
    bounding,
    findings,
)
from benchhand_core.middleware.chain import ChainSteps, PassThroughStep
from benchhand_core.record.finding import Finding, Severity

from .conftest import NO_ARGUMENTS_ID, encoded, tool_descriptor

TOOL = "synthetic.check"
OUTPUT = json.loads(
    files("benchhand_contracts")
    .joinpath("tools/record.validate.output.schema.json")
    .read_text(encoding="utf-8")
)
"""The bundled output schema of ``record.validate``, a check-type tool: the contract every sent result meets."""
HANDLE = "a" * 32


def context(project: Path | None = None) -> CallContext:
    return CallContext(
        project_root=project, session_id="cut", call_id="c1", benchhand_version="0.3.0", surface=Surface.mcp
    )


def steps_for(tool: str) -> ChainSteps:
    registry = {
        tool: ToolSchemas(
            input=ContractReference.model_validate({"id": NO_ARGUMENTS_ID, "version": "0.1.0"}),
            payload=ContractReference.model_validate(OUTPUT["x-payload"]),
            input_schema=schema_at(NO_ARGUMENTS_ID),
            output_schema=OUTPUT,
        )
    }
    return ChainSteps(
        validation=ContractValidation(registry),
        policy=PolicyStep(StageCheckUnavailable()),
        audit=PassThroughStep(),
        provenance=ProvenanceStep(registry),
        cache=PassThroughStep(),
        telemetry=PassThroughStep(),
    )


def run(body: Callable[[CallState], Envelope], tool: str = TOOL, project: Path | None = None) -> Envelope:
    chain = Chain._with_steps({tool: BoundTool(tool_descriptor(tool), body)}, steps_for(tool), ResultStore())  # noqa: SLF001
    return chain.call(tool, encoded({}), context(project))


def error_finding(index: int) -> Finding:
    return Finding.model_validate(
        {
            "code": "check.interference",
            "severity": Severity.error,
            "path": "design/parts/LMP-0001/part.yaml",
            "subject": f"LMP-{index:04d}",
            "message": f"LMP-{index:04d} overlaps LMP-9999 by {index} mm",
        }
    )


def over_the_kept_parts(verdict: Verdict) -> Envelope:
    """A check whose kept parts (the next actions) don't fit the budget, so the cut can only send the fallback."""
    actions = [
        EnvelopeNextAction(tool="flow.guide", reason=f"step {n}: " + "r" * 250, needs_user=False)
        for n in range(60)
    ]
    return build(
        ResultParts(
            status=EnvelopeStatus.ok, check=[verdict], findings=[error_finding(0)], next_actions=actions
        )
    )


def cut_by_the_body(call: CallState) -> Envelope:
    """A body that calls ``bounding.bound`` itself on a pass whose findings include an error: the fallback's shape."""
    return bounding.bound(over_the_kept_parts(Verdict.pass_), call.context, ResultStore(), tool=TOOL)


def codes_of(envelope: Envelope) -> list[str]:
    return [item.code for item in envelope.findings]


def assert_withheld(sent: Envelope) -> None:
    assert sent.status is EnvelopeStatus.error
    assert sent.verdict is None
    assert sent.payload is None
    assert sent.truncated is None
    assert codes_of(sent) == [findings.RESULT_ALREADY_CUT]
    assert sent.findings[0].severity is Severity.error
    assert sent.findings[0].subject == TOOL
    assert not any(item.synthetic for item in sent.findings)


def test_a_body_that_cut_its_own_result_into_the_fallback_shape_is_withheld(tmp_path: Path) -> None:
    """The already-cut pass over a failing payload: the body's own ``bounding.bound`` result."""
    cut = cut_by_the_body(CallState(descriptor=None, context=context(tmp_path)))
    assert cut.truncated is not None
    assert (cut.status, cut.verdict, cut.payload) == (EnvelopeStatus.ok, Verdict.pass_, None)
    assert codes_of(cut) == [error_finding(0).code, findings.RESULT_OVER_BOUND]

    assert_withheld(run(cut_by_the_body, project=tmp_path))


def test_a_body_result_with_truncated_alone_is_withheld(tmp_path: Path) -> None:
    truncation = EnvelopeTruncation(
        left_out=EnvelopeLeftOut(
            findings=EnvelopeLeftOutFindings(error=0, warning=0, info=0), payload_bytes=0
        ),
        handle=HANDLE,
    )
    result = build(ResultParts(status=EnvelopeStatus.ok, check=[Verdict.pass_]))
    result = result.model_copy(update={"truncated": truncation})

    assert_withheld(run(lambda call: result, project=tmp_path))


def test_a_body_result_with_a_synthetic_finding_alone_is_withheld(tmp_path: Path) -> None:
    synthetic = error_finding(1).model_copy(update={"synthetic": True})
    result = build(ResultParts(status=EnvelopeStatus.ok, check=[Verdict.pass_], findings=[synthetic]))

    assert_withheld(run(lambda call: result, project=tmp_path))


def noted(code: str) -> Finding:
    return Finding(code=code, severity=Severity.info, path="x", message="a note")


class InboundNote(PassThroughStep):
    """A step that queues one finding before the body, as an inbound step may."""

    def inbound(self, call: CallState) -> Envelope | None:
        call.add_finding(noted("standin.inbound"))
        return None


def test_a_synthetic_finding_the_body_queued_withholds_its_result(tmp_path: Path) -> None:
    """``add_finding`` is the other way to a synthetic finding: the outbound pass appends it after the check."""
    queued = error_finding(1).model_copy(update={"synthetic": True})

    def body(call: CallState) -> Envelope:
        call.add_finding(queued)
        return build(ResultParts(status=EnvelopeStatus.ok, check=[Verdict.pass_]))

    assert_withheld(run(body, project=tmp_path))


def test_the_findings_a_withheld_body_queued_go_with_it_and_the_inbound_ones_stay(tmp_path: Path) -> None:
    """The same body twice, with and without the mark on the second finding it queues: the control keeps what it
    queued beside the inbound note, and the marked one is withheld with both of its own findings."""
    steps = steps_for(TOOL)._replace(audit=InboundNote())

    def sent_by(queued: Finding) -> Envelope:
        def body(call: CallState) -> Envelope:
            call.add_finding(noted("standin.body_first"))
            call.add_finding(queued)
            return build(ResultParts(status=EnvelopeStatus.ok, check=[Verdict.pass_]))

        chain = Chain._with_steps({TOOL: BoundTool(tool_descriptor(TOOL), body)}, steps, ResultStore())  # noqa: SLF001
        return chain.call(TOOL, encoded({}), context(tmp_path))

    control = sent_by(noted("standin.body_second"))
    assert (control.status, control.verdict) == (EnvelopeStatus.ok, Verdict.pass_)
    assert codes_of(control) == ["standin.inbound", "standin.body_first", "standin.body_second"]

    withheld = sent_by(error_finding(1).model_copy(update={"synthetic": True}))
    assert withheld.status is EnvelopeStatus.error
    assert codes_of(withheld) == [findings.RESULT_ALREADY_CUT, "standin.inbound"]


def test_the_chains_own_fallback_is_unaffected(tmp_path: Path) -> None:
    sent = run(lambda call: over_the_kept_parts(Verdict.fail), project=tmp_path)

    assert (sent.status, sent.verdict) == (EnvelopeStatus.ok, Verdict.fail)
    assert sent.truncated is not None
    assert codes_of(sent) == [
        error_finding(0).code,
        findings.RESULT_OVER_BOUND,
    ]  # bhn-x46xh: the error is shown
    assert sent.findings[1].synthetic is True


def test_a_result_without_the_marks_is_not_withheld(tmp_path: Path) -> None:
    result = build(ResultParts(status=EnvelopeStatus.ok, check=[Verdict.pass_]))

    sent = run(lambda call: result, project=tmp_path)

    assert (sent.status, sent.verdict) == (EnvelopeStatus.ok, Verdict.pass_)
    assert findings.RESULT_ALREADY_CUT not in codes_of(sent)


def test_result_retrieve_may_return_truncated_for_the_next_part(tmp_path: Path) -> None:
    """A retrieved part carries ``truncated`` and the handle of the next part, so that tool's body is let through."""
    truncation = EnvelopeTruncation(
        left_out=EnvelopeLeftOut(
            findings=EnvelopeLeftOutFindings(error=0, warning=0, info=0), payload_bytes=0
        ),
        handle=HANDLE,
    )
    part = build(ResultParts(status=EnvelopeStatus.ok, check=[Verdict.pass_]))
    part = part.model_copy(update={"truncated": truncation})

    sent = run(lambda call: part, tool=RETRIEVE_TOOL, project=tmp_path)

    assert findings.RESULT_ALREADY_CUT not in codes_of(sent)


def test_the_withheld_code_is_registered() -> None:
    assert findings.RESULT_ALREADY_CUT == "chain.result.already_cut"
    assert findings.RESULT_ALREADY_CUT in CODES
