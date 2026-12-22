# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""Next actions from the gate state (spec 001, FR-038 to FR-041; research R13; US6).

`next_actions(context, version, preflight)` gives the calls that make sense next in the gate state `context` holds,
most useful first, as generated `EnvelopeNextAction` models. The gate state proposes the steps, and the transition's
own preflight decides each one (`check_transition`, which runs every check `transition` runs before it writes), so
no rule of which step is allowed is kept twice and no step is named that the transition refuses. A transition
result, a check result that changes what the gate state allows and spec 008's guide all get the same calls from one
state (FR-038; 008 FR-017), and `transition.next_actions_for` gives them for a project. Spec 008's builder puts
them into the envelope (FR-037). `version` is the version the result is on, such as the request's or the check's.

What the gate state proposes, in order:

1. while a gate reads `void`, the reopened gate's first step: the first edge through the earliest such gate, else
   the first edge out of its stage (FR-017; critique C6). A gate whose pending VOID the engine can't record, as the
   decision it withdraws holds no evidence digest, takes no step, so it proposes the question for the user instead
   (`held_question`), the edge-less release gate too;
2. the owner's re-confirmation in chat of each commitment that reads stale, the latest of its kind, as a question
   for the owner with `needs_user` true, bound to the version it was made on and originating from its gate (FR-040,
   amended; FR-069). A stale commitment counts for no later step until the owner re-confirms it;
3. on a stage that stands past a gate no decision closes (a hand edit, FR-018), the first such gate's step, and
   nothing after it. The transition refuses every step from there, so the preflight turns it into the refusal's
   question for the user (`stage_repair`);
4. the human step of each staged gate whose full check passed (FR-040);
5. the full check of each staged gate that is provisional, which opens its human step (FR-015);
6. each edge out of the stage, in flow order (FR-039, FR-040);
7. for each open finding, failing or unknown (`GateContext.escalated`, FR-070, amended 2026-12-20), the question
   for the owner, with `needs_user` true. For 0.3.0 no attempt is counted across versions, so every such finding
   asks at once; counting is bead `bhn-mol-g7o.25`. The findings are those of
   `version`, or of every version the call read when it names none (fail closed). They come after whatever the
   gate state gives, a hand-edited stage's step included, and concern the project as a whole. Each question names
   the finding's producer bundle and manifest, so two bundles that give the same finding id and code get two. A
   transition result, a refusal or a write, lists the same questions after its own next actions
   (`with_escalations`).

A step names `to`, and the version: a staged gate's recorded step names the version its provisional decision is
on, a plain edge none, and any other gate step `version`. Whether it waits for the user is the gate's own rule
(`asks_user`): a gate step that needs an approval does. The preflight then judges the exact call the step names.
It judges it once, but for a step that waits for the user and names no gate view, which it judges a second time
with the fresh view the first refusal shows (`_approved`):

- a step that doesn't wait for the user, as it stands: taken, it is the step's call with `needs_user` false;
- a step that waits for the user, with the user's approval of the gate view it shows: taken, it is the step's call
  with `needs_user` true. The approval the preflight judges with is a stand-in, never written, and a call that
  passes without it doesn't count;
- refused: the prerequisites the refusal names, a check to run or a question for the user, and never a step, so a
  guard that fails, a skipped gate, a sweep with an unproved interval or an incomplete recheck window names nothing.

Each call is listed once.

`item_next_actions` gives the same calls, in the same order, each with the record item it concerns: the items of
the gate the call originates from, at that gate's stage, read for the version the call is bound to
(`items.Membership`; spec 008, FR-016, SC-006), so a step through the parts gate concerns each part the step's
version holds. A step and a gate's check or question are bound to the version they name, the gate's recorded
version for a check or question; one bound to no version reads the current record. A call that originates from a
gate that concerns the project as a whole, from a plain edge or from no gate, concerns no item and comes once with
none. A prerequisite a refusal names in place of a step originates from the gate the refusal gives it for
(`Judged.origins`), bound to the version the refusal gives it (`Judged.bindings`), never the step's own only because
it names the step's gate: a step to the version it names, a held gate's question to that gate's recorded version,
the question of a stage that stands past a gate to none. A call comes once for each item it concerns; a value
in its arguments that equals an item doesn't count.

`vetted_gate_actions` holds a refusal's own next actions to the same rule: the transition builds them from the call it
refused, and each step among them is judged by the preflight for its exact arguments before the refusal gives it,
with the stand-in approval when it `needs_user`, and its own `listing_sha256` when it carries one. A step the
preflight refuses gives that refusal's prerequisites instead, or nothing, each with the gate it originates from.
The preflight that judges them doesn't judge its own refusals' actions.

`stage_findings` reports each gate a stage stands past, with its subject and the `path:line` of `flow.stage` in
product.yaml that spec 008's order reads, and `decision_line` the front-matter line of a decision file (FR-041).
`unapproved_edges` is the order check the transition and these next actions share.

What this leaves to later beads, naming no call rather than a wrong one:

- STUB(bhn-9fbb): the release step has no edge and the transition doesn't take it yet, so the `release` stage
  lists nothing but a held gate's question.
- Finding routes (FR-040, amended; FR-070): no activity names its next call yet, so a routed finding that asks
  nothing of the owner, such as a passing one, is not listed.
- No step repairs a hand-edited stage: the question asks the user to set `flow.stage` back by hand.
"""

from __future__ import annotations

from collections.abc import Collection, Sequence
from dataclasses import dataclass
from typing import Protocol

from benchhand_contracts import Finding
from benchhand_contracts.models.envelope.envelope_schema import EnvelopeNextAction
from benchhand_contracts.models.flow.activation_schema import CommitmentFacts, FindingFacts, Kind
from benchhand_contracts.models.flow.flow_schema import (
    FlowEdge,
    GateView,
    TransitionApproval,
    TransitionRequest,
)
from benchhand_contracts.models.record.common_schema import Stage
from benchhand_contracts.models.record.decision_schema import GateDecision, Status
from pydantic import ValidationError

from benchhand_core.flow.activation import FULL_CHECK_BUNDLE, GateContext, commitment_states
from benchhand_core.flow.decision_request import CHECKS_TOOL, GUIDE_TOOL, TRANSITION_TOOL
from benchhand_core.flow.findings import STAGE_UNAPPROVED
from benchhand_core.flow.gates import STAGES, DerivedGate, effective_gate_decisions, judged_on
from benchhand_core.flow.items import Membership, RecordItem
from benchhand_core.flow.migration import migrated_gate_approvals
from benchhand_core.gateflow.definition import LoadedFlow
from benchhand_core.gateflow.locate import YamlLocator, compose
from benchhand_core.record import documents
from benchhand_core.record.finding import error, pointer
from benchhand_core.record.formats import FRONT_MATTER, FormatError
from benchhand_core.record.model import Record

__all__ = [
    "GateAction",
    "ItemAction",
    "Judged",
    "Preflight",
    "asks_user",
    "decision_line",
    "describe",
    "held_question",
    "item_next_actions",
    "next_actions",
    "reconfirm_question",
    "stage_findings",
    "stage_line",
    "stage_question",
    "stage_repair",
    "step_version",
    "traced_edges",
    "unapproved_edges",
    "vetted_gate_actions",
    "withdrawn_decision",
]

PRODUCT = documents.PRODUCT.path
_STAGE_POINTER = pointer("flow", "stage")
_UNAPPROVED = "the stage is past a gate that no decision approves"
_UNAPPROVED_ACTION = (
    "Ask the user: flow.transition refuses every step from this stage. Setting flow.stage back to {stage} by hand "
    "lets gate {gate}'s step be taken."
)
_EVIDENCE_POINTER = pointer("evidence_sha256")
# The states of a staged gate whose recorded edge is a step still to take.
_RECORDED = ("provisional", "full_passed")
_UNPASSED = ("open", "void")


def describe(edge: FlowEdge) -> str:
    through = "" if edge.gate is None else f" through gate {edge.gate}"
    return f"{edge.from_.value} to {edge.to.value}{through}"


# --- the order check (FR-018) --------------------------------------------------------------------------------


def _closed(gate: DerivedGate, edge: FlowEdge) -> bool:
    """Whether the stage may stand past `edge`: a single human gate holds a decision that approves this very edge, and a
    staged gate has begun, so it isn't open or void, on a decision that names this very edge (FR-063)."""
    named = (edge.from_.value, edge.to.value)
    if gate.kind is Kind.provisional_full_human:
        return gate.state not in _UNPASSED and gate.transition == named
    return judged_on(gate, named).approved


def unapproved_edges(
    flow: LoadedFlow, gates: Sequence[DerivedGate], stage: Stage, traced: Collection[tuple[str, str]] = ()
) -> tuple[FlowEdge, ...]:
    """The gated edges the stage `stage` stands past, in stage order, whose gate no decision closes: the state a hand
    edit of `flow.stage` leaves (FR-018). A gate on more than one edge is closed by a decision that names any one of
    them, so the edge the record didn't take needs none; it is reported once, by its first edge. `traced` holds the
    (from, to) edge each migrated gate approval's trace names (spec 012, FR-053): for this order check only, a trace
    closes the gate of the very edge it names (lead ruling 2026-12-17, FR-039)."""
    by_id = {gate.id: gate for gate in gates}
    behind = [
        edge
        for edge in flow.flow.edges
        if edge.gate is not None and STAGES.index(edge.to) <= STAGES.index(stage)
    ]
    closed = {
        edge.gate
        for edge in behind
        if _closed(by_id[edge.gate or ""], edge) or (edge.from_.value, edge.to.value) in traced
    }
    behind.sort(key=lambda edge: STAGES.index(edge.to))
    first: dict[str, FlowEdge] = {}
    for edge in behind:
        if edge.gate not in closed:
            first.setdefault(edge.gate or "", edge)
    return tuple(first.values())


def traced_edges(record: Record) -> frozenset[tuple[str, str]]:
    """The (from, to) edge each migrated gate approval of `record` names in its trace, which only `record migrate`
    writes (FR-053). An approval the trace doesn't find, such as a proposed or rejected one, gives none."""
    return frozenset(
        (front.migrated_gate.from_.value, front.migrated_gate.to.value)
        for front in migrated_gate_approvals(record.decisions)
        if front.migrated_gate is not None
    )


def stage_line(product_text: str | None) -> int | None:
    """The line of `flow.stage` in the text of product.yaml; None with no text, or text that doesn't compose or
    holds no `flow.stage`, so no finding names a line it can't tell."""
    if product_text is None:
        return None
    try:
        root = compose(product_text)
    except FormatError:
        return None
    locator = YamlLocator(product_text, root)
    found = locator.at(_STAGE_POINTER)
    return found.line if locator.at(pointer("flow")) != found else None


def decision_line(decision_text: str | None) -> int | None:
    """The line of `evidence_sha256` in the front matter of a decision file's text, or of the front matter's first
    line when it holds none; None with no text, or text whose front matter doesn't compose (FR-041)."""
    match = None if decision_text is None else FRONT_MATTER.match(decision_text)
    if match is None:
        return None
    front = match["front"] or ""
    try:
        root = compose(front)
    except FormatError:
        return None
    return YamlLocator(front, root).at(_EVIDENCE_POINTER).line + 1  # the front matter starts after `---`


def stage_findings(edges: Sequence[FlowEdge], line: int | None = None) -> tuple[Finding, ...]:
    """One `flow.stage.unapproved` for the gate of each edge of `unapproved_edges`: its subject is the gate, and its
    location product.yaml at `flow.stage`, on `line` when it is known (`stage_line`; FR-041). Its action names the
    repair of the first such gate, which the transition's question names too (`stage_repair`)."""
    if not edges:
        return ()
    action = _UNAPPROVED_ACTION.format(stage=edges[0].from_.value, gate=edges[0].gate)
    return tuple(
        error(
            STAGE_UNAPPROVED,
            PRODUCT,
            _UNAPPROVED,
            pointer=_STAGE_POINTER,
            line=line,
            subject=edge.gate,
            action=action,
        )
        for edge in edges
    )


# --- a held gate (FR-017) -------------------------------------------------------------------------------------


def withdrawn_decision(flow: LoadedFlow, record: Record, gate: DerivedGate) -> GateDecision | None:
    """The decision the gate's pending VOID withdraws: its latest effective decision on the version it voids."""
    found = [
        front
        for front in effective_gate_decisions(flow, record)
        if front.gate == gate.id and front.version == gate.version and front.status is not Status.void
    ]
    return found[-1] if found else None


def _held(context: GateContext, gate: DerivedGate | None) -> bool:
    """Whether `gate` reads `void` on a pending VOID the engine can't record: the decision it withdraws is gone or
    holds no evidence digest, so no VOID of it can be written and the gate takes no step."""
    if gate is None or not gate.pending_void:
        return False
    withdrawn = withdrawn_decision(context.flow, context.record, gate)
    return withdrawn is None or withdrawn.evidence_sha256 is None


def held_question(flow: LoadedFlow, record: Record, gate: DerivedGate) -> str:
    """What the user is told about `gate`'s pending VOID the engine can't record, and what ends the hold: a VOID of
    the decision it withdraws on the record, which no transition writes, or the end of the result that voids it."""
    withdrawn = withdrawn_decision(flow, record, gate)
    named = "the decision it withdraws" if withdrawn is None else withdrawn.id
    return (
        f"Ask the user how to go on: gate {gate.id} stays void on {gate.version} and takes no step. The engine "
        f"can't record the VOID of {named}, which holds no evidence digest, and a VOID the user names through "
        f"flow.transition needs that digest too. The hold ends once a VOID of {named} is on the record or the "
        f"result that voids {gate.version} no longer stands. Don't take another step, a wrapper or another tool "
        "to get past this gate."
    )


# --- a hand-edited stage (FR-018, FR-039) ---------------------------------------------------------------------


def stage_repair(edge: FlowEdge) -> str:
    """What the user is told about a stage that stands past the gate of `edge`, the first gate no decision closes:
    the transition refuses every step from there, that gate's own step too, and the engine has no step that repairs
    the stage yet, so the call is the question for the user."""
    return (
        f"Ask the user how to go on: flow.stage in {PRODUCT} stands past gate {edge.gate}, which no decision "
        "approves, so flow.transition refuses every step from this stage, that gate's own step too. Setting "
        f"flow.stage back to {edge.from_.value} by hand, where the step {describe(edge)} leaves from, lets that "
        "step be taken; the engine has no step that repairs the stage yet. Don't take another step, a wrapper or "
        "another tool to get past this gate."
    )


def stage_question(edge: FlowEdge) -> EnvelopeNextAction:
    """The next action of a stage that stands past the gate of `edge`: the question for the user (`stage_repair`)."""
    return EnvelopeNextAction(tool=GUIDE_TOOL, reason=stage_repair(edge), needs_user=True)


# --- the calls ------------------------------------------------------------------------------------------------


class Judged(Protocol):
    """What the transition's preflight gives for a call it doesn't take as asked: `FlowResult`'s fields that the
    next actions read. `origins` holds the id of the gate each next action originates from, in their order, None
    for one that originates from no gate, and `bindings` the version each is bound to, None for the record now."""

    @property
    def reason(self) -> str | None: ...
    @property
    def findings(self) -> tuple[Finding, ...]: ...
    @property
    def next_actions(self) -> tuple[EnvelopeNextAction, ...]: ...
    @property
    def origins(self) -> tuple[str | None, ...]: ...
    @property
    def bindings(self) -> tuple[str | None, ...]: ...
    @property
    def gate_view(self) -> GateView | None: ...


class Preflight(Protocol):
    """The transition's own check of one call, `check_transition` bound to a project: None when `transition` would
    take the call as asked and write its step, else the result it would give without writing anything."""

    def __call__(
        self, to: Stage | None, version: str | None, request: TransitionRequest | None = None
    ) -> Judged | None: ...


@dataclass(frozen=True)
class _Step:
    """A step to offer: the edge, the version it names, why, and the gate that proposes it, None for a plain
    edge."""

    edge: FlowEdge
    version: str | None
    why: str
    gate: DerivedGate | None = None


@dataclass(frozen=True)
class _Offer:
    """A call to offer that is no step, such as a check to run or a question for the user, the gate that proposes
    it and the version it is bound to."""

    action: EnvelopeNextAction
    gate: DerivedGate
    version: str | None


@dataclass(frozen=True)
class GateAction:
    """A next action, the id of the gate it originates from, None for one that originates from no gate, and the
    version it is bound to, None for the record as it reads now."""

    action: EnvelopeNextAction
    gate: str | None
    version: str | None


@dataclass(frozen=True)
class _Found:
    """A call the gate state gives, the gate it originates from, None for none, and the version it is bound to."""

    action: EnvelopeNextAction
    gate: DerivedGate | None
    version: str | None


@dataclass(frozen=True)
class ItemAction:
    """One next action and the record item it concerns: None when it concerns the project as a whole."""

    action: EnvelopeNextAction
    item: RecordItem | None


# A stand-in for the user's approval, so the preflight can judge whether a step that waits for the user passes
# once the user approves the gate view it shows. It is never written: only the call the user makes is.
_STAND_IN = TransitionApproval.model_validate({"channel": "chat", "by": "the user", "quote": "Approved."})
_VIEW_STALE = "approval.view_stale"


def _gate(context: GateContext, gate_id: str | None) -> DerivedGate | None:
    return next((gate for gate in context.gates if gate.id == gate_id), None)


def _stage(context: GateContext) -> Stage:
    """The stage the project reads at: the earliest stage a pending VOID reopens when it is earlier than
    `flow.stage` (FR-017), else `flow.stage`."""
    stage = context.record.product.flow.stage
    voided = [gate.stage for gate in context.gates if gate.pending_void]
    earliest = min(voided, key=STAGES.index, default=stage)
    return earliest if STAGES.index(earliest) < STAGES.index(stage) else stage


def step_version(gate: DerivedGate | None, version: str | None) -> str | None:
    """The version a step through `gate` names: none on a plain edge, the version a staged gate's recorded step is
    on, else `version`. Whether the step passes on it is the preflight's to judge."""
    if gate is None:
        return None
    if gate.kind is Kind.provisional_full_human and gate.state in _RECORDED:
        return gate.version
    return version


def _held_action(context: GateContext, gate: DerivedGate) -> EnvelopeNextAction:
    return EnvelopeNextAction(
        tool=GUIDE_TOOL, reason=held_question(context.flow, context.record, gate), needs_user=True
    )


def _reopened(context: GateContext, version: str | None) -> list[_Step | _Offer]:
    """The earliest gate that reads `void`: its question when its pending VOID holds it, which needs no edge, so the
    edge-less release gate asks too (`_check_unrecorded`); else its first step, the first edge through it, else the
    first edge out of its stage (FR-017; critique C6)."""
    void = sorted((g for g in context.gates if g.state == "void"), key=lambda g: STAGES.index(g.stage))
    if not void:
        return []
    gate = void[0]
    if _held(context, gate):
        return [_Offer(_held_action(context, gate), gate, gate.version)]
    edges = context.flow.flow.edges
    edge = next((e for e in edges if e.gate == gate.id), None) or next(
        (e for e in edges if e.from_ == gate.stage), None
    )
    if edge is None:
        return []
    return [_Step(edge, step_version(gate, version), "Take the reopened gate's first step", gate)]


def _recorded(context: GateContext, stage: Stage) -> list[tuple[DerivedGate, FlowEdge]]:
    """Each staged gate's recorded edge that ends at or before `stage`, with its human step still to come, in flow
    order."""
    reached = STAGES.index(stage)
    found = []
    for edge in context.flow.flow.edges:
        gate = _gate(context, edge.gate)
        if (
            gate is not None
            and gate.kind is Kind.provisional_full_human
            and gate.state in _RECORDED
            and gate.transition == (edge.from_.value, edge.to.value)
            and STAGES.index(edge.to) <= reached
        ):
            found.append((gate, edge))
    return found


def _full_check(gate: DerivedGate) -> EnvelopeNextAction:
    return EnvelopeNextAction(
        tool=CHECKS_TOOL,
        arguments={"version": gate.version, "check": FULL_CHECK_BUNDLE},
        reason=f"Run the full check on {gate.version}; the human step of gate {gate.id} opens once it passes.",
        needs_user=False,
    )


def reconfirm_question(commitment: CommitmentFacts) -> str:
    """What the owner is asked about a stale `commitment`: the items known to have changed since it was made, and
    that only the owner's re-confirmation in chat, which records a new commitment, makes it count again (FR-069)."""
    changed = ", ".join(commitment.changed or ()) or "its basis"
    return (
        f"Ask the owner to re-confirm the {commitment.kind.value} committed on {commitment.version} "
        f"({commitment.decision}) in chat: {changed} changed since. It reads stale and counts for no later step until "
        f"the owner re-confirms it, which records a new {commitment.kind.value} commitment, also once the bytes are "
        "restored."
    )


def _reconfirmations(context: GateContext) -> list[_Step | _Offer]:
    """The owner's re-confirmation of each kind's latest commitment that reads stale, in the record's order; an
    earlier commitment of a kind is superseded by its latest, so it needs none. None under the legacy profile."""
    bindings = context.flow.flow.commitments
    if bindings is None:
        return []
    latest = {commitment.kind: commitment for commitment in commitment_states(context)}
    offers: list[_Step | _Offer] = []
    for commitment in latest.values():
        gate = _gate(context, getattr(bindings, commitment.kind.value).gate)
        if commitment.stale and gate is not None:
            action = EnvelopeNextAction(
                tool=GUIDE_TOOL, reason=reconfirm_question(commitment), needs_user=True
            )
            offers.append(_Offer(action, gate, commitment.version))
    return offers


def _proposed(context: GateContext, version: str | None) -> list[_Step | _Offer]:
    """What the gate state proposes, most useful first, before the preflight judges any step (the module docstring
    gives the order)."""
    stage = _stage(context)
    proposed = _reopened(context, version) + _reconfirmations(context)
    behind = unapproved_edges(context.flow, context.gates, stage, traced_edges(context.record))
    if behind:
        return [*proposed, _Step(behind[0], version, "Take the missing step", _gate(context, behind[0].gate))]
    recorded = _recorded(context, stage)
    proposed += [
        _Step(edge, gate.version, "Take the human step the passing full check opened", gate)
        for gate, edge in recorded
        if gate.state == "full_passed"
    ]
    proposed += [
        _Offer(_full_check(gate), gate, gate.version)
        for gate, _ in recorded
        if gate.state == "provisional" and not _held(context, gate)
    ]
    proposed += [
        _Step(
            edge,
            step_version(_gate(context, edge.gate), version),
            "Take the next step",
            _gate(context, edge.gate),
        )
        for edge in context.flow.flow.edges
        if edge.from_ == stage
    ]
    return proposed


def _prerequisites(judged: Judged) -> list[GateAction]:
    """The calls a refusal names that aren't steps, each with the gate it originates from and the version it is
    bound to (`Judged.origins`, `Judged.bindings`): a check to run or a question for the user. A step it names is judged as a step of its own, if the gate state
    proposes it, and the guide a refusal that names nothing falls back to is no prerequisite."""
    return [
        GateAction(action, gate, version)
        for action, gate, version in zip(judged.next_actions, judged.origins, judged.bindings, strict=True)
        if action.tool != TRANSITION_TOOL
        and not (action.tool == GUIDE_TOOL and not action.needs_user and action.reason == judged.reason)
    ]


def asks_user(context: GateContext, edge: FlowEdge) -> bool:
    """Whether the step on `edge` waits for the user: only a gate step that needs an approval does. A staged gate's
    provisional step, its next step while it is open or void, never takes one (FR-014, FR-040)."""
    if edge.gate is None:
        return False
    gate = _gate(context, edge.gate)
    if gate is not None and gate.kind is Kind.provisional_full_human and gate.state in _UNPASSED:
        return False
    return context.policy.needs_approval(edge.gate)


def _stale_view(judged: Judged) -> GateView | None:
    """The fresh gate view of a refusal for a stale or unnamed view alone, which the user is shown; else None."""
    if [finding.code for finding in judged.findings] != [_VIEW_STALE]:
        return None
    return judged.gate_view


def _approved(preflight: Preflight, request: TransitionRequest) -> Judged | None:
    """The preflight's judgement of `request` with the user's approval, the stand-in when it carries none, of the
    gate view it names: None when the transition takes it. A request that names no view is judged with the fresh
    view its first refusal shows, the view the user is shown and approves (FR-073)."""
    approved = request.model_copy(update={"approval": request.approval or _STAND_IN})
    judged = preflight(None, None, approved)
    view = None if judged is None or request.listing_sha256 is not None else _stale_view(judged)
    if view is None:
        return judged
    return preflight(None, None, approved.model_copy(update={"listing_sha256": view.listing_sha256}))


def _verdict(preflight: Preflight, request: TransitionRequest, asks: bool) -> Judged | None:
    """The preflight's judgement of the exact call an action names: with the user's approval when it `asks` for
    the user (`_approved`), else as it stands. None when the transition takes it."""
    return _approved(preflight, request) if asks else preflight(None, None, request)


def _judge(preflight: Preflight, step: _Step, asks: bool) -> list[GateAction]:
    """The call that takes `step`, with `needs_user` as `asks` says, when the transition takes that exact call: as
    it stands, or with the user's approval when it asks; else what the refusal names as a prerequisite, or nothing
    (FR-039, FR-040). Each comes with the gate it originates from and the version it is bound to: the step's for
    its own call."""
    to, version = step.edge.to, step.version
    refusal = _verdict(preflight, TransitionRequest(to=to, version=version), asks)
    if refusal is not None:
        return _prerequisites(refusal)
    arguments = {"to": to.value} | ({} if version is None else {"version": version})
    reason = f"{step.why}: {describe(step.edge)}."
    action = EnvelopeNextAction(tool=TRANSITION_TOOL, arguments=arguments, reason=reason, needs_user=asks)
    return [GateAction(action, step.edge.gate, version)]


def _vet(preflight: Preflight, found: GateAction) -> list[GateAction]:
    """`found` when it is no step, or a step the transition takes as its arguments name it: with the user's
    approval when it `needs_user`, else as it stands. A step it refuses gives what that refusal names as a
    prerequisite, with the gate each originates from, or nothing. A step whose arguments no request takes is
    refused too."""
    action = found.action
    if action.tool != TRANSITION_TOOL:
        return [found]
    try:
        request = TransitionRequest.model_validate(action.arguments or {})
    except ValidationError:
        return []
    refusal = _verdict(preflight, request, action.needs_user)
    return [found] if refusal is None else _prerequisites(refusal)


def vetted_gate_actions(actions: Sequence[GateAction], preflight: Preflight) -> tuple[GateAction, ...]:
    """`actions`, each step judged by the transition's own preflight for its exact arguments (`_vet`), so a
    refusal names no step the transition refuses either; each call once, with the gate it first originates from.
    `preflight` must not vet the actions of the refusals it gives, or it would judge them again without end."""
    vetted = [kept for found in actions for kept in _vet(preflight, found)]
    seen: set[str] = set()
    kept = []
    for found in vetted:
        key = _call(found.action)
        if key not in seen:
            seen.add(key)
            kept.append(found)
    return tuple(kept)


def _call(action: EnvelopeNextAction) -> str:
    """What makes `action` one call: its tool and arguments, and a question's reason too."""
    fields = {"tool", "arguments", "reason"} if action.tool == GUIDE_TOOL else {"tool", "arguments"}
    return action.model_dump_json(include=fields)


def _once(actions: Sequence[EnvelopeNextAction]) -> tuple[EnvelopeNextAction, ...]:
    """`actions` in order, each call once (`_call`)."""
    seen: set[str] = set()
    kept = []
    for action in actions:
        key = _call(action)
        if key not in seen:
            seen.add(key)
            kept.append(action)
    return tuple(kept)


def _bound(context: GateContext, step: _Step, judged: GateAction) -> _Found:
    """`judged`, a call the judgement of `step` gives, bound to the version it carries: when it originates from the
    step's own edge, from the gate that proposed the step; else from the gate it names."""
    gate = step.gate if judged.gate == step.edge.gate else _gate(context, judged.gate)
    return _Found(judged.action, gate, judged.version)


def _escalation(label: str, finding: FindingFacts) -> EnvelopeNextAction:
    """The question for the owner about `finding` on `label`, which goes to chat (FR-070). It names the finding by
    its code and id and the producer bundle and manifest that hold it, so two bundles that give the same id and code
    each get their own question (`_call`), and quotes no value of it."""
    why = f"it is open and reads {finding.outcome.value}"
    producer = f"{finding.producer.bundle} (manifest sha256 {finding.producer.manifest_sha256})"
    reason = (
        f"Ask the owner in chat about finding {finding.id} ({finding.code}) of {producer} on {label}: {why}. Its "
        "route doesn't take it further without the owner."
    )
    return EnvelopeNextAction(tool=GUIDE_TOOL, reason=reason, needs_user=True)


def _escalations(context: GateContext, version: str | None) -> list[_Found]:
    """The owner's question for each finding of `version` that goes to chat, or of every version the call read when
    it names none, each bound to its version and to no gate."""
    labels = list(context.escalated) if version is None else [version]
    return [
        _Found(_escalation(label, finding), None, label)
        for label in labels
        for finding in context.escalated.get(label, ())
    ]


def with_escalations(
    actions: Sequence[GateAction], context: GateContext, version: str | None
) -> tuple[GateAction, ...]:
    """`actions` in order, then the owner's question for each finding of `version` that goes to chat, or of every
    version the call read when it names none (`_escalations`), each bound to its version and to no gate, and each
    question once and none that `actions` lists already (`_call`): what a transition result lists after its own
    next actions, a refusal's and a write's alike (FR-040, FR-070)."""
    seen = {_call(found.action) for found in actions}
    kept = list(actions)
    for found in _escalations(context, version):
        key = _call(found.action)
        if key not in seen:
            seen.add(key)
            kept.append(GateAction(found.action, None, found.version))
    return tuple(kept)


def _attributed(context: GateContext, version: str | None, preflight: Preflight) -> list[_Found]:
    """Every call the gate state gives, in order and before any is dropped as a repeat, each with the gate it
    originates from and the version it is bound to."""
    found: list[_Found] = []
    for proposed in _proposed(context, version):
        if isinstance(proposed, _Offer):
            found.append(_Found(proposed.action, proposed.gate, proposed.version))
            continue
        judged = _judge(preflight, proposed, asks_user(context, proposed.edge))
        found += [_bound(context, proposed, action) for action in judged]
    return found + _escalations(context, version)


def next_actions(
    context: GateContext, version: str | None, preflight: Preflight
) -> tuple[EnvelopeNextAction, ...]:
    """The calls that make sense next in the gate state of `context`, most useful first (FR-038 to FR-040), for a
    result on `version`. The gate state proposes the steps, and the transition's own preflight decides each one,
    so no step is named that `transition` refuses. The module docstring gives the order."""
    return _once([found.action for found in _attributed(context, version, preflight)])


def _concerned(found: _Found, membership: Membership) -> tuple[RecordItem | None, ...]:
    """The items `found` concerns: its gate's at the gate's stage, read for the version it is bound to, or None
    alone for a call of the project as a whole."""
    items = () if found.gate is None else membership.items(found.gate.stage, found.version)
    return items or (None,)


def item_next_actions(
    context: GateContext, version: str | None, preflight: Preflight, membership: Membership
) -> tuple[ItemAction, ...]:
    """The calls of `next_actions`, in its order, each once for every record item it concerns, or once with None
    when it concerns the project as a whole (spec 008, FR-016), the items read through `membership`. A call that
    two gates give concerns the items of both. So an item's first next action is the first entry that names it."""
    by_call: dict[str, tuple[EnvelopeNextAction, dict[RecordItem | None, None]]] = {}
    for found in _attributed(context, version, preflight):
        items = _concerned(found, membership)
        by_call.setdefault(_call(found.action), (found.action, {}))[1].update(dict.fromkeys(items))
    return tuple(ItemAction(action, item) for action, items in by_call.values() for item in items)
