# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The call site of spec 008's cut (FR-063, research R17). The chain calls ``cut`` after the outbound provenance
step and before the outbound audit, policy and validation steps. On the MCP surface ``cut`` calls ``bound``, which
orders the findings and refreshes the guidance as spec 008's ``bound`` does. On the command line, where nothing is
cut, ``cut`` calls the builder's ``refresh_guidance()`` itself (spec 008 FR-036; spec 011 FR-028, FR-063), so the
findings present at this point set the order and the guidance. The debug surface prints the result with neither a
cut nor a refresh (spec 011 FR-028). Each finding keeps the owner it had."""

from __future__ import annotations

from benchhand_contracts import violations
from benchhand_contracts.envelope import ENVELOPE_SCHEMA_ID

from benchhand_core.envelope import refresh_guidance
from benchhand_core.middleware.findings import holds_findings, owners_after
from benchhand_core.middleware.step import CallContext, CallState, Envelope, Surface

REFRESHING_SURFACES = frozenset({Surface.mcp, Surface.cli})
"""The surfaces whose results the cut call site refreshes. Debug prints the result as the steps left it."""


def bound(envelope: Envelope, context: CallContext) -> Envelope:
    """The envelope as the MCP surface sends it."""
    # STUB(bhn-ozek): spec 008's bound(envelope, context, budget) replaces this, with the budget less the chain's
    # reserve. Until then it keeps the one thing its result has with no cut: the builder's order and guidance.
    return _refreshed(envelope) if _meets_contract(envelope) else envelope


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


def cut(call: CallState, *, refresh: bool, send: bool = True) -> None:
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
        after = bound(held, call.context)
    else:
        after = held if rebuilt is None else _refreshed(rebuilt)
    if after is not before:
        origin = before if rebuilt is None else rebuilt
        call.finding_owners = owners_after(origin.findings, call.owners_of_findings(), after.findings)
    call.envelope = after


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
