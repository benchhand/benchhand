# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""provider/freecad-job: the JobSpec the FreeCAD job runner writes and the JobResult a job writes back (spec 015,
F5; FR-029, FR-048, FR-062, FR-068; data-model.md, FreeCAD job)."""

from __future__ import annotations

import json
import re
from importlib.resources import files
from pathlib import Path
from typing import Any

from benchhand_contracts import violations
from benchhand_contracts.models.provider.freecad_job_schema import JobResult, JobSpec

BASE = "https://benchhand.dev/contracts"
JOB_ID = f"{BASE}/provider/freecad-job.schema.json"
SPEC_ID = f"{JOB_ID}#/$defs/JobSpec"
RESULT_ID = f"{JOB_ID}#/$defs/JobResult"
CONTRACTS = files("benchhand_contracts")
VERSIONING = (
    Path(__file__).resolve().parents[1] / "docs" / "contract" / "versions" / "provider" / "freecad-job.md"
)
RUN_ID = "3f2a9c1e7b5d4086a1c2e3f405162738"

SPEC: dict[str, Any] = {
    "run_id": RUN_ID,
    "hook": "cad-app/drawing",
    "params": {"projectRoot": "/p", "outDir": "/p/.benchhand/out/x", "input": {}},
    "result_path": "/tmp/benchhand-job-1/result.json",
}
OK: dict[str, Any] = {
    "run_id": RUN_ID,
    "status": "ok",
    "result": {"coverage": {"status": "pass"}, "artifacts": []},
}
FAILED: dict[str, Any] = {
    "run_id": RUN_ID,
    "status": "failed",
    "finding": {
        "code": "freecad.job_result_invalid",
        "severity": "error",
        "message": "The job wrote no result.",
        "subject": "cad-app/drawing",
    },
}


def _schema() -> dict[str, Any]:
    return json.loads((CONTRACTS / "schemas" / "provider" / "freecad-job.schema.json").read_text())


def _pointers(schema_id: str, instance: Any) -> list[str]:
    return [violation.pointer for violation in violations(schema_id, instance)]


def test_job_spec_and_result_validate() -> None:
    document = json.loads((CONTRACTS / "examples" / "provider" / "freecad-job.examples.json").read_text())
    examples = {case["schema_id"]: case["valid"] for case in document["cases"]}
    assert [example["status"] for example in examples[RESULT_ID]] == ["ok", "failed"]
    assert len(examples[SPEC_ID]) == 1
    for schema_id, instances in examples.items():
        assert [violations(schema_id, instance) for instance in instances] == [[]] * len(instances)
    assert JobSpec.model_validate(SPEC).hook.value == "cad-app/drawing"
    assert JobResult.model_validate(OK).status.value == "ok"
    assert _pointers(SPEC_ID, SPEC) == []
    assert [_pointers(JOB_ID, document) for document in (SPEC, OK, FAILED)] == [[], [], []]
    assert _pointers(RESULT_ID, OK) == []
    assert _pointers(RESULT_ID, FAILED) == []


def test_a_result_with_an_unknown_field_is_refused() -> None:
    assert _pointers(RESULT_ID, {**OK, "elapsed_ms": 12}) == [""]
    assert _pointers(SPEC_ID, {**SPEC, "timeout_s": 60}) == [""]


def test_an_ok_result_without_result_is_refused() -> None:
    assert _pointers(RESULT_ID, {"run_id": RUN_ID, "status": "ok"}) == [""]
    assert _pointers(RESULT_ID, {**OK, "finding": FAILED["finding"]}) == [""]


def test_a_failed_result_without_finding_is_refused() -> None:
    assert _pointers(RESULT_ID, {"run_id": RUN_ID, "status": "failed"}) == [""]
    assert _pointers(RESULT_ID, {**FAILED, "result": OK["result"]}) == [""]


def test_params_follow_the_hooks_params_model_and_only_freecad_hooks_are_jobs() -> None:
    assert _pointers(SPEC_ID, {**SPEC, "params": {**SPEC["params"], "extra": 1}}) == ["/params"]
    assert _pointers(SPEC_ID, {**SPEC, "hook": "cad-app/unfold"}) == ["/hook"]
    assert _pointers(SPEC_ID, {**SPEC, "run_id": "bad id"}) == ["/run_id"]


def test_job_spec_has_no_deadline() -> None:
    """FR-062: the host owns the hook's deadline."""
    spec = _schema()["$defs"]["JobSpec"]
    assert sorted(spec["properties"]) == ["hook", "params", "result_path", "run_id"]
    assert _pointers(SPEC_ID, {**SPEC, "deadline": "2026-12-18T10:00:00Z"}) == [""]


def test_the_result_path_lies_in_the_calls_scratch_folder_outside_out_dir() -> None:
    """FR-068."""
    description = _schema()["$defs"]["JobSpec"]["properties"]["result_path"]["description"]
    assert "inside the call's private scratch folder, outside the request's outDir" in description


def test_versioning_lists_freecad_job_at_0_3_0_provisional() -> None:
    schema = _schema()
    assert (schema["x-version"], schema["x-status"]) == ("0.3.0", "provisional")
    text = VERSIONING.read_text(encoding="utf-8")
    assert re.search(r"`provider/freecad-job\.schema\.json` \(version `0\.2\.0`\) is provisional", text)
