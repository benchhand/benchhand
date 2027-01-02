# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The outcome of a step that fails, by step and pass (spec 011, FR-031 to FR-034, FR-061; research R6, Failure
isolation), and of a tool body that raises (bhn-43ib, lead decision).

Each finding names the failed step by its code and its subject, and gives the exception's type name only: no
traceback and no exception message reaches the envelope, because either can carry argument values (SC-009)."""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from enum import StrEnum

from benchhand_contracts.models.envelope.envelope_schema import EnvelopeStatus

from benchhand_core.envelope.warm import warm_report
from benchhand_core.middleware import chain_log
from benchhand_core.middleware import findings as codes
from benchhand_core.middleware.provenance import place_refusals, without_stamp
from benchhand_core.middleware.step import NO_PROVIDER_RAN, CallState, Envelope
from benchhand_core.record.finding import Finding, Severity


class ChainPass(StrEnum):
    """The pass of the chain a step acts in."""

    inbound = "inbound"
    outbound = "outbound"
    commit = "commit"


@dataclass(frozen=True)
class StepFailure:
    """One step that raised: the step's name in ``ChainSteps``, the pass and the exception."""

    step: str
    chain_pass: ChainPass
    error: Exception

    def subject(self) -> str:
        return f"chain.{self.step}"

    def where(self) -> str:
        return f"{self.step}.{self.chain_pass}"


_STOPPING_STEPS = ("validation", "policy")
"""The steps whose inbound failure stops the call before the body (FR-032)."""


_WARNING_OUTCOMES = {
    "policy": "the outcome is kept",
    "audit": "this call's audit entry is not written",
    "provenance": "the result carries no provenance stamp",
    "cache": "nothing is stored",
}


def step_failed(call: CallState, failure: StepFailure, *, body_ran: bool) -> Envelope | None:
    """Give ``call`` the outcome of FR-061's row for ``failure``. Return the error envelope that stops the call
    for an inbound validation or policy failure, else None. An inbound cache failure so runs as a miss."""
    if failure.chain_pass is ChainPass.inbound and failure.step in _STOPPING_STEPS:
        return _stopped(failure)
    if failure.step == "validation":
        _withhold_payload(call, failure, body_ran=body_ran)
    elif failure.step == "telemetry":
        chain_log.write(call, codes.TELEMETRY_FAILED, failure.where(), failure.error)
    else:
        if failure.step == "provenance" and call.envelope is not None:
            call.envelope = without_stamp(call.envelope)
            place_refusals(call)  # the step's own placement was undone with its other changes (FR-065)
        call.add_finding(_warning(failure))
    return None


def tool_failed(call: CallState, error: Exception) -> Envelope:
    """The envelope of a tool body that raised, with its line in the chain log. A body runs only for a known
    tool, so the subject is its descriptor's name."""
    name = codes.DISPATCH_SUBJECT if call.descriptor is None else call.descriptor.name
    chain_log.write(call, codes.TOOL_FAILED, "tool.body", error)
    message = f"The tool {name} failed unexpectedly ({type(error).__name__})."
    finding = codes.chain_finding(codes.TOOL_FAILED, Severity.error, name, message)
    # The body's report survives the failure (``_run_body`` restores it), so a provider the body started cold before
    # it raised still makes the result cold (spec 008, FR-003).
    warm = warm_report(call.report.uses)
    if warm.reason is None:  # the contract has no null reason: an all-warm result leaves it out
        return Envelope(status=EnvelopeStatus.error, warm=warm.warm, findings=[finding], next_actions=[])
    return Envelope(
        status=EnvelopeStatus.error,
        warm=warm.warm,
        warm_reason=warm.reason,
        findings=[finding],
        next_actions=[],
    )


def already_cut(call: CallState) -> Envelope:
    """The error envelope of a tool body whose result already carries the cut's marks (``truncated`` or a
    ``synthetic`` finding), which only the chain's own cut sets. The result is withheld whole, so a verdict that
    contradicts the payload the body kept back never reaches the caller."""
    name = codes.DISPATCH_SUBJECT if call.descriptor is None else call.descriptor.name
    message = f"The tool {name} returned a result that was already cut; the result is withheld."
    finding = codes.chain_finding(codes.RESULT_ALREADY_CUT, Severity.error, name, message)
    return Envelope(
        status=EnvelopeStatus.error,
        warm=True,
        warm_reason=NO_PROVIDER_RAN,
        findings=[finding],
        next_actions=[],
    )


def arguments_changed(step: str) -> Envelope:
    """The error envelope of a call whose inbound step ``step`` changed the validated arguments or input in place,
    which FR-067 forbids: the body doesn't run, so no result is credited to arguments it never got (bhn-gs4g4)."""
    message = f"The {step} step changed the validated arguments; the tool did not run."
    finding = codes.chain_finding(codes.ARGUMENTS_CHANGED, Severity.error, f"chain.{step}", message)
    return Envelope(
        status=EnvelopeStatus.error,
        warm=True,
        warm_reason=NO_PROVIDER_RAN,
        findings=[finding],
        next_actions=[],
    )


def limits_refused(findings: Sequence[Finding]) -> Envelope:
    """The error envelope of a call on a project whose ``benchhand.toml`` the session bound after start and whose
    limits can't be known: a file that gave no layer, or a limit set to a value that can't be applied. The tool
    doesn't run, as a command isn't run by the same rule (spec 009, FR-073). ``findings`` are the loader's or the
    resolver's own, which name the file and the key and never quote a value."""
    return Envelope(
        status=EnvelopeStatus.error,
        warm=True,
        warm_reason=NO_PROVIDER_RAN,
        findings=list(findings),
        next_actions=[],
    )


def _stopped(failure: StepFailure) -> Envelope:
    message = f"The {failure.step} step failed unexpectedly ({_type_name(failure)}); the tool did not run."
    if failure.step == "validation":
        finding = codes.chain_finding(codes.VALIDATION_FAILED, Severity.error, failure.subject(), message)
    else:
        finding = codes.chain_finding(codes.POLICY_FAILED, Severity.error, failure.subject(), message)
    return Envelope(
        status=EnvelopeStatus.error,
        warm=True,
        warm_reason=NO_PROVIDER_RAN,
        findings=[finding],
        next_actions=[],
    )


def _withhold_payload(call: CallState, failure: StepFailure, *, body_ran: bool) -> None:
    """FR-061, outbound validation: the status stays, the unchecked payload is withheld, and an error says
    whether the body ran."""
    if call.envelope is not None:
        withheld = call.envelope.model_copy(update={"payload": None})
        withheld.__pydantic_fields_set__.discard("payload")  # omitted on the wire, never a null
        call.envelope = withheld
    ran = "the tool ran" if body_ran else "the tool did not run"
    message = (
        f"The validation step failed checking the result ({_type_name(failure)}); {ran}, "
        "and its payload is withheld."
    )
    call.add_finding(codes.chain_finding(codes.VALIDATION_FAILED, Severity.error, failure.subject(), message))


def _warning(failure: StepFailure) -> Finding:
    outcome = _WARNING_OUTCOMES[failure.step]
    if failure.step == "cache" and failure.chain_pass is ChainPass.inbound:
        outcome = "the tool runs as a cache miss"
    message = (
        f"The {failure.step} step failed on the {failure.chain_pass} pass ({_type_name(failure)}); {outcome}."
    )
    subject = failure.subject()
    match failure.step:
        case "policy":
            return codes.chain_finding(codes.POLICY_FAILED, Severity.warning, subject, message)
        case "audit":
            return codes.chain_finding(codes.AUDIT_NOT_WRITTEN, Severity.warning, subject, message)
        case "provenance":
            return codes.chain_finding(codes.PROVENANCE_NOT_STAMPED, Severity.warning, subject, message)
        case _:  # cache
            return codes.chain_finding(codes.CACHE_FAILED, Severity.warning, subject, message)


def _type_name(failure: StepFailure) -> str:
    return type(failure.error).__name__
