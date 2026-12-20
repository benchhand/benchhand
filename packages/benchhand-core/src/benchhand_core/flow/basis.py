# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The named basis items of a brief or an approach, each with its sha256 (spec 001, FR-068 and FR-069).

A commitment's basis is the named subset of its gate decision's approval scope (spec 012, FR-060 and plan D6).
`scope_items` gives the approval-scope items of a brief or an approach, from the record a version was built from.
`basis_from_scope` takes a commitment's basis from a gate decision's scope, as `record/product`'s `basis_item`
holds it, `<kind>:<id>` with the scope item's fingerprint:

- the brief: `requirement:<REQ id>`, the requirement without its verification plan, and
  `verification:<REQ id>`, that plan, for each requirement;
- the approach: `variant:chosen`, the chosen candidate and the selection's decision, as the version's own
  concept selection records them, never the latest variant decision; `scores:<candidate id>`, each candidate's
  preference scores; and `interface:<IF id>`, each interface.

Each item's fingerprint is the one shared `digest` of record evidence (`record.evidence.fingerprints`, spec 012
FR-025) over the value as its file states it, so key order and formatting are no change. An absent value, such as
a selection with no recommendation, hashes as JSON null, so a value added later is a change. An interface hashes
its entry here, for the basis of an unscoped approval; a gate decision's approval scope gives it the evidence
service's per-domain fingerprint (spec 012 FR-025, `flow.approval_scope`), which `basis_from_scope` takes.

`changed_items` is spec 001's staleness rule for a brief or approach (FR-069): it judges every version since the
commitment, so a later byte restore doesn't clear a change. Spec 012's approval item state compares only the current
fingerprint (its FR-028), and the two rules stay separate (its FR-055).

The items of a freeze or an issue are the sealed files of its version and of the evidence it judged, by
project-relative path. Those are the sealed-version reader's, so this module doesn't give them.

The module reads no file: its caller gives the version's record.
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping, Sequence
from typing import Any

from benchhand_contracts.models.flow.flow_schema import ApprovalScope, ApprovedItem, ApprovedItemKind
from benchhand_contracts.models.record.decision_schema import CommitmentKind
from benchhand_contracts.models.record.product_schema import BasisItem, Commitment

from benchhand_core.record.evidence.fingerprints import digest
from benchhand_core.record.model import Record, as_json

__all__ = [
    "BASIS_KINDS",
    "approach_items",
    "basis_from_scope",
    "brief_items",
    "changed_items",
    "scope_items",
    "scope_values",
]

# The approved item kinds each named commitment binds (spec 001 FR-068; spec 012 FR-060).
BASIS_KINDS: Mapping[CommitmentKind, frozenset[ApprovedItemKind]] = {
    CommitmentKind.brief: frozenset({ApprovedItemKind.requirement, ApprovedItemKind.verification}),
    CommitmentKind.approach: frozenset(
        {ApprovedItemKind.variant, ApprovedItemKind.scores, ApprovedItemKind.interface}
    ),
}


Value = tuple[ApprovedItemKind, str, Any]


def _brief_values(record: Record) -> list[Value]:
    values: list[Value] = []
    for requirement in as_json(record.requirements).get("requirements", []):
        rest = {key: value for key, value in requirement.items() if key != "verification"}
        values.append((ApprovedItemKind.requirement, requirement["id"], rest))
        values.append((ApprovedItemKind.verification, requirement["id"], requirement.get("verification")))
    return values


def _approach_values(record: Record) -> list[Value]:
    selection_model = record.manufacturing.get("selection")
    selection = as_json(selection_model) if selection_model is not None else {}
    chosen = {
        "candidate": (selection.get("recommendation") or {}).get("primary"),
        "decision": (selection.get("assessment") or {}).get("decision"),
    }
    values: list[Value] = [(ApprovedItemKind.variant, "chosen", chosen)]
    for candidate in selection.get("candidates", []):
        values.append((ApprovedItemKind.scores, candidate["id"], candidate.get("preference_scores")))
    for interface in as_json(record.interfaces).get("interfaces", []):
        values.append((ApprovedItemKind.interface, interface["id"], interface))
    return values


def scope_values(kind: CommitmentKind, record: Record) -> tuple[Value, ...]:
    """The value of each approval-scope item of a brief or an approach in `record`, in the record's order, as
    `scope_items` fingerprints it: for the brief a requirement and then its verification plan; for the approach
    `variant:chosen`, then each candidate's scores and each interface."""
    if kind is CommitmentKind.brief:
        return tuple(_brief_values(record))
    if kind is CommitmentKind.approach:
        return tuple(_approach_values(record))
    raise ValueError(f"a {kind.value} commitment binds sealed files, not named items")


def scope_items(kind: CommitmentKind, record: Record) -> tuple[ApprovedItem, ...]:
    """The approval-scope items of a brief or an approach in `record`, in the record's order: for the brief a
    requirement and then its verification plan; for the approach `variant:chosen`, then each candidate's scores
    and each interface."""
    return tuple(
        ApprovedItem(kind=item, id=ident, fingerprint=digest(value))
        for item, ident, value in scope_values(kind, record)
    )


def basis_from_scope(kind: CommitmentKind, scope: ApprovalScope) -> tuple[BasisItem, ...]:
    """The basis of a `kind` commitment: the items of `scope` of the kinds it binds, in the scope's order, each
    with the scope's fingerprint. An item of another kind, such as a part, is outside the basis."""
    kinds = BASIS_KINDS[kind]
    return tuple(
        BasisItem(item=f"{item.kind.value}:{item.id}", sha256=item.fingerprint)
        for item in scope.items
        if item.kind in kinds
    )


def brief_items(record: Record) -> tuple[BasisItem, ...]:
    """The brief's basis items in `record`, a requirement and then its verification plan, in the record's order."""
    scope = ApprovalScope(items=list(scope_items(CommitmentKind.brief, record)))
    return basis_from_scope(CommitmentKind.brief, scope)


def approach_items(record: Record) -> tuple[BasisItem, ...]:
    """The approach's basis items in `record`: `variant:chosen`, then each candidate's scores and each interface,
    in the record's order."""
    scope = ApprovalScope(items=list(scope_items(CommitmentKind.approach, record)))
    return basis_from_scope(CommitmentKind.approach, scope)


def _by_name(items: Iterable[BasisItem]) -> dict[str, str]:
    found: dict[str, str] = {}
    for entry in items:
        if entry.item in found:
            raise ValueError(f"the basis names {entry.item} twice, so it holds no one sha256 for it")
        found[entry.item] = entry.sha256
    return found


def changed_items(commitment: Commitment, versions_since: Iterable[Sequence[BasisItem]]) -> tuple[str, ...]:
    """The basis items of a brief or approach `commitment` that any version since lacks or holds with another
    sha256, in the basis order (FR-069). Each of `versions_since` is the commitment kind's items on one version
    after it. A version that restores the bytes doesn't undo an earlier change, and an item only a later version
    holds, such as an added interface, is no change. A basis or a version that names one item twice raises
    ValueError, as neither holds one sha256 for it."""
    basis = _by_name(commitment.basis)
    changed: set[str] = set()
    for items in versions_since:
        now = _by_name(items)
        changed.update(name for name, sha256 in basis.items() if now.get(name) != sha256)
    return tuple(name for name in basis if name in changed)
