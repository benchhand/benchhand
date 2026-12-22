# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The request rules of the decision writer (spec 012, B2; bead `bhn-pah5n`): FR-009, FR-010, FR-044, FR-047 and
FR-062.

`decision_for_request` turns one `TransitionRequest` into the version 3 gate decision that `FlowDecisionWriter`
renders, or refuses it with a `GateDecisionError` that carries one finding and the `flow.transition` calls that fix
it (`next_actions`). It reads no file and writes none, so a refusal leaves `design/decisions/` as it was. The
caller, spec 001's transition service, gives it the loaded flow, the effective policy, the current stage, the
record's gate decisions and the evidence digest; this module never reads them from the request.

The decision it gives is one of:

- an approval of a gate's human step. The gate needs the user's approval unless the resolved requirement for the
  gate says none (`EffectivePolicy.needs_approval`: a policy that loaded, and the step is agent-owned or its mode
  is `auto`). Then the decision carries the request's approval, channel `chat` or `app`, `by` and the quote, and a
  request without one is refused with `decision.approval_missing`. When none is needed the engine records channel
  `auto`, takes no approval from the request and cites the profile or the mode in `approval.by`. A gate the policy
  doesn't hold, no policy and a missing policy file need the approval (fail closed);
- a VOID the user names. It always carries the request's approval and cites, in `supersedes`, the provisional
  decision it withdraws, found by gate and version. A VOID with no provisional left to withdraw is refused with
  `decision.void_unmatched`. `engine_void` is the engine's own VOID, which carries no approval;
- the release step. A request with `to: release` at stage `release` is the edgeless release gate: it takes no edge
  selection and records no transition.

`provisional_for_request` is the provisional step of a staged gate (AP-4; FR-020 to FR-023, FR-070): the engine's
own decision, with channel `auto`, on a `version` whose required fast checks (`version.provisional_checks`) each
passed and are current. A repeat returns the recorded decision and gives nothing to write. Its target resolves as
FR-062 says: a step recorded on the version first, then a staged gate's edge that leaves the current stage.

An approval of a gate's human step also carries three fields the engine fills from the context, never from the
request (FR-004, FR-051):

- `relaxation`, the decision that set the gate's mode, when that mode is not `ask` and the gate's human step asks,
  on either approval path. A mode that cites no decision leaves it absent; none is invented.
- `evidence`, the result files the gate decided on (`RequestContext.evidence`), the full-check packet among them,
  written unchanged.
- `accepts_intervals`, when the full check left unproved between-sample intervals (`IntervalFacts.left`): the
  highest-numbered decision of `IntervalFacts.acceptances` on the request's own version (FR-011). An acceptance on
  an earlier version never qualifies. With none on the version the field stays absent, which fails closed: the
  gate's rule then refuses the step.

The target of an approval or a VOID resolves in this order (FR-062): a recorded step first, the provisional
decisions of the request's `version` that no later decision of the gate settles (a VOID withdraws it, and an
approval completes it), and only then the declared edges that leave the current stage. A request whose `to` is the
recorded transition's `to` resolves to that recorded step, also after the stage has moved on; a VOID only ever
resolves to a recorded step. A recorded step whose gate, `from` and `to` the loaded flow no longer declares as an
edge is refused with `decision.transition_undeclared`, an approval and a VOID alike (FR-016). `to` may be omitted when one step is left. With more than one, the request is refused
with `decision.target_ambiguous`, with one `next_actions` entry per candidate stage. A `to` that names no recorded
step and no edge is refused with `decision.transition_undeclared`. An edge that passes through no gate has no
decision to record, so a request that resolves to it is refused the same way.

An approval of a gate's human step and the release step also record `scope`, the approval scope the caller gives
(`RequestContext.scope`, from `approval_scope.item_scope`): every item of the nine approved-item kinds the record
holds, each with its fingerprint; the request names none (FR-024). An empty scope is recorded as `scope` with no
items (FR-057). While an item can't be fingerprinted, or when the caller gives no scope, the approval is refused
with `approval.scope_incomplete`, naming each item, and nothing is written (FR-069). A VOID and the provisional
step record no scope.

An approval of a gate's human step or the release step that needs the user's approval also carries the digest of
the gate view the user saw (`listing_sha256`, FR-065). The view is built from `RequestContext.listing`, the listing
of the record as read inside the lock span, joined to the gate, the resolved transition and the version
(`view_for_request`); a request without the digest, or with one that differs, is refused with
`approval.view_stale`, writing nothing, with the fresh view and a replay call that carries its digest (FR-073). A
caller that gives no listing is refused the same way (fail closed). An approval confirms every entry its view
lists (FR-064): the decision's scope names each changed item's baseline in `reapproves`, `removes` lists each
removal and `confirms` each migrated decision; a decision through channel `auto` confirms nothing and is no
baseline.

A person's approval becomes the baseline of each item its scope records, and a later diff of the item reads that
decision's version (FR-066), so the scope and the version's sealed record snapshot must agree. An approval, a
person's or an auto one, while a file its scope relies on reads otherwise than the version's snapshot holds it
(`RequestContext.mismatched`, `snapshot.mismatched_paths`) is refused with `approval.scope_version_mismatch`, naming
each such path and writing nothing (FR-024): the named version doesn't hold the record as it reads now, so the user
builds a new version and approves that one. The refusal comes after the scope and view checks; an approval whose
scope is also incomplete is refused with `approval.scope_incomplete` first, its item findings, and then these
findings, so a sealed file deleted since keeps both (FR-069, FR-024).

An approval that reaches the writer, an approval, a user VOID or the release step alike, is checked before anything
is rendered. A channel that is not `app` or `chat` is refused with `decision.request_channel` (`auto` is only the
engine's, and `form` is not used), and a `by` or `quote` empty after `strip()` with `decision.request_blank`. Spec
011's validation refuses the same requests with `chain.validation.argument_invalid`; these refusals hold for a
caller that reaches the writer without it (FR-002, FR-072).
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from typing import Any

from benchhand_contracts.models.envelope.envelope_schema import EnvelopeNextAction
from benchhand_contracts.models.flow.activation_schema import Kind, VersionFacts
from benchhand_contracts.models.flow.flow_schema import (
    ApprovalScope,
    GateTransition,
    GateView,
    TransitionRequest,
)
from benchhand_contracts.models.record.common_schema import Outcome, Stage
from benchhand_contracts.models.record.decision_schema import Approval, Channel, GateDecision, Status
from benchhand_contracts.models.record.policy_schema import Mode

from benchhand_core.flow.approval_scope import SCOPE_ACTION, ItemScope, unreadable_finding
from benchhand_core.flow.decision_writer import RELEASE, GateDecisionError
from benchhand_core.flow.decisions import slug_of
from benchhand_core.flow.findings import TRANSITION_TARGET_AMBIGUOUS
from benchhand_core.flow.listing import Listing
from benchhand_core.flow.policy import EffectivePolicy
from benchhand_core.flow.snapshot import Mismatch
from benchhand_core.gateflow.definition import Flow
from benchhand_core.record import documents
from benchhand_core.record.finding import Finding, error
from benchhand_core.record.model import Decision

TRANSITION_TOOL = "flow.transition"
GUIDE_TOOL = "flow.guide"

_APPROVAL_MISSING = "the gate's human step needs the user's approval, and the request carries none"
_VOID_APPROVAL_MISSING = "a VOID the user names needs the user's approval, and the request carries none"
_APPROVAL_ACTION = "Ask the user, then repeat the call with their approval: channel chat or app, who decided and their words."
_VOID_UNMATCHED = "the version has no provisional decision left for the VOID to withdraw"
_VOID_UNMATCHED_ACTION = (
    "Name a version, and a stage `to` when needed, that a provisional decision still holds."
)
_TARGET_AMBIGUOUS = "more than one step could take this request, so it needs `to`"
_TARGET_AMBIGUOUS_ACTION = "Repeat the call with `to` naming one of the candidate stages."
_UNDECLARED = "the flow declares no recorded step or edge from the current stage to this target"
_UNDECLARED_ACTION = (
    "Repeat the call with a `to` that a recorded step or an edge from the current stage names."
)
_CHANNEL = "the approval's channel is not a human one: only `app` or `chat` records a person's approval"
_CHANNEL_ACTION = "Repeat the call with the user's approval through channel app or chat."
_BLANK = "the approval's `by` and `quote` must each hold a character that is not whitespace"
_BLANK_ACTION = "Ask the user, then repeat the call with who decided and their words."
_VIEW_STALE = (
    "the gate view the request names isn't the view of the record as it reads now, or the request names none"
)
_VIEW_UNKNOWN = (
    "the gate view of the approval can't be built, because the call gives no listing or no version"
)
_VIEW_ACTION = (
    "Show the user the fresh gate view, then repeat the call with its listing_sha256 and the user's approval; "
    "nothing was written."
)
_MISMATCH = (
    "the approval's version doesn't hold the record as it reads now: its sealed record snapshot holds otherwise, or "
    "not at all, a file the approval's scope relies on, and each such file has its own finding at its path"
)
_MISMATCH_PATH = (
    "the sealed record snapshot of the approval's version holds this file otherwise or not at all, and the "
    "approval's scope relies on it"
)
_RESEAL_PATH = (
    "the approval's version was sealed by the prototype under hw/, whose record snapshot holds no copy of this "
    "file a record document cites, so it can't prove the file the approval's scope relies on: the record needs a "
    "new version, sealed with the file"
)
_MISMATCH_ACTION = (
    "Build a new version of the record as it reads now, show the user its gate view, then repeat the call naming "
    "that version; nothing was written."
)
_HUMAN_CHANNELS = frozenset({"app", "chat"})
_SCOPE_UNKNOWN = "the approval scope was not computed, so the approval can't record the items it covers"
_SCOPE_INCOMPLETE = "the approval can't fingerprint every item it covers; each item that can't be fingerprinted has its own finding"
_REMOVED_ACTION = "Change the flow back to declare the edge, or record a new step on an edge it declares."
_NO_GATE = "the edge passes through no gate, so no decision records it"
_NO_GATE_ACTION = "Repeat the call with a `to` whose edge passes through a gate."
_SOURCE_PROFILE = "the flow profile marks the step agent-owned"
_SOURCE_MODE = "the policy mode of the gate is auto"

CHECKS_TOOL = "checks.run"
"""The tool a refused provisional step names, once for each fast check to run (FR-021)."""

_PROVISIONAL_APPROVAL = "the provisional step is the engine's own, so it takes no approval"
_PROVISIONAL_APPROVAL_ACTION = (
    "Repeat the call without `approval`; the user approves at the gate's human step."
)
_PROVISIONAL_VERSION = "the provisional step decides on one built version, and the request names none"
_PROVISIONAL_VERSION_ACTION = "Repeat the call with the `version` whose fast checks passed."
_CHECKS_UNKNOWN = "the fast checks the provisional step requires on this version are not derived"
_CHECKS_UNKNOWN_ACTION = (
    "Nothing was written; the step stays refused until the version's required checks are derived."
)
_CHECK_TO_RUN = "a fast check the provisional step requires has no passing, current result on the version"
_EVIDENCE_UNKNOWN = "the required fast checks passed, but the call names no result file they rest on to cite"
_EVIDENCE_UNKNOWN_ACTION = (
    "Nothing was written; repeat the call once the version's check result files are known."
)
_CHECK_ACTION = "Run each named fast check on the version with checks.run, then repeat the call."
_VOIDED_ACTION = "Build a new version and record its provisional step: the VOID withdraws this version's."
_PROVISIONAL_AMBIGUOUS = (
    "more than one provisional step could take this request, one of them recorded, so it needs `to`"
)
_PROVISIONAL_AMBIGUOUS_ACTION = "Repeat the call with `to` naming the stage of one of the candidate edges."
_SOURCE_PROVISIONAL = "the engine's provisional step: every fast check it requires passed and is current"


@dataclass(frozen=True)
class IntervalAcceptance:
    """A decision of the record that accepts the unproved between-sample intervals of its `version`'s full check."""

    id: str
    version: str


@dataclass(frozen=True)
class IntervalFacts:
    """What the full check left of the between-sample intervals: whether any is unproved (`left`), and the record's
    decisions that accept them, each on its version. The writer cites only one on the decided version (FR-011)."""

    left: bool
    acceptances: Sequence[IntervalAcceptance] = ()


@dataclass(frozen=True)
class RequestContext:
    """What the request rules read, from the engine and the record: the loaded flow, the effective policy (None when
    it didn't load), the current stage, the record's gate decisions, the evidence assessment's digest, and the
    decision's date as `YYYY-MM-DD`. `evidence` holds the project paths of the result files the gate decided on,
    the full-check packet among them, which an approval carries unchanged. `intervals` is None when the caller has
    no interval facts, which cites no acceptance (fail closed). `version` holds the facts of the request's sealed
    version that the provisional step reads (`activation.sealed_version`); None, as for a version not built, leaves
    its required fast checks unknown (fail closed). `scope` holds the items an approval covers (`item_scope`); None,
    as for a caller that computed none, refuses every approval (fail closed). `listing` holds what a human gate
    lists, read from the record as the call reads it; None refuses every approval of a human step the same way.
    `mismatched` holds each file `scope` relies on that the record snapshot of the request's version holds
    otherwise or not at all (`snapshot.mismatched_paths`), which refuses an approval. It is empty for a version with no
    sealed snapshot that reads and checks: the version's evidence digest is then the transition's to refuse, and
    the gate view shows the version's items by fingerprint only. `pending` holds the ids of the VOIDs among
    `decisions` that the caller judges on but hasn't written: a refusal never cites one as a record (FR-017).

    STUB(bhn-mol-g7o.20): `intervals` is None while the full check's sweep isn't assessed (`activation.interval_facts`)."""

    flow: Flow
    policy: EffectivePolicy | None
    stage: Stage
    decisions: Sequence[GateDecision]
    evidence_sha256: str
    date: str
    evidence: Sequence[str] = ()
    intervals: IntervalFacts | None = None
    version: VersionFacts | None = None
    scope: ItemScope | None = None
    listing: Listing | None = None
    mismatched: Sequence[Mismatch] = ()
    pending: frozenset[str] = frozenset()


@dataclass(frozen=True)
class _Step:
    """A gate step a request can resolve to: the gate, the edge it is on and, for a recorded step, its provisional."""

    gate: str | None
    transition: GateTransition
    provisional: GateDecision | None = None


def _number(decision: GateDecision) -> int:
    return int(decision.id.removeprefix("DR-"))


def _refuse(
    code: str, message: str, pointer: str, action: str, next_actions: Sequence[EnvelopeNextAction] = ()
) -> GateDecisionError:
    finding = error(code, documents.DECISIONS_DIR, message, pointer=pointer, action=action)
    return GateDecisionError(finding, next_actions)


def _call(arguments: dict[str, Any], reason: str, *, needs_user: bool) -> EnvelopeNextAction:
    return EnvelopeNextAction(tool=TRANSITION_TOOL, arguments=arguments, reason=reason, needs_user=needs_user)


def _arguments(request: TransitionRequest, step: _Step | None = None) -> dict[str, Any]:
    """The arguments of the call that repeats `request` but for its approval: the target the record gives, and the
    version, the decision marker (VOID or the release marker) and the listing digest the request carried."""
    arguments: dict[str, Any] = {}
    to = step.transition.to if step is not None else request.to
    if to is not None:
        arguments["to"] = to.value
    if request.version is not None:
        arguments["version"] = request.version
    if request.decision is not None:
        arguments["decision"] = (
            request.decision if request.decision == "void" else request.decision.model_dump()
        )
    if request.listing_sha256 is not None:
        arguments["listing_sha256"] = request.listing_sha256
    return arguments


def _approval_missing(
    request: TransitionRequest, step: _Step | None, message: str, view: GateView | None = None
) -> GateDecisionError:
    """The refusal of an approval that is missing. With the gate `view` of the step, the replay call carries its
    `listing_sha256`, and the refusal carries the view, for the caller to show (FR-073)."""
    reason = "The user's approval is missing: ask the user, then repeat the call with it."
    arguments = _arguments(request, step)
    if view is not None:
        arguments["listing_sha256"] = view.listing_sha256
    call = _call(arguments, reason, needs_user=True)
    finding = error(
        "decision.approval_missing",
        documents.DECISIONS_DIR,
        message,
        pointer="/approval",
        action=_APPROVAL_ACTION,
    )
    return GateDecisionError(finding, (call,), gate_view=view)


def _request_channel() -> GateDecisionError:
    return _refuse("decision.request_channel", _CHANNEL, "/approval/channel", _CHANNEL_ACTION)


def _request_blank(field: str) -> GateDecisionError:
    return _refuse("decision.request_blank", _BLANK, f"/approval/{field}", _BLANK_ACTION)


def _void_unmatched() -> GateDecisionError:
    return _refuse("decision.void_unmatched", _VOID_UNMATCHED, "/version", _VOID_UNMATCHED_ACTION)


def _undeclared(message: str, action: str) -> GateDecisionError:
    return _refuse("decision.transition_undeclared", message, "/to", action)


def _ambiguous(
    request: TransitionRequest, steps: Sequence[_Step], context: RequestContext
) -> GateDecisionError:
    calls = [
        _call(
            _arguments(request) | {"to": step.transition.to.value},
            f"The step to {step.transition.to.value} is a candidate; name it with `to`.",
            needs_user=_asks(context, step, request),
        )
        for step in steps
    ]
    return _refuse("decision.target_ambiguous", _TARGET_AMBIGUOUS, "/to", _TARGET_AMBIGUOUS_ACTION, calls)


def _asks(context: RequestContext, step: _Step, request: TransitionRequest) -> bool:
    if request.decision == "void" or step.gate is None:
        return True
    return _needs_approval(context, step.gate)


def _needs_approval(context: RequestContext, gate: str) -> bool:
    return True if context.policy is None else context.policy.needs_approval(gate)


# --- the target (FR-062) -------------------------------------------------------------------------------------


def _settled(decisions: Sequence[GateDecision], provisional: GateDecision, settling: set[Status]) -> bool:
    return any(
        later.gate == provisional.gate
        and later.version == provisional.version
        and later.status in settling
        and _number(later) > _number(provisional)
        for later in decisions
    )


def _recorded(context: RequestContext, version: str | None, settling: set[Status]) -> list[_Step]:
    """The provisional decisions of `version` that a decision of `settling` status doesn't settle, as steps."""
    if version is None:
        return []
    return [
        _Step(decision.gate, decision.transition, decision)
        for decision in sorted(context.decisions, key=_number)
        if decision.status is Status.provisional
        and decision.version == version
        and decision.transition is not None
        and not _settled(context.decisions, decision, settling)
    ]


def _edges(context: RequestContext, recorded: Sequence[_Step]) -> list[_Step]:
    """The edges that leave the current stage, apart from those a recorded step already is."""
    known = {(step.transition.from_, step.transition.to) for step in recorded}
    steps = [
        _Step(edge.gate, GateTransition(from_=edge.from_, to=edge.to))
        for edge in context.flow.edges
        if edge.from_ == context.stage
    ]
    return [step for step in steps if (step.transition.from_, step.transition.to) not in known]


def _pick(request: TransitionRequest, pools: Sequence[Sequence[_Step]], context: RequestContext) -> _Step:
    """The one step the first pool with a match gives; `to`, when given, narrows each pool."""
    for pool in pools:
        found = [step for step in pool if request.to is None or step.transition.to == request.to]
        if len(found) == 1:
            return found[0]
        if found:
            raise _ambiguous(request, found, context)
    raise _undeclared(_UNDECLARED, _UNDECLARED_ACTION)


def _approval_step(context: RequestContext, request: TransitionRequest) -> _Step:
    recorded = _recorded(context, request.version, {Status.approved, Status.void})
    step = _declared(context, _pick(request, [recorded, _edges(context, recorded)], context))
    if step.gate is None:
        raise _undeclared(_NO_GATE, _NO_GATE_ACTION)
    return step


def _void_step(context: RequestContext, request: TransitionRequest) -> _Step:
    recorded = _recorded(context, request.version, {Status.void})
    try:
        step = _pick(request, [recorded], context)
    except GateDecisionError as refusal:
        if refusal.code == "decision.target_ambiguous":
            raise
        raise _void_unmatched() from None
    return _declared(context, step)


def _declared(context: RequestContext, step: _Step) -> _Step:
    """`step`, unless it is a recorded step whose (gate, from, to) the loaded flow no longer declares as an edge."""
    if step.provisional is None or any(
        (edge.gate, edge.from_, edge.to) == (step.gate, step.transition.from_, step.transition.to)
        for edge in context.flow.edges
    ):
        return step
    edge = f"{step.transition.from_.value} to {step.transition.to.value}"
    raise _undeclared(
        f"the loaded flow no longer declares gate {step.gate} on the edge {edge}", _REMOVED_ACTION
    )


# --- the decision --------------------------------------------------------------------------------------------


def _front(context: RequestContext, **fields: Any) -> Decision:
    """A gate decision with the request-independent fields; its id is the placeholder the boundary replaces."""
    title = fields.pop("title")
    body = fields.pop("body")
    transition: GateTransition | None = fields.pop("transition", None)
    front = {
        "id": "DR-001",
        "kind": "gate",
        "title": title,
        "date": context.date,
        "evidence_sha256": context.evidence_sha256,
        "transition": None if transition is None else transition.model_dump(by_alias=True, mode="json"),
    } | fields
    front = {key: value for key, value in front.items() if value is not None}
    return Decision(slug_of(title), GateDecision.model_validate(front), f"# {title}\n\n{body}\n")


def _titled(gate: str, what: str, version: str | None) -> str:
    return f"{gate} {what}" if version is None else f"{gate} {what} on {version}"


def _human(request: TransitionRequest) -> Approval | None:
    """The user's approval the request carries, or None when it carries none. The writer refuses one that isn't a
    person's: a channel other than `app` or `chat`, or a blank `by` or `quote`, before anything is rendered."""
    given = request.approval
    if given is None:
        return None
    channel = getattr(given.channel, "value", given.channel)
    if not isinstance(channel, str) or channel not in _HUMAN_CHANNELS:
        raise _request_channel()
    for field in ("by", "quote"):
        text = getattr(given, field, None)
        if not isinstance(text, str) or not text.strip():
            raise _request_blank(field)
    return Approval(channel=Channel(channel), by=given.by, quote=given.quote)


def _auto(context: RequestContext, gate: str) -> tuple[Approval, str]:
    """The approval of a step that needs none, and the sentence that cites the profile or the mode."""
    found = None if context.policy is None else context.policy.gates.get(gate)
    if found is None or not found.asks_user:
        return Approval(
            channel=Channel.auto, by=_SOURCE_PROFILE
        ), f"Recorded through channel auto: {_SOURCE_PROFILE}."
    by = f"{_SOURCE_MODE} ({found.source.value})"
    return Approval(channel=Channel.auto, by=by), f"Recorded through channel auto: {by}."


def _relaxation(context: RequestContext, gate: str) -> str | None:
    """The decision that set the gate's mode, whenever the resolved mode is not `ask` (FR-051): on a step that asks,
    an agent-owned step and the release alike. It changes who must approve in no case. A gate the policy doesn't
    hold and a mode that cites no decision give None."""
    found = None if context.policy is None else context.policy.gates.get(gate)
    if found is None or found.mode is Mode.ask:
        return None
    return found.decision


def accepting_decision(facts: IntervalFacts | None, version: str | None) -> str | None:
    """The highest-numbered acceptance of the unproved intervals on `version`, when the full check left some; None
    when none is left, when there is no version and when no acceptance is on it (FR-011). An acceptance on an earlier
    version never qualifies."""
    if facts is None or not facts.left or version is None:
        return None
    same = [found for found in facts.acceptances if found.version == version]
    return max(same, key=lambda found: int(found.id.removeprefix("DR-"))).id if same else None


def _accepts_intervals(context: RequestContext, request: TransitionRequest) -> str | None:
    """The citation of the decision that accepts the unproved intervals on the request's own version (FR-011)."""
    return accepting_decision(context.intervals, request.version)


def _complete(context: RequestContext) -> ItemScope:
    """The approval scope of the call, or the refusal that names each item it can't fingerprint (FR-069), followed by
    the findings of FR-024's refusal when the version's snapshot also holds a file the scope relies on otherwise, as
    a deleted file it holds is both (`_mismatch_findings`)."""
    found = context.scope
    if found is None:
        raise _refuse("approval.scope_incomplete", _SCOPE_UNKNOWN, "/approval", SCOPE_ACTION)
    if found.incomplete:
        finding = error(
            "approval.scope_incomplete",
            documents.DECISIONS_DIR,
            _SCOPE_INCOMPLETE,
            pointer="/approval",
            action=SCOPE_ACTION,
        )
        related = [*(unreadable_finding(entry) for entry in found.incomplete), *found.causes]
        raise GateDecisionError(finding, related=[*related, *_mismatch_findings(context)])
    return found


def _scope(found: ItemScope, listing: Listing | None = None) -> dict[str, Any]:
    """The `scope` an approval records. An approval that confirms a `listing` names each re-approved item's
    baseline in `reapproves` (FR-035, FR-066)."""
    scope = found.scope()
    if listing is not None:
        named = listing.reapproves()
        items = [
            item.model_copy(update={"reapproves": named.get((item.kind, item.id))}) for item in scope.items
        ]
        scope = ApprovalScope(items=items)
    return scope.model_dump(mode="json", by_alias=True, exclude_none=True)


def _confirmations(listing: Listing | None) -> dict[str, Any]:
    """The `removes` and `confirms` an approval of `listing` records: each removal and each migrated decision its
    view lists. A decision that confirms nothing leaves both out (FR-064)."""
    if listing is None:
        return {}
    removes = [{"kind": kind.value, "id": ident} for kind, ident in listing.removals()]
    return {"removes": removes or None, "confirms": list(listing.confirms()) or None}


def _mismatched_path(found: Mismatch) -> Finding:
    message = _RESEAL_PATH if found.reseal else _MISMATCH_PATH
    return error("approval.scope_version_mismatch", found.path, message, action=_MISMATCH_ACTION)


def _mismatch_findings(context: RequestContext) -> list[Finding]:
    """The refusal of FR-024 as findings: one at the decisions folder, then one at each file the approval's scope
    relies on that the sealed snapshot of its version holds otherwise or not at all (`context.mismatched`); none
    when there is no such file."""
    if not context.mismatched:
        return []
    summary = error(
        "approval.scope_version_mismatch",
        documents.DECISIONS_DIR,
        _MISMATCH,
        pointer="/version",
        action=_MISMATCH_ACTION,
    )
    return [summary, *(_mismatched_path(found) for found in context.mismatched)]


def _sealed_agrees(context: RequestContext) -> None:
    """Refuse an approval, a person's or an auto one, while a file its scope relies on reads otherwise than the
    sealed snapshot of its version holds it, or the snapshot holds it and it is gone (`context.mismatched`): the
    decision would record under that version what the version never held (FR-024, FR-066). The refusal names each
    such path, and a finding on each says so. An approval whose scope is also incomplete is refused by `_complete`
    first, with these findings after its own (FR-069)."""
    found = _mismatch_findings(context)
    if found:
        raise GateDecisionError(found[0], related=found[1:])


# --- the gate view the approval names (FR-065, FR-073) --------------------------------------------------------


def _stale(
    request: TransitionRequest, step: _Step | None, view: GateView | None, message: str
) -> GateDecisionError:
    """The refusal of `approval.view_stale`: the fresh `view`, when there is one, and the replay call that carries
    its digest."""
    finding = error(
        "approval.view_stale",
        documents.DECISIONS_DIR,
        message,
        pointer="/listing_sha256",
        action=_VIEW_ACTION,
    )
    if view is None:
        return GateDecisionError(finding)
    arguments = _arguments(request, step) | {"listing_sha256": view.listing_sha256}
    reason = (
        "The gate view changed or wasn't named: show the user the fresh view, then repeat the call with it."
    )
    return GateDecisionError(finding, (_call(arguments, reason, needs_user=True),), gate_view=view)


def _view(
    context: RequestContext, request: TransitionRequest, gate: str, transition: GateTransition | None
) -> GateView | None:
    """The gate view of the listing at `gate` and `transition` for the request's version; None when the call gives
    no listing or the request names no version."""
    if context.listing is None or request.version is None:
        return None
    return context.listing.view(gate, transition, request.version)


def _confirmed(
    context: RequestContext, request: TransitionRequest, step: _Step | None, view: GateView | None
) -> Listing:
    """The listing an approval confirms, once the request's `listing_sha256` is the digest of `view`, the view as
    the record reads now. A missing listing or version, a missing digest and a different one refuse it."""
    if view is None or context.listing is None:
        raise _stale(request, step, None, _VIEW_UNKNOWN)
    if request.listing_sha256 != view.listing_sha256:
        raise _stale(request, step, view, _VIEW_STALE)
    return context.listing


def view_for_request(context: RequestContext, request: TransitionRequest) -> GateView:
    """The gate view of the step `request` resolves to: its gate, its transition (none on the release gate), its
    version and the listing of `context`. The view the user is shown is this one; the request carries its
    `listing_sha256` (FR-065). GateDecisionError for a request that resolves to no step, and `approval.view_stale`
    with no view when the call gives no listing or the request names no version."""
    if _is_release_step(context, request):
        gate, transition = RELEASE, None
    else:
        step = _approval_step(context, request)
        gate, transition = step.gate or "", step.transition
    found = _view(context, request, gate, transition)
    if found is None:
        raise _stale(request, None, None, _VIEW_UNKNOWN)
    return found


def _approved(context: RequestContext, request: TransitionRequest, step: _Step) -> Decision:
    gate = step.gate or ""
    title = _titled(gate, "approved", request.version)
    common = {
        "title": title,
        "status": "approved",
        "gate": gate,
        "stage": step.transition.from_.value,
        "version": request.version,
        "transition": step.transition,
        "evidence": list(context.evidence) or None,
        "relaxation": _relaxation(context, gate),
        "accepts_intervals": _accepts_intervals(context, request),
    }
    supplied = _human(request)  # a supplied approval is checked even on a step that needs none (fail closed)
    if not _needs_approval(context, gate):
        found = _complete(context)
        _sealed_agrees(context)
        approval, cited = _auto(context, gate)
        return _front(context, **common, scope=_scope(found), approval=approval, body=cited)
    view = _view(context, request, gate, step.transition)
    if supplied is None:
        raise _approval_missing(request, step, _APPROVAL_MISSING, view)
    found = _complete(context)
    listing = _confirmed(context, request, step, view)
    _sealed_agrees(context)
    return _front(
        context,
        **common,
        **_confirmations(listing),
        scope=_scope(found, listing),
        approval=supplied,
        body="Approved by the user.",
    )


def _release(context: RequestContext, request: TransitionRequest) -> Decision:
    approval = _human(request)
    view = _view(context, request, RELEASE, None)
    if approval is None:
        raise _approval_missing(request, None, _APPROVAL_MISSING, view)
    found = _complete(context)
    listing = _confirmed(context, request, None, view)
    _sealed_agrees(context)
    return _front(
        context,
        title=_titled(RELEASE, "approved", request.version),
        status="approved",
        gate=RELEASE,
        stage=RELEASE,
        version=request.version,
        evidence=list(context.evidence) or None,
        relaxation=_relaxation(context, RELEASE),
        **_confirmations(listing),
        scope=_scope(found, listing),
        approval=approval,
        body="Approved by the user.",
    )


def _void(context: RequestContext, provisional: GateDecision, approval: Approval | None) -> Decision:
    return _front(
        context,
        title=_titled(provisional.gate, "withdrawn", provisional.version),
        status="void",
        gate=provisional.gate,
        stage=provisional.stage.value,
        version=provisional.version,
        transition=provisional.transition,
        supersedes=[provisional.id],
        approval=approval,
        body=f"Withdraws {provisional.id}.",
    )


def engine_void(context: RequestContext, provisional: GateDecision) -> Decision:
    """The engine's own VOID of `provisional`, after a failing full check or a MAJOR light-review finding. It cites
    the provisional decision and carries no approval (FR-010, FR-047)."""
    return _void(context, provisional, None)


def _user_void(context: RequestContext, request: TransitionRequest) -> Decision:
    step = _void_step(context, request)
    approval = _human(request)
    if approval is None:
        raise _approval_missing(request, step, _VOID_APPROVAL_MISSING)
    if step.provisional is None:  # a VOID resolves to a recorded step only
        raise _void_unmatched()
    return _void(context, step.provisional, approval)


def _is_release_step(context: RequestContext, request: TransitionRequest) -> bool:
    return request.to is Stage.release and context.stage is Stage.release


def decision_for_request(context: RequestContext, request: TransitionRequest) -> Decision:
    """The gate decision `request` asks for, or a `GateDecisionError` with the finding and `next_actions` that
    refuse it. The decision still lacks its number, which the write boundary gives."""
    if request.decision == "void":
        return _user_void(context, request)
    if _is_release_step(context, request):
        return _release(context, request)
    return _approved(context, request, _approval_step(context, request))


# --- the provisional step (FR-020 to FR-023, FR-062, FR-070) ------------------------------------------------


def _approval_given() -> GateDecisionError:
    return _refuse(
        "approval.provisional_approval_given",
        _PROVISIONAL_APPROVAL,
        "/approval",
        _PROVISIONAL_APPROVAL_ACTION,
    )


def _version_missing() -> GateDecisionError:
    return _refuse(
        "approval.provisional_version_missing", _PROVISIONAL_VERSION, "/version", _PROVISIONAL_VERSION_ACTION
    )


def _checks_unknown() -> GateDecisionError:
    return _refuse("approval.provisional_checks_unknown", _CHECKS_UNKNOWN, "/version", _CHECKS_UNKNOWN_ACTION)


def _evidence_unknown() -> GateDecisionError:
    """The refusal of a new provisional decision whose required checks passed but that names no result file they
    rest on, so it would cite no evidence (FR-022). An empty required set needs none (FR-070)."""
    return _refuse(
        "approval.provisional_checks_unknown", _EVIDENCE_UNKNOWN, "/evidence", _EVIDENCE_UNKNOWN_ACTION
    )


def _check_to_run(version: str, to_run: Sequence[str]) -> GateDecisionError:
    """The refusal of a required fast check with no result, a failed one or a stale one, with a `checks.run` call
    naming each."""
    calls = [
        EnvelopeNextAction(
            tool=CHECKS_TOOL,
            arguments={"version": version, "check": check},
            reason=f"The fast check {check} has no passing, current result on {version}; run it.",
            needs_user=False,
        )
        for check in to_run
    ]
    return _refuse("approval.provisional_check", _CHECK_TO_RUN, "/version", _CHECK_ACTION, calls)


def _voided(context: RequestContext, void: GateDecision, provisional: GateDecision) -> GateDecisionError:
    """The refusal of a repeat of `provisional` that `void` withdraws: a VOID on the record by its id, a pending one,
    which has none yet, as the VOID no record holds."""
    message = f"{void.id} withdrew the provisional decision {provisional.id} of this gate and version"
    if void.id in context.pending:
        message = (
            f"a pending VOID withdraws the provisional decision {provisional.id} of this gate and version; "
            "no record of that VOID was written"
        )
    return _refuse("approval.provisional_voided", message, "/version", _VOIDED_ACTION)


def _edge_calls(request: TransitionRequest, steps: Sequence[_Step]) -> list[EnvelopeNextAction]:
    """One provisional call for each candidate step, naming its edge. The engine records the step: no user."""
    return [
        _call(
            _arguments(request) | {"to": step.transition.to.value},
            f"The provisional step of gate {step.gate} on {step.transition.from_.value} to "
            f"{step.transition.to.value} is a candidate; name it with `to`.",
            needs_user=False,
        )
        for step in steps
    ]


def _recorded_ambiguous(request: TransitionRequest, steps: Sequence[_Step]) -> GateDecisionError:
    calls = _edge_calls(request, steps)
    return _refuse(
        TRANSITION_TARGET_AMBIGUOUS, _PROVISIONAL_AMBIGUOUS, "/to", _PROVISIONAL_AMBIGUOUS_ACTION, calls
    )


def _edges_ambiguous(request: TransitionRequest, steps: Sequence[_Step]) -> GateDecisionError:
    calls = _edge_calls(request, steps)
    return _refuse("decision.target_ambiguous", _TARGET_AMBIGUOUS, "/to", _TARGET_AMBIGUOUS_ACTION, calls)


def _staged(flow: Flow, gate: str | None) -> bool:
    """Whether `gate` is a staged gate, the one kind with a provisional step."""
    return any(found.id == gate and Kind(found.kind) is Kind.provisional_full_human for found in flow.gates)


def _provisional_step(context: RequestContext, request: TransitionRequest) -> _Step:
    """The step a provisional request resolves to (FR-062): a step recorded on the version first, then a staged
    gate's edge that leaves the current stage. Without `to`, a recorded step and any other candidate make the
    request ambiguous."""
    recorded = _recorded(context, request.version, set())
    edges = [step for step in _edges(context, recorded) if _staged(context.flow, step.gate)]
    if request.to is None and recorded and len(recorded) + len(edges) > 1:
        raise _recorded_ambiguous(request, [*recorded, *edges])
    for pool in (recorded, edges):
        found = [step for step in pool if request.to is None or step.transition.to == request.to]
        if len(found) == 1:
            return _declared(context, found[0])
        if found:
            raise _edges_ambiguous(request, found)
    raise _undeclared(_UNDECLARED, _UNDECLARED_ACTION)


def _refuse_voided(context: RequestContext, provisional: GateDecision) -> None:
    """Refuse a repeat of `provisional` that a later VOID on the same gate and version withdrew, naming the VOID."""
    for later in sorted(context.decisions, key=_number):
        if (
            later.status is Status.void
            and (later.gate, later.version) == (provisional.gate, provisional.version)
            and _number(later) > _number(provisional)
        ):
            raise _voided(context, later, provisional)


def _passed_checks(context: RequestContext, version: str) -> list[str]:
    """The fast checks the provisional step requires on `version`, each passed and current, or a refusal: the set
    not derived gives `approval.provisional_checks_unknown`, and a check with no result, a failed one or a stale
    one gives `approval.provisional_check` (FR-021, FR-070)."""
    facts = context.version
    if facts is None or facts.label != version or facts.provisional_checks is None:
        raise _checks_unknown()
    required = facts.provisional_checks.items
    passing = {check.id for check in facts.fast_checks if check.status is Outcome.pass_ and check.current}
    to_run = [check for check in required if check not in passing]
    if to_run:
        raise _check_to_run(version, to_run)
    return list(required)


def _provisional(
    context: RequestContext, request: TransitionRequest, step: _Step, checks: list[str]
) -> Decision:
    gate = step.gate or ""
    if checks and not context.evidence:
        raise _evidence_unknown()
    passed = ", ".join(checks) if checks else "none required"
    return _front(
        context,
        title=_titled(gate, "provisional", request.version),
        status="provisional",
        gate=gate,
        stage=step.transition.from_.value,
        version=request.version,
        transition=step.transition,
        evidence=list(context.evidence) or None,
        approval=Approval(channel=Channel.auto, by=_SOURCE_PROVISIONAL),
        body=f"Recorded through channel auto: {_SOURCE_PROVISIONAL}. Fast checks: {passed}.",
    )


def provisional_for_request(context: RequestContext, request: TransitionRequest) -> Decision | GateDecision:
    """The provisional step of a staged gate (FR-020 to FR-023): a new provisional decision, with channel `auto`,
    the evidence and the checks it relied on, for the write boundary to commit; or, on a repeat for the same gate
    and version, the recorded provisional decision, with nothing to write. A request without `version` or with an
    `approval` is refused, as are a repeat a VOID withdrew and a version whose required fast checks are unknown,
    missing, failed or stale, a repeat too. Spec 001's transition service routes a staged gate's provisional
    request here."""
    if request.approval is not None:
        raise _approval_given()
    if request.version is None:
        raise _version_missing()
    step = _provisional_step(context, request)
    if step.provisional is not None:
        _refuse_voided(context, step.provisional)
    checks = _passed_checks(context, request.version)
    if step.provisional is not None:
        return step.provisional
    return _provisional(context, request, step, checks)


__all__ = [
    "CHECKS_TOOL",
    "GUIDE_TOOL",
    "TRANSITION_TOOL",
    "IntervalAcceptance",
    "IntervalFacts",
    "RequestContext",
    "accepting_decision",
    "decision_for_request",
    "engine_void",
    "provisional_for_request",
    "view_for_request",
]
