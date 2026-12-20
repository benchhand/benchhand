# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""benchhand_contracts.Finding refuses a finding that breaks a rule of common/finding.schema.json that the
generated model drops: path with argument or host_path, no location and no subject, and a pointer, line or
column without what it needs. A line and column may sit beside host_path as well as path (1.3.0)."""

from __future__ import annotations

from typing import Any

import pytest
from benchhand_contracts import ContractRefusal, Finding
from benchhand_contracts.models.common import finding_schema
from benchhand_contracts.models.common.finding_schema import Severity

BASE = {"code": "record.schema", "severity": "error", "message": "bad value"}
ARGUMENT = {
    "pointer": "/PN",
    "schema_path": "https://benchhand.github.io/benchhand/contracts/x.schema.json#/a",
}

DROPPED_RULES: dict[str, dict[str, Any]] = {
    "path with argument": BASE | {"path": "hw/product.yaml", "argument": ARGUMENT},
    "path with host_path": BASE | {"path": "hw/product.yaml", "host_path": "~/x.toml"},
    "no path, no argument, no subject": BASE,
    "host_path with no subject": BASE | {"host_path": "~/x.toml"},
    "pointer without path": BASE | {"subject": "LMP-0001", "pointer": "/PN"},
    "line without path or host_path": BASE | {"subject": "LMP-0001", "line": 3},
    "pointer beside host_path": BASE | {"host_path": "~/b.toml", "subject": "b.toml", "pointer": "/jobs"},
    "column without line": BASE | {"path": "hw/product.yaml", "column": 2},
}


@pytest.mark.parametrize("case", DROPPED_RULES.keys())
def test_building_a_finding_that_breaks_a_schema_only_rule_is_refused(case: str) -> None:
    # The generated model alone accepts it: datamodel-codegen drops not, if/then and dependentRequired.
    finding_schema.Finding.model_validate(DROPPED_RULES[case])
    with pytest.raises(ContractRefusal, match="finding.schema.json"):
        Finding.model_validate(DROPPED_RULES[case])


def test_a_keyword_built_finding_that_breaks_a_rule_is_refused() -> None:
    with pytest.raises(ContractRefusal):
        Finding(code="chain.dispatch.unknown_tool", severity=Severity.error, message="no such tool")


def test_a_finding_that_matches_the_schema_builds() -> None:
    finding = Finding.model_validate(BASE | {"path": "hw/product.yaml", "line": 2, "column": 1})
    assert finding.model_dump(mode="json", exclude_unset=True) == BASE | {
        "path": "hw/product.yaml",
        "line": 2,
        "column": 1,
    }


def test_a_host_path_finding_with_a_line_and_column_builds() -> None:
    host = BASE | {"host_path": "~/b.toml", "subject": "b.toml", "line": 2, "column": 1}
    assert Finding.model_validate(host).model_dump(mode="json", exclude_unset=True) == host


def test_a_field_given_as_none_is_refused_and_one_left_out_is_not() -> None:
    # The contract has no null: a field given as None is not a field left out.
    finding_schema.Finding.model_validate(BASE | {"path": "hw/product.yaml", "argument": None})
    with pytest.raises(ContractRefusal, match="finding.schema.json"):
        Finding.model_validate(BASE | {"path": "hw/product.yaml", "argument": None})
    with pytest.raises(ContractRefusal, match="finding.schema.json"):
        Finding(
            code="record.schema", severity=Severity.error, message="bad value", path="hw/x.yaml", line=None
        )
    Finding(code="record.schema", severity=Severity.error, message="bad value", path="hw/x.yaml")
