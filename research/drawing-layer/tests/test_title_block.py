# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""Item (4) of bhn-8zkdj: the title block refuses a placeholder, and any approval the gate state doesn't back. The
defect is build123d-techdraw's (spike bhn-x2k3s, defect e): a new sheet claims APPROVED by default."""

from __future__ import annotations

import copy
import dataclasses
import hashlib

import yaml
from conftest import BASIS
from drawing_layer.checks import check_title
from drawing_layer.compose import Inputs, compose
from drawing_layer.primitives import Text
from drawing_layer.render import FIXTURES, load_record
from drawing_layer.titleblock import gate_state


def _fields(sheet) -> dict[str, str]:
    return {f.key: f.value for f in sheet.fields}


def _painted_value(sheet, key: str) -> str:
    return next(
        p.text for p in sheet.furniture if isinstance(p, Text) and p.role == "value" and p.owner == key
    )


def _with_painted(sheet, key: str, value: str):
    """The sheet with the title block's painted `key` value changed and its side records left as they were."""
    tampered = copy.copy(sheet)
    tampered.furniture = [
        dataclasses.replace(p, text=value)
        if isinstance(p, Text) and p.role == "value" and p.owner == key
        else p
        for p in sheet.furniture
    ]
    return tampered


def test_without_an_issue_decision_the_sheet_is_a_draft(draft_sheet):
    assert _fields(draft_sheet) == {
        "legal_owner": "Bracket Works B.V.",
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


def test_an_approved_issue_of_this_version_backs_approved_with_the_records_legal_owner(
    solid, record, issue_decisions
):
    sheet = compose(Inputs(record, issue_decisions, "v1", BASIS, "2026-12-20"), solid)
    painted = {
        key: _painted_value(sheet, key)
        for key in ("legal_owner", "document_status", "approval_person", "date_of_issue")
    }
    assert painted == {
        "legal_owner": "Bracket Works B.V.",
        "document_status": "APPROVED",
        "approval_person": "A. Owner",
        "date_of_issue": "2026-12-16",
    }
    assert check_title(sheet) == []


def test_a_record_without_identity_legal_owner_gives_a_blank_draft_and_refuses_approved(
    solid, record, issue_decisions
):
    ownerless = dataclasses.replace(record, legal_owner=None)
    draft = compose(Inputs(ownerless, [], "v1", BASIS, "2026-12-16"), solid)
    assert _painted_value(draft, "legal_owner") == ""
    assert check_title(draft) == []
    approved = compose(Inputs(ownerless, issue_decisions, "v1", BASIS, "2026-12-20"), solid)
    assert _painted_value(approved, "document_status") == "APPROVED"
    assert [(f.code, f.message) for f in check_title(approved)] == [
        (
            "title.legal_owner",
            "legal_owner is blank: the record has no identity.legal_owner, and an approved sheet needs one",
        ),
    ]


def test_load_record_reads_identity_legal_owner_and_none_when_the_block_is_absent(tmp_path):
    assert load_record().legal_owner == "Bracket Works B.V."
    (tmp_path / "part.yaml").write_bytes((FIXTURES / "part.yaml").read_bytes())
    product = yaml.safe_load((FIXTURES / "product.yaml").read_text())
    del product["identity"]
    (tmp_path / "product.yaml").write_text(yaml.safe_dump(product))
    assert load_record(tmp_path).legal_owner is None
    product["identity"] = {"title": "Bracket"}
    (tmp_path / "product.yaml").write_text(yaml.safe_dump(product))
    assert load_record(tmp_path).legal_owner is None


def test_a_painted_approved_without_a_backing_decision_is_refused(draft_sheet):
    tampered = _with_painted(draft_sheet, "document_status", "APPROVED")
    assert _fields(tampered)["document_status"] == "DRAFT"  # the side record still says DRAFT
    assert [(f.code, f.message) for f in check_title(tampered)] == [
        ("title.unbacked", "document_status reads 'APPROVED'; the gate state of v1 backs 'DRAFT'"),
    ]


def test_an_approver_the_gate_state_does_not_name_is_refused(draft_sheet):
    findings = check_title(_with_painted(draft_sheet, "approval_person", "J. Smith"))
    assert [f.message for f in findings] == [
        "approval_person reads 'J. Smith'; the gate state of v1 backs 'NOT APPROVED'",
    ]


def test_approval_words_in_a_free_field_are_refused(draft_sheet):
    findings = check_title(_with_painted(draft_sheet, "title", "L-bracket, approved"))
    assert [(f.code, f.message) for f in findings] == [
        ("title.unbacked", "title reads 'L-bracket, approved': only the gate state states an approval"),
    ]


def test_a_placeholder_field_is_refused(draft_sheet):
    for value in ("TBD", "", "MECHANICAL PROJECT", "REVIEW: material", "n/a"):
        findings = check_title(_with_painted(draft_sheet, "material", value))
        assert [(f.code, f.message) for f in findings] == [
            ("title.placeholder", f"material reads {value!r}, a placeholder")
        ], value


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
    assert gate_state([decision], "v1", BASIS).status == "APPROVED"
    assert gate_state([decision], "v2", BASIS).status == "DRAFT"
    assert gate_state([_changed(decision, **{"approval.channel": "auto"})], "v1", BASIS).status == "DRAFT"
    assert gate_state([_changed(decision, status="provisional")], "v1", BASIS).status == "DRAFT"
    assert gate_state([_changed(decision, **{"commits.kind": "freeze"})], "v1", BASIS).status == "DRAFT"
    void = _changed(decision, id="DR-008", status="void", supersedes=["DR-007"])
    assert gate_state([decision, void], "v1", BASIS).status == "DRAFT"


def test_an_issue_decision_on_another_basis_backs_nothing(issue_decisions):
    """contracts/record/decision.tsp, commits: a decision satisfies a commitment only for the basis it names."""
    decision = issue_decisions[0]
    other = hashlib.sha256(b"another sealed basis").hexdigest()
    assert decision.commits is not None and decision.commits.basis == BASIS
    assert gate_state([_changed(decision, **{"commits.basis": other})], "v1", BASIS).status == "DRAFT"
    assert gate_state([decision], "v1", other).status == "DRAFT"
    later = _changed(decision, id="DR-009", date="2026-12-18", **{"commits.basis": other})
    assert gate_state([decision, later], "v1", BASIS).status == "DRAFT"  # the effective commitment is DR-009


def test_an_unvalidated_auto_approval_backs_nothing_either(issue_decisions):
    decision = issue_decisions[0]
    auto = decision.model_copy(update={"approval": decision.approval.model_copy(update={"channel": "auto"})})
    assert gate_state([auto], "v1", BASIS).status == "DRAFT"


def _stated_factor(sheet) -> float:
    numerator, denominator = _painted_value(sheet, "scale").split(":")
    return int(numerator) / int(denominator)


def test_the_title_block_scale_is_the_scale_every_view_is_drawn_at(draft_sheet):
    """bhn-tmd (benchhand-vblb): the printed scale and the drawn scale come from one source on a rendered sheet."""
    assert _painted_value(draft_sheet, "scale") == "2:1"
    assert {view_id: view.scale for view_id, view in draft_sheet.views.items()} == {
        view_id: 2.0 for view_id in draft_sheet.views
    }
    assert _stated_factor(draft_sheet) == 2.0


def test_the_scale_holds_on_a_sheet_the_size_pick_moved_past_a_size_that_is_too_small(draft_sheet):
    """The record lists A4 then A3; the views don't fit A4 at 2:1, so the pick lands on A3 and the scale stays 2:1."""
    assert draft_sheet.size == "A3"
    assert _stated_factor(draft_sheet) == next(iter(draft_sheet.views.values())).scale


def test_a_sheet_whose_printed_scale_differs_from_the_drawn_scale_is_refused(draft_sheet):
    tampered = _with_painted(draft_sheet, "scale", "1:1")
    assert [(f.code, f.message) for f in check_title(tampered)] == [
        ("title.scale", f"scale 1:1 but view {view_id} is drawn at 2") for view_id in draft_sheet.views
    ]


def test_an_unreadable_printed_scale_is_refused(draft_sheet):
    tampered = _with_painted(draft_sheet, "scale", "auto")
    assert [(f.code, f.message) for f in check_title(tampered)] == [
        ("title.scale", "scale 'auto' is not of the form n:d")
    ]
