# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

from __future__ import annotations

import pytest
from drawing_layer import bracket
from drawing_layer.compose import Inputs, Record, compose
from drawing_layer.render import FIXTURES, fixture_basis, load_decisions, load_record
from drawing_layer.sheet import Sheet

DRAFT_DATE = "2026-12-16"
BASIS = fixture_basis()


@pytest.fixture(scope="session")
def solid():
    return bracket.build_bracket()


@pytest.fixture(scope="session")
def record() -> Record:
    return load_record()


@pytest.fixture(scope="session")
def issue_decisions():
    return load_decisions(FIXTURES / "issue-decisions.yaml")


@pytest.fixture(scope="session")
def draft_sheet(solid, record) -> Sheet:
    return compose(Inputs(record, [], "v1", BASIS, DRAFT_DATE), solid)
