# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The transition service: the one call that moves the flow (spec 001, FR-008 to FR-013, FR-018; research R7 to R9;
US1). This is the transition core: plain edges, single human gates and their refusals. The obligation and merge
producers, and the next actions of a result, are wired into it by bead `bhn-qgpq`.

`check_transition` is the preflight: it runs every step below but the write, without the lock, and `transition`
runs the same steps before it writes, so the next actions (`next_actions_for`) judge a step by the transition's
own checks and never by a second copy of them. A refusal's own next actions are judged the same way before it gives
them (`_refused`, `vetted_gate_actions`): no result names a step the transition refuses.

`transition(state, to, version, request)` runs a fixed list of step functions over one `TransitionState` (R9). Each
returns None to go on, or the result that ends the call:

1. `_load`: the record, the effective policy and the derived gate states, read once under the project lock. A
   record past the assembly size budget (FR-055) is an error here, before any version is read;
2. `_project_voids`: each pending VOID (FR-017), a failing full check or a MAJOR light-review finding on a gate's
   version, that the engine can record becomes, in the record the call judges, a decision under the id it is to
   be written with, and the stage moves back to the voided stage. Every later step judges the call on that record,
   so the approval listing, the request rules and the gate states are the ones the VOIDs leave. Nothing is
   written yet;
3. `_merge`: the call's `to` and `version` and the request's are one;
4. `_check_order`: every gate behind the stage is closed. A record whose `flow.stage` was edited by hand past an
   unapproved gate isn't prevented (FR-018); the engine reports `flow.stage.unapproved` naming the gate, at the line
   of `flow.stage` (FR-041), and refuses a transition from there before any edge is resolved, that gate's own step
   too. Its next action is the question for the user that names the repair, as no step repairs the stage yet;
5. `_resolve_edge`: the one edge the call takes out of the current stage, or the refusal that names the next
   valid call (FR-010). A call whose `to` is the current stage takes the recorded step of a staged gate instead: the
   edge into the stage that the gate's provisional decision advanced, whose human step is still to come;
6. `_check_unrecorded`: a gate whose pending VOID the engine can't record, as the decision it withdraws holds no
   evidence digest, takes no step at all, on any version: its provisional step, its human step and a VOID the user
   names are refused with `flow.transition.void_unrecorded` naming the gate, by the gate's identity and never by the
   state a step would leave it in. No refusal recommends such a step: its next action asks the user;
7. `_check_storage`: the design freeze edge only: spec 003's freeze precondition (FR-024, FR-037), before the approval and
   the requirements are judged, so no earlier refusal can mask it. While any label of the project collides, the freeze
   is refused with each label's `version.label_collision`; else the version the step names must be sealed with every
   file its manifest cites present: an absent one refuses with `objects.absent` naming the file, whatever the
   approval reader or a requirement would say of it, and any other finding with its own code. A prototype folder
   under `hw/versions/` isn't sealed, so a freeze on it is refused (`version.not_sealed`). Any other edge goes on;
8. `_check_approval`: the gate step the call takes, by the gate's kind (research R9). A single human gate needs the
   user's approval unless the policy says none is needed, when the engine records the decision with channel `auto`
   (FR-009, FR-011). An empty, blank or declined answer records nothing and leaves the gate open (FR-012). The
   decision records the approval scope, every item the record holds with its fingerprint, and an item that can't be
   fingerprinted refuses it (spec 012, FR-024, FR-069). A person's approval names the `listing_sha256` of the gate
   view the user saw, which the call rebuilds from the record as read under the lock: one that is missing or
   differs refuses with `approval.view_stale`, the fresh view in `gate_view` and a replay next action that carries
   the fresh digest. An approval that passes confirms every entry its view listed (FR-064, FR-065, FR-073). On a
   staged gate, an edge out of the stage is its provisional step: it names its version, takes no approval, and the
   engine records the provisional decision itself with channel `auto` once every fast check the step requires
   passed and is current, or finds the one it recorded on that gate and version and records nothing new (FR-014).
   The recorded step is its human step, which opens only on the provisional version once the full check passed
   there (FR-015). Neither step is taken on a version whose full check failed (FR-072). A human step binds a
   snapshot and an evidence digest only of a version spec 003's sealed-version reader accepts: a collided label, or
   one whose manifest or outputs don't verify, is refused with the reader's own code (`version.label_collision`),
   and a staged-only or unsealed label forms no digest, so `approval.evidence_unavailable` refuses it (003 FR-016,
   FR-024). An approval while a file its scope relies on reads otherwise than that version's sealed snapshot holds
   it is refused with `approval.scope_version_mismatch`, naming each path (spec 012, FR-024);
9. `_check_requirements`: the edge's guard and the gate step's requirements hold, or the call is refused. A VOID
   the user names has no step requirements: it withdraws the gate's provisional decision, which needs the user's
   approval and nothing else (FR-017);
10. `_check_freeze`: the design freeze edge only: the freeze check runs after the entries the
   decision of the step confirms, and what remains, an entry the decision doesn't confirm, refuses the call with one
   `approval.unconfirmed` finding each (spec 012, FR-036, FR-061, FR-064). The decision records the current evidence
   digest, which clears an evidence blocker it listed. A freeze edge through no gate, which a caller's flow may
   declare, has no step and no decision: the check runs on the listing of the record as it reads now with nothing
   confirmed, so any entry, an evidence blocker included, refuses it. Any other edge goes on, so the next person's
   gate is never blocked by a stale earlier approval;
11. `_check_hidden`: a pending VOID the engine can't record stays pending; a step on another gate whose decision
    would hide it, or let an approval it withdrew count again, is refused with `flow.transition.void_unrecorded`
    naming its gate;
12. `_write`: the engine's VOIDs, the decision and the stage, through the write boundary, in one record
    transaction that orders each decision with its effect (FR-017, FR-018), so a call the reopened state refuses
    writes nothing, the VOIDs included. A plain edge needs no approval and writes no decision (FR-009), and a
    staged gate's human step leaves the stage where its provisional step moved it. A VOID the user names writes
    its decision and moves the stage back to the voided stage when it is later; it withdraws the decision the
    gate's active state rests on, and one that names another version is refused with
    `flow.transition.void_not_active`. When spec 013's latest comparison proposes a `recheck_from` earlier than the
    recorded one, the same transaction lowers `flow.recheck_from` and writes the design decision that records it,
    before the step's own decision; an equal or later proposal writes nothing (spec 013, FR-043; lead ruling 12-18).

A pending VOID takes effect for the call as soon as the record is read (FR-017): the gate reads `void` and the
stage reads as the voided stage, when that is earlier than `flow.stage`. Every step judges the call against that
stage, a refusal reports it, and a refusal's first next action is the reopened gate's first step. A gate step over
a stage of spec 013's incomplete recheck window is refused with `flow.transition.recheck_incomplete` (FR-070,
FR-076).

A refused call has status `refused`, a reason and at least one next action, and writes nothing: the stage stays. A
call the engine can't judge, an unreadable record or policy or a failed write, has status `error` and its findings.

What this call leaves to later beads, refusing each fail closed rather than guessing:

- STUB(bhn-9fbb): the release step: a request with a `decision` other than a VOID the user names on a staged
  gate's recorded step is refused, on a plain edge too, so a declined request never moves the stage.
- A gate decision carries the evidence digest of the built version it names (spec 012, FR-032, FR-068), so an
  approval with no built version is refused; spec 007 gives no digest of a call with none.
"""

from __future__ import annotations

import dataclasses
import datetime
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Literal

from benchhand_contracts import Finding
from benchhand_contracts.models.envelope.envelope_schema import EnvelopeNextAction, EnvelopeStatus
from benchhand_contracts.models.flow.activation_schema import Kind
from benchhand_contracts.models.flow.flow_schema import FlowEdge, GateTransition, GateView, TransitionRequest
from benchhand_contracts.models.record.change_impact_schema import RecheckStatus
from benchhand_contracts.models.record.common_schema import Outcome, Stage
from benchhand_contracts.models.record.decision_schema import GateDecision
from pydantic import ValidationError

from benchhand_core.cel.reads import reads
from benchhand_core.flow.activation import (
    FAILED_NOT_DERIVED,
    FULL_CHECK_BUNDLE,
    GateContext,
    GateInputs,
    SealedVersion,
    bindings,
    edge_activation,
    frozen_sealed,
    gate_activation,
    gate_context,
    interval_facts,
    open_profile_findings,
    read_sealed_version,
    refused_sealed_version,
    routed_versions,
    sealed_refusal,
)
from benchhand_core.flow.approval_scope import ItemScope, item_scope
from benchhand_core.flow.boundary import JournalRefusedError, WriteBoundary, WriteOutcome, WriteSession
from benchhand_core.flow.cel import FlowCel
from benchhand_core.flow.commitment_facts import BasisHistory
from benchhand_core.flow.decision_request import (
    CHECKS_TOOL,
    GUIDE_TOOL,
    TRANSITION_TOOL,
    IntervalFacts,
    RequestContext,
    accepting_decision,
    decision_for_request,
    engine_void,
    provisional_for_request,
)
from benchhand_core.flow.decision_writer import GateDecisionError
from benchhand_core.flow.facts import FactReader, NoLateFacts
from benchhand_core.flow.files import FlowFileError, root_path
from benchhand_core.flow.findings import (
    RECHECK_INCOMPLETE,
    REFRESH_FAILED,
    TRANSITION_TARGET_AMBIGUOUS,
    VOID_NOT_ACTIVE,
    VOID_UNRECORDED,
)
from benchhand_core.flow.freeze_check import check_freeze
from benchhand_core.flow.gate_view import build_listing
from benchhand_core.flow.gates import (
    STAGES,
    DerivedGate,
    counted_gate_decisions,
)
from benchhand_core.flow.interval_credit import credits_intervals
from benchhand_core.flow.item_states import ItemStates, Selector, current_item_states, item_states
from benchhand_core.flow.items import Membership
from benchhand_core.flow.listing import Listing
from benchhand_core.flow.merge import GateStepCheck, check_gate_step
from benchhand_core.flow.next_actions import (
    GateAction,
    ItemAction,
    Preflight,
    asks_user,
    decision_line,
    held_question,
    item_next_actions,
    next_actions,
    stage_findings,
    stage_line,
    stage_question,
    step_version,
    traced_edges,
    unapproved_edges,
    vetted_gate_actions,
    with_escalations,
    withdrawn_decision,
)
from benchhand_core.flow.policy import EffectivePolicy, PolicyService
from benchhand_core.flow.recheck_threshold import Lowered, lowered_threshold
from benchhand_core.flow.records import read_evaluation_record
from benchhand_core.flow.sealed_basis import sealed_history
from benchhand_core.flow.snapshot import Sealed, mismatched_paths, read_sealed, sealed_record
from benchhand_core.gateflow.definition import GateRequirement, LoadedFlow
from benchhand_core.record import documents
from benchhand_core.record.errors import RecordError, RecordTooLargeError
from benchhand_core.record.evidence.reader import (
    BuiltVersionError,
    SealedFolder,
    read_sealed_folder,
    version_digest,
)
from benchhand_core.record.finding import error, pointer
from benchhand_core.record.formats import ordered_like, render_yaml
from benchhand_core.record.model import Decision, Record, as_json
from benchhand_core.record.rules.assembly import AssemblyTooLargeError, refuse_too_large
from benchhand_core.record.selection.refresh import RefreshPlan
from benchhand_core.record.store import next_decision_id, read_text
from benchhand_core.storage.baseline import check_freeze_precondition
from benchhand_core.storage.labels import LABEL_COLLISION, check_label_collisions
from benchhand_core.storage.layout import ProjectLayout
from benchhand_core.storage.parts import NOT_SEALED

__all__ = [
    "GUIDE_TOOL",
    "FlowResult",
    "TransitionState",
    "check_transition",
    "derived_gates_for",
    "item_next_actions_for",
    "next_actions_for",
    "stage_findings",
    "transition",
    "unapproved_edges",
]

PRODUCT = documents.PRODUCT.path
# What a requirement or guard reads the open profile findings by; a refused one that reads them names them (FR-059).
_PROFILE_READ = ("record", "profile", "findings")

_NO_DIGEST = "0" * 64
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
_TARGET_AMBIGUOUS = "more than one step could take this call, one of them a recorded step, so it needs `to`"
_TARGET_AMBIGUOUS_ACTION = "Repeat the call with `to` naming the stage of one of the candidate edges."
_REFRESH_FAILED = "the selection refresh stopped after the advance was committed; the advance stands"
_REFRESH_ACTION = "Run the selection refresh again; the next advance runs it too."
_UNPROVED = (
    "a staged gate's human step needs the full sweep of its version to leave no between-sample interval unproved, "
    "or an accepted decision on that version that accepts them"
)
_UNPROVED_ACTION = (
    "Run the full sweep on the version until it proves every interval, or ask the user whether to accept them "
    "in a decision on that version."
)
_VOID_UNRECORDED = (
    "a pending VOID the engine can't record, as the decision it withdraws holds no evidence digest, holds its "
    "gate: no step through that gate is taken, and no other step may hide it or let an approval it withdrew count again"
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


# --- results ------------------------------------------------------------------------------------------------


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


# --- the steps ----------------------------------------------------------------------------------------------


def _merge(call: TransitionState) -> FlowResult | None:
    """The call's `to` and `version` and the request's name one target and one version; each fills the other's
    gap. Two that differ refuse the call, since an approval is for one of them only."""
    for name in ("to", "version"):
        given, held = getattr(call, name), getattr(call.request, name)
        if given is not None and held is not None and given != held:
            reason = (
                f"the call and its request name two different `{name}` values, and an approval is for one"
            )
            return _refused(call, reason, ())
    try:
        named = TransitionRequest(to=call.to, version=call.version)
    except ValidationError:
        return _refused(call, "the version isn't a built version label, such as v1", ())
    call.request = call.request.model_copy(
        update={"to": call.request.to or named.to, "version": call.request.version or named.version}
    )
    return None


def _labels(call: TransitionState, record: Record) -> set[str]:
    versions = {d.front.version for d in record.decisions.values() if isinstance(d.front, GateDecision)}
    return {label for label in (*versions, call.request.version, call.version) if label is not None}


def _requested(call: TransitionState) -> str | None:
    """The version the call names, before `_merge` fills the request: two that differ refuse there."""
    return call.request.version or call.version


def _checked(call: TransitionState, root: Path) -> SealedFolder | BuiltVersionError | None:
    version = _requested(call)
    if version is None:
        return None
    try:
        return read_sealed_folder(root, version, legacy_record=call.legacy_record)
    except BuiltVersionError as refused:
        return refused


def _sealed_version(call: TransitionState, root: Path, record: Record, label: str) -> SealedVersion | None:
    """Built `label` as the gates read it; the requested version from the folder `_load` checked."""
    checked = call.checked
    if label != _requested(call) or checked is None:
        return read_sealed_version(root, record, label, legacy_record=call.legacy_record)
    if isinstance(checked, BuiltVersionError):
        return refused_sealed_version(label, checked)
    return read_sealed_version(root, record, checked, legacy_record=call.legacy_record)


def _item_states(call: TransitionState, root: Path, record: Record) -> ItemStates | None:
    """The item states the commitments' currency is judged on; None for a record with no commitment, which has
    nothing to judge."""
    if not record.product.flow.commitments:
        return None
    return current_item_states(root, record, Selector.of(call.flow, call.cel))


def _load(call: TransitionState) -> FlowResult | None:
    """The record, validated, the effective policy and the gate states, read once under the project lock. Either
    one that doesn't load is the call's result."""
    root = root_path(call.boundary.root)
    read = read_evaluation_record(root)
    if read.record is None:
        return _failed(call, read.findings)
    call.record = read.record
    try:  # the size budget of the record (FR-055) is judged before any version is read, named or not
        refuse_too_large(as_json(read.record.assembly))
    except AssemblyTooLargeError as too_large:
        return _failed(call, too_large.findings())
    loaded = PolicyService(call.boundary, call.flow.flow).load()
    if loaded.policy is None:
        return _failed(call, loaded.findings)
    call.checked = _checked(call, root)
    sealed = {
        label: found
        for label in sorted(_labels(call, read.record))
        if (found := _sealed_version(call, root, read.record, label))
    }
    call.states = _item_states(call, root, read.record)
    call.history = sealed_history(root, read.record)
    call.frozen = frozen_sealed(root, read.record)
    if call.profile is None:
        call.profile = open_profile_findings(root)
    inputs = GateInputs(
        call.flow,
        read.record,
        loaded.policy,
        call.facts,
        call.states,
        history=call.history,
        frozen=call.frozen,
        profile=call.profile,
    )
    call.policy, call.sealed, call.notes = loaded.policy, routed_versions(inputs, sealed), loaded.findings
    call.read_stage = read.record.product.flow.stage
    _derive(call)
    call.reopening = call.pending
    return None


def _derive(call: TransitionState) -> None:
    """The gate states of the record the call judges, and its pending VOIDs with the stage they reopen."""
    record = _record_of(call)
    assert call.policy is not None
    inputs = GateInputs(
        call.flow,
        record,
        call.policy,
        call.facts,
        call.states,
        history=_history_of(call),
        frozen=call.frozen,
        profile=_profile_of(call),
    )
    call.context = gate_context(inputs, call.cel, call.sealed)
    call.pending, call.reopened = _pending_voids(call.context.gates, record.product.flow.stage)


def _project_voids(call: TransitionState) -> FlowResult | None:
    """Judge the call on the record its pending VOIDs leave (FR-017): each pending VOID the engine can record, the
    earliest stage first, becomes a decision that cites the decision it withdraws, with no approval, under the id
    it is to be written with, and the stage moves back to the voided stage when it is later. The gates are derived
    again after each, as a VOID can reopen a later gate's. Nothing is written here: `_write` publishes the VOIDs
    with the call's own step in one record transaction, and a refused call writes none. A pending VOID with no
    decision to withdraw, or one that records no digest, stays pending (`_check_hidden`)."""
    for _ in call.flow.flow.gates:
        found = _first_recordable(call)
        if found is None:
            return None
        gate, void = found
        try:
            key = next_decision_id(root_path(call.boundary.root), {known.id for known in call.voids})
        except RecordError as refusal:
            return _failed(call, refusal.findings())
        void = _numbered(void, key)
        call.voids = (*call.voids, void)
        call.record = _with(_record_of(call), void, _earlier(gate.stage, _record_of(call).product.flow.stage))
        _derive(call)
    return None


def _first_recordable(call: TransitionState) -> tuple[DerivedGate, Decision] | None:
    """The first pending VOID the engine can record, by stage, with its decision."""
    for gate in call.pending:
        void = _engine_void(call, gate)
        if void is not None:
            return gate, void
    return None


def _engine_void(call: TransitionState, gate: DerivedGate) -> Decision | None:
    """The engine's VOID of `gate`'s pending VOID, with the evidence digest of the decision it withdraws; None when
    there is no decision to withdraw or it records no digest."""
    withdrawn = _withdrawn(call, gate)
    return None if withdrawn is None else _withdrawing(call, engine_void(_bare_context(call), withdrawn))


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


def _pending_voids(
    gates: Sequence[DerivedGate], stage: Stage
) -> tuple[tuple[DerivedGate, ...], Stage | None]:
    """The gates that read `void` on a VOID no decision records yet, the earliest stage first, and the stage the
    first of them reopens when it is earlier than `stage` (FR-017)."""
    pending = tuple(sorted((g for g in gates if g.pending_void), key=lambda g: STAGES.index(g.stage)))
    voided = pending[0].stage if pending else None
    return pending, voided if voided is not None and STAGES.index(voided) < STAGES.index(stage) else None


def _outgoing(call: TransitionState) -> list[tuple[int, FlowEdge]]:
    stage = _stage(call)
    return [(index, edge) for index, edge in enumerate(call.flow.flow.edges) if edge.from_ == stage]


# The states of a staged gate whose recorded edge is a step still to take, and the state of one whose human step
# approved it, so a repeat of that step on its version changes nothing.
_RECORDED_STATES = ("provisional", "full_passed")
_SETTLED_STATES = ("approved",)


def _recorded_on(gate: DerivedGate | None, edge: FlowEdge, states: Sequence[str] = _RECORDED_STATES) -> bool:
    """Whether `edge` is `gate`'s recorded step: a staged gate whose decision names this very edge and whose state
    is one of `states`, by default `provisional` or `full_passed`, with its human step still to come."""
    return (
        gate is not None
        and gate.kind is Kind.provisional_full_human
        and gate.state in states
        and gate.transition == (edge.from_.value, edge.to.value)
    )


def _recorded_steps(
    call: TransitionState, states: Sequence[str] = _RECORDED_STATES
) -> list[tuple[int, FlowEdge]]:
    """The recorded steps the stage has already advanced past (spec 012, FR-062): each staged gate's recorded edge
    that ends at or before the current stage, also after later advances."""
    stage = _stage(call)
    if stage is None:
        return []
    reached = STAGES.index(stage)
    return [
        (index, edge)
        for index, edge in enumerate(call.flow.flow.edges)
        if edge.gate is not None
        and _recorded_on(_gate(call, edge.gate), edge, states)
        and STAGES.index(edge.to) <= reached
    ]


def _on_version(call: TransitionState, steps: Sequence[tuple[int, FlowEdge]]) -> list[tuple[int, FlowEdge]]:
    """The recorded steps whose provisional decision is on the request's version."""
    return [
        (index, edge)
        for index, edge in steps
        if (gate := _gate(call, edge.gate or "")) is not None and gate.version == call.request.version
    ]


def _candidates(
    call: TransitionState,
    recorded: list[tuple[int, FlowEdge]],
    leaving: list[tuple[int, FlowEdge]],
    settled: list[tuple[int, FlowEdge]],
) -> list[tuple[int, FlowEdge]]:
    """The steps the call's `to` names: a recorded step first, then an edge out of the stage, then a staged gate's
    edge its human step already approved (spec 012, FR-062). Without `to`, a recorded step on the request's version,
    else every edge out of the stage, else an approved staged edge on the request's version, as a repeat of the
    human step a call without `to` took there."""
    if call.request.to is None:
        return _on_version(call, recorded) or leaving or _on_version(call, settled)
    for pool in (recorded, leaving, settled):
        named = [(index, edge) for index, edge in pool if edge.to == call.request.to]
        if named:
            return named
    return []


def _resolve_edge(call: TransitionState) -> FlowResult | None:
    """The one step the call takes, resolved once: a staged gate's recorded step that `to` names, even after later
    advances, or else the edge out of the current stage that `to` names, or the only one there is (spec 012,
    FR-062). A call whose `to` names a staged gate's edge that its human step approved is a repeat of that step. A
    call without `to` that a recorded step on its version and any other step could both take is refused as
    ambiguous, and so is one that several edges out of the stage could take; a target no step reaches is refused.
    The next actions are the candidate steps (FR-010)."""
    leaving = _outgoing(call)
    recorded = _recorded_steps(call)
    mine = _on_version(call, recorded) if call.request.to is None else []
    if mine and len(mine) + len(leaving) > 1:
        return _recorded_ambiguous(call, [edge for _, edge in (*mine, *leaving)])
    settled = _recorded_steps(call, _SETTLED_STATES)
    chosen = _candidates(call, recorded, leaving, settled)
    if len(chosen) == 1:
        call.edge_index, call.edge = chosen[0]
        call.recorded = chosen[0] in recorded or chosen[0] in settled
        # The request now carries the resolved target, so the decision writer names this edge as the decision's
        # `transition` (AP-2).
        call.request = call.request.model_copy(update={"to": call.edge.to})
        return None
    actions = [_step_call(call, edge, "The next valid step") for _, edge in leaving]
    return _refused(call, _unreached(call, [edge for _, edge in leaving], bool(chosen)), actions)


def _recorded_ambiguous(call: TransitionState, steps: Sequence[FlowEdge]) -> FlowResult:
    """The refusal of a call without `to` that a recorded step and another step could both take (spec 012, FR-062):
    one call per candidate edge, with its `to` and the version. A candidate waits for the user as its gate says
    (`asks_user`): a gate whose full check passed asks for its human step's approval, and a provisional step, which
    replays plain, asks for none."""
    actions = [
        GateAction(
            EnvelopeNextAction(
                tool=TRANSITION_TOOL,
                arguments={"to": edge.to.value, "version": call.request.version},
                reason=f"A candidate step: {_describe(edge)}; name it with `to`.",
                needs_user=_asks(call, edge),
            ),
            edge.gate,
            call.request.version,
        )
        if (held := _held(call, edge.gate)) is None
        else _hold(call, held)
        for edge in steps
    ]
    finding = error(
        TRANSITION_TARGET_AMBIGUOUS,
        documents.DECISIONS_DIR,
        _TARGET_AMBIGUOUS,
        pointer="/to",
        action=_TARGET_AMBIGUOUS_ACTION,
    )
    return _refused(call, _TARGET_AMBIGUOUS, actions, [finding])


def _check_destination(call: TransitionState) -> FlowResult | None:
    """Refuse a move that would leave the stage past a gate no decision approves (FR-018): every gated edge at or
    before the stage the edge moves to is closed, but for the edge's own gate, which the step's decision closes. A
    migrated gate approval's trace closes the edge it names, as in `_check_order` (spec 012, FR-039). A recorded step
    moves no stage."""
    edge = call.edge
    assert edge is not None and call.context is not None and call.record is not None
    if call.recorded:
        return None
    traced = traced_edges(call.record)
    behind = [
        found
        for found in unapproved_edges(call.flow, call.context.gates, edge.to, traced)
        if found.gate != edge.gate
    ]
    if not behind:
        return None
    first = behind[0]
    reason = (
        f"the step {_describe(edge)} would leave the stage past gate {first.gate}, "
        f"with no decision that approves its edge {first.from_.value} to {first.to.value}"
    )
    if _held(call, first.gate) is not None:  # the held gate takes no step, so the reason names the hold
        reason = (
            f"the step {_describe(edge)} would leave the stage past gate {first.gate}, which a pending VOID the "
            "engine can't record holds, so no step goes through it until the hold ends"
        )
    return _refused(call, reason, [_step_call(call, first, "Take the missing step")])


def _unreached(call: TransitionState, leaving: Sequence[FlowEdge], ambiguous: bool) -> str:
    """Why no one edge out of the stage is the call's, naming each step that does leave it. A step through a gate
    whose pending VOID the engine can't record is never named: the gate takes no step, so the reason names the
    gate's hold instead, as its next action does (`_step_call`)."""
    stage = _stage(call)
    at = stage.value if stage else "the stage"
    if not leaving:
        return f"no edge leaves {at}"
    steps = "; ".join(_describe(edge) for edge in leaving if _held(call, edge.gate) is None)
    if ambiguous:
        named = (
            f"more than one edge leaves {at}: {steps}; name `to`"
            if steps
            else f"more than one edge leaves {at}"
        )
    else:
        target = call.request.to.value if call.request.to else "that target"
        named = f"no edge leaves {at} for {target}" + (f"; the next step is {steps}" if steps else "")
    return named + _holds_named(call, leaving)


def _holds_named(call: TransitionState, leaving: Sequence[FlowEdge]) -> str:
    """The clause that names each gate of `leaving` a pending VOID the engine can't record holds, or nothing."""
    held = list(dict.fromkeys(edge.gate for edge in leaving if _held(call, edge.gate) is not None))
    if not held:
        return ""
    return (
        f"; a pending VOID the engine can't record holds gate {', '.join(str(gate) for gate in held)}, "
        "so no step goes through it until the hold ends"
    )


def _check_order(call: TransitionState) -> FlowResult | None:
    """Refuse a transition from a stage that stands past an unapproved gate, reporting each such gate (FR-018). The
    refusal's next action is the question for the user that names the first one's repair (`stage_question`): the
    gate's own step is refused here too, and no step repairs the stage yet. Nothing prevents the hand edit itself.
    A migrated gate approval passes the gate its trace names here and nowhere else: it still covers no items and
    stays unconfirmed (spec 012, FR-039, FR-041)."""
    assert call.context is not None and call.record is not None
    stage = _stage(call)
    traced = traced_edges(call.record)
    behind = unapproved_edges(call.flow, call.context.gates, stage, traced) if stage else ()
    if not behind:
        return None
    first = behind[0]
    edge = f"{first.from_.value} to {first.to.value}"
    reason = f"the stage is past gate {first.gate} with no decision that approves its edge {edge}"
    findings = stage_findings(behind, _product_stage_line(call))
    return _refused(call, reason, [GateAction(stage_question(first), first.gate, None)], findings)


def _product_stage_line(call: TransitionState) -> int | None:
    """The line of `flow.stage` in product.yaml, for the findings of the order check (FR-041); None when the file
    doesn't read now. It locates the findings only: the record the call judges was read once, in `_load`."""
    try:
        return stage_line(read_text(root_path(call.boundary.root), PRODUCT))
    except RecordError:
        return None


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


class _Evaluated:
    """A requirement's result as `check_gate_step` reads it: its value, None when the evaluation failed or gave no
    true or false."""

    def __init__(self, value: object) -> None:
        self.value: bool | None = value if isinstance(value, bool) else None
        self.unknown: Finding | None = None


def _evaluate(call: TransitionState, program: object, data: dict[str, object]) -> _Evaluated:
    try:
        return _Evaluated(call.cel.eval(program, data))
    except (RuntimeError, KeyError):
        return _Evaluated(None)


def _guard_holds(call: TransitionState) -> bool:
    edge = call.edge
    assert edge is not None and call.record is not None
    if edge.guard is None:
        return True
    data = bindings(edge_activation(call.record, call.facts, _profile_of(call), frozen=call.frozen))
    try:
        program = call.flow.program(pointer("edges", call.edge_index, "guard"))
    except KeyError:
        return False
    return _evaluate(call, program, data).value is True


def _gate_step(call: TransitionState) -> GateStepCheck:
    """Check the requirements of the gate step the call takes (`call.step`). Only the human step reads the approval:
    the provisional step takes none."""
    edge = call.edge
    assert edge is not None and call.context is not None and edge.gate is not None
    sealed = call.sealed.get(call.request.version or "")
    request = call.request if call.step == "human" else None
    activation = gate_activation(call.context, edge.gate, sealed, request, (edge.from_.value, edge.to.value))
    data = bindings(activation)

    def evaluate(requirement: GateRequirement) -> _Evaluated:
        return _evaluate(call, requirement.program, data)

    return check_gate_step(call.flow, edge.gate, call.step, evaluate)


def _check_requirements(call: TransitionState) -> FlowResult | None:
    """The edge's guard holds, and, on a gate, so does every requirement of the gate step the call takes. One that
    gives anything but true, a failed evaluation included, doesn't hold (fail closed)."""
    edge = call.edge
    assert edge is not None
    if _voiding(call):
        return None
    if not _guard_holds(call):
        reason = f"the guard of the edge {_describe(edge)} doesn't hold"
        return _refused(call, reason, (), _profile_blockers(call, (edge.guard or "",)))
    if edge.gate is None:
        return None
    try:
        check = _gate_step(call)
    except KeyError:  # a requirement with no checked program never holds (fail closed)
        return _refused(call, f"a requirement of gate {edge.gate} has no checked program", ())
    if check.held:
        return None
    where = (
        ", ".join(requirement.pointer for requirement in check.unmet)
        or "a requirement that can't be evaluated"
    )
    reason = f"the {call.step} step of gate {edge.gate} doesn't hold: {where}"
    blockers = _profile_blockers(call, tuple(requirement.expression for requirement in check.unmet))
    return _refused(call, reason, (), (*check.unknown, *blockers))


def _profile_of(call: TransitionState) -> tuple[Finding, ...]:
    assert call.profile is not None
    return call.profile


def _history_of(call: TransitionState) -> BasisHistory:
    assert call.history is not None
    return call.history


def _profile_blockers(call: TransitionState, refused: tuple[str, ...]) -> tuple[Finding, ...]:
    """The open profile findings, when a refused guard or requirement of `refused` reads them (FR-059), so the
    refusal names each; none otherwise. A rule reads them by its member selections, whatever its spacing."""
    return _profile_of(call) if any(reads(text, _PROFILE_READ) for text in refused) else ()


def _check_freeze(call: TransitionState) -> FlowResult | None:
    """Refuse the design freeze to release edge while an entry its step listed stays unconfirmed after the entries
    its own decision confirms (FR-061): one `approval.unconfirmed` finding names each, and nothing is written. Only
    this edge is checked; ordinary progress to the next person's gate goes on."""
    edge = call.edge
    assert edge is not None
    if (edge.from_, edge.to) != _FREEZE_EDGE or _voiding(call):
        return None
    remaining = check_freeze(*_freeze_entries(call))
    if not remaining:
        return None
    named = ", ".join(found.subject or "" for found in remaining)
    reason = f"approval.unconfirmed: the freeze leaves {named} unconfirmed, so the edge {_describe(edge)} is refused"
    return _refused(call, reason, [_freeze_action(call, edge)], remaining)


def _check_storage(call: TransitionState) -> FlowResult | None:
    """Refuse the freeze on spec 003's freeze precondition (FR-024, FR-037, `check_freeze_precondition`): while any
    label of the project collides, whichever version the freeze names, one `version.label_collision` finding names
    each label's seals; else, when the step names a version, while a file its manifest cites is absent
    (`objects.absent`, one finding each), it isn't sealed (`version.not_sealed`) or it doesn't verify (the
    verification's own finding). Nothing is written. A freeze that names no version, an ungated one, cites no
    artifact, so only the collision check applies. It runs before the approval and the requirements, so a missing binary
    is never masked by the manufacturing-output requirement or by an approval reader's `version.file_missing`."""
    edge = call.edge
    assert edge is not None
    if (edge.from_, edge.to) != _FREEZE_EDGE or _voiding(call):
        return None
    layout = ProjectLayout(root_path(call.boundary.root), legacy_record=call.legacy_record)
    version = call.request.version
    found = check_freeze_precondition(layout, version) if version else tuple(check_label_collisions(layout))
    if not found:
        return None
    if found[0].code == LABEL_COLLISION:
        return _refused_collision(call, edge, found)
    named = ", ".join(sorted({finding.path or finding.subject or "" for finding in found}))
    reason = (
        f"{found[0].code}: the freeze precondition of {version} fails on {named}, so the edge {_describe(edge)} "
        "is refused"
    )
    action = EnvelopeNextAction(
        tool=GUIDE_TOOL,
        reason=f"Ask the user to fetch the binaries of {version}, or build and seal it again, then repeat the freeze.",
        needs_user=True,
    )
    return _refused(call, reason, [action], found)


def _refused_collision(call: TransitionState, edge: FlowEdge, collisions: Sequence[Finding]) -> FlowResult:
    """The freeze refused while a label collides (spec 003, FR-024: "the next seal and the next freeze MUST be
    refused until the collision is resolved")."""
    named = ", ".join(found.subject or "" for found in collisions)
    reason = (
        f"version.label_collision: {named} has more than one seal, so the edge {_describe(edge)} is refused until "
        "the collision is resolved"
    )
    action = EnvelopeNextAction(
        tool=GUIDE_TOOL,
        reason=f"Ask the user to delete the losing seal's label claim of {named} in git, then repeat the freeze.",
        needs_user=True,
    )
    return _refused(call, reason, [action], collisions)


def _freeze_entries(call: TransitionState) -> tuple[Listing, GateDecision | None]:
    """What the freeze step listed and the decision it is about to write. A freeze edge through no gate, which a
    caller's flow may declare, has neither: the listing is the record's as it reads now and nothing confirms it, so
    any entry, an evidence blocker included, remains (FR-061, FR-064)."""
    assert call.edge is not None and call.record is not None
    if call.edge.gate is None:
        return _listing(call, item_scope(root_path(call.boundary.root), call.record), None), None
    assert call.listing is not None and call.decision is not None
    front = call.decision.front
    return call.listing, front if isinstance(front, GateDecision) else None


def _freeze_action(call: TransitionState, edge: FlowEdge) -> EnvelopeNextAction | GateAction:
    """The next step after a refused freeze: a gated one shows the user the gate view and repeats; an ungated one has
    no step that confirms anything, so the user confirms the entries at a gate first."""
    if edge.gate is not None:
        return _step_call(call, edge, "Show the user the gate view, then repeat the step")
    reason = f"Ask the user to approve the entries the freeze names at a gate, then repeat {_describe(edge)}."
    return EnvelopeNextAction(tool=GUIDE_TOOL, reason=reason, needs_user=True)


def _moved_product(call: TransitionState, stage: Stage, lowered: Lowered | None = None) -> str:
    """The new text of product.yaml: the stage moved to `stage` and, with `lowered`, `recheck_from` lowered to its
    threshold, every other value and its order as it was."""
    assert call.record is not None
    before = as_json(call.record.product)
    after = as_json(call.record.product)
    after["flow"]["stage"] = stage.value
    if lowered is not None:
        after["flow"]["recheck_from"] = lowered.recheck_from.value
    return render_yaml(ordered_like(after, before))


def _withdrawn(call: TransitionState, gate: DerivedGate) -> GateDecision | None:
    """The decision the gate's pending VOID withdraws: its latest effective decision on the version it voids."""
    return withdrawn_decision(call.flow, _record_of(call), gate)


def _check_hidden(call: TransitionState) -> FlowResult | None:
    """Refuse a step that would hide a pending VOID the engine can't record, or let an approval it withdrew count
    again (FR-017). Such a VOID stays unwritten; the record the step leaves, with its decision, is derived once
    more: each such gate must still read `void` there, and no gate but the step's own that reads `open` or `void`
    now may read otherwise. One `flow.transition.void_unrecorded` names each gate whose VOID stays pending, and
    nothing is written."""
    if not call.pending or call.decision is None:
        return None
    before = {gate.id: gate for gate in _context_of(call).gates}
    after = {gate.id: gate for gate in _derived_after(call)}
    own = getattr(call.decision.front, "gate", None)
    hidden = [gate.id for gate in call.pending if after[gate.id].state != "void"]
    revived = [
        gate_id
        for gate_id, gate in before.items()
        if gate_id != own and gate.state in _UNPASSED and after[gate_id].state not in _UNPASSED
    ]
    if not hidden and not revived:
        return None
    named = ", ".join(gate.id for gate in call.pending)
    counted = f"; gate {', '.join(revived)} would count an approval it withdrew again" if revived else ""
    reason = f"the pending VOID of gate {named} can't be recorded, and this step would hide it{counted}"
    return _unrecorded(call, reason, call.pending[0])


def _check_unrecorded(call: TransitionState) -> FlowResult | None:
    """Refuse every step through a gate whose pending VOID the engine can't record (FR-017): its provisional step and
    its human step, on any version, and a VOID the user names, which needs the same missing digest. The gate is
    judged by its identity, never by the state the step would leave it in, so a replacement that reads void too
    can't take the place of the VOID no record holds. One `flow.transition.void_unrecorded` names each such gate,
    and nothing is written."""
    assert call.edge is not None
    held = _held(call, call.edge.gate)
    if held is None:
        return None
    reason = (
        f"gate {held.id} holds a pending VOID the engine can't record, so it takes no step on any version, "
        f"and {_describe(call.edge)} is refused"
    )
    return _unrecorded(call, reason, held)


def _held(call: TransitionState, gate_id: str | None) -> DerivedGate | None:
    """The gate `gate_id` when its pending VOID is one the engine can't record, which holds it: after
    `_project_voids`, every pending VOID left is such a one."""
    return next((gate for gate in call.pending if gate.id == gate_id), None)


def _unrecorded(call: TransitionState, reason: str, first: DerivedGate) -> FlowResult:
    """The refusal of a step a pending VOID the engine can't record holds: one `flow.transition.void_unrecorded`
    naming each such gate, and the question for the user about `first`."""
    findings = [
        error(
            VOID_UNRECORDED,
            path,
            _VOID_UNRECORDED,
            pointer=at,
            line=line,
            subject=gate.id,
            action=_unrecorded_action(call, gate),
        )
        for gate in call.pending
        for path, at, line in (_withdrawn_location(call, gate),)
    ]
    return _refused(call, reason, [_hold(call, first)], findings)


def _withdrawn_location(call: TransitionState, gate: DerivedGate) -> tuple[str, str | None, int | None]:
    """Where a `flow.transition.void_unrecorded` finding points (FR-041): the file of the decision the gate's pending
    VOID withdraws, at `evidence_sha256` on its front-matter line (`decision_line`), with no line when its file
    doesn't read now; the decisions folder when that decision isn't on the record."""
    withdrawn = _withdrawn(call, gate)
    found = None if withdrawn is None else _record_of(call).decisions.get(withdrawn.id)
    if found is None:
        return documents.DECISIONS_DIR, None, None
    path = documents.decision_path(found.file_name)
    try:
        text = read_text(root_path(call.boundary.root), path)
    except RecordError:
        return path, pointer("evidence_sha256"), None
    return path, pointer("evidence_sha256"), decision_line(text)


def _ask_unrecorded(call: TransitionState, gate: DerivedGate) -> EnvelopeNextAction:
    return EnvelopeNextAction(tool=GUIDE_TOOL, reason=_unrecorded_action(call, gate), needs_user=True)


def _hold(call: TransitionState, gate: DerivedGate) -> GateAction:
    """The question for the user about held `gate` (`_ask_unrecorded`), from that gate and bound to its recorded
    version, never to the version of the step it holds."""
    return GateAction(_ask_unrecorded(call, gate), gate.id, gate.version)


def _unrecorded_action(call: TransitionState, gate: DerivedGate) -> str:
    """What the user is told about `gate`'s pending VOID the engine can't record, and what ends its hold."""
    return held_question(call.flow, _record_of(call), gate)


# The states of a gate that doesn't stand passed or begun: a VOID leaves its own gate `void` and reopens others.
_UNPASSED = ("open", "void")


def _context_of(call: TransitionState) -> GateContext:
    assert call.context is not None
    return call.context


def _derived_after(call: TransitionState) -> tuple[DerivedGate, ...]:
    """The gates of the record the call's write would leave: its decision, under the id it would take, and the
    stage it would write."""
    assert call.decision is not None and call.policy is not None
    try:
        key = next_decision_id(root_path(call.boundary.root), {void.id for void in call.voids})
    except RecordError:  # no id is left: the write refuses with the allocator's finding
        return _context_of(call).gates
    record = _with(_record_of(call), _numbered(call.decision, key), _written_stage(call))
    inputs = GateInputs(
        call.flow,
        record,
        call.policy,
        call.facts,
        call.states,
        history=_history_of(call),
        frozen=call.frozen,
        profile=_profile_of(call),
    )
    return gate_context(inputs, call.cel, call.sealed).gates


def _written_stage(call: TransitionState) -> Stage:
    """The `flow.stage` the call writes: the edge's end for a step that moves the stage, the voided stage for a VOID
    the user names when it is earlier, else the stage of the record the call judged, which its engine VOIDs may
    have moved back."""
    assert call.edge is not None
    stage = _record_of(call).product.flow.stage
    if not call.recorded:
        return call.edge.to
    gate = _gate(call, call.edge.gate or "")
    if _voiding(call) and gate is not None:
        return _earlier(gate.stage, stage)
    return stage


def _write(call: TransitionState) -> FlowResult | None:
    """Write the engine's VOIDs, the call's decision, if the step has one, and the stage, in one record transaction
    (FR-017, FR-018): the decision is there whenever the stage has moved, and a VOID is there whenever the step
    judged on it is. A plain edge, and a replayed provisional step on an edge out of the stage, write the stage
    alone. A recorded step moves no stage: its human step writes its decision alone, and its replay writes nothing
    and gives the recorded decision's id (spec 012, FR-023); the VOIDs, and the stage they move back, are written
    either way. A lowered recheck threshold is written with its decision, after the VOIDs and before the call's own
    decision, whatever else the call writes (`_lowered`)."""
    assert call.session is not None and call.edge is not None
    lowered = _lowered(call)
    if call.recorded and call.decision is None and not call.voids and lowered is None:
        return FlowResult(EnvelopeStatus.ok, _stage(call), decision_id=call.found)
    stage = _written_stage(call)
    moves = stage != call.read_stage or lowered is not None
    effects = {PRODUCT: _moved_product(call, stage, lowered)} if moves else {}
    own = () if call.decision is None else (call.decision,)
    written = _committed(call, effects, (*(() if lowered is None else (lowered.decision,)), *own))
    if written.findings:
        return _failed(call, written.findings)
    moved = not call.recorded
    decision_id = (written.decision_id if own else None) or call.found
    voided = tuple(void.id for void in call.voids)
    return FlowResult(
        EnvelopeStatus.ok, _own_stage(call), decision_id=decision_id, advanced=moved, voided=voided
    )


def _committed(
    call: TransitionState, effects: Mapping[str, str], unnumbered: tuple[Decision, ...]
) -> WriteOutcome:
    """Commit the call's VOIDs, then its ``unnumbered`` decisions, with ``effects``, in one record transaction."""
    assert call.session is not None
    if not (call.voids or unnumbered):
        return call.session.commit_effects(effects)
    expected = (*(void.id for void in call.voids), *(None for _ in unnumbered))
    return call.session.commit_ordered((*call.voids, *unnumbered), effects, expected)


def _lowered(call: TransitionState) -> Lowered | None:
    """The recheck threshold the call lowers, with its decision: the `proposed_recheck_from` of spec 013's latest
    comparison when it is earlier than the recorded `flow.recheck_from`, else None (FR-043)."""
    assert call.record is not None
    return lowered_threshold(call.facts.change_impact(), call.record.product.flow.recheck_from, call.today)


def _own_stage(call: TransitionState) -> Stage:
    """The stage the call leaves the project at: the edge's end for a step that moves the stage, the voided stage
    for a VOID the user names, else the stage it stood at."""
    assert call.edge is not None and call.record is not None
    if not call.recorded:
        return call.edge.to
    gate = _gate(call, call.edge.gate or "")
    if (
        _voiding(call)
        and gate is not None
        and STAGES.index(gate.stage) < STAGES.index(call.record.product.flow.stage)
    ):
        return gate.stage
    return _stage(call) or call.record.product.flow.stage


_GATE_STEPS = {Kind.single_human: _human_approval, Kind.provisional_full_human: _staged_step}

# Every step the call runs before it writes: the preflight `check_transition` runs, and `transition` runs first.
_PREFLIGHT = (
    _load,
    _project_voids,
    _merge,
    _check_order,
    _resolve_edge,
    _check_unrecorded,
    _check_destination,
    _check_storage,
    _check_approval,
    _check_requirements,
    _check_freeze,
    _check_hidden,
)


def _preflight(call: TransitionState) -> FlowResult | None:
    """Run every step before the write: None when the call is to write its step, else the result that ends it."""
    for step in _PREFLIGHT:
        result = step(call)
        if result is not None:
            return result
    return None


def _run(call: TransitionState) -> FlowResult:
    """The call: the preflight, then the write of the step it allows."""
    result = _preflight(call) or _write(call)
    assert result is not None, "the write gives the call's result"
    return result


def _fresh(
    state: TransitionState,
    to: Stage | None,
    version: str | None,
    request: TransitionRequest | None,
    vetting: bool = False,
) -> TransitionState:
    """A fresh copy of `state` for one call: the caller's fields, the call's `to`, `version` and `request`, and
    nothing derived yet. With `vetting`, it is the preflight that judges the next actions of `state`'s refusal: its
    own refusals give theirs unjudged, and it keeps the open profile findings `state` read, so one public call runs
    the profile check once."""
    return dataclasses.replace(
        state,
        to=to,
        version=version,
        request=request or TransitionRequest(),
        session=None,
        record=None,
        policy=None,
        context=None,
        profile=state.profile if vetting else None,
        sealed={},
        edge=None,
        edge_index=0,
        step="human",
        recorded=False,
        found=None,
        decision=None,
        listing=None,
        pending=(),
        reopened=None,
        voids=(),
        read_stage=None,
        reopening=(),
        notes=(),
        vet=not vetting,
    )


def _asked(call: TransitionState, result: FlowResult) -> FlowResult:
    """`result` with the owner's question for each finding of the call's version that goes to chat, the ones its
    `_load` derived, after its own next actions and each with no gate and its version (`with_escalations`; FR-040,
    FR-070): a refusal and a write alike. An error, or a call whose record didn't read, lists none."""
    if result.status is EnvelopeStatus.error or call.context is None:
        return result
    given = zip(result.next_actions, result.origins, result.bindings, strict=True)
    own = tuple(GateAction(action, gate, version) for action, gate, version in given)
    actions = with_escalations(own, call.context, _requested(call))
    if len(actions) == len(own):
        return result
    return dataclasses.replace(
        result,
        next_actions=tuple(found.action for found in actions),
        origins=tuple(found.gate for found in actions),
        bindings=tuple(found.version for found in actions),
    )


def _noticed(call: TransitionState, result: FlowResult) -> tuple[Finding, ...]:
    """The engine's information notice of each row out of scope on the call's version, or on every version the call
    read when it names none (`_scope_notices`; FR-020, FR-021): they come last in a result, after its findings and
    any refresh's. An error, or a call whose record didn't read, has none."""
    if result.status is EnvelopeStatus.error or call.context is None:
        return ()
    return _scope_notices(call.context, _requested(call))


def _with_notices(result: FlowResult, notices: tuple[Finding, ...]) -> FlowResult:
    return dataclasses.replace(result, findings=(*result.findings, *notices)) if notices else result


def _scope_notices(context: GateContext, version: str | None) -> tuple[Finding, ...]:
    """The engine's information notices of the rows out of scope on `version`, or on every version `context` read
    when it names none, in the order the call read them (`GateContext.scoped`)."""
    labels = list(context.scoped) if version is None else [version]
    return tuple(notice for label in labels for notice in context.scoped.get(label, ()))


def _file_failure(failure: FlowFileError | RecordTooLargeError) -> FlowResult:
    found = (failure.finding(),) if isinstance(failure, FlowFileError) else tuple(failure.findings())
    return FlowResult(EnvelopeStatus.error, None, findings=found)


def _once(
    state: TransitionState, to: Stage | None, version: str | None, request: TransitionRequest | None
) -> tuple[FlowResult, tuple[Finding, ...]]:
    """One run of the steps on a fresh copy of `state`, under the project lock, and the call's scope notices, which
    the caller puts after the result's findings (`_noticed`). A lock wait that runs out, or a record journal that
    can't settle, is the result with status `error`, before any file is read."""
    call = _fresh(state, to, version, request)
    try:
        with call.boundary.write([PRODUCT]) as session:
            call.session = session
            result = _asked(call, _run(call))
            findings = (*call.notes, *result.findings)
            result = dataclasses.replace(result, findings=findings, records=session.state.records)
            return result, _noticed(call, result)
    except JournalRefusedError as refusal:
        return FlowResult(EnvelopeStatus.error, None, findings=tuple(refusal.findings())), ()
    except (FlowFileError, RecordTooLargeError) as failure:
        return _file_failure(failure), ()


def check_transition(
    state: TransitionState,
    to: Stage | None = None,
    version: str | None = None,
    request: TransitionRequest | None = None,
) -> FlowResult | None:
    """The transition's preflight: every check `transition` runs before it writes, on the same call, in the same
    order, and nothing written. None when `transition` would take the call as asked and write its step (or find
    the provisional decision it recorded), else the result it would give: a refusal with its reason, findings and
    next actions (after them, the owner's question for each finding of the version it names, as `transition`
    gives it: `_asked`), an error, or the result of a repeat that writes nothing. It reads the project without
    the lock, so it is advice: `transition` judges the call again under the lock."""
    return _check(state, to, version, request)


def _check(
    state: TransitionState,
    to: Stage | None,
    version: str | None,
    request: TransitionRequest | None,
    vetting: bool = False,
) -> FlowResult | None:
    call = _fresh(state, to, version, request, vetting)
    try:
        result = _preflight(call)
        if result is None or vetting:
            return result
        return _with_notices(_asked(call, result), _noticed(call, result))
    except (FlowFileError, RecordTooLargeError) as failure:
        return _file_failure(failure)


def _bare_preflight(state: TransitionState) -> Preflight:
    """`check_transition` on the project `state` names, whose refusals give their next actions unjudged: the
    preflight that judges a refusal's next actions, or the gate state's steps, never judges its own. It judges
    them on the open profile findings `state` read, when it read them: one public call runs the profile check
    once."""

    def preflight(
        to: Stage | None, version: str | None, request: TransitionRequest | None = None
    ) -> FlowResult | None:
        return _check(state, to, version, request, vetting=True)

    return preflight


def _loaded_context(state: TransitionState, version: str | None) -> GateContext | None:
    """The gate state of the project `state` names, read as a call on `version` reads it; None when the record
    doesn't read."""
    call = _fresh(state, None, version, None)
    try:
        failed = _load(call)
    except (FlowFileError, RecordTooLargeError):
        return None
    return _context_of(call) if failed is None else None


def _membership(state: TransitionState, record: Record) -> Membership:
    """Where the items of the project `state` names are read (`items.Membership`): `record`, read now, and each
    version's verified record snapshot, each read once."""
    root = root_path(state.boundary.root)
    read: dict[str, Record | None] = {}

    def snapshot(label: str) -> Record | None:
        if label not in read:
            read[label] = sealed_record(root, record, label, legacy_record=state.legacy_record)
        return read[label]

    return Membership(record, snapshot)


def derived_gates_for(state: TransitionState, version: str | None = None) -> tuple[DerivedGate, ...]:
    """Every gate of the project `state` names, in flow order, as a call on `version` reads it: pending VOIDs
    applied (FR-017), each with the record items it concerns (`DerivedGate.items`): a gate on a recorded version
    those of that version's verified snapshot, any other those of the record now (`items.Membership`). Nothing when
    the record doesn't read."""
    context = _loaded_context(state, version)
    if context is None:
        return ()
    membership = _membership(state, context.record)
    return tuple(
        dataclasses.replace(gate, items=membership.items(gate.stage, gate.version)) for gate in context.gates
    )


def next_actions_for(state: TransitionState, version: str | None = None) -> tuple[EnvelopeNextAction, ...]:
    """The next actions of the project `state` names for a result on `version` (FR-038 to FR-040): its gate state,
    read as a call on `version` reads it, and each step judged by `check_transition`. Nothing when the record
    doesn't read, as a call would fail there too."""
    context = _loaded_context(state, version)
    return () if context is None else next_actions(context, version, _bare_preflight(state))


def item_next_actions_for(state: TransitionState, version: str | None = None) -> tuple[ItemAction, ...]:
    """`next_actions_for`'s calls, in its order, each with the record item it concerns, or None when it concerns
    the project as a whole (`next_actions.item_next_actions`; spec 008, FR-016, SC-006). Nothing when the record
    doesn't read."""
    context = _loaded_context(state, version)
    if context is None:
        return ()
    return item_next_actions(context, version, _bare_preflight(state), _membership(state, context.record))


def transition(
    state: TransitionState,
    to: Stage | None = None,
    version: str | None = None,
    request: TransitionRequest | None = None,
) -> FlowResult:
    """The one call that moves the flow (FR-008): from the project's current stage along the edge `to` names, or the
    only edge there is, with the approval `request` carries when the edge's gate needs one. The project is read and
    written under the write boundary's lock. The call is judged on the record its pending VOIDs leave, and a call
    that every step allows writes those VOIDs and its own step in one record transaction (FR-017). Its result, a
    refusal or a write, lists the owner's question for each finding of `version` that goes to chat after its own
    next actions (`_asked`; FR-040, FR-070), then the engine's out-of-scope notices, after the findings of a
    selection refresh too (`_noticed`)."""
    result, notices = _once(state, to, version, request)
    return _with_notices(_refreshed(state, result), notices)


def _refreshed(state: TransitionState, result: FlowResult) -> FlowResult:
    """`result`, with the findings of the selection refresh a committed advance triggers (spec 013, FR-055). The
    refresh runs after the advance's record transaction is done, so the advance stays committed whatever it does:
    one that raises gives its error finding beside the committed result."""
    if state.refresh is None or not result.advanced:
        return result
    try:
        plan = state.refresh()
    except Exception:  # noqa: BLE001 - whatever the refresh raises, the committed advance is not undone
        failed = error(
            REFRESH_FAILED, documents.manufacturing("selection").path, _REFRESH_FAILED, action=_REFRESH_ACTION
        )
        return dataclasses.replace(result, findings=(*result.findings, failed))
    return dataclasses.replace(result, findings=(*result.findings, *plan.findings), refresh=plan.kind.value)
