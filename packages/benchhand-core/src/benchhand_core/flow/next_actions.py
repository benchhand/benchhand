# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""Next actions from the gate state (spec 001, FR-038 to FR-041; research R13; US6).

`next_actions(context, version)` gives the calls that make sense next in the gate state `context` holds, most useful
first, as generated `EnvelopeNextAction` models. It reads only the derived gates, the flow, the record's stage and
the effective policy, so a transition result, a check result that changes what the gate state allows and spec
008's guide all get the same calls from one state (FR-038; 008 FR-017). Spec 008's builder puts them into the
envelope (FR-037). `version` is the version the result is on, such as the request's or the check's; a gate step
on a version names it, and a staged gate's recorded step names the version its provisional decision is on, which
the record gives.

The order:

1. while a gate reads `void`, the reopened gate's first step: the first edge through the earliest such gate, else
   the first edge out of its stage (FR-017; critique C6). A VOID is never undone on the version it voided, so that
   version isn't named again;
2. on a stage that stands past a gate no decision closes (a hand edit, FR-018), the first such gate's step, and
   nothing out of the stage, which the transition refuses until that step is taken (FR-039);
3. the human step of each staged gate whose full check passed, its `needs_user` from the policy (FR-040);
4. the full check of each staged gate that is provisional, which opens its human step (FR-015);
5. each edge out of the stage, in flow order: a plain edge names only `to`; a single human gate's step names the
   version and needs the user when its approval does (FR-039); a staged gate's provisional step names the version
   and never needs the user (FR-014, FR-040).

A step through a gate whose pending VOID the engine can't record, as the decision it withdraws holds no evidence
digest, is never named: that gate takes no step, so the call is the question for the user instead
(`held_question`). Each call is listed once.

`stage_findings` reports each gate a stage stands past, with its subject and the `path:line` of `flow.stage` in
product.yaml that spec 008's order reads (FR-041). `unapproved_edges` is the order check the transition and these
next actions share.

What this leaves to later beads, naming no call rather than a wrong one:

- STUB(bhn-9fbb): the release step has no edge and the transition doesn't take it yet, so the `release` stage
  lists nothing.
- STUB(bhn-bdbzh): the commitment states are empty, so no stale commitment's re-confirmation is listed (FR-040,
  amended).
- Finding routes and escalation (FR-040, amended; FR-070): no activity names its next call yet, and no producer
  routes a version's findings into the gate state, so neither is listed.
"""

from __future__ import annotations

from collections.abc import Collection, Sequence

from benchhand_contracts import Finding
from benchhand_contracts.models.envelope.envelope_schema import EnvelopeNextAction
from benchhand_contracts.models.flow.activation_schema import Kind
from benchhand_contracts.models.flow.flow_schema import FlowEdge
from benchhand_contracts.models.record.common_schema import Stage
from benchhand_contracts.models.record.decision_schema import GateDecision, Status

from benchhand_core.flow.activation import FULL_CHECK_BUNDLE, GateContext
from benchhand_core.flow.decision_request import CHECKS_TOOL, GUIDE_TOOL, TRANSITION_TOOL
from benchhand_core.flow.definition import LoadedFlow
from benchhand_core.flow.findings import STAGE_UNAPPROVED
from benchhand_core.flow.gates import STAGES, DerivedGate, effective_gate_decisions, judged_on
from benchhand_core.flow.locate import YamlLocator, compose
from benchhand_core.flow.migration import migrated_gate_approvals
from benchhand_core.record import documents
from benchhand_core.record.finding import error, pointer
from benchhand_core.record.formats import FormatError
from benchhand_core.record.model import Record

__all__ = [
    "describe",
    "held_question",
    "next_actions",
    "stage_findings",
    "stage_line",
    "traced_edges",
    "unapproved_edges",
    "withdrawn_decision",
]

PRODUCT = documents.PRODUCT.path
_STAGE_POINTER = pointer("flow", "stage")
_UNAPPROVED = "the stage is past a gate that no decision approves"
_UNAPPROVED_ACTION = "Take the gate's step with flow.transition; the stage stays where it is."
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


def stage_findings(edges: Sequence[FlowEdge], line: int | None = None) -> tuple[Finding, ...]:
    """One `flow.stage.unapproved` for the gate of each edge of `unapproved_edges`: its subject is the gate, and its
    location product.yaml at `flow.stage`, on `line` when it is known (`stage_line`; FR-041)."""
    return tuple(
        error(
            STAGE_UNAPPROVED,
            PRODUCT,
            _UNAPPROVED,
            pointer=_STAGE_POINTER,
            line=line,
            subject=edge.gate,
            action=_UNAPPROVED_ACTION,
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


# --- the calls ------------------------------------------------------------------------------------------------


def _gate(context: GateContext, gate_id: str | None) -> DerivedGate | None:
    return next((gate for gate in context.gates if gate.id == gate_id), None)


def _stage(context: GateContext) -> Stage:
    """The stage the project reads at: the earliest stage a pending VOID reopens when it is earlier than
    `flow.stage` (FR-017), else `flow.stage`."""
    stage = context.record.product.flow.stage
    voided = [gate.stage for gate in context.gates if gate.pending_void]
    earliest = min(voided, key=STAGES.index, default=stage)
    return earliest if STAGES.index(earliest) < STAGES.index(stage) else stage


def _asks(context: GateContext, gate: DerivedGate | None) -> bool:
    """Whether the step through `gate` waits for the user: only a gate step that needs an approval does. A plain
    edge doesn't, nor does a staged gate's provisional step, its step while it is open or void (FR-014, FR-040)."""
    if gate is None:
        return False
    if gate.kind is Kind.provisional_full_human and gate.state in _UNPASSED:
        return False
    return context.policy.needs_approval(gate.id)


def _version(gate: DerivedGate | None, version: str | None) -> str | None:
    """The version a step through `gate` names: none on a plain edge; the version a staged gate's recorded step is
    on; else `version`, but never the version a VOID voided, on which the gate never passes again."""
    if gate is None:
        return None
    if gate.kind is Kind.provisional_full_human and gate.state in _RECORDED:
        return gate.version
    if gate.state == "void" and version == gate.version:
        return None
    return version


def _step(context: GateContext, edge: FlowEdge, version: str | None, why: str) -> EnvelopeNextAction:
    """The `flow.transition` call that takes the step on `edge`; on a held gate, the question for the user."""
    gate = _gate(context, edge.gate)
    if gate is not None and _held(context, gate):
        return EnvelopeNextAction(
            tool=GUIDE_TOOL, reason=held_question(context.flow, context.record, gate), needs_user=True
        )
    arguments = {"to": edge.to.value}
    named = _version(gate, version)
    if named is not None:
        arguments["version"] = named
    return EnvelopeNextAction(
        tool=TRANSITION_TOOL,
        arguments=arguments,
        reason=f"{why}: {describe(edge)}.",
        needs_user=_asks(context, gate),
    )


def _reopened(context: GateContext, version: str | None) -> list[EnvelopeNextAction]:
    """The first step of the earliest gate that reads `void`: the first edge through it, else the first edge out
    of its stage (FR-017; critique C6)."""
    void = sorted((g for g in context.gates if g.state == "void"), key=lambda g: STAGES.index(g.stage))
    if not void:
        return []
    edges = context.flow.flow.edges
    gate = void[0]
    edge = next((e for e in edges if e.gate == gate.id), None) or next(
        (e for e in edges if e.from_ == gate.stage), None
    )
    return [] if edge is None else [_step(context, edge, version, "Take the reopened gate's first step")]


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


def _once(actions: Sequence[EnvelopeNextAction]) -> tuple[EnvelopeNextAction, ...]:
    """`actions` in order, each call (tool and arguments) once."""
    seen: set[str] = set()
    kept = []
    for action in actions:
        key = action.model_dump_json(include={"tool", "arguments"})
        if key not in seen:
            seen.add(key)
            kept.append(action)
    return tuple(kept)


def next_actions(context: GateContext, version: str | None = None) -> tuple[EnvelopeNextAction, ...]:
    """The calls that make sense next in the gate state of `context`, most useful first (FR-038 to FR-040), for a
    result on `version`. The module docstring gives the order."""
    stage = _stage(context)
    actions = _reopened(context, version)
    behind = unapproved_edges(context.flow, context.gates, stage, traced_edges(context.record))
    if behind:
        return _once([*actions, _step(context, behind[0], version, "Take the missing step")])
    recorded = _recorded(context, stage)
    actions += [
        _step(context, edge, version, "Take the human step the passing full check opened")
        for gate, edge in recorded
        if gate.state == "full_passed"
    ]
    actions += [
        _full_check(gate) for gate, _ in recorded if gate.state == "provisional" and not _held(context, gate)
    ]
    actions += [
        _step(context, edge, version, "Take the next step")
        for edge in context.flow.flow.edges
        if edge.from_ == stage
    ]
    return _once(actions)
