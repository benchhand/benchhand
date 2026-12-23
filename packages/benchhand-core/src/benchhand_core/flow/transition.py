# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The transition service: the one call that moves the flow (spec 001, FR-008 to FR-013, FR-018; research R7 to R9;
US1). This is the transition core: plain edges, single human gates and their refusals. The obligation and merge
producers, and the next actions of a result, are wired into it by bead `bhn-qgpq`.

`check_transition` is the preflight: it runs every step below but the write, without the lock, and `transition`
runs the same steps before it writes, so the next actions (`next_actions_for`) judge a step by the transition's
own checks and never by a second copy of them. A refusal's own next actions are judged the same way before it gives
them (`_refused`, `vetted_gate_actions`): no result names a step the transition refuses.

`transition(state, to, version, request)` runs a fixed list of step functions over one `TransitionState` (R9). Each
returns None to go on, or the result that ends the call:

1. `_load`: the record, the effective policy and the derived gate states, read once under the project lock. A
   record past the assembly size budget (FR-055) is an error here, before any version is read;
2. `_project_voids`: each pending VOID (FR-017), a failing full check or a MAJOR light-review finding on a gate's
   version, that the engine can record becomes, in the record the call judges, a decision under the id it is to
   be written with, and the stage moves back to the voided stage. Every later step judges the call on that record,
   so the approval listing, the request rules and the gate states are the ones the VOIDs leave. Nothing is
   written yet;
3. `_merge`: the call's `to` and `version` and the request's are one;
4. `_check_order`: every gate behind the stage is closed. A record whose `flow.stage` was edited by hand past an
   unapproved gate isn't prevented (FR-018); the engine reports `flow.stage.unapproved` naming the gate, at the line
   of `flow.stage` (FR-041), and refuses a transition from there before any edge is resolved, that gate's own step
   too. Its next action is the question for the user that names the repair, as no step repairs the stage yet;
5. `_resolve_edge`: the one edge the call takes out of the current stage, or the refusal that names the next
   valid call (FR-010). A call whose `to` is the current stage takes the recorded step of a staged gate instead: the
   edge into the stage that the gate's provisional decision advanced, whose human step is still to come;
6. `_check_unrecorded`: a gate whose pending VOID the engine can't record, as the decision it withdraws holds no
   evidence digest, takes no step at all, on any version: its provisional step, its human step and a VOID the user
   names are refused with `flow.transition.void_unrecorded` naming the gate, by the gate's identity and never by the
   state a step would leave it in. No refusal recommends such a step: its next action asks the user;
7. `_check_storage`: the design freeze edge only: spec 003's freeze precondition (FR-024, FR-037), before the approval and
   the requirements are judged, so no earlier refusal can mask it. While any label of the project collides, the freeze
   is refused with each label's `version.label_collision`; else the version the step names must be sealed with every
   file its manifest cites present: an absent one refuses with `objects.absent` naming the file, whatever the
   approval reader or a requirement would say of it, and any other finding with its own code. A prototype folder
   under `hw/versions/` isn't sealed, so a freeze on it is refused (`version.not_sealed`). Any other edge goes on;
8. `_check_approval`: the gate step the call takes, by the gate's kind (research R9). A single human gate needs the
   user's approval unless the policy says none is needed, when the engine records the decision with channel `auto`
   (FR-009, FR-011). An empty, blank or declined answer records nothing and leaves the gate open (FR-012). The
   decision records the approval scope, every item the record holds with its fingerprint, and an item that can't be
   fingerprinted refuses it (spec 012, FR-024, FR-069). A person's approval names the `listing_sha256` of the gate
   view the user saw, which the call rebuilds from the record as read under the lock: one that is missing or
   differs refuses with `approval.view_stale`, the fresh view in `gate_view` and a replay next action that carries
   the fresh digest. An approval that passes confirms every entry its view listed (FR-064, FR-065, FR-073). On a
   staged gate, an edge out of the stage is its provisional step: it names its version, takes no approval, and the
   engine records the provisional decision itself with channel `auto` once every fast check the step requires
   passed and is current, or finds the one it recorded on that gate and version and records nothing new (FR-014).
   The recorded step is its human step, which opens only on the provisional version once the full check passed
   there (FR-015). Neither step is taken on a version whose full check failed (FR-072). A human step binds a
   snapshot and an evidence digest only of a version spec 003's sealed-version reader accepts: a collided label, or
   one whose manifest or outputs don't verify, is refused with the reader's own code (`version.label_collision`),
   and a staged-only or unsealed label forms no digest, so `approval.evidence_unavailable` refuses it (003 FR-016,
   FR-024). An approval while a file its scope relies on reads otherwise than that version's sealed snapshot holds
   it is refused with `approval.scope_version_mismatch`, naming each path (spec 012, FR-024);
9. `_check_requirements`: the edge's guard and the gate step's requirements hold, or the call is refused. A VOID
   the user names has no step requirements: it withdraws the gate's provisional decision, which needs the user's
   approval and nothing else (FR-017);
10. `_check_freeze`: the design freeze edge only: the freeze check runs after the entries the
   decision of the step confirms, and what remains, an entry the decision doesn't confirm, refuses the call with one
   `approval.unconfirmed` finding each (spec 012, FR-036, FR-061, FR-064). The decision records the current evidence
   digest, which clears an evidence blocker it listed. A freeze edge through no gate, which a caller's flow may
   declare, has no step and no decision: the check runs on the listing of the record as it reads now with nothing
   confirmed, so any entry, an evidence blocker included, refuses it. Any other edge goes on, so the next person's
   gate is never blocked by a stale earlier approval;
11. `_check_hidden`: a pending VOID the engine can't record stays pending; a step on another gate whose decision
    would hide it, or let an approval it withdrew count again, is refused with `flow.transition.void_unrecorded`
    naming its gate;
12. `_write`: the engine's VOIDs, the decision and the stage, through the write boundary, in one record
    transaction that orders each decision with its effect (FR-017, FR-018), so a call the reopened state refuses
    writes nothing, the VOIDs included. A plain edge needs no approval and writes no decision (FR-009), and a
    staged gate's human step leaves the stage where its provisional step moved it. A VOID the user names writes
    its decision and moves the stage back to the voided stage when it is later; it withdraws the decision the
    gate's active state rests on, and one that names another version is refused with
    `flow.transition.void_not_active`. When spec 013's latest comparison proposes a `recheck_from` earlier than the
    recorded one, the same transaction lowers `flow.recheck_from` and writes the design decision that records it,
    before the step's own decision; an equal or later proposal writes nothing (spec 013, FR-043; lead ruling 12-18).

A pending VOID takes effect for the call as soon as the record is read (FR-017): the gate reads `void` and the
stage reads as the voided stage, when that is earlier than `flow.stage`. Every step judges the call against that
stage, a refusal reports it, and a refusal's first next action is the reopened gate's first step. A gate step over
a stage of spec 013's incomplete recheck window is refused with `flow.transition.recheck_incomplete` (FR-070,
FR-076).

A refused call has status `refused`, a reason and at least one next action, and writes nothing: the stage stays. A
call the engine can't judge, an unreadable record or policy or a failed write, has status `error` and its findings.

What this call leaves to later beads, refusing each fail closed rather than guessing:

- STUB(bhn-9fbb): the release step: a request with a `decision` other than a VOID the user names on a staged
  gate's recorded step is refused, on a plain edge too, so a declined request never moves the stage.
- A gate decision carries the evidence digest of the built version it names (spec 012, FR-032, FR-068), so an
  approval with no built version is refused; spec 007 gives no digest of a call with none.
"""

from __future__ import annotations

import dataclasses
from collections.abc import Mapping

from benchhand_contracts import Finding
from benchhand_contracts.models.envelope.envelope_schema import EnvelopeNextAction, EnvelopeStatus
from benchhand_contracts.models.flow.flow_schema import TransitionRequest
from benchhand_contracts.models.record.common_schema import Stage

from benchhand_core.flow.activation import GateContext
from benchhand_core.flow.boundary import JournalRefusedError, WriteOutcome
from benchhand_core.flow.decision_request import GUIDE_TOOL
from benchhand_core.flow.files import FlowFileError, root_path
from benchhand_core.flow.findings import REFRESH_FAILED
from benchhand_core.flow.gates import STAGES, DerivedGate
from benchhand_core.flow.items import Membership
from benchhand_core.flow.next_actions import (
    GateAction,
    ItemAction,
    Preflight,
    item_next_actions,
    next_actions,
    stage_findings,
    unapproved_edges,
    with_escalations,
)
from benchhand_core.flow.recheck_threshold import Lowered, lowered_threshold
from benchhand_core.flow.snapshot import sealed_record
from benchhand_core.flow.transition_approval import (  # noqa: F401 - re-exported after the split
    _NOT_UPGRADED,
    _check_approval,
)
from benchhand_core.flow.transition_checks import (  # noqa: F401 - re-exported after the split
    _check_freeze,
    _check_hidden,
    _check_requirements,
    _check_storage,
    _check_unrecorded,
    _written_stage,
)
from benchhand_core.flow.transition_edges import (  # noqa: F401 - re-exported after the split
    _check_destination,
    _check_order,
    _resolve_edge,
)
from benchhand_core.flow.transition_load import (  # noqa: F401 - re-exported after the split
    _load,
    _merge,
    _outgoing,
    _project_voids,
)
from benchhand_core.flow.transition_state import (  # noqa: F401 - re-exported after the split
    _FREEZE_EDGE,
    _NO_DIGEST,
    _RECORDED_STATES,
    _SETTLED_STATES,
    PRODUCT,
    FlowResult,
    TransitionState,
    _asks,
    _bare_context,
    _context_of,
    _describe,
    _earlier,
    _failed,
    _gate,
    _gate_decisions,
    _held,
    _history_of,
    _hold,
    _labels,
    _listing,
    _numbered,
    _own_on,
    _profile_of,
    _record_of,
    _refused,
    _requested,
    _stage,
    _step_call,
    _unrecorded_action,
    _voiding,
    _with,
    _withdrawing,
    _withdrawn,
)
from benchhand_core.record import documents
from benchhand_core.record.errors import RecordTooLargeError
from benchhand_core.record.finding import error
from benchhand_core.record.formats import ordered_like, render_yaml
from benchhand_core.record.model import Decision, Record, as_json

__all__ = [
    "GUIDE_TOOL",
    "FlowResult",
    "TransitionState",
    "check_transition",
    "derived_gates_for",
    "item_next_actions_for",
    "next_actions_for",
    "stage_findings",
    "transition",
    "unapproved_edges",
]


_REFRESH_FAILED = "the selection refresh stopped after the advance was committed; the advance stands"
_REFRESH_ACTION = "Run the selection refresh again; the next advance runs it too."


# --- results ------------------------------------------------------------------------------------------------


# --- the steps ----------------------------------------------------------------------------------------------


def _moved_product(call: TransitionState, stage: Stage, lowered: Lowered | None = None) -> str:
    """The new text of product.yaml: the stage moved to `stage` and, with `lowered`, `recheck_from` lowered to its
    threshold, every other value and its order as it was."""
    assert call.record is not None
    before = as_json(call.record.product)
    after = as_json(call.record.product)
    after["flow"]["stage"] = stage.value
    if lowered is not None:
        after["flow"]["recheck_from"] = lowered.recheck_from.value
    return render_yaml(ordered_like(after, before))


def _write(call: TransitionState) -> FlowResult | None:
    """Write the engine's VOIDs, the call's decision, if the step has one, and the stage, in one record transaction
    (FR-017, FR-018): the decision is there whenever the stage has moved, and a VOID is there whenever the step
    judged on it is. A plain edge, and a replayed provisional step on an edge out of the stage, write the stage
    alone. A recorded step moves no stage: its human step writes its decision alone, and its replay writes nothing
    and gives the recorded decision's id (spec 012, FR-023); the VOIDs, and the stage they move back, are written
    either way. A lowered recheck threshold is written with its decision, after the VOIDs and before the call's own
    decision, whatever else the call writes (`_lowered`)."""
    assert call.session is not None and call.edge is not None
    lowered = _lowered(call)
    if call.recorded and call.decision is None and not call.voids and lowered is None:
        return FlowResult(EnvelopeStatus.ok, _stage(call), decision_id=call.found)
    stage = _written_stage(call)
    moves = stage != call.read_stage or lowered is not None
    effects = {PRODUCT: _moved_product(call, stage, lowered)} if moves else {}
    own = () if call.decision is None else (call.decision,)
    written = _committed(call, effects, (*(() if lowered is None else (lowered.decision,)), *own))
    if written.findings:
        return _failed(call, written.findings)
    moved = not call.recorded
    decision_id = (written.decision_id if own else None) or call.found
    voided = tuple(void.id for void in call.voids)
    return FlowResult(
        EnvelopeStatus.ok, _own_stage(call), decision_id=decision_id, advanced=moved, voided=voided
    )


def _committed(
    call: TransitionState, effects: Mapping[str, str], unnumbered: tuple[Decision, ...]
) -> WriteOutcome:
    """Commit the call's VOIDs, then its ``unnumbered`` decisions, with ``effects``, in one record transaction."""
    assert call.session is not None
    if not (call.voids or unnumbered):
        return call.session.commit_effects(effects)
    expected = (*(void.id for void in call.voids), *(None for _ in unnumbered))
    return call.session.commit_ordered((*call.voids, *unnumbered), effects, expected)


def _lowered(call: TransitionState) -> Lowered | None:
    """The recheck threshold the call lowers, with its decision: the `proposed_recheck_from` of spec 013's latest
    comparison when it is earlier than the recorded `flow.recheck_from`, else None (FR-043)."""
    assert call.record is not None
    return lowered_threshold(call.facts.change_impact(), call.record.product.flow.recheck_from, call.today)


def _own_stage(call: TransitionState) -> Stage:
    """The stage the call leaves the project at: the edge's end for a step that moves the stage, the voided stage
    for a VOID the user names, else the stage it stood at."""
    assert call.edge is not None and call.record is not None
    if not call.recorded:
        return call.edge.to
    gate = _gate(call, call.edge.gate or "")
    if (
        _voiding(call)
        and gate is not None
        and STAGES.index(gate.stage) < STAGES.index(call.record.product.flow.stage)
    ):
        return gate.stage
    return _stage(call) or call.record.product.flow.stage


# Every step the call runs before it writes: the preflight `check_transition` runs, and `transition` runs first.
_PREFLIGHT = (
    _load,
    _project_voids,
    _merge,
    _check_order,
    _resolve_edge,
    _check_unrecorded,
    _check_destination,
    _check_storage,
    _check_approval,
    _check_requirements,
    _check_freeze,
    _check_hidden,
)


def _preflight(call: TransitionState) -> FlowResult | None:
    """Run every step before the write: None when the call is to write its step, else the result that ends it."""
    for step in _PREFLIGHT:
        result = step(call)
        if result is not None:
            return result
    return None


def _run(call: TransitionState) -> FlowResult:
    """The call: the preflight, then the write of the step it allows."""
    result = _preflight(call) or _write(call)
    assert result is not None, "the write gives the call's result"
    return result


def _fresh(
    state: TransitionState,
    to: Stage | None,
    version: str | None,
    request: TransitionRequest | None,
    vetting: bool = False,
) -> TransitionState:
    """A fresh copy of `state` for one call: the caller's fields, the call's `to`, `version` and `request`, and
    nothing derived yet. With `vetting`, it is the preflight that judges the next actions of `state`'s refusal: its
    own refusals give theirs unjudged, and it keeps the open profile findings `state` read, so one public call runs
    the profile check once."""
    return dataclasses.replace(
        state,
        to=to,
        version=version,
        request=request or TransitionRequest(),
        session=None,
        record=None,
        policy=None,
        context=None,
        profile=state.profile if vetting else None,
        sealed={},
        edge=None,
        edge_index=0,
        step="human",
        recorded=False,
        found=None,
        decision=None,
        listing=None,
        pending=(),
        reopened=None,
        voids=(),
        read_stage=None,
        reopening=(),
        notes=(),
        vet=not vetting,
    )


def _asked(call: TransitionState, result: FlowResult) -> FlowResult:
    """`result` with the owner's question for each finding of the call's version that goes to chat, the ones its
    `_load` derived, after its own next actions and each with no gate and its version (`with_escalations`; FR-040,
    FR-070): a refusal and a write alike. An error, or a call whose record didn't read, lists none."""
    if result.status is EnvelopeStatus.error or call.context is None:
        return result
    given = zip(result.next_actions, result.origins, result.bindings, strict=True)
    own = tuple(GateAction(action, gate, version) for action, gate, version in given)
    actions = with_escalations(own, call.context, _requested(call))
    if len(actions) == len(own):
        return result
    return dataclasses.replace(
        result,
        next_actions=tuple(found.action for found in actions),
        origins=tuple(found.gate for found in actions),
        bindings=tuple(found.version for found in actions),
    )


def _noticed(call: TransitionState, result: FlowResult) -> tuple[Finding, ...]:
    """The engine's information notice of each row out of scope on the call's version, or on every version the call
    read when it names none (`_scope_notices`; FR-020, FR-021): they come last in a result, after its findings and
    any refresh's. An error, or a call whose record didn't read, has none."""
    if result.status is EnvelopeStatus.error or call.context is None:
        return ()
    return _scope_notices(call.context, _requested(call))


def _with_notices(result: FlowResult, notices: tuple[Finding, ...]) -> FlowResult:
    return dataclasses.replace(result, findings=(*result.findings, *notices)) if notices else result


def _scope_notices(context: GateContext, version: str | None) -> tuple[Finding, ...]:
    """The engine's information notices of the rows out of scope on `version`, or on every version `context` read
    when it names none, in the order the call read them (`GateContext.scoped`)."""
    labels = list(context.scoped) if version is None else [version]
    return tuple(notice for label in labels for notice in context.scoped.get(label, ()))


def _file_failure(failure: FlowFileError | RecordTooLargeError) -> FlowResult:
    found = (failure.finding(),) if isinstance(failure, FlowFileError) else tuple(failure.findings())
    return FlowResult(EnvelopeStatus.error, None, findings=found)


def _once(
    state: TransitionState, to: Stage | None, version: str | None, request: TransitionRequest | None
) -> tuple[FlowResult, tuple[Finding, ...]]:
    """One run of the steps on a fresh copy of `state`, under the project lock, and the call's scope notices, which
    the caller puts after the result's findings (`_noticed`). A lock wait that runs out, or a record journal that
    can't settle, is the result with status `error`, before any file is read."""
    call = _fresh(state, to, version, request)
    try:
        with call.boundary.write([PRODUCT]) as session:
            call.session = session
            result = _asked(call, _run(call))
            findings = (*call.notes, *result.findings)
            result = dataclasses.replace(result, findings=findings, records=session.state.records)
            return result, _noticed(call, result)
    except JournalRefusedError as refusal:
        return FlowResult(EnvelopeStatus.error, None, findings=tuple(refusal.findings())), ()
    except (FlowFileError, RecordTooLargeError) as failure:
        return _file_failure(failure), ()


def check_transition(
    state: TransitionState,
    to: Stage | None = None,
    version: str | None = None,
    request: TransitionRequest | None = None,
) -> FlowResult | None:
    """The transition's preflight: every check `transition` runs before it writes, on the same call, in the same
    order, and nothing written. None when `transition` would take the call as asked and write its step (or find
    the provisional decision it recorded), else the result it would give: a refusal with its reason, findings and
    next actions (after them, the owner's question for each finding of the version it names, as `transition`
    gives it: `_asked`), an error, or the result of a repeat that writes nothing. It reads the project without
    the lock, so it is advice: `transition` judges the call again under the lock."""
    return _check(state, to, version, request)


def _check(
    state: TransitionState,
    to: Stage | None,
    version: str | None,
    request: TransitionRequest | None,
    vetting: bool = False,
) -> FlowResult | None:
    call = _fresh(state, to, version, request, vetting)
    try:
        result = _preflight(call)
        if result is None or vetting:
            return result
        return _with_notices(_asked(call, result), _noticed(call, result))
    except (FlowFileError, RecordTooLargeError) as failure:
        return _file_failure(failure)


def _bare_preflight(state: TransitionState) -> Preflight:
    """`check_transition` on the project `state` names, whose refusals give their next actions unjudged: the
    preflight that judges a refusal's next actions, or the gate state's steps, never judges its own. It judges
    them on the open profile findings `state` read, when it read them: one public call runs the profile check
    once."""

    def preflight(
        to: Stage | None, version: str | None, request: TransitionRequest | None = None
    ) -> FlowResult | None:
        return _check(state, to, version, request, vetting=True)

    return preflight


def _loaded_context(state: TransitionState, version: str | None) -> GateContext | None:
    """The gate state of the project `state` names, read as a call on `version` reads it; None when the record
    doesn't read."""
    call = _fresh(state, None, version, None)
    try:
        failed = _load(call)
    except (FlowFileError, RecordTooLargeError):
        return None
    return _context_of(call) if failed is None else None


def _membership(state: TransitionState, record: Record) -> Membership:
    """Where the items of the project `state` names are read (`items.Membership`): `record`, read now, and each
    version's verified record snapshot, each read once."""
    root = root_path(state.boundary.root)
    read: dict[str, Record | None] = {}

    def snapshot(label: str) -> Record | None:
        if label not in read:
            read[label] = sealed_record(root, record, label, legacy_record=state.legacy_record)
        return read[label]

    return Membership(record, snapshot)


def derived_gates_for(state: TransitionState, version: str | None = None) -> tuple[DerivedGate, ...]:
    """Every gate of the project `state` names, in flow order, as a call on `version` reads it: pending VOIDs
    applied (FR-017), each with the record items it concerns (`DerivedGate.items`): a gate on a recorded version
    those of that version's verified snapshot, any other those of the record now (`items.Membership`). Nothing when
    the record doesn't read."""
    context = _loaded_context(state, version)
    if context is None:
        return ()
    membership = _membership(state, context.record)
    return tuple(
        dataclasses.replace(gate, items=membership.items(gate.stage, gate.version)) for gate in context.gates
    )


def next_actions_for(state: TransitionState, version: str | None = None) -> tuple[EnvelopeNextAction, ...]:
    """The next actions of the project `state` names for a result on `version` (FR-038 to FR-040): its gate state,
    read as a call on `version` reads it, and each step judged by `check_transition`. Nothing when the record
    doesn't read, as a call would fail there too."""
    context = _loaded_context(state, version)
    return () if context is None else next_actions(context, version, _bare_preflight(state))


def item_next_actions_for(state: TransitionState, version: str | None = None) -> tuple[ItemAction, ...]:
    """`next_actions_for`'s calls, in its order, each with the record item it concerns, or None when it concerns
    the project as a whole (`next_actions.item_next_actions`; spec 008, FR-016, SC-006). Nothing when the record
    doesn't read."""
    context = _loaded_context(state, version)
    if context is None:
        return ()
    return item_next_actions(context, version, _bare_preflight(state), _membership(state, context.record))


def transition(
    state: TransitionState,
    to: Stage | None = None,
    version: str | None = None,
    request: TransitionRequest | None = None,
) -> FlowResult:
    """The one call that moves the flow (FR-008): from the project's current stage along the edge `to` names, or the
    only edge there is, with the approval `request` carries when the edge's gate needs one. The project is read and
    written under the write boundary's lock. The call is judged on the record its pending VOIDs leave, and a call
    that every step allows writes those VOIDs and its own step in one record transaction (FR-017). Its result, a
    refusal or a write, lists the owner's question for each finding of `version` that goes to chat after its own
    next actions (`_asked`; FR-040, FR-070), then the engine's out-of-scope notices, after the findings of a
    selection refresh too (`_noticed`)."""
    result, notices = _once(state, to, version, request)
    return _with_notices(_refreshed(state, result), notices)


def _refreshed(state: TransitionState, result: FlowResult) -> FlowResult:
    """`result`, with the findings of the selection refresh a committed advance triggers (spec 013, FR-055). The
    refresh runs after the advance's record transaction is done, so the advance stays committed whatever it does:
    one that raises gives its error finding beside the committed result."""
    if state.refresh is None or not result.advanced:
        return result
    try:
        plan = state.refresh()
    except Exception:  # noqa: BLE001 - whatever the refresh raises, the committed advance is not undone
        failed = error(
            REFRESH_FAILED, documents.manufacturing("selection").path, _REFRESH_FAILED, action=_REFRESH_ACTION
        )
        return dataclasses.replace(result, findings=(*result.findings, failed))
    return dataclasses.replace(result, findings=(*result.findings, *plan.findings), refresh=plan.kind.value)
