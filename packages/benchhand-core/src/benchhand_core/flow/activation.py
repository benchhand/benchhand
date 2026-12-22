# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The activation of each flow slot, built from the validated record, the gate decisions, the sealed version's
check results and the effective policy (spec 001, research R2; data-model.md, "Flow activation").

Every instance is a generated `Flow.Activation` model, so it meets the contract by construction, and `bindings`
gives the variables the CEL program reads. Nothing is cached: each call reads its inputs again (SC-009).
"""

from __future__ import annotations

import datetime
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field, replace
from pathlib import Path

from benchhand_contracts.base import ContractModel
from benchhand_contracts.models.flow.activation_schema import (
    AnswerFacts,
    BomFacts,
    CommitmentFacts,
    CommitmentStates,
    ConceptFacts,
    CritiqueFacts,
    DecisionFacts,
    DecisionRecords,
    DrawingFacts,
    EdgeActivation,
    ExpectedCheckFacts,
    FastCheckFacts,
    FindingFacts,
    FullCheckFacts,
    GateActivation,
    GateFacts,
    Iteration,
    LightReviewFacts,
    MadePartFacts,
    ManufacturingOutputsFacts,
    OutputFacts,
    Presence,
    ProfileFacts,
    ProfileFinding,
    ProfileSettingFacts,
    ProvisionalFacts,
    RecordFacts,
    RecordFlowFacts,
    RequirementFacts,
    ResultFacts,
    ResultOutcome,
    SelectionFacts,
    SweepFacts,
    UnconfirmedDecisions,
    VersionFacts,
)
from benchhand_contracts.models.flow.flow_schema import FlowPhase, TransitionRequest
from benchhand_contracts.models.record.common_schema import Outcome
from benchhand_contracts.models.record.decision_schema import Status
from benchhand_contracts.models.version.parts_schema import SealedPart, VersionPartsPayload

from benchhand_core.flow.cel import FlowCel
from benchhand_core.flow.commitment_facts import BasisHistory, commitment_facts
from benchhand_core.flow.decision_request import IntervalAcceptance, IntervalFacts, accepting_decision
from benchhand_core.flow.expected import SealedBundle, applicable_status, credited_check, failed_checks
from benchhand_core.flow.facts import FactReader
from benchhand_core.flow.gates import (
    DerivedGate,
    Edge,
    VersionChecks,
    decided_gates,
    effective_gate_decisions,
    gate_states,
    judged_on,
    previous_human_gate,
)
from benchhand_core.flow.interval_credit import accepted_interval_version
from benchhand_core.flow.item_states import ItemStates
from benchhand_core.flow.merge import gate_requirements
from benchhand_core.flow.phase import phase_of
from benchhand_core.flow.policy import EffectivePolicy
from benchhand_core.flow.routing import RoutedFindings
from benchhand_core.flow.sealed_bundles import scope_notices, version_bundles, version_outputs
from benchhand_core.flow.snapshot import sealed_record
from benchhand_core.flow.unconfirmed import unconfirmed_decision_ids
from benchhand_core.flow.version_findings import version_findings
from benchhand_core.gateflow.definition import LoadedFlow
from benchhand_core.record.evidence.assess import replacement_evidence
from benchhand_core.record.evidence.built import FULL_CHECK_BUNDLE, BuiltVersion, BundleKind, Packet
from benchhand_core.record.evidence.reader import (
    BuiltVersionChangedError,
    BuiltVersionError,
    BuiltVersionManifestError,
    VersionRef,
    label_of,
    read_built_version,
)
from benchhand_core.record.evidence.view import view
from benchhand_core.record.evidence.waivers import service_class
from benchhand_core.record.finding import Finding, Severity
from benchhand_core.record.model import Record, approves_profile_answers, as_json, cites_approval
from benchhand_core.record.profile import conflicts
from benchhand_core.record.profile.check import check_profile
from benchhand_core.record.reconcile import bom_reconciled, made_part_outputs
from benchhand_core.record.rules.assembly import AssemblyTooLargeError
from benchhand_core.storage.layout import ProjectLayout
from benchhand_core.storage.parts import NOT_SEALED, PartsRefusedError, read_version_parts

__all__ = [
    "FAILED_NOT_DERIVED",
    "FULL_CHECK_BUNDLE",
    "BundleReads",
    "GateContext",
    "GateInputs",
    "SealedVersion",
    "answer_facts",
    "bindings",
    "commitment_states",
    "edge_activation",
    "frozen_sealed",
    "gate_activation",
    "gate_context",
    "gate_phase",
    "interval_acceptances",
    "interval_facts",
    "open_profile_findings",
    "profile_settings",
    "read_sealed_version",
    "record_facts",
    "refused_sealed_version",
    "routed_versions",
    "sealed_refusal",
    "sealed_version",
]

# The bundle folder whose packet is the version's full check (lead ruling, bhn-bmzl Q1): built.FULL_CHECK_BUNDLE.

# flow/activation requires `full_check.sweep` with its `unproved_intervals` and `version.drawings`, so neither can be
# left absent while it isn't assessed, and an empty list would read as assessed with none. One unproved interval
# makes `full_check.sweep.unproved_intervals.size() == 0` fail, and one unpublished drawing makes
# `version.drawings.all(d, d.published)` fail. A presence-style predicate such as `version.drawings.size() > 0` would
# hold on them, so no shipped step may use one.
# STUB(bhn-mol-g7o.20): the full check's sweep isn't assessed yet.
_SWEEP_NOT_ASSESSED = "sweep.not_assessed"
# STUB(bhn-mol-g7o.21): no drawing publication is read yet.
_DRAWING_NOT_ASSESSED = DrawingFacts(id="drawings.not_assessed", published=False)
# A sealed bundle no fast check can be credited with (`expected.credited_check`) leaves the fast checks incomplete,
# so this one failing, stale check replaces them all: `all(c, c.status == "pass" && c.current)` fails, and so does
# an `exists` on any check id.
_FAST_CHECKS_INCOMPLETE = FastCheckFacts(id="fast_checks.incomplete", status=Outcome.fail, current=False)
# The failed checks can't be told when a bundle's manifest doesn't read or a failed bundle's check can't be told
# (`expected.failed_checks` gives None): this one stands for them, so `version.failed.size() == 0` fails and the
# transition refuses every step on the version. A stale bundle's result isn't read, and the stale bundle already
# keeps every step on its version from passing, so it adds none.
FAILED_NOT_DERIVED = "failed.not_derived"
# STUB(bhn-bdbzh): `expected.match_expected` derives the expected checks and their results from the merged
# checks_by_iteration outputs, which nothing evaluates on a version yet, and the provisional step's prerequisites
# fill provisional_checks, whose absence fails closed. An empty list would read as a version that
# expects no check, so one expected check that isn't present and one missing result stand for them.
_EXPECTED_NOT_DERIVED = ExpectedCheckFacts(
    check="expected_checks.not_derived",
    iteration=Iteration.full,
    present=False,
    bound=False,
    sealed=False,
    complete=False,
)
_RESULTS_NOT_DERIVED = ResultFacts(
    check="results.not_derived",
    bundle=".benchhand/sealed/checks/results.not_derived",
    obligation="results.not_derived@product",
    outcome=ResultOutcome.missing,
    due=True,
    in_scope=True,
    accepted_not_verified=False,
)


def bindings(activation: ContractModel) -> dict[str, object]:
    """The CEL variables of `activation`: its JSON form, without the fields it leaves absent."""
    return activation.model_dump(mode="json", by_alias=True, exclude_none=True)


def answer_facts(
    request: TransitionRequest, provisional: ProvisionalFacts | None, accepts_intervals: str | None = None
) -> AnswerFacts:
    """The approval in a human step's request. Only an approval with the user's quoted words approves: no
    approval, a blank quote or a VOID reads `approved: false` (FR-012). The request contract already refuses a
    blank quote; the strip keeps that true here too. The request names no provisional decision: it cites the one
    the activation resolves by gate and version (spec 012, FR-010), and none when none resolves, so a human
    requirement that needs it fails closed. Nor does it name the decision that accepts the full sweep's unproved
    intervals: it cites `accepts_intervals`, the one the engine supplies from the record (FR-011), when one does."""
    quote = request.approval.quote.strip() if request.approval is not None else ""
    approved = request.decision != "void" and quote != ""
    cites = [provisional.id] if provisional is not None else []
    if accepts_intervals is not None:
        cites.append(accepts_intervals)
    return AnswerFacts(present=True, approved=approved, cites=cites)


def _selection_decided(record: Record) -> bool:
    """Whether the selection's assessment cites an approving decision (`cites_approval`): an id that names no
    decision, or one that approves nothing such as a recheck record, gives the gate no credit (spec 013, FR-043)."""
    selection = record.manufacturing.get("selection")
    assessment = getattr(selection, "assessment", None)
    return assessment is not None and cites_approval(assessment.decision, record.decisions)


def frozen_sealed(root: Path, record: Record) -> bool:
    """Whether `record`, the current record of the project at `root`, holds a freeze whose decision approves
    (`cites_approval`, the check record validation reports a non-approving freeze citation by; spec 013, FR-043)
    on a version spec 003's sealed-version reader reads (`read_version_parts`, 003 FR-016) with the manifest sha256
    the marker names. A collided label, a build only staged, a version only under the prototype's hw/ (the owner's
    cut of 2026-12-16 deletes it with no migration) or one whose manifest has another digest now is no freeze."""
    frozen = record.product.flow.frozen
    if frozen is None or not cites_approval(frozen.decision, record.decisions):
        return False
    try:
        identity = _read_identity(root, record, frozen.version, legacy_record=False)
    except PartsRefusedError:
        return False
    return identity.manifest_sha256 == frozen.manifest_sha256


def open_profile_findings(root: Path) -> tuple[Finding, ...]:
    """The open findings of spec 005's profile check of the project at `root` (`check_profile`, FR-059): each
    finding of severity error. A warning, such as `profile.storage_superseded`, is no open finding: in the record only
    a finding of severity error keeps a pass from counting (spec 005, FR-087 and the bought-part decision table)."""
    return tuple(found for found in check_profile(root) if found.severity is Severity.error)


def profile_settings(record: Record) -> list[ProfileSettingFacts]:
    """The settings of `record`'s approved flow profile that the shipped rule lists read (data-model.md, RecordFacts
    `flow.profile`, "the approved profile's settings"): one for each answer spec 005's profile check reads as turning
    a check off or making it light (`conflicts.off_answers`, FR-009), each `turns_check_off`. A light answer counts as
    off, as the profile check's regulated-rigor conflict counts it. The settings are the approved profile's only when
    the decision `flow.profile.decision` cites is recorded, approves (`cites_approval`), carries the subject
    `product.flow.profile` and approved the answers the profile holds now: its `subject_digest` is the current
    profile's (`approves_profile_answers`), all of which the profile recording sets (spec 005, FR-005). An approving
    status alone can't tell the profile's own decision from an unrelated accepted one, and a profile edited after its
    decision, or an old citation kept beside a later recording's answers, holds answers the decision never approved,
    so such a citation lists none, and a rule that tests for an off setting finds none (fail closed). A stale
    citation is the profile check's `profile.decision_stale`. The profile check's findings, its regulated-rigor
    conflicts included (`profile.conflict`), stay in `profile.findings`, which refuses every gate from specify on
    (FR-059). A product with no profile has none."""
    flow_profile = record.product.flow.profile
    decision = flow_profile.decision if flow_profile is not None else None
    if decision is None or not cites_approval(decision, record.decisions):
        return []
    product = as_json(record.product)
    if not approves_profile_answers(record.decisions[decision].front, product):
        return []
    profile = conflicts.Record(product=product)
    return [ProfileSettingFacts(turns_check_off=True) for _answer in conflicts.off_answers(profile)]


def record_facts(
    record: Record,
    facts: FactReader,
    profile: Sequence[Finding],
    sealed: SealedVersion | None = None,
    *,
    frozen: bool,
) -> RecordFacts:
    """The record facts the shipped flow reads, derived from the validated `record` (data-model.md,
    RecordFacts). `profile` is the open profile findings (`open_profile_findings`), which the shipped flow blocks
    the edge out of specify and every later gate on (FR-059), and `flow.profile` the profile's settings
    (`profile_settings`), both from spec 005's profile check. `bom.reconciled` and each made part's
    `manufacturing_outputs.complete` are `record.reconcile`'s: the BOM against the assembly, and the made part's
    outputs in the `sealed` version as spec 003's reader gave its parts, against each part's model source as it reads
    now; with no version (None), as on an edge, or one whose parts didn't read, no made part's outputs are complete
    (fail closed). `frozen` is whether the record's freeze stands on a sealed version (`frozen_sealed`)."""
    requirements = [
        RequirementFacts(
            id=req.id, binds_visibility=getattr(req.verification.step, "value", None) == "visibility"
        )
        for req in record.requirements.requirements
    ]
    made = made_part_outputs(
        record, None if sealed is None else sealed.parts, {} if sealed is None else sealed.geometry
    )
    return RecordFacts(
        use_case=Presence(present=record.product.use_case.status.value != "unknown"),
        requirements=requirements,
        interfaces=Presence(present=True),
        selection=SelectionFacts(
            decision=Presence(present=_selection_decided(record)), current=facts.selection_current()
        ),
        concept=ConceptFacts(handoff=facts.concept_handoff()),
        bom=BomFacts(reconciled=bom_reconciled(record)),
        made_parts=[
            MadePartFacts(pn=pn, manufacturing_outputs=ManufacturingOutputsFacts(complete=complete))
            for pn, complete in made.items()
        ],
        frozen=Presence(present=frozen),
        flow=RecordFlowFacts(profile=profile_settings(record)),
        profile=ProfileFacts(findings=[ProfileFinding(code=found.code) for found in profile]),
    )


@dataclass(frozen=True)
class SealedVersion:
    """What the gates read of one sealed version: its facts, its full check when it has one, the kinds of its
    check bundles whose sealed content can't be confirmed (`StaleBundle`), and the project paths of its fast checks'
    result files, which the provisional step's decision cites as its evidence (spec 012, FR-022). A stale bundle
    never reads as absent: a stale full check forms or keeps a pending VOID, any stale bundle voids an approval on
    the version and keeps a provisional gate from `full_passed` there (ADR-0026, amendment of 2026-12-16).
    `evidence` is the fast checks' result files and `full_evidence` the full check's packet, which a staged gate's
    human step cites (FR-032). `packets` are the version's check packets, whose findings `routed_versions` routes.
    `replacements` are the ledger entry ids the evidence assessor takes as replacement evidence on the version
    (`assess.replacement_evidence`); none for a version not read from its folder, so no resolution rests on them.
    `parts` are the version's parts as spec 003's sealed-version reader lists them (`read_version_parts`), whose
    outputs judge each made part's manufacturing outputs; None when they weren't read or the reader refused.
    `geometry` maps each part to the sha256 of its model source as it reads now, against which each sealed part's
    `source_sha256` is judged; none for a version not read from its folder, so no part's outputs are complete.
    `escalated` are the version's open findings that go to chat for the owner (`routing.RoutedFindings.escalated`),
    which `routed_versions` fills and the next actions name (FR-070). `scoped` are the engine's information
    notices of its rows out of scope (`sealed_bundles.scope_notices`; FR-020, FR-021): kept apart from the packets'
    findings, so no gate reads them in `version.findings` and none asks the owner, and shown on the call's
    result."""

    version: VersionFacts
    full_check: FullCheckFacts | None
    stale: frozenset[BundleKind] = frozenset()
    evidence: tuple[str, ...] = ()
    full_evidence: tuple[str, ...] = ()
    packets: tuple[Packet, ...] = ()
    replacements: frozenset[str] = frozenset()
    parts: tuple[SealedPart, ...] | None = None
    geometry: Mapping[str, str | None] = field(default_factory=dict)
    escalated: tuple[FindingFacts, ...] = ()
    scoped: tuple[Finding, ...] = ()

    @property
    def checks(self) -> VersionChecks:
        """What the gate replay reads of this version's check bundles."""
        return VersionChecks(self.full_check, self.stale)


def _is_full_bundle(label: str, bundle: str) -> bool:
    folder, _, name = bundle.rpartition("/")
    return name == FULL_CHECK_BUNDLE and folder.rsplit("/", 1)[-1] == label


def _full_status(packet: Packet, bundles: Sequence[SealedBundle] | None) -> Outcome:
    """The status a gate reads for the full check of `packet`: the one its sealed bundle's applicable rows show
    (`expected.applicable_status`), so a fail known outside the version's scope blocks nothing (FR-072); the status
    the packet claims when its bundle wasn't read, and unknown for a status that is no outcome, such as
    not_assessed."""
    found = next((bundle for bundle in bundles or () if bundle.path == packet.bundle), None)
    status = None if found is None else applicable_status(found)
    try:
        return Outcome(packet.data["result"] if status is None else status)
    except ValueError:
        return Outcome.unknown


def _full_check(
    label: str, packets: Sequence[Packet], bundles: Sequence[SealedBundle] | None
) -> FullCheckFacts | None:
    """The full check of `label`: the packet of its `full` bundle, with the status its applicable rows show
    (`_full_status`). A packet of another version never counts (FR-015)."""
    for packet in packets:
        if _is_full_bundle(label, packet.bundle):
            return FullCheckFacts(
                status=_full_status(packet, bundles),
                version=label,
                cases=[],
                sweep=SweepFacts(unproved_intervals=[_SWEEP_NOT_ASSESSED]),
            )
    return None


def _fast_check(bundle: SealedBundle, manifest_sha256: str | None) -> FastCheckFacts | None:
    """`bundle` as the fast check that produced it (`expected.credited_check`), with the status its applicable rows
    show (`expected.applicable_status`), current when it is bound to the version's manifest and its seal verified;
    None when no check is credited with it or its status is no outcome."""
    check = credited_check(bundle)
    try:
        status = Outcome(applicable_status(bundle))
    except ValueError:
        return None
    if check is None:
        return None
    current = manifest_sha256 is not None and bundle.seal_verified
    return FastCheckFacts(
        id=check, status=status, current=current and bundle.version_manifest_sha256 == manifest_sha256
    )


def _fast_checks(
    label: str, bundles: Sequence[SealedBundle] | None, manifest_sha256: str | None, stale: bool
) -> list[FastCheckFacts]:
    """Each bundle but the version's `full` as the fast check that produced it, never the one its folder names alone
    (FR-072); only `_FAST_CHECKS_INCOMPLETE` when the bundles weren't read, a fast check bundle is `stale`, or a
    bundle is credited to no check, such as one that matches several checks and records none, so no check is judged
    on a partial set."""
    if stale or bundles is None:
        return [_FAST_CHECKS_INCOMPLETE]
    fast = []
    for bundle in bundles:
        if _is_full_bundle(label, bundle.path):
            continue
        found = _fast_check(bundle, manifest_sha256)
        if found is None:
            return [_FAST_CHECKS_INCOMPLETE]
        fast.append(found)
    return fast


def _failed(bundles: Sequence[SealedBundle] | None, manifest_sha256: str | None) -> list[str]:
    """The checks with a failed applicable result on the version (`expected.failed_checks`), or
    `FAILED_NOT_DERIVED` when they can't be told."""
    found = None if bundles is None else failed_checks(bundles, manifest_sha256)
    return [FAILED_NOT_DERIVED] if found is None else list(found)


@dataclass(frozen=True)
class BundleReads:
    """What one version's sealed bundles and outputs read as: the sealed bundle of each of its check packets
    (`sealed_bundles.version_bundles`), None when they weren't read, and its outputs
    (`sealed_bundles.version_outputs`)."""

    bundles: tuple[SealedBundle, ...] | None = None
    outputs: tuple[OutputFacts, ...] = ()


def sealed_version(
    label: str,
    manifest_sha256: str | None,
    packets: Sequence[Packet],
    stale: frozenset[BundleKind] = frozenset(),
    reads: BundleReads = BundleReads(),  # noqa: B008 - frozen, so one shared default is safe
) -> SealedVersion:
    """The facts of one sealed version, from its check `packets` and what their bundles and the version's outputs
    read as (`reads`; no bundle read by default, so its fast checks are incomplete). `stale` holds the kinds of its bundles whose sealed content can't be
    confirmed: a stale fast or partial bundle also makes the fast checks incomplete. No `manifest_sha256` (a linked manifest, never read) reads as unsealed.

    Each bundle but `full` is the fast check that produced it (`_fast_checks`), and the failed checks are
    `expected.failed_checks`'s. `full` is the full check, with no cases and a sweep not assessed, and the version has
    a drawing not assessed; the expected checks and their results are not derived either (`_EXPECTED_NOT_DERIVED`).
    `findings` is filled by `gate_context`, which routes them over every version it reads, and an absent
    `provisional_checks` fails closed."""
    unread = bool(stale - {BundleKind.full})
    facts = VersionFacts(
        label=label,
        manifest_sha256=manifest_sha256,
        fast_checks=_fast_checks(label, reads.bundles, manifest_sha256, unread),
        drawings=[_DRAWING_NOT_ASSESSED],
        failed=_failed(reads.bundles, manifest_sha256),
        outputs=list(reads.outputs),
        expected_checks=[_EXPECTED_NOT_DERIVED],
        results=[_RESULTS_NOT_DERIVED],
    )
    evidence = tuple(
        f"{packet.bundle}/result.json"
        for packet in packets
        if packet.bundle.rsplit("/", 1)[-1] != FULL_CHECK_BUNDLE
    )
    full = tuple(
        f"{packet.bundle}/result.json" for packet in packets if _is_full_bundle(label, packet.bundle)
    )
    return SealedVersion(
        facts,
        _full_check(label, packets, reads.bundles),
        stale,
        evidence,
        full_evidence=full,
        packets=tuple(packets),
    )


# A version no packet of which is read, as every kind of its check bundles is stale: no bundle adds a failed check.
_NOTHING_READ = BundleReads(bundles=())


def refused_sealed_version(label: str, refused: BuiltVersionError) -> SealedVersion | None:
    """What built `label`, whose read refused as `refused`, gives the gates: a folder that doesn't match its manifest
    (ADR-0026, amendment of 2026-12-16), or a manifest that is there but doesn't read or breaks its contract, such
    as a malformed `carried` list (review delta1 of bhn-nshgn), is no packet read and every kind of its check
    bundles stale, never not built; any other refusal is not built (None)."""
    if isinstance(refused, BuiltVersionChangedError):
        return sealed_version(label, refused.manifest_sha256, (), frozenset(BundleKind), _NOTHING_READ)
    if isinstance(refused, BuiltVersionManifestError):
        return sealed_version(label, None, (), frozenset(BundleKind), _NOTHING_READ)
    return None


def read_sealed_version(
    root: Path, record: Record, label: VersionRef, *, legacy_record: bool = False
) -> SealedVersion | None:
    """Sealed `label` of the project at `root`. The version, its manifest sha256 and its parts are read through
    spec 003's sealed-version reader (`read_version_parts`, 003 FR-016, FR-054): a label that no version is sealed
    under, such as a build only staged under `.benchhand/staging/`, is not built (None), as with `legacy_record`
    off, the record-migration flag the edge decided, for a version whose sealed history lies under hw/. Its check
    bundles are read as the evidence service reads them: only those bound to its sealed manifest, so staged results
    that no seal carries never count (lead 007-Q1). A refused evidence read is `refused_sealed_version`'s. Any other
    refusal of spec 003's reader, such as a collided label, or a manifest digest that differs between the two reads,
    leaves the version unsealed with every kind of its check bundles stale, so nothing on it is credited (fail
    closed), as does a bundle manifest the bundle reread refuses (`version_bundles`), such as one changed since the
    evidence read. `label` may be the version's folder as another read of the same call checked it."""
    name = label_of(label)
    identity = _sealed_identity(root, record, name, legacy_record=legacy_record)
    if identity is None:
        return None
    try:
        built = read_built_version(root, record, label, shipped_guidelines=None, legacy_record=legacy_record)
    except BuiltVersionError as refused:
        return refused_sealed_version(name, refused)
    if isinstance(identity, PartsRefusedError) or identity.manifest_sha256 != built.manifest_sha256:
        return sealed_version(name, None, (), frozenset(BundleKind), _NOTHING_READ)
    stale = frozenset(bundle.kind for bundle in built.stale_bundles)
    service = _sealed_class(root, record, label, identity.manifest_sha256, legacy_record=legacy_record)
    reads = BundleReads(version_bundles(root, built.packets, service), version_outputs(identity))
    stale = frozenset(BundleKind) if reads.bundles is None else stale
    found = sealed_version(built.label, identity.manifest_sha256, built.packets, stale, reads)
    return replace(
        found,
        replacements=_replacements(record, built),
        parts=tuple(identity.parts),
        geometry=dict(built.current_geometry),
        scoped=scope_notices(reads.bundles, service),
    )


def _sealed_class(
    root: Path, record: Record, label: VersionRef, manifest_sha256: str, *, legacy_record: bool
) -> str | None:
    """The known service class of the record sealed `label` was built from (`waivers.service_class`), which its
    bundles' rows are scoped by (FR-072); None when its snapshot doesn't read, the version read again isn't the one
    with `manifest_sha256`, whose packets the rows are, or the class isn't known, so every row stays in scope.
    `label` may be the folder another read of the same call checked, so it is hashed once."""
    sealed = sealed_record(root, record, label, legacy_record=legacy_record, manifest_sha256=manifest_sha256)
    return None if sealed is None else service_class(view(sealed))


def _read_identity(root: Path, record: Record, label: str, *, legacy_record: bool) -> VersionPartsPayload:
    """Sealed `label` as spec 003's sealed-version reader reads it, with each output's presence under the record's
    storage choice; `PartsRefusedError` when the reader refuses it."""
    storage = record.product.storage
    choice = None if storage is None else storage.sealed_binaries
    layout = ProjectLayout(root, legacy_record=legacy_record)
    return read_version_parts(layout, version=label, sealed_binaries=choice).payload


def sealed_refusal(
    root: Path, record: Record, label: str, *, legacy_record: bool = False
) -> tuple[Finding, ...]:
    """The findings with which spec 003's sealed-version reader refuses `label` of the project at `root`
    (`read_version_parts`): a collided label (`version.label_collision`), a label no version is sealed under, such
    as a build only staged (`version.not_sealed`), or a version whose manifest or listed outputs don't verify.
    Empty when the reader accepts the version, the only one an approval may bind (FR-066, FR-068)."""
    try:
        _read_identity(root, record, label, legacy_record=legacy_record)
    except PartsRefusedError as refused:
        return tuple(refused.findings)
    return ()


def _sealed_identity(
    root: Path, record: Record, label: str, *, legacy_record: bool
) -> VersionPartsPayload | PartsRefusedError | None:
    """Sealed `label` as `_read_identity` reads it; None when no version is sealed under `label`, and the refusal
    when the reader refuses it."""
    try:
        return _read_identity(root, record, label, legacy_record=legacy_record)
    except PartsRefusedError as refused:
        if all(found.code == NOT_SEALED for found in refused.findings):
            return None
        return refused


def _replacements(record: Record, built: BuiltVersion) -> frozenset[str]:
    """The ledger entry ids the evidence assessor takes as replacement evidence on `built`; none for a record past
    the size budget, which the assessor refuses. Today's date only judges a ledger waiver's validity, and a waived
    entry never stands as replacement evidence, so no pass turns on it."""
    try:
        return replacement_evidence(record, built, datetime.date.today())
    except AssemblyTooLargeError:
        return frozenset()


def interval_acceptances(record: Record) -> tuple[IntervalAcceptance, ...]:
    """Each decision of `record` that accepts the unproved between-sample intervals of a version's full sweep, with
    that version, in id order (spec 012, FR-011, FR-051): an accepted design decision with an
    `accepts_unproved_intervals` scope (`accepted_interval_version`, the resolver the replay reads too). A proposed,
    rejected or superseded one accepts nothing."""
    found = []
    for decision in sorted(record.decisions.values(), key=lambda d: d.id):
        version = accepted_interval_version(decision)
        if version is not None:
            found.append(IntervalAcceptance(id=decision.id, version=version))
    return tuple(found)


def interval_facts(record: Record, full: FullCheckFacts | None) -> IntervalFacts | None:
    """What the full check `full` left of the between-sample intervals, with the record's acceptances of them; None
    when there is no full check or sweep, and while the sweep isn't assessed: an acceptance never stands in for a
    sweep that wasn't run (fail closed)."""
    sweep = None if full is None else full.sweep
    if sweep is None or _SWEEP_NOT_ASSESSED in sweep.unproved_intervals:
        return None
    return IntervalFacts(left=bool(sweep.unproved_intervals), acceptances=interval_acceptances(record))


def _decision_facts(record: Record) -> DecisionRecords:
    """Each decision of the record, on its version: a gate decision's `version`, and the version an accepted
    decision accepts the unproved intervals of, which it marks `accepts_unproved_intervals` (FR-011)."""
    accepted = {found.id: found.version for found in interval_acceptances(record)}
    items = [
        DecisionFacts(
            id=d.id,
            version=accepted.get(d.id, getattr(d.front, "version", None)),
            accepts_unproved_intervals=d.id in accepted,
        )
        for d in sorted(record.decisions.values(), key=lambda d: d.id)
    ]
    return DecisionRecords(items=items)


def _provisional(flow: LoadedFlow, record: Record, gate: str, label: str | None) -> ProvisionalFacts | None:
    """The gate's latest effective provisional decision on version `label`, as the gate replay counts them."""
    found = [
        front
        for front in effective_gate_decisions(flow, record)
        if front.gate == gate and front.status is Status.provisional and front.version == label
    ]
    return ProvisionalFacts(id=found[-1].id) if found and label is not None else None


@dataclass(frozen=True)
class GateInputs:
    """What one call derives its gate states from: the flow, the record, the effective policy, the late facts and
    the open profile findings."""

    flow: LoadedFlow
    record: Record
    policy: EffectivePolicy
    facts: FactReader
    states: ItemStates | None = None
    """The item states of the record as it reads now (spec 012), which the commitments' currency is judged on; None
    when they weren't read, so no brief or approach is current."""
    history: BasisHistory = field(kw_only=True)
    """The basis items of the sealed versions since each commitment (`commitment_facts.BasisHistory`,
    `sealed_basis.sealed_history`): a commitment whose history gives None is never current, and its staleness is
    unknown."""
    frozen: bool = field(kw_only=True)
    """Whether the record's freeze stands on a version spec 003 sealed (`frozen_sealed`)."""
    profile: tuple[Finding, ...] = field(kw_only=True)
    """The open findings of spec 005's profile check of the project (`open_profile_findings`, FR-059)."""


@dataclass(frozen=True)
class GateContext:
    """What every gate activation of one call reads: the flow, the record, the effective policy, the derived
    gate states, the late facts and the open profile findings."""

    flow: LoadedFlow
    record: Record
    policy: EffectivePolicy
    gates: tuple[DerivedGate, ...]
    facts: FactReader
    states: ItemStates | None = None
    history: BasisHistory = field(kw_only=True)
    frozen: bool = field(kw_only=True)
    profile: tuple[Finding, ...] = field(kw_only=True)
    escalated: Mapping[str, tuple[FindingFacts, ...]] = field(default_factory=dict, kw_only=True)
    """By label, the open findings of each version the call read that go to chat for the owner
    (`SealedVersion.escalated`; FR-070)."""
    scoped: Mapping[str, tuple[Finding, ...]] = field(default_factory=dict, kw_only=True)
    """By label, the engine's information notices of the rows out of scope on each version the call read
    (`SealedVersion.scoped`; FR-020, FR-021), which no gate reads and which ask the owner nothing."""


def commitment_states(context: GateContext) -> list[CommitmentFacts]:
    """The state of every commitment the record holds, in its order; none under the legacy profile, which has no
    phases and binds no commitment (`CommitmentStates`)."""
    if not context.flow.flow.phases:
        return []
    commitments = context.record.product.flow.commitments or []
    return commitment_facts(context.record, commitments, context.states, context.history)


def gate_activation(
    context: GateContext,
    gate_id: str,
    sealed: SealedVersion | None = None,
    request: TransitionRequest | None = None,
    edge: Edge | None = None,
) -> GateActivation:
    """What a requirement of `gate_id` sees, on `sealed` when the step is on a version. `request` is the human
    step's approval; the other steps have none. `edge` is the transition through the gate the step judges: in
    `gates`, the gate reads approved only by a decision for `edge`, and by none when it is None for a gate on an
    edge (FR-017)."""
    derived = next(gate for gate in context.gates if gate.id == gate_id)
    judged = tuple(judged_on(gate, edge) if gate.id == gate_id else gate for gate in context.gates)
    label = sealed.version.label if sealed is not None else None
    light = context.facts.light_reviews(label) if label is not None else None
    provisional = _provisional(context.flow, context.record, gate_id, label)
    full = sealed.full_check if sealed is not None else None
    cited = accepting_decision(interval_facts(context.record, full), label)
    return GateActivation(
        gate=GateFacts(id=derived.id, kind=derived.kind, stage=derived.stage),
        version=sealed.version if sealed is not None else None,
        full_check=full,
        light_review=light if light is not None else LightReviewFacts(),
        prev_human_gate=previous_human_gate(context.gates, gate_id),
        policy=context.policy.facts(gate_id),
        answer=answer_facts(request, provisional, cited) if request is not None else None,
        provisional=provisional,
        decisions=_decision_facts(context.record),
        gates=gate_states(judged),
        record=record_facts(context.record, context.facts, context.profile, sealed, frozen=context.frozen),
        unconfirmed_decisions=UnconfirmedDecisions(items=list(unconfirmed_decision_ids(context.record))),
        commitments=CommitmentStates(items=commitment_states(context)),
    )


def gate_phase(context: GateContext, version: str | None = None) -> FlowPhase | None:
    """The phase the record shows now, derived from its stage, its commitments and the profile (FR-066); None under
    the legacy profile. `version` is the version the commitments are judged on."""
    flow = context.record.product.flow
    states = commitment_facts(context.record, flow.commitments or [], context.states, context.history)
    return phase_of(context.flow.flow, flow.stage, version, states, make_and_test=bool(flow.make_and_test))


def edge_activation(
    record: Record, facts: FactReader, profile: Sequence[Finding], *, frozen: bool
) -> EdgeActivation:
    """What an edge guard sees: the record facts with the open profile findings `profile` and whether the freeze
    stands on a sealed version (`frozen_sealed`), and the critique, bound as `{}` until its producer gives it."""
    critique = facts.critique()
    found = record_facts(record, facts, profile, frozen=frozen)
    return EdgeActivation(record=found, critique=critique or CritiqueFacts())


def _full_step_holds(context: GateContext, cel: FlowCel, gate: DerivedGate, sealed: SealedVersion) -> bool:
    """Whether every requirement of `gate`'s full step holds on `sealed`: one that gives anything but true, or
    whose evaluation fails, doesn't (fail closed). The step judges the edge of `gate`'s provisional decision."""
    data = bindings(gate_activation(context, gate.id, sealed, edge=gate.transition))
    for requirement in gate_requirements(context.flow, gate.id, "full"):
        try:
            if cel.eval(requirement.program, data) is not True:
                return False
        except RuntimeError:
            return False
    return True


def _full_passed(context: GateContext, cel: FlowCel, gate: DerivedGate, sealed: SealedVersion | None) -> bool:
    """Whether provisional `gate` is `full_passed` on `sealed`: its full check passed on the provisional decision's
    version (FR-015), no check bundle of that version is stale, and its full step holds there."""
    if sealed is None or sealed.full_check is None or sealed.stale:
        return False
    passed = sealed.full_check.status is Outcome.pass_ and sealed.full_check.version == gate.version
    return passed and _full_step_holds(context, cel, gate, sealed)


def routed_versions(inputs: GateInputs, sealed: Mapping[str, SealedVersion]) -> dict[str, SealedVersion]:
    """`sealed` with the routed findings of each version (FR-070) and the ones that go to chat for the owner
    (`SealedVersion.escalated`): every open finding that fails or reads unknown. A version with a stale bundle keeps
    `findings` absent, as its findings aren't all known, but the findings of its verified packets still go to chat,
    so a stale bundle of another check never keeps one from the owner."""
    packets = {label: version.packets for label, version in sealed.items()}
    replacements = {label: version.replacements for label, version in sealed.items()}
    routed = version_findings(inputs.flow.flow, inputs.record, packets, replacements)
    return {label: _routed(version, routed[label]) for label, version in sealed.items()}


def _routed(version: SealedVersion, routed: RoutedFindings) -> SealedVersion:
    """`version` with its owner's questions, and its routed findings when its check bundles all read."""
    if version.stale:
        return replace(version, escalated=routed.escalated)
    facts = version.version.model_copy(update={"findings": routed.findings})
    return replace(version, version=facts, escalated=routed.escalated)


def gate_context(inputs: GateInputs, cel: FlowCel, sealed: Mapping[str, SealedVersion]) -> GateContext:
    """The context of one call, with every gate of the flow in flow order and its derived state
    (`gates.decided_gates`). A provisional gate is `full_passed` when its version is among `sealed` (by label), has
    a full check that passed on that version and no stale bundle, and its full step holds on that version through
    `cel` (FR-015). The full step's activation reads the gates as `decided_gates` gives them: `full_passed` changes
    no gate's `approved`."""
    checks = {label: version.checks for label, version in sealed.items()}
    decided = decided_gates(inputs.flow, inputs.record, cel, checks, inputs.facts)
    context = GateContext(
        inputs.flow,
        inputs.record,
        inputs.policy,
        decided,
        inputs.facts,
        inputs.states,
        history=inputs.history,
        frozen=inputs.frozen,
        profile=inputs.profile,
        escalated={label: version.escalated for label, version in sealed.items() if version.escalated},
        scoped={label: version.scoped for label, version in sealed.items() if version.scoped},
    )
    derived = []
    for gate in decided:
        version = sealed.get(gate.version or "") if gate.state == "provisional" else None
        full_passed = _full_passed(context, cel, gate, version)
        derived.append(replace(gate, state="full_passed") if full_passed else gate)
    return replace(context, gates=tuple(derived))
