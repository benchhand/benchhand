# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The gate listing and the view the user sees of it (spec 012, AP-7, plan B9; FR-034, FR-064, FR-065, FR-073).

A `Listing` holds what a human gate lists, and nothing of the gate it is shown at: the changed, added, removed and
unreadable items each with its rendered diff, the unconfirmed migrated decisions, the evidence blockers, the
never-approved items that can't be fingerprinted, and the current evidence digest. `gate_view.build_listing` reads
it from the record. `Listing.view` joins it to the gate, the resolved transition and the version, and gives the
`GateView` with `listing_sha256`: `digest()` over the canonical JSON of the whole view, every section included, with
only `listing_sha256` itself left out (FR-065). The view is built from the record as read inside the write
boundary's lock span and compared with the digest the request carries, so an edit after the user saw the view, or
a request for another edge through the same gate, changes the digest and is refused.

An approval of the gate confirms every entry its listing holds (FR-064): each changed item is re-approved in the
decision's `scope` with its baseline in `reapproves`, each removal goes in `removes`, each migrated decision in
`confirms`, and an evidence blocker clears by the decision's own `evidence_sha256`. `reapproves`, `removes` and
`confirms` read from here. This module reads no file.
"""

from __future__ import annotations

from dataclasses import dataclass

from benchhand_contracts.models.flow.flow_schema import (
    ApprovedItemKind,
    GateTransition,
    GateView,
    GateViewEvidenceBlocker,
    GateViewIncompleteItem,
    GateViewItem,
    GateViewItemStatus,
    GateViewMigratedDecision,
)

from benchhand_core.record.evidence.fingerprints import digest

__all__ = ["DIFF_CAP", "Listing", "Reapproval"]

DIFF_CAP = 4000
"""The most characters of one item's diff a view holds. It is a constant, so one record gives one view and one
digest; `truncated` says an item's diff was cut at it."""

_UNSET = "0" * 64

Key = tuple[ApprovedItemKind, str]
Reapproval = dict[Key, str]
"""Each item an approval re-approves, with the baseline decision it names in `reapproves`."""


@dataclass(frozen=True)
class Listing:
    """What a human gate lists: its four sections and the evidence digest now (None when spec 007 gives none)."""

    items: tuple[GateViewItem, ...] = ()
    migrated_decisions: tuple[GateViewMigratedDecision, ...] = ()
    evidence_blockers: tuple[GateViewEvidenceBlocker, ...] = ()
    incomplete_scope: tuple[GateViewIncompleteItem, ...] = ()
    evidence_sha256: str | None = None

    def view(self, gate: str, transition: GateTransition | None, version: str) -> GateView:
        """The view of this listing at `gate`, on `transition` (None on the edgeless release gate), for `version`,
        with the digest of all of it."""
        body = GateView(
            gate=gate,
            transition=transition,
            version=version,
            items=list(self.items),
            migrated_decisions=list(self.migrated_decisions),
            evidence_blockers=list(self.evidence_blockers),
            incomplete_scope=list(self.incomplete_scope),
            evidence_sha256=self.evidence_sha256,
            listing_sha256=_UNSET,
        )
        canonical = body.model_dump(mode="json", by_alias=True, exclude_none=True, exclude={"listing_sha256"})
        return body.model_copy(update={"listing_sha256": digest(canonical)})

    def reapproves(self) -> Reapproval:
        """Each changed item with the baseline decision that approved it before: what `reapproves` records."""
        return {
            (item.kind, item.id): item.baseline.decision
            for item in self.items
            if item.status is GateViewItemStatus.changed and item.baseline is not None
        }

    def removals(self) -> tuple[Key, ...]:
        """Each removed item the approval confirms in `removes`."""
        return tuple((item.kind, item.id) for item in self.items if item.status is GateViewItemStatus.removed)

    def confirms(self) -> tuple[str, ...]:
        """Each migrated decision the approval confirms in `confirms`."""
        return tuple(found.id for found in self.migrated_decisions)
