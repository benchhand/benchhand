# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""record/staged-build.schema.json 0.1.0 (spec 003, plan Contracts, New 1): build.json, a staged build's complete
mark. Its job and completion time order the builds (FR-058, FR-061); it maps each record input and each output
to its sha256 and lists each part's outputs (FR-054); its RFC 8785 sha256 is the build digest, not the version
digest (FR-059)."""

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
from benchhand_contracts.models.record.staged_build_schema import (
    StagedBuildManifest,
)
from pydantic import ValidationError

STAGED_BUILD_ID = "https://benchhand.github.io/benchhand/contracts/record/staged-build.schema.json"
STAGED_BUILD_VALIDATOR = (
    Path(__file__).resolve().parents[1] / "ui/shared/contracts/record/staged-build.validate.js"
)
REQUIRED = ["job_id", "completed_at", "inputs", "outputs", "binaries", "parts"]


def _schema() -> dict[str, Any]:
    return json.loads(
        files("benchhand_contracts").joinpath("schemas/record/staged-build.schema.json").read_text()
    )


def _build() -> dict[str, Any]:
    (build,) = [example for example in _schema()["examples"] if example["parts"]]
    return copy.deepcopy(build)


def _without(field: str) -> dict[str, Any]:
    build = _build()
    del build[field]
    return build


def _pointers(instance: dict[str, Any]) -> set[str]:
    return {violation.pointer for violation in violations(STAGED_BUILD_ID, instance)}


def test_a_staged_build_loads_into_the_generated_model() -> None:
    build = _build()
    assert violations(STAGED_BUILD_ID, build) == []
    model = StagedBuildManifest.model_validate(build)
    assert (model.job_id, model.completed_at.isoformat()) == ("build-01JDQ3", "2026-11-28T09:30:00+00:00")
    owned = {output for part in model.parts.values() for output in part.outputs or []}
    assert owned == {"parts/LMP-0001.step"}
    assert set(model.outputs) == owned | {"assembly.step"}


def test_a_build_without_binaries_or_parts_says_so_with_empty_values() -> None:
    assert violations(STAGED_BUILD_ID, {**_build(), "binaries": [], "parts": {}}) == []


@pytest.mark.parametrize("field", REQUIRED)
def test_a_staged_build_missing_a_field_is_refused(field: str) -> None:
    found = violations(STAGED_BUILD_ID, _without(field))
    assert [(violation.pointer, violation.schema_path) for violation in found] == [
        ("", f"{STAGED_BUILD_ID}#/required")
    ]


def test_the_generated_model_refuses_a_build_without_its_completion_time() -> None:
    with pytest.raises(ValidationError, match="completed_at"):
        StagedBuildManifest.model_validate(_without("completed_at"))


def test_a_version_label_is_refused_because_a_staged_build_has_none() -> None:
    found = violations(STAGED_BUILD_ID, {**_build(), "version": "v4"})
    assert [violation.schema_path for violation in found] == [f"{STAGED_BUILD_ID}#/additionalProperties"]


def test_a_completion_time_without_an_offset_is_refused() -> None:
    assert _pointers({**_build(), "completed_at": "2026-11-28T09:30:00"}) == {"/completed_at"}


def test_a_part_output_under_build_is_refused() -> None:
    build = _build()
    build["parts"]["LMP-0001"]["outputs"] = ["build/parts/LMP-0001.step"]
    assert _pointers(build) == {"/parts/LMP-0001/outputs/0"}


def test_a_part_output_with_two_dots_in_a_name_is_refused() -> None:
    build = _build()
    build["parts"]["LMP-0001"]["outputs"] = ["parts/gear..rev.step"]
    assert _pointers(build) == {"/parts/LMP-0001/outputs/0"}


def test_a_binaries_entry_under_build_is_refused() -> None:
    assert _pointers({**_build(), "binaries": ["build/assembly.step"]}) == {"/binaries/0"}


def test_a_binaries_entry_that_is_not_an_outputs_key_is_left_to_the_tool() -> None:
    assert violations(STAGED_BUILD_ID, {**_build(), "binaries": ["missing.step"]}) == []
    assert "a tool rule, not a schema rule" in _schema()["description"]


def test_the_description_keeps_the_build_digest_apart_from_the_version_digest() -> None:
    description = _schema()["description"]
    assert "RFC 8785 canonical JSON" in description
    assert "raw bytes of a version's manifest.json" in description
    assert "different value" in description


@pytest.mark.skipif(shutil.which("node") is None, reason="needs node")
def test_the_ajv_validator_agrees_with_the_schema() -> None:
    instances = [_build(), _without("completed_at"), {**_build(), "binaries": ["build/assembly.step"]}]
    script = (
        f"const {{ validate }} = await import({json.dumps(STAGED_BUILD_VALIDATOR.as_uri())});\n"
        f"console.log(JSON.stringify({json.dumps(instances)}.map((instance) => validate(instance))));\n"
    )
    run = subprocess.run(
        ["node", "--input-type=module", "-e", script], capture_output=True, text=True, check=True
    )
    assert json.loads(run.stdout) == [True, False, False]
