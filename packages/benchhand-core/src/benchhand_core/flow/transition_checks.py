# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The transition's other checks: requirements and guards, the freeze, storage, hidden gates and unrecorded decisions.

Split out of `benchhand_core.flow.transition`, which re-exports every name here that its callers use."""

from __future__ import annotations

from collections.abc import Sequence

from benchhand_contracts import Finding
from benchhand_contracts.models.envelope.envelope_schema import EnvelopeNextAction
from benchhand_contracts.models.flow.flow_schema import FlowEdge
from benchhand_contracts.models.record.common_schema import Stage
from benchhand_contracts.models.record.decision_schema import GateDecision

from benchhand_core.cel.reads import reads
from benchhand_core.flow.activation import (
    GateInputs,
    bindings,
    edge_activation,
    gate_activation,
    gate_context,
)
from benchhand_core.flow.approval_scope import item_scope
from benchhand_core.flow.decision_request import GUIDE_TOOL
from benchhand_core.flow.files import root_path
from benchhand_core.flow.findings import VOID_UNRECORDED
from benchhand_core.flow.freeze_check import check_freeze
from benchhand_core.flow.gates import DerivedGate
from benchhand_core.flow.listing import Listing
from benchhand_core.flow.merge import GateStepCheck, check_gate_step
from benchhand_core.flow.next_actions import GateAction, decision_line
from benchhand_core.flow.transition_state import (
    _FREEZE_EDGE,
    FlowResult,
    TransitionState,
    _context_of,
    _describe,
    _earlier,
    _gate,
    _held,
    _history_of,
    _hold,
    _listing,
    _numbered,
    _profile_of,
    _record_of,
    _refused,
    _step_call,
    _unrecorded_action,
    _voiding,
    _with,
    _withdrawn,
)
from benchhand_core.gateflow.definition import GateRequirement
from benchhand_core.record import documents
from benchhand_core.record.errors import RecordError
from benchhand_core.record.finding import error, pointer
from benchhand_core.record.store import next_decision_id, read_text
from benchhand_core.storage.baseline import check_freeze_precondition
from benchhand_core.storage.labels import LABEL_COLLISION, check_label_collisions
from benchhand_core.storage.layout import ProjectLayout

# What a requirement or guard reads the open profile findings by; a refused one that reads them names them (FR-059).
_PROFILE_READ = ("record", "profile", "findings")

_VOID_UNRECORDED = (
    "a pending VOID the engine can't record, as the decision it withdraws holds no evidence digest, holds its "
    "gate: no step through that gate is taken, and no other step may hide it or let an approval it withdrew count again"
)


class _Evaluated:
    """A requirement's result as `check_gate_step` reads it: its value, None when the evaluation failed or gave no
    true or false."""

    def __init__(self, value: object) -> None:
        self.value: bool | None = value if isinstance(value, bool) else None
        self.unknown: Finding | None = None


def _evaluate(call: TransitionState, program: object, data: dict[str, object]) -> _Evaluated:
    try:
        return _Evaluated(call.cel.eval(program, data))
    except (RuntimeError, KeyError):
        return _Evaluated(None)


def _guard_holds(call: TransitionState) -> bool:
    edge = call.edge
    assert edge is not None and call.record is not None
    if edge.guard is None:
        return True
    data = bindings(edge_activation(call.record, call.facts, _profile_of(call), frozen=call.frozen))
    try:
        program = call.flow.program(pointer("edges", call.edge_index, "guard"))
    except KeyError:
        return False
    return _evaluate(call, program, data).value is True


def _gate_step(call: TransitionState) -> GateStepCheck:
    """Check the requirements of the gate step the call takes (`call.step`). Only the human step reads the approval:
    the provisional step takes none."""
    edge = call.edge
    assert edge is not None and call.context is not None and edge.gate is not None
    sealed = call.sealed.get(call.request.version or "")
    request = call.request if call.step == "human" else None
    activation = gate_activation(call.context, edge.gate, sealed, request, (edge.from_.value, edge.to.value))
    data = bindings(activation)

    def evaluate(requirement: GateRequirement) -> _Evaluated:
        return _evaluate(call, requirement.program, data)

    return check_gate_step(call.flow, edge.gate, call.step, evaluate)


def _check_requirements(call: TransitionState) -> FlowResult | None:
    """The edge's guard holds, and, on a gate, so does every requirement of the gate step the call takes. One that
    gives anything but true, a failed evaluation included, doesn't hold (fail closed)."""
    edge = call.edge
    assert edge is not None
    if _voiding(call):
        return None
    if not _guard_holds(call):
        reason = f"the guard of the edge {_describe(edge)} doesn't hold"
        return _refused(call, reason, (), _profile_blockers(call, (edge.guard or "",)))
    if edge.gate is None:
        return None
    try:
        check = _gate_step(call)
    except KeyError:  # a requirement with no checked program never holds (fail closed)
        return _refused(call, f"a requirement of gate {edge.gate} has no checked program", ())
    if check.held:
        return None
    where = (
        ", ".join(requirement.pointer for requirement in check.unmet)
        or "a requirement that can't be evaluated"
    )
    reason = f"the {call.step} step of gate {edge.gate} doesn't hold: {where}"
    blockers = _profile_blockers(call, tuple(requirement.expression for requirement in check.unmet))
    return _refused(call, reason, (), (*check.unknown, *blockers))


def _profile_blockers(call: TransitionState, refused: tuple[str, ...]) -> tuple[Finding, ...]:
    """The open profile findings, when a refused guard or requirement of `refused` reads them (FR-059), so the
    refusal names each; none otherwise. A rule reads them by its member selections, whatever its spacing."""
    return _profile_of(call) if any(reads(text, _PROFILE_READ) for text in refused) else ()


def _check_freeze(call: TransitionState) -> FlowResult | None:
    """Refuse the design freeze to release edge while an entry its step listed stays unconfirmed after the entries
    its own decision confirms (FR-061): one `approval.unconfirmed` finding names each, and nothing is written. Only
    this edge is checked; ordinary progress to the next person's gate goes on."""
    edge = call.edge
    assert edge is not None
    if (edge.from_, edge.to) != _FREEZE_EDGE or _voiding(call):
        return None
    remaining = check_freeze(*_freeze_entries(call))
    if not remaining:
        return None
    named = ", ".join(found.subject or "" for found in remaining)
    reason = f"approval.unconfirmed: the freeze leaves {named} unconfirmed, so the edge {_describe(edge)} is refused"
    return _refused(call, reason, [_freeze_action(call, edge)], remaining)


def _check_storage(call: TransitionState) -> FlowResult | None:
    """Refuse the freeze on spec 003's freeze precondition (FR-024, FR-037, `check_freeze_precondition`): while any
    label of the project collides, whichever version the freeze names, one `version.label_collision` finding names
    each label's seals; else, when the step names a version, while a file its manifest cites is absent
    (`objects.absent`, one finding each), it isn't sealed (`version.not_sealed`) or it doesn't verify (the
    verification's own finding). Nothing is written. A freeze that names no version, an ungated one, cites no
    artifact, so only the collision check applies. It runs before the approval and the requirements, so a missing binary
    is never masked by the manufacturing-output requirement or by an approval reader's `version.file_missing`."""
    edge = call.edge
    assert edge is not None
    if (edge.from_, edge.to) != _FREEZE_EDGE or _voiding(call):
        return None
    layout = ProjectLayout(root_path(call.boundary.root), legacy_record=call.legacy_record)
    version = call.request.version
    found = check_freeze_precondition(layout, version) if version else tuple(check_label_collisions(layout))
    if not found:
        return None
    if found[0].code == LABEL_COLLISION:
        return _refused_collision(call, edge, found)
    named = ", ".join(sorted({finding.path or finding.subject or "" for finding in found}))
    reason = (
        f"{found[0].code}: the freeze precondition of {version} fails on {named}, so the edge {_describe(edge)} "
        "is refused"
    )
    action = EnvelopeNextAction(
        tool=GUIDE_TOOL,
        reason=f"Ask the user to fetch the binaries of {version}, or build and seal it again, then repeat the freeze.",
        needs_user=True,
    )
    return _refused(call, reason, [action], found)


def _refused_collision(call: TransitionState, edge: FlowEdge, collisions: Sequence[Finding]) -> FlowResult:
    """The freeze refused while a label collides (spec 003, FR-024: "the next seal and the next freeze MUST be
    refused until the collision is resolved")."""
    named = ", ".join(found.subject or "" for found in collisions)
    reason = (
        f"version.label_collision: {named} has more than one seal, so the edge {_describe(edge)} is refused until "
        "the collision is resolved"
    )
    action = EnvelopeNextAction(
        tool=GUIDE_TOOL,
        reason=f"Ask the user to delete the losing seal's label claim of {named} in git, then repeat the freeze.",
        needs_user=True,
    )
    return _refused(call, reason, [action], collisions)


def _freeze_entries(call: TransitionState) -> tuple[Listing, GateDecision | None]:
    """What the freeze step listed and the decision it is about to write. A freeze edge through no gate, which a
    caller's flow may declare, has neither: the listing is the record's as it reads now and nothing confirms it, so
    any entry, an evidence blocker included, remains (FR-061, FR-064)."""
    assert call.edge is not None and call.record is not None
    if call.edge.gate is None:
        return _listing(call, item_scope(root_path(call.boundary.root), call.record), None), None
    assert call.listing is not None and call.decision is not None
    front = call.decision.front
    return call.listing, front if isinstance(front, GateDecision) else None


def _freeze_action(call: TransitionState, edge: FlowEdge) -> EnvelopeNextAction | GateAction:
    """The next step after a refused freeze: a gated one shows the user the gate view and repeats; an ungated one has
    no step that confirms anything, so the user confirms the entries at a gate first."""
    if edge.gate is not None:
        return _step_call(call, edge, "Show the user the gate view, then repeat the step")
    reason = f"Ask the user to approve the entries the freeze names at a gate, then repeat {_describe(edge)}."
    return EnvelopeNextAction(tool=GUIDE_TOOL, reason=reason, needs_user=True)


def _check_hidden(call: TransitionState) -> FlowResult | None:
    """Refuse a step that would hide a pending VOID the engine can't record, or let an approval it withdrew count
    again (FR-017). Such a VOID stays unwritten; the record the step leaves, with its decision, is derived once
    more: each such gate must still read `void` there, and no gate but the step's own that reads `open` or `void`
    now may read otherwise. One `flow.transition.void_unrecorded` names each gate whose VOID stays pending, and
    nothing is written."""
    if not call.pending or call.decision is None:
        return None
    before = {gate.id: gate for gate in _context_of(call).gates}
    after = {gate.id: gate for gate in _derived_after(call)}
    own = getattr(call.decision.front, "gate", None)
    hidden = [gate.id for gate in call.pending if after[gate.id].state != "void"]
    revived = [
        gate_id
        for gate_id, gate in before.items()
        if gate_id != own and gate.state in _UNPASSED and after[gate_id].state not in _UNPASSED
    ]
    if not hidden and not revived:
        return None
    named = ", ".join(gate.id for gate in call.pending)
    counted = f"; gate {', '.join(revived)} would count an approval it withdrew again" if revived else ""
    reason = f"the pending VOID of gate {named} can't be recorded, and this step would hide it{counted}"
    return _unrecorded(call, reason, call.pending[0])


def _check_unrecorded(call: TransitionState) -> FlowResult | None:
    """Refuse every step through a gate whose pending VOID the engine can't record (FR-017): its provisional step and
    its human step, on any version, and a VOID the user names, which needs the same missing digest. The gate is
    judged by its identity, never by the state the step would leave it in, so a replacement that reads void too
    can't take the place of the VOID no record holds. One `flow.transition.void_unrecorded` names each such gate,
    and nothing is written."""
    assert call.edge is not None
    held = _held(call, call.edge.gate)
    if held is None:
        return None
    reason = (
        f"gate {held.id} holds a pending VOID the engine can't record, so it takes no step on any version, "
        f"and {_describe(call.edge)} is refused"
    )
    return _unrecorded(call, reason, held)


def _unrecorded(call: TransitionState, reason: str, first: DerivedGate) -> FlowResult:
    """The refusal of a step a pending VOID the engine can't record holds: one `flow.transition.void_unrecorded`
    naming each such gate, and the question for the user about `first`."""
    findings = [
        error(
            VOID_UNRECORDED,
            path,
            _VOID_UNRECORDED,
            pointer=at,
            line=line,
            subject=gate.id,
            action=_unrecorded_action(call, gate),
        )
        for gate in call.pending
        for path, at, line in (_withdrawn_location(call, gate),)
    ]
    return _refused(call, reason, [_hold(call, first)], findings)


def _withdrawn_location(call: TransitionState, gate: DerivedGate) -> tuple[str, str | None, int | None]:
    """Where a `flow.transition.void_unrecorded` finding points (FR-041): the file of the decision the gate's pending
    VOID withdraws, at `evidence_sha256` on its front-matter line (`decision_line`), with no line when its file
    doesn't read now; the decisions folder when that decision isn't on the record."""
    withdrawn = _withdrawn(call, gate)
    found = None if withdrawn is None else _record_of(call).decisions.get(withdrawn.id)
    if found is None:
        return documents.DECISIONS_DIR, None, None
    path = documents.decision_path(found.file_name)
    try:
        text = read_text(root_path(call.boundary.root), path)
    except RecordError:
        return path, pointer("evidence_sha256"), None
    return path, pointer("evidence_sha256"), decision_line(text)


# The states of a gate that doesn't stand passed or begun: a VOID leaves its own gate `void` and reopens others.
_UNPASSED = ("open", "void")


def _derived_after(call: TransitionState) -> tuple[DerivedGate, ...]:
    """The gates of the record the call's write would leave: its decision, under the id it would take, and the
    stage it would write."""
    assert call.decision is not None and call.policy is not None
    try:
        key = next_decision_id(root_path(call.boundary.root), {void.id for void in call.voids})
    except RecordError:  # no id is left: the write refuses with the allocator's finding
        return _context_of(call).gates
    record = _with(_record_of(call), _numbered(call.decision, key), _written_stage(call))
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
    return gate_context(inputs, call.cel, call.sealed).gates


def _written_stage(call: TransitionState) -> Stage:
    """The `flow.stage` the call writes: the edge's end for a step that moves the stage, the voided stage for a VOID
    the user names when it is earlier, else the stage of the record the call judged, which its engine VOIDs may
    have moved back."""
    assert call.edge is not None
    stage = _record_of(call).product.flow.stage
    if not call.recorded:
        return call.edge.to
    gate = _gate(call, call.edge.gate or "")
    if _voiding(call) and gate is not None:
        return _earlier(gate.stage, stage)
    return stage
