# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The ISO 7200 title block fields, from the record and the gate state.

The document status, the approval person and the date of issue come from gate decisions only. APPROVED needs an
approved gate decision that commits the issue of this very version, approved by a named person; anything less is
DRAFT, and a field set otherwise is refused. A field that is absent from the record, or that reads as a
placeholder, is refused too: the record never holds a placeholder (spec 005, FR-023 to FR-026), and neither may the
sheet. build123d-techdraw seeds APPROVED and project defaults into a new sheet (spike bhn-x2k3s, defect e); this
check is what that defect needs.
"""

from __future__ import annotations

import re
from dataclasses import dataclass

from benchhand_contracts.models.record.decision_schema import Channel, CommitmentKind, GateDecision, Status
from benchhand_contracts.models.record.part_schema import Part
from benchhand_contracts.models.record.product_schema import Identity

from drawing_layer.findings import Finding

APPROVED, DRAFT, NOT_APPROVED = "APPROVED", "DRAFT", "NOT APPROVED"
CREATOR = "benchhand"
DOCUMENT_TYPES = {"detail": "Detail drawing"}
GATE_FIELDS = ("document_status", "approval_person", "date_of_issue")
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


def _backs_issue(decision: GateDecision, version: str) -> bool:
    """Compared by value, so a decision built without validation is judged the same way."""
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


def gate_state(decisions: list[GateDecision], version: str) -> GateState:
    """The latest effective approved issue decision on `version` with a named, human approver."""
    superseded = {old for d in decisions for old in d.supersedes or ()}
    backing = [d for d in decisions if d.id not in superseded and _backs_issue(d, version)]
    return GateState(version, max(backing, key=lambda d: (d.date, d.id)) if backing else None)


def title_block_fields(
    part: Part, identity: Identity, general_tolerance: str, gate: GateState, draft_date: str
):
    """The fields in their order on the sheet. scale and sheet size are filled in by the layout."""
    issue = gate.issue
    approver = issue.approval.by if issue and issue.approval else NOT_APPROVED
    drawing_type = part.drawing.type.value if part.drawing else ""
    return [
        Field("legal_owner", "Legal owner", identity.licensor or ""),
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


def check_title_block(fields: list[Field], gate: GateState, draft_date: str) -> list[Finding]:
    findings: list[Finding] = []
    values = {f.key: f.value for f in fields}
    for field in fields:
        if PLACEHOLDER.search(field.value):
            findings.append(Finding("title.placeholder", f"{field.key} reads {field.value!r}, a placeholder"))
        elif field.key not in GATE_FIELDS and APPROVAL_WORDS.search(field.value):
            message = f"{field.key} reads {field.value!r}: only the gate state states an approval"
            findings.append(Finding("title.unbacked", message))
    return findings + _gate_findings(values, gate, draft_date)
