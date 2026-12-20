# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The unconfirmed items of a record, one derived list (spec 012, B8; FR-037, FR-042, FR-046, FR-049, FR-055,
FR-057, FR-060, FR-066, FR-068, FR-069).

Nothing is stored: `unconfirmed_items` reads the item states (`item_states`), the evidence binding
(`evidence_binding`) and the decisions of the record, and lists what no decision has confirmed yet:

- every approved item that is `changed_since_approval` or `unreadable`: a person's approval of the next gate
  re-approves it, which moves its baseline, so the list holds nothing of it after;
- every `removed` item whose removal no effective decision confirms: a person's approved gate decision that lists
  it in `removes` and is later than the item's baseline (FR-066). An item that came back and was re-approved has a
  newer baseline, so its next removal needs confirming again;
- every migrated gate approval, an accepted design decision with record migrate's `migrated_gate` trace
  (`flow.migration.migrated_gate_approvals`), that no effective decision lists in `confirms`;
- the evidence blocker, when the latest person's approval's evidence digest no longer matches (FR-068).

An effective decision is a gate decision with status `approved` that no `void` withdraws and that carries a person's
approval (channel `app` or `chat`), or a design decision with status `accepted`. A provisional, void, `auto`,
rejected or superseded decision confirms nothing (FR-066).

A decision with an empty scope covers no items and adds nothing here. A gate decision with no `scope` key is
unscoped (FR-057): it covers no items either, and `unscoped` names each, apart from the empty ones. It is
information, not an entry: only the migrated gate approvals of a record need a decision to confirm them.

A commitment's basis is the named subset of its gate decision's scope (`flow.basis.basis_from_scope`, FR-060), and
spec 001's sticky invalidation stays its own (FR-055): this module changes neither, and an item outside a
commitment's subset, such as an interface for a brief, is listed here while the commitment stays as it is.
"""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass
from pathlib import Path

from benchhand_contracts import Finding
from benchhand_contracts.models.flow.flow_schema import (
    ApprovedItemKind,
    ApprovedItemState,
    ApprovedItemStatus,
    GateTransition,
    GateViewEvidenceBlocker,
    GateViewMigratedDecision,
)
from benchhand_contracts.models.record.decision_schema import DesignDecision, GateDecision, Status1

from benchhand_core.flow.evidence_binding import EvidenceBinding, current_evidence_binding
from benchhand_core.flow.item_states import ItemStates, Selector, current_item_states, human_approvals
from benchhand_core.flow.migration import migrated_gate_approvals, owner_confirms, unscoped_acceptances
from benchhand_core.record.model import Record, cites_approval, is_recheck_record

__all__ = ["UnconfirmedItems", "current_unconfirmed_items", "unconfirmed_decision_ids", "unconfirmed_items"]

Key = tuple[ApprovedItemKind, str]

_LISTED = frozenset({ApprovedItemStatus.changed_since_approval, ApprovedItemStatus.unreadable})


@dataclass(frozen=True)
class UnconfirmedItems:
    """The unconfirmed list. `items` holds each changed, unreadable and unconfirmed removed item with its state, in
    kind order and then by id; `migrated_decisions` each unconfirmed migrated gate approval by id with its trace;
    `evidence_blockers` the evidence blocker, if any. `unscoped` names each effective person-approved gate decision
    with no `scope` key, which is no entry. `findings` say why an item is unreadable or its selector failed, and
    why the evidence changed."""

    items: tuple[ApprovedItemState, ...]
    migrated_decisions: tuple[GateViewMigratedDecision, ...]
    evidence_blockers: tuple[GateViewEvidenceBlocker, ...]
    unscoped: tuple[str, ...]
    findings: tuple[Finding, ...]

    @property
    def empty(self) -> bool:
        """Whether nothing is unconfirmed: no item, migrated decision or evidence blocker."""
        return not (self.items or self.migrated_decisions or self.evidence_blockers)


def _number(decision: str) -> int:
    return int(decision.removeprefix("DR-"))


def _removals(approvals: Iterable[GateDecision]) -> dict[Key, int]:
    """The number of the latest effective decision that lists each removed item in `removes`."""
    found: dict[Key, int] = {}
    for front in approvals:
        for removed in front.removes or ():
            key = (removed.kind, removed.id)
            found[key] = max(found.get(key, 0), _number(front.id))
    return found


def _listed_items(states: ItemStates, approvals: list[GateDecision]) -> tuple[ApprovedItemState, ...]:
    confirmed = _removals(approvals)
    return tuple(
        state
        for state in states.states
        if state.status in _LISTED
        or (
            state.status is ApprovedItemStatus.removed
            and confirmed.get((state.kind, state.id), 0) <= _number(state.decision)
        )
    )


def _confirmed_decisions(record: Record, approvals: list[GateDecision]) -> set[str]:
    """What the effective decisions list in `confirms`: a person's approved gate decisions and accepted design
    decisions. A recheck decision is audit only and confirms nothing."""
    designs = [
        decision.front
        for decision in record.decisions.values()
        if isinstance(decision.front, DesignDecision)
        and decision.front.status is Status1.accepted
        and not is_recheck_record(decision)
    ]
    return {ident for front in (*approvals, *designs) for ident in front.confirms or ()}


def _migrated(record: Record, approvals: list[GateDecision]) -> tuple[GateViewMigratedDecision, ...]:
    confirmed = _confirmed_decisions(record, approvals)
    return tuple(
        GateViewMigratedDecision(
            id=front.id,
            migrated_gate=GateTransition(from_=front.migrated_gate.from_, to=front.migrated_gate.to),
        )
        for front in migrated_gate_approvals(record.decisions)
        if front.migrated_gate is not None and front.id not in confirmed
    )


def _owner_confirmations(
    record: Record, approvals: list[GateDecision]
) -> list[GateDecision | DesignDecision]:
    """The effective decisions that are the project owner's confirmations: a person's approved gate decision whose
    approval the owner gave, and an accepted design decision whose decision makers name the owner. A record that
    names no owner has none. Each one approves (`cites_approval`), so a recheck record clears no unconfirmed
    decision, whoever it names (spec 013, FR-043)."""
    owner = record.product.owner
    if not owner:
        return []
    gates = [front for front in approvals if front.approval is not None and front.approval.by == owner]
    designs = [
        decision.front
        for decision in record.decisions.values()
        if isinstance(decision.front, DesignDecision) and owner_confirms(decision.front, owner)
    ]
    return [front for front in (*gates, *designs) if cites_approval(front.id, record.decisions)]


def unconfirmed_decision_ids(record: Record) -> tuple[str, ...]:
    """The decisions of `record` that the owner hasn't confirmed, in id order, once each: the migrated gate
    approvals and the accepted design decisions with no `accepts` scope (FR-069, FR-071), which block freeze and issue
    (the activation's `unconfirmed_decisions`). Only an effective owner confirmation clears one: a decision that
    lists it in `confirms` and that someone else made, or made in a record that names no owner, leaves it listed. An
    owner confirmation that confirms others accepts no result, so it is never listed as an acceptance itself; a
    confirmation that isn't the owner's is an acceptance like any other."""
    confirmations = _owner_confirmations(record, human_approvals(record))
    confirmed = {ident for front in confirmations for ident in front.confirms or ()}
    confirming = {front.id for front in confirmations if front.confirms}
    unscoped = set(unscoped_acceptances(record.decisions, record.product.owner)) - confirmed - confirming
    migrated = {front.id for front in migrated_gate_approvals(record.decisions) if front.id not in confirmed}
    return tuple(sorted(migrated | unscoped, key=_number))


def unconfirmed_items(record: Record, states: ItemStates, binding: EvidenceBinding) -> UnconfirmedItems:
    """The unconfirmed list of `record`, given its item states and the binding of its latest person's approval."""
    approvals = human_approvals(record)
    return UnconfirmedItems(
        items=_listed_items(states, approvals),
        migrated_decisions=_migrated(record, approvals),
        evidence_blockers=(binding.blocker,) if binding.blocker is not None else (),
        unscoped=tuple(front.id for front in approvals if front.scope is None),
        findings=(*states.findings, *binding.findings),
    )


def current_unconfirmed_items(
    root: Path, record: Record, selector: Selector | None = None, *, legacy_record: bool = False
) -> UnconfirmedItems:
    """The unconfirmed list of `record`, the current record of the project at `root`, with its items and its
    evidence digest formed from the files as they read now."""
    return unconfirmed_items(
        record,
        current_item_states(root, record, selector),
        current_evidence_binding(root, record, legacy_record=legacy_record),
    )
