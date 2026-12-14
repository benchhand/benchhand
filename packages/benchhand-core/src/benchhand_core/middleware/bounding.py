# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The call site of spec 008's cut (FR-063, research R17). The chain calls ``cut`` after the outbound provenance
step and before the outbound audit, policy and validation steps. On the MCP surface ``cut`` calls spec 008's
``bound`` with the bound less ``CHAIN_RESERVE_BYTES``: it orders the findings, refreshes the guidance, and cuts the
result when it is over. A result whose kept parts don't fit is sent as the fallback (``fallback.py``). The cut
can't raise into the transport: when it fails, the result is the error ``chain.result.cut_failed``. On the command
line, where nothing is cut, ``cut`` calls the builder's ``refresh_guidance()`` itself (spec 008 FR-036; spec 011
FR-028, FR-063), so the findings present at this point set the order and the guidance. The debug surface prints the
result with neither a cut nor a refresh (spec 011 FR-028). Each finding keeps the owner it had. Findings the steps
add after this point are appended and carry ``after_cut: true`` (``marks_later``)."""

from __future__ import annotations

from typing import TYPE_CHECKING

from benchhand_contracts import violations
from benchhand_contracts.envelope import ENVELOPE_SCHEMA_ID
from benchhand_contracts.models.envelope.envelope_schema import EnvelopeStatus

from benchhand_core.envelope import refresh_guidance
from benchhand_core.envelope.limits import RESULT_BOUND_BYTES
from benchhand_core.middleware import chain_log
from benchhand_core.middleware import findings as codes
from benchhand_core.middleware.findings import CHAIN_RESERVE_BYTES, holds_findings, owners_after
from benchhand_core.middleware.step import NO_PROVIDER_RAN, CallContext, CallState, Envelope, Surface
from benchhand_core.record.finding import Severity

if TYPE_CHECKING:
    from benchhand_core.envelope.store import ResultStore

REFRESHING_SURFACES = frozenset({Surface.mcp, Surface.cli})
"""The surfaces whose results the cut call site refreshes. Debug prints the result as the steps left it."""


def bound(envelope: Envelope, context: CallContext, store: ResultStore | None = None) -> Envelope:
    """The envelope as the MCP surface sends it: whole when it fits the bound less the chain's reserve, else its
    cut part, or the fallback when the parts spec 008 keeps whole don't fit (FR-063). The whole of a result that
    was cut is saved in ``store``, the process's store unless the chain holds its own."""
    # Both import the result store, which imports this package, so they load when a call is cut.
    from benchhand_core.envelope import bounded  # noqa: PLC0415
    from benchhand_core.middleware.fallback import fallback  # noqa: PLC0415

    if not _meets_contract(envelope):
        return envelope  # outbound validation reports it
    budget = RESULT_BOUND_BYTES - CHAIN_RESERVE_BYTES
    cut = bounded.bound(envelope, context, budget, store=store)
    if cut.fit is not bounded.Fit.does_not_fit:
        return cut.envelope
    if cut.truncated is None:
        raise ValueError("spec 008's cut gave no truncation for a result that doesn't fit")
    return fallback(cut.envelope, cut.truncated, budget)


def marks_later(call: CallState, *, send: bool) -> bool:
    """Whether the findings steps add after the cut carry ``after_cut: true``: on a surface that refreshes, for a
    result that is sent. A job's final result is kept and not sent, and the debug surface neither cuts nor
    refreshes (FR-028; plan A9)."""
    return send and call.context.surface in REFRESHING_SURFACES


def cuts(context: CallContext) -> bool:
    """Whether a call in ``context`` is cut: only one that came through the MCP surface is."""
    return context.surface is Surface.mcp


def refreshes(call: CallState) -> bool:
    """Whether the cut call site refreshes the call's envelope, with the findings the steps added appended: on a
    refreshing surface, for a result that then meets the envelope contract. A malformed result, from a body or a
    step, stays as it is, so outbound validation reports it rather than a refresh repairing it or failing on it
    (spec 011 FR-037)."""
    envelope = call.envelope
    if envelope is None or call.context.surface not in REFRESHING_SURFACES:
        return False
    if not holds_findings(envelope.findings):
        return False
    appended = envelope.model_copy(update={"findings": [*envelope.findings, *call.added]})
    return _meets_contract(appended)


def _meets_contract(envelope: Envelope) -> bool:
    """Whether ``envelope`` holds a list of findings and meets the envelope contract."""
    if not holds_findings(envelope.findings):
        return False
    try:
        return not violations(ENVELOPE_SCHEMA_ID, envelope.to_wire())
    except ValueError:  # a value the wire form can't hold
        return False


def cut(call: CallState, *, refresh: bool, send: bool = True, store: ResultStore | None = None) -> None:
    """Refresh the order and guidance of the call's envelope when ``refresh`` holds, the answer of ``refreshes``
    (spec 008 FR-036), then cut it when ``send`` holds and the call came through the MCP surface. A job's final
    result is kept, not sent, so its finalise pass gives ``send`` false (spec 011 FR-062). Findings the steps add
    after this point are appended, so they change neither."""
    before = call.envelope
    if before is None:
        return
    rebuilt = _rebuilt(before) if refresh else None
    held = before if rebuilt is None else rebuilt
    if send and cuts(call.context):
        after = _sent(call, held, store)
    else:
        after = held if rebuilt is None else _refreshed(rebuilt)
    if after is not before:
        origin = before if rebuilt is None else rebuilt
        call.finding_owners = owners_after(origin.findings, call.owners_of_findings(), after.findings)
    call.envelope = after


def _sent(call: CallState, envelope: Envelope, store: ResultStore | None) -> Envelope:
    """``bound`` of ``envelope``, or the error that stands in for a cut that raised, with its line in the chain
    log: no exception reaches the transport, and no uncut result goes out in place of the cut."""
    try:
        return bound(envelope, call.context, store)
    except Exception as error:  # noqa: BLE001 - FR-063: whatever the cut raises, the reply stays inside the bound
        chain_log.write(call, codes.RESULT_CUT_FAILED, "cut", error)
        return _cut_failed()


def _cut_failed() -> Envelope:
    message = "The result could not be cut to fit the bound, so none of it is sent. The command line prints it whole."
    finding = codes.chain_finding(codes.RESULT_CUT_FAILED, Severity.error, "chain.result", message)
    return Envelope(
        status=EnvelopeStatus.error,
        warm=True,
        warm_reason=NO_PROVIDER_RAN,
        findings=[finding],
        next_actions=[],
    )


def _rebuilt(envelope: Envelope) -> Envelope | None:
    """``envelope`` with each finding rebuilt through its model's validation, so a wire-valid finding that skipped
    it, with a string where the enum belongs, sorts like any other. None when a finding fails the rebuild, so the
    result is left for outbound validation."""
    try:
        rebuilt = [
            type(finding).model_validate(finding.model_dump(mode="json", exclude_unset=True, warnings=False))
            for finding in envelope.findings
        ]
    except ValueError:  # a finding its model refuses
        return None
    return envelope.model_copy(update={"findings": rebuilt})


def _refreshed(envelope: Envelope) -> Envelope:
    """``envelope`` with its order and guidance re-derived, or as it is when the builder refuses it."""
    try:
        return refresh_guidance(envelope)
    except ValueError:
        return envelope
