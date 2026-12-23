# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The opt-in migration to the hybrid profile, with its read-only preview (spec 001, FR-075).

The legacy profile stays pinned for every existing project: a record whose `product.yaml` names no
`flow.definition` runs under it. A project moves to the hybrid profile only through `migrate`, and only after
`preview` has shown the phase, the commitments the migration would add with each one's state, the failed
versions and the newly expected checks. `migrate` takes the preview its caller showed and refuses when the
record no longer gives the same preview, or when any section of it is not available.

The migration backfills no consent:

- Only an approved gate decision on a commitment gate migrates, and the target profile's `commitments` name
  those gates. Under the shipped hybrid profile, `layout_freeze` gives the approach, `design_freeze` the
  freeze and `release` the issue. The brief's gate is new in the hybrid profile, so no legacy decision gives
  a brief, and the INTENT route never becomes one. Every other gate decision stays as it is, and the preview
  lists it. A prototype gate decision that record migrate made a design decision carries its gate as the
  migrated_gate trace, of the edge it approved: an accepted one migrates as the approval on the gate the target
  profile puts on that edge, on the version the facts say it decided on, since the trace names none. The trace
  is provenance only: it never gives a brief, and its commitment is unconfirmed like any other.
- A brief's or an approach's commitment stores its gate decision's approval scope: the named subset of it, each
  item with the scope's fingerprint (spec 012, FR-060). Only an unscoped legacy approval, such as a traced one,
  takes its basis from the record its version was built from, and its commitment stays unconfirmed.
- A migrated commitment names its legacy approval as its `decision` and its `migrated_from`, so it is
  unconfirmed, and it blocks freeze and issue until the owner confirms it (FR-069). The migration writes no
  decision that commits, confirms or accepts.
- A legacy acceptance keeps what it states. The migration infers no scope, so an acceptance without an
  `accepts` scope stays unscoped and counts for no result (FR-071). The preview lists every such acceptance
  straight from the decision records: each accepted design decision with no `accepts` that no effective, accepted
  decision of the project owner confirms. No heuristic picks them out, and none grants a scope.
- A failed version stays failed: the migration writes nothing about versions or results.
- A commitment the record already holds counts as current only when its decision approves it (`cites_approval`,
  the check record validation reports `decision.not_approving` through). One that cites a recheck record, or any
  decision that approves nothing, is never current, so a commitment state that calls it current leaves the states
  not available.

The write is one commit of the write boundary (FR-061): a design decision that records the move, and the
`product.yaml` effect, which names the hybrid profile and appends the migrated commitments. A record that
already names the hybrid profile gives no write, so running the migration twice writes no second decision.
Before a preview is ready, the migrated `product.yaml` is checked against its contract and the commitment rules
of validation, so a frozen marker that names another freeze than the latest freeze commitment refuses the
migration and stays as it is.

A preview is bound to its project: it carries a digest of the record's product id and the identity of the folder
it read through, so a preview of one copy never authorizes another. `migrate` opens the project once, and every
read it judges from goes through that folder, never by reopening its path.

Known limits:

- STUB(bhn-cisl): the whole-record contract check reads through the record store, which opens each document by
  path. It follows a symbolic link at a document that isn't a flow effect target, such as assembly.yaml, and
  reads a hard link's shared file as the project's own. FR-062 refuses a link, so until a confined, no-follow
  reader replaces it the check can judge a document outside the project through a link, symbolic or hard, that
  was already in the record before the call ran. The judgment's own reads (product.yaml and the decisions) go
  through the anchor and refuse a symbolic link; no read here detects a hard link.
- The identity checks around that by-path read catch a folder replaced at the project's path. A folder swapped
  in and back again between them needs a writer outside the project lock, which the single-user model (spec 003,
  FR-063) doesn't have.

STUB(bhn-bmzl): the failed versions, the newly expected checks and the commitment states, with the record a
version was built from and the sealed files of a freeze or issue that a commitment's basis binds, come from
`MigrationFacts`, which the activation builder implements. Until it does, its caller's provider answers None,
and the preview shows that section as not available, never as empty.

The surface: `migration_surface.run_migration` runs `preview` and `migrate` for the `flow.migrate` tool body
(`benchhand_core.tools.flow_migrate`), with the result in the contract flow/migration. STUB(bhn-mol-g7o.8): the
CLI command that runs the tool.
"""

from __future__ import annotations

import dataclasses
import datetime
import os
from collections.abc import Callable, Iterable, Mapping, Sequence
from dataclasses import dataclass
from enum import Enum, StrEnum
from pathlib import Path
from typing import Any, Protocol

import pydantic
from benchhand_contracts import Finding
from benchhand_contracts.models.flow.activation_schema import CommitmentFacts
from benchhand_contracts.models.flow.flow_schema import ApprovalScope, FlowPhase
from benchhand_contracts.models.record.decision_schema import (
    CommitmentKind,
    DesignDecision,
    GateDecision,
    Status,
    Status1,
)
from benchhand_contracts.models.record.product_schema import BasisItem, Commitment, FlowDefinition

from benchhand_core.flow.basis import approach_items, basis_from_scope, brief_items
from benchhand_core.flow.boundary import (
    CONFLICT,
    JournalRefusedError,
    SnapshotReadError,
    WriteBoundary,
    WriteOutcome,
    WriteSession,
)
from benchhand_core.flow.files import (
    FlowFileError,
    ProjectAnchor,
    decision_files,
    project_anchor,
    read_confined,
)
from benchhand_core.flow.findings import (
    INVALID_RESULT,
    MOVED,
    OTHER_PROFILE,
    OTHER_PROJECT,
    PREVIEW_CHANGED,
    SECTION_NOT_AVAILABLE,
    TRACE_UNGATED,
)
from benchhand_core.flow.phase import phase_of
from benchhand_core.flow.records import error_findings, read_evaluation_record
from benchhand_core.gateflow.definition import Flow
from benchhand_core.middleware.digest import canonical_sha256
from benchhand_core.record import documents
from benchhand_core.record.errors import RecordError, RecordMissingError, RecordReadError, RecordTooLargeError
from benchhand_core.record.finding import error, warning
from benchhand_core.record.formats import ordered_like, render_yaml
from benchhand_core.record.model import (
    Decision,
    Product,
    Record,
    as_json,
    cites_approval,
    is_recheck_record,
)
from benchhand_core.record.rules import commitments as commitment_rules
from benchhand_core.record.store import (
    READ_PASSES,
    check_document,
    decision_from_text,
    decoded_text,
    document_from_text,
    read_inconsistent,
    settled_transaction_state,
    transaction_state,
)

__all__ = [
    "HYBRID",
    "NOT_AVAILABLE",
    "JudgedCommitments",
    "KeptGate",
    "MigrationFacts",
    "MigrationOutcome",
    "MigrationPreview",
    "PreviewCheck",
    "PreviewStatus",
    "Unavailable",
    "migrate",
    "owner_confirms",
    "preview",
    "refused_preview",
    "unscoped_acceptances",
]

# The shipped hybrid profile and its revision, as data/hybrid.yaml's header names them.
HYBRID = FlowDefinition(id="hybrid", revision=1)

PRODUCT = documents.PRODUCT.path

_SLUG = "flow-profile-hybrid"
_TITLE = "The flow profile moves to hybrid, revision 1"
_BODY = (
    "The project opted in to the hybrid flow profile after its preview (spec 001, FR-075).\n\n"
    "The migration backfills no consent. Each migrated commitment names the legacy approval it came from, "
    "and stays unconfirmed until the owner confirms it. An acceptance that names no requirement stays "
    "unscoped, and a failed version stays failed.\n"
)
_MESSAGES = {
    "phase": "the migration can't show the phase yet, so it can't run",
    "commitments": "the migration can't show the basis of each commitment it would add yet, so it can't run",
    "states": "the migration can't show the state of each commitment yet, so it can't run",
    "failed_versions": "the migration can't show the failed versions yet, so it can't run",
    "expected_checks": "the migration can't show the newly expected checks yet, so it can't run",
}
_OTHER_PROFILE = "this record runs under a flow profile this migration doesn't move from"
_CHANGED = "this record changed after the preview, so the migration shows its preview again before it runs"
_FILES_CHANGED = "the decision files changed after the call read them"
_OTHER_PROJECT = "this preview is of another project, so the migration shows its preview again before it runs"
_MOVED = "the project folder was replaced while the call read it, so the migration can't judge it"
_INVALID_RESULT = (
    "the migrated product.yaml would break a record rule, such as the frozen marker naming another freeze than "
    "the latest freeze commitment, so the migration changes nothing"
)
_DUPLICATE = "another decision file holds this decision id"
_TRACE_UNGATED = (
    "this decision's prototype gate is on a flow edge the hybrid profile puts no gate on, so it gives no commitment "
    "and stays as it is"
)


class Unavailable(Enum):
    """A preview section the facts can't supply yet: a distinct state, never an empty list."""

    not_available = "not_available"


NOT_AVAILABLE = Unavailable.not_available


class PreviewStatus(StrEnum):
    ready = "ready"  # every section is shown, and `migrate` may run
    incomplete = "incomplete"  # a section is not available, and `migrate` refuses
    migrated = "migrated"  # the record already runs under the hybrid profile, and `migrate` writes nothing
    refused = "refused"  # the record can't be previewed; the findings say why


@dataclass(frozen=True)
class JudgedCommitments:
    """The state of every commitment the record would hold, in its order, on `version`, the version the states
    were derived on (None before any version)."""

    version: str | None
    states: tuple[CommitmentFacts, ...]


@dataclass(frozen=True)
class KeptGate:
    """A gate decision the migration leaves as it is: its id and its gate."""

    decision: str
    gate: str


@dataclass(frozen=True)
class _LegacyGate:
    """A legacy gate decision as the migration judges it: a kind: gate decision, or a design decision with record
    migrate's migrated_gate trace (`traced`), whose gate is the one the target profile puts on the trace's edge
    and whose version the trace doesn't name. `approved` is an approved gate or an accepted traced decision,
    `withdraws` what a void supersedes, and `scope` the gate decision's approval scope, None when unscoped."""

    id: str
    gate: str
    approved: bool
    version: str | None
    withdraws: tuple[str, ...]
    traced: bool = False
    scope: ApprovalScope | None = None


class MigrationFacts(Protocol):
    """What the preview reads beyond the record. Each answer is None when it can't be supplied.

    STUB(bhn-bmzl): the activation builder and the sealed-version reader implement it."""

    def version_record(self, version: str) -> Record | None:
        """The record `version` was built from, its sealed snapshot, for a brief's or an approach's basis."""
        ...

    def sealed_basis(self, kind: CommitmentKind, version: str) -> Sequence[BasisItem] | None:
        """The sealed files of `version` and of the evidence a `kind` commitment on it judges, each with its
        sha256, for a freeze's or an issue's basis."""
        ...

    def commitment_states(self, commitments: Sequence[Commitment]) -> JudgedCommitments | None:
        """The state of each of `commitments` under the hybrid profile, in their order (FR-069)."""
        ...

    def failed_versions(self) -> Sequence[str] | None:
        """Every version with a failed applicable result of an expected check, ineligible for good (FR-072)."""
        ...

    def newly_expected_checks(self) -> Sequence[str] | None:
        """The check ids the hybrid profile's pinned check list expects that the legacy profile didn't (FR-072)."""
        ...

    def migrated_gate_version(self, decision: str) -> str | None:
        """The built version the prototype gate approval `decision` decided on: a design decision that carries
        record migrate's migrated_gate trace, which names only its edge (FR-075)."""
        ...


@dataclass(frozen=True)
class MigrationPreview:
    """What the migration would do, read-only. `commitments` are the commitments it would add, and `states` the
    state of every commitment the record would hold after it. `kept` are the gate decisions it leaves as they are.
    A section the facts can't supply is `NOT_AVAILABLE`, with a finding that names it."""

    status: PreviewStatus
    phase: FlowPhase | Unavailable
    commitments: tuple[Commitment, ...] | Unavailable
    states: JudgedCommitments | Unavailable
    kept: tuple[KeptGate, ...]
    failed_versions: tuple[str, ...] | Unavailable
    expected_checks: tuple[str, ...] | Unavailable
    unscoped_acceptances: tuple[str, ...]
    findings: tuple[Finding, ...] = ()
    # The digest of the project the preview judged: its product id and the identity of the folder it read through,
    # so a preview of one copy never authorizes the migration of another (None when no section is shown).
    project: str | None = None


@dataclass(frozen=True)
class MigrationOutcome:
    """What `migrate` did: the preview it judged under the flock, and the write, None when it wrote nothing."""

    preview: MigrationPreview
    write: WriteOutcome | None
    findings: tuple[Finding, ...] = ()
    records: tuple[Finding, ...] = ()
    """What the write session's settles found, `record.transaction_recovered` when it restored a journal (spec 005,
    FR-081), reported apart from the call's own findings."""

    @property
    def written(self) -> bool:
        return self.write is not None and self.write.written


def _closed(status: PreviewStatus, findings: Iterable[Finding] = ()) -> MigrationPreview:
    """A preview with no section, for a record that is already migrated or can't be previewed."""
    return MigrationPreview(
        status,
        NOT_AVAILABLE,
        NOT_AVAILABLE,
        NOT_AVAILABLE,
        (),
        NOT_AVAILABLE,
        NOT_AVAILABLE,
        (),
        tuple(findings),
    )


def refused_preview(findings: Iterable[Finding]) -> MigrationPreview:
    """A refused preview with no section, carrying `findings`: what a call that couldn't judge the record shows."""
    return _closed(PreviewStatus.refused, findings)


PreviewCheck = Callable[[MigrationPreview], tuple[Finding, ...]]
"""How `migrate` tells whether the preview it judged under the flock, after the record journal settled, is the one
its caller showed: the findings that refuse it, none when it is. The surface passes one that compares the digest the
user passed back (spec 001, FR-075), so the preview it binds is judged after the settle, never before it."""


def _gate_kinds(flow: Flow) -> dict[str, CommitmentKind]:
    """The commitment kind of each commitment gate of the target profile."""
    commitments = flow.commitments
    if commitments is None or not flow.phases:
        raise ValueError("the migration's target flow is the hybrid profile, with its phases and commitments")
    return {
        commitments.brief.gate: CommitmentKind.brief,
        commitments.approach.gate: CommitmentKind.approach,
        commitments.freeze.gate: CommitmentKind.freeze,
        commitments.issue.gate: CommitmentKind.issue,
    }


def _number(decision: Decision) -> int:
    return int(decision.id.removeprefix("DR-"))


def _gate_decisions(decisions: Mapping[str, Decision], flow: Flow) -> list[_LegacyGate]:
    """The effective gate decisions, in id order (FR-061: every reader ignores the rest): each kind: gate
    decision, and each design decision that carries record migrate's migrated_gate trace of a prototype gate on
    an edge the target profile gates. A trace on an edge with no gate there names no gate, so it stays a design
    decision as it is, and gives nothing. A recheck decision is audit only and is no gate, whatever it traces."""
    edges = {(edge.from_, edge.to): edge.gate for edge in flow.edges}
    found = []
    for decision in _effective(decisions):
        front = decision.front
        if isinstance(front, GateDecision):
            approved = front.status is Status.approved
            withdraws = tuple(front.supersedes or ()) if front.status is Status.void else ()
            found.append(
                _LegacyGate(front.id, front.gate, approved, front.version, withdraws, scope=front.scope)
            )
        elif front.migrated_gate is not None and not is_recheck_record(front):
            gate = edges.get((front.migrated_gate.from_, front.migrated_gate.to))
            if gate is not None:
                accepted = front.status is Status1.accepted
                found.append(_LegacyGate(front.id, gate, accepted, None, (), traced=True))
    return found


def _effective(decisions: Mapping[str, Decision]) -> list[Decision]:
    return sorted(decisions.values(), key=_number)


def migrated_gate_approvals(decisions: Mapping[str, Decision]) -> list[DesignDecision]:
    """The design decisions that are a migrated record's former gate approvals, in id order: each accepted one
    that carries record migrate's migrated_gate trace (FR-039, FR-053). The trace is the only way to find one, from
    the record alone; a proposed, rejected or superseded decision is no approval. A decision's trace may name an edge
    the target profile doesn't gate: this lists it anyway, since nothing here reads the profile. A recheck decision
    is audit only and is no approval, whatever it traces."""
    return [
        decision.front
        for decision in _effective(decisions)
        if isinstance(decision.front, DesignDecision)
        and decision.front.status is Status1.accepted
        and decision.front.migrated_gate is not None
        and not is_recheck_record(decision)
    ]


def _decision_file(decision: Decision) -> str:
    return documents.decision_path(f"{decision.id}-{decision.slug}.md")


def _ungated_traces(decisions: Mapping[str, Decision], flow: Flow) -> tuple[Finding, ...]:
    """A warning for each effective design decision whose migrated_gate trace names an edge the target profile
    gates with no gate: it names no gate decision there, so it gives nothing and stays as it is. The finding names
    the decision and quotes nothing of its trace."""
    gated = {(edge.from_, edge.to) for edge in flow.edges if edge.gate is not None}
    return tuple(
        warning(TRACE_UNGATED, _decision_file(d), _TRACE_UNGATED, subject=d.id)
        for d in _effective(decisions)
        if isinstance(d.front, DesignDecision)
        and d.front.migrated_gate is not None
        and (d.front.migrated_gate.from_, d.front.migrated_gate.to) not in gated
    )


def owner_confirms(front: DesignDecision, owner: str | None) -> bool:
    """Whether `front` is the owner's confirmation: accepted, and its decision makers name the project owner. A
    record that names no owner has no owner confirmation."""
    return front.status is Status1.accepted and owner is not None and owner in (front.decision_makers or ())


def unscoped_acceptances(decisions: Mapping[str, Decision], owner: str | None) -> tuple[str, ...]:
    """Each effective accepted design decision with no `accepts` scope that no effective owner confirmation
    confirms, in id order: an acceptance that counts for no result until the owner confirms or scopes it (FR-071,
    ruling G4). A proposed, rejected or superseded decision, or one the owner didn't make, confirms nothing. A
    recheck decision is audit only: it is no acceptance and confirms nothing, so it is left out on both sides."""
    designs = [
        d.front
        for d in _effective(decisions)
        if isinstance(d.front, DesignDecision) and not is_recheck_record(d)
    ]
    confirmed = {key for front in designs if owner_confirms(front, owner) for key in front.confirms or ()}
    return tuple(
        front.id
        for front in designs
        if front.status is Status1.accepted and front.accepts is None and front.id not in confirmed
    )


def _migrates(front: _LegacyGate, kinds: dict[str, CommitmentKind], withdrawn: set[str]) -> bool:
    if front.gate not in kinds or not front.approved or front.id in withdrawn:
        return False
    if front.traced:  # the trace names its edge, never its version; a prototype gate never gives a brief
        return kinds[front.gate] is not CommitmentKind.brief
    return front.version is not None


def _sort_gates(
    fronts: Sequence[_LegacyGate], kinds: dict[str, CommitmentKind], held: set[str]
) -> tuple[list[_LegacyGate], list[KeptGate]]:
    """The approvals that migrate, and the gate decisions kept as they are. A void withdraws what it
    supersedes, so a withdrawn approval stays as it is. An approval a commitment already names is neither."""
    withdrawn = {key for f in fronts for key in f.withdraws}
    migrating: list[_LegacyGate] = []
    kept: list[KeptGate] = []
    for front in fronts:
        if front.id in held:
            continue
        if _migrates(front, kinds, withdrawn):
            migrating.append(front)
        else:
            kept.append(KeptGate(front.id, front.gate))
    return migrating, kept


def _named_basis(
    kind: CommitmentKind, version: str, scope: ApprovalScope | None, facts: MigrationFacts
) -> tuple[BasisItem, ...] | None:
    """A brief's or an approach's basis: the named subset of `scope`, with its fingerprints, or for an unscoped
    approval the items of the record `version` was built from. A scope item whose id no basis item takes, such as
    a scores id that isn't a candidate id, gives no basis."""
    if scope is not None:
        try:
            return basis_from_scope(kind, scope)
        except pydantic.ValidationError:
            return None
    record = facts.version_record(version)
    if record is None:
        return None
    return brief_items(record) if kind is CommitmentKind.brief else approach_items(record)


def _basis(
    kind: CommitmentKind, version: str, scope: ApprovalScope | None, facts: MigrationFacts
) -> tuple[BasisItem, ...] | None:
    """The basis of a `kind` commitment on `version`, each item once, or None when it can't be supplied."""
    if kind in (CommitmentKind.brief, CommitmentKind.approach):
        items = _named_basis(kind, version, scope, facts)
    else:
        sealed = facts.sealed_basis(kind, version)
        items = None if sealed is None else tuple(item.model_copy(deep=True) for item in sealed)
    if items is None:
        return None
    names = [item.item for item in items]
    return items if names and len(set(names)) == len(names) else None


def _migrated(
    approvals: Sequence[_LegacyGate], kinds: dict[str, CommitmentKind], facts: MigrationFacts
) -> tuple[Commitment, ...] | Unavailable:
    """The commitment each approval gives, naming it as its decision and its provenance (FR-069). A traced
    approval's version comes from the facts, since its trace names only its edge."""
    commitments = []
    for front in approvals:
        version = facts.migrated_gate_version(front.id) if front.traced else front.version
        basis = None if version is None else _basis(kinds[front.gate], str(version), front.scope, facts)
        if basis is None:
            return NOT_AVAILABLE
        commitments.append(
            Commitment(
                kind=kinds[front.gate], version=str(version), decision=front.id, basis=list(basis),
                migrated_from=front.id,
            )
        )  # fmt: skip
    return tuple(commitments)


def _state_matches(commitment: Commitment, state: CommitmentFacts, decisions: Mapping[str, Decision]) -> bool:
    same = (state.kind, state.version, state.decision) == (
        commitment.kind,
        commitment.version,
        commitment.decision,
    )
    # A migrated commitment is unconfirmed, so it is never current (FR-069): a state that says otherwise is wrong.
    migrated = commitment.migrated_from is not None
    # A commitment whose decision approves nothing, such as a recheck record, is never current either: record
    # validation refuses it (decision.not_approving) through the same check, `cites_approval`.
    unbacked = state.current and not cites_approval(commitment.decision, decisions)
    return same and not unbacked and (not migrated or (state.unconfirmed and not state.current))


def _states(
    every: Sequence[Commitment], facts: MigrationFacts, decisions: Mapping[str, Decision]
) -> JudgedCommitments | Unavailable:
    judged = facts.commitment_states(tuple(c.model_copy(deep=True) for c in every))
    if judged is None or len(judged.states) != len(every):
        return NOT_AVAILABLE
    if not all(_state_matches(c, s, decisions) for c, s in zip(every, judged.states, strict=True)):
        return NOT_AVAILABLE
    return JudgedCommitments(judged.version, tuple(s.model_copy(deep=True) for s in judged.states))


def _listed(values: Sequence[str] | None) -> tuple[str, ...] | Unavailable:
    return NOT_AVAILABLE if values is None else tuple(str(value) for value in values)


def _phase(flow: Flow, product: Product, states: JudgedCommitments | Unavailable) -> FlowPhase | Unavailable:
    if isinstance(states, Unavailable):
        return NOT_AVAILABLE
    make_and_test = bool(product.flow.make_and_test)
    shown = phase_of(flow, product.flow.stage, states.version, states.states, make_and_test=make_and_test)
    return NOT_AVAILABLE if shown is None else shown


def _proposed(product: Product, commitments: Sequence[Commitment]) -> dict[str, Any]:
    """`product` as data, naming the hybrid profile, with `commitments` appended to the ones it holds."""
    data = as_json(product)
    data["flow"]["definition"] = as_json(HYBRID)
    every = [*data["flow"].get("commitments", []), *map(as_json, commitments)]
    if every:
        data["flow"]["commitments"] = every
    else:  # the contract refuses an empty list (minItems 1): a record with no commitment has no key
        data["flow"].pop("commitments", None)
    return data


def _result_refusals(product: Product, commitments: Sequence[Commitment]) -> tuple[Finding, ...]:
    """A finding when the migrated product.yaml would break its contract or a commitment rule of validation,
    such as a frozen marker that names another version or decision than the latest freeze commitment. The finding
    quotes no value of the record."""
    try:
        data = _proposed(product, commitments)
        check_document(documents.PRODUCT, data)
        broken = commitment_rules.check(Product.model_validate(data))
    except (RecordError, pydantic.ValidationError):
        broken = True
    return (error(INVALID_RESULT, PRODUCT, _INVALID_RESULT),) if broken else ()


@dataclass(frozen=True)
class _Read:
    """What the judgment read through the anchor: product.yaml, the decisions and the digest of the project."""

    product: Product
    decisions: Mapping[str, Decision]
    project: str


def _plan(read: _Read, flow: Flow, facts: MigrationFacts) -> MigrationPreview:
    """The preview of a legacy record's migration to `flow`."""
    product, decisions = read.product, read.decisions
    kinds = _gate_kinds(flow)
    existing = tuple(product.flow.commitments or ())
    held = {key for c in existing for key in (c.decision, c.migrated_from) if key is not None}
    approvals, kept = _sort_gates(_gate_decisions(decisions, flow), kinds, held)
    commitments = _migrated(approvals, kinds, facts)
    states = (
        NOT_AVAILABLE
        if isinstance(commitments, Unavailable)
        else _states((*existing, *commitments), facts, decisions)
    )
    shown = MigrationPreview(
        PreviewStatus.ready,
        phase=_phase(flow, product, states),
        commitments=commitments,
        states=states,
        kept=tuple(kept),
        failed_versions=_listed(facts.failed_versions()),
        expected_checks=_listed(facts.newly_expected_checks()),
        unscoped_acceptances=unscoped_acceptances(decisions, product.owner),
        findings=_ungated_traces(decisions, flow),
        project=read.project,
    )
    missing = tuple(
        error(SECTION_NOT_AVAILABLE, PRODUCT, _MESSAGES[name])
        for name in _MESSAGES
        if getattr(shown, name) is NOT_AVAILABLE
    )
    invalid = () if isinstance(commitments, Unavailable) else _result_refusals(product, commitments)
    if invalid:
        findings = (*shown.findings, *missing, *invalid)
        return dataclasses.replace(shown, status=PreviewStatus.refused, findings=findings)
    if missing:
        return dataclasses.replace(
            shown, status=PreviewStatus.incomplete, findings=(*shown.findings, *missing)
        )
    return shown


def _refusal(failure: FlowFileError | RecordTooLargeError) -> tuple[Finding, ...]:
    return (failure.finding(),) if isinstance(failure, FlowFileError) else tuple(failure.findings())


def _record_paths(at: ProjectAnchor) -> tuple[str, ...]:
    """The files the judgment reads: product.yaml and every decision file, listed through the anchor."""
    return (PRODUCT, *decision_files(at))


def _read_through(at: ProjectAnchor, paths: Iterable[str]) -> dict[str, bytes | None]:
    return {path: read_confined(at, path) for path in paths}


def _parsed(files: Mapping[str, bytes | None]) -> tuple[Product, dict[str, Decision]]:
    """product.yaml and the decisions from `files`, the bytes the call read through its anchor, each checked
    against its contract. RecordError when one is absent, doesn't read or breaks its contract."""
    data = files.get(PRODUCT)
    if data is None:
        raise RecordMissingError(PRODUCT)
    product = document_from_text(documents.PRODUCT, decoded_text(PRODUCT, data))
    decisions: dict[str, Decision] = {}
    for path, data in files.items():
        if path == PRODUCT:
            continue
        if data is None:
            raise RecordMissingError(path)
        decision = decision_from_text(path.rsplit("/", 1)[1], decoded_text(path, data))
        if decision.id in decisions:
            raise RecordReadError(path, _DUPLICATE, code="decision.duplicate")
        decisions[decision.id] = decision
    return product, decisions


def _identity(at: ProjectAnchor) -> tuple[str, str]:
    found = os.fstat(at.fd)
    return str(found.st_dev), str(found.st_ino)


def _project(at: ProjectAnchor, product: Product) -> str:
    """The digest that binds a preview to its project: the record's product id and the folder the call read
    through, by its device and inode, so an identical copy elsewhere is another project."""
    device, inode = _identity(at)
    return canonical_sha256({"product": product.id, "device": device, "inode": inode})


def _judge(
    at: ProjectAnchor, files: Mapping[str, bytes | None], flow: Flow, facts: MigrationFacts
) -> MigrationPreview:
    """The preview of the project anchored at `at`, from `files`, the bytes the call read through `at`. Every
    read it makes goes through the anchor, never by reopening the project's path."""
    try:
        product, decisions = _parsed(files)
    except (FlowFileError, RecordTooLargeError) as failure:
        return _closed(PreviewStatus.refused, _refusal(failure))
    except RecordError as failure:
        return _closed(PreviewStatus.refused, error_findings(failure))
    definition = product.flow.definition
    if definition == HYBRID:
        return _closed(PreviewStatus.migrated)
    if definition is not None:
        return _closed(PreviewStatus.refused, (error(OTHER_PROFILE, PRODUCT, _OTHER_PROFILE),))
    return _plan(_Read(product, decisions, _project(at, product)), flow, facts)


def _names_anchor(at: ProjectAnchor) -> bool:
    """Whether the project's path still names the folder the call anchored."""
    try:
        found = os.stat(at.path)
    except OSError:
        return False
    return (str(found.st_dev), str(found.st_ino)) == _identity(at)


def _record_refusals(at: ProjectAnchor) -> tuple[Finding, ...]:
    """The findings of the whole record's contract read, which only reads by path: refused with `MOVED` unless
    the path names the anchored folder before and after it."""
    moved = (error(MOVED, documents.DESIGN, _MOVED),)
    if not _names_anchor(at):
        return moved
    # STUB(bhn-cisl): the record store's reader opens each document by path and follows a symbolic link at a
    # document that isn't a flow effect target, such as assembly.yaml, which FR-062 refuses; a confined, no-follow
    # read (read_confined) replaces it.
    read = read_evaluation_record(at.path)
    if not _names_anchor(at):
        return moved
    return read.findings if read.record is None else ()


def _judged_snapshot(at: ProjectAnchor, flow: Flow, facts: MigrationFacts) -> MigrationPreview:
    """The preview of the record as one committed state (spec 005, FR-081): the whole record's contract read and the
    bytes the judgment reads, inside one pass of the transaction-state check, read once more when a transaction
    started or committed during the pass. A journal open at a pass's start refuses with
    `record.transaction_open`, and a change during the last pass with `record.read_inconsistent`."""
    for _ in range(READ_PASSES):
        before = settled_transaction_state(at.path)
        refusals = _record_refusals(at)
        files = None if refusals else _read_through(at, _record_paths(at))
        if transaction_state(at.path) == before:
            return (
                _closed(PreviewStatus.refused, refusals) if files is None else _judge(at, files, flow, facts)
            )
    return _closed(PreviewStatus.refused, read_inconsistent().findings())


def preview(root: Path, flow: Flow, facts: MigrationFacts) -> MigrationPreview:
    """The read-only preview of the migration of the project at `root` to `flow`, the loaded hybrid profile. It
    writes nothing and takes no lock. The whole record must meet its contracts, and the judgment reads product.yaml
    and the decisions through the one anchored folder, as one committed state (`_judged_snapshot`)."""
    try:
        with project_anchor(root) as at:
            judged = _judged_snapshot(at, flow, facts)
            if not _names_anchor(at):  # replaced during the judgment, a provider read included
                return _closed(PreviewStatus.refused, (error(MOVED, documents.DESIGN, _MOVED),))
            return judged
    except (FlowFileError, RecordTooLargeError) as failure:
        return _closed(PreviewStatus.refused, _refusal(failure))
    except RecordError as failure:  # an open or unreadable record transaction state
        return _closed(PreviewStatus.refused, tuple(failure.findings()))


def _product_text(product: Product, commitments: Sequence[Commitment]) -> str:
    """The new text of `product.yaml`, in the order its keys had."""
    before = as_json(product)
    return render_yaml(ordered_like(_proposed(product, commitments), before))


def _decision(today: datetime.date) -> Decision:
    """The design decision that records the move. It commits, confirms and accepts nothing. The write boundary
    gives it its id."""
    front = DesignDecision(
        id="DR-001", kind="design", title=_TITLE, date=today.isoformat(), status=Status1.accepted
    )
    return Decision(slug=_SLUG, front=front, body=_BODY)


@dataclass(frozen=True)
class _Apply:
    flow: Flow
    facts: MigrationFacts
    check: PreviewCheck
    today: datetime.date


def _same_as(previewed: MigrationPreview) -> PreviewCheck:
    """The check of a caller that holds the preview it showed, `previewed`: `_refused_by` against it."""
    return lambda judged: _refused_by(judged, previewed)


def _refused_by(judged: MigrationPreview, previewed: MigrationPreview) -> tuple[Finding, ...]:
    """Why `migrate` doesn't write `judged`: it isn't ready, it is of another project than `previewed`, or it
    differs from it. None when it may write."""
    if judged.status is not PreviewStatus.ready:
        return judged.findings
    if judged.project != previewed.project:
        return (error(OTHER_PROJECT, PRODUCT, _OTHER_PROJECT),)
    if judged != previewed:
        return (error(PREVIEW_CHANGED, PRODUCT, _CHANGED),)
    return ()


def _apply(
    at: ProjectAnchor, session: WriteSession, files: Mapping[str, bytes | None], call: _Apply
) -> MigrationOutcome:
    """The migration's one commit through `session`, judged from `files`, the bytes it read through `at`."""
    judged = _judge(at, files, call.flow, call.facts)
    if set(_record_paths(at)) != set(files):
        return MigrationOutcome(judged, None, (error(CONFLICT, documents.DECISIONS_DIR, _FILES_CHANGED),))
    refused = call.check(judged)
    if refused or judged.status is not PreviewStatus.ready:
        return MigrationOutcome(judged, None, refused)
    invalid = _record_refusals(at)  # the whole record, as the preview judged it, under this call's anchor
    if invalid:
        return MigrationOutcome(judged, None, invalid)
    product, _ = _parsed(files)
    if isinstance(judged.commitments, Unavailable):  # a ready preview shows every section; fail closed anyway
        return MigrationOutcome(judged, None, judged.findings)
    written = session.commit(_decision(call.today), {PRODUCT: _product_text(product, judged.commitments)})
    return MigrationOutcome(judged, written, written.findings)


def migrate(
    boundary: WriteBoundary,
    flow: Flow,
    facts: MigrationFacts,
    previewed: MigrationPreview | PreviewCheck,
    *,
    today: datetime.date,
) -> MigrationOutcome:
    """Move the project to `flow`, the loaded hybrid profile, through `boundary` in one commit, dated `today`.

    It opens the project once and does every read through that folder. In one write session, under the flock, it
    settles a record journal, then lists the decision files, reads product.yaml and every
    decision file, and judges the preview again from those bytes. It refuses, writing nothing, unless that preview is `previewed`, the one its caller
    showed of this same project, or passes `previewed` when it is a `PreviewCheck`, every section is available, and
    the whole record still meets its contracts. A record that already runs under the hybrid profile
    gives no write and no finding. Every outcome carries what the session's settles found (`records`), and its
    write is the session's own commit, so it says whether the call wrote. A settle that refuses, `storage.busy`,
    or the journal recovery's own refusal, is the call's one result, with a refused preview, before any decision file is listed, any file is read or the preview is judged
    (PR #184 review r4, P1). A file the session's read refuses, such as a folder named like a decision file, is a
    refused outcome that still carries the settles' notices (S13 review r2)."""
    check = _same_as(previewed) if isinstance(previewed, MigrationPreview) else previewed
    call = _Apply(flow, facts, check, today)
    with project_anchor(boundary.root) as at:
        bound = dataclasses.replace(boundary, root=at)
        try:
            with bound.write(_record_paths, read=read_confined) as session:
                outcome = _apply(at, session, session.state.files, call)
                return dataclasses.replace(outcome, records=session.state.records)
        except JournalRefusedError as refusal:  # before any listing, read or judgment: the call's one result
            refused = tuple(refusal.findings())
            return MigrationOutcome(_closed(PreviewStatus.refused, refused), None, refused)
        except (
            SnapshotReadError
        ) as refusal:  # after the settles: their notices are kept with the read's refusal
            return _read_refused(refusal)


def _read_refused(refusal: SnapshotReadError) -> MigrationOutcome:
    """The refused outcome of a session read that failed with a file's own refusal, carrying the settles' notices
    (`refusal.records`); any other failure of the read raises as it is."""
    failure = refusal.failure
    if not isinstance(failure, (FlowFileError, RecordTooLargeError)):
        raise failure
    refused = _refusal(failure)
    return MigrationOutcome(_closed(PreviewStatus.refused, refused), None, refused, records=refusal.records)
