# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The stock coating of spec 013 IR-065, from the prototype's PR #346: a part's `setup.stock.coating` and the
`stock` of a candidate's route step in `record/manufacturing-selection`. Both are optional, a coating is a text
fact, and an unstated coating stays absent rather than defaulting to uncoated."""

from __future__ import annotations

from typing import Any

import pytest
from benchhand_contracts import violations

BASE = "https://benchhand.github.io/benchhand/contracts/record/"
SETUP = f"{BASE}part.schema.json#/$defs/setup"
STEP = f"{BASE}manufacturing-selection.schema.json#/$defs/step"
SOURCE = {"kind": "user", "reference": "TST source", "origin": "the TST user"}


def known(value: object) -> dict[str, Any]:
    return {"status": "known", "value": value, "basis": "user_declared", "sources": [SOURCE]}


THICKNESS = known({"value": 3, "units": "mm"})
UNKNOWN = {"status": "unknown", "reason": "TST: not looked up"}


@pytest.mark.parametrize("coating", [known("none"), known("PE film"), UNKNOWN])
def test_a_part_setup_stock_takes_a_coating_fact(coating: dict[str, Any]) -> None:
    assert violations(SETUP, {"stock": {"thickness": THICKNESS, "coating": coating}}) == []


def test_a_part_setup_stock_without_a_coating_is_still_valid() -> None:
    assert violations(SETUP, {"stock": {"thickness": THICKNESS}}) == []


@pytest.mark.parametrize("coating", ["none", {"value": "none"}, known("")])
def test_a_part_setup_stock_coating_that_is_not_a_text_fact_is_refused(coating: object) -> None:
    assert violations(SETUP, {"stock": {"coating": coating}}) != []


@pytest.mark.parametrize(
    "stock",
    [
        {"thickness": THICKNESS},
        {"coating": known("none")},
        {"thickness": THICKNESS, "coating": known("none")},
    ],
)
def test_a_route_step_takes_a_stock_of_thickness_or_coating(stock: dict[str, Any]) -> None:
    assert violations(STEP, {"kind": "laser", "capability": "tst_laser", "stock": stock}) == []


@pytest.mark.parametrize("stock", [{}, {"finish": "matte"}, {"coating": "none"}])
def test_a_route_step_stock_that_states_nothing_or_is_malformed_is_refused(stock: dict[str, Any]) -> None:
    assert violations(STEP, {"kind": "laser", "capability": "tst_laser", "stock": stock}) != []
