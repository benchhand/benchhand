# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The transition's load: the record, the sealed version and the item states it reads, and the voids it projects.

Split out of `benchhand_core.flow.transition`, which re-exports every name here that its callers use."""

from __future__ import annotations

from collections.abc import Sequence
from pathlib import Path

from benchhand_contracts.models.flow.flow_schema import FlowEdge, TransitionRequest
from benchhand_contracts.models.record.common_schema import Stage
from pydantic import ValidationError

from benchhand_core.flow.activation import (
    GateInputs,
    SealedVersion,
    frozen_sealed,
    gate_context,
    open_profile_findings,
    read_sealed_version,
    refused_sealed_version,
    routed_versions,
)
from benchhand_core.flow.decision_request import engine_void
from benchhand_core.flow.files import root_path
from benchhand_core.flow.gates import STAGES, DerivedGate
from benchhand_core.flow.item_states import ItemStates, Selector, current_item_states
from benchhand_core.flow.policy import PolicyService
from benchhand_core.flow.records import read_evaluation_record
from benchhand_core.flow.sealed_basis import sealed_history
from benchhand_core.flow.transition_state import (
    FlowResult,
    TransitionState,
    _bare_context,
    _earlier,
    _failed,
    _history_of,
    _labels,
    _numbered,
    _profile_of,
    _record_of,
    _refused,
    _requested,
    _stage,
    _with,
    _withdrawing,
    _withdrawn,
)
from benchhand_core.record.errors import RecordError
from benchhand_core.record.evidence.reader import BuiltVersionError, SealedFolder, read_sealed_folder
from benchhand_core.record.model import Decision, Record, as_json
from benchhand_core.record.rules.assembly import AssemblyTooLargeError, refuse_too_large
from benchhand_core.record.store import next_decision_id


def _merge(call: TransitionState) -> FlowResult | None:
    """The call's `to` and `version` and the request's name one target and one version; each fills the other's
    gap. Two that differ refuse the call, since an approval is for one of them only."""
    for name in ("to", "version"):
        given, held = getattr(call, name), getattr(call.request, name)
        if given is not None and held is not None and given != held:
            reason = (
                f"the call and its request name two different `{name}` values, and an approval is for one"
            )
            return _refused(call, reason, ())
    try:
        named = TransitionRequest(to=call.to, version=call.version)
    except ValidationError:
        return _refused(call, "the version isn't a built version label, such as v1", ())
    call.request = call.request.model_copy(
        update={"to": call.request.to or named.to, "version": call.request.version or named.version}
    )
    return None


def _checked(call: TransitionState, root: Path) -> SealedFolder | BuiltVersionError | None:
    version = _requested(call)
    if version is None:
        return None
    try:
        return read_sealed_folder(root, version, legacy_record=call.legacy_record)
    except BuiltVersionError as refused:
        return refused


def _sealed_version(call: TransitionState, root: Path, record: Record, label: str) -> SealedVersion | None:
    """Built `label` as the gates read it; the requested version from the folder `_load` checked."""
    checked = call.checked
    if label != _requested(call) or checked is None:
        return read_sealed_version(root, record, label, legacy_record=call.legacy_record)
    if isinstance(checked, BuiltVersionError):
        return refused_sealed_version(label, checked)
    return read_sealed_version(root, record, checked, legacy_record=call.legacy_record)


def _item_states(call: TransitionState, root: Path, record: Record) -> ItemStates | None:
    """The item states the commitments' currency is judged on; None for a record with no commitment, which has
    nothing to judge."""
    if not record.product.flow.commitments:
        return None
    return current_item_states(root, record, Selector.of(call.flow, call.cel))


def _load(call: TransitionState) -> FlowResult | None:
    """The record, validated, the effective policy and the gate states, read once under the project lock. Either
    one that doesn't load is the call's result."""
    root = root_path(call.boundary.root)
    read = read_evaluation_record(root)
    if read.record is None:
        return _failed(call, read.findings)
    call.record = read.record
    try:  # the size budget of the record (FR-055) is judged before any version is read, named or not
        refuse_too_large(as_json(read.record.assembly))
    except AssemblyTooLargeError as too_large:
        return _failed(call, too_large.findings())
    loaded = PolicyService(call.boundary, call.flow.flow).load()
    if loaded.policy is None:
        return _failed(call, loaded.findings)
    call.checked = _checked(call, root)
    sealed = {
        label: found
        for label in sorted(_labels(call, read.record))
        if (found := _sealed_version(call, root, read.record, label))
    }
    call.states = _item_states(call, root, read.record)
    call.history = sealed_history(root, read.record)
    call.frozen = frozen_sealed(root, read.record)
    if call.profile is None:
        call.profile = open_profile_findings(root)
    inputs = GateInputs(
        call.flow,
        read.record,
        loaded.policy,
        call.facts,
        call.states,
        history=call.history,
        frozen=call.frozen,
        profile=call.profile,
    )
    call.policy, call.sealed, call.notes = loaded.policy, routed_versions(inputs, sealed), loaded.findings
    call.read_stage = read.record.product.flow.stage
    _derive(call)
    call.reopening = call.pending
    return None


def _derive(call: TransitionState) -> None:
    """The gate states of the record the call judges, and its pending VOIDs with the stage they reopen."""
    record = _record_of(call)
    assert call.policy is not None
    inputs = GateInputs(
        call.flow,
        record,
        call.policy,
        call.facts,
        call.states,
        history=_history_of(call),
        frozen=call.frozen,
        profile=_profile_of(call),
    )
    call.context = gate_context(inputs, call.cel, call.sealed)
    call.pending, call.reopened = _pending_voids(call.context.gates, record.product.flow.stage)


def _project_voids(call: TransitionState) -> FlowResult | None:
    """Judge the call on the record its pending VOIDs leave (FR-017): each pending VOID the engine can record, the
    earliest stage first, becomes a decision that cites the decision it withdraws, with no approval, under the id
    it is to be written with, and the stage moves back to the voided stage when it is later. The gates are derived
    again after each, as a VOID can reopen a later gate's. Nothing is written here: `_write` publishes the VOIDs
    with the call's own step in one record transaction, and a refused call writes none. A pending VOID with no
    decision to withdraw, or one that records no digest, stays pending (`_check_hidden`)."""
    for _ in call.flow.flow.gates:
        found = _first_recordable(call)
        if found is None:
            return None
        gate, void = found
        try:
            key = next_decision_id(root_path(call.boundary.root), {known.id for known in call.voids})
        except RecordError as refusal:
            return _failed(call, refusal.findings())
        void = _numbered(void, key)
        call.voids = (*call.voids, void)
        call.record = _with(_record_of(call), void, _earlier(gate.stage, _record_of(call).product.flow.stage))
        _derive(call)
    return None


def _first_recordable(call: TransitionState) -> tuple[DerivedGate, Decision] | None:
    """The first pending VOID the engine can record, by stage, with its decision."""
    for gate in call.pending:
        void = _engine_void(call, gate)
        if void is not None:
            return gate, void
    return None


def _engine_void(call: TransitionState, gate: DerivedGate) -> Decision | None:
    """The engine's VOID of `gate`'s pending VOID, with the evidence digest of the decision it withdraws; None when
    there is no decision to withdraw or it records no digest."""
    withdrawn = _withdrawn(call, gate)
    return None if withdrawn is None else _withdrawing(call, engine_void(_bare_context(call), withdrawn))


def _pending_voids(
    gates: Sequence[DerivedGate], stage: Stage
) -> tuple[tuple[DerivedGate, ...], Stage | None]:
    """The gates that read `void` on a VOID no decision records yet, the earliest stage first, and the stage the
    first of them reopens when it is earlier than `stage` (FR-017)."""
    pending = tuple(sorted((g for g in gates if g.pending_void), key=lambda g: STAGES.index(g.stage)))
    voided = pending[0].stage if pending else None
    return pending, voided if voided is not None and STAGES.index(voided) < STAGES.index(stage) else None


def _outgoing(call: TransitionState) -> list[tuple[int, FlowEdge]]:
    stage = _stage(call)
    return [(index, edge) for index, edge in enumerate(call.flow.flow.edges) if edge.from_ == stage]
