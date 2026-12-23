# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The transition's approval: the gate decision a step resolves to, its evidence, and the voids and repeats it refuses.

Split out of `benchhand_core.flow.transition`, which re-exports every name here that its callers use."""

from __future__ import annotations

import dataclasses

from benchhand_contracts import Finding
from benchhand_contracts.models.envelope.envelope_schema import EnvelopeNextAction, EnvelopeStatus
from benchhand_contracts.models.flow.activation_schema import Kind
from benchhand_contracts.models.flow.flow_schema import FlowEdge, GateTransition
from benchhand_contracts.models.record.change_impact_schema import RecheckStatus
from benchhand_contracts.models.record.common_schema import Outcome
from benchhand_contracts.models.record.decision_schema import GateDecision

from benchhand_core.flow.activation import (
    FAILED_NOT_DERIVED,
    FULL_CHECK_BUNDLE,
    interval_facts,
    sealed_refusal,
)
from benchhand_core.flow.approval_scope import item_scope
from benchhand_core.flow.decision_request import (
    CHECKS_TOOL,
    TRANSITION_TOOL,
    IntervalFacts,
    RequestContext,
    accepting_decision,
    decision_for_request,
    provisional_for_request,
)
from benchhand_core.flow.decision_writer import GateDecisionError
from benchhand_core.flow.files import root_path
from benchhand_core.flow.findings import RECHECK_INCOMPLETE, VOID_NOT_ACTIVE
from benchhand_core.flow.gates import DerivedGate, counted_gate_decisions
from benchhand_core.flow.snapshot import Sealed, mismatched_paths, read_sealed
from benchhand_core.flow.transition_state import (
    _FREEZE_EDGE,
    _NO_DIGEST,
    _RECORDED_STATES,
    _SETTLED_STATES,
    FlowResult,
    TransitionState,
    _asks,
    _bare_context,
    _describe,
    _gate,
    _gate_decisions,
    _listing,
    _own_on,
    _refused,
    _stage,
    _step_call,
    _voiding,
    _withdrawing,
)
from benchhand_core.record import documents
from benchhand_core.record.errors import RecordError
from benchhand_core.record.evidence.reader import BuiltVersionError, SealedFolder, version_digest
from benchhand_core.record.finding import error
from benchhand_core.record.model import Decision
from benchhand_core.storage.parts import NOT_SEALED

_NO_EVIDENCE = (
    "an approval needs the evidence digest of a built version, and the call names none that forms one"
)
_EVIDENCE_UNAVAILABLE_ACTION = "Name a built version in the step; the approval records its evidence digest."
_NOT_UPGRADED = (
    "an approval needs the evidence digest of a built version, and the record snapshot of the version the call "
    "names doesn't upgrade to the current record version, so it forms none; the findings after this one name each "
    "upgrade gap"
)
_NOT_UPGRADED_ACTION = (
    "Build a new version of the record as it reads now, and name it in the step: sealed history isn't edited."
)

_UNPROVED = (
    "a staged gate's human step needs the full sweep of its version to leave no between-sample interval unproved, "
    "or an accepted decision on that version that accepts them"
)
_UNPROVED_ACTION = (
    "Run the full sweep on the version until it proves every interval, or ask the user whether to accept them "
    "in a decision on that version."
)

_VOID_NOT_ACTIVE = "a VOID withdraws its gate's active decision, and this one names another version"
_VOID_NOT_ACTIVE_ACTION = "Ask the user, then name the version of the gate's active decision."
_RECHECK_INCOMPLETE = (
    "the latest comparison couldn't read every input, so a gate over a stage of its window doesn't pass"
)
_RECHECK_INCOMPLETE_ACTION = (
    "Make every input of the comparison readable and compare again; "
    "the gate passes once the window is complete."
)


def _request_context(call: TransitionState, digest: str | None, sealed: Sealed | None) -> RequestContext:
    """What the request rules read: the record's gate decisions, the evidence digest, the approval scope, the
    items of the record as read under the lock with their model sources and cited files as they read now, and the
    listing a human gate shows, read from the same record and scope (spec 012, FR-065), and each file the scope relies
    on that the record snapshot of the request's version holds otherwise, which refuses the approval (FR-024,
    FR-066). With no digest the rules read a placeholder, and no decision they build is written."""
    assert call.record is not None
    root = root_path(call.boundary.root)
    scope = item_scope(root, call.record)
    listing = _listing(call, scope, digest)
    return RequestContext(
        call.flow.flow,
        call.policy,
        _stage(call) or call.record.product.flow.stage,
        _gate_decisions(call.record),
        digest or _NO_DIGEST,
        call.today.isoformat(),
        scope=scope,
        listing=listing,
        mismatched=mismatched_paths(root, sealed, call.record, scope) if sealed is not None else (),
        pending=frozenset(void.id for void in call.voids),
    )


def _intervals(call: TransitionState) -> IntervalFacts | None:
    """What the full check of the request's version left of the between-sample intervals, with the record's
    acceptances of them (FR-011); None without a full check whose sweep was assessed."""
    assert call.record is not None
    sealed = call.sealed.get(call.request.version or "")
    return interval_facts(call.record, None if sealed is None else sealed.full_check)


def _digest(call: TransitionState) -> str | None:
    """The evidence digest of the built version the call names (FR-032), from the folder `_load` checked; None when
    it names none, its folder's read refused, or none forms."""
    checked = call.checked
    if not isinstance(checked, SealedFolder) or call.record is None:
        return None
    root = root_path(call.boundary.root)
    try:
        return version_digest(root, call.record, checked, legacy_record=call.legacy_record).digest
    except RecordError:
        return None


def _snapshot(call: TransitionState) -> Sealed | None:
    """The record snapshot of the version the call names, from the folder `_load` checked when it lies under hw/;
    None when it names none, its folder's read refused, or the snapshot doesn't read or check."""
    checked, version = call.checked, call.request.version
    if version is None or call.record is None or isinstance(checked, BuiltVersionError):
        return None
    root = root_path(call.boundary.root)
    found = read_sealed(root, call.record, checked or version, legacy_record=call.legacy_record)
    call.snapshot_gaps = () if isinstance(found, Sealed) else found.gaps
    return found if isinstance(found, Sealed) else None


def _approval_refusal(call: TransitionState, refusal: GateDecisionError) -> FlowResult:
    reason = f"gate {call.edge.gate if call.edge else ''}: {refusal.finding.message}"
    return _refused(call, reason, refusal.next_actions, refusal.findings(), refusal.gate_view)


def _decision_refusal(call: TransitionState, edge: FlowEdge) -> FlowResult:
    """A request with a `decision` that no step here takes (the release step, or a VOID on an edge with no recorded
    step) is refused before any edge moves, a plain one too."""
    if edge.gate is None:
        reason = f"a request with a decision is not taken by this call, so the stage does not move along {_describe(edge)}"
        return _refused(call, reason, [_step_call(call, edge, "Repeat the step without a decision")])
    reason = f"a request with a decision records no approval, so gate {edge.gate} stays open"
    return _refused(call, reason, [_step_call(call, edge, "Ask the user, then repeat the step")])


def _unavailable(upgrade_gap: bool) -> Finding:
    """The refusal of FR-068: no built version forms the evidence digest an approval records. With `upgrade_gap`,
    the version names a prototype snapshot that migrate's rules can't upgrade (px53.3 G3)."""
    return error(
        "approval.evidence_unavailable",
        documents.DECISIONS_DIR,
        _NOT_UPGRADED if upgrade_gap else _NO_EVIDENCE,
        pointer="/version",
        action=_NOT_UPGRADED_ACTION if upgrade_gap else _EVIDENCE_UNAVAILABLE_ACTION,
    )


def _no_evidence(call: TransitionState, edge: FlowEdge) -> FlowResult:
    """The refusal of a step whose version forms no evidence digest: its finding, then each upgrade gap of the
    version's snapshot, the migrate rule's own finding."""
    gaps = call.snapshot_gaps
    reason = _NOT_UPGRADED if gaps else _NO_EVIDENCE
    findings = [_unavailable(bool(gaps)), *gaps]
    return _refused(call, reason, [_step_call(call, edge, "Name a built version in the step")], findings)


def _check_approval(call: TransitionState) -> FlowResult | None:
    """Build the gate decision the call records, or refuse it. A plain edge has none (FR-009). The gate's kind picks
    its step (research R9): a single human gate's human step, or a staged gate's provisional or human step."""
    edge = call.edge
    assert edge is not None and call.context is not None
    if call.request.decision is not None:  # STUB(bhn-9fbb): the release step
        if _voiding(call) and call.recorded and edge.gate is not None:
            return _user_void(call)
        return _decision_refusal(call, edge)
    if edge.gate is None:
        return None
    gate = next(found for found in call.context.gates if found.id == edge.gate)
    unchecked = _recheck_incomplete(call, gate)
    if unchecked is not None:
        return unchecked
    if gate.kind is Kind.provisional_full_human and (edge.from_, edge.to) == _FREEZE_EDGE:
        reason = f"the design freeze edge takes a single human gate, and gate {gate.id} is staged, so it takes no step"
        return _refused(call, reason, ())
    return _GATE_STEPS[gate.kind](call, gate)


def _recheck_incomplete(call: TransitionState, gate: DerivedGate) -> FlowResult | None:
    """Refuse a step on a gate over a stage of spec 013's incomplete recheck window (FR-070, FR-076): the latest
    comparison couldn't read an input, so the gate doesn't pass, even when the currency fact reads true. A complete
    window, or none, refuses nothing. A VOID the user names is not a step that passes the gate, so it isn't
    judged here."""
    window = call.facts.recheck_window()
    if window is None or window.status is not RecheckStatus.incomplete or gate.stage not in window.stages:
        return None
    finding = error(
        RECHECK_INCOMPLETE,
        documents.manufacturing("selection").path,
        _RECHECK_INCOMPLETE,
        subject=gate.id,
        action=_RECHECK_INCOMPLETE_ACTION,
    )
    reason = f"gate {gate.id} is over {gate.stage.value}, a stage of an incomplete recheck window, so it doesn't pass"
    return _refused(call, reason, (), [finding])


def _user_void(call: TransitionState) -> FlowResult | None:
    """The decision of a VOID the user names on a staged gate's recorded step (FR-017): it needs the user's approval,
    and the request rules refuse one without. It withdraws the provisional decision of the gate and version, which
    the gate's active state rests on: a VOID on any other version is refused (`_void_elsewhere`)."""
    assert call.edge is not None
    gate = _gate(call, call.edge.gate or "")
    if gate is None or gate.version != call.request.version:
        return _void_elsewhere(call, gate)
    try:
        built = decision_for_request(_bare_context(call), call.request)
    except GateDecisionError as refusal:
        return _approval_refusal(call, refusal)
    call.decision = _withdrawing(call, built)
    if call.decision is None:
        return _no_evidence(call, call.edge)
    return _other_edge(call, call.decision.front) or _not_active(call, gate, call.decision.front)


def _not_active(call: TransitionState, gate: DerivedGate, front: object) -> FlowResult | None:
    """Refuse a VOID that withdraws another provisional decision than the one a provisional gate rests on."""
    withdraws = getattr(front, "supersedes", None) or ()
    if gate.state not in _RECORDED_STATES or gate.decision in withdraws:
        return None
    return _void_elsewhere(call, gate)


def _void_elsewhere(call: TransitionState, gate: DerivedGate | None) -> FlowResult:
    """The refusal of a VOID the user names on a version, or a decision, that the gate's active state doesn't rest
    on, such as an old version's step after the gate was taken again on a new one: the VOID would withdraw
    nothing the gate counts, yet void the gate (FR-017). The next action is the VOID of the active version."""
    assert call.edge is not None
    active = None if gate is None else gate.version
    reason = (
        f"gate {call.edge.gate}'s active decision is on {active}, so a VOID on {call.request.version} "
        "withdraws nothing it rests on"
    )
    finding = error(
        VOID_NOT_ACTIVE,
        documents.DECISIONS_DIR,
        _VOID_NOT_ACTIVE,
        pointer="/version",
        action=_VOID_NOT_ACTIVE_ACTION,
    )
    if active is None:
        return _refused(call, reason, (), [finding])
    action = EnvelopeNextAction(
        tool=TRANSITION_TOOL,
        arguments={"to": call.edge.to.value, "version": active, "decision": "void"},
        reason=f"Ask the user, then withdraw the active decision on {active}: {_describe(call.edge)}.",
        needs_user=True,
    )
    return _refused(call, reason, [_own_on(call, action, active)], [finding])


def _human_approval(call: TransitionState, gate: DerivedGate) -> FlowResult | None:
    """The human step's decision. The decision writer's request rules judge the approval: the step needs the user's,
    unless its mode is `auto` or it is agent-owned, when the engine records channel `auto` (FR-011); no approval, a
    blank one and a declined one leave the gate open (FR-012)."""
    edge = call.edge
    assert edge is not None
    unsealed, sealed = _approval_snapshot(call, edge)
    if unsealed is not None:
        return unsealed
    # An approval binds a version whose snapshot read and checked: with none, no digest stands (FR-066, FR-068).
    digest = _digest(call) if sealed is not None else None
    context = _request_context(call, digest, sealed)
    call.listing = context.listing
    if gate.kind is Kind.provisional_full_human:  # a staged gate's human step cites the packets it decided on
        found = call.sealed.get(call.request.version or "")
        evidence = () if found is None else (*found.evidence, *found.full_evidence)
        context = dataclasses.replace(context, evidence=evidence, intervals=_intervals(call))
    try:  # without a digest the rules still judge the approval first; no decision built here is ever written
        call.decision = decision_for_request(context, call.request)
    except GateDecisionError as refusal:
        if digest is None and refusal.code == "approval.view_stale":  # no view of evidence that doesn't form
            return _no_evidence(call, edge)
        return _approval_refusal(call, refusal)
    return _other_edge(call, call.decision.front) or _evidence_refusal(call, digest)


def _approval_snapshot(call: TransitionState, edge: FlowEdge) -> tuple[FlowResult | None, Sealed | None]:
    """The record snapshot the human step binds, read only for a version spec 003's sealed-version reader accepts
    (`sealed_refusal`; 003 FR-016, FR-024). A version the reader finds no seal of, such as a build only staged, has
    none, so no evidence digest forms and the step is refused with `approval.evidence_unavailable` once the request
    rules judged its approval (FR-068). Any other refusal of the reader, a collided label or a version whose
    manifest or outputs don't verify, refuses the step at once with the reader's findings, its code first: nothing
    is written and the stage stays. A call that names no version binds no snapshot."""
    version = call.request.version
    if version is None or call.record is None:
        return None, None
    root = root_path(call.boundary.root)
    refused = sealed_refusal(root, call.record, version, legacy_record=call.legacy_record)
    if not refused:
        return None, _snapshot(call)
    if all(found.code == NOT_SEALED for found in refused):
        _snapshot(call)  # read for its upgrade gaps alone, which the refusal names (px53.3 G3)
        return None, None
    reason = (
        f"{refused[0].code}: spec 003's sealed-version reader refuses {version}, so gate {edge.gate} takes no "
        "approval on it and the stage stays"
    )
    action = _step_call(
        call, edge, "Resolve the version's seal, or name a sealed version, then repeat the step"
    )
    return _refused(call, reason, [action], refused), None


def _other_edge(call: TransitionState, front: object) -> FlowResult | None:
    """Refuse a decision, written or found, that isn't a gate decision of the step's own gate and edge: the stage
    moves only with the decision that names the edge it takes (FR-018)."""
    edge = call.edge
    assert edge is not None
    transition = getattr(front, "transition", None)
    named = (transition.from_, transition.to) if isinstance(transition, GateTransition) else None
    if isinstance(front, GateDecision) and front.gate == edge.gate and named == (edge.from_, edge.to):
        return None
    reason = f"the decision the step resolves to is not gate {edge.gate}'s on {_describe(edge)}"
    return _refused(call, reason, [_step_call(call, edge, "Name the step's own edge with `to`")])


def _evidence_refusal(call: TransitionState, digest: str | None) -> FlowResult | None:
    """The refusal of a decision no built version forms an evidence digest for (FR-068); None when one does."""
    if digest is not None:
        return None
    assert call.edge is not None
    return _no_evidence(call, call.edge)


def _staged_step(call: TransitionState, gate: DerivedGate) -> FlowResult | None:
    """A staged gate's step. On its recorded step, the human step is the one a call with an approval takes, and the
    one a call without takes once the provisional decision is on its version and the full check passed there, as an
    agent-owned human step needs no approval (FR-011); any other call there is a replay of the provisional step. An
    edge out of the stage is the provisional step (spec 012, FR-062), and a repeat of a human step that approved the
    gate changes nothing. No step is taken on a version that failed a check for good (FR-072)."""
    assert call.edge is not None
    failed = _failed_version(call, gate)
    if failed is not None:
        return failed
    if call.recorded and gate.state in _SETTLED_STATES:
        return _approved_repeat(call, gate)
    if call.recorded and (call.request.approval is not None or _human_due(call, gate)):
        return _human_opens(call, gate) or _sweep_unproved(call, gate) or _human_approval(call, gate)
    call.step = "provisional"
    return _provisional_approval(call, gate)


def _human_due(call: TransitionState, gate: DerivedGate) -> bool:
    """Whether the recorded step's human step is the one due: its provisional decision is on the request's version,
    for this gate and edge, and the full check passed there."""
    return gate.state == "full_passed" and gate.version is not None and gate.version == call.request.version


def _approved_repeat(call: TransitionState, gate: DerivedGate) -> FlowResult:
    """A repeat of the human step that approved a staged gate on this edge: on the approved version it writes
    nothing and gives the approval's id; on another version it is refused, since the gate is already passed."""
    assert call.edge is not None
    if gate.version == call.request.version:
        return FlowResult(EnvelopeStatus.ok, _stage(call), decision_id=gate.decision)
    reason = (
        f"gate {gate.id} is approved on {gate.version} for {_describe(call.edge)}, so it takes no other step"
    )
    return _refused(call, reason, ())


def _failed_version(call: TransitionState, gate: DerivedGate) -> FlowResult | None:
    """Refuse a step on a version whose full check failed, or that holds a failed applicable result a rerun never
    clears (`VersionFacts.failed`): that version is ineligible for good, and only a new one can pass the gate
    (FR-072). A repeat of its provisional step would otherwise find the recorded decision."""
    version = call.request.version
    sealed = call.sealed.get(version or "")
    if sealed is None:
        return None
    if sealed.full_check is not None and sealed.full_check.status is Outcome.fail:
        reason = (
            f"the full check of {version} failed, so gate {gate.id} can't pass on it; only a new version can"
        )
    elif FAILED_NOT_DERIVED in sealed.version.failed:
        reason = (
            f"the failed checks of {version} can't be told, as a check bundle's manifest doesn't read or a failed "
            f"bundle's check can't be told, so gate {gate.id} can't pass on it"
        )
    elif sealed.version.failed:
        checks = ", ".join(sealed.version.failed)
        reason = (
            f"{version} failed {checks} for good, so gate {gate.id} can't pass on it; only a new version can"
        )
    else:
        return None
    return _refused(call, reason, ())


def _sweep_unproved(call: TransitionState, gate: DerivedGate) -> FlowResult | None:
    """Refuse a staged gate's human step, before any gate view is offered, unless the full check of its version has
    sweep facts that leave no between-sample interval unproved, or the record holds an accepted decision on that
    same version that accepts the ones left (FR-016, FR-011). One on another version accepts none. This holds
    whatever the flow's sweep requirement says, and a sweep not assessed is refused even with an acceptance."""
    facts = _intervals(call)
    if facts is not None and (not facts.left or accepting_decision(facts, call.request.version) is not None):
        return None
    finding = error(
        "approval.unproved_intervals",
        documents.DECISIONS_DIR,
        _UNPROVED,
        pointer="/version",
        action=_UNPROVED_ACTION,
    )
    reason = (
        f"the human step of gate {gate.id} needs a full sweep on {gate.version} with no interval unproved, "
        "or a decision on that version that accepts them"
    )
    return _refused(call, reason, (), [finding])


def _human_opens(call: TransitionState, gate: DerivedGate) -> FlowResult | None:
    """Refuse a staged gate's human step unless it names the provisional version and the full check passed there:
    a full check on another version doesn't count (FR-015)."""
    assert call.edge is not None
    if call.request.version != gate.version:
        reason = f"the human step of gate {gate.id} decides on its provisional version {gate.version}"
        action = EnvelopeNextAction(
            tool=TRANSITION_TOOL,
            arguments={"to": call.edge.to.value, "version": gate.version},
            reason=f"Take the human step on the provisional version: {_describe(call.edge)}.",
            needs_user=_asks(call, call.edge),
        )
        return _refused(call, reason, [_own_on(call, action, gate.version)])
    if gate.state != "full_passed":
        reason = f"the human step of gate {gate.id} opens only after the full check passes on {gate.version}"
        action = EnvelopeNextAction(
            tool=CHECKS_TOOL,
            arguments={"version": gate.version, "check": FULL_CHECK_BUNDLE},
            reason=f"Run the full check on {gate.version}; the human step of gate {gate.id} opens once it passes.",
            needs_user=False,
        )
        return _refused(call, reason, [_own_on(call, action, gate.version)])
    return None


def _provisional_approval(call: TransitionState, gate: DerivedGate) -> FlowResult | None:
    """The provisional step's decision, which the engine records itself with channel `auto` on the named version
    whose required fast checks passed and are current, citing their result files (FR-014). A replay for the same
    gate and version revalidates those checks and finds the recorded decision, so nothing new is recorded (spec 012,
    FR-023, FR-070), as long as the gate still counts that decision. Like an approval, it binds a version whose
    snapshot read and checked (FR-066, FR-068): once the request's approval and version pass, a version with no
    digest is refused before its prerequisites are judged."""
    assert call.edge is not None
    digest = _digest(call) if _snapshot(call) is not None else None
    if digest is None and call.request.approval is None and call.request.version is not None:
        return _no_evidence(call, call.edge)
    sealed = call.sealed.get(call.request.version or "")
    context = dataclasses.replace(
        _request_context(call, digest, None),
        version=None if sealed is None else sealed.version,
        evidence=() if sealed is None else sealed.evidence,
    )
    try:
        decided = provisional_for_request(context, call.request)
    except GateDecisionError as refusal:
        return _approval_refusal(call, refusal)
    if isinstance(decided, Decision):
        call.decision = decided
        return _other_edge(call, decided.front)
    call.found = decided.id
    return _other_edge(call, decided) or _no_longer_counts(call, gate, decided)


def _no_longer_counts(call: TransitionState, gate: DerivedGate, found: GateDecision) -> FlowResult | None:
    """Refuse a replay of the provisional decision `found` that the derived gate state no longer counts for this
    gate, edge and version, such as one a pending VOID withdrew or a later decision supersedes, by the replay's own
    rule (`counted_gate_decisions`): the stage never moves on a decision the next read rejects, and the result never
    names a withdrawn one (FR-018). A gate whose human step approved the same edge and version still counts it."""
    edge = call.edge
    assert edge is not None and call.record is not None
    superseded = any(
        front.id == found.id and dropped for front, dropped in counted_gate_decisions(call.flow, call.record)
    )
    counts = (
        not superseded
        and gate.state in (*_RECORDED_STATES, *_SETTLED_STATES)
        and (gate.decision == found.id or gate.state in _SETTLED_STATES)
        and gate.version == found.version
        and gate.transition == (edge.from_.value, edge.to.value)
    )
    if counts:
        return None
    reason = (
        f"gate {gate.id} reads {gate.state}, so its provisional decision {found.id} on {found.version} "
        f"no longer counts and the stage stays"
    )
    if superseded:
        reason = f"a later decision of gate {gate.id} supersedes its provisional decision {found.id}, so the stage stays"
    return _refused(call, reason, ())


_GATE_STEPS = {Kind.single_human: _human_approval, Kind.provisional_full_human: _staged_step}
