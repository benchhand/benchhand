# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""record/service-scope.schema.json 0.1.0 (spec 007, plan Contracts, New 1; research R2; FR-032): the shape of the
service-class table, which gives each service class the obligation families a release must resolve, the evidence
levels at which they count and may be claimed, and whether the class permits a trial or a waiver."""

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
from benchhand_contracts.models.record.common_schema import ServiceClass
from benchhand_contracts.models.record.service_scope_schema import (
    BenchhandServiceClassTableServiceScopeYamlProvisional,
)
from pydantic import ValidationError

SERVICE_SCOPE_ID = "https://benchhand.github.io/benchhand/contracts/record/service-scope.schema.json"
SERVICE_SCOPE_VALIDATOR = (
    Path(__file__).resolve().parents[1] / "ui/shared/contracts/record/service-scope.validate.js"
)


def _schema() -> dict[str, Any]:
    return json.loads(
        files("benchhand_contracts").joinpath("schemas/record/service-scope.schema.json").read_text()
    )


def _table() -> dict[str, Any]:
    (table,) = _schema()["examples"]
    return copy.deepcopy(table)


def _with_policy(name: str, value: object) -> dict[str, Any]:
    table = _table()
    table["classes"]["appearance_concept"][name] = value
    return table


def _schema_paths(instance: dict[str, Any]) -> list[str]:
    return [violation.schema_path for violation in violations(SERVICE_SCOPE_ID, instance)]


def test_the_example_table_validates_and_loads_into_the_generated_model() -> None:
    table = _table()
    assert violations(SERVICE_SCOPE_ID, table) == []
    model = BenchhandServiceClassTableServiceScopeYamlProvisional.model_validate(table)
    assert model.always_in_scope == ["requirement.", "policy."]
    assert {name.value for name in model.classes} == {"appearance_concept", "safety_critical"}
    assert model.classes[ServiceClass.safety_critical].families == "all"


def test_the_example_is_self_contained_with_two_classes_and_both_families_forms() -> None:
    classes = _table()["classes"]
    assert len(classes) == 2
    assert sorted(type(policy["families"]).__name__ for policy in classes.values()) == ["list", "str"]


@pytest.mark.parametrize("field", ["levels", "claims"])
def test_an_unknown_evidence_level_is_refused(field: str) -> None:
    table = _with_policy(field, ["cad_valid", "inspected"])
    assert [violation.pointer for violation in violations(SERVICE_SCOPE_ID, table)] == [
        f"/classes/appearance_concept/{field}/1"
    ]
    with pytest.raises(ValidationError, match=field):
        BenchhandServiceClassTableServiceScopeYamlProvisional.model_validate(table)


@pytest.mark.parametrize("families", ["none", "intent.", {"all": True}, 1, None])
def test_a_families_value_that_is_neither_a_list_nor_all_is_refused(families: object) -> None:
    table = _with_policy("families", families)
    assert _schema_paths(table) == [f"{SERVICE_SCOPE_ID}#/$defs/ServiceClassPolicy/properties/families/anyOf"]
    with pytest.raises(ValidationError, match="families"):
        BenchhandServiceClassTableServiceScopeYamlProvisional.model_validate(table)


@pytest.mark.parametrize("prefix", ["Intent.", ".cad", "cad..", "cad.*", ""])
def test_a_family_prefix_outside_the_family_grammar_is_refused(prefix: str) -> None:
    table = _with_policy("families", ["intent.", prefix])
    assert _schema_paths(table) == [f"{SERVICE_SCOPE_ID}#/$defs/family_prefix/pattern"]


@pytest.mark.parametrize("field", ["levels", "claims"])
@pytest.mark.parametrize("levels", [[], ["cad_valid", "cad_valid"]])
def test_levels_and_claims_are_non_empty_sets(field: str, levels: list[str]) -> None:
    assert [violation.pointer for violation in violations(SERVICE_SCOPE_ID, _with_policy(field, levels))] == [
        f"/classes/appearance_concept/{field}"
    ]


def test_an_extra_property_is_refused_on_the_table_and_on_a_policy() -> None:
    assert _schema_paths({**_table(), "version": 1}) == [f"{SERVICE_SCOPE_ID}#/additionalProperties"]
    assert _schema_paths(_with_policy("rigor", "regulated")) == [
        f"{SERVICE_SCOPE_ID}#/$defs/ServiceClassPolicy/additionalProperties"
    ]


@pytest.mark.parametrize("name", ["unknown", "prototype"])
def test_a_class_key_that_is_not_a_known_service_class_is_refused(name: str) -> None:
    table = _table()
    table["classes"][name] = table["classes"]["appearance_concept"]
    assert [violation.pointer for violation in violations(SERVICE_SCOPE_ID, table)] == [f"/classes/{name}"]


@pytest.mark.parametrize("field", ["trial", "waivers"])
def test_trial_and_waivers_are_booleans(field: str) -> None:
    assert _schema_paths(_with_policy(field, "no")) == [
        f"{SERVICE_SCOPE_ID}#/$defs/ServiceClassPolicy/properties/{field}/type"
    ]


@pytest.mark.skipif(shutil.which("node") is None, reason="needs node")
def test_the_ajv_validator_agrees_with_the_schema() -> None:
    unknown_key = _table()
    unknown_key["classes"]["unknown"] = unknown_key["classes"]["appearance_concept"]
    instances = [
        _table(),
        _with_policy("levels", ["inspected"]),
        _with_policy("families", "none"),
        {**_table(), "version": 1},
        unknown_key,
        _with_policy("claims", ["cad_valid", "cad_valid"]),
    ]
    script = (
        f"const {{ validate }} = await import({json.dumps(SERVICE_SCOPE_VALIDATOR.as_uri())});\n"
        f"console.log(JSON.stringify({json.dumps(instances)}.map((instance) => validate(instance))));\n"
    )
    run = subprocess.run(
        ["node", "--input-type=module", "-e", script], capture_output=True, text=True, check=True
    )
    assert json.loads(run.stdout) == [True, False, False, False, False, False]
