# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""record/common.schema.json 2.0.0: `file_hash.path` names a file under design/ or a file inside a sealed bundle under
.benchhand/sealed/, so a ledger entry's artifacts can cite a sealed check's file (bead bhn-10k6m; spec 003, FR-006;
the bhn-9rr9 lead ruling, option A). The published schema, its Ajv validator and the generated model agree."""

from __future__ import annotations

import copy
import json
from importlib.resources import files
from pathlib import Path
from typing import Any

import pytest
from ajv_support import ajv_verdicts
from benchhand_contracts import violations
from benchhand_contracts.models.record.common_schema import FileHash
from pydantic import ValidationError

REPO = Path(__file__).resolve().parents[1]
LEDGER_ID = "https://benchhand.github.io/benchhand/contracts/record/manufacturing-evidence.schema.json"
LEDGER_VALIDATOR = REPO / "ui/shared/contracts/record/manufacturing-evidence.validate.js"
SHA = "b" * 64
SEALED_RESULT = ".benchhand/sealed/checks/v1/route/result.json"


def _ledger_citing(path: str) -> dict[str, Any]:
    """The contract's ledger example, its first entry's one artifact at `path`."""
    schema = json.loads(
        files("benchhand_contracts").joinpath("schemas/record/manufacturing-evidence.schema.json").read_text()
    )
    ledger = copy.deepcopy(schema["examples"][0])
    ledger["entries"][0]["artifacts"] = [{"path": path, "sha256": SHA}]
    return ledger


def _pointers(ledger: dict[str, Any]) -> set[str]:
    return {violation.pointer for violation in violations(LEDGER_ID, ledger)}


@pytest.mark.parametrize(
    "path",
    [
        SEALED_RESULT,
        ".benchhand/sealed/versions/v1/build/parts/LMP-0001.stl",
        "design/manufacturing/sources/test.csv",
    ],
)
def test_a_ledger_artifact_may_name_a_file_inside_a_sealed_bundle_or_under_design(path: str) -> None:
    """A sealed check's result.json is a file a ledger entry can cite by its sha256, as a design/ file is."""
    assert _pointers(_ledger_citing(path)) == set()
    assert FileHash.model_validate({"path": path, "sha256": SHA}).path == path


def test_a_ledger_artifact_under_the_prototype_hw_folder_stays_valid() -> None:
    """Every path the schema accepted before, a legacy hw/ one among them, it still accepts."""
    assert _pointers(_ledger_citing("hw/checks/v1/route/result.json")) == set()


@pytest.mark.parametrize(
    "path",
    [
        ".benchhand/staging/job-1/results/checks/route/result.json",
        ".benchhand/state.sqlite",
        ".benchhand/sealed/../design/product.yaml",
        ".benchhand/sealed/checks/./v1/result.json",
        ".benchhand/sealed/",
        "/abs/.benchhand/sealed/checks/v1/route/result.json",
        "benchhand/sealed/checks/v1/route/result.json",
    ],
)
def test_a_ledger_artifact_outside_design_hw_and_the_sealed_folder_is_refused(path: str) -> None:
    """A staged result is scratch, the rest of .benchhand/ is no record, and a . or .. segment never resolves
    out of the sealed folder: each is refused at the artifact's path."""
    assert _pointers(_ledger_citing(path)) == {"/entries/0/artifacts/0/path"}


def test_the_ajv_validator_agrees_on_a_sealed_artifact_and_a_staged_one() -> None:
    """The UI's compiled validator takes the same widened arm and refuses the staged path."""
    staged = ".benchhand/staging/job-1/results/checks/route/result.json"
    verdicts = ajv_verdicts(LEDGER_VALIDATOR, [_ledger_citing(SEALED_RESULT), _ledger_citing(staged)])
    assert verdicts == [True, False]


def test_the_generated_model_refuses_a_staged_artifact() -> None:
    with pytest.raises(ValidationError):
        FileHash.model_validate({"path": ".benchhand/staging/job-1/results/result.json", "sha256": SHA})
