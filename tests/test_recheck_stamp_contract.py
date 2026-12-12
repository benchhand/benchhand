# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""record/recheck-stamp.schema.json 0.1.0 (spec 013, plan Contracts; data-model.md, Recheck stamp): the stamp at
.benchhand/recheck.json. It binds to the gate decision, never to a date (FR-032), and each manifest entry is a Git
blob id and the SHA-256 of the file's bytes, with no record digest (FR-079)."""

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
from benchhand_contracts.models.record.recheck_stamp_schema import BenchhandRecheckStampRecheckJsonProvisional

RECHECK_STAMP_ID = "https://benchhand.github.io/benchhand/contracts/record/recheck-stamp.schema.json"
RECHECK_STAMP_VALIDATOR = (
    Path(__file__).resolve().parents[1] / "ui/shared/contracts/record/recheck-stamp.validate.js"
)
PART = "design/parts/TST-0001/part.yaml"
PART_POINTER = "/manifest/design~1parts~1TST-0001~1part.yaml"
SHA256_BLOB = "4d3f8e0c" * 8


def _schema() -> dict[str, Any]:
    return json.loads(
        files("benchhand_contracts").joinpath("schemas/record/recheck-stamp.schema.json").read_text()
    )


def _stamp() -> dict[str, Any]:
    (stamp,) = _schema()["examples"]
    return copy.deepcopy(stamp)


def _pointers(instance: dict[str, Any]) -> set[str]:
    return {violation.pointer for violation in violations(RECHECK_STAMP_ID, instance)}


def test_the_example_validates_carries_a_manifest_entry_and_loads_into_the_generated_model() -> None:
    stamp = _stamp()
    assert violations(RECHECK_STAMP_ID, stamp) == []
    assert set(stamp["manifest"][PART]) == {"blob", "sha256"}
    model = BenchhandRecheckStampRecheckJsonProvisional.model_validate(stamp)
    assert model.decision == "DR-004"


@pytest.mark.parametrize("field", ["date", "record_sha256"])
def test_a_date_or_a_record_digest_is_refused_as_an_extra_property(field: str) -> None:
    found = violations(RECHECK_STAMP_ID, {**_stamp(), field: "2026-12-10" if field == "date" else "e" * 64})
    assert [violation.schema_path for violation in found] == [f"{RECHECK_STAMP_ID}#/additionalProperties"]


def test_a_blob_id_of_either_git_hash_algorithm_is_accepted() -> None:
    stamp = _stamp()
    stamp["manifest"][PART]["blob"] = SHA256_BLOB
    assert violations(RECHECK_STAMP_ID, stamp) == []


@pytest.mark.parametrize("blob", ["3b18e512", "3B18E512DBA79E4C8300DD08AEB37F8E728B8DAD", "a" * 50])
def test_a_blob_that_is_not_a_git_object_id_is_refused(blob: str) -> None:
    stamp = _stamp()
    stamp["manifest"][PART]["blob"] = blob
    assert _pointers(stamp) == {f"{PART_POINTER}/blob"}


def test_a_manifest_entry_without_its_sha256_is_refused() -> None:
    stamp = _stamp()
    del stamp["manifest"][PART]["sha256"]
    assert _pointers(stamp) == {PART_POINTER}


def test_a_manifest_path_outside_the_record_is_refused() -> None:
    stamp = _stamp()
    stamp["manifest"] = {"../design/part.yaml": stamp["manifest"][PART]}
    assert _pointers(stamp) == {"/manifest/..~1design~1part.yaml"}


@pytest.mark.skipif(shutil.which("node") is None, reason="needs node")
def test_the_ajv_validator_agrees_with_the_schema() -> None:
    instances = [_stamp(), {**_stamp(), "record_sha256": "e" * 64}, {**_stamp(), "date": "2026-12-10"}]
    script = (
        f"const {{ validate }} = await import({json.dumps(RECHECK_STAMP_VALIDATOR.as_uri())});\n"
        f"console.log(JSON.stringify({json.dumps(instances)}.map((instance) => validate(instance))));\n"
    )
    run = subprocess.run(
        ["node", "--input-type=module", "-e", script], capture_output=True, text=True, check=True
    )
    assert json.loads(run.stdout) == [True, False, False]
