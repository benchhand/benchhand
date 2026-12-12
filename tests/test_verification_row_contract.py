# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""record/verification-row.schema.json 2.0.0 (spec 007, FR-005, FR-009, FR-031; lead decision 007-Q3): the
not_applicable result, the optional reason and decision columns, a not_applicable row with one of them and a
waived row with both."""

from __future__ import annotations

import json
import shutil
import subprocess
from importlib.resources import files
from pathlib import Path
from typing import Any

import pytest
from benchhand_contracts import ContractRefusal, VerificationRow, violations
from benchhand_core.record.formats import parse_csv, render_csv

VERIFICATION_ROW_ID = "https://benchhand.github.io/benchhand/contracts/record/verification-row.schema.json"
REPO = Path(__file__).resolve().parents[1]
VERIFICATION_ROW_VALIDATOR = REPO / "ui/shared/contracts/record/verification-row.validate.js"
SCHEMA = json.loads(
    files("benchhand_contracts")
    .joinpath("schemas/record/verification-row.schema.json")
    .read_text(encoding="utf-8")
)


def _row(result: str, **columns: Any) -> dict[str, Any]:
    return {
        "requirement": "REQ-003",
        "method": "I",
        "criteria": "Inspect the mains inlet for its certification mark.",
        "result": result,
        "evidence": "",
        **columns,
    }


def test_the_contract_is_version_2() -> None:
    assert SCHEMA["x-version"] == "2.0.1"


@pytest.mark.parametrize(
    "row",
    [
        pytest.param(_row("not_applicable", reason="No mains inlet."), id="not-applicable-with-a-reason"),
        pytest.param(_row("not_applicable", decision="DR-004"), id="not-applicable-with-a-decision"),
        pytest.param(
            _row("not_applicable", reason="No mains inlet.", decision=None), id="reason-and-null-decision"
        ),
        pytest.param(_row("not_applicable", reason=None, decision="DR-004"), id="null-reason-and-decision"),
        pytest.param(_row("waived", reason="Too short a run.", decision="DR-005"), id="waived-with-both"),
        pytest.param(_row("planned"), id="a-1.0.0-row"),
        pytest.param(_row("pass", reason=None, decision=None), id="blank-columns-on-another-result"),
    ],
)
def test_a_row_with_the_reason_or_decision_its_result_needs_validates(row: dict[str, Any]) -> None:
    assert violations(VERIFICATION_ROW_ID, row) == []


@pytest.mark.parametrize(
    "row",
    [
        pytest.param(_row("not_applicable"), id="not-applicable-with-neither"),
        pytest.param(_row("not_applicable", reason=None, decision=None), id="not-applicable-with-both-null"),
        pytest.param(_row("not_applicable", reason=""), id="not-applicable-with-an-empty-reason"),
        pytest.param(_row("waived"), id="waived-with-neither"),
        pytest.param(_row("waived", reason="Too short a run."), id="waived-without-a-decision"),
        pytest.param(_row("waived", decision="DR-005"), id="waived-without-a-reason"),
        pytest.param(
            _row("waived", reason="Too short a run.", decision=None), id="waived-with-a-null-decision"
        ),
        pytest.param(_row("waived", reason=None, decision="DR-005"), id="waived-with-a-null-reason"),
        pytest.param(_row("not_applicable", decision="DR-4"), id="a-decision-that-is-not-a-decision-id"),
    ],
)
def test_a_row_without_the_reason_or_decision_its_result_needs_is_refused(row: dict[str, Any]) -> None:
    assert violations(VERIFICATION_ROW_ID, row)


@pytest.mark.parametrize(
    "row",
    [
        pytest.param(_row("waived", reason="Too short a run."), id="waived-without-a-decision"),
        pytest.param(_row("waived", reason=None, decision="DR-005"), id="waived-with-a-null-reason"),
        pytest.param(
            _row("waived", reason="Too short a run.", decision=None), id="waived-with-a-null-decision"
        ),
        pytest.param(_row("not_applicable", reason=None, decision=None), id="not-applicable-with-both-null"),
    ],
)
def test_the_model_refuses_what_the_schema_refuses(row: dict[str, Any]) -> None:
    with pytest.raises(ContractRefusal, match="verification-row.schema.json"):
        VerificationRow.model_validate(row)


def test_the_model_keeps_the_columns_the_caller_set() -> None:
    row = VerificationRow.model_validate(_row("not_applicable", reason="No mains inlet.", decision=None))
    assert row.model_dump(mode="json", exclude_unset=True) == _row(
        "not_applicable", reason="No mains inlet.", decision=None
    )


def test_a_matrix_with_the_new_columns_reads_a_blank_cell_as_null_and_writes_it_back() -> None:
    text = (
        "requirement,method,criteria,result,evidence,reason,decision\n"
        "REQ-001,T,Measure head travel,planned,,,\n"
        "REQ-003,I,Inspect the mains inlet,not_applicable,,No mains inlet.,\n"
        "REQ-005,T,Run 10000 elbow cycles,waived,,Too short a run.,DR-005\n"
    )
    rows = parse_csv(text, SCHEMA)
    assert [(row["reason"], row["decision"]) for row in rows] == [
        (None, None),
        ("No mains inlet.", None),
        ("Too short a run.", "DR-005"),
    ]
    assert [violations(VERIFICATION_ROW_ID, row) for row in rows] == [[], [], []]
    assert render_csv(rows, SCHEMA) == text


@pytest.mark.skipif(shutil.which("node") is None, reason="needs node")
def test_the_ajv_validator_agrees() -> None:
    instances = [
        _row("not_applicable", reason="No mains inlet."),
        _row("not_applicable", decision="DR-004"),
        _row("waived", reason="Too short a run.", decision="DR-005"),
        _row("planned"),
        _row("not_applicable"),
        _row("not_applicable", reason=None, decision=None),
        _row("waived", reason="Too short a run."),
        _row("waived", decision="DR-005"),
        _row("waived", reason=None, decision="DR-005"),
        _row("waived", reason="Too short a run.", decision=None),
    ]
    script = (
        f"const {{ validate }} = await import({json.dumps(VERIFICATION_ROW_VALIDATOR.as_uri())});\n"
        f"console.log(JSON.stringify({json.dumps(instances)}.map((instance) => validate(instance))));\n"
    )
    run = subprocess.run(
        ["node", "--input-type=module", "-e", script], capture_output=True, text=True, check=True
    )
    assert json.loads(run.stdout) == [True, True, True, True, False, False, False, False, False, False]
