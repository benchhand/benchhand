# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""record/decision.schema.json: a gate decision's commitment scope and its owner approval (spec 001, FR-069), a
design decision's scoped acceptance (FR-071) and its confirmation of migrated decisions, and the 2.1.0 fields of
spec 012 (bead bhn-3go9c)."""

from __future__ import annotations

import json
import shutil
from pathlib import Path
from typing import Any

import pytest
from ajv_support import ajv_verdicts
from benchhand_contracts import violations
from benchhand_contracts.models.record.decision_schema import CommitmentKind, DesignDecision, GateDecision
from benchhand_contracts.models.record.decision_schema import (
    DecisionFrontMatter as DecisionFront,
)

DECISION_ID = "https://benchhand.github.io/benchhand/contracts/record/decision.schema.json"
DECISION_VALIDATOR = Path(__file__).resolve().parents[1] / "ui/shared/contracts/record/decision.validate.js"
BASIS = "5d41402abc4b2a76b9719d911017c592ae0f1e3b5c7f1fc2b2f9a6c1d3e4f5a6"
OWNER_APPROVAL = {"channel": "chat", "by": "A. Owner", "quote": "Yes, that's the approach."}


def _gate(**fields: Any) -> dict[str, Any]:
    front = {
        "id": "DR-014",
        "kind": "gate",
        "title": "The approach of v3 agreed",
        "date": "2026-11-24",
        "status": "approved",
        "gate": "layout_freeze",
        "stage": "layout",
        "version": "v3",
    }
    return {**front, **fields}


def _commitment(**fields: Any) -> dict[str, Any]:
    scope = {"kind": "approach", "version": "v3", "basis": BASIS}
    return _gate(commits=scope, approval=OWNER_APPROVAL) | fields


def _provisional(**fields: Any) -> dict[str, Any]:
    return _gate(id="DR-013", title="The layout of v3 provisionally frozen", status="provisional") | fields


def _design(**fields: Any) -> dict[str, Any]:
    front = {
        "id": "DR-020",
        "kind": "design",
        "title": "Access of op-1 accepted, not verified",
        "date": "2026-11-25",
        "status": "accepted",
    }
    return {**front, **fields}


def _accepts(**fields: Any) -> dict[str, Any]:
    scope = {
        "requirement": "REQ-001",
        "obligation": "assembly.access@op:op-1",
        "version": "v3",
        "bundle": ".benchhand/sealed/checks/v3/assembly-access",
        "result": "9b74c9897bac770ffc029102a200c5de4c5e7d1f3a2b6c8d9e0f1a2b3c4d5e6f",
    }
    return scope | fields


def _pointers(front: dict[str, Any]) -> set[str]:
    return {violation.pointer for violation in violations(DECISION_ID, front)}


def test_an_owner_commitment_approved_in_chat_with_a_quote_is_valid() -> None:
    assert violations(DECISION_ID, _commitment()) == []
    front = DecisionFront.model_validate(_commitment()).root
    assert isinstance(front, GateDecision) and front.commits is not None
    commits = front.commits
    assert (commits.kind, commits.version, commits.basis) == (CommitmentKind.approach, "v3", BASIS)


@pytest.mark.parametrize("kind", ["brief", "approach", "freeze", "issue"])
def test_each_of_the_four_commitment_kinds_is_a_scope(kind: str) -> None:
    assert violations(DECISION_ID, _commitment(commits={"kind": kind, "version": "v3", "basis": BASIS})) == []


@pytest.mark.parametrize(
    ("scope", "pointer"),
    [
        ({"kind": "intent", "version": "v3", "basis": BASIS}, "/commits/kind"),
        ({"kind": "approach", "version": "3", "basis": BASIS}, "/commits/version"),
        ({"kind": "approach", "version": "v3", "basis": "abc"}, "/commits/basis"),
    ],
)
def test_a_scope_outside_a_kind_version_and_basis_sha256_is_refused(
    scope: dict[str, str], pointer: str
) -> None:
    assert pointer in _pointers(_commitment(commits=scope))


def test_a_scope_without_its_basis_is_refused() -> None:
    assert "/commits" in _pointers(_commitment(commits={"kind": "approach", "version": "v3"}))


def test_a_commitment_without_an_approval_is_refused() -> None:
    front = _commitment()
    del front["approval"]
    assert violations(DECISION_ID, front) != []


@pytest.mark.parametrize("channel", ["auto", "app", "form"])
def test_a_commitment_approved_outside_chat_is_refused(channel: str) -> None:
    approval = {"channel": channel, "by": "A. Owner", "quote": "Yes."}
    assert "/approval/channel" in _pointers(_commitment(approval=approval))


def test_a_commitment_with_channel_auto_and_no_quote_is_refused() -> None:
    assert "/approval/channel" in _pointers(_commitment(approval={"channel": "auto"}))


@pytest.mark.parametrize("blank", [" ", "\t\n", "\u00a0\u3000", "\ufeff", "\u001c"])
def test_a_commitment_with_a_blank_quote_is_refused(blank: str) -> None:
    assert "/approval/quote" in _pointers(_commitment(approval=OWNER_APPROVAL | {"quote": blank}))


def test_a_commitment_with_a_blank_approver_is_refused() -> None:
    assert "/approval/by" in _pointers(_commitment(approval=OWNER_APPROVAL | {"by": "  "}))


def test_a_provisional_decision_cannot_commit() -> None:
    front = _commitment(status="provisional")
    assert violations(DECISION_ID, front) != []
    front["approval"] = {"channel": "auto"}
    assert violations(DECISION_ID, front) != []
    del front["approval"]
    assert violations(DECISION_ID, front) != []


def test_the_engine_s_provisional_layout_freeze_with_channel_auto_is_valid() -> None:
    # FR-014 and FR-034: the engine records the provisional layout_freeze step itself, with channel auto.
    assert violations(DECISION_ID, _provisional(approval={"channel": "auto"})) == []
    assert violations(DECISION_ID, _provisional()) == []


def test_a_provisional_decision_cites_the_result_files_of_checks_a_seal_carried() -> None:
    """The provisional step cites each fast check it passed on, which a seal carried under .benchhand/sealed/: the
    only checks a gate credits (audit G2, bhn-nshgn)."""
    evidence = [".benchhand/sealed/checks/v3/assembly/result.json"]
    front = DecisionFront.model_validate(_provisional(approval={"channel": "auto"}, evidence=evidence)).root
    assert isinstance(front, GateDecision) and front.evidence == evidence


@pytest.mark.parametrize(
    "path",
    [".benchhand/staging/job-1/results/checks/assembly/result.json", ".benchhand/sealed/../hw/x", "x.json"],
)
def test_a_decision_citing_evidence_outside_the_record_and_the_sealed_store_is_refused(path: str) -> None:
    assert {"/evidence/0"} <= _pointers(_provisional(approval={"channel": "auto"}, evidence=[path]))


@pytest.mark.parametrize("channel", ["chat", "app", "form"])
def test_a_provisional_decision_approved_by_a_person_is_refused(channel: str) -> None:
    approval = {"channel": channel, "by": "A. Owner", "quote": "Yes."}
    assert "/approval/channel" in _pointers(_provisional(approval=approval))


def test_a_void_the_user_names_keeps_their_approval_and_the_engine_s_void_carries_none() -> None:
    # spec 012, FR-047: a loosening. That a void's approval isn't channel auto is validation's rule, not the schema's.
    assert violations(DECISION_ID, _gate(status="void")) == []
    assert violations(DECISION_ID, _gate(status="void", approval=OWNER_APPROVAL)) == []
    assert violations(DECISION_ID, _gate(status="void", approval={"channel": "chat", "by": "the user"})) != []


def test_a_commitment_whose_approval_names_no_approver_is_refused() -> None:
    approval = {"channel": "chat", "quote": "Yes, that's the approach."}
    assert "/approval" in _pointers(_commitment(approval=approval))


def test_a_commitment_with_an_empty_quote_is_refused() -> None:
    assert "/approval/quote" in _pointers(_commitment(approval=OWNER_APPROVAL | {"quote": ""}))


def test_a_gate_decision_without_commits_keeps_its_approval_rules() -> None:
    # The provisional step of FR-014 and a policy-auto gate stay valid with channel auto, and a non-chat approval
    # with a blank quote is no commitment, so the commitment rule doesn't apply to it.
    assert violations(DECISION_ID, _gate(approval={"channel": "auto"})) == []
    assert violations(DECISION_ID, _gate(approval={"channel": "app", "by": "the user", "quote": " "})) == []


def test_a_design_decision_cannot_commit() -> None:
    front = _design(commits={"kind": "brief", "version": "v3", "basis": BASIS})
    assert violations(DECISION_ID, front) != []


def test_a_decision_accepting_one_unknown_row_is_valid() -> None:
    assert violations(DECISION_ID, _design(accepts=_accepts())) == []
    front = DecisionFront.model_validate(_design(accepts=_accepts())).root
    assert isinstance(front, DesignDecision) and front.accepts is not None
    assert front.accepts.bundle == ".benchhand/sealed/checks/v3/assembly-access"


@pytest.mark.parametrize(
    "bundle",
    ["hw/checks/v3/assembly-access", ".benchhand/staging/checks/v3", ".benchhand/sealed/../hw/x"],
)
def test_an_acceptance_of_a_bundle_outside_the_sealed_store_is_refused(bundle: str) -> None:
    assert "/accepts/bundle" in _pointers(_design(accepts=_accepts(bundle=bundle)))


@pytest.mark.parametrize("missing", ["requirement", "obligation", "version", "bundle", "result"])
def test_an_acceptance_missing_part_of_its_row_is_refused(missing: str) -> None:
    scope = _accepts()
    del scope[missing]
    assert "/accepts" in _pointers(_design(accepts=scope))


@pytest.mark.parametrize(
    ("field", "value"),
    [("requirement", "R-1"), ("obligation", "access"), ("bundle", "/tmp/x"), ("result", "0" * 63)],
)
def test_an_acceptance_with_a_malformed_part_is_refused(field: str, value: str) -> None:
    assert f"/accepts/{field}" in _pointers(_design(accepts=_accepts(**{field: value})))


def test_a_gate_decision_cannot_accept() -> None:
    assert violations(DECISION_ID, _gate(accepts=_accepts())) != []


def test_a_decision_confirming_migrated_decisions_is_valid() -> None:
    assert violations(DECISION_ID, _design(confirms=["DR-002", "DR-023"])) == []


@pytest.mark.parametrize("confirms", [[], ["DR-002", "DR-002"], ["DR-2"]])
def test_a_confirmation_that_names_no_decision_or_one_twice_is_refused(confirms: list[str]) -> None:
    assert violations(DECISION_ID, _design(confirms=confirms)) != []


@pytest.mark.skipif(shutil.which("node") is None, reason="needs node")
def test_the_ajv_validator_refuses_a_commitment_outside_chat_or_with_a_blank_quote() -> None:
    instances = [
        _commitment(),
        _commitment(approval=OWNER_APPROVAL | {"quote": "\u00a0 "}),
        _commitment(approval={"channel": "auto"}),
        _gate(approval={"channel": "auto"}),
        _provisional(approval={"channel": "auto"}),
        _provisional(),
        _provisional(approval=OWNER_APPROVAL),
        _commitment(status="provisional", approval={"channel": "auto"}),
        _commitment(approval={"channel": "chat", "quote": "Yes."}),
        _commitment(approval=OWNER_APPROVAL | {"quote": ""}),
        _gate(status="void", approval={"channel": "auto"}),
        _gate(status="void", approval=OWNER_APPROVAL),
        _gate(scope={"items": []}),
        _gate(scope={"items": [{"kind": "drawing", "id": "D-1", "fingerprint": BASIS}]}),
    ]
    expected = [True, False, False, True, True, True, False, False, False, False, True, True, True, False]
    assert ajv_verdicts(DECISION_VALIDATOR, instances) == expected


# The fields record/decision 2.1.0 adds (spec 012, bead bhn-3go9c), each with one valid and one invalid value.
ITEM = {"kind": "interface", "id": "IF-001", "fingerprint": BASIS}
GATE_FIELDS = [
    ("transition", {"from": "layout", "to": "parts"}, {"from": "layout"}),
    ("scope", {"items": [ITEM | {"reapproves": "DR-013"}]}, {"items": [ITEM | {"kind": "drawing"}]}),
    ("scope", {"items": []}, {}),
    ("evidence_sha256", BASIS, "not-a-digest"),
    ("confirms", ["DR-002"], []),
    ("relaxation", "DR-009", "a policy file"),
    ("accepts_intervals", "DR-019", ["DR-019"]),
    (
        "removes",
        [{"kind": "part", "id": "LMP-0007"}],
        [{"kind": "part", "id": "LMP-0007", "fingerprint": BASIS}],
    ),
]
DESIGN_FIELDS = [
    ("chosen_options", ["Screw clamp", "Spring clamp"], []),
    ("chosen_options", ["Screw clamp"], ["Screw clamp", "Screw clamp"]),
    ("chosen_options", ["Screw clamp"], [" "]),
    (
        "carry_forward",
        {"version": "v4", "evidence": ["EV-002"]},
        {"version": "v4", "evidence": ["EV-002", "EV-002"]},
    ),
    ("carry_forward", {"version": "v4", "evidence": ["EV-002"]}, {"version": "v4", "evidence": []}),
    ("policy", {"before": BASIS, "after": BASIS[::-1]}, {"before": BASIS}),
    # record/decision 2.3.0 (spec 012, FR-011; bead bhn-px53.2)
    ("accepts_unproved_intervals", {"version": "v4"}, {"version": "4"}),
    ("accepts_unproved_intervals", {"version": "v4"}, {"version": "v4", "intervals": []}),
]


@pytest.mark.parametrize(("field", "valid", "invalid"), GATE_FIELDS, ids=[f[0] for f in GATE_FIELDS])
def test_each_spec_012_gate_decision_field_has_its_shape(field: str, valid: object, invalid: object) -> None:
    assert violations(DECISION_ID, _gate(**{field: valid})) == []
    assert violations(DECISION_ID, _gate(**{field: invalid})) != []


@pytest.mark.parametrize(("field", "valid", "invalid"), DESIGN_FIELDS, ids=[f[0] for f in DESIGN_FIELDS])
def test_each_spec_012_design_decision_field_has_its_shape(
    field: str, valid: object, invalid: object
) -> None:
    assert violations(DECISION_ID, _design(**{field: valid})) == []
    assert violations(DECISION_ID, _design(**{field: invalid})) != []


def test_the_gate_decision_fields_stay_off_a_design_decision_and_the_design_fields_off_a_gate_decision() -> (
    None
):
    assert violations(DECISION_ID, _design(scope={"items": []})) != []
    assert violations(DECISION_ID, _gate(chosen_options=["Screw clamp"])) != []
    assert violations(DECISION_ID, _gate(accepts_unproved_intervals={"version": "v1"})) != []


def test_a_gate_decision_in_the_2_0_0_shape_still_validates() -> None:
    # Every new field is optional, so a decision written before 2.1.0 keeps validating (FR-015, FR-063).
    assert violations(DECISION_ID, _gate(approval=OWNER_APPROVAL)) == []


def test_the_gate_decision_scope_and_transition_refer_to_flow_flow() -> None:
    schema = json.loads(
        Path(__file__)
        .resolve()
        .parents[1]
        .joinpath("packages/benchhand-contracts/src/benchhand_contracts/schemas/record/decision.schema.json")
        .read_text()
    )
    properties = schema["$defs"]["gate_decision"]["properties"]
    assert properties["scope"]["$ref"] == "../flow/flow.schema.json#/$defs/ApprovalScope"
    assert properties["transition"]["$ref"] == "../flow/flow.schema.json#/$defs/GateTransition"


def test_the_generated_models_read_the_new_fields() -> None:
    gate = DecisionFront.model_validate(
        _gate(scope={"items": [ITEM]}, removes=[{"kind": "part", "id": "P"}])
    ).root
    assert isinstance(gate, GateDecision) and gate.scope is not None and gate.removes is not None
    design = DecisionFront.model_validate(
        _design(chosen_options=["Screw clamp"], carry_forward={"version": "v4", "evidence": ["EV-002"]})
    ).root
    assert isinstance(design, DesignDecision) and design.carry_forward is not None
    assert design.carry_forward.evidence == ["EV-002"]


# The 2.2.0 recheck scope of a design decision: a lowered flow.recheck_from (spec 013, FR-043; lead ruling 12-18).
RECHECK = {"from": "layout", "to": "specify", "impact": BASIS}


def _recheck(**fields: Any) -> dict[str, Any]:
    return (
        _design(
            title="Recheck from specify (was layout)",
            decision_makers=["benchhand flow engine"],
            recheck=RECHECK,
        )
        | fields
    )


@pytest.mark.parametrize(
    "invalid",
    [
        {"from": "layout", "to": "specify"},
        {"from": "layout", "to": "specify", "impact": "not a digest"},
        {"from": "layout", "to": "nowhere", "impact": BASIS},
        {**RECHECK, "reason": "extra"},
    ],
    ids=["no-impact", "impact-not-sha256", "to-not-a-stage", "unknown-field"],
)
def test_a_design_decision_records_a_lowered_recheck_from_as_from_to_and_the_impact_digest(
    invalid: dict[str, Any],
) -> None:
    assert violations(DECISION_ID, _recheck()) == []
    assert violations(DECISION_ID, _recheck(recheck=invalid)) != []


def test_the_recheck_scope_stays_off_a_gate_decision() -> None:
    assert violations(DECISION_ID, _gate(recheck=RECHECK)) != []


def test_the_schema_leaves_the_lowering_of_a_recheck_scope_to_the_writer() -> None:
    # `to` earlier than `from` is the engine writer's check, not the schema's (lead ruling 12-18).
    assert violations(DECISION_ID, _recheck(recheck={**RECHECK, "to": "parts"})) == []


def test_the_generated_model_reads_the_recheck_scope() -> None:
    design = DecisionFront.model_validate(_recheck()).root
    assert isinstance(design, DesignDecision) and design.recheck is not None
    assert (design.recheck.from_.value, design.recheck.to.value, design.recheck.impact) == (
        "layout",
        "specify",
        BASIS,
    )


# A recheck decision is audit only, and exclusive: it carries none of accepts, confirms or migrated_gate. That is the
# record's rule, decision.recheck_exclusive, which the store's writes and record validation apply
# (packages/benchhand-core/tests/record/test_recheck_exclusive.py). The schema adds no constraint for it, so
# record/decision stays an additive 2.2.0 (bead bhn-mol-g7o.18, fix r2).
AUDIT_ONLY_PAIRINGS = {
    "accepts": _accepts(),
    "confirms": ["DR-002"],
    "migrated_gate": {"from": "concept", "to": "layout"},
}


@pytest.mark.parametrize("field", sorted(AUDIT_ONLY_PAIRINGS))
def test_the_schema_leaves_a_recheck_decisions_exclusivity_to_the_record_rules(field: str) -> None:
    assert violations(DECISION_ID, _recheck(**{field: AUDIT_ONLY_PAIRINGS[field]})) == []
