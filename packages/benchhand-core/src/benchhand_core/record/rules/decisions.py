# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""Decision references: every cited DR-### has a readable record, a freeze, change, flow profile or stored commitment
cites an approving decision (`cites_approval`, which no recheck record satisfies), a design decision with `recheck`
carries none of `accepts`, `confirms` or `migrated_gate` (`decision.recheck_exclusive`), a gate decision's
`relaxation` and `accepts_intervals` cite an approving decision, the latter on the gate decision's own version, both versions known (FR-051), and an approved gate records its approval unless its resolved approval requirement says none
(an agent-owned step, or design/policy.yaml setting its gate to auto).

`unknown_decision` is the one rule for a verification.csv row's decision id, which validate and the evidence
assessment both call (FR-008)."""

from __future__ import annotations

from collections.abc import Callable, Collection, Iterator, Mapping
from typing import Any

from benchhand_contracts.models.record.common_schema import Stage
from benchhand_contracts.models.record.decision_schema import (
    AcceptanceScope,
    Channel,
    GateDecision,
    IntervalAcceptance,
)

from benchhand_core.flow.decision_writer import DeclaredEdges, edge_of, on_no_edge
from benchhand_core.flow.policy import GateMode, effective_gate_mode, undeclared_gates
from benchhand_core.record import documents
from benchhand_core.record.finding import Finding, error, info, pointer, warning
from benchhand_core.record.model import (
    Decision,
    Policy,
    Product,
    as_json,
    cites_approval,
    is_recheck_record,
    recheck_exclusive_fields,
)
from benchhand_core.record.store import RecordRead

LIST_KEYS = ("decisions", "supersedes", "superseded_by")
SINGLE_KEYS = ("decision", "relaxation", "accepts_intervals")  # the keys whose value is one decision id
APPROVALS = {
    "frozen": "only an approving decision freezes a version",
    "change": "only an approving decision opens an engineering change",
    "profile": "only an approving decision sets the flow profile",
}
COMMITMENT_RULE = "only an approving decision records a commitment"
RECHECK_EXCLUSIVE = "a recheck decision is audit only and carries none of accepts, confirms or migrated_gate"

# The gates whose approval is never automatic, whatever design/policy.yaml says (FR-027, FR-034). Gate names are
# the flow's stage names for these two.
KEY_GATES = frozenset({Stage.design_freeze.value, Stage.release.value})

Where = tuple[str | int, ...]

# What reading a decision built around the schema (`model_construct`) can raise. Each decision is judged inside one
# boundary on these: a decision that raises gives its one unreadable finding, and the next is judged.
UNREADABLE = (AttributeError, TypeError, ValueError, KeyError)


def status_of(front: Any) -> object:
    """A decision's status as its value string; a status a record couldn't hold (a value built around the schema)
    comes back as it is. A status that is not set raises `AttributeError`."""
    return getattr(front.status, "value", front.status)


def described(front: Any) -> str:
    """A decision as a citation finding names it: its kind and status, and for a recheck decision that it records a
    lowered threshold and approves nothing (spec 013, FR-043). Raises what `status_of` raises."""
    named = f"{front.kind} decision with status {status_of(front)}"
    if is_recheck_record(front):
        return f"{named} that records a lowered recheck threshold and approves nothing"
    return named


def references(node: Any, *where: str | int) -> Iterator[tuple[Where, str]]:
    """Every decision id `node` cites, with its path: a `decision`, `relaxation` or `accepts_intervals` value, or an
    item of a `decisions`, `supersedes` or `superseded_by` list."""
    if isinstance(node, list):
        for index, item in enumerate(node):
            yield from references(item, *where, index)
        return
    if not isinstance(node, dict):
        return
    for key, value in node.items():
        if key in SINGLE_KEYS or key in LIST_KEYS:
            yield from _own_references(key, value, where)
        else:
            yield from references(value, *where, key)


def _own_references(key: str, value: Any, where: tuple[str | int, ...]) -> Iterator[tuple[Where, str]]:
    """The ids that the value of the citing key ``key`` holds. A value of the wrong shape holds none: it is one
    finding of its own, never walked."""
    if key in SINGLE_KEYS:
        if isinstance(value, str):
            yield (*where, key), value
    elif isinstance(value, list):
        yield from (((*where, key, index), item) for index, item in enumerate(value) if isinstance(item, str))


def _cited(read: RecordRead) -> Iterator[tuple[str, Any]]:
    """(project-relative path, JSON of the document) of every read document that may cite a decision."""
    for spec, document in (
        (documents.PRODUCT, read.product),
        (documents.REQUIREMENTS, read.requirements),
        (documents.INTERFACES, read.interfaces),
        (documents.ASSEMBLY, read.assembly),
        (documents.POLICY, read.policy),
    ):
        if document is not None:
            yield spec.path, as_json(document)
    yield from ((documents.part(pn).path, as_json(part)) for pn, part in read.parts.items())
    for name, document in read.manufacturing.items():
        yield documents.manufacturing(name).path, as_json(document)
    yield from ((documents.guideline(stem).path, as_json(doc)) for stem, doc in read.guidelines.items())
    for decision in read.decisions.values():
        yield documents.decision_path(decision.file_name), as_json(decision.front)


def no_record(ref: str) -> str:
    """The message of a reference to `ref` when the record holds no readable decision of that id."""
    return f"{ref} has no readable record {documents.DECISIONS_DIR}/{ref}-<slug>.md"


def _reference(path: str, where: Where, ref: str, read: RecordRead) -> Finding | None:
    at = pointer(*where)
    if ref in read.refused_decisions:
        return None  # its record exists; its one finding is its record.too_large (FR-026)
    if ref not in read.decisions:
        return error("decision.reference", path, no_record(ref), pointer=at, subject=ref)
    if documents.decision_path(read.decisions[ref].file_name) == path:
        return error("decision.reference", path, f"{ref} names itself", pointer=at, subject=ref)
    return None


DECIDED_RESULTS = frozenset({"not_applicable", "waived"})  # the results whose row cites its decision (FR-008)


def unknown_decision(
    result: object, decision: object, decisions: Collection[str], row: int
) -> Finding | None:
    """The finding for the verification.csv data row `row` (from 0) when it is a not_applicable or waived row
    whose decision id names none of the record's readable `decisions`. The caller passes an id that met the row
    contract, so it is safe to name."""
    if result not in DECIDED_RESULTS or not isinstance(decision, str) or decision in decisions:
        return None
    at = pointer(row, "decision")
    return error(
        "verification.unknown_decision",
        documents.VERIFICATION.path,
        no_record(decision),
        pointer=at,
        subject=decision,
    )


def unapproved_basis(
    result: object, reason: object, decision: object, decisions: Mapping[str, Decision], row: int
) -> Finding | None:
    """The finding for the verification.csv data row `row` (from 0) when it is a not_applicable row whose only
    basis is its decision (no reason) and that decision, one of the readable `decisions`, doesn't approve
    (`cites_approval`): a recheck record or a decision not accepted makes no row not_applicable (spec 013, FR-043).
    A decision id that names none of `decisions` is `unknown_decision`'s; a row with a reason stands on it."""
    has_reason = isinstance(reason, str) and reason.strip() != ""
    if result != "not_applicable" or has_reason or not isinstance(decision, str) or decision not in decisions:
        return None
    try:
        if cites_approval(decision, decisions):
            return None
        named = described(decisions[decision].front)
    except UNREADABLE:
        named = "decision whose status cannot be read"
    message = (
        f"the row is not_applicable on {decision} alone, a {named}; a row without a reason needs a decision "
        "that approves: a gate approved or a design decision accepted"
    )
    at = pointer(row, "decision")
    return error("decision.not_approving", documents.VERIFICATION.path, message, pointer=at, subject=decision)


def _anchor_finding(where: Where, rule: str, ref: str, decisions: Mapping[str, Decision]) -> Finding | None:
    """The finding for the decision a product.yaml entry at `where` cites as its approval (a flow anchor or a stored
    commitment) when it doesn't approve (`cites_approval`), or when its status can't be read."""
    at = pointer(*where, "decision")
    named = "/".join(map(str, where))
    try:
        if cites_approval(ref, decisions):
            return None
        message = (
            f"{named} cites {ref}, a {described(decisions[ref].front)}; {rule}: "
            "a gate approved or a design decision accepted"
        )
    except UNREADABLE:
        message = f"{named} cites {ref}, whose status cannot be read"
        return error("decision.reference", documents.PRODUCT.path, message, pointer=at, subject=ref)
    return error("decision.not_approving", documents.PRODUCT.path, message, pointer=at, subject=ref)


def _cited_approvals(product: Product) -> Iterator[tuple[Where, str, object]]:
    """Each product.yaml entry that cites its approval: (where it sits, the rule, the decision id it cites). The
    flow anchors, then each stored commitment of flow.commitments."""
    flow = product.flow
    for key, rule in APPROVALS.items():
        anchor = getattr(flow, key)
        if anchor is not None:
            yield ("flow", key), rule, anchor.decision
    for index, commitment in enumerate(flow.commitments or ()):
        yield ("flow", "commitments", index), COMMITMENT_RULE, commitment.decision


def profile_citation(ref: str, read: RecordRead) -> Finding | None:
    """The finding for `ref`, the decision `flow.profile` cites, by the rules validate judges it with: no readable
    record is `decision.reference`, and one that doesn't approve is `decision.not_approving`, with the approvals
    reason. A decision past a work bound gives none here: its one finding is its `record.too_large`."""
    where = ("flow", "profile")
    if ref not in read.decisions:
        return _reference(documents.PRODUCT.path, (*where, "decision"), ref, read)
    return _anchor_finding(where, APPROVALS["profile"], ref, read.decisions)


def _approvals(product: Product, decisions: dict[str, Decision]) -> Iterator[Finding]:
    """A citation of a decision that exists must approve; one of no decision is `decision.reference`, found with
    every other reference."""
    for where, rule, ref in _cited_approvals(product):
        if isinstance(ref, str) and ref in decisions:
            if (finding := _anchor_finding(where, rule, ref, decisions)) is not None:
                yield finding


def recheck_exclusive(decision: Decision) -> list[Finding]:
    """One `decision.recheck_exclusive` per field a design decision carries beside `recheck`
    (`recheck_exclusive_fields`): a recheck record is audit only, so it scopes no acceptance, confirms no migrated
    decision and traces no prototype gate (spec 013, FR-043; lead ruling 12-18). The record store refuses such a
    decision on every write with the same code."""
    path = documents.decision_path(decision.file_name)
    return [
        error(
            "decision.recheck_exclusive",
            path,
            f"{decision.id} records a lowered recheck threshold and carries {field}; {RECHECK_EXCLUSIVE}",
            pointer=pointer(field),
            subject=decision.id,
        )
        for field in recheck_exclusive_fields(decision)
    ]


CITATIONS = ("relaxation", "accepts_intervals")  # the decision ids a gate decision cites by field (FR-051)


NOT_A_SCOPE = object()  # the version of a design decision whose `accepts` is not an acceptance scope


def _version_of(decision: Decision) -> object:
    """The version a decision is on, as stored: a gate decision's `version`, a design decision's
    `accepts_unproved_intervals.version` (FR-011), else its `accepts.version`. A record read through the schema holds
    a version string or None; a value built around it may hold anything, and an `accepts` that is not the generated
    acceptance scope names no version, whatever it holds."""
    front = decision.front
    if isinstance(front, GateDecision):
        return front.version
    intervals = getattr(front, "accepts_unproved_intervals", None)
    if isinstance(intervals, IntervalAcceptance):
        return intervals.version
    accepts = front.accepts
    if accepts is None:
        return None
    return accepts.version if isinstance(accepts, AcceptanceScope) else NOT_A_SCOPE


def _stored(value: object) -> bool:
    """Whether `value` is something a record can hold for an optional version: a string or nothing."""
    return value is None or isinstance(value, str)


def _unreadable(front: GateDecision, field: str, cited: Decision) -> bool:
    """Whether the cited decision, or the version of either side that `field` compares, isn't what the schema allows
    (status an enum value, a version a string or absent). The citation is then no better than a reference that
    doesn't resolve."""
    if not isinstance(getattr(getattr(cited.front, "status", None), "value", None), str):
        return True
    return field == "accepts_intervals" and not (_stored(front.version) and _stored(_version_of(cited)))


def _same_version(citing: object, cited: object) -> bool:
    """Both versions known strings and equal: two missing versions are no match (FR-051)."""
    return isinstance(citing, str) and isinstance(cited, str) and citing == cited


def _bad_citation(decision: Decision, field: str, cited: str, why: str) -> Finding:
    path = documents.decision_path(decision.file_name)
    message = f"{decision.id} cites {cited} in {field}, but {why}"
    return error("decision.reference", path, message, pointer=pointer(field), subject=decision.id)


def _citation_findings(
    decision: Decision, front: GateDecision, field: str, cited: Decision
) -> Iterator[Finding]:
    path = documents.decision_path(decision.file_name)
    at = pointer(field)
    if _unreadable(front, field, cited):
        yield _bad_citation(decision, field, cited.id, "its status or version is not one a record can hold")
        return
    if not cited.approves:
        message = (
            f"{decision.id} cites {cited.id} in {field}, a {described(cited.front)}; "
            "the cited decision must approve: a gate approved or a design decision accepted"
        )
        yield error("decision.not_approving", path, message, pointer=at, subject=cited.id)
    if field == "accepts_intervals" and not _same_version(front.version, _version_of(cited)):
        on = _version_of(cited) or "no version"
        message = (
            f"{decision.id} on {front.version or 'no version'} cites {cited.id} in accepts_intervals, "
            f"which is on {on}; only a decision on the same known version accepts its intervals"
        )
        yield error("decision.intervals_version", path, message, pointer=at, subject=cited.id)


def _citations(
    decision: Decision, front: GateDecision, field: str, decisions: dict[str, Decision]
) -> Iterator[Finding]:
    """The citation of a gate decision's `relaxation` or `accepts_intervals`: one that isn't a decision id is
    `decision.reference`, as is one the record's schema could not hold. A citation of a decision that exists must
    approve, and an `accepts_intervals` must be on the decision's own version. A citation of no decision is
    `decision.reference`, found with every other reference."""
    ref = getattr(front, field)
    if ref is not None and not isinstance(ref, str):
        yield _bad_citation(decision, field, repr(ref), "that is not a decision id")
    elif ref is not None and ref in decisions and ref != decision.id:
        yield from _citation_findings(decision, front, field, decisions[ref])


def _gate_approval(decision: Decision, front: GateDecision, mode: GateMode) -> Finding | None:
    """Where the gate's step needs the user's approval, an approved gate records a person's approval; channel auto
    is only for a step that needs none."""
    path = documents.decision_path(decision.file_name)
    gate = f"{decision.id} approves gate {front.gate}"
    policy = f"{documents.POLICY.path} sets the gate to {mode.mode.value}"
    if front.approval is None:
        message = (
            f"{gate} without an approval, but {policy}; record the channel, who approved and what they said"
        )
        return error("decision.approval_missing", path, message, pointer="/approval", subject=decision.id)
    if front.approval.channel is Channel.auto:
        message = f"{gate} through channel auto, but {policy}; record who approved and what they said"
        return error(
            "decision.approval_channel", path, message, pointer="/approval/channel", subject=decision.id
        )
    return None


def _key_gate_auto(decision: Decision, front: GateDecision) -> Finding | None:
    """A gate decision on design freeze or release with channel auto: those gates need a person (FR-034)."""
    if front.gate not in KEY_GATES or front.approval is None or front.approval.channel is not Channel.auto:
        return None
    path = documents.decision_path(decision.file_name)
    message = f"gate {front.gate} is recorded through channel auto; this gate needs a person's approval"
    return error("decision.key_gate_auto", path, message, pointer="/approval/channel", subject=decision.id)


def _void_auto(decision: Decision, front: GateDecision) -> Finding | None:
    """A void that carries an approval through channel auto: a VOID the user names carries the user's approval, and
    the engine's own VOID carries none (FR-047)."""
    if status_of(front) != "void" or front.approval is None or front.approval.channel is not Channel.auto:
        return None
    path = documents.decision_path(decision.file_name)
    message = f"{decision.id} voids gate {front.gate} through channel auto; a void carries a person's approval or none"
    return error("decision.void_auto", path, message, pointer="/approval/channel", subject=decision.id)


def _auto_findings(decision: Decision, front: GateDecision) -> Finding | None:
    """The one finding for a record recorded through channel auto where none is allowed, a VOID before a key gate:
    both hold whatever the policy mode is, and a VOID is judged as a VOID (FR-034 and FR-047 hold whatever the
    policy says, or whether it could be read)."""
    return _void_auto(decision, front) or _key_gate_auto(decision, front)


GateModes = Callable[[str], GateMode]


def _transition_finding(decision: Decision, front: GateDecision, edges: DeclaredEdges) -> Finding | None:
    """The finding for a gate decision's transition (FR-016, FR-017, FR-063): an error when the loaded flow doesn't
    declare the decision's gate on that edge, so a decision for one edge through a gate never stands for another;
    a warning for a gate on an edge with no transition, which authorises none. The release decision has none."""
    path = documents.decision_path(decision.file_name)
    if front.transition is None:
        if on_no_edge(front):
            return None
        message = f"{decision.id} approves gate {front.gate} with no transition, so it authorises no edge"
        return warning(
            "decision.transition_missing", path, message, pointer="/transition", subject=decision.id
        )
    gate, start, end = edge_of(front)
    if (gate, start, end) in edges:
        return None
    message = f"{decision.id} names the edge {start} to {end} through gate {gate}, which the loaded flow doesn't declare"
    return error("decision.transition_undeclared", path, message, pointer="/transition", subject=decision.id)


def _gate_findings(
    decision: Decision,
    front: GateDecision,
    decisions: dict[str, Decision],
    modes: GateModes | None,
    edges: DeclaredEdges,
) -> Iterator[Finding]:
    """The transition of a gate decision, its citations and its approval. An approved gate whose resolved requirement is the user's
    approval records one. The requirement is the decision writer's own (`GateMode.needs_approval`): an agent-owned
    step or an auto mode needs none. With no `modes` no gate's mode is known, and only the auto findings are made."""
    if (finding := _transition_finding(decision, front, edges)) is not None:
        yield finding
    for field in CITATIONS:
        yield from _citations(decision, front, field, decisions)
    if (finding := _auto_findings(decision, front)) is not None:
        yield finding
    elif modes is not None and status_of(front) == "approved":
        mode = modes(front.gate)
        if mode.needs_approval and (finding := _gate_approval(decision, front, mode)) is not None:
            yield finding


def _unreadable_decision(decision: Decision) -> Finding:
    path = documents.decision_path(decision.file_name)
    message = (
        f"{decision.id}'s citations cannot be read; its status or a citation is not one a record can hold"
    )
    return error("decision.reference", path, message, subject=decision.id)


def _judged(
    decision: Decision, decisions: dict[str, Decision], modes: GateModes | None, edges: DeclaredEdges
) -> list[Finding]:
    """The findings of one decision: a design decision's `decision.recheck_exclusive`, and a gate decision's
    transition, citations and approval. Reading a gate decision may raise when it was built around the schema: that
    is one `decision.reference` finding for this decision, and the next is judged."""
    front = decision.front
    if not isinstance(front, GateDecision):
        return recheck_exclusive(decision)
    try:
        return list(_gate_findings(decision, front, decisions, modes, edges))
    except UNREADABLE:
        return [_unreadable_decision(decision)]


GATE_APPROVAL_CHECK = "gate-approval check"


def _eligible(policy: Policy | None, asks_user: Mapping[str, bool]) -> Policy | None:
    """`policy`, unless it holds an entry for a gate the flow doesn't declare: the decision writer refuses such a
    policy, so it takes no policy and requires the approval, and Validate grants no exemption from it either."""
    return None if policy is not None and undeclared_gates(policy, asks_user) else policy


def _gate_modes(
    policy: Policy | None, asks_user: Mapping[str, bool], decisions: Mapping[str, Decision]
) -> GateModes:
    """Each gate's mode as the decision writer resolves it: a relaxation whose decision doesn't approve takes no
    effect (`cites_approval`), so a step under it needs the approval here too."""

    def mode(gate: str) -> GateMode:
        return effective_gate_mode(gate, asks_user.get(gate, True), policy, decisions)

    return mode


def check(
    read: RecordRead, asks_user: Mapping[str, bool] | None = None, edges: DeclaredEdges | None = None
) -> list[Finding]:
    """The decision references and approvals. With design/policy.yaml past a work bound no gate's mode is known, and
    no default stands in for it: the gate-approval check is named as skipped on the policy. `asks_user` is the loaded
    flow's `asks_user` per gate (`flow.policy.asks_user_by_gate`); a gate it doesn't name asks. A policy with an entry
    for a gate that map doesn't name, or any entry when no map is given, is no policy: the decision writer refuses it,
    so it exempts nothing here either. `edges` are the loaded flow's edges through a gate (`declared_edges`); with none
    given no edge is declared, so every gate decision that names a transition is `decision.transition_undeclared`."""
    asks = asks_user or {}
    declared = edges or frozenset()
    findings = [
        finding
        for path, document in _cited(read)
        for where, ref in references(document)
        if (finding := _reference(path, where, ref, read)) is not None
    ]
    if read.product is not None:
        findings.extend(_approvals(read.product, read.decisions))
    modes = (
        None
        if documents.POLICY.path in read.refused_paths
        else _gate_modes(_eligible(read.policy, asks), asks, read.decisions)
    )
    if modes is None:
        message = f"{GATE_APPROVAL_CHECK} skipped: {documents.POLICY.path} is past a work bound, so no gate's mode is known"
        findings.append(info("record.check_skipped", documents.POLICY.path, message))
    for decision in read.decisions.values():
        findings.extend(_judged(decision, read.decisions, modes, declared))
    return findings
