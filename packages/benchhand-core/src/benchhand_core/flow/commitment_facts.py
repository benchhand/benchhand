# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The state of each commitment of a record, and the migration's facts the activation builder gives (spec 001,
FR-068, FR-069, FR-075).

`commitment_facts` derives every `CommitmentFacts` from the record on each read; nothing is stored:

- `unconfirmed`: the commitment was migrated from a legacy approval, or its decision isn't the project owner's
  approval in chat, with their quoted words, whose `commits` scope names the commitment's kind, version and basis
  (FR-069). A commitment that no decision satisfies blocks freeze and issue like a migrated one.
- `changed`: the basis items of a brief or an approach that any sealed version since the commitment lacks or holds
  with another sha256 (`basis.changed_items`), or whose item state (spec 012, `item_states`) holds another
  fingerprint than the basis now, or holds none, and the items of the commitment's invalidations. An item the
  record holds that the basis doesn't name is no change.
- `stale`, `changed_count` and `current` are judged only on a complete history: the item states as they read now
  and the basis items of every sealed version since the commitment (`BasisHistory`). A version that changed an item
  and a later one that put it back leave it changed (FR-069), and only the history shows that. Without the history
  a known change still makes the commitment stale and not current, and an unconfirmed one is never current; anything
  else is unknown, so the three fields stay absent, never false or 0, and a rule that reads them through `has()`
  fails closed.

The history is `sealed_basis.sealed_history`'s, over the versions spec 003 sealed. `ActivationFacts` gives the
migration preview the record a version was built from (`snapshot.sealed_record`) and the sealed files of a freeze
or an issue (`sealed_basis.sealed_files`).

The commitment's `commits.basis` is the sha256 of its basis, the RFC 8785 JSON of the item names with their sha256.
"""

from __future__ import annotations

from collections.abc import Callable, Sequence
from dataclasses import dataclass
from pathlib import Path

from benchhand_contracts.models.flow.activation_schema import CommitmentFacts
from benchhand_contracts.models.flow.flow_schema import ApprovedItemKind
from benchhand_contracts.models.record.decision_schema import Channel, CommitmentKind, CommitmentScope
from benchhand_contracts.models.record.product_schema import BasisItem, Commitment

from benchhand_core.flow.basis import BASIS_KINDS, changed_items
from benchhand_core.flow.item_states import ItemStates, human_approvals
from benchhand_core.flow.migration import JudgedCommitments
from benchhand_core.flow.sealed_basis import sealed_files, sealed_history
from benchhand_core.flow.snapshot import sealed_record
from benchhand_core.middleware.digest import canonical_sha256
from benchhand_core.record.model import Record, cites_approval

__all__ = ["ActivationFacts", "BasisHistory", "basis_sha256", "commitment_facts"]

BasisHistory = Callable[[Commitment], Sequence[Sequence[BasisItem]] | None]
"""The basis items of a brief or approach commitment's kind on each sealed version since the commitment, oldest
first, every one of them; None when they can't all be read."""


def basis_sha256(basis: Sequence[BasisItem]) -> str:
    """The sha256 a commitment decision's `commits.basis` names for `basis`."""
    return canonical_sha256({entry.item: entry.sha256 for entry in basis})


def _owner_commits(record: Record, commitment: Commitment) -> bool:
    """Whether the commitment's decision is the owner's approval in chat, with their quoted words, that scopes this
    commitment's kind, version and basis. A decision that approves nothing (`cites_approval`), such as a recheck
    record, commits nothing (spec 013, FR-043)."""
    if not cites_approval(commitment.decision, record.decisions):
        return False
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


@dataclass(frozen=True)
class _Changes:
    """The items known to have changed, in basis order and then those of the invalidations, each once, and whether
    the history was complete, so that no other item can have changed."""

    items: list[str]
    complete: bool


def _history_changes(commitment: Commitment, history: BasisHistory) -> tuple[str, ...] | None:
    versions = history(commitment)
    if versions is None:
        return None
    try:
        return changed_items(commitment, versions)
    except ValueError:  # a basis or version that names an item twice holds no one sha256 for it
        return None


def _changes(commitment: Commitment, states: ItemStates | None, history: BasisHistory) -> _Changes:
    named = commitment.kind in BASIS_KINDS
    since = _history_changes(commitment, history) if named else None
    found: set[str] = set(since or ())
    if states is not None and named:
        held = _fingerprints(states)
        found.update(entry.item for entry in commitment.basis if _differs(entry, held))
    items = [entry.item for entry in commitment.basis if entry.item in found]
    for invalidation in commitment.invalidations or ():
        items.extend(item for item in invalidation.changed if item not in items)
    return _Changes(items, complete=states is not None and since is not None)


def _fact(
    record: Record, commitment: Commitment, states: ItemStates | None, history: BasisHistory
) -> CommitmentFacts:
    changes = _changes(commitment, states, history)
    changed, complete = changes.items, changes.complete
    unconfirmed = commitment.migrated_from is not None or not _owner_commits(record, commitment)
    # Each is None, absent on the wire, when only the history could tell it.
    stale = True if changed else (False if complete else None)
    current = False if changed or unconfirmed else (True if complete else None)
    fields = {
        "kind": commitment.kind,
        "version": commitment.version,
        "decision": commitment.decision,
        "current": current,
        "stale": stale,
        "unconfirmed": unconfirmed,
        "changed_count": len(changed) if complete else None,
        "changed": changed or None,
    }
    return CommitmentFacts(**{key: value for key, value in fields.items() if value is not None})


def commitment_facts(
    record: Record,
    commitments: Sequence[Commitment],
    states: ItemStates | None,
    history: BasisHistory,
) -> list[CommitmentFacts]:
    """The state of each of `commitments`, in their order, judged against `record`. `states` are the item states
    of the record as it reads now; None means they couldn't be read. `history` gives the basis items of the sealed
    versions since each commitment. Without both, a commitment is never current, and its staleness and count are
    absent unless a known change sets them. Each fact holds only the fields that are set."""
    return [_fact(record, commitment, states, history) for commitment in commitments]


@dataclass(frozen=True)
class ActivationFacts:
    """The facts of the migration preview that the activation builder gives from the project at `root` and the
    record it read: the version each prototype gate approval decided on (the record's frozen marker names its
    decision's), the record a version was built from, the sealed files of a freeze or an issue, and the state of
    each commitment, judged on the sealed versions since it (`sealed_history`). `version` is the version the states
    are derived on, None before any version; `states` as in `commitment_facts`.

    STUB(bhn-0zsoy): the failed versions and the newly expected checks come from the sealed-version reader, so each
    answers None and the preview shows that section as not available."""

    root: Path
    record: Record
    version: str | None
    states: ItemStates | None

    def migrated_gate_version(self, decision: str) -> str | None:
        """The version the frozen marker names when it cites `decision` and that decision approves
        (`cites_approval`); a freeze on a recheck record, or any decision that approves nothing, dates no gate."""
        frozen = self.record.product.flow.frozen
        if frozen is None or frozen.decision != decision:
            return None
        return frozen.version if cites_approval(decision, self.record.decisions) else None

    def commitment_states(self, commitments: Sequence[Commitment]) -> JudgedCommitments | None:
        history = sealed_history(self.root, self.record)
        found = commitment_facts(self.record, commitments, self.states, history)
        return JudgedCommitments(self.version, tuple(found))

    def version_record(self, version: str) -> Record | None:
        return sealed_record(self.root, self.record, version)

    def sealed_basis(self, kind: CommitmentKind, version: str) -> Sequence[BasisItem] | None:
        return sealed_files(self.root, self.record, kind, version)

    def failed_versions(self) -> Sequence[str] | None:
        return None

    def newly_expected_checks(self) -> Sequence[str] | None:
        return None
