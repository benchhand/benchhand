# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""Item (4) of bhn-8zkdj: the title block refuses a placeholder, and any approval the gate state doesn't back. The
defect is build123d-techdraw's (spike bhn-x2k3s, defect e): a new sheet claims APPROVED by default."""

from __future__ import annotations

import copy
import dataclasses

from conftest import DRAFT_DATE
from drawing_layer.checks import check_title
from drawing_layer.compose import Inputs, compose
from drawing_layer.titleblock import gate_state


def _fields(sheet) -> dict[str, str]:
    return {f.key: f.value for f in sheet.fields}


def _with_field(sheet, key: str, value: str):
    tampered = copy.copy(sheet)
    tampered.fields = [dataclasses.replace(f, value=value) if f.key == key else f for f in sheet.fields]
    return tampered


def test_without_an_issue_decision_the_sheet_is_a_draft(draft_sheet):
    assert _fields(draft_sheet) == {
        "legal_owner": "Example Workshop",
        "creator": "benchhand",
        "approval_person": "NOT APPROVED",
        "document_type": "Detail drawing",
        "document_status": "DRAFT",
        "date_of_issue": "2026-12-16",
        "title": "L-bracket 2 mm",
        "identification_number": "LB-0001",
        "revision": "X1",
        "material": "S235JR",
        "finish": "As formed; deburred",
        "general_tolerances": "ISO 2768-m",
        "language": "en",
        "sheet": "1/1",
        "scale": "2:1",
    }
    assert check_title(draft_sheet) == []


def test_an_approved_issue_of_this_version_backs_approved(solid, record, issue_decisions):
    sheet = compose(Inputs(record, issue_decisions, "v1", "2026-12-20"), solid)
    fields = _fields(sheet)
    assert (fields["document_status"], fields["approval_person"], fields["date_of_issue"]) == (
        "APPROVED",
        "A. Owner",
        "2026-12-16",
    )
    assert check_title(sheet) == []


def test_approved_without_a_backing_decision_is_refused(draft_sheet):
    findings = check_title(_with_field(draft_sheet, "document_status", "APPROVED"))
    assert [(f.code, f.message) for f in findings] == [
        ("title.unbacked", "document_status reads 'APPROVED'; the gate state of v1 backs 'DRAFT'"),
    ]


def test_an_approver_the_gate_state_does_not_name_is_refused(draft_sheet):
    findings = check_title(_with_field(draft_sheet, "approval_person", "J. Smith"))
    assert [f.message for f in findings] == [
        "approval_person reads 'J. Smith'; the gate state of v1 backs 'NOT APPROVED'",
    ]


def test_approval_words_in_a_free_field_are_refused(draft_sheet):
    findings = check_title(_with_field(draft_sheet, "title", "L-bracket, approved"))
    assert [(f.code, f.message) for f in findings] == [
        ("title.unbacked", "title reads 'L-bracket, approved': only the gate state states an approval"),
    ]


def test_a_placeholder_field_is_refused(draft_sheet):
    for value in ("TBD", "", "MECHANICAL PROJECT", "REVIEW: material", "n/a"):
        findings = check_title(_with_field(draft_sheet, "material", value))
        assert [(f.code, f.message) for f in findings] == [
            ("title.placeholder", f"material reads {value!r}, a placeholder")
        ], value


def test_an_unknown_legal_owner_is_refused(solid, record):
    unknown = dataclasses.replace(record, identity=record.identity.model_copy(update={"licensor": None}))
    sheet = compose(Inputs(unknown, [], "v1", DRAFT_DATE), solid)
    assert [(f.code, f.message) for f in check_title(sheet)] == [
        ("title.placeholder", "legal_owner reads '', a placeholder"),
    ]


def _changed(decision, **changes):
    data = decision.model_dump(mode="json", exclude_none=True)
    for path, value in changes.items():
        *parents, key = path.split(".")
        target = data
        for parent in parents:
            target = target[parent]
        target[key] = value
    return type(decision).model_validate(data)


def test_only_a_human_approved_issue_of_this_version_backs_approval(issue_decisions):
    decision = issue_decisions[0]
    assert gate_state([decision], "v1").status == "APPROVED"
    assert gate_state([decision], "v2").status == "DRAFT"
    assert gate_state([_changed(decision, **{"approval.channel": "auto"})], "v1").status == "DRAFT"
    assert gate_state([_changed(decision, status="provisional")], "v1").status == "DRAFT"
    assert gate_state([_changed(decision, **{"commits.kind": "freeze"})], "v1").status == "DRAFT"
    void = _changed(decision, id="DR-008", status="void", supersedes=["DR-007"])
    assert gate_state([decision, void], "v1").status == "DRAFT"


def test_an_unvalidated_auto_approval_backs_nothing_either(issue_decisions):
    decision = issue_decisions[0]
    auto = decision.model_copy(update={"approval": decision.approval.model_copy(update={"channel": "auto"})})
    assert gate_state([auto], "v1").status == "DRAFT"
