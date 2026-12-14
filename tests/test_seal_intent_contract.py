# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""record/seal-intent.schema.json 0.1.0 (spec 003, plan Contracts, New 2; analyze check C1):
staging/<job-id>/seal.json, which a seal writes before its commit point. It names the label, the version
digest and the build digest, and each staged check the seal chose to carry by kind, subject and the sha256 of
its staged manifest, so recovery completes an interrupted seal from the intent alone (FR-057, FR-059,
FR-060)."""

from __future__ import annotations

import copy
import json
import shutil
import subprocess
from importlib.resources import files
from pathlib import Path
from typing import Any

import pytest
from benchhand_contracts import ContractRefusal, SealIntent, violations
from benchhand_contracts.models.record import seal_intent_schema
from pydantic import ValidationError

SEAL_INTENT_ID = "https://benchhand.github.io/benchhand/contracts/record/seal-intent.schema.json"
SEAL_INTENT_VALIDATOR = (
    Path(__file__).resolve().parents[1] / "ui/shared/contracts/record/seal-intent.validate.js"
)
REQUIRED = ["version", "manifest_sha256", "build_digest", "carried"]
CARRIED_REQUIRED = ["kind", "subject", "staged_manifest_sha256"]


def _schema() -> dict[str, Any]:
    return json.loads(
        files("benchhand_contracts").joinpath("schemas/record/seal-intent.schema.json").read_text()
    )


def _intent() -> dict[str, Any]:
    (intent,) = [example for example in _schema()["examples"] if example["carried"]]
    return copy.deepcopy(intent)


def _with_carried(**changes: str) -> dict[str, Any]:
    intent = _intent()
    intent["carried"][0].update(changes)
    return intent


def _pointers(instance: dict[str, Any]) -> set[str]:
    return {violation.pointer for violation in violations(SEAL_INTENT_ID, instance)}


def test_every_seal_intent_example_loads_into_the_checked_model() -> None:
    for example in _schema()["examples"]:
        assert violations(SEAL_INTENT_ID, example) == []
        assert SealIntent.model_validate(example).model_dump(mode="json") == example


def test_the_carried_checks_are_named_by_kind_subject_and_staged_manifest() -> None:
    intent = SealIntent.model_validate(_intent())
    assert [(check.kind.value, check.subject) for check in intent.carried] == [
        ("analysis", "assembly"),
        ("checks", "LMP-0001"),
    ]
    assert intent.carried[1].staged_manifest_sha256 == "8" * 64


@pytest.mark.parametrize("field", REQUIRED)
def test_a_seal_intent_missing_a_field_is_refused(field: str) -> None:
    intent = _intent()
    del intent[field]
    found = violations(SEAL_INTENT_ID, intent)
    assert [(violation.pointer, violation.schema_path) for violation in found] == [
        ("", f"{SEAL_INTENT_ID}#/required")
    ]
    with pytest.raises(ContractRefusal, match=field):
        SealIntent.model_validate(intent)


@pytest.mark.parametrize("field", REQUIRED)
def test_a_seal_intent_field_set_to_null_is_refused_as_a_wrong_type_not_as_missing(field: str) -> None:
    intent = {**_intent(), field: None}
    assert _pointers(intent) == {f"/{field}"}
    with pytest.raises(ContractRefusal) as refused:
        SealIntent.model_validate(intent)
    # The published schema runs on the raw input first, so the refusal is its wrong-type rule, not missing.
    assert [(error["pointer"], error["missing"]) for error in refused.value.errors()] == [(f"/{field}", None)]
    assert f"/{field}: " in str(refused.value)
    assert "required" not in str(refused.value)


@pytest.mark.parametrize("field", CARRIED_REQUIRED)
def test_a_carried_check_field_set_to_null_is_refused_as_a_wrong_type_not_as_missing(field: str) -> None:
    intent = _intent()
    intent["carried"][1][field] = None
    assert _pointers(intent) == {f"/carried/1/{field}"}
    with pytest.raises(ContractRefusal) as refused:
        SealIntent.model_validate(intent)
    assert {(error["pointer"], error["missing"]) for error in refused.value.errors()} == {
        (f"/carried/1/{field}", None)
    }
    assert f"/carried/1/{field}: " in str(refused.value)
    assert "required" not in str(refused.value)


@pytest.mark.parametrize("field", CARRIED_REQUIRED)
def test_a_carried_check_missing_a_field_is_refused(field: str) -> None:
    intent = _intent()
    del intent["carried"][1][field]
    found = violations(SEAL_INTENT_ID, intent)
    assert [(violation.pointer, violation.schema_path) for violation in found] == [
        ("/carried/1", f"{SEAL_INTENT_ID}#/$defs/carried_check/required")
    ]
    with pytest.raises(ContractRefusal, match=field):
        SealIntent.model_validate(intent)


def test_a_carried_check_of_kind_versions_is_refused_by_the_schema_and_the_checked_model() -> None:
    intent = _with_carried(kind="versions")
    assert _pointers(intent) == {"/carried/0/kind"}
    seal_intent_schema.SealIntent.model_validate(intent)  # the generated model drops the not
    with pytest.raises(ContractRefusal, match="/carried/0/kind"):
        SealIntent.model_validate(intent)


def test_a_carried_check_of_a_kind_that_is_not_a_bundle_kind_is_refused() -> None:
    assert _pointers(_with_carried(kind="results")) == {"/carried/0/kind"}


@pytest.mark.parametrize("subject", ["", ".", "..", "parts/LMP-0001", "parts\\LMP-0001"])
def test_a_subject_that_is_not_one_path_segment_is_refused(subject: str) -> None:
    intent = _with_carried(subject=subject)
    assert _pointers(intent) == {"/carried/0/subject"}
    with pytest.raises(ContractRefusal, match="subject"):
        SealIntent.model_validate(intent)


@pytest.mark.parametrize("subject", ["assembly\u0000", "\u0000", "LMP\u00000001"])
def test_a_subject_with_a_nul_is_refused_by_the_pattern_the_generated_model_keeps(subject: str) -> None:
    intent = _with_carried(subject=subject)
    assert _pointers(intent) == {"/carried/0/subject"}
    with pytest.raises(ValidationError, match="subject"):
        seal_intent_schema.SealIntent.model_validate(intent)
    with pytest.raises(ContractRefusal, match="subject"):
        SealIntent.model_validate(intent)


def test_a_subject_with_dots_inside_a_name_is_accepted() -> None:
    assert violations(SEAL_INTENT_ID, _with_carried(subject="LMP-0001..rev")) == []


def test_the_same_carried_check_twice_is_refused() -> None:
    intent = _intent()
    intent["carried"].append(copy.deepcopy(intent["carried"][0]))
    assert _pointers(intent) == {"/carried"}
    with pytest.raises(ContractRefusal, match="/carried"):
        SealIntent.model_validate(intent)


def test_a_staged_manifest_digest_that_is_not_hex_is_refused() -> None:
    assert _pointers(_with_carried(staged_manifest_sha256="g" * 64)) == {"/carried/0/staged_manifest_sha256"}


def test_a_key_the_contract_does_not_name_is_refused() -> None:
    assert _pointers({**_intent(), "job_id": "build-01JDQ3"}) == {""}
    assert _pointers(_with_carried(sealed_path=".benchhand/sealed/checks/v4/LMP-0001")) == {"/carried/0"}


def test_the_order_of_carried_checks_is_left_to_the_tool() -> None:
    intent = _intent()
    intent["carried"].reverse()
    assert violations(SEAL_INTENT_ID, intent) == []
    assert "sorted by kind, then by subject" in _schema()["description"]
    assert "a tool rule, not a schema rule" in _schema()["description"]


def test_the_description_keeps_the_build_digest_apart_from_the_version_digest() -> None:
    description = _schema()["description"]
    assert ".benchhand/staging/<job-id>/seal.json" in description
    assert "raw bytes of the version's manifest.json" in description
    assert "RFC 8785 canonical JSON" in description
    assert "different values" in description


@pytest.mark.skipif(shutil.which("node") is None, reason="needs node")
def test_the_ajv_validator_agrees_with_the_schema() -> None:
    missing_staged_manifest = _intent()
    del missing_staged_manifest["carried"][0]["staged_manifest_sha256"]
    duplicate = _intent()
    duplicate["carried"].append(copy.deepcopy(duplicate["carried"][0]))
    instances = [
        _intent(),
        missing_staged_manifest,
        _with_carried(kind="versions"),
        _with_carried(subject=".."),
        _with_carried(subject="assembly\u0000"),
        duplicate,
    ]
    script = (
        f"const {{ validate }} = await import({json.dumps(SEAL_INTENT_VALIDATOR.as_uri())});\n"
        f"console.log(JSON.stringify({json.dumps(instances)}.map((instance) => validate(instance))));\n"
    )
    run = subprocess.run(
        ["node", "--input-type=module", "-e", script], capture_output=True, text=True, check=True
    )
    assert json.loads(run.stdout) == [True, False, False, False, False, False]
