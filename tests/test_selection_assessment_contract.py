# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""record/selection-assessment.schema.json 0.1.0 (spec 013, plan Contracts; data-model.md, Selection assessment):
the payload of selection.assess. Each candidate's result per hard constraint and requirement is pass, fail, unknown
or not applicable, and an unknown carries its reason (FR-007)."""

from __future__ import annotations

import copy
import json
import shutil
import subprocess
from importlib.resources import files
from pathlib import Path
from typing import Any

import pytest
from benchhand_contracts import violations
from benchhand_contracts.models.record.selection_assessment_schema import (
    BenchhandSelectionAssessmentSelectionAssessPayloadProvisional,
)

SELECTION_ASSESSMENT_ID = (
    "https://benchhand.github.io/benchhand/contracts/record/selection-assessment.schema.json"
)
SELECTION_ASSESSMENT_VALIDATOR = (
    Path(__file__).resolve().parents[1] / "ui/shared/contracts/record/selection-assessment.validate.js"
)


def _schema() -> dict[str, Any]:
    return json.loads(
        files("benchhand_contracts").joinpath("schemas/record/selection-assessment.schema.json").read_text()
    )


def _assessment() -> dict[str, Any]:
    (assessment,) = _schema()["examples"]
    return copy.deepcopy(assessment)


def _with_evaluation(evaluation: dict[str, Any]) -> dict[str, Any]:
    assessment = _assessment()
    assessment["decisions"][0]["candidates"][0]["evaluations"] = [evaluation]
    return assessment


EVALUATION = "/decisions/0/candidates/0/evaluations/0"


def _pointers(instance: dict[str, Any]) -> set[str]:
    return {violation.pointer for violation in violations(SELECTION_ASSESSMENT_ID, instance)}


def test_the_example_validates_and_loads_into_the_generated_model() -> None:
    assessment = _assessment()
    assert violations(SELECTION_ASSESSMENT_ID, assessment) == []
    model = BenchhandSelectionAssessmentSelectionAssessPayloadProvisional.model_validate(assessment)
    (decision,) = model.decisions
    kinds = [evaluation.subject.kind.value for evaluation in decision.candidates[0].evaluations]
    assert kinds == ["constraint", "requirement"]


def test_an_unknown_evaluation_outcome_is_refused() -> None:
    assessment = _with_evaluation(
        {"subject": {"kind": "requirement", "id": "REQ-001"}, "outcome": "not_assessed"}
    )
    assert _pointers(assessment) == {f"{EVALUATION}/outcome"}


def test_an_unknown_result_without_its_reason_is_refused() -> None:
    assessment = _with_evaluation({"subject": {"kind": "requirement", "id": "REQ-001"}, "outcome": "unknown"})
    found = violations(SELECTION_ASSESSMENT_ID, assessment)
    assert [(violation.pointer, violation.schema_path.rsplit("#", 1)[1]) for violation in found] == [
        (EVALUATION, "/$defs/selection_evaluation/then/required")
    ]


def test_a_requirement_subject_must_carry_a_requirement_id() -> None:
    assessment = _with_evaluation(
        {"subject": {"kind": "requirement", "id": "see_through"}, "outcome": "pass"}
    )
    assert _pointers(assessment) == {f"{EVALUATION}/subject/id"}
    constraint = _with_evaluation({"subject": {"kind": "constraint", "id": "see_through"}, "outcome": "pass"})
    assert violations(SELECTION_ASSESSMENT_ID, constraint) == []


def test_an_extra_property_is_refused() -> None:
    found = violations(SELECTION_ASSESSMENT_ID, {**_assessment(), "date": "2026-12-10"})
    assert [violation.schema_path for violation in found] == [
        f"{SELECTION_ASSESSMENT_ID}#/additionalProperties"
    ]


def test_an_extra_property_on_an_evaluation_is_refused() -> None:
    assessment = _with_evaluation(
        {"subject": {"kind": "requirement", "id": "REQ-001"}, "outcome": "pass", "method": "rule"}
    )
    assert _pointers(assessment) == {EVALUATION}


@pytest.mark.skipif(shutil.which("node") is None, reason="needs node")
def test_the_ajv_validator_agrees_with_the_schema() -> None:
    unknown_outcome = _with_evaluation(
        {"subject": {"kind": "requirement", "id": "REQ-001"}, "outcome": "maybe"}
    )
    instances = [_assessment(), unknown_outcome, {**_assessment(), "date": "2026-12-10"}]
    script = (
        f"const {{ validate }} = await import({json.dumps(SELECTION_ASSESSMENT_VALIDATOR.as_uri())});\n"
        f"console.log(JSON.stringify({json.dumps(instances)}.map((instance) => validate(instance))));\n"
    )
    run = subprocess.run(
        ["node", "--input-type=module", "-e", script], capture_output=True, text=True, check=True
    )
    assert json.loads(run.stdout) == [True, False, False]


@pytest.mark.parametrize("flag", ["material_to_choice", "safety_relevant"])
def test_a_fact_no_question_tracks_could_change_the_choice_and_safety(flag: str) -> None:
    # FR-008, FR-066: a fact with no question has no flags to read, so both are true; a tracked fact carries
    # its question's flags, whatever they are.
    assessment = _assessment()
    fact = {"fact": "environment.humidity", "material_to_choice": True, "safety_relevant": True}
    assessment["use_case"]["missing"] = [fact]
    assert violations(SELECTION_ASSESSMENT_ID, assessment) == []
    fact[flag] = False
    assert violations(SELECTION_ASSESSMENT_ID, assessment)
    fact["question"] = "Q-001"
    assert violations(SELECTION_ASSESSMENT_ID, assessment) == []
