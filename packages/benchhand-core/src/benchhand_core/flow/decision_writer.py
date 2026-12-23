# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The flow engine's decision writer (spec 012, AP-1; bead `bhn-pu2`).

`FlowDecisionWriter` implements spec 001's `DecisionWriter` seam. It renders the version 3 decision file that
the write boundary (`flow.boundary`) puts into its record transaction, through the record store's one renderer
(`render_new_decision`), which checks the file name, the front matter and that the id matches. It reads no file,
never calls `save_decision` and takes no lock (FR-005): the boundary holds the project lock, gives the decision
its number (`next_decision_id`: one past the highest number any decision file name carries, starting at DR-001,
and refused past DR-999, FR-006), writes the file and regenerates `design/decisions/index.md` in the same
transaction (FR-008). A refusal happens before the transaction writes, so `design/decisions/` stays as it was
(FR-007).

A new gate decision is complete when it carries:

- `evidence_sha256`, the evidence assessment's digest at the decision, on every gate decision (FR-032);
- `transition`, the edge it approves, on every gate decision but the release decision, which sits on no edge and
  carries none (FR-015, FR-054). The release decision is the one whose gate and stage are both `release`: a
  `release` gate at another stage sits on an edge and needs a transition, and the release decision with a
  transition is refused, since it sits on none.

The engine fills both from the request and the record; the writer refuses a gate decision that lacks one, or
that names a transition where there is no edge, with a finding that carries a stable code, the decision file's
path, the field's JSON pointer and the action that fixes it (FR-044).

A new design decision that records a lowered recheck threshold (`recheck`, spec 013 FR-043) must lower it: its
`to` must be earlier than its `from`, which the schema doesn't check. The writer refuses another pair with
`decision.recheck_not_lower` (lead ruling 12-18).

The writer also refuses a gate decision whose gate and transition the loaded flow doesn't declare as an edge, naming
both, with `decision.transition_undeclared` (FR-016). It takes the flow's edges (`declared_edges`) when it is built.
A writer built without them knows no edge, so it refuses every gate decision that names a transition. A decision for
one edge through a gate never stands for another edge through it (FR-017): the gate and both stages must match one
declared edge.

An update of a decision that exists (`render_update`) applies none of these rules, so a gate decision written in
the 2.0.0 shape, which has neither field, still takes a retitle or a status change (FR-054, FR-013). The write
boundary judges what an update may change (`check_update`): never the decision's kind, never a field the
decision has, and a field it lacks only while its gate, stage and version stay as they are.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass

from benchhand_contracts import Finding
from benchhand_contracts.models.envelope.envelope_schema import EnvelopeNextAction
from benchhand_contracts.models.flow.flow_schema import GateView
from benchhand_contracts.models.record.common_schema import Stage
from benchhand_contracts.models.record.decision_schema import DesignDecision, GateDecision

from benchhand_core.flow.findings import KIND_CHANGED
from benchhand_core.gateflow.definition import Flow
from benchhand_core.record.errors import RecordError
from benchhand_core.record.finding import error, pointer
from benchhand_core.record.model import Decision
from benchhand_core.record.store import render_new_decision

RELEASE = "release"
"""The gate and the stage of the release decision, the one gate decision that sits on no edge (spec 001, FR-057):
it carries no transition."""

_TRANSITION_MISSING = "the gate decision names no transition, and only the release decision sits on no edge"
_TRANSITION_ACTION = "Set transition to the declared edge the gate decision approves."
_TRANSITION_UNDECLARED = "the release decision names a transition, and it sits on no edge"
_TRANSITION_UNDECLARED_ACTION = "Remove transition from the release decision."
_EDGE_UNDECLARED_ACTION = (
    "Set transition to an edge the loaded flow declares through the gate, or record the gate on one."
)
_EVIDENCE_DIGEST_MISSING = "the gate decision carries no evidence_sha256"
_EVIDENCE_DIGEST_ACTION = "Set evidence_sha256 to the evidence assessment's digest at the decision."
_KIND_CHANGED = "an update keeps the decision's kind, and this one turns a decision into the other kind"
_KIND_CHANGED_ACTION = (
    "Keep the decision's kind; record a new decision for the other kind. Nothing was written."
)
_UPDATE_ACTION = "Keep the field the decision file has, or set it; nothing was written."
_RECHECK_ACTION = "Record a recheck decision only for a threshold it lowers; nothing was written."
# The stages in flow order, as the record's Common.stage lists them.
_STAGES: tuple[Stage, ...] = tuple(Stage)


class GateDecisionError(RecordError):
    """A decision the writer refuses, with its one finding: a code, the decision file's path, the field's JSON
    pointer and the action that fixes it. A refusal of a request (`decision_request`) also carries the calls that
    fix it, `next_actions`, each one a call of `flow.transition`, and `related`, a finding on each record item the
    refusal names, such as each item an approval scope can't fingerprint. `gate_view` is the gate view a refusal
    that asks for the user's approval carries: the fresh one when the request's view was stale (FR-073)."""

    def __init__(
        self,
        finding: Finding,
        next_actions: Sequence[EnvelopeNextAction] = (),
        related: Sequence[Finding] = (),
        gate_view: GateView | None = None,
    ) -> None:
        super().__init__(finding.path or "", finding.message, code=finding.code)
        self.finding = finding
        self.next_actions = tuple(next_actions)
        self.related = tuple(related)
        self.gate_view = gate_view

    def findings(self) -> list[Finding]:
        return [self.finding, *self.related]


def _refusal(path: str, code: str, field: str, message: str, action: str) -> GateDecisionError:
    return GateDecisionError(error(code, path, message, pointer=pointer(field), action=action))


DeclaredEdges = frozenset[tuple[str, str, str]]
"""Each edge of a flow that passes through a gate, as (gate, from stage, to stage)."""


def declared_edges(flow: Flow) -> DeclaredEdges:
    """The edges `flow` declares through a gate. An edge that passes through no gate has no decision."""
    return frozenset(
        (edge.gate, edge.from_.value, edge.to.value) for edge in flow.edges if edge.gate is not None
    )


def edge_of(front: GateDecision) -> tuple[str, str, str]:
    """The (gate, from, to) of a gate decision with a transition; raises `AttributeError` for a transition built
    around the schema that is not one."""
    transition = front.transition
    return front.gate, transition.from_.value, transition.to.value  # type: ignore[union-attr]


def on_no_edge(front: GateDecision) -> bool:
    """The release decision: the gate and the stage are both `release`."""
    return front.gate == RELEASE and front.stage == RELEASE


def _digest_missing(path: str, action: str) -> GateDecisionError:
    return _refusal(
        path, "decision.evidence_digest_missing", "evidence_sha256", _EVIDENCE_DIGEST_MISSING, action
    )


def _transition_missing(path: str, action: str) -> GateDecisionError:
    return _refusal(path, "decision.transition_missing", "transition", _TRANSITION_MISSING, action)


def _edge_undeclared(path: str, front: GateDecision) -> GateDecisionError:
    gate, start, end = edge_of(front)
    message = f"the loaded flow declares no edge from {start} to {end} through gate {gate}"
    return _refusal(path, "decision.transition_undeclared", "transition", message, _EDGE_UNDECLARED_ACTION)


def _check_gate_fields(decision: Decision, path: str, edges: DeclaredEdges) -> None:
    front = decision.front
    if not isinstance(front, GateDecision):
        return
    if front.evidence_sha256 is None:
        raise _digest_missing(path, _EVIDENCE_DIGEST_ACTION)
    if front.transition is None and not on_no_edge(front):
        raise _transition_missing(path, _TRANSITION_ACTION)
    if front.transition is not None and on_no_edge(front):
        raise _refusal(
            path,
            "decision.transition_undeclared",
            "transition",
            _TRANSITION_UNDECLARED,
            _TRANSITION_UNDECLARED_ACTION,
        )
    if front.transition is not None and edge_of(front) not in edges:
        raise _edge_undeclared(path, front)


def _check_recheck(decision: Decision, path: str) -> None:
    """Refuse a design decision whose `recheck` doesn't lower the threshold: its `to` must be earlier than its
    `from` (lead ruling 12-18)."""
    front = decision.front
    if not isinstance(front, DesignDecision) or front.recheck is None:
        return
    scope = front.recheck
    if _STAGES.index(scope.to) < _STAGES.index(scope.from_):
        return
    message = (
        f"the recheck decision moves recheck_from from {scope.from_.value} to {scope.to.value}, "
        "and a recheck decision records only a lower threshold"
    )
    raise _refusal(path, "decision.recheck_not_lower", "recheck", message, _RECHECK_ACTION)


def check_update(old: Decision, new: Decision, path: str) -> None:
    """Refuse an update of the decision file at `path`, `old` as it reads, to `new` that a new write would refuse
    for a field the update takes away or never had: it raises `GateDecisionError` for a change of kind, for a
    gate decision that drops an `evidence_sha256` or a `transition` that `old` has, and for one that lacks a field
    `old` lacks too (a decision of the 2.0.0 shape) while its gate, stage or version differs from `old`'s. A
    legacy gate decision keeps its omissions through a retitle or a status change only."""
    if isinstance(old.front, GateDecision) != isinstance(new.front, GateDecision):
        raise _refusal(path, KIND_CHANGED, "kind", _KIND_CHANGED, _KIND_CHANGED_ACTION)
    before, after = old.front, new.front
    if not isinstance(before, GateDecision) or not isinstance(after, GateDecision):
        return
    carried = (before.gate, before.stage, before.version) == (after.gate, after.stage, after.version)
    if after.evidence_sha256 is None and (before.evidence_sha256 is not None or not carried):
        raise _digest_missing(path, _UPDATE_ACTION)
    if after.transition is None and not on_no_edge(after) and (before.transition is not None or not carried):
        raise _transition_missing(path, _UPDATE_ACTION)


@dataclass(frozen=True)
class FlowDecisionWriter:
    """The decision writer of the flow engine: the record store's rendering of a new decision file, and, for a
    new gate decision, the transition and the evidence digest the contract leaves optional for a record written
    before them. `edges` are the edges of the loaded flow (`declared_edges`); a transition outside them is refused."""

    edges: DeclaredEdges = frozenset()

    def render(self, decision: Decision) -> tuple[str, str]:
        path, text = render_new_decision(decision)
        _check_gate_fields(decision, path, self.edges)
        _check_recheck(decision, path)
        return path, text

    def render_update(self, decision: Decision) -> tuple[str, str]:
        return render_new_decision(decision)


__all__ = [
    "RELEASE",
    "DeclaredEdges",
    "FlowDecisionWriter",
    "GateDecisionError",
    "check_update",
    "declared_edges",
    "edge_of",
    "on_no_edge",
]
