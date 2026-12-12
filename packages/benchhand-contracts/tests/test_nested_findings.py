# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""A finding nested in an Envelope or an EvidenceAssessment is held to common/finding.schema.json, including the
rules the generated model drops (not, if/then, dependentRequired): a rule-breaking one is refused, never
coerced or dropped. bhn-0djk."""

from __future__ import annotations

from typing import Any

import pytest
from benchhand_contracts import ContractRefusal, Envelope, EvidenceAssessment, Finding
from benchhand_contracts.models.common.finding_schema import BenchhandFinding
from benchhand_contracts.models.envelope.envelope_schema import BenchhandMcpToolResultEnvelopeProvisional
from benchhand_contracts.models.record.evidence_assessment_schema import (
    BenchhandEvidenceAssessmentOfOneBuiltVersion,
)

BASE = {"code": "record.schema", "severity": "error", "message": "bad value"}
ARGUMENT = {
    "pointer": "/PN",
    "schema_path": "https://benchhand.github.io/benchhand/contracts/x.schema.json#/a",
}
VALID_FINDING = BASE | {"path": "hw/product.yaml", "line": 2}

BREAKING: dict[str, dict[str, Any]] = {
    "path with argument": BASE | {"path": "hw/product.yaml", "argument": ARGUMENT},
    "no path, no argument, no subject": BASE,
    "line without path": BASE | {"subject": "LMP-0001", "line": 3},
}

ENVELOPE: dict[str, Any] = {
    "status": "ok",
    "verdict": "pass",
    "warm": False,
    "warm_reason": "the freecad provider started cold",
    "payload": {},
    "findings": [],
    "next_actions": [],
    "artifacts": [],
}

ASSESSMENT: dict[str, Any] = {
    "version": "v1",
    "manifest_sha256": "a" * 64,
    "build_staleness": "computed",
    "expected_sha256": "b" * 64,
    "statuses": [],
    "facets": {},
    "findings": [],
    "critical": [],
    "complete": True,
    "acceptance": {"status": "formed", "evidence_sha256": "c" * 64, "inventory": {}},
}


def _envelope(*findings: Any) -> dict[str, Any]:
    return ENVELOPE | {"findings": list(findings)}


def _assessment(*findings: Any) -> dict[str, Any]:
    return ASSESSMENT | {"findings": list(findings)}


@pytest.mark.parametrize("case", BREAKING.keys())
def test_an_envelope_refuses_a_nested_finding_that_breaks_a_finding_rule(case: str) -> None:
    # The generated model alone accepts it: datamodel-codegen drops not, if/then and dependentRequired.
    BenchhandMcpToolResultEnvelopeProvisional.model_validate(_envelope(BREAKING[case]))
    with pytest.raises(ContractRefusal, match="envelope.schema.json"):
        Envelope.model_validate(_envelope(BREAKING[case]))


@pytest.mark.parametrize("case", BREAKING.keys())
def test_an_evidence_assessment_refuses_a_nested_finding_that_breaks_a_finding_rule(case: str) -> None:
    BenchhandEvidenceAssessmentOfOneBuiltVersion.model_validate(_assessment(BREAKING[case]))
    with pytest.raises(ContractRefusal, match="evidence-assessment.schema.json"):
        EvidenceAssessment.model_validate(_assessment(BREAKING[case]))


@pytest.mark.parametrize("case", BREAKING.keys())
def test_a_nested_finding_built_from_the_generated_model_is_refused_too(case: str) -> None:
    # A model instance, not a dict, nested in the wrapper is checked from its wire form.
    nested = BenchhandFinding.model_validate(BREAKING[case])
    with pytest.raises(ContractRefusal, match="envelope.schema.json"):
        Envelope.model_validate(_envelope(nested))
    with pytest.raises(ContractRefusal, match="evidence-assessment.schema.json"):
        EvidenceAssessment.model_validate(_assessment(nested))


@pytest.mark.parametrize("case", ["path with argument", "no path, no argument, no subject"])
def test_a_refusal_of_a_nested_finding_names_its_place_and_not_its_value(case: str) -> None:
    # The path-plus-argument violation is the one whose raw diagnostic quotes the whole finding, marker included.
    marked = BREAKING[case] | {"message": "SECRET-VALUE"}
    with pytest.raises(ContractRefusal) as in_envelope:
        Envelope.model_validate(_envelope(VALID_FINDING, marked))
    with pytest.raises(ContractRefusal) as in_assessment:
        EvidenceAssessment.model_validate(_assessment(VALID_FINDING, marked))
    for refused in (in_envelope, in_assessment):
        assert "SECRET-VALUE" not in str(refused.value)
        assert "/findings/1" in str(refused.value)


def test_a_valid_nested_finding_passes_in_both_models() -> None:
    envelope = Envelope.model_validate(_envelope(VALID_FINDING, Finding.model_validate(VALID_FINDING)))
    assessment = EvidenceAssessment.model_validate(_assessment(VALID_FINDING))
    assert envelope.to_wire()["findings"] == [VALID_FINDING, VALID_FINDING]
    assert assessment.to_wire()["findings"] == [VALID_FINDING]
