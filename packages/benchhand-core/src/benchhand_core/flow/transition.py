# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The transition service: the one call that moves the flow (spec 001, FR-008 to FR-013, FR-018; research R7 to R9;
US1). This is the transition core: plain edges, single human gates and their refusals. The next-action, obligation
and merge producers are wired into it by bead `bhn-qgpq`.

`transition(state, to, version, request)` runs a fixed list of step functions over one `TransitionState` (R9). Each
returns None to go on, or the result that ends the call:

1. `_load`: the record, the effective policy and the derived gate states, read once under the project lock. A
   record past the assembly size budget (FR-055) is an error here, before any version is read;
2. `_merge`: the call's `to` and `version` and the request's are one;
3. `_check_order`: every gate behind the stage is closed. A record whose `flow.stage` was edited by hand past an
   unapproved gate isn't prevented (FR-018); the engine reports `flow.stage.unapproved` naming the gate, and refuses
   a transition from there with that gate's step as the next action, before any edge is resolved, so a hand edit to
   a stage no edge leaves still names the missing step;
4. `_resolve_edge`: the one edge the call takes out of the current stage, or the refusal that names the next
   valid call (FR-010);
5. `_check_approval`: a single human gate needs the user's approval unless the policy says none is needed, when the
   engine records the decision with channel `auto` (FR-009, FR-011). An empty, blank or declined answer records
   nothing and leaves the gate open (FR-012). The decision records the approval scope, every item the record holds
   with its fingerprint, and an item that can't be fingerprinted refuses it (spec 012, FR-024, FR-069). A person's
   approval names the `listing_sha256` of the gate view the user saw, which the call rebuilds from the record as
   read under the lock: one that is missing or differs refuses with `approval.view_stale`, the fresh view in
   `gate_view` and a replay next action that carries the fresh digest. An approval that passes confirms every
   entry its view listed (FR-064, FR-065, FR-073);
6. `_check_requirements`: the edge's guard and the human step's requirements hold, or the call is refused;
7. `_check_freeze`: the design freeze edge only: the freeze check runs after the entries the decision of the step
   confirms, and what remains, an entry the decision doesn't confirm, refuses the call with one `approval.unconfirmed`
   finding each (spec 012, FR-036, FR-061, FR-064). The decision records the current evidence digest, which clears
   an evidence blocker it listed. A freeze edge through no gate, which a caller's flow may declare, has no step
   and no decision: the check runs on the listing of the record as it reads now with nothing confirmed, so any
   entry, an evidence blocker included, refuses it. Any other edge goes on, so the next person's gate is never
   blocked by a stale earlier approval;
8. `_write`: the decision and the stage, through the write boundary, in one record transaction that orders the
   decision with its effect (FR-018). A plain edge needs no approval and writes no decision (FR-009).

A refused call has status `refused`, a reason and at least one next action, and writes nothing: the stage stays. A
call the engine can't judge, an unreadable record or policy or a failed write, has status `error` and its findings.

What this call leaves to later beads, refusing each fail closed rather than guessing:

- STUB(bhn-glzn): a staged gate's provisional and full steps. A staged gate's edge is refused.
- STUB(bhn-bq8): a VOID, the user's or the engine's, and the release step: a request with `decision` is refused,
  on a plain edge too, so a declined request never moves the stage.
- STUB(bhn-bnny): a gate decision names the one edge through its gate as its transition (research R8) until
  spec 16's decision names the transition it approves.
- A gate decision carries the evidence digest of the built version it names (spec 012, FR-032, FR-068), so an
  approval with no built version is refused; spec 007 gives no digest of a call with none.
"""

from __future__ import annotations

import dataclasses
import datetime
from collections.abc import Collection, Sequence
from dataclasses import dataclass, field
from pathlib import Path

from benchhand_contracts import Finding
from benchhand_contracts.models.envelope.envelope_schema import EnvelopeNextAction, EnvelopeStatus
from benchhand_contracts.models.flow.activation_schema import Kind
from benchhand_contracts.models.flow.flow_schema import FlowEdge, GateView, TransitionRequest
from benchhand_contracts.models.record.common_schema import Stage
from benchhand_contracts.models.record.decision_schema import GateDecision
from pydantic import ValidationError

from benchhand_core.flow.activation import (
    GateContext,
    GateInputs,
    SealedVersion,
    bindings,
    edge_activation,
    gate_activation,
    gate_context,
    read_sealed_version,
    refused_sealed_version,
)
from benchhand_core.flow.approval_scope import ItemScope, item_scope
from benchhand_core.flow.boundary import JournalRefusedError, WriteBoundary, WriteSession
from benchhand_core.flow.cel import FlowCel
from benchhand_core.flow.decision_request import (
    GUIDE_TOOL,
    TRANSITION_TOOL,
    RequestContext,
    decision_for_request,
)
from benchhand_core.flow.decision_writer import GateDecisionError
from benchhand_core.flow.definition import GateRequirement, LoadedFlow
from benchhand_core.flow.facts import FactReader, NoLateFacts
from benchhand_core.flow.files import FlowFileError, root_path
from benchhand_core.flow.findings import STAGE_UNAPPROVED
from benchhand_core.flow.freeze_check import check_freeze
from benchhand_core.flow.gate_view import build_listing
from benchhand_core.flow.gates import STAGES, DerivedGate, judged_on
from benchhand_core.flow.item_states import Selector, item_states
from benchhand_core.flow.listing import Listing
from benchhand_core.flow.merge import GateStepCheck, check_gate_step
from benchhand_core.flow.migration import migrated_gate_approvals
from benchhand_core.flow.policy import EffectivePolicy, PolicyService
from benchhand_core.flow.records import read_evaluation_record
from benchhand_core.flow.snapshot import Sealed, sealed_snapshot, unsealed_items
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

__all__ = [
    "GUIDE_TOOL",
    "FlowResult",
    "TransitionState",
    "stage_findings",
    "transition",
    "unapproved_edges",
]

PRODUCT = documents.PRODUCT.path

_NO_DIGEST = "0" * 64
_NO_EVIDENCE = (
    "an approval needs the evidence digest of a built version, and the call names none that forms one"
)
_EVIDENCE_UNAVAILABLE_ACTION = "Name a built version in the step; the approval records its evidence digest."
_UNAPPROVED = "the stage is past a gate that no decision approves"
_UNAPPROVED_ACTION = "Take the gate's step with flow.transition; the stage stays where it is."


@dataclass(frozen=True)
class FlowResult:
    """What one transition gives spec 008's builder (data-model.md, `FlowResult`): the status (`ok`, `refused` or
    `error`), the stage the project is at after the call, the reason of a refusal, the findings, the next actions and
    the decision the call wrote, if any. `records` is what the write session's settles did before the call's own
    step, apart from its outcome (spec 005, FR-081). `gate_view` is the gate view of a refusal that waits on the
    user's approval: the view the user is shown, with its `listing_sha256`, or the fresh one of an
    `approval.view_stale` refusal (spec 012, FR-065, FR-073)."""

    status: EnvelopeStatus
    stage: Stage | None
    reason: str | None = None
    findings: tuple[Finding, ...] = ()
    next_actions: tuple[EnvelopeNextAction, ...] = ()
    decision_id: str | None = None
    records: tuple[Finding, ...] = ()
    gate_view: GateView | None = None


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
    to: Stage | None = None
    version: str | None = None
    request: TransitionRequest = field(default_factory=TransitionRequest)
    session: WriteSession | None = None
    record: Record | None = None
    policy: EffectivePolicy | None = None
    context: GateContext | None = None
    sealed: dict[str, SealedVersion] = field(default_factory=dict)
    # The requested version's folder, re-hashed once in `_load` for the gates, the digest and the snapshot, or why
    # its read refused; None when the request names no version.
    checked: SealedFolder | BuiltVersionError | None = None
    edge: FlowEdge | None = None
    edge_index: int = 0
    decision: Decision | None = None
    listing: Listing | None = None


# --- results ------------------------------------------------------------------------------------------------


def _stage(call: TransitionState) -> Stage | None:
    return None if call.record is None else call.record.product.flow.stage


def _failed(call: TransitionState, findings: Sequence[Finding]) -> FlowResult:
    """The call the engine can't judge or write: status `error`, with the findings."""
    return FlowResult(EnvelopeStatus.error, _stage(call), findings=tuple(findings))


def _refused(
    call: TransitionState,
    reason: str,
    next_actions: Sequence[EnvelopeNextAction],
    findings: Sequence[Finding] = (),
    gate_view: GateView | None = None,
) -> FlowResult:
    """The refusal of FR-010: the reason, at least one next action and the stage as it is. With no call to name,
    the next action is the guide."""
    actions = tuple(next_actions) or (_guide(reason),)
    return FlowResult(
        EnvelopeStatus.refused, _stage(call), reason, tuple(findings), actions, gate_view=gate_view
    )


def _guide(reason: str) -> EnvelopeNextAction:
    return EnvelopeNextAction(tool=GUIDE_TOOL, reason=reason, needs_user=False)


def _describe(edge: FlowEdge) -> str:
    through = "" if edge.gate is None else f" through gate {edge.gate}"
    return f"{edge.from_.value} to {edge.to.value}{through}"


def _asks(call: TransitionState, edge: FlowEdge) -> bool:
    """Whether the step on `edge` waits for the user: only a gate that needs an approval does."""
    return edge.gate is not None and call.policy is not None and call.policy.needs_approval(edge.gate)


def _step_call(call: TransitionState, edge: FlowEdge, why: str) -> EnvelopeNextAction:
    """The `flow.transition` call that takes the step on `edge`."""
    return EnvelopeNextAction(
        tool=TRANSITION_TOOL,
        arguments={"to": edge.to.value},
        reason=f"{why}: {_describe(edge)}.",
        needs_user=_asks(call, edge),
    )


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
    inputs = GateInputs(call.flow, read.record, loaded.policy, call.facts)
    call.policy, call.sealed = loaded.policy, sealed
    call.context = gate_context(inputs, call.cel, sealed)
    return None


def _outgoing(call: TransitionState) -> list[tuple[int, FlowEdge]]:
    stage = _stage(call)
    return [(index, edge) for index, edge in enumerate(call.flow.flow.edges) if edge.from_ == stage]


def _resolve_edge(call: TransitionState) -> FlowResult | None:
    """The one edge out of the current stage that the call takes: the one that `to` names, or the only one there is.
    A target no edge reaches, such as one past a gate, is refused, and so is a call that names none where several
    edges leave; the next actions are the steps that do leave the stage (FR-010)."""
    leaving = _outgoing(call)
    chosen = [(index, edge) for index, edge in leaving if call.request.to in (None, edge.to)]
    if len(chosen) == 1:
        call.edge_index, call.edge = chosen[0]
        # STUB(bhn-bnny): the gate decision's transition is the one edge through its gate, until spec 16's decision
        # names the transition it approves; the request carries the target, so the decision takes this edge.
        call.request = call.request.model_copy(update={"to": call.edge.to})
        return None
    actions = [_step_call(call, edge, "The next valid step") for _, edge in leaving]
    return _refused(call, _unreached(call, [edge for _, edge in leaving], bool(chosen)), actions)


def _unreached(call: TransitionState, leaving: Sequence[FlowEdge], ambiguous: bool) -> str:
    """Why no one edge out of the stage is the call's, naming each step that does leave it."""
    stage = _stage(call)
    at = stage.value if stage else "the stage"
    steps = "; ".join(_describe(edge) for edge in leaving)
    if not leaving:
        return f"no edge leaves {at}"
    if ambiguous:
        return f"more than one edge leaves {at}: {steps}; name `to`"
    target = call.request.to.value if call.request.to else "that target"
    return f"no edge leaves {at} for {target}; the next step is {steps}"


def _closed(gate: DerivedGate, edge: FlowEdge) -> bool:
    """Whether the stage may stand past `edge`: a single human gate holds a decision that approves this very edge, and a
    staged gate has begun, so it isn't open or void, on a decision that names this very edge (FR-063)."""
    named = (edge.from_.value, edge.to.value)
    if gate.kind is Kind.provisional_full_human:
        return gate.state not in ("open", "void") and gate.transition == named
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


def stage_findings(edges: Sequence[FlowEdge]) -> tuple[Finding, ...]:
    """One `flow.stage.unapproved` for the gate of each edge of `unapproved_edges`."""
    return tuple(
        error(
            STAGE_UNAPPROVED,
            PRODUCT,
            _UNAPPROVED,
            pointer=pointer("flow", "stage"),
            subject=edge.gate,
            action=_UNAPPROVED_ACTION,
        )
        for edge in edges
    )


def _traced_edges(record: Record) -> frozenset[tuple[str, str]]:
    """The (from, to) edge each migrated gate approval of `record` names in its trace, which only `record migrate`
    writes (FR-053). An approval the trace doesn't find, such as a proposed or rejected one, gives none."""
    return frozenset(
        (front.migrated_gate.from_.value, front.migrated_gate.to.value)
        for front in migrated_gate_approvals(record.decisions)
        if front.migrated_gate is not None
    )


def _check_order(call: TransitionState) -> FlowResult | None:
    """Refuse a transition from a stage that stands past an unapproved gate, reporting each such gate and naming the
    first one's step (FR-018). Nothing prevents the hand edit itself. A migrated gate approval passes the gate its
    trace names here and nowhere else: it still covers no items and stays unconfirmed (spec 012, FR-039, FR-041)."""
    assert call.context is not None and call.record is not None
    stage = _stage(call)
    traced = _traced_edges(call.record)
    behind = unapproved_edges(call.flow, call.context.gates, stage, traced) if stage else ()
    if not behind:
        return None
    first = behind[0]
    edge = f"{first.from_.value} to {first.to.value}"
    reason = f"the stage is past gate {first.gate} with no decision that approves its edge {edge}"
    return _refused(call, reason, [_step_call(call, first, "Take the missing step")], stage_findings(behind))


def _listing(call: TransitionState, scope: ItemScope, digest: str | None) -> Listing:
    """The listing a human gate shows, from the record as read under the lock and its approval `scope`."""
    assert call.record is not None
    root = root_path(call.boundary.root)
    states = item_states(call.record, scope, Selector.of(call.flow, call.cel))
    return build_listing(root, call.record, states, evidence_sha256=digest, legacy_record=call.legacy_record)


def _request_context(call: TransitionState, digest: str | None, sealed: Sealed | None) -> RequestContext:
    """What the request rules read: the record's gate decisions, the evidence digest, the approval scope, the
    items of the record as read under the lock with their model sources and cited files as they read now, and the
    listing a human gate shows, read from the same record and scope (spec 012, FR-065), and each item of the scope
    whose value the record snapshot of the request's version holds otherwise, which refuses a person's approval
    (FR-066). With no digest the rules read a placeholder, and no decision they build is written."""
    assert call.record is not None
    root = root_path(call.boundary.root)
    decisions = [d.front for d in call.record.decisions.values() if isinstance(d.front, GateDecision)]
    scope = item_scope(root, call.record)
    listing = _listing(call, scope, digest)
    stage = call.record.product.flow.stage
    return RequestContext(
        call.flow.flow,
        call.policy,
        stage,
        decisions,
        digest or _NO_DIGEST,
        call.today.isoformat(),
        scope=scope,
        listing=listing,
        unsealed=unsealed_items(sealed, call.record, scope) if sealed is not None else (),
    )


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
    found = sealed_snapshot(root, call.record, checked or version, legacy_record=call.legacy_record)
    return found if isinstance(found, Sealed) else None


def _approval_refusal(call: TransitionState, refusal: GateDecisionError) -> FlowResult:
    reason = f"gate {call.edge.gate if call.edge else ''}: {refusal.finding.message}"
    return _refused(call, reason, refusal.next_actions, refusal.findings(), refusal.gate_view)


def _decision_refusal(call: TransitionState, edge: FlowEdge) -> FlowResult:
    """A request with a `decision` (a VOID or the release step) is refused before any edge moves, a plain one too."""
    if edge.gate is None:
        reason = f"a request with a decision is not taken by this call, so the stage does not move along {_describe(edge)}"
        return _refused(call, reason, [_step_call(call, edge, "Repeat the step without a decision")])
    reason = f"a request with a decision records no approval, so gate {edge.gate} stays open"
    return _refused(call, reason, [_step_call(call, edge, "Ask the user, then repeat the step")])


def _unavailable() -> Finding:
    """The refusal of FR-068: no built version forms the evidence digest an approval records."""
    return error(
        "approval.evidence_unavailable",
        documents.DECISIONS_DIR,
        _NO_EVIDENCE,
        pointer="/version",
        action=_EVIDENCE_UNAVAILABLE_ACTION,
    )


def _no_evidence(call: TransitionState, edge: FlowEdge) -> FlowResult:
    return _refused(
        call, _NO_EVIDENCE, [_step_call(call, edge, "Name a built version in the step")], [_unavailable()]
    )


def _check_approval(call: TransitionState) -> FlowResult | None:
    """Build the gate decision the call records, or refuse it. A plain edge has none (FR-009). The decision writer's
    request rules judge the approval: a single human gate needs the user's, unless its mode is `auto` or its step is
    agent-owned, when the engine records channel `auto` (FR-011); no approval, a blank one and a declined one leave
    the gate open (FR-012)."""
    edge = call.edge
    assert edge is not None and call.context is not None
    if call.request.decision is not None:  # STUB(bhn-bq8): a VOID and the release step
        return _decision_refusal(call, edge)
    if edge.gate is None:
        return None
    gate = next(found for found in call.context.gates if found.id == edge.gate)
    if gate.kind is not Kind.single_human:  # STUB(bhn-glzn): the staged gate's provisional and full steps
        return _refused(call, f"the step of the staged gate {edge.gate} is not taken by this call", ())
    sealed = _snapshot(call)
    # An approval binds a version whose snapshot read and checked: with none, no digest stands (FR-066, FR-068).
    digest = _digest(call) if sealed is not None else None
    context = _request_context(call, digest, sealed)
    call.listing = context.listing
    try:  # without a digest the rules still judge the approval first; no decision built here is ever written
        call.decision = decision_for_request(context, call.request)
    except GateDecisionError as refusal:
        if digest is None and refusal.code == "approval.view_stale":  # no view of evidence that doesn't form
            return _no_evidence(call, edge)
        return _approval_refusal(call, refusal)
    return None if digest is not None else _no_evidence(call, edge)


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
    data = bindings(edge_activation(call.record, call.facts))
    try:
        program = call.flow.program(pointer("edges", call.edge_index, "guard"))
    except KeyError:
        return False
    return _evaluate(call, program, data).value is True


def _human_step(call: TransitionState) -> GateStepCheck:
    edge = call.edge
    assert edge is not None and call.context is not None and edge.gate is not None
    sealed = call.sealed.get(call.request.version or "")
    activation = gate_activation(
        call.context, edge.gate, sealed, call.request, (edge.from_.value, edge.to.value)
    )
    data = bindings(activation)

    def evaluate(requirement: GateRequirement) -> _Evaluated:
        return _evaluate(call, requirement.program, data)

    return check_gate_step(call.flow, edge.gate, "human", evaluate)


def _check_requirements(call: TransitionState) -> FlowResult | None:
    """The edge's guard holds, and, on a gate, so does every requirement of its human step. One that gives anything
    but true, a failed evaluation included, doesn't hold (fail closed)."""
    edge = call.edge
    assert edge is not None
    if not _guard_holds(call):
        reason = f"the guard of the edge {_describe(edge)} doesn't hold"
        return _refused(call, reason, ())
    if edge.gate is None:
        return None
    try:
        check = _human_step(call)
    except KeyError:  # a requirement with no checked program never holds (fail closed)
        return _refused(call, f"a requirement of gate {edge.gate} has no checked program", ())
    if check.held:
        return None
    where = (
        ", ".join(requirement.pointer for requirement in check.unmet)
        or "a requirement that can't be evaluated"
    )
    reason = f"the human step of gate {edge.gate} doesn't hold: {where}"
    return _refused(call, reason, (), check.unknown)


def _check_freeze(call: TransitionState) -> FlowResult | None:
    """Refuse the design freeze to release edge while an entry its step listed stays unconfirmed after the entries
    its own decision confirms (FR-061): one `approval.unconfirmed` finding names each, and nothing is written. Only
    this edge is checked; ordinary progress to the next person's gate goes on."""
    edge = call.edge
    assert edge is not None
    if (edge.from_, edge.to) != (Stage.design_freeze, Stage.release):
        return None
    remaining = check_freeze(*_freeze_entries(call))
    if not remaining:
        return None
    named = ", ".join(found.subject or "" for found in remaining)
    reason = f"approval.unconfirmed: the freeze leaves {named} unconfirmed, so the edge {_describe(edge)} is refused"
    return _refused(call, reason, [_freeze_action(call, edge)], remaining)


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


def _freeze_action(call: TransitionState, edge: FlowEdge) -> EnvelopeNextAction:
    """The next step after a refused freeze: a gated one shows the user the gate view and repeats; an ungated one has
    no step that confirms anything, so the user confirms the entries at a gate first."""
    if edge.gate is not None:
        return _step_call(call, edge, "Show the user the gate view, then repeat the step")
    reason = f"Ask the user to approve the entries the freeze names at a gate, then repeat {_describe(edge)}."
    return EnvelopeNextAction(tool=GUIDE_TOOL, reason=reason, needs_user=True)


def _moved_product(call: TransitionState) -> str:
    """The new text of product.yaml: the stage moved along the edge, every other value and its order as it was."""
    assert call.record is not None and call.edge is not None
    before = as_json(call.record.product)
    after = as_json(call.record.product)
    after["flow"]["stage"] = call.edge.to.value
    return render_yaml(ordered_like(after, before))


def _write(call: TransitionState) -> FlowResult | None:
    """Write the decision, if the step has one, and the stage in one record transaction (FR-018): the decision is
    there whenever the stage has moved. A plain edge writes the stage alone."""
    assert call.session is not None and call.edge is not None
    effects = {PRODUCT: _moved_product(call)}
    if call.decision is None:
        written = call.session.commit_effects(effects)
    else:
        written = call.session.commit(call.decision, effects)
    if written.findings:
        return _failed(call, written.findings)
    return FlowResult(EnvelopeStatus.ok, call.edge.to, decision_id=written.decision_id)


_STEPS = (
    _load,
    _merge,
    _check_order,
    _resolve_edge,
    _check_approval,
    _check_requirements,
    _check_freeze,
    _write,
)


def _run(call: TransitionState) -> FlowResult:
    for step in _STEPS:
        result = step(call)
        if result is not None:
            return result
    raise AssertionError("the last step gives the call's result")


def transition(
    state: TransitionState,
    to: Stage | None = None,
    version: str | None = None,
    request: TransitionRequest | None = None,
) -> FlowResult:
    """The one call that moves the flow (FR-008): from the project's current stage along the edge `to` names, or the
    only edge there is, with the approval `request` carries when the edge's gate needs one. The project is read and
    written under the write boundary's lock; a lock wait that runs out, or a record journal that can't settle, is the
    call's result with status `error`, before any file is read."""
    call = dataclasses.replace(
        state,
        to=to,
        version=version,
        request=request or TransitionRequest(),
        session=None,
        record=None,
        policy=None,
        context=None,
        sealed={},
        edge=None,
        edge_index=0,
        decision=None,
        listing=None,
    )
    try:
        with call.boundary.write([PRODUCT]) as session:
            call.session = session
            return dataclasses.replace(_run(call), records=session.state.records)
    except JournalRefusedError as refusal:
        return FlowResult(EnvelopeStatus.error, None, findings=tuple(refusal.findings()))
    except (FlowFileError, RecordTooLargeError) as failure:
        found = (failure.finding(),) if isinstance(failure, FlowFileError) else tuple(failure.findings())
        return FlowResult(EnvelopeStatus.error, None, findings=found)
