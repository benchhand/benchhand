# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""provider/warm-state: spec 010's warm-up state, the four values and the progress line, published for spec 009's
doctor report to refer to (FR-036; spec 009 FR-024; ledger 009-M6; bead bhn-ovol5)."""

from __future__ import annotations

import json
import shutil
from importlib.resources import files
from pathlib import Path
from typing import Any, get_args

import pytest
from ajv_support import ajv_verdicts
from benchhand_contracts import violations
from benchhand_contracts.models.provider.warm_state_schema import WarmState, WarmUpValue
from benchhand_core.providers.environments import builder
from contracts_gen.bump import VERSIONING_DOC, has_history
from jsonschema import Draft202012Validator
from referencing import Registry, Resource

WARM_STATE_ID = "https://benchhand.github.io/benchhand/contracts/provider/warm-state.schema.json"
SCHEMAS = files("benchhand_contracts") / "schemas"
REPO_ROOT = Path(__file__).resolve().parents[1]
AJV_VALIDATOR = REPO_ROOT / "ui" / "shared" / "contracts" / "provider" / "warm-state.validate.js"
AJV_READY = (
    shutil.which("node") is not None and (REPO_ROOT / "ui" / "shared" / "node_modules" / "ajv").is_dir()
)

VALID: list[dict[str, Any]] = [
    {"state": "missing"},
    {"state": "running"},
    {"state": "running", "progress": "resolving"},
    {"state": "running", "progress": "Downloading cadquery (1.2 MiB)"},
    {"state": "running", "progress": "x" * 512},
    {"state": "stopped"},
    {"state": "finished"},
]

REFUSED: list[tuple[dict[str, Any], str]] = [
    ({}, ""),
    ({"state": "ready"}, "/state"),
    ({"state": "Running"}, "/state"),
    ({"state": "missing", "progress": "resolving"}, ""),
    ({"state": "stopped", "progress": "Building cadquery"}, ""),
    ({"state": "finished", "progress": "Installed 12 packages"}, ""),
    ({"state": "running", "progress": ""}, "/progress"),
    ({"state": "running", "progress": "x" * 513}, "/progress"),
    ({"state": "running", "progress": "one\ntwo"}, "/progress"),
    ({"state": "running", "progress": "one\rtwo"}, "/progress"),
    ({"state": "running", "progress": "one\n"}, "/progress"),
    ({"state": "running", "availability": "ready"}, ""),
]


def _schema() -> dict[str, Any]:
    return json.loads((SCHEMAS / "provider" / "warm-state.schema.json").read_text())


def test_provider_warm_state_is_published_with_the_four_warm_up_values() -> None:
    schema = _schema()
    assert schema["$id"] == WARM_STATE_ID
    assert (schema["x-version"], schema["x-status"]) == ("0.1.0", "provisional")
    assert schema["required"] == ["state"]
    assert sorted(schema["properties"]) == ["progress", "state"]
    assert schema["$defs"]["WarmUpValue"]["enum"] == ["missing", "running", "stopped", "finished"]
    # The runtime's warm-up values are the contract's, so the doctor can present what the warmer reports.
    assert get_args(builder.WarmState) == ("missing", "running", "stopped", "finished")


@pytest.mark.parametrize("instance", VALID, ids=[json.dumps(case)[:40] for case in VALID])
def test_each_warm_up_value_and_a_running_progress_line_validates(instance: dict[str, Any]) -> None:
    assert violations(WARM_STATE_ID, instance) == []


@pytest.mark.parametrize(("instance", "pointer"), REFUSED, ids=[json.dumps(case)[:40] for case, _ in REFUSED])
def test_a_progress_line_off_a_running_warm_up_or_an_unknown_value_is_refused(
    instance: dict[str, Any], pointer: str
) -> None:
    assert {violation.pointer for violation in violations(WARM_STATE_ID, instance)} == {pointer}


def test_a_schema_that_refers_to_warm_state_resolves_it_and_refuses_a_multiline_progress() -> None:
    referrer = {
        "$schema": "https://json-schema.org/draft/2020-12/schema",
        "$id": "https://benchhand.github.io/benchhand/contracts/env/referrer.schema.json",
        "type": "object",
        "properties": {"warm": {"$ref": "../provider/warm-state.schema.json"}},
        "required": ["warm"],
    }
    registry: Registry[Any] = Registry().with_resource(WARM_STATE_ID, Resource.from_contents(_schema()))
    validator = Draft202012Validator(referrer, registry=registry)

    def errors(warm: dict[str, Any]) -> list[str]:
        return [error.json_path for error in validator.iter_errors({"warm": warm})]

    assert errors({"state": "running", "progress": "resolving"}) == []
    assert errors({"state": "running", "progress": "one\ntwo"}) == ["$.warm.progress"]


def test_just_contracts_generates_the_python_model() -> None:
    assert [value.value for value in WarmUpValue] == ["missing", "running", "stopped", "finished"]
    state = WarmState.model_validate({"state": "running", "progress": "resolving"})
    assert (state.state, state.progress) == (WarmUpValue.running, "resolving")
    assert WarmState.model_validate({"state": "finished"}).model_dump(mode="json", exclude_none=True) == {
        "state": "finished"
    }


def test_just_contracts_generates_an_ajv_validator_that_agrees() -> None:
    if not AJV_READY:
        pytest.skip("needs node and `pnpm install` in ui/")
    refused = [instance for instance, _ in REFUSED]
    assert ajv_verdicts(AJV_VALIDATOR, VALID + refused) == [True] * len(VALID) + [False] * len(refused)


def test_the_versioning_doc_has_the_warm_state_history_sentence() -> None:
    doc = (REPO_ROOT / VERSIONING_DOC).read_text()
    assert has_history(doc, "provider/warm-state.schema.json", _schema()["x-version"])
