# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""Gate state, derived on every call and never stored (spec 001, research R10; data-model.md, "State
transitions"; SC-009).

The record's gate decisions are replayed in id order. An effective decision (FR-061) sets its gate to `approved`,
`provisional` or `void`, and a VOID on gate G then reopens, as the gates stand at that moment, every other gate in
G's stage and in each later stage for which the flow's `void_scope` holds. A superseded VOID still reopens at its
place in the replay: superseding it replaces only G's own state. A reopened gate reads `open` until a later
decision of its own: re-approving G restores no other gate. A provisional decision on a single-human gate, which has
no full step, is ignored: the gate reads what its other decisions give. A failing full check or a MAJOR light-review
finding on the version of a provisional or approved staged gate is a pending VOID, which readers see as `void` from
the moment the result exists (FR-017), and which reopens the same way. So is a check bundle of a gate's version whose
sealed content can't be confirmed (stale): a stale full check bundle for a provisional or approved staged gate, and
any stale bundle for an approved gate of any kind, so an approval never rests on evidence that can't be confirmed
(ADR-0026, amendment of 2026-12-16). `decided_gates` stops there: a provisional
gate reads `provisional` until `activation.gate_context` finds a passing full check on the same version, no stale
bundle there, and its full step holding there, and raises it to `full_passed` (FR-015). Nothing is cached: each call
reads the decision records and the results again.

A gate is approved for an edge only by a decision for that edge (spec 012, FR-017): a derived gate keeps the
transition of the decision it rests on, and reads approved only when that transition is one of the edges it is judged
on. A gate decision with no transition, the `record/decision` 2.0.0 shape, keeps its state in the gate's history and
approves no edge (FR-063). Only the release gate, on no edge at the last stage (FR-057), is approved by a decision
with no transition (FR-054); any other gate on no edge approves nothing.

The replay names no record item a gate concerns: which items those are depends on the version a recorded gate is
on, whose verified snapshot only the transition reads, so `transition.derived_gates_for` fills `items` in
(`items.Membership`; spec 008, FR-016).
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, replace
from typing import Literal

from benchhand_contracts.models.flow.activation_schema import (
    FullCheckFacts,
    GateStateFacts,
    GateStates,
    Kind,
    StagePosition,
    VoidedFacts,
    VoidScopeActivation,
    VoidScopeStage,
)
from benchhand_contracts.models.flow.flow_schema import GateTransition
from benchhand_contracts.models.flow.gate_state_schema import GateState, State
from benchhand_contracts.models.record.common_schema import Outcome, Stage
from benchhand_contracts.models.record.decision_schema import GateDecision, Status

from benchhand_core.flow.cel import FlowCel
from benchhand_core.flow.facts import FactReader
from benchhand_core.flow.interval_credit import credits_intervals
from benchhand_core.flow.items import RecordItem
from benchhand_core.gateflow.definition import LoadedFlow
from benchhand_core.record.evidence.built import BundleKind
from benchhand_core.record.model import Record

__all__ = [
    "STAGES",
    "DerivedGate",
    "Edge",
    "VersionChecks",
    "decided_gates",
    "effective_gate_decisions",
    "gate_states",
    "judged_on",
    "previous_human_gate",
    "reopened_stages",
]

# The record's stage enum, in order: a stage's index is its position here (data-model.md, VoidScopeActivation).
STAGES: tuple[Stage, ...] = tuple(Stage)
VOID_SCOPE = "/void_scope"
_MAJOR = "major"

GateStateName = Literal["open", "provisional", "full_passed", "approved", "void"]

# A flow edge through a gate, as the stage values it moves from and to.
Edge = tuple[str, str]


@dataclass(frozen=True)
class VersionChecks:
    """What the replay reads of one sealed version's check bundles: its full check when one counts, and the kinds of
    its bundles whose sealed content can't be confirmed. A stale bundle never reads as absent: it forms or keeps a
    pending VOID (ADR-0026, amendment of 2026-12-16)."""

    full_check: FullCheckFacts | None = None
    stale: frozenset[BundleKind] = frozenset()


_NO_CHECKS = VersionChecks()


@dataclass(frozen=True)
class DerivedGate:
    """One gate's derived state, and the decision it rests on: None for an open gate and for a pending VOID.
    `transition` is that decision's edge, None when it names none. `edges` are the transitions that approve the
    gate: its declared edges, `{None}` for the release gate on no edge, the empty set for any other gate on no edge,
    and only the judged edge in a gate activation (`judged_on`). `items` are the record items the gate concerns, as
    `transition.derived_gates_for` reads them (`items.Membership`), and none when it concerns the project as a
    whole; the replay leaves them empty."""

    id: str
    kind: Kind
    stage: Stage
    state: GateStateName
    version: str | None = None
    decision: str | None = None
    transition: Edge | None = None
    edges: frozenset[Edge | None] = frozenset()
    items: tuple[RecordItem, ...] = ()

    @property
    def approved(self) -> bool:
        """Whether the gate is approved by a decision for one of `edges` (FR-017, FR-063)."""
        return self.state == "approved" and self.transition in self.edges

    @property
    def pending_void(self) -> bool:
        """Whether the gate reads `void` on a VOID no decision records yet (FR-017): a pending VOID keeps the
        version it voids and rests on no decision."""
        return self.state == "void" and self.decision is None and self.version is not None

    def contract(self) -> GateState:
        """The flow/gate-state record of this gate."""
        return GateState(gate=self.id, state=State(self.state), version=self.version)

    def facts(self) -> GateStateFacts:
        return GateStateFacts(id=self.id, kind=self.kind, approved=self.approved)


def _number(decision_id: str) -> int:
    return int(decision_id.removeprefix("DR-"))


def counted_gate_decisions(flow: LoadedFlow, record: Record) -> list[tuple[GateDecision, bool]]:
    """The record's gate decisions on a gate of `flow` that count, in id order, each with whether a counted decision
    supersedes it. A provisional decision on a single-human gate, which has no full step to promote it, doesn't
    count, so it supersedes nothing. Nor does one whose `accepts_intervals` citation no longer resolves on its own
    version (`credits_intervals`, FR-011): an acceptance rejected or superseded since takes the credit it gave."""
    kinds = {gate.id: Kind(gate.kind) for gate in flow.flow.gates}
    counted = sorted(
        (
            decision.front
            for decision in record.decisions.values()
            if isinstance(decision.front, GateDecision)
            and decision.front.gate in kinds
            and not _no_full_step(kinds[decision.front.gate], decision.front)
            and credits_intervals(record, decision.front)
        ),
        key=lambda front: _number(front.id),
    )
    superseded = {old for front in counted for old in front.supersedes or ()}
    return [(front, front.id in superseded) for front in counted]


def effective_gate_decisions(flow: LoadedFlow, record: Record) -> list[GateDecision]:
    """The counted gate decisions in id order, without those a counted decision supersedes: what the replay and
    the activations read alike."""
    return [front for front, superseded in counted_gate_decisions(flow, record) if not superseded]


def _staged_void(version: str, checks: VersionChecks, facts: FactReader) -> bool:
    """Whether a provisional or approved staged gate on `version` has a pending VOID: its full check bundle is
    stale, its full check failed there, or a light review of it has a MAJOR finding."""
    if BundleKind.full in checks.stale:
        return True
    full = checks.full_check
    if full is not None and full.version == version and full.status is Outcome.fail:
        return True
    review = facts.light_reviews(version)
    findings = review.findings.items if review is not None and review.findings is not None else []
    return any((finding.severity or "").lower() == _MAJOR for finding in findings)


def _pending_void(gate: DerivedGate, checks: Mapping[str, VersionChecks], facts: FactReader) -> bool:
    """Whether `gate`, as the replay leaves it, has a pending VOID: an approved gate of any kind on a version with
    a stale bundle, or a provisional or approved staged gate with `_staged_void`."""
    if gate.version is None or gate.state not in ("provisional", "approved"):
        return False
    read = checks.get(gate.version, _NO_CHECKS)
    if gate.state == "approved" and read.stale:
        return True
    return gate.kind is Kind.provisional_full_human and _staged_void(gate.version, read, facts)


def _from_decision(gate: DerivedGate, decision: GateDecision) -> DerivedGate:
    state: GateStateName = (
        "approved"
        if decision.status is Status.approved
        else "void"
        if decision.status is Status.void
        else "provisional"
    )
    transition = decision.transition
    edge = (transition.from_.value, transition.to.value) if isinstance(transition, GateTransition) else None
    return replace(gate, state=state, version=decision.version, decision=decision.id, transition=edge)


def _built_on(gates: Iterable[DerivedGate]) -> dict[Stage, str]:
    """The version each stage's approval is on: the latest approved gate decision of the stage with a version."""
    approved = sorted(
        (g for g in gates if g.state == "approved" and g.version and g.decision),
        key=lambda g: _number(g.decision or ""),
    )
    return {gate.stage: gate.version for gate in approved if gate.version is not None}


def reopened_stages(
    flow: LoadedFlow, cel: FlowCel, voided: Stage, version: str, built_on: Mapping[Stage, str]
) -> frozenset[Stage]:
    """The stages a VOID on `voided` at `version` reopens: `voided`, and each later stage for which the flow's
    `void_scope` holds."""
    program = flow.program(VOID_SCOPE)
    index = STAGES.index(voided)
    voided_facts = VoidedFacts(stage=StagePosition(id=voided, index=index), version=version)
    reopened = {voided}
    for later, stage in enumerate(STAGES[index + 1 :], start=index + 1):
        activation = VoidScopeActivation(
            stage=VoidScopeStage(id=stage, index=later, built_on=built_on.get(stage)), voided=voided_facts
        )
        if cel.eval(program, activation.model_dump(mode="json", by_alias=True, exclude_none=True)) is True:
            reopened.add(stage)
    return frozenset(reopened)


def _reopen(
    flow: LoadedFlow, cel: FlowCel, gates: dict[str, DerivedGate], void: DerivedGate
) -> dict[str, DerivedGate]:
    """`gates` after the VOID `void`: every other gate of a stage it reopens, as `gates` stand now, reads `open`."""
    stages = reopened_stages(flow, cel, void.stage, void.version or "", _built_on(gates.values()))
    return {
        gate_id: replace(gate, state="open", version=None, decision=None, transition=None)
        if gate_id != void.id and gate.stage in stages and gate.state != "open"
        else gate
        for gate_id, gate in gates.items()
    }


def _no_full_step(kind: Kind, decision: GateDecision) -> bool:
    """Whether `decision` is a provisional decision on a single-human gate, which has no full step to promote it."""
    return decision.status is Status.provisional and kind is not Kind.provisional_full_human


_NO_EDGE: frozenset[Edge | None] = frozenset({None})
_RELEASE_STAGE = STAGES[-1]


def _declared_edges(flow: LoadedFlow) -> dict[str, frozenset[Edge | None]]:
    """Each gate's declared edges, by gate id. Only the release gate, on no edge at the last stage (FR-057), takes
    `{None}`; any other gate on no edge takes the empty set and approves nothing (FR-017)."""
    edges: dict[str, set[Edge | None]] = {}
    for edge in flow.flow.edges:
        if edge.gate is not None:
            edges.setdefault(edge.gate, set()).add((edge.from_.value, edge.to.value))
    return {
        gate.id: frozenset(edges[gate.id])
        if gate.id in edges
        else _NO_EDGE
        if gate.stage is _RELEASE_STAGE
        else frozenset()
        for gate in flow.flow.gates
    }


def _replay(flow: LoadedFlow, record: Record, cel: FlowCel) -> dict[str, DerivedGate]:
    """Every gate of `flow`, by id in flow order, after replaying `record`'s gate decisions in id order. A decision
    the replay ignores (a provisional one on a single-human gate) supersedes nothing. Each other decision sets its
    gate's state unless a counted decision supersedes it; a VOID always does, and reopens at its place, so only a
    later decision on its own gate, or on a gate it reopened, replaces what it did."""
    edges = _declared_edges(flow)
    gates = {
        gate.id: DerivedGate(
            id=gate.id,
            kind=Kind(gate.kind),
            stage=gate.stage,
            state="open",
            edges=edges[gate.id],
        )
        for gate in flow.flow.gates
    }
    for decision, superseded in counted_gate_decisions(flow, record):
        decided = _from_decision(gates[decision.gate], decision)
        void = decided.state == "void" and decided.version is not None
        if void or not superseded:
            gates[decision.gate] = decided
        if void:
            gates = _reopen(flow, cel, gates, decided)
    return gates


def decided_gates(
    flow: LoadedFlow,
    record: Record,
    cel: FlowCel,
    checks: Mapping[str, VersionChecks],
    facts: FactReader,
) -> tuple[DerivedGate, ...]:
    """Every gate of `flow`, in flow order, with the state `record`'s gate decisions and the pending VOIDs give
    (`_pending_void`): a stale bundle of a version (`checks`, by version), which never reads as absent, a failing
    full check there, or a MAJOR finding of its light reviews (`facts`).
    A provisional gate reads `provisional` here; `activation.gate_context` gives `full_passed`."""
    gates = _replay(flow, record, cel)
    for gate_id in list(gates):
        gate = gates[gate_id]
        if _pending_void(gate, checks, facts):
            gates[gate_id] = pending = replace(gate, state="void", decision=None)
            gates = _reopen(flow, cel, gates, pending)
    return tuple(gates.values())


def judged_on(gate: DerivedGate, edge: Edge | None) -> DerivedGate:
    """`gate` as the activation judging `edge` through it reads it: approved only by a decision for `edge` itself,
    and by none when `edge` is None for a gate on an edge (FR-017)."""
    return replace(gate, edges=gate.edges & {edge})


def gate_states(gates: Sequence[DerivedGate]) -> GateStates:
    return GateStates(items=[gate.facts() for gate in gates])


def previous_human_gate(gates: Sequence[DerivedGate], gate_id: str) -> GateStateFacts | None:
    """The gate state of the human gate before `gate_id`, by stage and then flow order; None for the first.
    Every gate kind ends in a human step."""
    ordered = sorted(enumerate(gates), key=lambda item: (STAGES.index(item[1].stage), item[0]))
    ids = [gate.id for _, gate in ordered]
    position = ids.index(gate_id)
    return ordered[position - 1][1].facts() if position > 0 else None
