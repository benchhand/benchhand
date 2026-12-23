# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The finding codes of approval: the provisional approval and the approval scope of a gate decision (spec 012).

The summaries were written from the messages at the emission sites, and no owner has reviewed them."""

from __future__ import annotations

from collections.abc import Mapping

CODES: Mapping[str, str] = {
    "approval.evidence_changed": "the evidence a decision approved has changed, or can't be formed now, so the approval authorises no advance",
    "approval.evidence_unavailable": "an approval needs the evidence digest of a built version, and the call names none",
    "approval.item_unreadable": "an approved item's fingerprint can't be computed, because a file it relies on isn't read",
    "approval.provisional_approval_given": "a provisional step carries an approval, which only the user's step takes",
    "approval.provisional_check": "a fast check the provisional step requires has no passing, current result",
    "approval.provisional_checks_unknown": "the fast checks a provisional step requires on the version aren't derived",
    "approval.provisional_version_missing": "a provisional step names no built version to decide on",
    "approval.provisional_voided": "a void withdrew the provisional decision of this gate and version",
    "approval.scope_incomplete": "an approval can't fingerprint every item it covers, or its scope wasn't computed",
    "approval.scope_version_mismatch": "a file an approval's scope relies on reads otherwise than the sealed record snapshot of the version it names holds it",
    "approval.selector_failed": "a reapproval_scope expression failed for an item, or gave neither true nor false",
    "approval.unconfirmed": "a freeze step lists an entry, an item, a removal, a migrated decision or an evidence blocker, that its decision doesn't confirm",
    "approval.unproved_intervals": "a staged gate's human step is refused while its version's full sweep has no facts or leaves an interval unproved",
    "approval.view_stale": "an approval names no gate view or one that is not the view of the record now, so it is refused with the fresh view",
}
