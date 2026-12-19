# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""validate(): every finding on a project's record, without changing a file.

It reports what reading met (presence, readability, record_version, contracts, part directory names,
decision file names) and the core cross-references between documents that each contract alone cannot state.

With `legacy_record`, the record-migration flag the edge decided, a project with no design/ but a prototype
record under hw/ is read where it lies, read only (spec 003, FR-002): the findings are those of the same record
under design/, each naming the file under hw/ where it lies. With the flag off such a project is record.missing.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path

from benchhand_core.flow.decision_writer import DeclaredEdges
from benchhand_core.record import documents
from benchhand_core.record.errors import RecordMissingError, RecordTransactionError
from benchhand_core.record.finding import Finding, info
from benchhand_core.record.model import Requirements, as_json
from benchhand_core.record.rules import (
    annotations,
    assembly_steps,
    bom,
    commitments,
    criteria_drift,
    decisions,
    drawing,
    evidence_anchor,
    evidence_cells,
    facts,
    interfaces,
    nesting,
    parameters,
    policy_scope,
    print_settings,
    role_checks,
    service_downgrade,
    stage_documents,
    trials,
    verification,
)
from benchhand_core.record.rules.assembly import Inventory, inventory, joints
from benchhand_core.record.rules.completeness import (
    BOM_REFUSED_REASON,
    resolution,
    unread_parts,
)
from benchhand_core.record.rules.completeness import check as completeness_check
from benchhand_core.record.rules.frozen_folder import FrozenFolder
from benchhand_core.record.rules.margins import check as margins_check
from benchhand_core.record.rules.retention import check as retention_check
from benchhand_core.record.rules.stage_documents import StageOutputs
from benchhand_core.record.rules.torque import check as torque_check
from benchhand_core.record.rules.visibility import check as visibility_check
from benchhand_core.record.store import RecordRead, VerificationMatrix, read_record
from benchhand_core.storage.labels import check_label_collisions
from benchhand_core.storage.layout import ProjectLayout

CHECK_SKIPPED = "record.check_skipped"
BOM_CHECK = "BOM check"


def _build_facts(read: RecordRead, placed: Inventory) -> assembly_steps.BuildFacts | None:
    """The roles, subassemblies and interface ends the build and place rules read; none from a refused inventory,
    which gives no build state."""
    if read.assembly is None or placed.refused:
        return None
    return assembly_steps.build_facts(read.assembly, read.parts, placed, read.interfaces)


def _placement(read: RecordRead) -> tuple[Inventory | None, list[Finding]]:
    if read.assembly is None:
        return None, []
    placed, findings = inventory(read.assembly, read.parts, read.refused_parts)
    if placed.too_large:
        return placed, findings
    steps = assembly_steps.validator_findings(as_json(read.assembly), placed, _build_facts(read, placed))
    nested = nesting.check(read.assembly, placed)
    steps += assembly_steps.envelope_findings(as_json(read.assembly), placed)
    return placed, findings + nested + joints(read.assembly, placed) + steps


def _verification(
    root: Path, matrix: VerificationMatrix, requirements: Requirements | None, legacy_record: bool
) -> list[Finding]:
    """The matrix's skips, then, when requirements.yaml read, the matrix against it, then its evidence cells."""
    findings = verification.contract_skips(matrix)
    if requirements is not None:
        findings.extend(verification.check(matrix, requirements))
        findings.extend(criteria_drift.check(matrix, requirements))
    findings.extend(evidence_cells.check(root, matrix, legacy_record=legacy_record))
    return findings


def _part_rules(read: RecordRead) -> list[Finding]:
    """The rules whose input holds the part records or the inventory built from them, in validate's order. The
    clearance-margin check reads neither and keeps its place among them."""
    placed, findings = _placement(read)
    resolved = resolution(read, placed)
    if resolved is not None and read.assembly is not None:
        findings.extend(role_checks.check(read.assembly, resolved, unread_parts(read, resolved)))
    if read.interfaces is not None and placed is not None:
        findings.extend(interfaces.check(read.interfaces, placed))
    if read.interfaces is not None:
        findings.extend(interfaces.existing_check(read.interfaces, read.parts, read.refused_parts, placed))
    findings.extend(retention_check(read, placed))
    findings.extend(torque_check(read, placed))
    findings.extend(margins_check(read))
    findings.extend(visibility_check(read, placed))
    findings.extend(completeness_check(read, placed, resolved))
    findings.extend(print_settings.check(read.parts))
    findings.extend(parameters.check(read.parts))
    if read.annotations is not None:
        findings.extend(annotations.check(read.annotations, read, resolved, placed))
    if read.bom is not None:
        findings.extend(bom.check(read.bom, read.parts, placed, read.refused_parts, resolved))
    elif documents.BOM.path in read.refused_paths:
        findings.append(info(CHECK_SKIPPED, documents.BOM.path, f"{BOM_CHECK} skipped: {BOM_REFUSED_REASON}"))
    return findings


def _at_legacy(finding: Finding) -> Finding:
    """`finding` naming the place under hw/ of its path under design/, where the prototype record lies."""
    if finding.path is None or not finding.path.startswith(f"{documents.DESIGN}/"):
        return finding
    return finding.model_copy(update={"path": documents.legacy(finding.path)})


@dataclass(frozen=True)
class _FlowInputs:
    """What the record rules read from the loaded flow: each document's stage, each gate's `asks_user` and its declared edges."""

    stage_outputs: StageOutputs | None
    asks_user: Mapping[str, bool] | None
    edges: DeclaredEdges | None


def validate(
    root: Path,
    *,
    stage_outputs: StageOutputs | None = None,
    asks_user: Mapping[str, bool] | None = None,
    edges: DeclaredEdges | None = None,
    legacy_record: bool = False,
) -> list[Finding]:
    """Every finding on the record of the project at `root`; an error blocks, a warning or info never does.

    `stage_outputs` maps each record document to the stage that produces it, from the loaded flow (FR-014): a
    missing document is a finding only from that stage on, and with no readable product.yaml the check is named as
    skipped. With no map, every missing document is a finding at every stage, and part records are needed from the
    layout stage on.

    `asks_user` maps each gate to whether the loaded flow's human step asks the user (`flow.policy.asks_user_by_gate`):
    an approval through channel auto passes only where the gate's resolved approval requirement says none (FR-009).
    A gate the map doesn't name asks.

    `edges` are the edges the loaded flow declares through a gate (`flow.decision_writer.declared_edges`): a gate
    decision whose gate and transition match none is an error (FR-016, FR-017). With none given no edge is declared.

    `legacy_record` is the record-migration flag, decided at the edge: with it on, the sealed history under hw/ is
    read, and a project with no design/ has its prototype record under hw/ read where it lies."""
    flow = _FlowInputs(stage_outputs, asks_user, edges)
    if (root / documents.DESIGN).is_dir():
        return _validated(root, read_record(root), flow, legacy_record)
    legacy = ProjectLayout(root, legacy_record=legacy_record).legacy_root
    if legacy is None or not legacy.is_dir():
        return RecordMissingError(documents.DESIGN, "the project has no design/ directory").findings()
    read = read_record(root, from_legacy=True)
    validated = _validated(root, read, flow, legacy_record, from_legacy=True)
    return [_at_legacy(finding) for finding in validated]


def _frozen_folder(root: Path, read: RecordRead, legacy_record: bool) -> FrozenFolder | None:
    """The folder of the version the freeze names, hashed once for the rules that read it."""
    frozen = read.product.flow.frozen if read.product is not None else None
    return None if frozen is None else FrozenFolder(root, frozen.version, legacy_record=legacy_record)


def _validated(
    root: Path,
    read: RecordRead,
    flow: _FlowInputs,
    legacy_record: bool,
    *,
    from_legacy: bool = False,
) -> list[Finding]:
    unsettled = [found for found in read.errors if isinstance(found, RecordTransactionError)]
    if unsettled:  # an open, interrupted or changing transaction: the record is not judged, and never valid
        return [finding for found in unsettled for finding in found.findings()]
    findings = stage_documents.check(read, flow.stage_outputs)
    findings.extend(decisions.check(read, flow.asks_user, flow.edges))
    if not from_legacy:
        findings.extend(policy_scope.check(root, read))
    findings.extend(_part_rules(read))
    findings.extend(
        facts.check(
            root / (documents.LEGACY if from_legacy else documents.DESIGN), read.parts, read.requirements
        )
    )
    if read.matrix is not None:
        findings.extend(_verification(root, read.matrix, read.requirements, legacy_record))
        findings.extend(
            verification.decision_references(read.matrix, read.decisions, read.unreadable_decisions)
        )
    if read.product is not None:
        findings.extend(commitments.check(read.product))
        findings.extend(drawing.check(read.product, read.parts))
        folder = _frozen_folder(root, read, legacy_record)
        findings.extend(
            evidence_anchor.check(
                root, read, legacy_record=legacy_record, from_legacy=from_legacy, folder=folder
            )
        )
        findings.extend(service_downgrade.check(root, read, legacy_record=legacy_record, folder=folder))
    if read.trials is not None:
        # a refused decision's record exists, so a trial citing it is no unknown decision (FR-026)
        known = read.decisions.keys() | read.refused_decisions
        findings.extend(trials.check(read.trials, trials.UNSERVED_SEALS, known))
    findings.extend(check_label_collisions(ProjectLayout(root, legacy_record=legacy_record)))
    return findings
