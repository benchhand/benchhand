# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The state of each commitment of a record, and the migration's facts the activation builder gives (spec 001,
FR-068, FR-069, FR-075).

`commitment_facts` derives every `CommitmentFacts` from the record on each read; nothing is stored:

- `unconfirmed`: the commitment was migrated from a legacy approval, or its decision isn't the project owner's
  approval in chat, with their quoted words, whose `commits` scope names the commitment's kind, version and basis
  (FR-069). A commitment that no decision satisfies blocks freeze and issue like a migrated one.
- `changed`: the basis items of a brief or an approach whose item state (spec 012, `item_states`) holds another
  fingerprint than the commitment's basis now, or holds none, and the items of the commitment's invalidations. An
  item the record holds that the basis doesn't name is no change.
- `stale`: some item changed. `current`: a commitment that isn't stale or unconfirmed, and whose basis could be
  read.

STUB(bhn-2pbd): the sealed-version reader gives no sealed files for a freeze or an issue to bind, so those are
never current. No producer reads the versions since a brief or an approach was made, so a basis item that was
changed and put back reads unchanged again until an invalidation records it (FR-069 wants it to stay stale).

The commitment's `commits.basis` is the sha256 of its basis, the RFC 8785 JSON of the item names with their sha256.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass

from benchhand_contracts.models.flow.activation_schema import CommitmentFacts
from benchhand_contracts.models.flow.flow_schema import ApprovedItemKind
from benchhand_contracts.models.record.decision_schema import Channel, CommitmentKind, CommitmentScope
from benchhand_contracts.models.record.product_schema import BasisItem, Commitment

from benchhand_core.flow.basis import BASIS_KINDS
from benchhand_core.flow.item_states import ItemStates, human_approvals
from benchhand_core.flow.migration import JudgedCommitments
from benchhand_core.middleware.digest import canonical_sha256
from benchhand_core.record.model import Record

__all__ = ["ActivationFacts", "basis_sha256", "commitment_facts"]


def basis_sha256(basis: Sequence[BasisItem]) -> str:
    """The sha256 a commitment decision's `commits.basis` names for `basis`."""
    return canonical_sha256({entry.item: entry.sha256 for entry in basis})


def _owner_commits(record: Record, commitment: Commitment) -> bool:
    """Whether the commitment's decision is the owner's approval in chat, with their quoted words, that scopes this
    commitment's kind, version and basis."""
    front = next((front for front in human_approvals(record) if front.id == commitment.decision), None)
    approval = front.approval if front is not None else None
    owner = record.product.owner
    if front is None or approval is None or not owner:
        return False
    if approval.channel is not Channel.chat or approval.by != owner or not (approval.quote or "").strip():
        return False
    wanted = CommitmentScope(
        kind=commitment.kind, version=commitment.version, basis=basis_sha256(commitment.basis)
    )
    return front.commits == wanted


def _fingerprints(states: ItemStates) -> dict[tuple[ApprovedItemKind, str], str | None]:
    return {(state.kind, state.id): state.fingerprint for state in states.states}


def _differs(entry: BasisItem, held: dict[tuple[ApprovedItemKind, str], str | None]) -> bool:
    """Whether the basis item differs from the item now: another fingerprint, or none (removed, unreadable or
    never approved, which can't be told from a change)."""
    kind, _, ident = entry.item.partition(":")
    try:
        key = (ApprovedItemKind(kind), ident)
    except ValueError:
        return True
    return held.get(key) != entry.sha256


def _changed(commitment: Commitment, states: ItemStates | None) -> list[str]:
    """The basis items that changed, in basis order, then those of the invalidations, each once."""
    found: list[str] = []
    if states is not None and commitment.kind in BASIS_KINDS:
        held = _fingerprints(states)
        found = [entry.item for entry in commitment.basis if _differs(entry, held)]
    for invalidation in commitment.invalidations or ():
        found.extend(item for item in invalidation.changed if item not in found)
    return found


def _fact(record: Record, commitment: Commitment, states: ItemStates | None) -> CommitmentFacts:
    changed = _changed(commitment, states)
    unconfirmed = commitment.migrated_from is not None or not _owner_commits(record, commitment)
    judged = states is not None and commitment.kind in BASIS_KINDS
    return CommitmentFacts(
        kind=commitment.kind,
        version=commitment.version,
        decision=commitment.decision,
        current=judged and not changed and not unconfirmed,
        stale=bool(changed),
        unconfirmed=unconfirmed,
        changed_count=len(changed),
        changed=changed or None,
    )


def commitment_facts(
    record: Record, commitments: Sequence[Commitment], states: ItemStates | None
) -> list[CommitmentFacts]:
    """The state of each of `commitments`, in their order, judged against `record`. `states` are the item states
    of the record as it reads now; None means they couldn't be read, so no brief or approach is current."""
    return [_fact(record, commitment, states) for commitment in commitments]


@dataclass(frozen=True)
class ActivationFacts:
    """The facts of the migration preview that the activation builder gives from the record it read: the version
    each prototype gate approval decided on (the record's frozen marker names its decision's), and the state of
    each commitment. `version` is the version the states are derived on, None before any version; `states` the item
    states as in `commitment_facts`.

    STUB(bhn-2pbd): the record a version was built from, the sealed files of a freeze or an issue, the failed
    versions and the newly expected checks come from the sealed-version reader, so each answers None and the
    preview shows that section as not available."""

    record: Record
    version: str | None
    states: ItemStates | None

    def migrated_gate_version(self, decision: str) -> str | None:
        frozen = self.record.product.flow.frozen
        return frozen.version if frozen is not None and frozen.decision == decision else None

    def commitment_states(self, commitments: Sequence[Commitment]) -> JudgedCommitments | None:
        found = commitment_facts(self.record, commitments, self.states)
        return JudgedCommitments(self.version, tuple(found))

    def version_record(self, version: str) -> Record | None:
        return None

    def sealed_basis(self, kind: CommitmentKind, version: str) -> Sequence[BasisItem] | None:
        return None

    def failed_versions(self) -> Sequence[str] | None:
        return None

    def newly_expected_checks(self) -> Sequence[str] | None:
        return None
