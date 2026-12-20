# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The ISO 7200 title block fields, from the record and the gate state.

The document status, the approval person and the date of issue come from gate decisions only. APPROVED needs the
effective issue commitment of this very version: an approved gate decision that commits the issue of that version,
approved by a named person, whose `commits.basis` is the sealed version's exact basis (contracts/record/decision.tsp,
`commits`). Anything less is DRAFT, and a field set otherwise is refused.

The ISO 7200 legal owner is the record's `identity.legal_owner` (contracts/record/product.tsp, `identity`), which is
optional. When the record leaves it out, the field is blank, which a DRAFT may show and an APPROVED sheet may not.
A field that is absent from the record, or that reads as a
placeholder, is refused too: the record never holds a placeholder (spec 005, FR-023 to FR-026), and neither may the
sheet. build123d-techdraw seeds APPROVED and project defaults into a new sheet (spike bhn-x2k3s, defect e); this
check is what that defect needs.
"""

from __future__ import annotations

import re
from dataclasses import dataclass

from benchhand_contracts.models.record.decision_schema import Channel, CommitmentKind, GateDecision, Status
from benchhand_contracts.models.record.part_schema import Part

from drawing_layer.findings import Finding

APPROVED, DRAFT, NOT_APPROVED = "APPROVED", "DRAFT", "NOT APPROVED"
CREATOR = "benchhand"
DOCUMENT_TYPES = {"detail": "Detail drawing"}
GATE_FIELDS = ("document_status", "approval_person", "date_of_issue")
ABSENT_LEGAL_OWNER = ""  # what the sheet shows when the record has no identity.legal_owner
PLACEHOLDER = re.compile(
    r"^\s*$|^(tbd|tba|todo|xxx+|n/?a|\?+|-+|\u2014|none|null|unknown|review|placeholder|sample|"
    r"mechanical project|your company|company name|drawn by|title)$|\b(tbd|todo|lorem ipsum)\b|^review:",
    re.IGNORECASE,
)
APPROVAL_WORDS = re.compile(r"\b(approved|released|checked by)\b", re.IGNORECASE)


@dataclass(frozen=True)
class Field:
    key: str
    label: str
    value: str


@dataclass(frozen=True)
class GateState:
    """What the gate decisions say about one version's issue: the backing decision, or none."""

    version: str
    issue: GateDecision | None

    @property
    def status(self) -> str:
        return APPROVED if self.issue else DRAFT


def _commits_issue(decision: GateDecision, version: str) -> bool:
    """An owner's issue commitment on `version`: approved, by a named person. Compared by value, so a decision built
    without validation is judged the same way."""
    approval, commits = decision.approval, decision.commits
    return (
        Status(decision.status) == Status.approved
        and commits is not None
        and CommitmentKind(commits.kind) == CommitmentKind.issue
        and commits.version == version
        and approval is not None
        and Channel(approval.channel) != Channel.auto
        and bool(approval.by)
    )


def gate_state(decisions: list[GateDecision], version: str, basis: str) -> GateState:
    """The effective issue commitment on `version`, the latest one no decision supersedes, backs the issue only when
    it commits the sealed version's exact `basis`."""
    superseded = {old for d in decisions for old in d.supersedes or ()}
    commitments = [d for d in decisions if d.id not in superseded and _commits_issue(d, version)]
    effective = max(commitments, key=lambda d: (d.date, d.id)) if commitments else None
    backed = effective is not None and effective.commits is not None and effective.commits.basis == basis
    return GateState(version, effective if backed else None)


def title_block_fields(
    part: Part, legal_owner: str | None, general_tolerance: str, gate: GateState, draft_date: str
):
    """The fields in their order on the sheet. scale and sheet size are filled in by the layout."""
    issue = gate.issue
    approver = issue.approval.by if issue and issue.approval else NOT_APPROVED
    drawing_type = part.drawing.type.value if part.drawing else ""
    return [
        Field("legal_owner", "Legal owner", legal_owner or ABSENT_LEGAL_OWNER),
        Field("creator", "Created by", CREATOR),
        Field("approval_person", "Approved by", approver or ""),
        Field("document_type", "Document type", DOCUMENT_TYPES.get(drawing_type, "")),
        Field("document_status", "Document status", gate.status),
        Field("date_of_issue", "Date of issue", issue.date if issue else draft_date),
        Field("title", "Title", part.title),
        Field("identification_number", "Identification number", part.pn),
        Field("revision", "Rev.", part.rev),
        Field("material", "Material", part.material),
        Field("finish", "Finish", part.finish),
        Field("general_tolerances", "General tolerances", general_tolerance),
        Field("language", "Lang.", "en"),
        Field("sheet", "Sheet", "1/1"),
    ]


def _gate_findings(values: dict[str, str], gate: GateState, draft_date: str) -> list[Finding]:
    issue = gate.issue
    expected = {
        "document_status": gate.status,
        "approval_person": issue.approval.by
        if issue and issue.approval and issue.approval.by
        else NOT_APPROVED,
        "date_of_issue": issue.date if issue else draft_date,
    }
    findings = []
    for key, value in expected.items():
        if values.get(key) != value:
            message = f"{key} reads {values.get(key)!r}; the gate state of {gate.version} backs {value!r}"
            findings.append(Finding("title.unbacked", message))
    return findings


def _field_findings(field: Field, status: str | None) -> list[Finding]:
    if field.key == "legal_owner" and field.value == ABSENT_LEGAL_OWNER:
        if status != APPROVED:
            return []
        message = (
            "legal_owner is blank: the record has no identity.legal_owner, and an approved sheet needs one"
        )
        return [Finding("title.legal_owner", message)]
    if PLACEHOLDER.search(field.value):
        return [Finding("title.placeholder", f"{field.key} reads {field.value!r}, a placeholder")]
    if field.key not in GATE_FIELDS and APPROVAL_WORDS.search(field.value):
        message = f"{field.key} reads {field.value!r}: only the gate state states an approval"
        return [Finding("title.unbacked", message)]
    return []


def check_title_block(fields: list[Field], gate: GateState, draft_date: str) -> list[Finding]:
    values = {f.key: f.value for f in fields}
    findings = [f for field in fields for f in _field_findings(field, values.get("document_status"))]
    return findings + _gate_findings(values, gate, draft_date)
