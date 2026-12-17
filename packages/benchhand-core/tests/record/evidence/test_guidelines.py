# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""record/evidence/guidelines.py: a scope nozzle interval that is reversed is refused, never read as a known
non-match (spec 005 FR-049; contracts/common/quantity.tsp: "lower <= upper", which the schema doesn't enforce).

Synthetic sets and contexts. The ported behaviour of an ordered interval is the same as on the base commit."""

from __future__ import annotations

import pytest
from benchhand_core.record.evidence.guidelines import (
    Context,
    GuidelineCatalog,
    GuidelineSet,
    applicable,
    quantity_problem,
)
from benchhand_core.record.evidence.joints import LENGTH_MM

REVERSED_TEXT = "{} must not be a reversed interval: its lower bound is above its upper"


def nozzle(lower: float, upper: float, units: str = "mm") -> dict[str, object]:
    return {"lower": lower, "upper": upper, "units": units}


def context(diameter_mm: float | None = 0.4) -> Context:
    return Context(process=None, facts={}, nozzle_diameter_mm=diameter_mm, pin=None)


def guideline(scope_nozzle: dict[str, object]) -> GuidelineSet:
    return GuidelineSet("fdm.nozzle", 1, (), False, {"nozzle_diameter": scope_nozzle}, "a" * 64)


def catalog_of(*sets: GuidelineSet) -> GuidelineCatalog:
    return GuidelineCatalog(sets={g.id: g for g in sets})


def is_applicable(bounds: dict[str, object], diameter: float) -> bool:
    scoped = guideline(bounds)
    return scoped in applicable(catalog_of(scoped), context(diameter))


def scaled(lower_mm: float, upper_mm: float, units: str) -> dict[str, object]:
    return nozzle(lower_mm / LENGTH_MM[units], upper_mm / LENGTH_MM[units], units)


@pytest.mark.parametrize("units", sorted(LENGTH_MM))
@pytest.mark.parametrize("diameter", [0.3, 0.5, 0.8])
def test_a_reversed_scope_interval_keeps_the_set_applicable_whatever_the_nozzle(
    units: str, diameter: float
) -> None:
    # 0.8 and 0.3 lie outside both reversed ends: dropping the set or silently sorting the bounds would exclude
    # the set for 0.8 mm (and for 0.3 mm), and 0.5 mm would match only a sorted reading.
    assert is_applicable(scaled(0.6, 0.4, units), diameter)


@pytest.mark.parametrize("units", sorted(LENGTH_MM))
@pytest.mark.parametrize(
    ("diameter", "expected"), [(0.5, True), (0.4, True), (0.6, True), (0.8, False), (0.3, False)]
)
def test_an_ordered_scope_interval_matches_only_a_nozzle_inside_it(
    units: str, diameter: float, expected: bool
) -> None:
    assert is_applicable(scaled(0.4, 0.6, units), diameter) is expected


@pytest.mark.parametrize(("diameter", "expected"), [(0.4, True), (0.5, False)])
def test_an_equal_bound_scope_interval_matches_only_that_nozzle(diameter: float, expected: bool) -> None:
    assert is_applicable(nozzle(0.4, 0.4), diameter) is expected


@pytest.mark.parametrize(("diameter", "expected"), [(0.4, True), (0.6, False)])
def test_a_single_value_scope_matches_only_that_nozzle(diameter: float, expected: bool) -> None:
    assert is_applicable({"value": 0.4, "units": "mm"}, diameter) is expected


@pytest.mark.parametrize(
    ("bounds", "diameter"),
    [
        # Each would exclude its nozzle if the bound were read as a number (True as 1, False as 0, inf).
        (nozzle(True, 5), 0.4),
        (nozzle(0.1, False), 0.4),
        # False..True would read as 0..1 mm, which holds the 0.4 mm nozzle, so this one takes a 2 mm nozzle.
        (nozzle(False, True), 2.0),
        (nozzle(float("nan"), 0.2), 0.4),
        (nozzle(0.8, float("nan")), 0.4),
        (nozzle(float("inf"), 5), 0.4),
        (nozzle(0.1, float("-inf")), 0.4),
        (nozzle(float("-inf"), 0.2), 0.4),
        (nozzle(0.8, float("inf")), 0.4),
    ],
    ids=lambda p: f"{p['lower']!r}..{p['upper']!r}" if isinstance(p, dict) else f"{p}mm",
)
def test_a_boolean_or_non_finite_scope_bound_is_unknown_and_the_set_stays_applicable(
    bounds: dict[str, object], diameter: float
) -> None:
    assert is_applicable(bounds, diameter)


def test_a_reversed_guideline_quantity_is_refused_with_a_fixed_text_quoting_no_bound() -> None:
    problem = quantity_problem("scope/nozzle_diameter", nozzle(7.25, 3.5, "um"))

    assert problem == REVERSED_TEXT.format("scope/nozzle_diameter")
    assert problem is not None
    assert "reversed" in problem
    assert not any(token in problem for token in ("7", "3.5", "um"))


def test_ordered_and_equal_guideline_quantities_are_not_a_problem() -> None:
    assert quantity_problem("q", nozzle(1, 2)) is None
    assert quantity_problem("q", nozzle(2, 2)) is None
