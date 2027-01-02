# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The seam between the chain and spec 008's cut (spec 011 FR-028, FR-029, FR-048, FR-063; research R17; analyze C4;
bead bhn-ozek): a result goes through the real chain with the real validation and provenance steps, the real cut
and a real ``ResultStore``, and ``result.retrieve`` follows the handle it gets.

Steps after the cut add their largest finding (built by the production code with the longest inputs the contracts
allow), so each size is the one a client receives. The largest job handle is built from the bundled ``jobs/job``
schema (``job_handle_support``)."""

from __future__ import annotations

import errno
import itertools
import json
from collections.abc import Callable, Sequence
from dataclasses import dataclass, field
from importlib.resources import files
from pathlib import Path
from typing import Any

import pytest
from benchhand_contracts import schema_at, violations
from benchhand_contracts.models.common.finding_schema import Finding as GeneratedFinding
from benchhand_contracts.models.envelope.envelope_schema import (
    EnvelopeLeftOut,
    EnvelopeLeftOutFindings,
    EnvelopeNextAction,
    EnvelopeSettings,
    EnvelopeStatus,
    EnvelopeTruncation,
    Verdict,
)
from benchhand_contracts.models.tool.registry_schema import ContractReference
from benchhand_core.envelope import ResultParts, build
from benchhand_core.envelope.bounded import PART_UNSHOWABLE, RESULT_BOUND_BYTES, RETRIEVE_TOOL
from benchhand_core.envelope.retrieve import retrieve
from benchhand_core.envelope.store import PartFound, ResultStore
from benchhand_core.jobs.limits import JOB_HANDLE_MAX_BYTES
from benchhand_core.middleware import (
    BoundTool,
    CallContext,
    CallState,
    Chain,
    ContractValidation,
    Envelope,
    JsonObject,
    PolicyStep,
    ProvenanceStep,
    StageCheckUnavailable,
    Surface,
    ToolSchemas,
    bounding,
    failures,
    findings,
    validation,
)
from benchhand_core.middleware import audit as audit_module
from benchhand_core.middleware.chain import ChainSteps, PassThroughStep
from benchhand_core.middleware.failures import ChainPass, StepFailure
from benchhand_core.middleware.fallback import fallback, over_bound_finding, stamp_saved_finding
from benchhand_core.middleware.findings import CHAIN_RESERVE_BYTES, FALLBACK_REASON, FALLBACK_REASON_BYTES
from benchhand_core.record.finding import Finding, Severity
from job_handle_support import largest_handle, largest_handle_wire, rfc8785_size
from pydantic_core import to_json
from referencing import Registry
from referencing.jsonschema import DRAFT202012

from .conftest import NO_ARGUMENTS_ID, encoded, tool_descriptor

TOOL = "synthetic.check"
OUTPUT = json.loads(
    files("benchhand_contracts")
    .joinpath("tools/record.validate.output.schema.json")
    .read_text(encoding="utf-8")
)
"""The bundled output schema of ``record.validate``, a check-type tool: the contract every sent result meets."""
REGISTRY = Registry().with_resource(OUTPUT["$id"], DRAFT202012.create_resource(OUTPUT))
MINIMUM_BOUND = next(
    item.ge
    for item in EnvelopeSettings.model_fields["result_bound_bytes"].metadata
    if getattr(item, "ge", None) is not None
)
"""The least bound spec 008's registry allows, 16,384 bytes: the reserve and the fallback fit inside it."""
LONG_TYPE = type("E" * 64, (Exception,), {})
"""An exception type with a 64-character name, the longest a step failure's message is sized for."""
LONGEST_ERRNO = max(errno.errorcode.values(), key=len)
HANDLE_A = "a" * 32


def context(
    surface: Surface = Surface.mcp, project: Path | None = None, session: str = "seam"
) -> CallContext:
    return CallContext(
        project_root=project, session_id=session, call_id="c1", benchhand_version="0.3.0", surface=surface
    )


def schemas() -> ToolSchemas:
    return ToolSchemas(
        input=ContractReference.model_validate({"id": NO_ARGUMENTS_ID, "version": "0.1.0"}),
        payload=ContractReference.model_validate(OUTPUT["x-payload"]),
        input_schema=schema_at(NO_ARGUMENTS_ID),
        output_schema=OUTPUT,
    )


def size(envelope: Envelope) -> int:
    """The bytes of compact UTF-8 JSON, the measure of spec 008's bound."""
    return len(to_json(envelope.to_wire()))


def wire(finding: GeneratedFinding) -> Any:
    return finding.model_dump(mode="json", by_alias=True, exclude_unset=True)


def schema_violations(envelope: Envelope) -> list[Any]:
    return violations(OUTPUT["$id"], envelope.to_wire(), registry=REGISTRY)


def finding(index: int, severity: Severity = Severity.error, message: str | None = None) -> Finding:
    return Finding.model_validate(
        {
            "code": "check.interference",
            "severity": severity,
            "path": "design/parts/LMP-0001/part.yaml",
            "subject": f"LMP-{index:04d}",
            "message": message or f"LMP-{index:04d} overlaps LMP-9999 by {index} mm",
        }
    )


def failing_check(errors: int = 300, warnings: int = 5, infos: int = 2) -> Envelope:
    """A check that failed, with its findings in the producer's order (warnings first); the builder orders them."""
    found = [finding(i, Severity.warning) for i in range(warnings)]
    found += [finding(i, Severity.info) for i in range(infos)]
    found += [finding(i) for i in range(errors)]
    return build(ResultParts(status=EnvelopeStatus.ok, check=[Verdict.fail], findings=found))


def heavy_actions(count: int = 60) -> list[EnvelopeNextAction]:
    """Next actions that spec 008's cut keeps whole and that together are over the budget."""
    return [
        EnvelopeNextAction(tool="flow.guide", reason=f"step {n}: " + "r" * 250, needs_user=False)
        for n in range(count)
    ]


def over_the_kept_parts() -> Envelope:
    """An ``ok`` check whose kept parts don't fit the budget: the cut can only send the fallback."""
    return build(
        ResultParts(
            status=EnvelopeStatus.ok,
            check=[Verdict.fail],
            findings=[finding(0), finding(1, Severity.warning), finding(2, Severity.info)],
            next_actions=heavy_actions(),
        )
    )


# --- the largest findings the steps after the cut add ---------------------------------------------------------


def _step_failure(step: str, chain_pass: ChainPass) -> Finding:
    """The finding the chain gives a step that raised ``LONG_TYPE`` in ``chain_pass``, as the production code makes it."""
    call = CallState(descriptor=None, context=context())
    failures.step_failed(call, StepFailure(step, chain_pass, LONG_TYPE()), body_ran=True)
    return call.added[0]


def largest_later() -> dict[str, Finding]:
    """The longest finding of each step after the cut, by the production builders, with the longest variable part
    each allows: a 64-character exception type, the longest ``errno`` name, and the 256-character place and
    320-character rule of a result-invalid finding."""
    failed_check = _step_failure("validation", ChainPass.outbound)
    invalid = validation._result_invalid(  # noqa: SLF001
        "x" * validation.WHERE_MAX_CHARS, "y" * validation.RULE_MAX_CHARS, "chain.validation"
    )
    audit_whys = [
        audit_module._TOO_LARGE,  # noqa: SLF001
        audit_module._TOO_MANY_PARTS,  # noqa: SLF001
        f"the audit folder or file refused the write ({LONGEST_ERRNO})",
        f"old audit files could not be removed ({LONGEST_ERRNO})",
    ]
    not_written = [audit_module._not_written(why) for why in audit_whys]  # noqa: SLF001
    commit_audit = [_step_failure("audit", ChainPass.commit), *not_written]
    return {
        "audit_outbound": _step_failure("audit", ChainPass.outbound),
        "policy_outbound": _step_failure("policy", ChainPass.outbound),
        "validation_outbound": max([failed_check, invalid], key=lambda item: len(to_json(wire(item)))),
        "audit_commit": max(commit_audit, key=lambda item: len(to_json(wire(item)))),
        "cache_commit": _step_failure("cache", ChainPass.commit),
    }


def marked(item: Finding) -> Finding:
    return item.model_copy(update={"after_cut": True})


# --- steps that add the largest later findings ----------------------------------------------------------------


@dataclass
class Adds:
    """A step that adds the given findings on its outbound pass and on its commit, once each."""

    outbound_adds: Sequence[Finding] = ()
    commit_adds: Sequence[Finding] = ()

    def inbound(self, call: CallState) -> Envelope | None:
        return None

    def outbound(self, call: CallState) -> None:
        for item in self.outbound_adds:
            call.add_finding(item)

    def commit(self, call: CallState) -> None:
        for item in self.commit_adds:
            call.add_finding(item)


@dataclass
class AddingValidation:
    """The real validation step, which also adds ``adds`` on its first outbound pass after the cut: the pass in which
    the chain checks a whole before the cut saves it, one with no handle and no finding marked ``after_cut``, adds
    nothing."""

    inner: ContractValidation
    adds: Sequence[Finding] = ()
    passes: int = field(default=0, init=False)

    def check(self, raw: JsonObject, call: CallState) -> Envelope | None:
        return self.inner.check(raw, call)

    def inbound(self, call: CallState) -> Envelope | None:
        return self.inner.inbound(call)

    def outbound(self, call: CallState) -> None:
        envelope = call.envelope
        before_cut = (
            envelope is not None
            and envelope.truncated is None
            and not any(item.after_cut for item in envelope.findings)
            and bounding.saves(call, RESULT_BOUND_BYTES, send=True)
        )
        self.inner.outbound(call)
        if before_cut:
            return
        self.passes += 1
        if self.passes == 1:
            for item in self.adds:
                call.add_finding(item)

    def commit(self, call: CallState) -> None:
        self.inner.commit(call)


def later_steps(*, with_validation: bool = True) -> ChainSteps:
    """The chain's steps with the real validation and provenance, and an audit, a policy and a cache step that add
    the largest finding of each step after the cut (research R17)."""
    largest = largest_later()
    registry = {TOOL: schemas()}
    inner = ContractValidation(registry)
    validation_step = AddingValidation(inner, [largest["validation_outbound"]] if with_validation else [])
    return ChainSteps(
        validation=validation_step,
        policy=Adds(outbound_adds=[largest["policy_outbound"]]),
        audit=Adds(outbound_adds=[largest["audit_outbound"]], commit_adds=[largest["audit_commit"]]),
        provenance=ProvenanceStep(registry),
        cache=Adds(commit_adds=[largest["cache_commit"]]),
        telemetry=PassThroughStep(),
    )


def real_steps() -> ChainSteps:
    """The chain's steps with the real validation, policy and provenance, and nothing added after the cut."""
    registry = {TOOL: schemas()}
    return ChainSteps(
        validation=ContractValidation(registry),
        policy=PolicyStep(StageCheckUnavailable()),
        audit=PassThroughStep(),
        provenance=ProvenanceStep(registry),
        cache=PassThroughStep(),
        telemetry=PassThroughStep(),
    )


def chain_of(
    body: Callable[[CallState], Envelope], steps: ChainSteps, store: ResultStore | None = None
) -> Chain:
    tool = BoundTool(tool_descriptor(TOOL), body)
    return Chain._with_steps({TOOL: tool}, steps, store)  # noqa: SLF001 (the chain's test-only constructor)


def returning(result: Envelope) -> Callable[[CallState], Envelope]:
    return lambda call: result


def call(chain: Chain, ctx: CallContext) -> Envelope:
    return chain.call(TOOL, encoded({}), ctx)


def saved_whole(store: ResultStore, ctx: CallContext, handle: str) -> Envelope:
    found = store.lookup(ctx, handle)
    assert isinstance(found, PartFound)
    return found.whole


def sent_handle(sent: Envelope) -> str:
    assert sent.truncated is not None
    return str(sent.truncated.handle)


def retrieved_parts(store: ResultStore, ctx: CallContext, handle: str) -> list[Envelope]:
    """Every part ``result.retrieve`` returns from ``handle`` on, each following the handle of the one before."""
    parts: list[Envelope] = []
    follow: str | None = handle
    while follow is not None:
        part = retrieve(ctx, follow, store=store)
        assert part.status is EnvelopeStatus.ok, part.findings
        assert size(part) <= RESULT_BOUND_BYTES
        parts.append(part)
        follow = None if part.truncated is None else str(part.truncated.handle)
        assert len(parts) < 400
    return parts


def joined(sent: Envelope, parts: Sequence[Envelope]) -> list[Any]:
    """Spec 008's exact join: the findings the sent part shows, then each retrieved part's, with each
    ``synthetic`` finding left out. A finding added after the cut isn't in the saved result, so it isn't shown."""
    shown = [item for item in sent.findings if not item.after_cut]
    every = itertools.chain(shown, *(part.findings for part in parts))
    return [wire(item) for item in every if not item.synthetic]


def codes_of(envelope: Envelope) -> list[str]:
    return [item.code for item in envelope.findings]


def later_codes() -> set[str]:
    return {item.code for item in largest_later().values()}


def assert_sound(sent: Envelope) -> None:
    """The sent result validates against the tool's output schema and is under spec 008's bound."""
    assert schema_violations(sent) == []
    assert size(sent) <= RESULT_BOUND_BYTES


# --- the ordinary cut -------------------------------------------------------------------------------------------


def test_the_ordinary_cut_validates_and_fits_the_bound_after_every_later_step_added_its_largest_finding(
    tmp_path: Path,
) -> None:
    ctx, store = context(project=tmp_path), ResultStore()
    whole = failing_check()

    sent = call(chain_of(returning(whole), later_steps(), store), ctx)

    assert_sound(sent)
    assert sent.truncated is not None
    assert (sent.status, sent.verdict) == (EnvelopeStatus.ok, Verdict.fail)
    later = [item for item in sent.findings if item.after_cut]
    assert [item.code for item in later] == [
        findings.VALIDATION_RESULT_INVALID,
        findings.AUDIT_NOT_WRITTEN,
        findings.POLICY_FAILED,
        findings.AUDIT_NOT_WRITTEN,
        findings.CACHE_FAILED,
    ]
    assert len([item for item in sent.findings if not item.after_cut]) < 307  # the part shown is a cut


def test_the_ordinary_cut_hands_out_a_handle_that_returns_the_findings_left_out_in_order(
    tmp_path: Path,
) -> None:
    ctx, store = context(project=tmp_path), ResultStore()

    sent = call(chain_of(returning(failing_check()), later_steps(), store), ctx)

    saved = saved_whole(store, ctx, sent_handle(sent))
    parts = retrieved_parts(store, ctx, sent_handle(sent))
    assert len(saved.findings) == 307
    assert joined(sent, parts) == [wire(item) for item in saved.findings]
    assert len(parts) >= 1


def test_the_ordinary_cut_keeps_the_stamp_the_status_and_the_verdict_of_the_whole(tmp_path: Path) -> None:
    ctx, store = context(project=tmp_path), ResultStore()

    sent = call(chain_of(returning(failing_check()), later_steps(), store), ctx)

    saved = saved_whole(store, ctx, sent_handle(sent))
    assert sent.provenance is not None
    assert sent.provenance == saved.provenance
    assert (sent.status, sent.verdict) == (saved.status, saved.verdict) == (EnvelopeStatus.ok, Verdict.fail)


def test_a_result_that_fits_the_bound_less_the_reserve_is_sent_whole_and_saved_nowhere(
    tmp_path: Path,
) -> None:
    ctx, store = context(project=tmp_path), ResultStore()
    whole = failing_check(errors=3, warnings=1, infos=1)

    sent = call(chain_of(returning(whole), later_steps(), store), ctx)

    assert_sound(sent)
    assert sent.truncated is None
    assert store.session_results(ctx) == 0
    assert [wire(item) for item in sent.findings if not item.after_cut] == [
        wire(item) for item in whole.findings
    ]


# --- the reserve and the fallback's size ------------------------------------------------------------------------


def test_the_reserve_is_at_least_the_five_largest_later_findings_with_after_cut() -> None:
    largest = largest_later()
    needed = sum(len(to_json(wire(marked(item)))) + 1 for item in largest.values())

    assert set(largest) == {
        "audit_outbound",
        "policy_outbound",
        "validation_outbound",
        "audit_commit",
        "cache_commit",
    }
    print(
        f"the five largest later findings take {needed} bytes; CHAIN_RESERVE_BYTES is {CHAIN_RESERVE_BYTES}"
    )
    assert needed <= CHAIN_RESERVE_BYTES


def worst_pending_whole() -> Envelope:
    """The largest pending result a fallback is made from: the largest job handle, a 200-character ``warm_reason``
    of control characters, which take 6 bytes each in JSON, and no stamp."""
    return Envelope(
        status=EnvelopeStatus.pending,
        warm=False,
        warm_reason="\u0001" * 200,
        job=largest_handle(),
        findings=[],
        next_actions=[],
    )


def worst_truncation() -> EnvelopeTruncation:
    """The counts a fallback can hold at most: a 32-character handle and 10^9 for each count."""
    counts = EnvelopeLeftOutFindings(error=10**9, warning=10**9, info=10**9)
    return EnvelopeTruncation(left_out=EnvelopeLeftOut(findings=counts, payload_bytes=10**9), handle=HANDLE_A)


def fallback_bytes() -> int:
    """``FALLBACK_BYTES``: the largest fallback, with the stamp-saved warning in place of a stamp."""
    base = fallback(worst_pending_whole(), worst_truncation(), 10**7)
    with_warning = base.model_copy(update={"findings": [*base.findings, stamp_saved_finding()]})
    return size(with_warning)


def test_the_largest_job_handle_fits_the_handle_budget() -> None:
    handle = largest_handle_wire()

    assert rfc8785_size(handle) <= JOB_HANDLE_MAX_BYTES
    assert rfc8785_size(handle) == 10_729
    assert len(handle["error"]) == len(handle["progress"]["message"]) == 500


def test_fallback_bytes_counts_every_part_at_its_largest() -> None:
    whole, truncated = worst_pending_whole(), worst_truncation()
    parts = {
        "job handle": rfc8785_size(largest_handle_wire()),
        "warm_reason at 6 bytes a character": 200 * 6,
        "over_bound finding": len(to_json(wire(over_bound_finding(truncated.left_out.findings)))),
        "stamp_saved finding": len(to_json(wire(stamp_saved_finding()))),
        "retrieve action": len(
            to_json(
                EnvelopeNextAction(
                    tool=RETRIEVE_TOOL, arguments={"handle": HANDLE_A}, reason="x", needs_user=False
                ).model_dump(mode="json")
            )
        ),
    }

    total = fallback_bytes()

    print(f"FALLBACK_BYTES is {total} bytes; its parts: {parts}")
    assert whole.job is not None
    assert total >= sum(parts.values())


def test_the_largest_fallback_and_the_reserve_fit_the_least_bound_the_registry_allows() -> None:
    assert MINIMUM_BOUND == 16_384
    assert fallback_bytes() + CHAIN_RESERVE_BYTES < MINIMUM_BOUND
    assert MINIMUM_BOUND <= RESULT_BOUND_BYTES


# --- the fallback, by status ------------------------------------------------------------------------------------


def saved_for(status: EnvelopeStatus, **fields: Any) -> Envelope:
    """A whole of ``status`` with the fields it needs, which the fallback is made from."""
    base: dict[str, Any] = {
        "status": status,
        "warm": True,
        "warm_reason": "no provider ran",
        "findings": [],
        "next_actions": [],
    }
    return Envelope(**(base | fields))


def counts(error: int = 0, warning: int = 0, info: int = 0) -> EnvelopeTruncation:
    left = EnvelopeLeftOut(
        findings=EnvelopeLeftOutFindings(error=error, warning=warning, info=info), payload_bytes=1234
    )
    return EnvelopeTruncation(left_out=left, handle=HANDLE_A)


def test_an_ok_fallback_validates_and_keeps_the_verdict() -> None:
    whole = saved_for(EnvelopeStatus.ok, verdict=Verdict.unknown, warm=False, warm_reason="c" * 200)

    sent = fallback(whole, counts(error=2, warning=1), RESULT_BOUND_BYTES)

    assert schema_violations(sent) == []
    assert (sent.status, sent.verdict, sent.warm, sent.warm_reason) == (
        EnvelopeStatus.ok,
        Verdict.unknown,
        False,
        "c" * 200,
    )
    assert sent.truncated == counts(error=2, warning=1)


@pytest.mark.parametrize(
    ("reason", "kept"),
    [
        ("r" * (FALLBACK_REASON_BYTES - 2), True),
        ("r" * (FALLBACK_REASON_BYTES - 1), False),
        ("r" * 5_000, False),
    ],
    ids=["under", "over", "far over"],
)
def test_a_refused_fallback_keeps_a_reason_that_fits_and_else_the_fixed_one(reason: str, kept: bool) -> None:
    whole = saved_for(EnvelopeStatus.refused, reason=reason, next_actions=heavy_actions(1))

    sent = fallback(whole, counts(warning=1), RESULT_BOUND_BYTES)

    assert schema_violations(sent) == []
    assert sent.reason == (reason if kept else FALLBACK_REASON)
    assert len(to_json(FALLBACK_REASON)) <= FALLBACK_REASON_BYTES
    assert sent.next_actions[:-1] == whole.next_actions  # bhn-x46xh: the whole's own next actions survive
    assert sent.next_actions[-1].tool == RETRIEVE_TOOL
    assert sent.next_actions[-1].arguments == {"handle": HANDLE_A}


def test_a_pending_fallback_carries_the_largest_job_handle_whole_and_the_follow_up_call() -> None:
    handle = largest_handle()
    assert rfc8785_size(largest_handle_wire()) <= JOB_HANDLE_MAX_BYTES
    whole = saved_for(EnvelopeStatus.pending, job=handle, next_actions=heavy_actions(5))

    sent = fallback(whole, counts(error=1), RESULT_BOUND_BYTES - CHAIN_RESERVE_BYTES)

    assert schema_violations(sent) == []
    assert sent.job == handle
    assert [action.tool for action in sent.next_actions] == [
        "jobs.status",
        *["flow.guide"] * 5,
        RETRIEVE_TOOL,
    ]
    assert sent.next_actions[1:-1] == whole.next_actions
    follow_up = sent.next_actions[0]
    assert follow_up.arguments == {"job_id": handle.job_id}
    assert len(handle.job_id) == 64
    assert follow_up.needs_user is False
    assert size(sent) + CHAIN_RESERVE_BYTES <= RESULT_BOUND_BYTES


def test_an_error_fallback_shows_the_one_over_bound_finding() -> None:
    whole = saved_for(EnvelopeStatus.error, findings=[finding(0, message="m" * 3_000)])

    sent = fallback(whole, counts(error=1), RESULT_BOUND_BYTES)

    assert schema_violations(sent) == []
    assert codes_of(sent) == [findings.RESULT_OVER_BOUND]
    assert sent.findings[0].severity is Severity.error


def test_the_over_bound_finding_is_synthetic_counts_by_severity_and_names_the_retrieve_call() -> None:
    item = over_bound_finding(counts(error=3, warning=2, info=1).left_out.findings)

    assert item.synthetic is True
    assert item.severity is Severity.error
    assert "3 errors, 2 warnings and 1 information finding" in item.message
    assert item.action is not None
    assert RETRIEVE_TOOL in item.action
    assert over_bound_finding(counts(warning=1).left_out.findings).severity is Severity.warning


_OVER_OK = (
    "The result is too large to send. The part left out holds 3 errors, 0 warnings and 1 information finding. "
    "The whole result is saved."
)
_PART = "design/parts/LMP-0001/part.yaml"


def left_findings() -> list[Finding]:
    return [finding(0), finding(1), finding(2), finding(3, Severity.info)]


def test_the_over_bound_finding_names_the_left_out_findings_by_code_with_counts_and_first_paths() -> None:
    """bhn-s8kp4: a fallback still says why the result failed: each code, its count, its first paths."""
    left = [finding(n, Severity.warning) for n in range(5)] + [finding(5, Severity.info)]
    whole = saved_for(EnvelopeStatus.ok, verdict=Verdict.fail, findings=left)

    sent = fallback(whole, counts(warning=5, info=1), RESULT_BOUND_BYTES, left=left)

    assert [(item.code, item.message) for item in sent.findings] == [
        (
            findings.RESULT_OVER_BOUND,
            "The result is too large to send. The part left out holds 0 errors, 5 warnings and 1 information "
            f"finding. The whole result is saved. By code: check.interference 6 ({_PART}, {_PART}, {_PART} and 3 "
            "more).",
        )
    ]
    assert sent.verdict is Verdict.fail


def test_the_summary_by_code_gives_up_its_paths_before_the_fallback_goes_over_the_budget() -> None:
    whole = saved_for(EnvelopeStatus.ok, verdict=Verdict.fail, findings=left_findings())
    plain = fallback(whole, counts(error=3, info=1), RESULT_BOUND_BYTES)
    sentence = " By code: check.interference 4."

    sent = fallback(whole, counts(error=3, info=1), size(plain) + len(sentence), left=left_findings())

    assert [item.message for item in sent.findings] == [_OVER_OK + sentence]
    assert size(sent) == size(plain) + len(sentence)


def test_a_summary_by_code_that_does_not_fit_is_left_out_and_the_fallback_is_as_without_it() -> None:
    whole = saved_for(EnvelopeStatus.ok, verdict=Verdict.fail, findings=left_findings())
    plain = fallback(whole, counts(error=3, info=1), RESULT_BOUND_BYTES)

    sent = fallback(whole, counts(error=3, info=1), size(plain), left=left_findings())

    assert [item.message for item in sent.findings] == [_OVER_OK]
    assert size(sent) == size(plain)


def test_a_fallback_that_cannot_fit_even_without_a_stamp_is_refused() -> None:
    whole = saved_for(EnvelopeStatus.ok)

    with pytest.raises(ValueError, match="doesn't fit"):
        fallback(whole, counts(), 100)


# --- the fallback through the chain -----------------------------------------------------------------------------


def test_the_fallback_through_the_chain_validates_and_fits_after_every_later_step_added_its_largest_finding(
    tmp_path: Path,
) -> None:
    ctx, store = context(project=tmp_path), ResultStore()

    sent = call(chain_of(returning(over_the_kept_parts()), later_steps(), store), ctx)

    assert_sound(sent)
    assert (sent.status, sent.verdict) == (EnvelopeStatus.ok, Verdict.fail)
    assert sent.warm is True
    assert sent.warm_reason == "no provider ran"
    assert sent.provenance is not None
    assert {action.tool for action in sent.next_actions[:-1]} <= {"flow.guide"}
    assert sent.next_actions[-1].tool == RETRIEVE_TOOL
    assert sent.next_actions[-1].arguments == {"handle": sent_handle(sent)}
    assert sent.truncated is not None
    # bhn-x46xh: the one error is shown; the warning and the information finding are counted
    assert sent.truncated.left_out.findings.model_dump() == {"error": 0, "warning": 1, "info": 1}
    shown = [item for item in sent.findings if not item.after_cut]
    assert [item.code for item in shown] == ["check.interference", findings.RESULT_OVER_BOUND]
    assert shown[0].severity is Severity.error
    assert shown[1].synthetic is True
    assert shown[1].action is not None
    assert RETRIEVE_TOOL in shown[1].action


def test_the_fallback_carries_a_200_character_warm_reason() -> None:
    whole = build(
        ResultParts(
            status=EnvelopeStatus.ok,
            check=[Verdict.pass_],
            next_actions=heavy_actions(),
            findings=[finding(0)],
        )
    )
    whole = whole.model_copy(update={"warm": False, "warm_reason": "w" * 200})

    sent = call(chain_of(returning(whole), real_steps(), ResultStore()), context())

    assert_sound(sent)
    assert (sent.warm, sent.warm_reason) == (False, "w" * 200)
    assert sent.truncated is not None
    assert codes_of(sent)[:2] == ["check.interference", findings.RESULT_OVER_BOUND]


def test_the_fallback_handle_returns_the_left_out_findings_in_order(tmp_path: Path) -> None:
    ctx, store = context(project=tmp_path), ResultStore()

    sent = call(chain_of(returning(over_the_kept_parts()), later_steps(), store), ctx)

    saved = saved_whole(store, ctx, sent_handle(sent))
    parts = retrieved_parts(store, ctx, sent_handle(sent))
    assert [item.severity for item in saved.findings] == [Severity.error, Severity.warning, Severity.info]
    assert joined(sent, parts) == [wire(item) for item in saved.findings]
    assert [action.reason for action in saved.next_actions] == [a.reason for a in heavy_actions()]


def test_an_error_whose_first_finding_does_not_fit_beside_the_kept_parts_gets_the_fallback(
    tmp_path: Path,
) -> None:
    ctx, store = context(project=tmp_path), ResultStore()
    big = build(
        ResultParts(status=EnvelopeStatus.error, findings=[finding(0, message="m" * 18_000), finding(1)])
    )

    sent = call(chain_of(returning(big), later_steps(), store), ctx)

    assert_sound(sent)
    assert sent.status is EnvelopeStatus.error
    shown = [item for item in sent.findings if not item.after_cut]
    assert [item.code for item in shown] == [findings.RESULT_OVER_BOUND]
    assert shown[0].severity is Severity.error
    saved = saved_whole(store, ctx, sent_handle(sent))
    assert joined(sent, retrieved_parts(store, ctx, sent_handle(sent))) == [wire(i) for i in saved.findings]


@pytest.mark.parametrize("long_reason", [False, True], ids=["short reason", "long reason"])
def test_a_refused_result_gets_a_fallback_through_the_chain(tmp_path: Path, long_reason: bool) -> None:
    ctx, store = context(project=tmp_path), ResultStore()
    reason = "the flow isn't there yet: " + "because " * (400 if long_reason else 3)
    whole = build(
        ResultParts(
            status=EnvelopeStatus.refused, reason=reason, findings=[finding(0)], next_actions=heavy_actions()
        )
    )

    sent = call(chain_of(returning(whole), later_steps(), store), ctx)

    assert_sound(sent)
    assert sent.status is EnvelopeStatus.refused
    assert sent.reason == (FALLBACK_REASON if long_reason else reason)
    kept = sent.next_actions[:-1]  # bhn-x46xh: the longest prefix of the whole's own actions that fits
    assert kept and kept == whole.next_actions[: len(kept)]
    assert sent.next_actions[-1].tool == RETRIEVE_TOOL
    assert saved_whole(store, ctx, sent_handle(sent)).reason == reason


def test_a_pending_result_gets_a_fallback_with_its_job_and_the_follow_up_call(tmp_path: Path) -> None:
    ctx, store = context(project=tmp_path), ResultStore()
    handle = largest_handle()
    whole = build(ResultParts(status=EnvelopeStatus.pending, job=handle, next_actions=heavy_actions(30)))

    sent = call(chain_of(returning(whole), later_steps(), store), ctx)

    assert_sound(sent)
    assert sent.status is EnvelopeStatus.pending
    assert sent.job == handle
    assert sent.next_actions[0].tool == "jobs.status"
    kept = sent.next_actions[1:-1]  # bhn-x46xh: the longest prefix of the whole's own actions that fits
    assert kept and kept == whole.next_actions[1 : len(kept) + 1]
    assert sent.next_actions[-1].tool == RETRIEVE_TOOL
    assert sent.next_actions[0].arguments == {"job_id": handle.job_id}
    assert sent.next_actions[0].needs_user is False
    assert rfc8785_size(largest_handle_wire()) <= JOB_HANDLE_MAX_BYTES


def test_a_stamp_too_large_for_the_fallback_stays_in_the_saved_result_with_a_stamp_saved_warning(
    tmp_path: Path,
) -> None:
    ctx, store = context(project=tmp_path), ResultStore()
    names = [f"in{n:03d}" + "a" * 190 for n in range(70)]
    for name in names:
        (tmp_path / name).write_bytes(b"x")
    whole = over_the_kept_parts()

    def body(state: CallState) -> Envelope:
        for name in names:
            state.report.pre_read_input(None, name, sha256="0" * 64)
        return whole

    sent = call(chain_of(body, later_steps(), store), ctx)

    assert_sound(sent)
    assert sent.provenance is None
    shown = [item for item in sent.findings if not item.after_cut]
    assert [item.code for item in shown] == [
        "check.interference",
        findings.RESULT_OVER_BOUND,
        findings.PROVENANCE_STAMP_SAVED,
    ]
    assert shown[2].severity is Severity.warning
    assert shown[2].synthetic is True
    saved = saved_whole(store, ctx, sent_handle(sent))
    assert saved.provenance is not None
    assert len(saved.provenance.inputs) == 70
    assert findings.PROVENANCE_STAMP_SAVED not in codes_of(saved)
    assert joined(sent, retrieved_parts(store, ctx, sent_handle(sent))) == [wire(i) for i in saved.findings]


def test_a_stamp_that_fits_stays_in_the_fallback(tmp_path: Path) -> None:
    ctx, store = context(project=tmp_path), ResultStore()

    sent = call(chain_of(returning(over_the_kept_parts()), later_steps(), store), ctx)

    assert sent.provenance is not None
    assert findings.PROVENANCE_STAMP_SAVED not in codes_of(sent)


# --- the handle's outcomes (FR-029) ------------------------------------------------------------------------------


def fails_to_save(whole: Envelope) -> bytes:
    raise OSError("the disk is full")


BODIES = {"cut": lambda: failing_check(), "fallback": over_the_kept_parts}


@pytest.mark.parametrize("kind", sorted(BODIES))
def test_after_a_cut_whose_save_fails_the_handle_answers_handle_not_saved(tmp_path: Path, kind: str) -> None:
    ctx, store = context(project=tmp_path), ResultStore(serialise=fails_to_save)

    sent = call(chain_of(returning(BODIES[kind]()), later_steps(), store), ctx)

    assert_sound(sent)
    refusal = retrieve(ctx, sent_handle(sent), store=store)
    assert refusal.status is EnvelopeStatus.refused
    assert [item.code for item in refusal.findings] == ["envelope.handle_not_saved"]


@pytest.mark.parametrize("kind", sorted(BODIES))
def test_after_the_result_is_dropped_at_the_session_limits_the_handle_answers_handle_expired(
    tmp_path: Path, kind: str
) -> None:
    ctx, store = context(project=tmp_path), ResultStore(max_session_results=1)
    chain = chain_of(returning(BODIES[kind]()), real_steps(), store)
    first = call(chain, ctx)
    assert retrieve(ctx, sent_handle(first), store=store).status is EnvelopeStatus.ok

    call(chain, ctx)

    refusal = retrieve(ctx, sent_handle(first), store=store)
    assert refusal.status is EnvelopeStatus.refused
    assert [item.code for item in refusal.findings] == ["envelope.handle_expired"]


def test_after_the_marker_of_a_failed_save_is_dropped_the_handle_answers_handle_expired(
    tmp_path: Path,
) -> None:
    ctx = context(project=tmp_path)
    store = ResultStore(max_session_results=1, serialise=fails_to_save)
    chain = chain_of(returning(failing_check()), real_steps(), store)
    first = call(chain, ctx)
    assert [i.code for i in retrieve(ctx, sent_handle(first), store=store).findings] == [
        "envelope.handle_not_saved"
    ]

    call(chain, ctx)

    assert [i.code for i in retrieve(ctx, sent_handle(first), store=store).findings] == [
        "envelope.handle_expired"
    ]


def test_an_item_too_large_for_any_part_gets_the_part_unshowable_stand_in(tmp_path: Path) -> None:
    ctx, store = context(project=tmp_path), ResultStore()
    huge = finding(1, Severity.warning, message="h" * 30_000)
    whole = build(
        ResultParts(
            status=EnvelopeStatus.ok,
            check=[Verdict.fail],
            findings=[finding(0), huge, *(finding(n, Severity.warning) for n in range(2, 6))],
        )
    )

    sent = call(chain_of(returning(whole), later_steps(), store), ctx)

    assert_sound(sent)
    parts = retrieved_parts(store, ctx, sent_handle(sent))
    standins = [item for part in parts for item in part.findings if item.code == PART_UNSHOWABLE]
    assert len(standins) == 1
    assert standins[0].synthetic is True
    assert standins[0].subject == "/findings/1"
    assert any(part.payload is not None and part.payload.get("lossy") is True for part in parts)


# --- findings added after the cut (FR-028) -----------------------------------------------------------------------


def test_a_later_warning_comes_after_the_findings_shown_and_does_not_reorder_them(tmp_path: Path) -> None:
    ctx, store = context(project=tmp_path), ResultStore()
    whole = failing_check()
    warning = largest_later()["audit_outbound"]
    steps = real_steps()._replace(audit=Adds(outbound_adds=[warning]))

    sent = call(chain_of(returning(whole), steps, store), ctx)

    shown = sent.findings[:-1]
    assert sent.findings[-1].code == findings.AUDIT_NOT_WRITTEN
    assert [wire(item) for item in shown] == [wire(item) for item in whole.findings[: len(shown)]]
    assert 0 < len(shown) < len(whole.findings)


def test_an_outbound_validation_error_goes_first(tmp_path: Path) -> None:
    ctx, store = context(project=tmp_path), ResultStore()
    whole = failing_check()

    sent = call(chain_of(returning(whole), later_steps(), store), ctx)

    assert sent.findings[0].code == findings.VALIDATION_RESULT_INVALID
    assert sent.findings[0].after_cut is True
    assert [wire(item) for item in sent.findings[1:-4]] == [
        wire(item) for item in whole.findings[: len(sent.findings) - 5]
    ]
    assert [item.code for item in sent.findings[-4:]] == [
        findings.AUDIT_NOT_WRITTEN,
        findings.POLICY_FAILED,
        findings.AUDIT_NOT_WRITTEN,
        findings.CACHE_FAILED,
    ]


def test_a_part_that_shows_no_findings_puts_the_later_warning_first_and_the_guidance_names_the_saved_first(
    tmp_path: Path,
) -> None:
    ctx, store = context(project=tmp_path), ResultStore()
    big = finding(0, message="m" * 18_000)
    whole = build(
        ResultParts(
            status=EnvelopeStatus.ok, check=[Verdict.fail], findings=[big, finding(1, Severity.warning)]
        )
    )
    steps = real_steps()._replace(audit=Adds(outbound_adds=[largest_later()["audit_outbound"]]))

    sent = call(chain_of(returning(whole), steps, store), ctx)

    assert_sound(sent)
    assert sent.truncated is not None
    assert codes_of(sent) == [findings.AUDIT_NOT_WRITTEN]
    assert sent.findings[0].after_cut is True
    assert sent.guidance is not None
    assert 'check.interference on "LMP-0000"' in sent.guidance
    assert saved_whole(store, ctx, sent_handle(sent)).findings[0].subject == "LMP-0000"


def test_no_later_finding_comes_before_a_more_severe_one(tmp_path: Path) -> None:
    ctx, store = context(project=tmp_path), ResultStore()
    rank = {Severity.error: 0, Severity.warning: 1, Severity.info: 2}

    sent = call(chain_of(returning(failing_check()), later_steps(), store), ctx)

    sequence = [(rank[item.severity], item.after_cut is True) for item in sent.findings]
    for position, (severity, later) in enumerate(sequence):
        if later and position > 0:
            assert all(other >= severity for other, _ in sequence[position + 1 :])
    assert sent.findings[0].severity is Severity.error


def test_result_retrieve_does_not_return_the_later_findings(tmp_path: Path) -> None:
    ctx, store = context(project=tmp_path), ResultStore()

    sent = call(chain_of(returning(failing_check()), later_steps(), store), ctx)

    parts = retrieved_parts(store, ctx, sent_handle(sent))
    returned = {item.code for part in parts for item in part.findings}
    assert later_codes() == {
        findings.VALIDATION_RESULT_INVALID,
        findings.AUDIT_NOT_WRITTEN,
        findings.POLICY_FAILED,
        findings.CACHE_FAILED,
    }
    assert returned == {"check.interference"}


@pytest.mark.parametrize("kind", sorted(BODIES))
def test_every_later_finding_carries_after_cut_and_no_saved_or_retrieved_finding_does(
    tmp_path: Path, kind: str
) -> None:
    ctx, store = context(project=tmp_path), ResultStore()

    sent = call(chain_of(returning(BODIES[kind]()), later_steps(), store), ctx)

    later = [item for item in sent.findings if item.code in later_codes()]
    assert len(later) == 5
    assert all(item.after_cut is True for item in later)
    saved = saved_whole(store, ctx, sent_handle(sent))
    parts = retrieved_parts(store, ctx, sent_handle(sent))
    assert [item for item in saved.findings if item.after_cut] == []
    assert [item for part in parts for item in part.findings if item.after_cut] == []
    assert [item for item in sent.findings if item.code not in later_codes() and item.after_cut] == []


def test_a_debug_call_is_neither_cut_nor_refreshed(tmp_path: Path) -> None:
    ctx, store = context(Surface.debug, tmp_path), ResultStore()
    whole = failing_check()
    unrefreshed = whole.model_copy(update={"guidance": None})
    unrefreshed.__pydantic_fields_set__.discard("guidance")

    sent = call(chain_of(returning(unrefreshed), later_steps(), store), ctx)

    assert sent.truncated is None
    assert size(sent) > RESULT_BOUND_BYTES
    assert sent.guidance is None
    assert store.session_results(ctx) == 0
    assert [item for item in sent.findings if item.after_cut] == []


def test_the_command_line_marks_later_findings_but_cuts_nothing(tmp_path: Path) -> None:
    ctx, store = context(Surface.cli, tmp_path), ResultStore()

    sent = call(chain_of(returning(failing_check()), later_steps(), store), ctx)

    assert sent.truncated is None
    assert store.session_results(ctx) == 0
    assert len([item for item in sent.findings if item.after_cut]) == 5


# --- a cut that fails --------------------------------------------------------------------------------------------


class BrokenStore(ResultStore):
    """A store whose save raises, which the real store never does."""

    def save(self, *args: Any, **kwargs: Any) -> Any:
        raise RuntimeError("the store is gone")


def test_a_cut_that_raises_gives_an_error_inside_the_bound_and_never_the_oversized_result(
    tmp_path: Path,
) -> None:
    ctx = context(project=tmp_path)

    sent = call(chain_of(returning(failing_check()), real_steps(), BrokenStore()), ctx)

    assert sent.status is EnvelopeStatus.error
    assert codes_of(sent) == [findings.RESULT_CUT_FAILED]
    assert sent.truncated is None
    assert_sound(sent)
    assert size(sent) < 1_000


def test_the_cut_call_site_has_no_stub_left() -> None:
    source = files("benchhand_core").joinpath("middleware/bounding.py").read_text(encoding="utf-8")

    assert "STUB(" not in source


def test_a_result_invalid_finding_names_at_most_256_characters_of_place_and_320_of_rule() -> None:
    item = validation._result_invalid("x" * 5_000, "y" * 5_000, "chain.validation")  # noqa: SLF001

    assert "x" * 255 + "\u2026" in item.message
    assert "y" * 319 + "\u2026" in item.message
    assert "x" * 256 not in item.message
    assert "y" * 320 not in item.message
