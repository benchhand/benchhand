# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""record/change-impact.schema.json 0.1.0 (spec 013, plan Contracts; data-model.md, Change impact): the payload of
flow.impact. Its change set is keyed by spec 007's subject keys, a subject only on the earlier side is a removal
(FR-057), and truncated counts what the payload's cut left out (FR-056)."""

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
from benchhand_contracts.models.record.change_impact_schema import (
    BenchhandChangeImpactFlowImpactPayloadProvisional,
)

CHANGE_IMPACT_ID = "https://benchhand.github.io/benchhand/contracts/record/change-impact.schema.json"
CHANGE_IMPACT_VALIDATOR = (
    Path(__file__).resolve().parents[1] / "ui/shared/contracts/record/change-impact.validate.js"
)


def _schema() -> dict[str, Any]:
    return json.loads(
        files("benchhand_contracts").joinpath("schemas/record/change-impact.schema.json").read_text()
    )


def _impact() -> dict[str, Any]:
    (impact,) = _schema()["examples"]
    return copy.deepcopy(impact)


def _pointers(instance: dict[str, Any]) -> set[str]:
    return {violation.pointer for violation in violations(CHANGE_IMPACT_ID, instance)}


def test_the_example_validates_carries_removals_and_loads_into_the_generated_model() -> None:
    impact = _impact()
    assert violations(CHANGE_IMPACT_ID, impact) == []
    assert impact["removals"] == ["IF-001"]
    model = BenchhandChangeImpactFlowImpactPayloadProvisional.model_validate(impact)
    assert model.status.value == "impact"


def test_an_extra_property_is_refused() -> None:
    found = violations(CHANGE_IMPACT_ID, {**_impact(), "max_entries": 1000})
    assert [violation.schema_path for violation in found] == [f"{CHANGE_IMPACT_ID}#/additionalProperties"]


@pytest.mark.parametrize("key", ["TST-0001", "IF-001", "op:fit_lens", "REQ-001", "product"])
def test_every_subject_key_form_is_accepted(key: str) -> None:
    assert violations(CHANGE_IMPACT_ID, {**_impact(), "changed": {key: ["geometry"]}}) == []


def test_a_change_set_key_that_is_not_a_subject_key_is_refused() -> None:
    assert _pointers({**_impact(), "changed": {"design/product.yaml": ["geometry"]}}) == {
        "/changed/design~1product.yaml"
    }


def test_a_domain_spec_007_does_not_fingerprint_is_refused() -> None:
    assert _pointers({**_impact(), "changed": {"TST-0001": ["colour"]}}) == {"/changed/TST-0001/0"}


def test_only_stale_evidence_may_be_unrecorded() -> None:
    assert violations(CHANGE_IMPACT_ID, {**_impact(), "stale_evidence": {"EV-001": ["unrecorded"]}}) == []
    assert _pointers({**_impact(), "changed": {"TST-0001": ["unrecorded"]}}) == {"/changed/TST-0001/0"}


def test_truncated_names_only_a_cut_list_with_a_positive_count() -> None:
    assert violations(CHANGE_IMPACT_ID, {**_impact(), "truncated": {"removals": 3}}) == []
    # findings is a payload list, so a cut of it is named too (FR-056)
    assert violations(CHANGE_IMPACT_ID, {**_impact(), "truncated": {"findings": 3}}) == []
    assert _pointers({**_impact(), "truncated": {"selection": 3}}) == {"/truncated/selection"}
    assert _pointers({**_impact(), "truncated": {"removals": 0}}) == {"/truncated/removals"}


def test_an_unread_input_may_name_a_sealed_path() -> None:
    unread = {"input": ".benchhand/sealed/versions/v1/manifest.json", "subjects": ["product"]}
    assert violations(CHANGE_IMPACT_ID, {**_impact(), "status": "incomplete", "incomplete": [unread]}) == []


def test_a_status_outside_the_three_is_refused() -> None:
    assert _pointers({**_impact(), "status": "partial"}) == {"/status"}


@pytest.mark.skipif(shutil.which("node") is None, reason="needs node")
def test_the_ajv_validator_agrees_with_the_schema() -> None:
    instances = [_impact(), {**_impact(), "max_entries": 1000}, {**_impact(), "removals": ["design"]}]
    script = (
        f"const {{ validate }} = await import({json.dumps(CHANGE_IMPACT_VALIDATOR.as_uri())});\n"
        f"console.log(JSON.stringify({json.dumps(instances)}.map((instance) => validate(instance))));\n"
    )
    run = subprocess.run(
        ["node", "--input-type=module", "-e", script], capture_output=True, text=True, check=True
    )
    assert json.loads(run.stdout) == [True, False, False]
