# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""Bounds and ratios (spec 013 FR-016; IR-074): the limit itself fails a strict bound and meets a non-strict one, an
interval that straddles a strict limit is unknown, and a ratio passes as a number or as a percent, through
`record/units`. The bound table runs on `bounds.verdict`; the two judgement tests run the same bounds through a
candidate's requirement results."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest
from benchhand_contracts.models.common import quantity_schema
from benchhand_contracts.models.record import common_schema
from benchhand_contracts.models.record.selection_assessment_schema import Outcome, Status13
from benchhand_core.record.selection.rules.bounds import verdict

from .support import (
    FIRST_PART,
    Fixture,
    approval,
    candidate,
    capability,
    cpart,
    criterion,
    entry,
    grade_material,
    judgement,
    prop,
    quantity,
    requirement,
    results,
    step,
    write_record,
)


def bound(operator: str, value: Any, units: str | None) -> common_schema.Criterion:
    return common_schema.Criterion.model_validate(criterion("yield_strength", operator, value, units))


def measured(
    value: float | tuple[float, float], units: str
) -> quantity_schema.Quantity | quantity_schema.Quantity4:
    if isinstance(value, tuple):
        return quantity_schema.Quantity4.model_validate(
            {"lower": value[0], "upper": value[1], "units": units}
        )
    return quantity_schema.Quantity.model_validate({"value": value, "units": units})


@pytest.mark.parametrize(
    "operator, limit, value, expected",
    [
        (">=", 40, 40, Outcome.pass_),
        (">", 40, 40, Outcome.fail),
        ("<=", 40, 40, Outcome.pass_),
        ("<", 40, 40, Outcome.fail),
        (">=", 40, 39.9, Outcome.fail),
        (">", 40, 40.1, Outcome.pass_),
        ("<", 40, 39.9, Outcome.pass_),
        ("<=", 40, 40.1, Outcome.fail),
        ("between", [30, 50], 40, Outcome.pass_),
        ("between", [30, 50], 30, Outcome.pass_),
        ("between", [30, 50], 50.1, Outcome.fail),
        ("equals", 40, 40, Outcome.pass_),
        ("equals", 40, 41, Outcome.fail),
        ("one_of", [30, 40], 40, Outcome.pass_),
        ("one_of", [30, 40], 35, Outcome.fail),
    ],
)
def test_a_value_meets_the_bound_its_operator_states(
    operator: str, limit: Any, value: float, expected: Outcome
) -> None:
    outcome, _ = verdict(measured(value, "MPa"), bound(operator, limit, "MPa"))

    assert outcome is expected


@pytest.mark.parametrize(
    "operator, interval, expected",
    [
        (">=", (30, 50), Outcome.unknown),
        (">=", (40, 50), Outcome.pass_),
        (">=", (20, 39), Outcome.fail),
        (">", (40, 50), Outcome.unknown),
        (">", (30, 40), Outcome.fail),
        (">", (41, 50), Outcome.pass_),
        ("<", (30, 40), Outcome.unknown),
        ("<", (40, 50), Outcome.fail),
        ("<", (30, 39), Outcome.pass_),
        ("<=", (30, 40), Outcome.pass_),
        ("<=", (30, 50), Outcome.unknown),
        ("between", (20, 35), Outcome.unknown),
    ],
)
def test_an_interval_that_straddles_a_strict_limit_is_unknown(
    operator: str, interval: tuple[float, float], expected: Outcome
) -> None:
    limit: Any = [30, 50] if operator == "between" else 40

    outcome, reason = verdict(measured(interval, "MPa"), bound(operator, limit, "MPa"))

    assert outcome is expected
    assert ("straddles the limit" in reason) is (expected is Outcome.unknown)


@pytest.mark.parametrize(
    "operator, limit, value, expected",
    [
        (">=", (0.14, None), (15, "percent"), Outcome.pass_),
        (">=", (0.14, None), (13, "percent"), Outcome.fail),
        (">=", (14, "percent"), (0.15, "dimensionless"), Outcome.pass_),
        (">=", (14, "percent"), (0.13, "dimensionless"), Outcome.fail),
        (">=", (0.14, "dimensionless"), (15, "percent"), Outcome.pass_),
        (">", (0.15, "dimensionless"), (15, "percent"), Outcome.fail),
        (">=", (0.15, "dimensionless"), (15, "percent"), Outcome.pass_),
        (">=", (0.14, "dimensionless"), (0.15, "dimensionless"), Outcome.pass_),
    ],
)
def test_a_ratio_passes_as_a_number_or_as_a_percent(
    operator: str, limit: tuple[float, str | None], value: tuple[float, str], expected: Outcome
) -> None:
    criterion_model = common_schema.Criterion.model_validate(
        criterion("elongation_at_break", operator, limit[0], limit[1])
    )

    outcome, _ = verdict(measured(value[0], value[1]), criterion_model)

    assert outcome is expected


@pytest.mark.parametrize(
    "limit, limit_units, value, value_units, expected",
    [
        (40, "MPa", 0.04, "GPa", Outcome.pass_),
        (0.05, "GPa", 40, "MPa", Outcome.fail),
        (4, "mm", 40, "MPa", Outcome.unknown),
        (100, None, 40, "MPa", Outcome.unknown),
    ],
)
def test_a_value_is_compared_in_the_dimension_of_its_criterion(
    limit: float, limit_units: str | None, value: float, value_units: str, expected: Outcome
) -> None:
    outcome, reason = verdict(measured(value, value_units), bound(">=", limit, limit_units))

    assert outcome is expected
    if expected is Outcome.unknown:
        assert reason


def test_a_criterion_that_is_not_a_number_is_unknown() -> None:
    outcome, reason = verdict(measured(40, "MPa"), bound(">=", "high", "MPa"))

    assert outcome is Outcome.unknown
    assert "not a numeric bound" in reason


def at_limit(operator: str, stated: tuple[float, str], tested: tuple[float, str]) -> Fixture:
    """One printed candidate whose profile records the `tested` light transmission, and a requirement of `stated`."""
    crit = criterion("light_transmission", operator, stated[0], stated[1])
    return Fixture(
        requirements=[requirement("REQ-001", subjects=[{"PN": FIRST_PART}], acceptance=[crit])],
        materials=[
            grade_material(
                "tst_polymer_k",
                properties=[prop("light_transmission", quantity(tested[0], tested[1]), temperature=None)],
            )
        ],
        capabilities=[capability("tst_printer", "fdm", [approval("tst_polymer_k", operations=["print"])])],
        candidates=[
            candidate("printed", [cpart(FIRST_PART, "tst_polymer_k", step("fdm", "tst_printer", "local"))])
        ],
    )


@pytest.mark.parametrize(
    "operator, expected, status",
    [
        (">=", Outcome.pass_, Status13.final),
        (">", Outcome.fail, Status13.eliminated),
    ],
)
def test_the_limit_itself_fails_a_strict_requirement_and_meets_a_non_strict_one(
    lamp_arm: Path, operator: str, expected: Outcome, status: Status13
) -> None:
    write_record(lamp_arm, at_limit(operator, (85, "percent"), (85, "percent")))

    found = entry(judgement(lamp_arm), FIRST_PART, "printed")

    assert [e.outcome for e in results(found, "REQ-001")] == [expected]
    assert found.status is status


@pytest.mark.parametrize(
    "stated, tested, expected",
    [
        ((0.85, "dimensionless"), (92, "percent"), Outcome.pass_),
        ((85, "percent"), (0.92, "dimensionless"), Outcome.pass_),
        ((0.95, "dimensionless"), (92, "percent"), Outcome.fail),
        ((95, "percent"), (0.92, "dimensionless"), Outcome.fail),
    ],
)
def test_a_ratio_requirement_passes_as_a_number_or_a_percent_in_a_candidate_result(
    lamp_arm: Path, stated: tuple[float, str], tested: tuple[float, str], expected: Outcome
) -> None:
    write_record(lamp_arm, at_limit(">=", stated, tested))

    found = entry(judgement(lamp_arm), FIRST_PART, "printed")

    assert [e.outcome for e in results(found, "REQ-001")] == [expected]
