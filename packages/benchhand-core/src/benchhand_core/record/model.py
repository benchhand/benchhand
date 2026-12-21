# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The in-memory record: a project's design/ documents as the models generated from contracts/record/."""

from __future__ import annotations

import hashlib
import json
from collections.abc import Mapping
from dataclasses import dataclass, field
from typing import Any

import benchhand_contracts
from benchhand_contracts.base import ContractModel
from benchhand_contracts.models.record import (
    annotations_schema,
    assembly_schema,
    bom_row_schema,
    decision_schema,
    interfaces_schema,
    manufacturing_capabilities_schema,
    manufacturing_evidence_schema,
    manufacturing_findings_schema,
    manufacturing_guideline_schema,
    manufacturing_materials_schema,
    manufacturing_selection_schema,
    part_schema,
    policy_schema,
    product_schema,
    requirements_schema,
    trial_schema,
)

Product = product_schema.Product
Requirements = requirements_schema.Requirements
Interfaces = interfaces_schema.Interfaces
Assembly = assembly_schema.Assembly
BomRow = bom_row_schema.BomRow
VerificationRow = benchhand_contracts.VerificationRow  # the generated row model, checked against its schema
Part = part_schema.Part
Policy = policy_schema.Policy
Trials = trial_schema.Trials
AnnotationEdits = annotations_schema.AnnotationEdits
AnnotationSet = annotations_schema.AnnotationSet  # derived by Phase 4 tools, never stored in the record
DecisionFrontMatter = decision_schema.DecisionFrontMatter
DecisionFront = decision_schema.GateDecision | decision_schema.DesignDecision
Guideline = manufacturing_guideline_schema.ManufacturingGuideline
MANUFACTURING_MODELS: dict[str, type[ContractModel]] = {
    "capabilities": (manufacturing_capabilities_schema.ManufacturingCapabilities),
    "materials": manufacturing_materials_schema.ManufacturingMaterials,
    "selection": (manufacturing_selection_schema.ManufacturingSelection),
    "findings": manufacturing_findings_schema.ManufacturingFindings,
    "evidence": manufacturing_evidence_schema.ManufacturingEvidence,
}
MANUFACTURING_DOCUMENTS = tuple(MANUFACTURING_MODELS)


def as_json(document: ContractModel) -> Any:
    """A document as its file states it: the JSON its contract validates, keys named as in the file."""
    return document.model_dump(mode="json", by_alias=True, exclude_unset=True)


def is_recheck_record(decision: Decision | DecisionFront) -> bool:
    """Whether `decision`, a decision or its front matter, records a lowered recheck threshold (`recheck`). Such a
    decision is audit only: it approves nothing, and every reader of an approval, commitment, freeze, confirmation,
    acceptance or migrated gate skips it, whatever else it carries (spec 013, FR-043; lead ruling 12-18). The decision
    writer and record validation refuse `recheck` beside `accepts`, `confirms` or `migrated_gate`
    (`decision.recheck_exclusive`); this keeps a hand-written or hand-built record that has both from getting credit."""
    front = decision.front if isinstance(decision, Decision) else decision
    return getattr(front, "recheck", None) is not None


PROFILE_SUBJECT = "product.flow.profile"
"""The `subject` of the design decision that holds the project's profile answers: it names the record field the
decision approves (spec 005, FR-005; spec 001, RecordFacts `flow.profile`)."""


def profile_digest(product: Any) -> str | None:
    """The `subject_digest` of the profile `product` holds (record/decision 2.4.0): the sha256 of the canonical JSON
    (sorted keys, no whitespace, UTF-8) of its `flow.profile` mapping without `decision`, the field that cites the
    decision itself. `product` is the JSON of the product as its file states it (`as_json`). None when it holds no
    profile mapping."""
    flow = product.get("flow") if isinstance(product, Mapping) else None
    profile = flow.get("profile") if isinstance(flow, Mapping) else None
    if not isinstance(profile, Mapping):
        return None
    answers = {key: value for key, value in profile.items() if key != "decision"}
    text = json.dumps(answers, sort_keys=True, separators=(",", ":"), ensure_ascii=False, allow_nan=False)
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def binds_profile(front: DecisionFront) -> bool:
    """Whether the decision `front` names the profile as its subject (`PROFILE_SUBJECT`)."""
    return getattr(front, "subject", None) == PROFILE_SUBJECT


def approves_profile_answers(front: DecisionFront, product: Any) -> bool:
    """Whether the decision `front` binds the profile and approved the answers `product` holds now: its
    `subject_digest` is the digest of the current profile (`profile_digest`). A decision recorded before 2.4.0 has no
    subject, and one whose answers have changed since has another digest: neither approves them (fail closed)."""
    digest = getattr(front, "subject_digest", None)
    return binds_profile(front) and digest is not None and digest == profile_digest(product)


AUDIT_ONLY_EXCLUDED = ("accepts", "confirms", "migrated_gate")
"""The fields a recheck record never carries: it scopes no acceptance, confirms no migrated decision and traces no
prototype gate (spec 013, FR-043; lead ruling 12-18)."""


def recheck_exclusive_fields(decision: Decision | DecisionFront) -> tuple[str, ...]:
    """The fields of `AUDIT_ONLY_EXCLUDED` that `decision`, a decision or its front matter, carries beside `recheck`:
    none for a decision without `recheck`. Every decision write refuses a decision that has one and record validation
    reports it, both as `decision.recheck_exclusive`; the schema leaves the pairing open, so record/decision stays an
    additive minor version."""
    front = decision.front if isinstance(decision, Decision) else decision
    if not is_recheck_record(front):
        return ()
    return tuple(name for name in AUDIT_ONLY_EXCLUDED if getattr(front, name, None) is not None)


def cites_approval(ref: object, decisions: Mapping[str, Decision]) -> bool:
    """Whether `ref`, the decision id a record entry cites as its approval (a flow anchor's or a stored commitment's
    `decision`), names a decision of `decisions` that approves what cites it (`Decision.approves`). An id that names
    no decision never does, nor a recheck record (spec 013, FR-043). Record validation (`decision.not_approving`) and
    the migration's commitment states both judge a citation through this one check. Raises what `approves` raises
    for a decision built around the schema."""
    decision = decisions.get(ref) if isinstance(ref, str) else None
    return decision is not None and decision.approves


@dataclass(frozen=True)
class Decision:
    """A decision record file: its front matter (decision.schema.json), slug and verbatim Markdown body."""

    slug: str
    front: DecisionFront
    body: str

    @property
    def id(self) -> str:
        return self.front.id

    @property
    def file_name(self) -> str:
        return f"{self.id}-{self.slug}.md"

    @property
    def approves(self) -> bool:
        """Whether citing this decision approves: a gate approved or a design accepted. A design decision that
        records a lowered recheck threshold (`recheck`) is the flow engine's record and approves nothing, so no
        citation of it commits, freezes, accepts or waives (spec 013, FR-043; lead ruling 12-18)."""
        if is_recheck_record(self):
            return False
        status = (self.front.kind, getattr(self.front.status, "value", None))
        return status in (("gate", "approved"), ("design", "accepted"))


@dataclass
class Record:
    """Every record document of one project. Parts are keyed by their directory name, decisions by the id in
    their file name, manufacturing documents by name (capabilities, materials, selection, findings, evidence)
    and guideline sets by file stem. Optional documents that are absent are left out (policy and trials are None)."""

    product: Product
    requirements: Requirements
    interfaces: Interfaces
    assembly: Assembly
    bom: list[BomRow]
    verification: list[VerificationRow]
    parts: dict[str, Part] = field(default_factory=dict)
    decisions: dict[str, Decision] = field(default_factory=dict)
    manufacturing: dict[str, ContractModel] = field(default_factory=dict)
    guidelines: dict[str, Guideline] = field(default_factory=dict)
    policy: Policy | None = None
    trials: Trials | None = None
