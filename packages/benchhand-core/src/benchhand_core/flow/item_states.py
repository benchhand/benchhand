# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""What changed since an approval, item by item (spec 012, AP-6, plan B7; FR-028 to FR-031, FR-066, FR-067, FR-069).

`item_states` compares the items the record holds now (`approval_scope.ItemScope`, read from disk) with each item's
baseline and gives its `ApprovedItemState`. Nothing is stored: the states are derived on every read, so a
restored fingerprint is `approved` again (FR-028), and a change moves neither the stage nor `flow.stage` and
leaves every other item and its evidence alone (FR-029): this module reads the record and writes nothing.

An item's baseline is the highest-numbered effective decision whose scope lists it (FR-066): a gate decision with
status `approved` that no `void` withdraws and that carries a person's approval (channel `app` or `chat`). A
provisional, void or `auto` decision, and one with no `scope`, is no baseline. A re-approval lists the item again
with its new fingerprint, so a second change compares with the re-approval.

The state of an item with a baseline:

- held now with the baseline's fingerprint: `approved`; with another: `changed_since_approval`;
- not held, and not an item that can't be fingerprinted: `removed`, with no fingerprint. Whether a later decision's
  `removes` confirms it is the unconfirmed-items service's;
- an item a file it relies on doesn't read: `unreadable`, with no fingerprint and the finding
  `approval.item_unreadable` (FR-069). It is `approved` or changed again once the file reads.

The flow's `reapproval_scope` only adds (FR-067). It runs once for every item held with a baseline, also when no
item changed: `item` is the approved item `{kind, id, fingerprint}` with its baseline fingerprint, and
`change.items` holds the `{kind, id}` of each item whose fingerprint differs from its baseline. An item whose own
fingerprint differs is `changed_since_approval` whatever the selector gives, and an item that matches is
`changed_since_approval` while the selector gives true for it. Once the selector gives false again, and the
fingerprint matches, it is `approved`. A selector that fails on an item, or gives no true or false, marks that
item `changed_since_approval` with the finding `approval.selector_failed`.

An item the record holds that no effective scope lists is an addition (FR-031), of any of the nine kinds. It is no
change to an approval, and it goes through the current stage's checks. Before the first effective scoped approval
every item the record holds is an addition: the first approval's scope records each of them, so its gate view lists
and hashes each one (FR-034, FR-065), and an edit after the view changes the view's digest. An item that was never
approved and can't be fingerprinted is in `incomplete_scope`, never an `ApprovedItemState` (FR-069).
"""

from __future__ import annotations

from collections.abc import Collection, Iterable, Mapping
from dataclasses import dataclass
from pathlib import Path

from benchhand_contracts.models.flow.activation_schema import (
    ReapprovalChange,
    ReapprovalChangedItem,
    ReapprovalItem,
    ReapprovalScopeActivation,
)
from benchhand_contracts.models.flow.flow_schema import (
    ApprovedItem,
    ApprovedItemKind,
    ApprovedItemState,
    ApprovedItemStatus,
    GateViewIncompleteItem,
)
from benchhand_contracts.models.record.decision_schema import Channel, GateDecision, Status

from benchhand_core.flow.approval_scope import ItemScope, item_scope, unreadable_finding
from benchhand_core.flow.cel import FlowCel
from benchhand_core.gateflow.definition import LoadedFlow
from benchhand_core.record.finding import Finding, error
from benchhand_core.record.model import Record

__all__ = [
    "Baseline",
    "ItemStates",
    "Selector",
    "baselines",
    "current_item_states",
    "human_approvals",
    "item_states",
]

SELECTOR_POINTER = "/reapproval_scope"
_SELECTOR_FAILED = "the reapproval_scope expression failed for the item, or gave neither true nor false"
_SELECTOR_ACTION = (
    "Fix the reapproval_scope expression in flow.yaml; the item stays changed until it gives true or false."
)
_HUMAN = frozenset({Channel.app, Channel.chat})
_ORDER = {kind: index for index, kind in enumerate(ApprovedItemKind)}

Key = tuple[ApprovedItemKind, str]


@dataclass(frozen=True)
class Baseline:
    """What an item was last approved as: the decision and the fingerprint its scope records."""

    decision: str
    fingerprint: str


@dataclass(frozen=True)
class Selector:
    """The flow's `reapproval_scope`: its checked program, run through the engine's CEL seam."""

    cel: FlowCel
    program: object

    @classmethod
    def of(cls, flow: LoadedFlow, cel: FlowCel) -> Selector | None:
        """The selector `flow` declares, with its program checked at load; None when it declares none."""
        if flow.flow.reapproval_scope is None:
            return None
        return cls(cel, flow.program(SELECTOR_POINTER))

    def picks(self, item: ReapprovalItem, change: ReapprovalChange) -> bool | None:
        """Whether the change affects `item`; None when the evaluation failed or gave no true or false."""
        activation = ReapprovalScopeActivation(item=item, change=change)
        try:
            found = self.cel.eval(
                self.program, activation.model_dump(mode="json", by_alias=True, exclude_none=True)
            )
        except (RuntimeError, KeyError, ValueError, TypeError):
            return None
        return found if isinstance(found, bool) else None


@dataclass(frozen=True)
class ItemStates:
    """The approved items now: each one's state, the additions, the items never approved that can't be
    fingerprinted, and the findings that say why an item is unreadable or its selector failed. Every list is in
    kind order and then by id."""

    states: tuple[ApprovedItemState, ...]
    additions: tuple[ApprovedItem, ...]
    incomplete_scope: tuple[GateViewIncompleteItem, ...]
    findings: tuple[Finding, ...]


def _number(decision: str) -> int:
    return int(decision.removeprefix("DR-"))


def _withdrawn(record: Record) -> set[str]:
    """The decisions a `void` gate decision withdraws."""
    return {
        old
        for found in record.decisions.values()
        if isinstance(found.front, GateDecision) and found.front.status is Status.void
        for old in found.front.supersedes or ()
    }


def human_approvals(record: Record) -> list[GateDecision]:
    """The effective gate decisions with a person's approval, lowest number first: status `approved`, no `void`
    withdraws it, channel `app` or `chat`. A provisional, void or `auto` decision is none (FR-066, FR-068)."""
    withdrawn = _withdrawn(record)
    found = [
        front
        for front in (decision.front for decision in record.decisions.values())
        if isinstance(front, GateDecision)
        and front.status is Status.approved
        and front.id not in withdrawn
        and front.approval is not None
        and front.approval.channel in _HUMAN
    ]
    return sorted(found, key=lambda front: _number(front.id))


def _approvals(record: Record) -> list[GateDecision]:
    """The effective person-approved gate decisions that carry a scope, lowest number first (FR-066)."""
    return [front for front in human_approvals(record) if front.scope is not None]


def _baselines(approvals: Iterable[GateDecision]) -> dict[Key, Baseline]:
    found: dict[Key, Baseline] = {}
    for front in approvals:
        for item in front.scope.items if front.scope is not None else ():
            found[item.kind, item.id] = Baseline(front.id, item.fingerprint)
    return found


def baselines(record: Record) -> dict[Key, Baseline]:
    """The baseline of each item an effective person's approval listed: the highest-numbered one that lists it."""
    return _baselines(_approvals(record))


def _sorted(keys: Iterable[Key]) -> list[Key]:
    return sorted(keys, key=lambda key: (_ORDER[key[0]], key[1]))


def _own_status(
    key: Key, base: Baseline, held: Mapping[Key, str], incomplete: Mapping[Key, GateViewIncompleteItem]
) -> ApprovedItemStatus:
    """The state of an item by its own fingerprint alone."""
    if key in held:
        same = held[key] == base.fingerprint
        return ApprovedItemStatus.approved if same else ApprovedItemStatus.changed_since_approval
    return ApprovedItemStatus.unreadable if key in incomplete else ApprovedItemStatus.removed


def _selected(
    selector: Selector | None, base: Mapping[Key, Baseline], held: Mapping[Key, str], changed: list[Key]
) -> tuple[set[Key], set[Key]]:
    """The items the selector picks and the items it fails on, over every item held with a baseline, also when
    nothing changed (FR-067)."""
    picked: set[Key] = set()
    failed: set[Key] = set()
    if selector is None:
        return picked, failed
    change = ReapprovalChange(items=[ReapprovalChangedItem(kind=kind, id=ident) for kind, ident in changed])
    for key in _sorted(key for key in base if key in held):
        item = ReapprovalItem(kind=key[0], id=key[1], fingerprint=base[key].fingerprint)
        verdict = selector.picks(item, change)
        if verdict is None:
            failed.add(key)
        elif verdict:
            picked.add(key)
    return picked, failed


def _selector_finding(key: Key) -> Finding:
    return error(
        "approval.selector_failed",
        "flow.yaml",
        _SELECTOR_FAILED,
        pointer=SELECTOR_POINTER,
        subject=f"{key[0].value}:{key[1]}",
        action=_SELECTOR_ACTION,
    )


def _state(
    key: Key, base: Baseline, status: ApprovedItemStatus, held: Mapping[Key, str]
) -> ApprovedItemState:
    gone = status in (ApprovedItemStatus.removed, ApprovedItemStatus.unreadable)
    return ApprovedItemState(
        kind=key[0], id=key[1], decision=base.decision, status=status, fingerprint=None if gone else held[key]
    )


def _with_additions(
    own: Mapping[Key, ApprovedItemStatus], added: Collection[Key]
) -> dict[Key, ApprovedItemStatus]:
    """``own``, with each approved item of ``added`` read as changed since its approval."""
    return {
        key: ApprovedItemStatus.changed_since_approval
        if key in added and status is ApprovedItemStatus.approved
        else status
        for key, status in own.items()
    }


def _findings(
    scope: ItemScope, incomplete: Mapping[Key, GateViewIncompleteItem], failed: Collection[Key]
) -> list[Finding]:
    unread = [incomplete[key] for key in _sorted(incomplete)]
    findings = [unreadable_finding(entry) for entry in unread]
    findings += [*scope.causes] if unread else []
    findings += [_selector_finding(key) for key in _sorted(failed)]
    return findings


def item_states(record: Record, scope: ItemScope, selector: Selector | None = None) -> ItemStates:
    """The states of the approved items of `record`, with `scope` as the items it holds now."""
    base = baselines(record)
    held = {(item.kind, item.id): item.fingerprint for item in scope.items}
    incomplete = {(entry.kind, entry.id): entry for entry in scope.incomplete}
    own = {key: _own_status(key, found, held, incomplete) for key, found in base.items()}
    changed = _sorted(
        key for key, status in own.items() if status is ApprovedItemStatus.changed_since_approval
    )
    picked, failed = _selected(selector, base, held, changed)
    states = _with_additions(own, picked | failed)
    findings = _findings(scope, incomplete, failed)
    return ItemStates(
        states=tuple(_state(key, base[key], states[key], held) for key in _sorted(states)),
        additions=tuple(item for item in scope.items if (item.kind, item.id) not in base),
        incomplete_scope=tuple(entry for entry in scope.incomplete if (entry.kind, entry.id) not in base),
        findings=tuple(findings),
    )


def current_item_states(root: Path, record: Record, selector: Selector | None = None) -> ItemStates:
    """The item states of `record`, the current record of the project at `root`, with its items fingerprinted as
    their files read now."""
    return item_states(record, item_scope(root, record), selector)
