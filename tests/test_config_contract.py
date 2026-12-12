# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The config/benchhand contract, the shape of benchhand.toml (spec 009, plan Contracts 1; FR-062)."""

from __future__ import annotations

import tomllib

import pytest
from benchhand_contracts import violations
from benchhand_contracts.models.config.benchhand_schema import BenchhandConfig
from pydantic import ValidationError

CONFIG_ID = "https://benchhand.github.io/benchhand/contracts/config/benchhand.schema.json"


def test_an_empty_config_is_valid() -> None:
    assert violations(CONFIG_ID, {}) == []
    BenchhandConfig.model_validate({})


@pytest.mark.parametrize("key", ["audits", "container"])
def test_an_unknown_top_level_key_is_refused(key: str) -> None:
    found = violations(CONFIG_ID, {key: {}})
    assert [violation.pointer for violation in found] == [""]
    assert key in str(found[0])
    with pytest.raises(ValidationError, match=key):
        BenchhandConfig.model_validate({key: {}})


@pytest.mark.parametrize("table", ["doctor", "setup", "rules"])
def test_a_table_of_a_retired_spec_009_setting_is_refused(table: str) -> None:
    """Spec 009's probe and download bounds are fixed constants and its walk has no bound (security cut S24), so the
    contract has no table for them."""
    instance = tomllib.loads(f"[{table}]\nmax_widgets = 1\n")

    assert [violation.pointer for violation in violations(CONFIG_ID, instance)] == [""]
    with pytest.raises(ValidationError, match=table):
        BenchhandConfig.model_validate(instance)
