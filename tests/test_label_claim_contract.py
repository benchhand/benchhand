# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""record/label-claim.schema.json 0.1.0 (spec 003, plan Contracts, New 2; owner answer 003-Q1): the claim a seal
writes beside its version folder, .benchhand/sealed/versions/<V>.<sha12>.claim.json. It names the label
(FR-016), the version digest and the build digest, so two seals of one label leave two claims that a merge
keeps and validation can name (FR-024, FR-059)."""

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
from benchhand_contracts.models.record.label_claim_schema import (
    LabelClaim,
)
from pydantic import ValidationError

LABEL_CLAIM_ID = "https://benchhand.github.io/benchhand/contracts/record/label-claim.schema.json"
LABEL_CLAIM_VALIDATOR = (
    Path(__file__).resolve().parents[1] / "ui/shared/contracts/record/label-claim.validate.js"
)
REQUIRED = ["version", "manifest_sha256", "build_digest"]


def _schema() -> dict[str, Any]:
    return json.loads(
        files("benchhand_contracts").joinpath("schemas/record/label-claim.schema.json").read_text()
    )


def _claim() -> dict[str, Any]:
    (claim,) = _schema()["examples"]
    return copy.deepcopy(claim)


def _without(field: str) -> dict[str, Any]:
    claim = _claim()
    del claim[field]
    return claim


def _pointers(instance: dict[str, Any]) -> set[str]:
    return {violation.pointer for violation in violations(LABEL_CLAIM_ID, instance)}


def test_a_label_claim_loads_into_the_generated_model() -> None:
    claim = _claim()
    assert violations(LABEL_CLAIM_ID, claim) == []
    model = LabelClaim.model_validate(claim)
    assert (model.version, model.manifest_sha256[:12]) == ("v4", "9f2c4e1a7b3d")
    assert model.manifest_sha256 != model.build_digest


@pytest.mark.parametrize("field", REQUIRED)
def test_a_label_claim_missing_a_field_is_refused(field: str) -> None:
    found = violations(LABEL_CLAIM_ID, _without(field))
    assert [(violation.pointer, violation.schema_path) for violation in found] == [
        ("", f"{LABEL_CLAIM_ID}#/required")
    ]


def test_the_generated_model_refuses_a_claim_without_its_version_digest() -> None:
    with pytest.raises(ValidationError, match="manifest_sha256"):
        LabelClaim.model_validate(_without("manifest_sha256"))


@pytest.mark.parametrize("field", ["manifest_sha256", "build_digest"])
@pytest.mark.parametrize(
    "digest",
    ["9F2C4E1A7B3D5F6E8091A2B3C4D5E6F708192A3B4C5D6E7F8091A2B3C4D5E6F7", "9f2c4e1a7b3d", "g" * 64],
)
def test_a_digest_that_is_not_64_lowercase_hex_digits_is_refused(field: str, digest: str) -> None:
    assert _pointers({**_claim(), field: digest}) == {f"/{field}"}
    with pytest.raises(ValidationError, match=field):
        LabelClaim.model_validate({**_claim(), field: digest})


@pytest.mark.parametrize("label", ["4", "v0", "v04", "V4"])
def test_a_label_that_is_not_a_built_version_label_is_refused(label: str) -> None:
    assert _pointers({**_claim(), "version": label}) == {"/version"}


def test_a_key_the_contract_does_not_name_is_refused() -> None:
    found = violations(LABEL_CLAIM_ID, {**_claim(), "path": ".benchhand/sealed/versions/v4"})
    assert [violation.schema_path for violation in found] == [f"{LABEL_CLAIM_ID}#/additionalProperties"]


def test_the_description_names_the_claim_file_and_keeps_the_two_digests_apart() -> None:
    description = _schema()["description"]
    assert ".benchhand/sealed/versions/<V>.<first 12 hex digits of manifest_sha256>.claim.json" in description
    assert "raw bytes of that folder's manifest.json" in description
    assert "RFC 8785 canonical JSON" in description
    assert "different values" in description


@pytest.mark.skipif(shutil.which("node") is None, reason="needs node")
def test_the_ajv_validator_agrees_with_the_schema() -> None:
    instances = [_claim(), _without("manifest_sha256"), {**_claim(), "build_digest": "g" * 64}]
    script = (
        f"const {{ validate }} = await import({json.dumps(LABEL_CLAIM_VALIDATOR.as_uri())});\n"
        f"console.log(JSON.stringify({json.dumps(instances)}.map((instance) => validate(instance))));\n"
    )
    run = subprocess.run(
        ["node", "--input-type=module", "-e", script], capture_output=True, text=True, check=True
    )
    assert json.loads(run.stdout) == [True, False, False]
