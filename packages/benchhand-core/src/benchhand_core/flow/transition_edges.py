# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The transition's edge: which edge a call takes, from the recorded steps or its target, and the order it may take it in.

Split out of `benchhand_core.flow.transition`, which re-exports every name here that its callers use."""

from __future__ import annotations

from collections.abc import Sequence

from benchhand_contracts.models.envelope.envelope_schema import EnvelopeNextAction
from benchhand_contracts.models.flow.activation_schema import Kind
from benchhand_contracts.models.flow.flow_schema import FlowEdge

from benchhand_core.flow.decision_request import TRANSITION_TOOL
from benchhand_core.flow.files import root_path
from benchhand_core.flow.findings import TRANSITION_TARGET_AMBIGUOUS
from benchhand_core.flow.gates import STAGES, DerivedGate
from benchhand_core.flow.next_actions import (
    GateAction,
    stage_findings,
    stage_line,
    stage_question,
    traced_edges,
    unapproved_edges,
)
from benchhand_core.flow.transition_load import _outgoing
from benchhand_core.flow.transition_state import (
    _RECORDED_STATES,
    _SETTLED_STATES,
    PRODUCT,
    FlowResult,
    TransitionState,
    _asks,
    _describe,
    _gate,
    _held,
    _hold,
    _refused,
    _stage,
    _step_call,
)
from benchhand_core.record import documents
from benchhand_core.record.errors import RecordError
from benchhand_core.record.finding import error
from benchhand_core.record.store import read_text

_TARGET_AMBIGUOUS = "more than one step could take this call, one of them a recorded step, so it needs `to`"
_TARGET_AMBIGUOUS_ACTION = "Repeat the call with `to` naming the stage of one of the candidate edges."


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
