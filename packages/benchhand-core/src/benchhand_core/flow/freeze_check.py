# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The freeze check, after the entries the freeze decision confirms (spec 012, AP-7, plan B9; FR-036, FR-042, FR-056,
FR-061, FR-064, FR-065, SC-006).

A freeze step lists every unconfirmed entry (`listing.Listing`): each changed, removed and unreadable item, each
unconfirmed migrated decision and each evidence blocker. The approving freeze decision confirms every entry it
listed, in the same transaction as the freeze: a changed item re-approved in its `scope` with the baseline it names
in `reapproves`, a removal in `removes`, a migrated decision in `confirms`, and an evidence blocker by the
decision's own `evidence_sha256`.

`check_freeze` applies those confirmations of the draft decision, the one the step is about to write, and then
checks what remains. It gives one `approval.unconfirmed` finding for each entry the draft doesn't confirm, so a
refusal names each of them (SC-006). An entry confirms only when the listing the owner was shown holds it, so a
removal the step didn't list is never confirmed by a `removes` that names it. An `unreadable` item is never
confirmed: it has no fingerprint to approve (FR-069). Only a person's approval confirms anything (FR-064): with no
draft, or with a draft through channel `auto`, every listed entry remains.

The check reads the listing and the draft and nothing else. A freeze whose gate view is stale never reaches it: the
request rules refuse that with `approval.view_stale` first, and an item that doesn't fingerprint refuses the
approval with `approval.scope_incomplete`. Spec 001's freeze (FE-12) calls it with the listing of its step.
"""

from __future__ import annotations

from benchhand_contracts import Finding
from benchhand_contracts.models.flow.flow_schema import ApprovedItemKind, GateViewItem, GateViewItemStatus
from benchhand_contracts.models.record.decision_schema import Channel, GateDecision, Status

from benchhand_core.flow.listing import Listing
from benchhand_core.record import documents
from benchhand_core.record.finding import error

__all__ = ["check_freeze"]

_HUMAN = frozenset({Channel.app, Channel.chat})
_ACTION = "Ask the user to approve the freeze with the gate view that lists this entry; nothing was written."
_CHANGED = "the item changed since its approval, and the freeze decision doesn't re-approve it"
_REMOVED = "the item was removed since its approval, and the freeze decision doesn't confirm the removal"
_UNREADABLE = "the item can't be fingerprinted, so no decision can approve it"
_MIGRATED = "the migrated decision is unconfirmed, and the freeze decision doesn't confirm it"
_BLOCKER = (
    "the evidence the decision approved changed, and the freeze decision doesn't record the current digest"
)


def _finding(message: str, pointer: str, subject: str) -> Finding:
    return error(
        "approval.unconfirmed",
        documents.DECISIONS_DIR,
        message,
        pointer=pointer,
        subject=subject,
        action=_ACTION,
    )


def _person(draft: GateDecision | None) -> GateDecision | None:
    """`draft` when it is a person's approval, which alone confirms an entry."""
    if draft is None or draft.status is not Status.approved:
        return None
    return draft if draft.approval is not None and draft.approval.channel in _HUMAN else None


def _re_approved(item: GateViewItem, draft: GateDecision) -> bool:
    """Whether the draft's scope records the changed `item` at its current fingerprint, naming its baseline."""
    if item.baseline is None or draft.scope is None:
        return False
    return any(
        (entry.kind, entry.id) == (item.kind, item.id)
        and entry.fingerprint == item.fingerprint
        and entry.reapproves == item.baseline.decision
        for entry in draft.scope.items
    )


def _removes(draft: GateDecision) -> set[tuple[ApprovedItemKind, str]]:
    return {(entry.kind, entry.id) for entry in draft.removes or ()}


def _remaining_items(listing: Listing, draft: GateDecision | None) -> list[Finding]:
    removes = set() if draft is None else _removes(draft)
    found: list[Finding] = []
    for item in listing.items:
        subject = f"{item.kind.value}:{item.id}"
        if item.status is GateViewItemStatus.changed and not (draft and _re_approved(item, draft)):
            found.append(_finding(_CHANGED, "/scope", subject))
        elif item.status is GateViewItemStatus.removed and (item.kind, item.id) not in removes:
            found.append(_finding(_REMOVED, "/removes", subject))
        elif item.status is GateViewItemStatus.unreadable:
            found.append(_finding(_UNREADABLE, "/scope", subject))
    return found


def _remaining_others(listing: Listing, draft: GateDecision | None) -> list[Finding]:
    confirms = set() if draft is None else set(draft.confirms or ())
    found = [
        _finding(_MIGRATED, "/confirms", migrated.id)
        for migrated in listing.migrated_decisions
        if migrated.id not in confirms
    ]
    current = None if draft is None else draft.evidence_sha256
    if current is None or current != listing.evidence_sha256:
        found += [
            _finding(_BLOCKER, "/evidence_sha256", blocker.decision) for blocker in listing.evidence_blockers
        ]
    return found


def check_freeze(listing: Listing, draft: GateDecision | None) -> tuple[Finding, ...]:
    """The entries `listing`, what the freeze step listed, still holds once `draft`, the decision the step is about
    to write, has confirmed what it does: one `approval.unconfirmed` finding each, in the listing's order. An empty
    result means the freeze may go through (FR-036, FR-061)."""
    person = _person(draft)
    return (*_remaining_items(listing, person), *_remaining_others(listing, person))
