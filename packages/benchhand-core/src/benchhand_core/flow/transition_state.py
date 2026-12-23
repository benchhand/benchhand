# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The transition's shared state: the call it checks, the result it answers, the refusal and the step calls it names.

Split out of `benchhand_core.flow.transition`, which re-exports every name here that its callers use."""

from __future__ import annotations

import dataclasses
import datetime
from collections.abc import Callable, Sequence
from dataclasses import dataclass, field
from typing import Literal

from benchhand_contracts import Finding
from benchhand_contracts.models.envelope.envelope_schema import EnvelopeNextAction, EnvelopeStatus
from benchhand_contracts.models.flow.flow_schema import FlowEdge, GateView, TransitionRequest
from benchhand_contracts.models.record.common_schema import Stage
from benchhand_contracts.models.record.decision_schema import GateDecision

from benchhand_core.flow.activation import GateContext, SealedVersion
from benchhand_core.flow.approval_scope import ItemScope
from benchhand_core.flow.boundary import WriteBoundary, WriteSession
from benchhand_core.flow.cel import FlowCel
from benchhand_core.flow.commitment_facts import BasisHistory
from benchhand_core.flow.decision_request import GUIDE_TOOL, TRANSITION_TOOL, RequestContext
from benchhand_core.flow.facts import FactReader, NoLateFacts
from benchhand_core.flow.files import root_path
from benchhand_core.flow.gate_view import build_listing
from benchhand_core.flow.gates import STAGES, DerivedGate
from benchhand_core.flow.interval_credit import credits_intervals
from benchhand_core.flow.item_states import ItemStates, Selector, item_states
from benchhand_core.flow.listing import Listing
from benchhand_core.flow.next_actions import (
    GateAction,
    asks_user,
    held_question,
    step_version,
    vetted_gate_actions,
    withdrawn_decision,
)
from benchhand_core.flow.policy import EffectivePolicy
from benchhand_core.gateflow.definition import LoadedFlow
from benchhand_core.record import documents
from benchhand_core.record.evidence.reader import BuiltVersionError, SealedFolder
from benchhand_core.record.model import Decision, Record
from benchhand_core.record.selection.refresh import RefreshPlan

PRODUCT = documents.PRODUCT.path

_NO_DIGEST = "0" * 64

# The design freeze edge, whose gate is a single human gate: its freeze check reads a human step's listing.
_FREEZE_EDGE = (Stage.design_freeze, Stage.release)


@dataclass(frozen=True)
class FlowResult:
    """What one transition gives spec 008's builder (data-model.md, `FlowResult`): the status (`ok`, `refused` or
    `error`), the stage the project is at after the call, the reason of a refusal, the findings, the next actions and
    the decision the call wrote, if any. `voided` holds the ids of the VOIDs the engine recorded itself, before the
    call's own step and in its record transaction (FR-017). `advanced` is True for a call that committed a stage
    move along an edge, and `refresh` is the kind of the selection refresh that ran after it, with its findings
    among `findings` (spec 013, FR-055). `records` is what the write session's settles did before the call's own
    step, apart from its outcome (spec 005, FR-081). `gate_view` is the gate view of a refusal that waits on the
    user's approval: the view the user is shown, with its `listing_sha256`, or the fresh one of an
    `approval.view_stale` refusal (spec 012, FR-065, FR-073). `origins` holds the id of the gate each next action
    originates from, in their order, None for one that originates from no gate: the refused step's own gate, or
    another, such as the held gate whose question a refusal puts first (spec 008, FR-016). `bindings` holds the version
    each next action is bound to, in the same order, None for the record as it reads now: a step's the version it
    names, a held gate's question that gate's recorded version, a stage's question none (`GateAction`)."""

    status: EnvelopeStatus
    stage: Stage | None
    reason: str | None = None
    findings: tuple[Finding, ...] = ()
    next_actions: tuple[EnvelopeNextAction, ...] = ()
    origins: tuple[str | None, ...] = ()
    bindings: tuple[str | None, ...] = ()
    decision_id: str | None = None
    records: tuple[Finding, ...] = ()
    gate_view: GateView | None = None
    voided: tuple[str, ...] = ()
    advanced: bool = False
    refresh: str | None = None


@dataclass
class TransitionState:
    """The one argument of every step function (research R9). The caller fills what the project gives: the write
    boundary, the loaded flow, the CEL host, the date, the late-fact reader and whether the record is a legacy one
    (the sealed history lies under hw/). `transition` copies it for the call, and the steps fill the rest: the
    call's `to`, `version` and `request`, then what they derive. The caller's own object is never changed."""

    boundary: WriteBoundary
    flow: LoadedFlow
    cel: FlowCel
    today: datetime.date
    facts: FactReader = field(default_factory=NoLateFacts)
    legacy_record: bool = False
    # Spec 013's selection refresh of the project, `SelectionRefresh(root, clock).refresh`: it runs after a
    # committed advance, under the project lock it takes itself (FR-055). None runs none.
    refresh: Callable[[], RefreshPlan] | None = None
    to: Stage | None = None
    version: str | None = None
    request: TransitionRequest = field(default_factory=TransitionRequest)
    session: WriteSession | None = None
    record: Record | None = None
    policy: EffectivePolicy | None = None
    context: GateContext | None = None
    sealed: dict[str, SealedVersion] = field(default_factory=dict)
    # The item states the commitments' currency is judged on, read once in `_load`; None for a record with no
    # commitment.
    states: ItemStates | None = None
    # The basis items of the sealed versions since each commitment (`sealed_basis.sealed_history`), set once in
    # `_load`, so each version is read once per call.
    history: BasisHistory | None = None
    # Whether the record's freeze stands on a version spec 003 sealed (`frozen_sealed`), read once in `_load`.
    frozen: bool = False
    # The open findings of spec 005's profile check (FR-059), read once per public call, in its first `_load`: the
    # preflight that vets a refusal's next actions judges them on the same findings (`_bare_preflight`).
    profile: tuple[Finding, ...] | None = None
    # The requested version's folder, re-hashed once in `_load` for the gates, the digest and the snapshot, or why
    # its read refused; None when the request names no version.
    checked: SealedFolder | BuiltVersionError | None = None
    # The upgrade gaps of the requested version's prototype snapshot, the migrate rules' findings that refused it,
    # as `_snapshot` last read it; a refusal for want of an evidence digest carries them (px53.3 G3).
    snapshot_gaps: tuple[Finding, ...] = ()
    edge: FlowEdge | None = None
    edge_index: int = 0
    step: Literal["provisional", "human"] = "human"
    recorded: bool = False
    found: str | None = None
    decision: Decision | None = None
    listing: Listing | None = None
    # The gates that read `void` on a VOID the engine can't record, the earliest stage first, and the stage the
    # first of them reopens when that is earlier than `flow.stage` (FR-017). `voids` are the engine's VOIDs the call
    # judges on, each with the id it is written under, and `read_stage` is `flow.stage` as the call read it.
    pending: tuple[DerivedGate, ...] = ()
    reopened: Stage | None = None
    voids: tuple[Decision, ...] = ()
    read_stage: Stage | None = None
    # Every gate that read `void` on a pending VOID as the call read the record, recordable or not, earliest first.
    reopening: tuple[DerivedGate, ...] = ()
    # The policy load's warnings (`flow.policy.relaxation_not_approving`, a relaxation it ignored), which the
    # call's result carries whatever its outcome.
    notes: tuple[Finding, ...] = ()
    # Whether a refusal's next actions are judged by the preflight before they are given (`_refused`). The preflight
    # that judges them runs without, so it never judges the actions of its own refusals.
    vet: bool = True


def _stage(call: TransitionState) -> Stage | None:
    """The stage the project reads at: the voided stage while a pending VOID reopens an earlier one than
    `flow.stage` (FR-017), else `flow.stage`."""
    if call.record is None:
        return None
    return call.reopened or call.record.product.flow.stage


def _failed(call: TransitionState, findings: Sequence[Finding]) -> FlowResult:
    """The call the engine can't judge or write: status `error`, with the findings."""
    return FlowResult(EnvelopeStatus.error, _stage(call), findings=tuple(findings))


def _refused(
    call: TransitionState,
    reason: str,
    next_actions: Sequence[EnvelopeNextAction | GateAction],
    findings: Sequence[Finding] = (),
    gate_view: GateView | None = None,
) -> FlowResult:
    """The refusal of FR-010: the reason, at least one next action and the stage as it is. Each step it names is
    judged by the transition's own preflight for its exact arguments, and one it refuses gives the prerequisite
    that refusal names, or nothing (`vetted_gate_actions`). With no call left to name, the next action is the
    guide. Each next action keeps the gate it originates from and the version it is bound to (`FlowResult.origins`,
    `FlowResult.bindings`): a bare one, the call's own edge's gate and the request's version."""
    given = tuple(a if isinstance(a, GateAction) else _own(call, a) for a in next_actions)
    actions = _reopened_first(call, given or (_own(call, _guide(reason)),))
    if call.vet:
        # The preflight runs every check, and every check refuses through here: imported at the call, not above.
        from benchhand_core.flow.transition import _bare_preflight

        actions = vetted_gate_actions(actions, _bare_preflight(call)) or (_own(call, _guide(reason)),)
    return FlowResult(
        EnvelopeStatus.refused,
        _stage(call),
        reason,
        tuple(findings),
        tuple(found.action for found in actions),
        tuple(found.gate for found in actions),
        tuple(found.version for found in actions),
        gate_view=gate_view,
    )


def _own(call: TransitionState, action: EnvelopeNextAction) -> GateAction:
    """`action` as one of the call's own: from its edge's gate, bound to the request's version."""
    return GateAction(action, None if call.edge is None else call.edge.gate, call.request.version)


def _own_on(call: TransitionState, action: EnvelopeNextAction, version: str | None) -> GateAction:
    """`action` as one of the call's own, bound to `version`: the one in its own arguments, which a redirected call
    names instead of the request's."""
    return GateAction(action, None if call.edge is None else call.edge.gate, version)


def _guide(reason: str) -> EnvelopeNextAction:
    return EnvelopeNextAction(tool=GUIDE_TOOL, reason=reason, needs_user=False)


def _reopened_first(call: TransitionState, actions: tuple[GateAction, ...]) -> tuple[GateAction, ...]:
    """`actions`, each once with the gate it first originates from, with the reopened gate's first step first while
    a pending VOID stands (FR-017): the call that takes the first edge through the voided gate, or else the first
    edge that leaves its stage, originating from the voided gate. A gate whose VOID the engine can't record takes no
    step, so its first action asks the user (`_check_unrecorded`)."""
    calls = [found.action for found in actions]
    distinct = tuple(found for index, found in enumerate(actions) if found.action not in calls[:index])
    first = _reopened_step(call)
    if first is None:
        return distinct
    rest = (found for found in distinct if not _same_call(found.action, first.action))
    return (dataclasses.replace(first, gate=call.reopening[0].id), *rest)


def _same_call(one: EnvelopeNextAction, other: EnvelopeNextAction) -> bool:
    """Whether two actions are one call: the same tool and arguments, and for a question the same reason too."""
    same = (one.tool, one.arguments) == (other.tool, other.arguments)
    return same and (one.tool != GUIDE_TOOL or one.reason == other.reason)


def _reopened_step(call: TransitionState) -> GateAction | None:
    if not call.reopening:
        return None
    gate = call.reopening[0]
    held = _held(call, gate.id)
    if held is not None:
        return _hold(call, held)
    edges = call.flow.flow.edges
    edge = next((e for e in edges if e.gate == gate.id), None) or next(
        (e for e in edges if e.from_ == gate.stage), None
    )
    return None if edge is None else _step_call(call, edge, "Take the reopened gate's first step")


def _describe(edge: FlowEdge) -> str:
    through = "" if edge.gate is None else f" through gate {edge.gate}"
    return f"{edge.from_.value} to {edge.to.value}{through}"


def _asks(call: TransitionState, edge: FlowEdge) -> bool:
    """Whether the step on `edge` waits for the user (`asks_user`); none does before the gate state is derived."""
    return call.context is not None and asks_user(call.context, edge)


def _gate(call: TransitionState, gate_id: str) -> DerivedGate | None:
    return None if call.context is None else next((g for g in call.context.gates if g.id == gate_id), None)


def _step_call(call: TransitionState, edge: FlowEdge, why: str) -> GateAction:
    """The `flow.transition` call that takes the step on `edge`, from its gate and bound to the version it names; on
    a gate whose pending VOID the engine can't record, which takes no step, the question for the user instead
    (`_check_unrecorded`, `_hold`)."""
    held = _held(call, edge.gate)
    if held is not None:
        return _hold(call, held)
    arguments = _step_arguments(call, edge)
    action = EnvelopeNextAction(
        tool=TRANSITION_TOOL,
        arguments=arguments,
        reason=f"{why}: {_describe(edge)}.",
        needs_user=_asks(call, edge),
    )
    return GateAction(action, edge.gate, arguments.get("version"))


def _step_arguments(call: TransitionState, edge: FlowEdge) -> dict[str, str]:
    """The arguments of the step on `edge`: its `to`, and the version a gate step names (`step_version`)."""
    version = step_version(None if edge.gate is None else _gate(call, edge.gate), call.request.version)
    return {"to": edge.to.value} | ({} if version is None else {"version": version})


def _labels(call: TransitionState, record: Record) -> set[str]:
    versions = {d.front.version for d in record.decisions.values() if isinstance(d.front, GateDecision)}
    return {label for label in (*versions, call.request.version, call.version) if label is not None}


def _requested(call: TransitionState) -> str | None:
    """The version the call names, before `_merge` fills the request: two that differ refuse there."""
    return call.request.version or call.version


def _numbered(decision: Decision, key: str) -> Decision:
    return dataclasses.replace(decision, front=decision.front.model_copy(update={"id": key}))


def _earlier(one: Stage, other: Stage) -> Stage:
    return one if STAGES.index(one) < STAGES.index(other) else other


def _with(record: Record, decision: Decision, stage: Stage) -> Record:
    """`record` with `decision` and `flow.stage` at `stage`, as a write of both would leave it."""
    product = record.product
    if product.flow.stage != stage:
        product = product.model_copy(update={"flow": product.flow.model_copy(update={"stage": stage})})
    return dataclasses.replace(record, decisions={**record.decisions, decision.id: decision}, product=product)


# The states of a staged gate whose recorded edge is a step still to take, and the state of one whose human step
# approved it, so a repeat of that step on its version changes nothing.
_RECORDED_STATES = ("provisional", "full_passed")
_SETTLED_STATES = ("approved",)


def _listing(call: TransitionState, scope: ItemScope, digest: str | None) -> Listing:
    """The listing a human gate shows, from the record as read under the lock and its approval `scope`."""
    assert call.record is not None
    root = root_path(call.boundary.root)
    states = item_states(call.record, scope, Selector.of(call.flow, call.cel))
    return build_listing(root, call.record, states, evidence_sha256=digest, legacy_record=call.legacy_record)


def _gate_decisions(record: Record) -> list[GateDecision]:
    """The record's gate decisions that keep their credit (`credits_intervals`, FR-011): one whose cited acceptance
    of the unproved intervals was rejected or superseded since settles no provisional step, as in the replay. Its
    file stays on disk as history."""
    return [
        d.front
        for d in record.decisions.values()
        if isinstance(d.front, GateDecision) and credits_intervals(record, d.front)
    ]


def _voiding(call: TransitionState) -> bool:
    """Whether the call is a VOID the user names, which takes no human step and no freeze check."""
    return call.request.decision == "void"


def _withdrawing(call: TransitionState, decision: Decision) -> Decision | None:
    """`decision`, a VOID, with the evidence digest of the decision it withdraws: a VOID rests on the evidence the
    decision it withdraws rested on, whatever the sealed version reads now. None when that decision records none."""
    front = decision.front
    assert isinstance(front, GateDecision) and front.supersedes
    withdrawn = next((d for d in _gate_decisions(_record_of(call)) if d.id == front.supersedes[0]), None)
    if withdrawn is None or withdrawn.evidence_sha256 is None:
        return None
    return dataclasses.replace(
        decision, front=front.model_copy(update={"evidence_sha256": withdrawn.evidence_sha256})
    )


def _record_of(call: TransitionState) -> Record:
    assert call.record is not None
    return call.record


def _bare_context(call: TransitionState) -> RequestContext:
    """The request context of a VOID: it reads the stage and the recorded gate decisions, no listing or scope."""
    record = _record_of(call)
    return RequestContext(
        call.flow.flow,
        call.policy,
        _stage(call) or record.product.flow.stage,
        _gate_decisions(record),
        _NO_DIGEST,
        call.today.isoformat(),
    )


def _profile_of(call: TransitionState) -> tuple[Finding, ...]:
    assert call.profile is not None
    return call.profile


def _history_of(call: TransitionState) -> BasisHistory:
    assert call.history is not None
    return call.history


def _withdrawn(call: TransitionState, gate: DerivedGate) -> GateDecision | None:
    """The decision the gate's pending VOID withdraws: its latest effective decision on the version it voids."""
    return withdrawn_decision(call.flow, _record_of(call), gate)


def _held(call: TransitionState, gate_id: str | None) -> DerivedGate | None:
    """The gate `gate_id` when its pending VOID is one the engine can't record, which holds it: after
    `_project_voids`, every pending VOID left is such a one."""
    return next((gate for gate in call.pending if gate.id == gate_id), None)


def _ask_unrecorded(call: TransitionState, gate: DerivedGate) -> EnvelopeNextAction:
    return EnvelopeNextAction(tool=GUIDE_TOOL, reason=_unrecorded_action(call, gate), needs_user=True)


def _hold(call: TransitionState, gate: DerivedGate) -> GateAction:
    """The question for the user about held `gate` (`_ask_unrecorded`), from that gate and bound to its recorded
    version, never to the version of the step it holds."""
    return GateAction(_ask_unrecorded(call, gate), gate.id, gate.version)


def _unrecorded_action(call: TransitionState, gate: DerivedGate) -> str:
    """What the user is told about `gate`'s pending VOID the engine can't record, and what ends its hold."""
    return held_question(call.flow, _record_of(call), gate)


def _context_of(call: TransitionState) -> GateContext:
    assert call.context is not None
    return call.context
