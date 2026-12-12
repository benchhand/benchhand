# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The basis of a brief or approach commitment: its gate decision's approval-scope items, fingerprinted with the
shared digest, and spec 001's staleness rule beside spec 012's (spec 001 FR-068 and FR-069; spec 012 FR-025,
FR-055 and FR-060)."""

from __future__ import annotations

import dataclasses
import hashlib
from pathlib import Path

import pytest
from benchhand_contracts.models.flow.flow_schema import ApprovalScope, ApprovedItem, ApprovedItemKind
from benchhand_contracts.models.record.common_schema import Stage
from benchhand_contracts.models.record.decision_schema import CommitmentKind, GateDecision, Status
from benchhand_contracts.models.record.product_schema import Commitment
from benchhand_core.flow.basis import approach_items, basis_from_scope, changed_items, scope_items
from benchhand_core.flow.records import read_evaluation_record
from benchhand_core.record.evidence.fingerprints import digest
from benchhand_core.record.model import Interfaces, Record

PART_ITEM = ApprovedItem(kind=ApprovedItemKind.part, id="LA-0001", fingerprint=digest({"PN": "LA-0001"}))


@pytest.fixture
def record(lamp_arm: Path) -> Record:
    found = read_evaluation_record(lamp_arm).record
    assert found is not None
    return found


def _gate_decision(record: Record) -> GateDecision:
    """The layout_freeze gate decision whose whole scope holds the brief's and approach's items and a part."""
    items = [
        *scope_items(CommitmentKind.brief, record),
        *scope_items(CommitmentKind.approach, record),
        PART_ITEM,
    ]
    return GateDecision(
        id="DR-020", kind="gate", title="The layout_freeze gate", date="2026-12-11", status=Status.approved,
        gate="layout_freeze", stage=Stage.layout, version="v1", scope=ApprovalScope(items=items),
    )  # fmt: skip


def _commitment(kind: CommitmentKind, decision: GateDecision) -> Commitment:
    assert decision.scope is not None
    basis = list(basis_from_scope(kind, decision.scope))
    return Commitment(kind=kind, version="v1", decision=decision.id, basis=basis)


def _edited_interface(record: Record) -> Record:
    changed = dataclasses.replace(record, interfaces=record.interfaces.model_copy(deep=True))
    changed.interfaces.interfaces[0].description = "a changed interface"  # type: ignore[attr-defined]
    return changed


def test_a_byte_restore_leaves_the_commitment_invalid(record: Record) -> None:
    commitment = _commitment(CommitmentKind.approach, _gate_decision(record))
    edited = record.interfaces.interfaces[0].id  # type: ignore[attr-defined]
    restored = dataclasses.replace(record, interfaces=record.interfaces.model_copy(deep=True))
    versions_since = [approach_items(_edited_interface(record)), approach_items(restored)]
    assert approach_items(restored) == tuple(commitment.basis)
    assert changed_items(commitment, versions_since) == (f"interface:{edited}",)


def test_a_byte_restore_returns_the_interface_fingerprint_to_the_approved_one(record: Record) -> None:
    """The fingerprint spec 012 compares (its FR-028), not the approval item's state: spec 012 B6 owns that."""
    decision = _gate_decision(record)
    assert decision.scope is not None
    edited = record.interfaces.interfaces[0].id  # type: ignore[attr-defined]
    approved = {(i.kind, i.id): i.fingerprint for i in decision.scope.items}
    key = (ApprovedItemKind.interface, edited)

    def current(version: Record) -> str:
        return {(i.kind, i.id): i.fingerprint for i in scope_items(CommitmentKind.approach, version)}[key]

    # The edit changes the interface's fingerprint, and a byte restore gives the approved one again.
    assert current(_edited_interface(record)) != approved[key]
    restored = dataclasses.replace(record, interfaces=record.interfaces.model_copy(deep=True))
    assert current(restored) == approved[key]


def test_an_added_item_is_no_change(record: Record) -> None:
    commitment = _commitment(CommitmentKind.approach, _gate_decision(record))
    added = dataclasses.replace(record, interfaces=record.interfaces.model_copy(deep=True))
    extra = added.interfaces.interfaces[0].model_copy(update={"id": "IF-099"})  # type: ignore[attr-defined]
    added.interfaces.interfaces.append(extra)  # type: ignore[attr-defined]
    assert "interface:IF-099" in {entry.item for entry in approach_items(added)}
    assert changed_items(commitment, [approach_items(added)]) == ()


def test_a_version_that_names_an_item_twice_is_refused(record: Record) -> None:
    commitment = _commitment(CommitmentKind.approach, _gate_decision(record))
    edited = approach_items(_edited_interface(record))
    name = f"interface:{record.interfaces.interfaces[0].id}"  # type: ignore[attr-defined]
    original = next(entry for entry in commitment.basis if entry.item == name)
    # The changed item, then the same name with its approved sha256: no one sha256 to judge.
    with pytest.raises(ValueError, match=name):
        changed_items(commitment, [(*edited, original)])


# An interface entry with a float of integral value. The shared digest writes it as Python's json does, 2.0, where
# RFC 8785 writes 2; a change to `digest` changes this pin.
_INTERFACE = {
    "id": "IF-001", "from": "LA-0001", "to": "LA-0002", "type": "clearance", "description": "a clearance",
    "min_clearance_mm": 2.0,
}  # fmt: skip
_INTERFACE_JSON = (
    b'{"description":"a clearance","from":"LA-0001","id":"IF-001","min_clearance_mm":2.0,"to":"LA-0002",'
    b'"type":"clearance"}'
)


def test_an_interface_basis_item_hashes_through_the_shared_digest(record: Record) -> None:
    one = dataclasses.replace(record, interfaces=Interfaces.model_validate({"interfaces": [_INTERFACE]}))
    items = {entry.item: entry.sha256 for entry in approach_items(one)}
    assert items["interface:IF-001"] == hashlib.sha256(_INTERFACE_JSON).hexdigest()
    assert items["interface:IF-001"] == "87485e108dfbcc317c2e68c61c5bb87c3d40df168f2339f8531670f1ce64846d"
