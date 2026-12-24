# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The record beside a topology field (``solver/topopt.schema.json``; design-v8.7 §6 Topology optimisation; M3.21,
bead bhn-ni4ib.22): the published example holds, and the rule that joins ``converged`` with ``code`` refuses a record
that breaks it. The record the core writes for a run is held in ``packages/benchhand-core/tests/topopt/test_run.py``."""

from __future__ import annotations

import copy
import json
from importlib.resources import files
from typing import Any

import pytest
from benchhand_contracts import violations

SCHEMA = "https://benchhand.dev/contracts/solver/topopt.schema.json"


def _example() -> dict[str, Any]:
    text = (
        files("benchhand_contracts").joinpath("schemas/solver/topopt.schema.json").read_text(encoding="utf-8")
    )
    return copy.deepcopy(json.loads(text)["examples"][0])  # type: ignore[no-any-return]


def test_the_published_example_is_a_valid_record() -> None:
    assert violations(SCHEMA, _example()) == []


@pytest.mark.parametrize(
    ("changes", "removed"),
    [
        ({"converged": True, "code": "topopt.not_converged"}, ()),
        ({"converged": False}, ()),
        ({"code": "topopt.no_support"}, ()),
        ({"iterations": 0}, ()),
        ({"volumeFraction": 1.5}, ()),
        ({}, ("keep",)),
        ({"density": {"min": 0.0, "max": 1.2}}, ()),
    ],
)
def test_a_record_that_breaks_a_rule_is_refused(changes: dict[str, Any], removed: tuple[str, ...]) -> None:
    record = _example() | changes
    for key in removed:
        del record[key]
    assert violations(SCHEMA, record) != []


def test_a_run_that_stopped_at_its_limit_names_topopt_not_converged() -> None:
    record = _example() | {"converged": False, "code": "topopt.not_converged"}
    assert violations(SCHEMA, record) == []
